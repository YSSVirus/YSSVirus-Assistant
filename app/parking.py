"""When a tool needs memory this PC doesn't have: first borrow from the loaded model, and only if that isn't enough, unload the
model, run the tool, load the model again and hand back.

What happens in the last case, each step written to the activity log:
1. what the engine has read of the chat is saved to disk (its slots), so the chat needn't be read again afterwards;
2. the model is unloaded. Everyone who asks for it meanwhile is told it is loading and waits, as with any other load;
3. the tool runs. If it keeps memory afterwards (the live browser), that is closed, its last picture stays;
4. the same profile is loaded, the saved reading is put back, its file is deleted, and the tool's result goes to the model.
`state.json` holds `parked` between 2 and 4: a gateway that ended in the middle loads the model again when it starts.

Measured (qwen4-35b, 9,758 tokens read): saving 0.9 s, loading 9 s, putting back 0.9 s, then 25 new tokens to read instead of 9,783.

It is never done while anyone's answer is being written, during a Lab run, for a model on another PC or in Docker, or for a tool that
got enough by borrowing. Standard library only. The gateway owns the one instance.
"""
from __future__ import annotations

import json
import shutil
import threading
import time
from pathlib import Path

# The least free memory (GB) each of these starts with, when Docker runs already. Below it, also after borrowing, the model goes.
LEAST = {"run_sandboxed": 0.7, "browser": 0.7, "run_app": 0.9, "fetch_page": 0.7, "cad": 1.2, "decompile": 1.8}
DOCKER_GB = 1.0      # more when Docker itself has to start first
SAVE_FREE_GB = 8     # free disk space needed to save what was read
SAVE_SECS = 90


