"""Model changes that wait for their turn: a switch to another profile, or other resource settings.

A reload stops whatever the model is doing, so a queued change is applied only once nothing else uses the model:
no request to it, no answer between two of its steps, no answer running on this PC, no condensing, no Lab run or
test generation. "No request right now" alone is not enough: a long answer sends nothing while its actions run.

What counts as work:
- a request passing through the gateway (Gateway.busy), and QUIET seconds after it (condensing sends one after another);
- a page that says it is answering (POST /api/answering, a beat every 20 s): until it says it's over, or BEAT_MAX
  seconds after its last sign of life (a page in the background may only wake up once a minute);
- a page that sends no beats (an older one still open): when its last reply asked for actions, until it saves the
  finished answer or for OPEN_MAX seconds;
- a page that just got the model it asked for: it is kept for that page until its first request, at most BEAT_MAX
  seconds, and then for as long as it says it is answering;
- a run on this PC (runner.Runs) that is active, unless that run is itself waiting here;
- a Lab run or test generation.
The caller's own answer blocks the change too, unless the change is a step of that answer (`own`).

Nobody is cut off by a time limit of the queue's own (the owner's choice): the status says what a change waits for
and since when, the person can cancel it, and an admin sees whose answer it is and can apply it now.

Callers are told apart by key: "run:<id>", or the page's own random id (X-Page) with the person's name. Every request
gets an id, and its result is kept under that id, so nobody has to guess from someone else's change.

Standard library only. The gateway owns the instance; nothing here talks to the engine.
"""
from __future__ import annotations

import secrets
import threading
import time

QUIET = 2.0       # seconds without requests before the model counts as free (someone else's work only)
OPEN_MAX = 600.0  # a page without beats that went to run its actions stops counting after this long
BEAT_MAX = 180.0  # a page with beats: after this long without a sign of life
HOLD = 30.0       # how long a person's own switch keeps the model for them when they send nothing
KEEP = 100        # results remembered
MAX_PAGES = 20    # pages of one person that count at the same time
POLL = 0.25
LAB_BUSY = ("queued", "running")
RUN_ACTIVE = ("starting", "running", "waiting")


def whose(key: str) -> str:
    return "" if key.startswith("run:") else key.split("|", 1)[0]


