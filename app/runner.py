"""Answers that run on this PC ("runs"), so the device that asked can go away.

A run is one answer of one chat. The page that asked saves the chat (with the new, empty answer) and starts a run;
this PC then opens its own browser page with no window (Edge or Chrome, `--headless`) at `/?runner=<id>`, and that
page runs exactly the same answer loop as any other page (chat.js generate()). The device that asked only watches:
it polls the run, shows the live answer, and answers questions (allow this action?) through the server.

Security:
- the runner page signs in with a token that belongs to that run only. It gets it by trading a one-time claim code
  (the only secret on the browser's command line, valid START_TIMEOUT seconds, usable once) and the token works only
  from this PC's loopback address and only while the run is active.
- the token acts as the person who started the run, with the trust of the device that started it (`local`): a run
  started from a phone never gets "only on this PC" permissions, even though the runner page is on this PC.
- while a run is active, nobody but its runner may overwrite that chat (the gateway answers 409).

Standard library only.
"""
from __future__ import annotations

import hmac
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time

START_TIMEOUT = 60      # seconds for the runner page to claim its token
BEAT_TIMEOUT = 90       # seconds without a beat from the runner page: it is gone
STOP_GRACE = 20         # seconds after Stop before the browser is closed anyway
KEEP_DONE = 900         # finished runs stay visible this long (a phone that comes back sees how it ended)
MAX_ACTIVE = 3          # runs at once (the model answers one request at a time anyway)
LIVE_MAX = 4_000_000    # bytes of live answer a beat may carry
ACTIVE = ("starting", "running", "waiting")
ENDED = ("done", "stopped", "error", "lost")
ANSWERS = ("once", "chat", "exact", "tool", "deny", "share", "no")
CHOICES = ("retry", "loaded", "go", "end")  # a chain's own questions (ask kind "choice"); never an answer to a permission
STEER_MAX = 4000        # characters in one note sent to a running answer ("Steer")
STEER_COUNT = 50        # notes one run may get


class RunError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _key(person) -> str:
    return (person or "owner").lower()


