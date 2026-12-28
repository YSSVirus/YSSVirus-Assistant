"""Chains: saved lists of steps in which one local AI hands its work to the next (Plan -> Code -> Security check).

This module only stores and checks them; the app runs them (web/js/steps.js). It also keeps two related settings:
`calls` (may the assistant call other AIs and run chains by itself; starts off) and `improve` (the prompt helper).

Everything is in data/chains.json. Each change:
  1. names the version it was made from, so two devices can't overwrite each other (Stale),
  2. is checked in full before anything is written,
  3. copies the old file to data/chain-backups/ first (never deleted; a deleted chain is still in there),
  4. replaces the file in one go.
A file that can't be understood is set aside under a dated name, never overwritten, and the ready-made chains are used.

Standard library only.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

import atomic

MAX_CHAINS = 50
MAX_STEPS = 12
MAX_CHAIN_NAME = 60
MAX_STEP_NAME = 40
MAX_INSTRUCTIONS = 8000
MAX_PROFILES = 100
KINDS = ("work", "check")
TOOLS = ("all", "read", "none")
FOUND = ("fix", "report", "ask")
MODES = ("show", "straight")
GETS = {"request": True, "plan": False, "previous": True}
# What keeps a chain from going on and on. Nothing does unless the person sets it (the owner's choice, 2026-12-22).
# minutes, for each step: 0 = no limit (a step's own `minutes` goes first).
# retries: how often a step that ran out of time or failed is tried again by itself, after `wait` seconds: -1 = no limit, 0 = never.
# repeats, 0 = no limit: extra runs in the whole chain (a fix with its new check, a check that looks again, a try by itself: one each).
LIMITS = {"minutes": (0, 0, 1440, "the time limit for each step"), "retries": (-1, -1, 100, "how often it tries again by itself"),
          "wait": (30, 0, 86400, "the wait before trying again"), "repeats": (0, 0, 1000, "the repeats in the whole chain")}
ID = re.compile(r"^[a-z0-9_-]{1,40}$")

CALLS = {"on": False, "default": False, "profiles": [], "max": 8, "reload": True}
IMPROVE = {"new_chats": False, "mode": "show", "profile": "", "instructions": ""}


class ChainError(Exception):
    """Something the person should hear about; `status` is the HTTP answer."""

    def __init__(self, message: str, status: int = 400, code: str = "bad_request"):
        super().__init__(message)
        self.status, self.code = status, code


class Stale(ChainError):
    def __init__(self):
        super().__init__("the chains were changed somewhere else in the meantime, so nothing was saved. "
                         "Look at the current ones and make your change again.", 409, "stale")


# ----------------------------------------------------------------------------- the ready-made chains

PLAN = """Make a plan for this task. Don't do the work yourself: another AI will, and all it gets is the request and your plan.

First look at the files that matter, if there are any. Then write:
1. Goal: what has to be true at the end, in one or two sentences.
2. What is there now: the files, functions and settings involved, with exact names and paths.
3. Steps: a short numbered list in the order to do them. Say which file each step changes and how.
4. Watch out for: special cases, things that must keep working, and anything you had to assume.
5. Done when: how to check that it works.

Keep it short and exact. Copy names, paths and numbers literally. If something is unclear, choose the simplest reading and say so."""

CODE = """Do what the request asks, and follow the plan if you were given one. If the plan is wrong somewhere, do what is right and say what you changed.

Look at a file before you change it. Change only what the task needs and keep the existing style. Write complete, working code: no placeholders and nothing left for later. Run or test the result when you can.

Finish with a short report: the files you made or changed (full paths), what each change does, how you tested it, and anything that isn't done or that you couldn't check."""

SECURITY = """Check the work from the step before for security problems. Read the files it made or changed; don't rely on its description.

Look for:
- input that is trusted without checks: commands, SQL, HTML or file paths built from it
- missing or wrong checks of who may do or see something
- passwords, keys or personal data in code, logs, error messages or addresses
- files, ports or services open to more people than needed
- unsafe defaults, outdated or home-made encryption, and errors that are silently ignored
- ways to crash it or fill the memory or disk with odd or very large input

Only count problems that are really there and matter for how this will be used. For each one say where it is, how it could be misused and the smallest change that fixes it. Style and taste don't count."""

DO = """Carry out the plan you were given for this request, step by step. If the plan is wrong somewhere, do what is right and say what you changed.

Finish with the result the person asked for, then say in a few lines what you did, what you checked and what is still open."""