class SwitchQueue:
    def __init__(self, gw, now=time.time):
        self.gw, self.now = gw, now
        self.lock = threading.RLock()
        self.items: list[dict] = []
        self.errors: dict[str, dict] = {}    # caller key -> the last queued change of theirs that failed
        self.results: dict[str, dict] = {}   # request id -> how it ended
        self.open: dict[str, dict] = {}      # page key -> {"at": last sign of life, "max": seconds, "beat", "why"}
        self.last: dict[str, float] = {}     # who used the model a moment ago, and when that ended
        self.writing: list[str] = []         # whose requests the model works on now
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ who is using the model (called by the proxy)

    def _open(self, key: str, limit: float, why: str, beat: bool = False) -> None:
        self.open[key] = {"at": self.now(), "max": limit, "beat": beat, "why": why}
        same = [k for k in self.open if whose(k) == whose(key)]
        if len(same) > MAX_PAGES:  # made-up page ids can't pile up: the one not heard of for longest goes
            del self.open[min(same, key=lambda k: self.open[k]["at"])]

    def beat(self, key: str, on: bool) -> None:
        """The page says whether it is working on an answer (now and between its steps)."""
        if key.startswith("run:"):
            return  # a run on this PC is seen through runner.Runs
        with self.lock:
            if on:
                self._open(key, BEAT_MAX, "an answer is going on another page", True)
            else:
                self.open.pop(key, None)
                self._chain_over(key)

    def _chain_over(self, key: str) -> None:
        """A put-back doesn't wait for the chain that asked for it, but for what the same page does next."""
        for x in self.items:
            if x["lasts"] and x["key"] == key:
                x["after"] = True

    def hold(self, key: str, seconds: float = BEAT_MAX) -> None:
        """Keep the model for this page until its first request, at most this long."""
        with self.lock:
            if not key.startswith("run:"):
                e = self.open.get(key)
                beats = bool(e and e["beat"])
                self._open(key, BEAT_MAX if beats else seconds,
                           e["why"] if e else "the model was just loaded for someone else", beats)
                self.open[key]["hold"] = not e or bool(e.get("hold"))

    def _unhold(self, key: str) -> None:
        if not (self.open.get(key) or {}).get("beat"):
            self.open.pop(key, None)

    def began(self, key: str) -> None:
        with self.lock:
            self.writing.append(key)
            e = self.open.get(key)
            if e and e["beat"]:
                e["at"] = self.now()
            else:
                self.open.pop(key, None)

    def ended(self, key: str, more: bool = False) -> None:
        """A request to the model is over. `more`: it ended by asking for actions, so the answer goes on."""
        with self.lock:
            t = self.now()
            if key in self.writing:
                self.writing.remove(key)
            self.last = {k: at for k, at in self.last.items() if t - at < QUIET}
            self.last[key] = t
            e = self.open.get(key)
            if e and e["beat"]:
                e["at"] = t
            elif more and not key.startswith("run:"):
                self._open(key, OPEN_MAX, "an answer is running its actions")

    def answer_over(self, key: str) -> None:
        """The page saved a finished answer: nothing more is coming. (A page with beats says so itself; what it
        saves may be another chat.)"""
        with self.lock:
            self._unhold(key)
            if key not in self.open:
                self._chain_over(key)

    def _answers(self, key: str = "") -> tuple[str, str] | None:
        """An answer (on a page or on this PC) that isn't finished, even between its steps: (what, whose). Not `key`'s
        own, and not one whose next step is itself waiting here (two that wait must not wait for each other)."""
        t = self.now()
        with self.lock:
            waiting = {it["key"] for it in self.items if it["own"] and it["state"] == "waiting" and not it["after"]}
            self.open = {k: e for k, e in self.open.items() if t - e["at"] <= e["max"]}
            opened = [(e["why"], whose(k)) for k, e in self.open.items() if k != key and k not in waiting]
        for r in list(self.gw.runs.runs.values()):
            k = f"run:{r['id']}"
            if r["state"] in RUN_ACTIVE and k != key and k not in waiting:
                return ("an answer on the PC is waiting for a reply to its question" if r["state"] == "waiting"
                        else "an answer is running on the PC"), str(r.get("key") or "")
        return opened[0] if opened else None

    def work(self, key: str = "") -> tuple[str, str] | None:
        """What uses the model now, in words, and whose it is ("" = nobody's), or None. `key`: the caller, whose own
        work doesn't count."""
        gw, t = self.gw, self.now()
        for name, job in (("a Lab test run", gw.lab_run), ("a Lab job that writes tests", gw.lab_gen)):
            if job is not None and job.state["state"] in LAB_BUSY:
                return f"{name} is going", ""
        with self.lock:
            writing = next((whose(k) for k in self.writing), "")
            just = next((whose(k) for k, at in self.last.items() if k != key and 0 <= t - at < QUIET), None)
        if gw.busy > 0:
            return "an answer is being written", writing
        if found := self._answers(key):
            return found
        if just is not None:
            return "an answer just used the model", just
        return None

    def sole(self, key: str) -> str | None:
        """Is it only the caller's own answer that uses the model? "own" = one of this page, "run:<id>" = one of the
        same person's on this PC. Then the page may stop it, so that its change goes through."""
        t = self.now()
        with self.lock:
            using = set(self.writing) | {k for k, e in self.open.items() if t - e["at"] <= e["max"]}
            if self.gw.busy > len(self.writing) or any(
                    j is not None and j.state["state"] in LAB_BUSY for j in (self.gw.lab_run, self.gw.lab_gen)):
                return None
        runs = {f"run:{r['id']}": str(r.get("key") or "") for r in list(self.gw.runs.runs.values()) if r["state"] in RUN_ACTIVE}
        using |= set(runs)
        if len(using) != 1:
            return None
        k = using.pop()
        return "own" if k == key else k if k in runs and runs[k] == whose(key) else None

    def others(self) -> str | None:
        """What the Lab waits for, in words: an answer being written, or one between its steps."""
        return (self.answers() or (None,))[0]

    def answers(self) -> tuple[str, str] | None:
        """The same with whose it is."""
        with self.lock:
            writing = next((whose(k) for k in self.writing), "")
        return ("an answer is being written", writing) if self.gw.busy > 0 else self._answers()

    # ------------------------------------------------------------------ the queue

    def add(self, kind: str, apply, *, key: str, person: str, profile: str | None = None, own: bool = False,
            run_id: str = "", lasts: bool = False, more: dict | None = None) -> dict:
        """Queue a change. `apply(item)` does it (blocking) and raises when it fails. A new change replaces the same
        caller's waiting one; there is only ever one waiting resource change. `own`: it is the next step of the
        caller's answer, so that answer doesn't block it, and it is dropped when the answer is over or its page gone.
        `lasts`: except that it stays (putting the model back after a chain), also when the page's next step comes."""
        item = {"id": "s" + secrets.token_hex(6), "kind": kind, "apply": apply, "key": key, "person": person,
                "profile": profile, "own": own, "run_id": run_id, "since": self.now(), "why": "", "by": "", "state": "waiting",
                "lasts": lasts, "now": False, "after": False, "only": None, **(more or {})}
        with self.lock:
            # its answer is already over (the two messages came the other way round): not under the page's next one
            item["after"] = lasts and not key.startswith("run:") and key not in self.open
            self.errors.pop(key, None)
            if not own and (self.open.get(key) or {}).get("hold"):
                del self.open[key]  # they want another one: no need to keep the last one for them
            for x in [x for x in self.items if x["state"] == "waiting" and x["kind"] == kind
                      and (kind == "resources" or x["key"] == key)]:
                if x["lasts"] and own and not lasts:
                    x["after"] = True
                else:
                    self._drop(x, "replaced")
            self.items.append(item)
        self._ensure()
        return item

    def _result(self, x: dict, state: str, error: str | None = None) -> dict:
        r = {"state": state, "profile": x["profile"], "why": "", "since": self.now(), "error": error,
             "kind": x["kind"], "id": x["id"], "key": x["key"], "person": x["person"], "own": x.get("own", False)}
        self.results[x["id"]] = r
        while len(self.results) > KEEP:
            self.results.pop(next(iter(self.results)))
        return r

    def _drop(self, x: dict, state: str) -> None:
        self.items.remove(x)
        self._result(x, state)
        if state == "cancelled":
            self._unhold(x["key"])

    def done_now(self, kind: str, *, key: str, person: str, profile: str | None) -> str:
        """A request that needed no waiting still gets an id with a result."""
        with self.lock:
            return self._result({"id": "s" + secrets.token_hex(6), "kind": kind, "profile": profile, "key": key,
                                 "person": person}, "done")["id"]

    def next_step(self, key: str) -> None:
        """The caller's answer goes on with another step: an older step that waits isn't wanted any more; the profile
        to put back is kept for when this answer is over too."""
        with self.lock:
            for x in [x for x in self.items if x["state"] == "waiting" and x["kind"] == "profile" and x["key"] == key]:
                if x["lasts"]:
                    x["after"] = True
                else:
                    self._drop(x, "replaced")

    def put_back(self, key: str) -> dict | None:
        """The caller's put-back that still waits."""
        with self.lock:
            return next((x for x in self.items if x["lasts"] and x["key"] == key and x["state"] == "waiting"), None)

    def moved(self, key: str, was: str | None, now: str) -> None:
        """A step of this caller changed the active profile: what waits to be put back is still wanted."""
        with self.lock:
            for x in self.items:
                if x["lasts"] and x["key"] == key and x.get("left") == was:
                    x["left"] = now

    def plain_switch(self, key: str) -> None:
        """The caller switched without waiting: their older waiting switch is no longer wanted."""
        with self.lock:
            for x in [x for x in self.items if x["state"] == "waiting" and x["kind"] == "profile" and x["key"] == key]:
                self._drop(x, "replaced")

    def loaded(self) -> None:
        """A model loaded fine: old failures are no news any more (each stays under its own id)."""
        with self.lock:
            self.errors.clear()

    def cancel(self, key: str = "", person: str = "", admin: bool = False, id: str = "", kind: str = "profile") -> bool:
        """Drop a waiting change. Without an id: the caller's own (this page's or run's), else what the same person
        chose on another page. With an id: that one, when it is the caller's or the same person's; someone else's only
        for an admin (PermissionError otherwise)."""
        with self.lock:
            if gone := self.errors.get(key) or self._mine(list(self.errors.values()), key, person):
                self.errors.pop(gone["key"], None)
            waiting = [x for x in self.items if x["state"] == "waiting"]
            pick = next((x for x in waiting if x["id"] == id), None) if id else \
                self._mine([x for x in waiting if x["kind"] == kind], key, person)
            if pick is None:
                return False
            mine = pick["key"] == key or (pick["person"] == person and not key.startswith("run:"))
            if not mine and not admin:
                raise PermissionError("that change was asked for by someone else")
            self._drop(pick, "cancelled")
            return True

    def apply_now(self, id: str, confirm: bool = False) -> dict | None:
        """For an admin: don't wait any longer. None = no such waiting change; else {"interrupts", "by"} as long as it
        isn't confirmed that this cuts off what uses the model, {} once it is on its way."""
        with self.lock:
            x = next((x for x in self.items if x["id"] == id and x["state"] == "waiting"), None)
        if x is None:
            return None
        found = self.work(x["key"] if x["own"] else "")
        if found and not confirm:
            return {"interrupts": found[0], "by": found[1]}
        x["now"] = True
        return {}

    def waiting(self) -> list[dict]:
        """For an admin's status: everything that waits, who asked, what for, and whose answer is in the way."""
        with self.lock:
            return [{k: x[k] for k in ("id", "kind", "profile", "person", "why", "by", "since")}
                    for x in self.items if x["state"] == "waiting"]

    def step(self) -> dict | None:
        """One pass: apply the first change nothing stands in the way of. Returns it, or None."""
        gw = self.gw
        with self.lock:
            t = self.now()
            for x in [x for x in self.items if x["own"] and not x["lasts"] and x["state"] == "waiting"]:
                e = self.open.get(x["key"])
                if not x["run_id"] and (e is None or t - e["at"] > e["max"]):
                    self._drop(x, "cancelled")  # its page stopped, or hasn't been heard of for too long
                    continue
                r = gw.runs.runs.get(x["run_id"]) if x["run_id"] else None
                if x["run_id"] and (r is None or r["state"] not in RUN_ACTIVE or r["stop"]):
                    self._drop(x, "cancelled")  # that answer was stopped or ended: nobody needs it any more
            todo = [x for x in self.items if x["state"] == "waiting"]
        for x in todo:
            me = x["key"] if x["own"] and not x["after"] else ""  # whose work doesn't count
            why = ("a model is loading", "") if gw.switch_busy() else None if x["now"] else self.work(me)
            if not why and x["after"] and not x["now"]:
                with self.lock:
                    if any(y["key"] == x["key"] and y["own"] and not y["lasts"] for y in self.items):
                        why = ("the next step of that answer comes first", "")
            if not why:
                sw = gw.claim_switch(x["profile"], x["now"])  # from here on new requests are told the model is loading
                if sw is None:
                    why = ("an answer is being written", "")
            if why:
                x["why"], x["by"] = why
                x["only"] = self.sole(x["key"]) if x["kind"] == "profile" and not x["own"] else None
                if x["only"]:
                    x["why"] = "your own answer is still going"
                continue
            with self.lock:
                # cancelled in this very moment, or someone got the model for their answer (hold) just before the claim
                if x not in self.items or not x["now"] and self._answers(me):
                    sw["done"] = True
                    gw.switching = None
                    continue
                x.update(state="loading", why="")
            try:
                x["apply"](x)
                failed = None
            except Exception as e:  # noqa: BLE001  (shown to the person)
                failed = sw["error"] = str(e) or type(e).__name__
            with self.lock:
                if failed is None:
                    self.errors.clear()
                    # before the next one in the queue may look; not for a page that stopped its answer meanwhile
                    if x["kind"] == "profile" and not x["lasts"] and (not x["own"] or x["run_id"] or x["key"] in self.open):
                        self.hold(x["key"], BEAT_MAX if x["own"] else HOLD)
                self.items.remove(x)
                r = self._result(x, "done" if failed is None else "error", failed)
                if failed is not None:
                    self.errors[x["key"]] = r
                    self._unhold(x["key"])
                sw["done"] = True
            return x
        return None

    def _ensure(self) -> None:
        with self.lock:
            if self._thread and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._loop, daemon=True, name="switch-queue")
            self._thread.start()

    def _loop(self) -> None:
        while not self.gw.exiting:
            try:
                did = self.step()
            except Exception as e:  # noqa: BLE001  (never leave a waiting change without its worker)
                print(f"switch queue: {type(e).__name__}: {e}", flush=True)
                did = None
            with self.lock:
                if not self.items:
                    self._thread = None
                    return
            if not did:
                time.sleep(POLL)

    # ------------------------------------------------------------------ for /api/status

    def back_to(self) -> str | None:
        """The profile that is put back after a chain, as long as that hasn't happened: whoever asks something now means
        that one, not the model the chain left. None once someone chose another profile. Told to everyone, runs too."""
        with self.lock:
            x = next((x for x in reversed(self.items) if x["lasts"]), None)
        if x is None:
            return None
        return x["profile"] if self.gw.ctl.read_state().get("profile") in (x.get("left"), x["profile"]) else None

    @staticmethod
    def _mine(found: list[dict], key: str, person: str) -> dict | None:
        """The caller's own change (a put-back comes last); else one the same person chose on another page, which has
        been closed or loaded again since, or is on another device. Steps of an answer belong to their page only."""
        own = sorted((x for x in found if x["key"] == key), key=lambda x: x.get("lasts", False))
        if own or key.startswith("run:"):
            return own[0] if own else None
        return next((x for x in found if x["person"] == person and not x["own"] and x["kind"] == "profile"
                     and not x["key"].startswith("run:")), None)

    def view(self, key: str = "", person: str = "", id: str = "") -> dict | None:
        """{"state", "profile", "why", "since", "error", "kind", "id", "mine"} or None.
        With an id: that request, "waiting", "loading", "done", "error", "cancelled", "replaced" or "gone" (not known).
        Without: the caller's own change ("waiting" or "loading", also one the same person made on another page), or
        how it failed; else a load that is going for someone else ("mine": false; not told to a run). Never what
        someone else waits for. "only": it waits for nothing but the page's own answer (sole)."""
        def out(x):
            return {**{k: x[k] for k in ("state", "profile", "why", "since", "kind", "id")}, "error": x.get("error"),
                    "mine": x["key"] == key or x is mine, "only": x.get("only") if x["key"] == key else None}
        mine = None
        with self.lock:
            if id:
                x = next((x for x in self.items if x["id"] == id), None) or self.results.get(id)
                if x is None or not (x["key"] == key or (x["person"] == person and not key.startswith("run:"))):
                    return {"state": "gone", "profile": None, "why": "", "since": None, "error": None, "kind": None,
                            "id": id, "mine": False}
                return out(x)
            mine = self._mine(self.items, key, person) or self.errors.get(key) \
                or self._mine(list(self.errors.values()), key, person)
            going = next((x for x in self.items if x["state"] == "loading"), None)
        if mine or key.startswith("run:"):
            return out(mine) if mine else None
        if going:
            return out(going)
        sw = self.gw.switching
        if sw and not sw.get("done"):
            return {"state": "loading", "profile": sw.get("profile"), "why": "", "since": sw["since"], "error": None,
                    "kind": "profile", "id": None, "mine": False}
        return None