class Runs:
    def __init__(self, base_url, browser, kill, spawn=None, now=time.time):
        """base_url() -> "http://127.0.0.1:<port>"; browser() -> path or None; kill(pid) ends a process tree;
        spawn(argv) -> Popen-like (tests pass a fake)."""
        self.base_url, self.browser, self.kill = base_url, browser, kill
        self.spawn = spawn or self._spawn
        self.now = now
        self.lock = threading.Lock()
        self.runs: dict[str, dict] = {}
        self._watch = None
        self.closed = False

    # ------------------------------------------------------------------ starting

    def available(self) -> bool:
        try:
            return bool(self.browser())
        except Exception:
            return False

    def start(self, person, local: bool, chat_id: str, msg_id: str, mode: str = "send") -> dict:
        exe = self.browser()
        if not exe:
            raise RunError(503, "no_browser", "this PC has no Edge or Chrome to run answers with")
        with self.lock:
            self._reap()
            for r in self.runs.values():
                if r["state"] in ACTIVE and r["chat_id"] == chat_id and r["key"] == _key(person):
                    raise RunError(409, "running", "this chat already has an answer running")
            if sum(r["state"] in ACTIVE for r in self.runs.values()) >= MAX_ACTIVE:
                raise RunError(429, "busy", f"{MAX_ACTIVE} answers are already running on this PC; wait for one to finish")
            rid = "r" + secrets.token_hex(8)
            run = {"id": rid, "person": person, "key": _key(person), "local": bool(local), "chat_id": chat_id,
                   "msg_id": msg_id, "mode": mode if mode in ("send", "regen") else "send", "state": "starting",
                   "created": self.now(), "beat": 0.0, "ended": 0.0, "live": None, "ask": None, "answer": None,
                   "stop": False, "stop_at": 0.0, "error": "", "code": secrets.token_urlsafe(24), "token": "",
                   "proc": None, "profile": "", "steer": [], "steer_seen": 0}
            self.runs[rid] = run
        try:
            run["profile"] = tempfile.mkdtemp(prefix="yss-runner-")
            url = f"{self.base_url()}/?runner={rid}#claim={run['code']}"
            run["proc"] = self.spawn(self.argv(exe, run["profile"], url))
        except Exception as e:
            self._end(run, "error", f"couldn't open the runner page: {e}")
            raise RunError(500, "runner_failed", f"couldn't start the answer on this PC: {e}") from e
        self._ensure_watch()
        return self.view(run)

    @staticmethod
    def argv(exe: str, profile: str, url: str) -> list[str]:
        return [exe, "--headless=new", f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
                "--disable-extensions", "--disable-sync", "--disable-background-networking", "--disable-default-apps",
                "--disable-component-update", "--mute-audio", "--disable-background-timer-throttling",
                "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows", url]

    @staticmethod
    def _spawn(argv: list[str]):
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=flags, close_fds=True)

    # ------------------------------------------------------------------ the runner page

    def claim(self, rid: str, code: str) -> str:
        """Trade the one-time claim code for the run's token (once, within START_TIMEOUT)."""
        with self.lock:
            run = self.runs.get(rid)
            if not run or run["state"] != "starting" or not run["code"] or not code \
                    or not hmac.compare_digest(run["code"].encode(), str(code).encode()):
                raise RunError(403, "bad_claim", "that runner link isn't valid (any more)")
            run["code"] = ""
            run["token"] = secrets.token_urlsafe(32)
            run["state"] = "running"
            run["beat"] = self.now()
            return run["token"]

    def by_token(self, tok: str) -> dict | None:
        if not tok:
            return None
        with self.lock:
            for r in self.runs.values():
                if r["token"] and r["state"] in ACTIVE and hmac.compare_digest(r["token"].encode(), tok.encode()):
                    return r
        return None

    def job(self, run: dict) -> dict:
        return {"id": run["id"], "chat_id": run["chat_id"], "msg_id": run["msg_id"], "mode": run["mode"]}

    def beat(self, run: dict, live=None, ask=None, state: str | None = None, steer_seen=None) -> dict:
        """The runner page reports how far it got. Answers {stop, answer, steer}: `steer` holds the notes after the
        first `steer_seen` (the runner says how many it already has, so a lost reply never loses a note)."""
        with self.lock:
            if run["state"] not in ACTIVE:
                return {"stop": True, "answer": None, "steer": []}
            run["beat"] = self.now()
            try:
                seen = max(0, min(len(run["steer"]), int(steer_seen or 0)))
            except (TypeError, ValueError):
                seen = 0
            run["steer_seen"] = max(run["steer_seen"], seen)
            if live is not None:
                run["live"] = live
            if ask is not None:
                if ask and isinstance(ask, dict):
                    if not run["ask"] or run["ask"].get("id") != ask.get("id"):
                        run["answer"] = None
                    run["ask"] = ask
                    run["state"] = "waiting"
                else:
                    run["ask"] = None
                    run["state"] = "running"
            if state in ("running", "waiting"):
                run["state"] = state
            ans = run["answer"] if run["ask"] and run["answer"] and run["answer"].get("id") == run["ask"].get("id") else None
            return {"stop": run["stop"], "answer": ans, "steer": [dict(n) for n in run["steer"][seen:]]}

    def finish(self, run: dict, state: str, error: str = "") -> None:
        self._end(run, state if state in ENDED else "done", error)

    # ------------------------------------------------------------------ the device that asked

    def get(self, rid: str, person) -> dict:
        with self.lock:
            run = self.runs.get(rid)
            if not run or run["key"] != _key(person):
                raise RunError(404, "not_found", "no such answer running")
            return run

    def list_for(self, person, chat_id: str | None = None) -> list[dict]:
        with self.lock:
            self._reap()
            return [self.view(r) for r in self.runs.values()
                    if r["key"] == _key(person) and (not chat_id or r["chat_id"] == chat_id)]

    def active_for_chat(self, person, chat_id: str) -> dict | None:
        with self.lock:
            return next((r for r in self.runs.values()
                         if r["state"] in ACTIVE and r["key"] == _key(person) and r["chat_id"] == chat_id), None)

    def stop(self, run: dict) -> None:
        with self.lock:
            if run["state"] not in ACTIVE:
                return
            run["stop"] = True
            run["stop_at"] = run["stop_at"] or self.now()
            if run["state"] == "starting":
                pass  # the watchdog closes it if it never comes up
        if run["state"] == "starting" and not run["token"]:
            self._end(run, "stopped")

    def answer(self, run: dict, ask_id: str, value: str, local: bool) -> None:
        """Someone answered the runner's question. Saving a permission for good ("exact", "tool") also needs the
        answering device to be this PC itself: from anywhere else it counts as "once"."""
        if value not in ANSWERS + CHOICES:
            raise RunError(400, "bad_answer", f"answer must be one of {', '.join(ANSWERS + CHOICES)}")
        with self.lock:
            ask = run["ask"]
            if run["state"] not in ACTIVE or not ask or ask.get("id") != ask_id:
                raise RunError(409, "stale", "that question was already answered or the answer moved on")
            if (value in CHOICES) != (ask.get("kind") == "choice"):
                raise RunError(400, "bad_answer", "that answer doesn't belong to this question")
            if value in ("exact", "tool") and not local:
                value = "once"
            run["answer"] = {"id": ask_id, "value": value}

    def steer(self, run: dict, text, local: bool) -> dict:
        """The person who started the run sends a note while it works ("Steer"). The runner page picks it up at its
        next beat and gives it to the model at the next safe point. The note is only text from that person: it never
        changes what the run may do (`local` is recorded, never used to widen anything). The time is this PC's."""
        text = str(text or "").strip()
        if not text:
            raise RunError(400, "empty", "write the note first")
        if len(text) > STEER_MAX:
            raise RunError(413, "too_long", f"a note can be at most {STEER_MAX} characters")
        with self.lock:
            if run["state"] not in ACTIVE or run["stop"]:
                raise RunError(409, "ended", "this answer isn't running any more")
            if len(run["steer"]) >= STEER_COUNT:
                raise RunError(429, "too_many", f"an answer can take at most {STEER_COUNT} notes")
            note = {"n": len(run["steer"]) + 1, "text": text, "at": int(self.now() * 1000), "local": bool(local)}
            run["steer"].append(note)
            return dict(note)

    def view(self, run: dict) -> dict:
        out = {k: run[k] for k in ("id", "chat_id", "msg_id", "mode", "state", "created", "beat", "ended", "live",
                                   "ask", "error", "stop", "steer_seen")}
        out["steer"] = [{"n": n["n"], "at": n["at"], "text": n["text"]} for n in run.get("steer", [])]
        return out

    # ------------------------------------------------------------------ housekeeping

    def _end(self, run: dict, state: str, error: str = "") -> None:
        with self.lock:
            if run["state"] in ENDED:
                return
            run["state"] = state
            run["error"] = error
            run["ended"] = self.now()
            run["token"] = run["code"] = ""
            run["ask"] = None
            proc, run["proc"] = run["proc"], None
            profile, run["profile"] = run["profile"], ""
        threading.Thread(target=self._close, args=(proc, profile), daemon=True).start()

    def _close(self, proc, profile: str) -> None:
        if proc is not None:
            try:
                if proc.poll() is None:
                    self.kill(proc.pid)
                    try:
                        proc.wait(timeout=10)
                    except Exception:
                        pass
            except Exception:
                pass
        if profile:
            for _ in range(10):  # the browser lets go of its files a moment after it exits
                shutil.rmtree(profile, ignore_errors=True)
                if not os.path.exists(profile):
                    break
                time.sleep(0.5)

    def _reap(self) -> None:
        """(lock held) forget runs that ended long ago."""
        t = self.now()
        for rid in [rid for rid, r in self.runs.items() if r["state"] in ENDED and t - r["ended"] > KEEP_DONE]:
            del self.runs[rid]

    def check(self) -> None:
        """One watchdog pass: runner pages that never came up, went quiet, or ignored Stop are closed."""
        t = self.now()
        with self.lock:
            runs = list(self.runs.values())
        for r in runs:
            if r["state"] not in ACTIVE:
                continue
            proc = r["proc"]
            if proc is not None and proc.poll() is not None and r["state"] == "starting":
                self._end(r, "lost", "the runner page closed before it started")
            elif r["state"] == "starting" and t - r["created"] > START_TIMEOUT:
                self._end(r, "lost", "the runner page didn't start in time")
            elif r["state"] != "starting" and t - r["beat"] > BEAT_TIMEOUT:
                self._end(r, "lost", "the runner page stopped answering")
            elif r["stop"] and t - r["stop_at"] > STOP_GRACE:
                self._end(r, "stopped")
        with self.lock:
            self._reap()

    def _ensure_watch(self) -> None:
        if self._watch and self._watch.is_alive():
            return

        def loop():
            while not self.closed:
                time.sleep(5)
                try:
                    self.check()
                except Exception:
                    pass
                with self.lock:
                    idle = not any(r["state"] in ACTIVE for r in self.runs.values())
                if idle:
                    return
        self._watch = threading.Thread(target=loop, daemon=True)
        self._watch.start()

    def shutdown(self) -> None:
        self.closed = True
        with self.lock:
            runs = [r for r in self.runs.values() if r["state"] in ACTIVE]
        for r in runs:
            self._end(r, "lost", "the server shut down")