def _step(sid: str, name: str, profile: str, instructions: str, **over) -> dict:
    return {"id": sid, "name": name, "on": True, "kind": "work", "profile": profile, "instructions": instructions,
            "tools": "all", "gets": {"request": True, "plan": False, "previous": False}, "pause": False,
            "found": "fix", "rounds": 0, "minutes": 0, "fixer": "", **over}


def ready_made() -> list[dict]:
    """The chains the app comes with (fresh copies; editable like any other)."""
    plan = _step("plan", "Plan", "max", PLAN, tools="read")
    with_plan = {"request": True, "plan": True, "previous": False}
    security = _step("security", "Security", "security", SECURITY, kind="check", tools="read",
                     gets={"request": True, "plan": False, "previous": True})
    out = copy.deepcopy([
        {"id": "plan-code-security", "name": "Plan, Code, Security", "on": True, "ready": True,
         "steps": [plan, _step("code", "Code", "code", CODE, gets=with_plan), security]},
        {"id": "code-security", "name": "Code, Security", "on": True, "ready": True,
         "steps": [_step("code", "Code", "code", CODE), security]},
        {"id": "plan-do", "name": "Plan, Do", "on": True, "ready": True,
         "steps": [plan, _step("do", "Do", "", DO, gets=with_plan)]},
    ])
    return [{**c, "limits": {k: x[0] for k, x in LIMITS.items()}, "improve": "chat"} for c in out]


READY_IDS = tuple(c["id"] for c in ready_made())


# ----------------------------------------------------------------------------- checking

def _text(v, what: str, limit: int, line: bool = False, need: bool = False) -> str:
    if v is None:
        v = ""
    if not isinstance(v, str):
        raise ChainError(f"{what} must be text")
    try:
        v.encode("utf-8")
    except UnicodeEncodeError:
        raise ChainError(f"{what} has characters that can't be saved") from None
    v = " ".join(v.split()) if line else v.replace("\r\n", "\n")
    if need and not v.strip():
        raise ChainError(f"{what} is needed")
    if len(v) > limit:
        raise ChainError(f"{what} is longer than {limit:,} characters")
    return v


def _bool(d: dict, key: str, default: bool, what: str) -> bool:
    v = d.get(key, default)
    if not isinstance(v, bool):
        raise ChainError(f"{what} must be on or off")
    return v


def _int(d: dict, key: str, default: int, lo: int, hi: int, what: str) -> int:
    v = d.get(key, default)
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ChainError(f"{what} must be a whole number from {lo} to {hi}")
    return v


def _one_of(d: dict, key: str, choices: tuple, what: str) -> str:
    v = d.get(key, choices[0])
    if v not in choices:
        raise ChainError(f"{what} must be one of: {', '.join(choices)}")
    return v


def _id(v, what: str) -> str:
    if not isinstance(v, str) or not ID.match(v):
        raise ChainError(f"{what} isn't a valid id")
    return v


def clean_step(s, n: int) -> dict:
    if not isinstance(s, dict):
        raise ChainError(f"step {n} isn't a step")
    name = _text(s.get("name"), f"step {n}: a name", MAX_STEP_NAME, line=True, need=True)
    at = f"step {n} ({name})"
    gets = s.get("gets", {})
    if not isinstance(gets, dict):
        raise ChainError(f"{at}: what it receives isn't valid")
    kind = _one_of(s, "kind", KINDS, f"{at}: the kind")
    fixer = s.get("fixer") or ""
    return {"id": _id(s["id"], f"{at}: its id") if s.get("id") else f"s{uuid.uuid4().hex[:10]}",
            "name": name, "on": _bool(s, "on", True, f"{at}: on"), "kind": kind,
            "profile": _text(s.get("profile"), f"{at}: the profile", 80, line=True),
            "instructions": _text(s.get("instructions"), f"{at}: the instructions", MAX_INSTRUCTIONS),
            "tools": _one_of(s, "tools", TOOLS, f"{at}: what it may do"),
            "gets": {k: _bool(gets, k, v, f"{at}: what it receives") for k, v in GETS.items()},
            "pause": _bool(s, "pause", False, f"{at}: the pause"),
            "found": _one_of(s, "found", FOUND, f"{at}: what happens with problems"),
            "rounds": _int(s, "rounds", 0, 0, 100, f"{at}: the number of rounds"),
            "minutes": _int(s, "minutes", 0, *LIMITS["minutes"][1:3], f"{at}: its time limit in minutes"),
            "fixer": _id(fixer, f"{at}: the step that fixes") if fixer and kind == "check" else ""}