class Parking:
    def __init__(self, gw):
        self.gw = gw
        self.here = threading.local()     # .tool: this thread runs a tool that may do it
        self.one = threading.Lock()
        self.now: dict | None = None      # what is going on
        self.was: dict | None = None      # the engine and its properties as they were, for the status meanwhile

    @property
    def dir(self) -> Path:
        return Path(self.gw.ctl.RUN) / "slots"

    def free(self) -> float | None:
        return self.gw.ctl.ram_info()[1]

    # -------------------------------------------------------------------- called by sandbox.make_room, in the tool's own thread

    def make_room(self, need: float, up: bool = True) -> None:
        """Less than `need` GB free: borrow. Still less than this tool can start with: unload the model until it is done."""
        self.gw.ctl.lend_memory(need)
        job = getattr(self.here, "job", None)
        if job is None or job["parked"]:
            return
        free, least = self.free(), LEAST[job["tool"]] + (0 if up else DOCKER_GB)
        if free is not None and free < least and self.one.acquire(blocking=False):
            try:
                job["parked"] = self.park(job, free, least)
            finally:
                if not job["parked"]:
                    self.one.release()

    def run(self, tool: str, who: dict | None, ip: str, fn):
        """Run fn() for this tool. Its result says so when the model had to go for it."""
        if tool not in LEAST:
            return fn()
        self.here.job = job = {"tool": tool, "who": who, "ip": ip, "parked": None}
        try:
            res = fn()
        except BaseException:
            self.here.job = None
            if job["parked"]:
                self.back(job)
            raise
        self.here.job = None
        if not job["parked"]:
            return res
        done = self.back(job)
        return {**res, "parked": done, "output": f"{res.get('output') or ''}\n[{done['text']}]"}

    # -------------------------------------------------------------------- the two halves

    def log(self, job: dict, action: str, ok: bool = True, **more) -> None:
        self.gw.activity.add("model", action, job["who"] or {}, job["ip"], ok=ok, tool=job["tool"], **more)

    def park(self, job: dict, free: float, least: float) -> dict | None:
        gw = self.gw
        st = gw.ctl.read_state()
        eng, prof = st.get("engine") or {}, st.get("profile")
        lab = any(j is not None and j.state["state"] in ("queued", "running") for j in (gw.lab_run, gw.lab_gen))
        if gw.relay or eng.get("runtime") != "native" or not prof or gw.gen_live or lab or gw.engine_state() != "ready":
            self.log(job, "not enough memory, model kept", ok=False, free_gb=round(free, 1), needs_gb=least,
                     why="a Lab run" if lab else "an answer is being written" if gw.gen_live else "no model of this PC is loaded")
            return None
        with gw.switch_lock, gw.busy_lock:
            if gw.switch_busy() or gw.gen_live:   # looked at again: a request may have come in since
                return None
            gw.switching = sw = {"profile": prof, "since": time.time(), "error": None, "done": False, "exclusive": True,
                                 "note": f"unloaded for a moment: {job['tool']} needs the memory"}
        t0, saved = time.monotonic(), []
        # what pages are told meanwhile: the model that comes back. Without its memory size they would cut the chat down to a small one's
        self.was = {"state": {**eng}, "props": gw.props(st)}
        try:
            saved = self.save()
            gw.ctl.update_state(parked={"profile": prof, "tool": job["tool"], "at": time.time()})
            gw._props = None
            gw.ctl.stop_engine(gw.cfg, own=True)
        except Exception as e:  # noqa: BLE001  (whatever went wrong: load it again below, the tool just has less room)
            print(f"parking: {type(e).__name__}: {e}", flush=True)
        self.now = {"tool": job["tool"], "since": time.time()}
        out = {"profile": prof, "sw": sw, "saved": saved, "free": free, "least": least, "t0": t0, "off": time.monotonic()}
        self.log(job, "unloaded for a tool", profile=prof, model=eng.get("model"), free_gb=round(free, 1), needs_gb=least,
                 free_after_gb=round(self.free() or 0, 1), read_saved=sum(s["n"] for s in saved), seconds=round(out["off"] - t0, 1))
        return out

    def back(self, job: dict) -> dict:
        gw, p = self.gw, job["parked"]
        t0, error, kept = time.monotonic(), "", 0
        try:
            p["sw"]["note"] = "the tool is done: loading the model again"
            if job["tool"] in ("browser", "run_app"):
                gw.live.put_away("Closed to make room for the model. The next action opens the page again")
            for n in (1, 2):
                try:
                    gw.ctl.ensure_engine(gw.ctl.load_config(gw.cfg["_path"]), p["profile"], quiet=True, say=gw.loading_note)
                    error = ""
                    break
                except Exception as e:  # noqa: BLE001  (told to the person and the model)
                    error = str(e) or type(e).__name__
                    if n == 1:
                        time.sleep(2)
            if not error:
                kept = self.restore(p["saved"])
        finally:
            if not error:
                gw.ctl.update_state(parked=None)
            p["sw"].update(error=error or None, done=True)
            gw.touch()
            self.now = self.was = None
            self.one.release()
        away, load = time.monotonic() - p["t0"], time.monotonic() - t0
        self.log(job, "loaded again after a tool", ok=not error, profile=p["profile"], away_seconds=round(away, 1), load_seconds=round(load, 1),
                 read_put_back=kept, error=error or None)
        text = (f"Note from the app: only {p['free']:.1f} GB of memory was free, too little for {job['tool']}. The model was unloaded while it ran and "
                + (f"didn't load again: {error}" if error else f"is loaded again (away {away:.0f} s). Nothing of this chat was lost"
                   + ("" if kept else ", it is only read once more")))
        return {"text": text, "free_gb": round(p["free"], 1), "away_ms": int(away * 1000), "kept": kept, "error": error}

    # -------------------------------------------------------------------- what the engine has read

    def save(self) -> list[dict]:
        """Each slot with something in it, to a file. Never in the way: what can't be saved is read again."""
        out = []
        try:
            self.clean()
            self.dir.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(self.dir).free < SAVE_FREE_GB * 1e9:
                return out
            code, raw = self.gw.engine_request("GET", "/slots", timeout=5)
            for s in json.loads(raw) if code == 200 else []:
                if not s.get("n_prompt_tokens"):
                    continue
                name = f"slot-{int(s['id'])}.bin"
                code, raw = self.gw.engine_request("POST", f"/slots/{int(s['id'])}?action=save", json.dumps({"filename": name}).encode(), timeout=SAVE_SECS)
                n = json.loads(raw).get("n_saved", 0) if code == 200 else 0
                if n:
                    out.append({"id": int(s["id"]), "file": name, "n": n})
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        return out

    def restore(self, saved: list[dict]) -> int:
        kept = 0
        for s in saved:
            try:
                code, raw = self.gw.engine_request("POST", f"/slots/{s['id']}?action=restore", json.dumps({"filename": s["file"]}).encode(), timeout=SAVE_SECS)
                kept += json.loads(raw).get("n_restored", 0) if code == 200 else 0
            except (OSError, ValueError, AttributeError):
                pass
        self.clean()
        return kept

    def clean(self) -> None:
        """They hold what was in a chat: gone as soon as they aren't needed."""
        for f in self.dir.glob("slot-*.bin"):
            try:
                f.unlink()
            except OSError:
                pass

    def after_start(self) -> None:
        """The gateway starts: did the last one end while a model was parked?"""
        self.clean()
        left = self.gw.ctl.read_state().get("parked")
        if not left:
            return
        self.gw.ctl.update_state(parked=None)
        if self.gw.ctl.read_state().get("engine"):
            return
        self.gw.activity.add("model", "loaded again after a restart", None, "", tool=left.get("tool"), profile=left.get("profile"))
        self.gw.start_switch(str(left.get("profile")))
