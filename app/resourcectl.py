"""The gateway's side of the resource settings (resources.py): the screen's data, changes, and Auto.

A change that needs a reload waits in the switch queue until nothing uses the model, and is written to config.toml
only when it is applied, so nothing is half chosen meanwhile. Priority and cores change at once. When the model
doesn't load with the new settings, the old ones are put back and the reason is kept for the screen.
While a Lab run goes, its own frozen settings stay on the engine: changes are saved and used after it.

Standard library only. The gateway owns the instance as gw.res.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import config_edit
import resources

POLL = 5.0             # seconds between Auto's looks at the PC
RELOAD_GAP = 600.0     # Auto never reloads a model that was loaded less than this long ago
RETRY = 1800.0         # Auto leaves a choice that didn't load alone for this long


class Control:
    def __init__(self, gw, now=time.time):
        self.gw, self.now = gw, now
        self.lock = threading.RLock()
        self.why = ""                       # why Auto picked what it picked
        self.wish: str | None = None        # Auto's pick that still waits for a reload
        self.failed: dict[str, float] = {}  # Auto's picks that didn't load -> when
        self.error: dict | None = None      # the last change that didn't load (until the next one works)
        self._cache: tuple = (None, None)

    # ---- small helpers

    def config(self) -> dict:
        """config.toml, read again only when it changed (this is asked with every status poll). Don't change it."""
        path = self.gw.cfg["_path"]
        st = Path(path).stat()
        key = (st.st_mtime_ns, st.st_size)
        if self._cache[0] != key:
            self._cache = (key, self.gw.ctl.load_config(path))
        return self._cache[1]

    def state(self) -> dict:
        return self.gw.ctl.read_state()

    def current(self) -> dict:
        return resources.current(self.config(), self.state())

    def idle_minutes(self) -> float:
        """The minutes that count now: the resource profile's own, else the server's setting."""
        try:
            s = self.current()["settings"]
        except (self.gw.ctl.AiError, OSError):
            s = None
        return float(s["idle"]) if s and s["idle"] >= 0 else self.gw.idle_minutes

    def lab_busy(self) -> bool:
        return any(j is not None and j.state["state"] in ("queued", "running") for j in (self.gw.lab_run, self.gw.lab_gen))

    def _pick(self, sec: dict) -> str:
        name, self.why = resources.auto_pick(sec, resources.input_idle(), resources.full_screen())
        return name

    def _with(self, cfg: dict, sec: dict, pick: str | None) -> dict:
        """The config as it would be with this section (and Auto's pick)."""
        out = {**cfg, "resources": sec}
        out["_resources"] = resources.current(out, {"resources_auto": pick})
        return out

    def _needs_reload(self, cfg: dict) -> bool:
        """Is a model loaded that these settings would load differently? One that is loading now was started with the
        settings from before, so there it always has to be looked at once that is done."""
        if self.gw.switch_busy():
            return True
        st = self.state()
        name = st.get("profile")
        if not st.get("engine") or name not in cfg["profiles"] or self.gw.engine_state() == "stopped":
            return False
        return not self.gw.ctl.engine_same(cfg, name)

    def _soft(self, settings: dict | None) -> None:
        if not self.lab_busy():
            self.gw.ctl.soften_engine(settings)

    def _name_engine(self, res: dict) -> None:
        if not self.lab_busy():
            self.gw.ctl.update_engine(resources={k: res[k] for k in ("name", "label")})

    def _waiting(self) -> dict | None:
        with self.gw.queue.lock:
            return next((x for x in self.gw.queue.items if x["kind"] == "resources"), None)

    def _drop(self, item: dict) -> None:
        self.gw.queue.cancel(item["key"], admin=True, kind="resources", id=item["id"])
        self.wish = None

    # ---- a change from the screen or the command line

    def change(self, data: dict, key: str, person: str) -> tuple[int, dict]:
        with self.lock:
            waiting = self._waiting()
            if waiting and waiting["state"] == "loading":
                return 409, {"error": {"code": "busy", "message": "the last change is loading; try again when it's ready"}}
            if data.get("do") == "cancel":
                if waiting:
                    self._drop(waiting)
                self._soft(self.current()["settings"])
                return 200, {"ok": True, "cancelled": waiting is not None}
            steps = [*(waiting["steps"] if waiting and waiting["key"] != "auto" else []), data]
            try:
                cfg = self.config()
                sec, name = self._fold(resources.section(cfg), steps)
                pick = self._pick(sec) if resources.active(sec) == resources.AUTO else None
                new = self._with(cfg, sec, pick)
                res = new["_resources"]
                if res["settings"] and res["settings"]["gpu"] == "layers":
                    self.gw.ctl.engine_fits(new, self.state().get("profile"))  # a number needs a model file it can read
                reload = not self.lab_busy() and self._needs_reload(new)
                self.failed.clear()
                if not reload:
                    self._save(sec, pick)
            except (resources.ResourceError, config_edit.ConfigError, self.gw.ctl.AiError) as e:
                return 400, {"error": {"code": "bad_value", "message": str(e)}}
            if waiting:
                self._drop(waiting)
            self.wish = None
            if not reload and not self.lab_busy() and self.gw.switch_busy():  # a load began while this was being saved
                steps, reload = [], True
            self._soft(res["settings"])  # priority and cores needn't wait
            if reload:
                item = self._queue(steps, key, person, res)
                return 202, {"ok": True, "waiting": True, "id": item["id"], "name": name}
            self.error = None
            self._name_engine(res)
            return 200, {"ok": True, "waiting": False, "name": name, "after_lab": self.lab_busy()}

    @staticmethod
    def _fold(sec: dict, steps: list[dict]) -> tuple[dict, str | None]:
        name = None
        for d in steps:
            sec, name = resources.changed(sec, d)
        return sec, name

    def _save(self, sec: dict, pick: str | None) -> None:
        cfg = self.config()
        if sec != resources.section(cfg):
            config_edit.save_resources(Path(cfg["_path"]), self.gw.data_dir, sec)
        if pick is not None:
            self.gw.ctl.update_state(resources_auto=pick)

    def _queue(self, steps: list[dict], key: str, person: str, res: dict, pick: str | None = None) -> dict:
        prof = self.gw.switching.get("profile") if self.gw.switch_busy() else self.state().get("profile")
        item = self.gw.queue.add("resources", lambda it: self._apply(steps, pick, person), key=key, person=person,
                                 profile=prof,
                                 more={"steps": steps, "res": {k: res[k] for k in ("name", "label")}})
        return item

    def _log(self, what: str, person: str, ok: bool = True, **details) -> None:
        """What happens later than the request (which the gateway logs itself), or without one."""
        self.gw.activity.add("model", f"resources {what}", None, "", ok, user=person, **details)

    def _apply(self, steps: list[dict], pick: str | None, person: str = "") -> None:
        """In the queue's thread, with the model free: write the change, load, and go back when that fails."""
        ctl, cfg, st = self.gw.ctl, self.config(), self.state()
        old, old_pick, old_res = resources.section(cfg), st.get("resources_auto"), self.current()
        sec, _ = self._fold(old, steps)
        if pick is None and resources.active(sec) == resources.AUTO:
            pick = self._pick(sec)
        self._save(sec, pick)
        res, prof = self.current(), st.get("profile")
        self.wish = None
        if not st.get("engine") or prof not in cfg["profiles"]:
            return  # unloaded while this waited: it counts from the next load on
        try:
            since = (st["engine"] or {}).get("since")
            ctl.ensure_engine(ctl.load_config(cfg["_path"]), prof, quiet=True, say=self.gw.loading_note)
            self.error = None
            if not steps and self._since() != since:  # nobody's request: Auto, or the start of the gateway
                self._log("reload", person, profile=prof, resources=res["label"], why=self.why if pick else "")
        except ctl.EngineStopped:  # unloaded meanwhile: the choice counts from the next load on, nothing is loaded now
            self.error = None
            self._log("change: unloaded while loading", person, profile=prof, resources=res["label"])
        except Exception as e:  # noqa: BLE001  (whatever it was: back to what worked)
            if pick is not None:
                self.failed[pick] = self.now()
            why = f"The model didn't load with {res['label']}: {e}"
            self._log("failed", person, False, profile=prof, resources=res["label"], error=str(e))
            self.gw.loading_note(f"{res['label']} didn't load; going back to {old_res['label']}")
            try:
                self._save(old, None)
                ctl.update_state(resources_auto=old_pick)
                ctl.ensure_engine(ctl.load_config(cfg["_path"]), prof, quiet=True, say=self.gw.loading_note)
                why += f". Back to {old_res['label']}, which works."
                self._log("back", person, profile=prof, resources=old_res["label"])
            except ctl.EngineStopped:
                why += f". Back to {old_res['label']}; the model was unloaded meanwhile."
                self._log("back", person, profile=prof, resources=old_res["label"], unloaded=True)
            except Exception as e2:  # noqa: BLE001
                self._log("back", person, False, profile=prof, resources=old_res["label"], error=str(e2))
                why += f". Going back to {old_res['label']} failed too: {e2}"
            self.error = {"message": why, "at": self.now()}
            raise RuntimeError(why) from None

    # ---- at the start of the gateway

    def at_start(self) -> None:
        """The gateway can end in the middle of a Lab run or a change, and the engine goes on without it with settings
        that aren't the owner's. Then the model is loaded with theirs once nothing uses it."""
        if self.gw.relay:
            return
        with self.lock:
            cfg, prof = self.config(), self.state().get("profile")
            if not self.state().get("engine") or prof not in cfg["profiles"] or self.gw.switch_busy() \
                    or self._waiting() or self.gw.engine_state() == "stopped":
                return
            if self.gw.ctl.engine_same(cfg, prof):
                self.gw.ctl.soften_engine(self.current()["settings"], again=True)
            else:
                self._queue([], "start", "(start)", self.current())

    # ---- Auto

    def watch(self) -> None:
        try:
            self.at_start()
        except Exception as e:  # noqa: BLE001
            print(f"resources: {type(e).__name__}: {e}", flush=True)
        while not self.gw.exiting:
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001  (never end the watcher)
                print(f"resources: {type(e).__name__}: {e}", flush=True)
            time.sleep(POLL)

    def _since(self) -> float:
        return float((self.state().get("engine") or {}).get("since") or 0)

    def tick(self) -> None:
        """One look at the PC. Priority and cores follow at once; a reload waits for a gap and at least RELOAD_GAP."""
        gw = self.gw
        if gw.relay:
            return
        cfg = self.config()
        sec = resources.section(cfg)
        if resources.active(sec) != resources.AUTO or self.lab_busy() or gw.switch_busy():
            return
        with self.lock:
            pick, waiting = self._pick(sec), self._waiting()
            if waiting and (waiting["key"] != "auto" or waiting["state"] == "loading"):
                return  # the person's own change comes first
            if waiting and waiting["res"]["name"] == pick:
                return
            if waiting:
                self._drop(waiting)
            if pick == self.state().get("resources_auto"):
                self.wish = None
                self._soft(self.current()["settings"])
                return
            if self.now() - self.failed.get(pick, -RETRY) < RETRY:
                return
            new = self._with(cfg, sec, pick)
            self._soft(new["_resources"]["settings"])
            if not self._needs_reload(new):
                self.wish = None
                self._save(sec, pick)
                self._name_engine(new["_resources"])
                return
            self.wish = pick
            if self.now() - self._since() >= RELOAD_GAP:
                self._queue([], "auto", "(auto)", new["_resources"], pick)

    # ---- what the app shows

    def brief(self) -> dict:
        """For every status poll: which profile is active and why, and what still waits."""
        try:
            cfg = self.config()
            sec, cur = resources.section(cfg), self.current()
        except (self.gw.ctl.AiError, OSError):
            return {"active": resources.AS_NOW, "name": resources.AS_NOW, "label": "As now", "why": "", "choices": [],
                    "waiting": None, "error": None}
        act, w = resources.active(sec), self._waiting()
        auto = act == resources.AUTO
        out = {"active": act, "name": cur["name"], "label": cur["label"], "why": self.why if auto else "",
               "choices": [{"name": n, "label": resources.label(sec, n)} for n in
                           (resources.AS_NOW, *resources.names(sec), resources.AUTO)],
               "waiting": None, "error": self.error}
        if w:
            out["waiting"] = {**w["res"], "state": w["state"], "why": w["why"], "since": w["since"], "id": w["id"]}
        elif auto and self.wish:
            left = max(1, round((RELOAD_GAP - (self.now() - self._since())) / 60))
            out["waiting"] = {"name": self.wish, "label": resources.label(sec, self.wish), "state": "waiting",
                              "why": f"Auto leaves {round(RELOAD_GAP / 60)} minutes between two reloads, about {left} more",
                              "since": None, "id": None}
        return out

    def view(self) -> dict:
        """For the settings screen: every profile with its values, the limits, live use, and what the engine got."""
        cfg, st = self.config(), self.state()
        sec = resources.section(cfg)
        total, free = self.gw.ctl.ram_info()
        prof = cfg["profiles"].get(st.get("profile") or cfg["engine"]["default_profile"]) or {}
        profiles = [{"name": n, "label": resources.label(sec, n), "builtin": n in resources.BUILTIN,
                     "changed": sorted(k for k in sec.get(n) or {} if k in resources.DEFAULTS),
                     "settings": resources.settings(sec, n), "defaults": resources.builtin(n) or resources.DEFAULTS}
                    for n in resources.names(sec)]
        got = resources.report(st) if self.gw.engine_state() in ("ready", "loading") else None
        name = st.get("profile")
        other = bool(got and name in cfg["profiles"] and self.gw.engine_state() == "ready" and not self.lab_busy()
                     and not self._waiting() and not self.gw.ctl.engine_same(cfg, name))
        return {**self.brief(), "other": other, "profiles": profiles, "auto": resources.auto_settings(sec),
                "limits": {"cpus": resources.cpu_count(), "context": (cfg["models"].get(prof.get("model")) or {}).get("context"),
                           "threads": cfg["engine"].get("threads") or 0, "idle": self.gw.idle_minutes,
                           "layers": (got or {}).get("layers"), "native": cfg["engine"]["runtime"] == "native"},
                "live": {"gpu": resources.gpu(), "ram_total": total, "ram_free": free}, "engine": got,
                "loading": self.gw.switching.get("note") if self.gw.switch_busy() else None, "lab": self.lab_busy()}