# Does the prompt helper rewrite the message before the first step? chat = as the chat is set.
IMPROVE_FIRST = ("chat", "on", "off")


def clean_limits(v) -> dict:
    v = {} if v is None else v
    if not isinstance(v, dict):
        raise ChainError("the chain's limits aren't valid")
    return {k: _int(v, k, start, lo, hi, what) for k, (start, lo, hi, what) in LIMITS.items()}


def clean_chain(c, cid: str, ready: bool) -> dict:
    """The chain with every field checked and nothing else in it."""
    if not isinstance(c, dict):
        raise ChainError("that isn't a chain")
    name = _text(c.get("name"), "a name for the chain", MAX_CHAIN_NAME, line=True, need=True)
    raw = c.get("steps")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_STEPS:
        raise ChainError(f"a chain needs 1 to {MAX_STEPS} steps")
    steps, work = [], []
    for n, s in enumerate(raw, 1):
        s = clean_step(s, n)
        if any(s["id"] == x["id"] for x in steps):
            raise ChainError(f"step {n} ({s['name']}) has the same id as another step")
        if s["fixer"] and s["fixer"] not in work:
            raise ChainError(f"step {n} ({s['name']}): the step that fixes must be a work step that comes before it")
        if s["kind"] == "check" and s["found"] == "fix" and not work:
            raise ChainError(f"step {n} ({s['name']}): no work step comes before this check, so nothing could fix what it "
                             "finds. Put one before it, or choose to only report.")
        if s["kind"] == "work":
            work.append(s["id"])
        steps.append(s)
    return {"id": cid, "name": name, "on": _bool(c, "on", True, "on"), "ready": ready, "steps": steps,
            "limits": clean_limits(c.get("limits")),
            "improve": _one_of(c, "improve", IMPROVE_FIRST, "improving the message first")}


def clean_calls(c) -> dict:
    if not isinstance(c, dict):
        raise ChainError("those settings aren't valid")
    names = c.get("profiles", [])
    if not isinstance(names, list) or len(names) > MAX_PROFILES:
        raise ChainError("the allowed profiles must be a list")
    names = [_text(p, "a profile name", 80, line=True, need=True) for p in names]
    on = _bool(c, "on", False, "calling other AIs")
    # default: whether a chat starts with sub-agents (ask_model) on; each chat can switch them itself. Settings saved before
    # v90 had no such switch, and every chat had them while calling was on, so that stays so.
    return {"on": on, "default": _bool(c, "default", on, "sub-agents in new chats"), "profiles": list(dict.fromkeys(names)),
            "max": _int(c, "max", CALLS["max"], 1, 50, "the number of calls"),
            "reload": _bool(c, "reload", True, "loading the first model again")}


def clean_improve(c) -> dict:
    if not isinstance(c, dict):
        raise ChainError("those settings aren't valid")
    return {"new_chats": _bool(c, "new_chats", False, "improving prompts in new chats"),
            "mode": _one_of(c, "mode", MODES, "how to send"),
            "profile": _text(c.get("profile"), "the profile", 80, line=True),
            "instructions": _text(c.get("instructions"), "the instructions", MAX_INSTRUCTIONS)}


def _name_key(name: str) -> str:
    return name.casefold()


def clean_state(raw) -> dict:
    """A whole chains.json, checked (raises ChainError when it can't be used)."""
    if not isinstance(raw, dict) or not isinstance(raw.get("chains"), list) or len(raw["chains"]) > MAX_CHAINS:
        raise ChainError("not a chains file")
    out, ids, names = [], set(), set()
    for c in raw["chains"]:
        cid = _id(c.get("id") if isinstance(c, dict) else None, "a chain's id")
        if "limits" not in c and isinstance(c.get("steps"), list):  # from before v64: 5 rounds was only where it started
            c = {**c, "steps": [{**s, "rounds": 0} if isinstance(s, dict) and s.get("rounds") == 5 else s for s in c["steps"]]}
        c = clean_chain(c, cid, cid in READY_IDS)
        if cid in ids or _name_key(c["name"]) in names:
            raise ChainError("two chains have the same id or name")
        ids.add(cid)
        names.add(_name_key(c["name"]))
        out.append(c)
    return {"version": _int(raw, "version", -1, 0, 2**53 - 1, "the version"), "chains": out,
            "calls": clean_calls(raw.get("calls", {})), "improve": clean_improve(raw.get("improve", {})),
            "notice": _text(raw.get("notice"), "the notice", 1000)}


# ----------------------------------------------------------------------------- storage

class Chains:
    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "chains.json"
        self.backups = Path(data_dir) / "chain-backups"
        self.lock = threading.RLock()

    def load(self) -> dict:
        """The current state. No file yet: the ready-made chains, version 0. A broken file is set aside first."""
        with self.lock:
            fresh = {"version": 0, "chains": ready_made(), "calls": {**CALLS, "profiles": []}, "improve": dict(IMPROVE),
                     "notice": ""}
            try:
                data = self.path.read_bytes()
            except FileNotFoundError:
                return fresh
            except OSError as e:  # locked or no access: say so, and never treat it as empty
                raise ChainError(f"the chains can't be read right now ({e.strerror or e})", 503, "unreadable") from None
            try:
                return clean_state(json.loads(data.decode("utf-8-sig")))
            except (ValueError, ChainError, RecursionError) as e:
                why = str(e) if isinstance(e, ChainError) else "it isn't valid JSON"
            aside = self._free("chains.bad", self.path.parent)
            try:
                os.replace(self.path, aside)
            except OSError as e:
                raise ChainError(f"data/chains.json can't be used ({why}) and couldn't be set aside "
                                 f"({e.strerror or e}). Nothing was changed.", 503, "unreadable") from None
            # a version no open page can have, so nothing based on the old file is saved over this
            fresh["version"] = int(time.time())
            fresh["notice"] = (f"The saved chains couldn't be used ({why}), so the ready-made ones are shown. "
                               f"Your file is kept as data/{aside.name}.")
            self._write(fresh)
            return fresh

    @staticmethod
    def _free(stem: str, folder: Path) -> Path:
        stamp, n = time.strftime("%Y%m%d-%H%M%S"), 0
        while (p := folder / f"{stem}-{stamp}-{n:03d}.json").exists():
            n += 1
        return p

    def _write(self, state: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".chains.{uuid.uuid4().hex[:6]}.tmp")
        try:
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(state, ensure_ascii=False, indent=1))
                f.flush()
                os.fsync(f.fileno())
            for wait in (0.05, 0.1, 0.2, 0.4, None):
                try:
                    atomic.replace(tmp, self.path)
                    return
                except PermissionError:  # Windows: another program is reading the file for a moment
                    if wait is None:
                        raise
                    time.sleep(wait)
        finally:
            tmp.unlink(missing_ok=True)

    def _backup(self, state: dict) -> str:
        self.backups.mkdir(parents=True, exist_ok=True)
        dest = self._free("chains", self.backups)
        if self.path.exists():
            shutil.copy2(self.path, dest)
        else:  # nothing saved yet: keep what was shown
            dest.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        return dest.name

    def change(self, data: dict) -> dict:
        """One change from the app; returns the new state. Nothing is written when anything is wrong."""
        with self.lock:
            old = self.load()
            v = data.get("version")
            if isinstance(v, bool) or not isinstance(v, int):
                raise ChainError("the version this change is based on is missing")
            if v != old["version"]:
                raise Stale()
            new = copy.deepcopy(old)
            act = data.get("action")
            if act == "save":
                self._save(new["chains"], data.get("chain"))
            elif act == "delete":
                new["chains"].remove(self._find(new["chains"], data.get("id")))
            elif act == "calls":
                new["calls"] = clean_calls(data.get("calls"))
            elif act == "improve":
                new["improve"] = clean_improve(data.get("improve"))
            elif act == "restore_ready":
                self._restore(new["chains"], data.get("id"))
            else:
                raise ChainError("action must be save, delete, calls, improve or restore_ready")
            new["version"] = old["version"] + 1
            new["notice"] = ""
            try:
                self._backup(old)
                self._write(new)
            except OSError as e:
                raise ChainError(f"the change couldn't be saved ({e.strerror or e})", 500, "not_saved") from None
            return new

    @staticmethod
    def _find(chains: list[dict], cid) -> dict:
        c = next((c for c in chains if c["id"] == cid), None)
        if c is None:
            raise ChainError("that chain isn't there any more", 404, "not_found")
        return c

    def _save(self, chains: list[dict], c) -> None:
        if not isinstance(c, dict):
            raise ChainError("that isn't a chain")
        if c.get("id"):
            i = chains.index(self._find(chains, c["id"]))
            c = clean_chain(c, chains[i]["id"], chains[i]["ready"])
        else:
            if len(chains) >= MAX_CHAINS:
                raise ChainError(f"there can be at most {MAX_CHAINS} chains; delete one first")
            i = len(chains)
            c = clean_chain(c, f"c{uuid.uuid4().hex[:12]}", False)
        if any(_name_key(x["name"]) == _name_key(c["name"]) for x in chains if x["id"] != c["id"]):
            raise ChainError(f"there already is a chain called \"{c['name']}\"; choose another name")
        chains[i:i + 1] = [c]

    @staticmethod
    def _restore(chains: list[dict], cid) -> None:
        """Without an id: bring back the ready-made chains that were deleted (edited ones stay as they are).
        With an id: put that one back as it came."""
        ready = ready_made()
        if cid:
            ready = [c for c in ready if c["id"] == cid]
            if not ready:
                raise ChainError("that isn't a ready-made chain", 404, "not_found")
        for c in ready:
            i = next((i for i, x in enumerate(chains) if x["id"] == c["id"]), None)
            if i is not None and not cid:
                continue
            taken = {_name_key(x["name"]) for x in chains if x["id"] != c["id"]}
            base, n = c["name"], 2
            while _name_key(c["name"]) in taken:
                c["name"], n = f"{base} ({n})", n + 1
            if i is None:
                if len(chains) >= MAX_CHAINS:
                    raise ChainError(f"there can be at most {MAX_CHAINS} chains; delete one first")
                chains.append(c)
            else:
                chains[i] = c


# ----------------------------------------------------------------------------- for the gateway

def problems(state: dict, info: dict | None) -> list[dict]:
    """What wouldn't work now, in plain words. `info` is Gateway.profiles(); None = not known, so nothing to say."""
    if not info:
        return []
    profs, models = info["profiles"], info["models"]

    def why(name: str) -> str:
        if not name:
            return ""
        if name not in profs:
            return f"There is no profile called \"{name}\" on this PC."
        model = profs[name].get("model")
        return "" if (models.get(model) or {}).get("downloaded") else f"The model of profile \"{name}\" ({model}) isn't downloaded."

    out = [{"chain": c["id"], "step": s["id"], "text": w}
           for c in state["chains"] for s in c["steps"] if (w := why(s["profile"]))]
    out += [{"chain": c["id"], "step": "", "text": "Every step is off, so this chain does nothing."}
            for c in state["chains"] if not any(s["on"] for s in c["steps"])]
    out += [{"calls": True, "text": w} for p in state["calls"]["profiles"] if (w := why(p))]
    if w := why(state["improve"]["profile"]):
        out.append({"improve": True, "text": w})
    return out


def view(state: dict, can_edit: bool, info: dict | None) -> dict:
    """What GET and POST /api/chains answer."""
    return {"version": state["version"], "can_edit": can_edit, "chains": state["chains"], "calls": state["calls"],
            "improve": state["improve"], "problems": problems(state, info), "notice": state["notice"]}


def logged(data: dict) -> dict:
    """What the activity log keeps of a change: names and settings, never the instructions."""
    out = {k: data[k] for k in ("version", "id") if isinstance(data.get(k), (int, str))}
    c = data.get("chain")
    if isinstance(c, dict):
        out.update({k: c[k] for k in ("id", "on") if isinstance(c.get(k), (bool, str))})
        out["name"] = str(c.get("name") or "")[:MAX_CHAIN_NAME]
        if c.get("improve") in IMPROVE_FIRST:
            out["improve"] = c["improve"]
        if isinstance(c.get("limits"), dict):
            out["limits"] = {k: v for k, v in c["limits"].items() if k in LIMITS and isinstance(v, int)}
        if isinstance(c.get("steps"), list):
            out["steps"] = [str(s.get("name") or "")[:MAX_STEP_NAME] for s in c["steps"][:MAX_STEPS] if isinstance(s, dict)]
    for part in ("calls", "improve"):
        if isinstance(data.get(part), dict):
            out[part] = {k: v for k, v in data[part].items() if k in (*CALLS, *IMPROVE) and k != "instructions"}
    return out
