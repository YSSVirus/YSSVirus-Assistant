"""Test runs: run saved tests against several variants of the model, unattended, and keep everything. Stdlib only.

A run = one suite (tests × variants × repeats), frozen when it starts. Each cell (one variant, one test, one repeat)
is a brand-new conversation and a brand-new isolated box (boxtools.py), unless the suite says repeats continue each
other. Cells are run grouped by profile and resource settings (resources.py), so each model loads once per setting;
variants that share both (other prompt, temperature, preset version, LoRA scales ...) run back to back without a
reload. Each variant's resource settings are looked up once, when the run starts, and kept in the plan ("frozen"),
so editing a resource profile never changes a run, and running it again uses the same values. The model that was
loaded before the run is loaded again afterwards, with the owner's own settings, and only then is the run over.

Times: loading a model is never part of a test's time. A test's time is split into reading, writing, actions and
everything else, in whole milliseconds that add up exactly (cell_timing).

The agent loop here is a Python port of the app's (web/js/chat.js generate + runaway.js): stream an answer, run the
tool calls it asks for in the box, send the results back, repeat; with the same loop guards (cut-off actions,
runaway repetition, the same action with the same result, stuckCheck: warn once, then stop).

Everything is written under <data>/lab/runs/<run id>/ and never deleted:
  run.json                       the frozen plan + live state + summary per variant
  cells/<v>/<test>/<rep>/events.jsonl   every request, reasoning, answer, tool call and result, with timings
  cells/<v>/<test>/<rep>/result.json    final answer, stats, checks, judge, rating
  cells/<v>/<test>/<rep>/work/          the box's /work folder as the agent left it
"""
from __future__ import annotations

import copy
import csv
import base64
import hashlib
import http.client
import io
import json
import re
import statistics
import threading
import time
import uuid
from pathlib import Path

import boxtools
import checked
import labmemory
import showfiles
import lab
import resources
from labmemory import cut_message, part_text, write_part   # how much one call may write: the memory's rules

MAX_VARIANTS = 40   # after every ticked resource setting has been added
SAMPLE_EVERY = 1.0  # seconds between two looks at the PC during a test
MAX_CUTS = 3
CHECK_EVERY = 500
LOOP_WINDOW, LOOP_MAX_PERIOD, MAX_ACTION_CHARS = 3000, 400, 24000
STUCK_CYCLE_REPEATS, STUCK_CYCLE_MAX, STUCK_FAILS, STUCK_FAIL_WINDOW, STUCK_IDLE_ROUNDS = 3, 4, 3, 12, 25
TOOL_CUT = re.compile(r"parse tool call|tool call arguments", re.I)
JUDGE_SYSTEM = ("You grade an AI assistant's work on a task. Read the task, the rubric and what the assistant did, "
                "then reply with JSON only: {\"score\": <whole number 1-10>, \"reason\": \"<one or two sentences>\"}. "
                "10 = fully correct and well done, 1 = useless or wrong. Judge only what is shown.")
DEFAULT_RUBRIC = "Is the answer correct, complete and clearly explained? Did it use the tools sensibly?"


class RunError(Exception):
    pass


# =========================================================================== loop guards (port of runaway.js)

def loop_period(s: str, window: int = LOOP_WINDOW, max_period: int = LOOP_MAX_PERIOD) -> int:
    if not s or len(s) < window:
        return 0
    t = s[-window:]
    for p in range(1, max_period + 1):
        if t[-1] != t[-1 - p]:
            continue
        if t[p:] == t[:-p]:
            return p
    return 0


def check_runaway(reasoning: str = "", content: str = "", args: str = "", in_tool: bool = False,
                  max_chars: int = MAX_ACTION_CHARS) -> dict | None:
    if in_tool:
        p = loop_period(args) or loop_period(args[:-80])
        if p:
            return {"where": "tool", "chars": len(args), "period": p}
        if len(args) > max_chars:
            return {"where": "tool", "chars": len(args), "period": 0}
    p = loop_period(content)
    if p:
        return {"where": "answer", "chars": len(content), "period": p}
    p = loop_period(reasoning)
    if p:
        return {"where": "thinking", "chars": len(reasoning), "period": p}
    return None


def runaway_message(r: dict, path: str = "", part: dict | None = None) -> str:
    part = part or write_part()
    what = f" and {path} was not written" if path else ""
    if r["period"]:
        return (f"Not done yet: this action was paused after about {r['chars']} characters because you were typing the "
                f"same {'character' if r['period'] == 1 else str(r['period']) + '-character piece'} over and over, and you "
                f"can't count runs that long. Nothing was written yet{what}. If the same text is wanted many times, call "
                "write_file once with that piece as content and repeat set to the exact count. For patterned text use a "
                f"short command. If it wasn't meant to repeat, write the real content in parts of {part_text(part)}.")
    return (f"Error: this action was stopped after about {r['chars']} characters because one action may be at most "
            f"{part['max']} characters. Nothing was done{what}. Split it up: {part_text(part)} per call, the "
            "first part with write_file and each next part with append_file.")


def _path_in(raw: str) -> str:
    m = re.search(r'"path"\s*:\s*"((?:[^"\\]|\\.)*)"', raw or "")
    if not m:
        return ""
    try:
        return json.loads(f'"{m.group(1)}"')
    except ValueError:
        return m.group(1)


def call_key(c: dict) -> str:
    return f"{c['name']}\0{c.get('arguments') or ''}"


def same_output(o) -> str:
    """A result as the loop checks compare it: without the time in a backup copy's name (sameOutput in runaway.js)."""
    return re.sub(r"([\\/]tool-backups[\\/])\d{8}-\d{6}(-\d+(?=-))?", r"\1", str(o or ""))


def repeats_loop(rounds: list[dict], c: dict) -> bool:
    if len(rounds) < 2:
        return False
    a, b = rounds[-2:]

    def same(r):
        return len(r["calls"]) == 1 and call_key(r["calls"][0]) == call_key(c)
    return same(a) and same(b) and same_output(a["calls"][0].get("output")) == same_output(b["calls"][0].get("output"))


def _sig(r: dict) -> str:
    return "\2".join(sorted(f"{call_key(c)}\1{c.get('status', '')}\1{same_output(c.get('output'))}" for c in r.get("calls") or []))


def _failed(c: dict) -> bool:
    return c.get("status") == "error" or (c.get("exit_code") is not None and c.get("exit_code") != 0)


def stuck_check(rounds: list[dict], start: int = 0) -> dict | None:
    rs = [r for r in rounds[start:] if r.get("calls")]
    if len(rs) < 3:
        return None
    sigs = [_sig(r) for r in rs]
    for ln in range(1, STUCK_CYCLE_MAX + 1):
        need = ln * STUCK_CYCLE_REPEATS
        if len(sigs) < need:
            break
        tail = sigs[-need:]
        if all(s == tail[i % ln] for i, s in enumerate(tail)):
            return {"kind": "cycle", "detail": {"len": ln, "names": [c["name"] for r in rs[-ln:] for c in r["calls"]]}}
    counts: dict[str, int] = {}
    for r in rs[-STUCK_FAIL_WINDOW:]:
        for c in r["calls"]:
            if not _failed(c):
                continue
            k = f"{call_key(c)}\1{same_output(c.get('output'))}"
            counts[k] = counts.get(k, 0) + 1
            if counts[k] >= STUCK_FAILS:
                return {"kind": "failing", "detail": {"name": c["name"], "times": counts[k]}}
    if len(rs) >= STUCK_IDLE_ROUNDS:
        seen, idle = set(), 0
        for r in rs:
            keys = [f"{call_key(c)}\1{same_output(c.get('output'))}" for c in r["calls"]]
            idle = idle + 1 if all(k in seen for k in keys) else 0
            seen.update(keys)
        if idle >= STUCK_IDLE_ROUNDS:
            return {"kind": "idle", "detail": {"rounds": idle}}
    return None


def stuck_message(s: dict) -> str:
    d = s["detail"]
    if s["kind"] == "cycle":
        why = (f"the last {d['len'] * STUCK_CYCLE_REPEATS} rounds repeated the same "
               f"{'action' if d['len'] == 1 else str(d['len']) + ' rounds'} ({', '.join(dict.fromkeys(d['names']))}) "
               "with the same results")
    elif s["kind"] == "failing":
        why = f"{d['name']} failed {d['times']} times with exactly the same output"
    else:
        why = f"the last {d['rounds']} rounds only redid things you had already done, with the same results"
    return (f"Note from the app: you look stuck, because {why}. Doing the same again won't help. Stop and think about why "
            "it isn't working: read the error carefully, try a clearly different approach, or stop and say what is going "
            "wrong. If this keeps happening, the answer will be stopped.")


# =========================================================================== the engine

class Engine:
    """Talks to llama-server directly (127.0.0.1:engine_port). `load(profile, resources=None)` blocks until that
    profile's model is ready, with these frozen resource settings (`resolve(choice)` makes them; None = what the
    owner has active now); `report()` says what the loaded engine really got (resources.report); `idle()` says whether no person's answer is being
    written; `touch()` keeps the idle timer quiet; `waits_for()` says in words what keeps it from being idle.
    `right(profile, resources)`: was the engine that runs now started with exactly this (False = no)? `mark()` changes
    whenever it is loaded again, unloaded, or gets another priority. `later(profile)`: load it once nobody answers any
    more, after the run (False = that isn't possible here).
    `gpu`, `cpu` and `ram` read the PC during a test: resources.gpu, resources.cpu_times and aictl.ram_info
    ((total, free) in GB; None = not measured)."""

    def __init__(self, port: int, load, current=lambda: None, idle=lambda: True, touch=lambda: None,
                 waits_for=lambda: None, report=lambda: None, resolve=lambda choice: None,
                 ram=None, gpu=lambda: resources.gpu(), cpu=lambda: resources.cpu_times(),
                 right=lambda profile, res: None, mark=lambda: None, later=lambda profile: False):
        self.right, self.mark, self.later = right, mark, later
        self.ram, self.gpu, self.cpu = ram, gpu, cpu
        self.waits_for, self.report, self.resolve = waits_for, report, resolve
        self.port, self.load, self.current, self.idle, self.touch = int(port), load, current, idle, touch

    def complete(self, body: dict, timeout: float = 600) -> dict:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request("POST", "/v1/chat/completions", body=json.dumps({**body, "stream": False}),
                         headers={"Content-Type": "application/json"})
            r = conn.getresponse()
            data = r.read()
            if r.status != 200:
                raise RunError(f"engine answered {r.status}: {data[:300].decode('utf-8', 'replace')}")
            return json.loads(data)
        finally:
            conn.close()

    def n_ctx(self) -> int | None:
        """How much the loaded model can hold (one conversation), as the engine says it. None: it doesn't say."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("GET", "/props")
            r = conn.getresponse()
            data = r.read()
            return int(json.loads(data)["default_generation_settings"]["n_ctx"]) or None if r.status == 200 else None
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
            return None
        finally:
            conn.close()

    def stream(self, body: dict, stop: threading.Event, on_delta=None, timeout: float = 900,
               max_chars: int = MAX_ACTION_CHARS) -> dict:
        """One streamed round. Returns {content, reasoning, calls, timings, finish, cut, runaway, first_ms, start_ms,
        ms}: first_ms = the first text (thinking counts), start_ms = the first output of any kind (an action too)."""
        t0 = time.monotonic()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        out = {"content": "", "reasoning": "", "calls": [], "timings": None, "finish": None, "cut": None,
               "runaway": None, "first_ms": None, "start_ms": None, "ms": 0}
        calls: list[dict] = []
        try:
            conn.request("POST", "/v1/chat/completions",
                         body=json.dumps({**body, "stream": True, "timings_per_token": True}),
                         headers={"Content-Type": "application/json"})
            r = conn.getresponse()
            if r.status != 200:
                msg = r.read()[:600].decode("utf-8", "replace")
                if TOOL_CUT.search(msg):
                    out["cut"] = msg
                    return out
                raise RunError(f"engine answered {r.status}: {msg}")
            buf, next_check = b"", CHECK_EVERY
            while True:
                if stop.is_set():
                    out["stopped"] = True
                    break
                chunk = r.read1(65536) if hasattr(r, "read1") else r.read(4096)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    line = line.decode("utf-8", "replace").strip()
                    if line.startswith("error:"):
                        line = 'data: {"error": ' + (line[6:].strip() or "{}") + "}"
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data or data == "[DONE]":
                        continue
                    try:
                        j = json.loads(data)
                    except ValueError:
                        continue
                    if j.get("error"):
                        e = j["error"]
                        msg = e.get("message") if isinstance(e, dict) else str(e)
                        if TOOL_CUT.search(msg or ""):
                            out["cut"] = msg
                            continue
                        raise RunError(f"engine error: {msg}")
                    if j.get("timings"):
                        out["timings"] = j["timings"]
                    ch = (j.get("choices") or [None])[0]
                    if not ch:
                        continue
                    if ch.get("finish_reason"):
                        out["finish"] = ch["finish_reason"]
                    d = ch.get("delta") or {}
                    if out["start_ms"] is None and (d.get("reasoning_content") or d.get("content") or d.get("tool_calls")):
                        out["start_ms"] = round((time.monotonic() - t0) * 1000)
                    if d.get("reasoning_content") or d.get("content"):
                        if out["first_ms"] is None:
                            out["first_ms"] = round((time.monotonic() - t0) * 1000)
                        out["reasoning"] += d.get("reasoning_content") or ""
                        out["content"] += d.get("content") or ""
                    for t in d.get("tool_calls") or []:
                        i = t.get("index", len(calls))
                        while len(calls) <= i:
                            calls.append({"id": "", "name": "", "arguments": ""})
                        c = calls[i]
                        if t.get("id"):
                            c["id"] = t["id"]
                        fn = t.get("function") or {}
                        c["name"] += fn.get("name") or ""
                        c["arguments"] += fn.get("arguments") or ""
                    if on_delta:
                        on_delta(out)
                size = len(out["content"]) + len(out["reasoning"]) + sum(len(c["arguments"]) for c in calls)
                if size >= next_check:
                    next_check = size + CHECK_EVERY
                    last = calls[-1] if calls else None
                    ra = check_runaway(out["reasoning"], out["content"], last["arguments"] if last else "", bool(last), max_chars)
                    if ra:
                        out["runaway"] = {**ra, "tool": dict(last) if last and ra["where"] == "tool" else None}
                        break
        finally:
            conn.close()  # closing the connection stops the generation (stop, runaway)
        out["calls"] = [{**c, "id": c["id"] or f"call_{uuid.uuid4().hex[:8]}"} for c in calls if c["name"]]
        out["ms"] = round((time.monotonic() - t0) * 1000)
        return out


# =========================================================================== one cell

class Cell:
    def __init__(self, run: "Run", vi: int, variant: dict, test_id: str, test: dict, rep: int):
        self.run, self.vi, self.variant, self.test_id, self.test, self.rep = run, vi, variant, test_id, test, rep
        self.key = f"{vi}/{test_id}/{rep}"
        self.dir = run.dir / "cells" / f"v{vi}" / test_id / f"r{rep}"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._ev = open(self.dir / "events.jsonl", "a", encoding="utf-8")

    def event(self, kind: str, **data) -> None:
        self._ev.write(json.dumps({"t": round(time.time(), 3), "kind": kind, **data}, ensure_ascii=False) + "\n")
        self._ev.flush()

    def close(self) -> None:
        self._ev.close()


def _usage(t: dict | None) -> tuple[int, int, float]:
    t = t or {}
    return int(t.get("prompt_n") or 0) + int(t.get("cache_n") or 0), int(t.get("predicted_n") or 0), \
        float(t.get("predicted_per_second") or 0)


def round_split(res: dict | None, wall: float) -> dict:
    """One request of `wall` seconds: how long the engine read and wrote (its own timings when it sent them, else from
    the first output), never more than the request took. `read_raw`/`write_raw` are the engine's own, for speeds."""
    res = res or {}
    t, total, start = res.get("timings") or {}, wall * 1000, res.get("start_ms")
    raw_read, raw_write = t.get("prompt_ms"), t.get("predicted_ms")
    read = raw_read if raw_read is not None else (start or 0)
    write = raw_write if raw_write is not None else (total - start if start is not None else 0)
    read = min(max(0.0, read), total)
    return {"read": read, "write": min(max(0.0, write), total - read), "read_raw": raw_read, "write_raw": raw_write,
            "tokens": (t.get("prompt_n"), t.get("cache_n"), t.get("predicted_n")), "first_ms": res.get("first_ms")}


def cell_timing(times: list[dict], began: float, total: float, box: float = 0) -> dict:
    """A test's time in whole milliseconds. `times`: the rounds ({"at" (wall clock), "after" (seconds since the test
    started), "took" (seconds, actions included), "act" (seconds), "calls", ... round_split}). Every part is rounded
    down and "other" is what is left, so the parts always add up to the total, per round and for the whole test."""
    rounds = []
    for t in times:
        r = {"started": round(t["at"], 3), "finished": round(t["at"] + t["took"], 3), "total_ms": round(t["took"] * 1000),
             "read_ms": int(t["read"]), "write_ms": int(t["write"]), "actions_ms": int(t["act"] * 1000)}
        r["other_ms"] = r["total_ms"] - r["read_ms"] - r["write_ms"] - r["actions_ms"]
        r["read_tokens"], r["reused_tokens"], r["written_tokens"] = t["tokens"]
        r["actions"] = t["calls"]
        rounds.append(r)

    def add(key):
        xs = [r[key] for r in rounds if r[key] is not None]
        return sum(xs) if xs else None

    def speed(token_i, raw):
        xs = [(t["tokens"][token_i], t[raw]) for t in times if t["tokens"][token_i] and t[raw]]
        return round(sum(n for n, _ in xs) * 1000 / sum(ms for _, ms in xs), 2) if xs else None
    out = {"started": round(began, 3), "finished": round(began + total, 3), "total_ms": round(total * 1000)}
    for k in ("read_ms", "write_ms", "actions_ms"):
        out[k] = add(k) or 0
    out["other_ms"] = out["total_ms"] - out["read_ms"] - out["write_ms"] - out["actions_ms"]
    first = next((t for t in times if t["first_ms"] is not None), None)
    out["first_text_ms"] = round((first["after"] - times[0]["after"]) * 1000 + first["first_ms"]) if first else None
    out.update(read_tokens=add("read_tokens"), reused_tokens=add("reused_tokens"), written_tokens=add("written_tokens"),
               read_tps=speed(0, "read_raw"), write_tps=speed(2, "write_raw"), actions=add("actions") or 0,
               first_reused=rounds[0]["reused_tokens"] if rounds else None, box_ms=round(box * 1000), rounds=rounds)
    return out


class Sampler:
    """Looks at the PC about once a second while a test runs, in its own thread: graphics memory and load, free RAM.
    The processor's load is the difference between two readings, over the whole test. Each look also tells the idle
    timer that the model is in use: one long request sends nothing through the gateway, and the model would be
    unloaded in the middle of it. A reading that fails is left out, never the test's problem."""

    def __init__(self, engine: Engine, every: float = SAMPLE_EVERY):
        self.engine, self.every, self.done = engine, every, threading.Event()
        self.seen: list[tuple] = []
        self.result: dict | None = None
        self.thread = threading.Thread(target=self._loop, daemon=True, name="lab-sampler")

    @staticmethod
    def _read(fn):
        try:
            return fn() if fn else None
        except Exception:  # noqa: BLE001
            return None

    def start(self) -> "Sampler":
        self.cpu0 = self._read(self.engine.cpu)
        self.thread.start()
        return self

    def _loop(self) -> None:
        while True:
            self._read(self.engine.touch)
            self.seen.append((self._read(self.engine.gpu) or {}, (self._read(self.engine.ram) or (None, None))[1]))
            if self.done.wait(self.every):
                return

    def stop(self) -> dict:
        """End the thread and return what was seen (the same again when called twice)."""
        if self.result is not None:
            return self.result
        cpu1 = self._read(self.engine.cpu)
        self.done.set()
        self.thread.join(3)  # a reading that hangs ends the thread as soon as it returns
        seen = list(self.seen)

        def vals(key):
            return [g[key] for g, _ in seen if g.get(key) is not None]
        rams = [r for _, r in seen if r is not None]
        cpu = None
        if self.cpu0 and cpu1 and cpu1[1] > self.cpu0[1]:
            cpu = round(100 * (cpu1[0] - self.cpu0[0]) / (cpu1[1] - self.cpu0[1]), 1)
        self.result = {"gpu_peak_mb": max(vals("used"), default=None), "gpu_total_mb": max(vals("total"), default=None),
                       "gpu_load": round(statistics.mean(vals("load")), 1) if vals("load") else None,
                       "ram_low_gb": round(min(rams), 2) if rams else None, "cpu_load": cpu, "samples": len(seen)}
        return self.result


def res_key(v: dict) -> str:
    """What a variant's model is loaded with, to compare: the frozen values, or its choice before the run started."""
    f = v.get("frozen")
    return json.dumps(f["settings"] if f else ["choice", v.get("resources") or "active"], sort_keys=True)


# =========================================================================== a run

class Run:
    """One execution of a plan. `plan` = {"suite": clean suite (with "id"), "tests": {id: clean test}} (frozen)."""

    def __init__(self, data_dir: Path, plan: dict, cfg: dict, engine: Engine, profile_info, by: str = "",
                 run_id: str | None = None, box_factory=None, clock=time.monotonic, now=time.time):
        self.clock, self.now = clock, now  # seconds for durations, and the time of day
        self.data_dir = Path(data_dir)
        self.plan = plan
        self.cfg = cfg
        self.engine = engine
        self.profile_info = profile_info  # name -> {"system", "temperature", "top_p", "loras": [...], "model"}
        self.by = by
        self.id = run_id or lab.new_id("run-")
        self.dir = lab.root(self.data_dir) / "runs" / self.id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.stop = threading.Event()
        self.paused = threading.Event()
        self.hurry = threading.Event()  # at the end: put the owner's model back now, whatever that cuts off
        self.leave = threading.Event()  # at the end: don't wait for that here, the run is over
        self.box_factory = box_factory or boxtools.Box
        self.boxes: set = set()
        self.state = {"id": self.id, "state": "queued", "phase": "", "by": by, "created": time.time(),
                      "started": None, "finished": None, "profile": None, "current": None, "done": 0,
                      "total": 0, "error": None, "restored": None, "before": None,
                      "restoring": None,  # while it waits to put the owner's model back: {profile, why, since}
                      "time": {"loading_ms": 0, "waiting_ms": 0, "paused_ms": 0, "judging_ms": 0},
                      "setups": [None] * len(plan["suite"]["variants"])}  # per variant: load time, what the engine got
        self.loaded: tuple[str, str] | None = None     # (profile, res_key) the engine has now, as far as this run knows
        self.failed: dict[tuple[str, str], str] = {}   # what wouldn't load -> why
        self.base: dict | None = None                  # the owner's own settings when the run started
        self.compares = False                          # do the variants differ in resource settings?
        self.cells: dict[str, dict] = {}
        self._lock = threading.Lock()

    # ---- bookkeeping

    def order(self) -> list[tuple[int, dict, str, int]]:
        """(variant index, variant, test id, repeat) grouped by profile and resources, in first-seen order."""
        s = self.plan["suite"]
        keys = [(v["profile"], res_key(v)) for v in s["variants"]]
        out = []
        for k in dict.fromkeys(keys):
            for vi, v in enumerate(s["variants"]):
                if keys[vi] != k:
                    continue
                for t in s["tests"]:
                    for rep in range(1, s["repeat"] + 1):
                        out.append((vi, v, t, rep))
        return out

    def snapshot(self) -> dict:
        with self._lock:
            return {**self.state, "plan": self.plan, "cells": dict(self.cells), "summary": summarize(self.plan, self.cells)}

    def save(self) -> None:
        lab.write_json(self.dir / "run.json", self.snapshot())

    def set(self, **kw) -> None:
        with self._lock:
            self.state.update(kw)
        self.save()

    # ---- the whole run

    def _spend(self, what: str, seconds: float) -> None:
        with self._lock:
            t = self.state["time"]
            self.state["time"] = {**t, what: t[what] + round(seconds * 1000)}

    def _setup(self, vi: int, **kw) -> None:
        with self._lock:
            xs = list(self.state["setups"])
            xs[vi] = {**(xs[vi] or {}), **kw}
            self.state["setups"] = xs

    def freeze(self) -> None:
        """Look up every variant's resource choice once and keep the exact values in the plan. A plan that is run again
        already has them. A choice that no longer exists is that variant's problem only."""
        plan = copy.deepcopy(self.plan)
        vs = plan["suite"]["variants"]
        try:
            self.base = self.engine.resolve("active")
        except Exception:  # noqa: BLE001  (loading says what is wrong)
            self.base = None
        for v in vs:
            if v.get("frozen"):
                continue
            try:
                f = self.engine.resolve(v.get("resources") or "active")
            except Exception as e:  # noqa: BLE001
                self.failed[(v["profile"], res_key(v))] = f"these resource settings can't be used: {e}"
                continue
            if not f:
                continue
            v["frozen"] = f
            if v.get("base_label"):  # with_resources named it before the profile's own label was known
                name = f"{v['base_label']} · {f['label'] if v.get('resources') else 'active now (' + f['label'] + ')'}"
                if name not in [x["label"] for x in vs]:
                    v["label"] = name
        self.compares = len({res_key(v) for v in vs}) > 1
        with self._lock:
            self.plan = plan

    def load(self, profile: str, res: dict | None, phase: str = "") -> float:
        """Load a model with these settings (None = the owner's own). Returns the seconds it took; raises if it won't."""
        with_ = f" ({res['label']})" if res and self.compares else ""
        self.set(phase=phase or f"loading {profile}{with_}", profile=profile, current=None)
        self.loaded = None
        t = self.clock()
        try:
            self.engine.load(profile, res)
        finally:
            took = self.clock() - t
            self._spend("loading_ms", took)
            self.set(phase="")
        self.loaded = (profile, res_key({"frozen": res}))
        return took

    def _get_ready(self, vi: int, v: dict) -> bool:
        """Have the variant's model loaded with its own settings. True when something was loaded for it just now."""
        want, loaded = (v["profile"], res_key(v)), False
        if want not in self.failed and (self.loaded != want or self.engine.current() != v["profile"] or self._wrong(v)):
            try:
                took = self.load(v["profile"], v.get("frozen"))
                self.loaded, loaded = want, True
                got = self._got()
                # "already": the engine was up with exactly these settings, so asking for them took no time
                already = bool(got and got.get("load_seconds") and took < got["load_seconds"] / 2)
                if self.state["setups"][vi] is None:
                    self._setup(vi, load_ms=round(took * 1000), already=already, got=got, error=None)
            except Exception as e:  # noqa: BLE001  the other variants still run
                self.failed[want] = f"couldn't load {v['profile']}: {e}"
        if self.state["setups"][vi] is None:
            why = self.failed.get(want)
            self._setup(vi, load_ms=None, already=False, got=None if why else self._got(), error=why, shared=not why)
        return loaded

    def _wrong(self, v: dict) -> str:
        """Asks the engine itself, not what this run remembers: "" when it runs with the variant's frozen settings."""
        try:
            ok = self.engine.right(v["profile"], v.get("frozen"))
        except Exception as e:  # noqa: BLE001
            return f"couldn't check what the model was loaded with: {e}"
        return "the model was loaded with other settings than this variant's" if ok is False else ""

    def _got(self) -> dict | None:
        try:
            return self.engine.report()
        except Exception:  # noqa: BLE001
            return None

    def execute(self) -> dict:
        self.set(state="running", started=self.now(), total=len(self.order()), before=self.engine.current())
        final, error = "done", None
        try:
            self.freeze()
            shared: dict[tuple[int, str], dict] = {}  # continuing repeats: (variant, test) -> {"messages", "box"}
            for vi, v, tid, rep in self.order():
                for _ in range(3):  # loading takes a while: a person may have started an answer meanwhile
                    self._wait_turn()
                    if self.stop.is_set() or not self._get_ready(vi, v):
                        break
                if self.stop.is_set():
                    break
                key = f"{vi}/{tid}/{rep}"
                why = self.failed.get((v["profile"], res_key(v)))
                self.set(current=key, phase="running")
                try:
                    wrong = "" if why else self._wrong(v)  # three tries weren't enough: something keeps changing it
                    res = self.skip_cell(vi, v, tid, rep, why or f"not run: {wrong}", bool(wrong)) if why or wrong \
                        else self.run_cell(vi, v, tid, rep, shared)
                except Exception as e:  # noqa: BLE001  one broken cell never ends the run
                    res = {"error": f"{type(e).__name__}: {e}", "passed": False}
                with self._lock:
                    self.cells[key] = res
                    self.state["done"] += 1
                self.save()
            for st in shared.values():
                if st.get("box"):
                    st["box"].close()
            if self.plan["suite"].get("judge", {}).get("on") and not self.stop.is_set():
                self.judge_all()
            final = "stopped" if self.stop.is_set() else "done"
        except Exception as e:  # noqa: BLE001
            final, error = "error", f"{type(e).__name__}: {e}"
        finally:
            for b in list(self.boxes):
                b.close()
            # the run stays "running" until the owner's model is back: until then nothing else may change the engine
            error = " ".join(x for x in (error, self._restore()) if x) or None
            self.set(state=final, error=error, phase="", current=None, finished=self.now())
        return self.snapshot()

    def _restore(self) -> str | None:
        """Load what was there before the run, with the owner's settings as they are now, also when only the settings
        differ. When nothing was loaded before, the last model stays, but not with a variant's settings.
        Returns what went wrong, if anything."""
        before = self.state["before"]
        if not self.state["profile"]:
            return None  # this run never loaded anything
        name = before or (self.loaded or (None,))[0]
        if not name:
            return None
        try:
            own = self.engine.resolve("active")
            if self.loaded != (name, res_key({"frozen": own})) or self.engine.current() != name \
                    or self._wrong({"profile": name, "frozen": own}):
                mark = self.engine.mark()
                self._wait_turn(name)  # never under a person's answer
                self.set(restoring=None)
                if self.engine.mark() != mark:  # an admin applied a waiting switch now, or unloaded it: that stays
                    return f"({name} wasn't loaded again: the model was changed or unloaded while this run waited)"
                if self.leave.is_set() and not self.hurry.is_set() and self.engine.later(name):
                    return f"({name} is loaded again as soon as nobody's answer needs the model)"
            self.load(name, None, f"loading {name} again")
            self.set(restored=before)
        except Exception as e:  # noqa: BLE001
            return f"(couldn't load {name} again: {e})"
        return None

    def _wait_turn(self, to: str = "") -> None:
        """Pause between cells while paused or while a person's answer is being written. `to`: at the end of the run,
        the profile to put back. The Stop that ended the tests doesn't count there and neither does Pause; `leave`
        and `hurry` do. What it waits for is in the state all the time."""
        since = self.now()
        while to or not self.stop.is_set():
            if to and (self.hurry.is_set() or self.leave.is_set()):
                return
            t = self.clock()
            if self.paused.is_set() and not to:
                what = "paused_ms"
                self.set(phase="paused")
            elif not self.engine.idle():
                what, why = "waiting_ms", self.engine.waits_for() or "a chat answer is being written"
                self.set(phase=f"waiting{f' to load {to} again' if to else ''}: {why}",
                         restoring={"profile": to, "why": why, "since": since} if to else None)
            else:
                return
            if to:
                for _ in range(4):
                    if not (self.leave.wait(0.25) or self.hurry.is_set()):
                        continue
                    break
            else:
                time.sleep(1)
            self._spend(what, self.clock() - t)

    # ---- one cell

    def settings(self, v: dict) -> dict:
        p = self.profile_info(v["profile"])
        preset = lab.preset(self.data_dir, v["profile"], v.get("preset_version"))
        return {"system": v.get("system", p.get("system", "")),
                "temperature": v.get("temperature", p.get("temperature")),
                "top_p": v.get("top_p", p.get("top_p")),
                "max_tokens": v.get("max_tokens"), "seed": v.get("seed"),
                "loras": v.get("loras"), "n_loras": len(p.get("loras") or []),
                "thinking": v.get("thinking"), "tools": v.get("tools", True), "memory": v.get("memory") is not False,
                "preset": preset, "preset_version": preset.get("v", 0), "model": p.get("model")}

    def skip_cell(self, vi: int, v: dict, tid: str, rep: int, why: str, invalid: bool = False) -> dict:
        """A test whose model wouldn't load, or never with the right settings: kept with the reason, like any other
        result."""
        cell = Cell(self, vi, v, tid, self.plan["tests"][tid], rep)
        t = self.now()
        result = {"variant": vi, "label": v["label"], "profile": v["profile"], "test": tid, "rep": rep, "not_loaded": True,
                  "error": why, "passed": False, "answer": "", "rounds": [], "checks": [], "stats": {}, "started": t, "finished": t}
        if invalid:
            del result["not_loaded"]
            result["invalid"] = why
        lab.write_json(cell.dir / "result.json", result)
        cell.event("error", message=why)
        cell.close()
        return compact(result)

    def run_cell(self, vi: int, v: dict, tid: str, rep: int, shared: dict) -> dict:
        test = self.plan["tests"][tid]
        cell = Cell(self, vi, v, tid, test, rep)
        s = self.settings(v)
        fresh = self.plan["suite"].get("fresh", True)
        st = shared.get((vi, tid)) if not fresh else None
        box, box_took = None, 0.0
        new_talk = st is None
        mark = self.engine.mark()
        sampler = Sampler(self.engine).start()
        t0, began = self.clock(), self.now()
        result = {"variant": vi, "label": v["label"], "profile": v["profile"], "test": tid, "rep": rep,
                  "model": s["model"], "preset_version": s["preset_version"], "started": began}
        try:
            if st is None:
                work = (cell.dir / "work") if fresh else (cell.dir.parent / "work-shared")
                st = {"mem": labmemory.Memory(s["memory"]), "box": None, "work": work}
                if test["tools"] and s["tools"]:
                    b = test["box"]
                    box = self.box_factory(work, network=b["network"], image=b["image"], memory=b["memory"], cpus=b["cpus"],
                                           **({"sites": b["sites"]} if b.get("sites") else {}))
                    for f in b["files"]:
                        dst = Path(work) / f["path"]
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        dst.write_text(f["content"], encoding="utf-8", newline="")
                    self.boxes.add(box)
                    box.stop, box.told = self.stop, lambda **what: cell.event("sandbox", **what)
                    if b.get("setup"):   # else it starts with the first command, if there ever is one
                        text, code = box.exec(b["setup"], 300)
                        if code != 0:
                            box.close()
                            raise boxtools.BoxError(f"preparing the box failed: {text[-300:]}")
                    cell.event("box", name=box.name, image=box.image, network=box.network)   # its files are in place
                    st["box"] = box
                    box_took = self.clock() - t0
                if not fresh:
                    shared[(vi, tid)] = st
            box, mem = st["box"], st["mem"]
            started = getattr(box, "spent", 0.0)
            if box and not new_talk:   # one that goes on from the try before
                box.told = lambda **what: cell.event("sandbox", **what)
            mem.say = lambda how, text, **more: cell.event("memory", how=how, text=text, **more)
            mem.used = dict.fromkeys(mem.used, 0)
            n_ctx = self.engine.n_ctx() if mem.on else None
            has_tools = box is not None
            mem.set(n_ctx, max_tokens=s["max_tokens"], tools=has_tools)
            mem.set(n_ctx, "\n".join(m["content"] for m in self.body(s, [], box, mem)["messages"]), s["max_tokens"], has_tools)
            result["work"] = str(Path(st["work"]).relative_to(self.dir)) if Path(st["work"]).exists() else None
            btools = boxtools.BoxTools(box, self.data_dir, mem) if box else None
            answers, all_rounds, stats = [], [], {"prompt_tokens": 0, "gen_tokens": 0, "rounds": 0, "tool_calls": 0,
                                                    "first_ms": None, "tok_s": [], "times": [],
                                                    # Comparing resource settings: the first request of a new conversation
                                                    # reads all of its prompt. llama-server otherwise continues from what
                                                    # an earlier test left behind, and later tests would look faster. With
                                                    # "cache_prompt": false it starts at token 0 and uses no checkpoint
                                                    # (server-context.cpp, update_slots). Later requests of the same test
                                                    # reuse the prompt as in a chat; first_reused shows that it worked.
                                                    "read_all": self.compares and new_talk}
            notice = None
            for turn in test["turns"]:
                mem.ask(turn)
                cell.event("user", content=turn)
                ans = self.agent(cell, s, mem, btools, test, t0, stats)
                mem.done(ans["content"])
                answers.append(ans)
                all_rounds += ans["rounds"]
                notice = ans.get("notice") or notice
                if ans.get("error") or self.stop.is_set():
                    break
            took = self.clock() - t0
            result["used"] = sampler.stop()
            result["timing"] = cell_timing(stats["times"], began, took, box_took + getattr(box, "spent", 0.0) - started)
            final = answers[-1] if answers else {"content": "", "reasoning": ""}
            result.update({
                "answer": final.get("content", ""), "reasoning": final.get("reasoning", ""),
                "answers": [{"content": a.get("content", ""), "reasoning": a.get("reasoning", "")} for a in answers],
                "rounds": [{"content": r.get("content", ""), "reasoning": r.get("reasoning", ""),
                            "calls": [{k: c.get(k) for k in ("name", "arguments", "status", "output", "exit_code", "ms", "skipped")} | ({"app_note": c["app_note"]} if c.get("app_note") else {})
                                      for c in r["calls"]]} for r in all_rounds],
                "error": next((a["error"] for a in answers if a.get("error")), None),
                "notice": notice, "stopped": self.stop.is_set(),
                "stats": {"seconds": round(took, 2), "first_ms": stats["first_ms"],
                          "prompt_tokens": stats["prompt_tokens"], "gen_tokens": stats["gen_tokens"],
                          "tok_s": round(statistics.mean(stats["tok_s"]), 2) if stats["tok_s"] else None,
                          "rounds": stats["rounds"], "tool_calls": stats["tool_calls"]},
            })
            result["memory"] = {"on": mem.on, "holds": n_ctx, **mem.used}
            if box:
                result["box"] = {"used": bool(box.started or getattr(box, "spent", 0.0)), "ms": result["timing"]["box_ms"]}
                if fresh and hasattr(box, "renew") and any(c["kind"] == "script" for c in test.get("checks") or []):
                    box.renew()   # nothing the model left running is there while its work is marked
            result["checks"] = run_checks(test.get("checks") or [], result, box, Path(st["work"]))
            result["passed"] = not result["error"] and not result["stopped"] and all(c["ok"] for c in result["checks"])
            result["score"] = score_of(result["checks"])
            if self.engine.mark() != mark and not result["stopped"]:  # what it measured says nothing about this variant
                why = "the model was loaded again, unloaded or given another priority while this test ran"
                result.update(invalid=why, passed=False, measured={"stats": result["stats"], "timing": result.pop("timing")},
                              stats={}, error=f"doesn't count: {why}" + (f" ({result['error']})" if result["error"] else ""))
        finally:
            sampler.stop()
            if fresh and box:
                box.close()
                self.boxes.discard(box)
            result["finished"] = self.now()
            lab.write_json(cell.dir / "result.json", result)
            cell.event("done", passed=result.get("passed"), error=result.get("error"))
            cell.close()
        return compact(result)

    def body(self, s: dict, messages: list[dict], box, mem, more: str = "", defs: list | None = None) -> dict:
        """The engine's request: the test's settings around the conversation. `more` and `defs`: what the memory adds."""
        tool_defs = boxtools.definitions(box.network, getattr(box, "sites", ()), getattr(box, "image", "")) + (mem.tool_defs() if defs is None else defs) if box else []
        hint = boxtools.system_hint(box)
        system = "\n\n".join(x for x in (s["system"], hint, mem.hint([d["function"]["name"] for d in tool_defs]), more) if x)
        b = {"messages": lab.apply_preset(s["preset"], system, messages)}
        for k in ("temperature", "top_p", "max_tokens", "seed"):
            if s.get(k) is not None:
                b[k] = s[k]
        if tool_defs:
            b["tools"] = tool_defs
        if s.get("loras") is not None and s["n_loras"]:
            b["lora"] = [{"id": i, "scale": float(s["loras"][i]) if i < len(s["loras"]) else 0.0} for i in range(s["n_loras"])]
        if s.get("thinking") is not None:
            b["chat_template_kwargs"] = {"enable_thinking": bool(s["thinking"])}
        return b

    def ask(self, body: dict, mem, t0: float, stats: dict) -> tuple[dict, dict]:
        """One request to the engine: (what came back, its line in the times). Every one counts in the test's time."""
        self.engine.touch()
        part = mem.part["max"]
        res, r0, at = None, self.clock(), self.now()
        try:
            res = self.engine.stream(body, self.stop, **({"max_chars": part} if part > MAX_ACTION_CHARS else {}))
        finally:
            took = self.clock() - r0
            rt = {"at": at, "from": r0, "after": r0 - t0, "took": took, "act": 0.0, "calls": 0, **round_split(res, took)}
            stats["times"].append(rt)
        p_n, g_n, tps = _usage(res["timings"])
        stats["prompt_tokens"] += p_n
        stats["gen_tokens"] += g_n
        if tps:
            stats["tok_s"].append(tps)
        if stats["first_ms"] is None and res["first_ms"] is not None:
            stats["first_ms"] = res["first_ms"]
        return res, rt

    def agent(self, cell: Cell, s: dict, mem, btools, test: dict, t0: float, stats: dict) -> dict:
        """One answer (with as many rounds of actions as it takes) to the question `mem` was asked last. Returns
        {content, reasoning, rounds, error?, notice?}. What the model reads of what was before comes from `mem`."""
        rounds: list[dict] = []
        cuts = loops = 0
        stuck_from, warned = 0, False
        max_rounds = test["box"]["max_rounds"]
        timeout = test["box"]["timeout"]
        box = btools.box if btools else None
        if btools:
            btools.new_answer()
        res = None

        def end(**more) -> dict:
            return {"content": res["content"] if res else "", "reasoning": res["reasoning"] if res else "", "rounds": rounds, **more}

        def sum_up(body: dict) -> dict:
            try:
                got, _ = self.ask(body, mem, t0, stats)
                return got
            except (RunError, OSError) as e:
                return {"cut": str(e)}
        for step in range(max_rounds + 1):
            if not self.stop.is_set():
                mem.condense(sum_up)   # only when the older rounds are about to be cut down
            if self.stop.is_set():
                res = None
                return end(error="stopped")
            if self.clock() - t0 > timeout:
                res = None
                return end(error=f"timed out after {timeout} s")
            body = mem.body(lambda msgs, more, defs: self.body(s, msgs, box, mem, more, defs))
            cell.event("request", round=step, messages=len(body["messages"]), last=body["messages"][-1],
                       settings={k: body.get(k) for k in ("temperature", "top_p", "max_tokens", "seed", "lora",
                                                          "chat_template_kwargs") if k in body})
            sent = {**body, "cache_prompt": False} if stats.pop("read_all", False) else body
            try:
                res, rt = self.ask(sent, mem, t0, stats)
            except (RunError, OSError) as e:
                if mem.too_big(body, str(e)):
                    continue
                cell.event("error", message=str(e))
                res = None
                return end(error=str(e))
            mem.answered(body, res)
            cell.event("response", round=step, content=res["content"], reasoning=res["reasoning"],
                       calls=[{"name": c["name"], "arguments": c["arguments"]} for c in res["calls"]],
                       finish=res["finish"], timings=res["timings"], cut=res["cut"], runaway=res["runaway"],
                       ms=res["ms"], first_ms=res["first_ms"])
            if res.get("stopped"):
                return end(error="stopped")
            ra = res["runaway"]
            if ra and not (ra["where"] == "tool" and btools):
                return end(notice=f"The model got stuck writing the same text over and over in its "
                                  f"{'thinking' if ra['where'] == 'thinking' else 'answer'}, so it was stopped.")
            broken = [c for c in res["calls"] if boxtools.parse_args(c["arguments"]) is None]
            if btools and mem.on and not res["cut"] and res["finish"] == "length" and broken:
                res = {**res, "cut": labmemory.MEMORY_FULL, "calls": broken[:1]}   # never run with half of its text
            if res["cut"] and not btools:
                return end(error=res["cut"])
            c0 = (ra or {}).get("tool") or (res["calls"][0] if res["calls"] else {})
            col = re.search(r"column (\d+)", res["cut"] or "")
            typed, path = max(int(col[1]) if col else 0, len(c0.get("arguments", ""))), _path_in(f"{c0.get('arguments', '')} {res['cut'] or ''}")
            kept = labmemory.salvage_call(c0) if mem.on and (res["cut"] or (ra and not ra["period"])) else None
            why = "cut" if res["cut"] else "long"
            if kept and step < max_rounds:   # a long write: the complete lines so far are written, and it goes on from there
                if res["cut"]:
                    mem.cut(cuts + 1, typed, False, path, salvaged=True)
                cell.event("memory", how="kept", text=f"A long {kept['name']} was {'cut off by the memory' if res['cut'] else 'longer than one call may be'}; "
                           f"its {kept['salvaged']['lines']} complete lines were kept and it carries on from there.")
                res, ra = {**res, "cut": None, "runaway": None, "calls": [kept]}, None
            else:
                kept = None
            if res["cut"] or ra:
                cuts += 1
                if cuts > MAX_CUTS or step >= max_rounds:
                    return end(error="the model kept sending actions that were cut off or ran away")
                msg = runaway_message(ra, path, mem.part) if ra else mem.cut(cuts, typed, bool(col) or res["cut"] == labmemory.MEMORY_FULL, path)
                call = {"id": c0.get("id") or f"call_{uuid.uuid4().hex[:8]}", "name": c0.get("name") or "cut_off_action",
                        "arguments": json.dumps({"path": path} if path else {}), "status": "error", "output": msg}
                rnd = {"content": res["content"], "reasoning": res["reasoning"], "calls": [call]}
                rounds.append(rnd)
                mem.add(rnd)
                cell.event("cut", output=msg)
                continue
            if btools and not res["calls"] and step < max_rounds and res["finish"] != "length" and not any(r.get("asked") for r in rounds):
                asked = checked.check_note(checked.untried(rounds), ["run_command"])   # as in a chat, once
                if asked:
                    rnd = {"content": res["content"], "reasoning": res["reasoning"], "calls": [], "asked": asked}
                    rounds.append(rnd)
                    mem.add(rnd)
                    cell.event("asked", text=asked)
                    continue
            if not btools or not res["calls"]:
                return end(notice="The answer hit the length limit." if res["finish"] == "length" else None)
            if step >= max_rounds:
                return end(notice=f"Stopped after {max_rounds} rounds of actions.")
            rnd = {"content": res["content"], "reasoning": res["reasoning"], "calls": []}
            mem.add(rnd)
            for c in res["calls"]:
                call = {"id": c["id"], "name": c["name"], "arguments": c["arguments"]}
                stats["tool_calls"] += 1
                if repeats_loop(rounds, call):
                    call.update(status="error", skipped=True, output="Skipped: you ran exactly this action twice in a row "
                                "and got the same result both times. Running it a third time won't change anything; "
                                "do something different.")
                else:
                    args = boxtools.parse_args(c["arguments"])
                    t1, waited = self.clock(), getattr(box, "spent", 0.0)
                    if args is None:
                        call.update(status="error", output="Error: the arguments weren't valid JSON")
                    else:
                        try:
                            r = btools.run(c["name"], args)
                        except boxtools.BoxDown as e:   # not the model's doing: the test can't go on
                            cell.event("error", message=str(e))
                            return end(error=str(e))
                        call.update(status=r["status"], output=r["output"])
                        if "exit_code" in r:
                            call["exit_code"] = r["exit_code"]
                        mem.ran(call, rnd["calls"], btools.outline(c["name"], args) if mem.works and r["status"] == "ok" else None)
                    spent = max(0.0, self.clock() - t1 - (getattr(box, "spent", 0.0) - waited))   # starting the box is not the action
                    call["ms"] = round(spent * 1000)
                    rt["act"] += spent
                    rt["calls"] += 1
                cell.event("tool", name=call["name"], arguments=call["arguments"], status=call["status"],
                           output=call["output"], exit_code=call.get("exit_code"), ms=call.get("ms"))
                rnd["calls"].append(call)
                if self.stop.is_set():
                    break
            if kept:
                c1 = rnd["calls"][0]
                c1["app_note"] = "\n".join(x for x in (c1.get("app_note"), labmemory.salvage_note({**kept, "status": c1["status"]}, why, mem.part)) if x)
            rt["took"] = self.clock() - rt["from"]
            rounds.append(rnd)
            stats["rounds"] += 1
            if all(c.get("skipped") for c in rnd["calls"]):
                loops += 1
                if loops >= 2:
                    res = None
                    return end(notice="The model kept repeating the same action with the same result, so it was stopped.")
            stuck = stuck_check(rounds, stuck_from)
            if stuck:
                if warned:
                    cell.event("stuck", detail=stuck, stopped=True)
                    res = None
                    return end(notice=f"Stopped: the model looked stuck ({stuck['kind']}) even after a warning.")
                warned, stuck_from = True, len(rounds)
                last = rnd["calls"][-1]
                last["app_note"] = "\n\n".join(x for x in (last.get("app_note"), stuck_message(stuck)) if x)
                cell.event("stuck", detail=stuck, stopped=False)
        return end(notice=f"Stopped after {max_rounds} rounds of actions.")

    # ---- judging, after all cells (one extra model load at most)

    def judge_all(self) -> None:
        j = self.plan["suite"]["judge"]
        if (self.loaded or (None,))[0] != j["profile"] or self.engine.current() != j["profile"]:
            self._wait_turn()
            if self.stop.is_set():
                return
            self.load(j["profile"], self.base)
        self.set(phase=f"judging with {j['profile']}", current=None)
        for key in list(self.cells):
            if self.stop.is_set():
                return
            self.engine.touch()
            vi, tid, rep = key.split("/")
            f = self.dir / "cells" / f"v{vi}" / tid / f"r{rep}" / "result.json"
            res = lab.read_json(f)
            if not res or res.get("error"):
                continue
            t = self.clock()
            res["judge"] = judge_one(self.engine, self.plan["tests"][tid], res)
            self._spend("judging_ms", self.clock() - t)
            lab.write_json(f, res)
            with self._lock:
                self.cells[key] = compact(res)
            self.save()


def compact(res: dict) -> dict:
    """What run.json keeps per cell (the full result is in the cell's result.json)."""
    keep = ("label", "profile", "test", "rep", "variant", "passed", "error", "notice", "stopped", "stats", "checks",
            "judge", "memory", "box", "rating", "preset_version", "model", "timing", "used", "not_loaded", "invalid", "score")
    out = {k: res.get(k) for k in keep if k in res}
    if out.get("timing"):  # the rounds stay in result.json: there can be a thousand of them
        out["timing"] = {k: x for k, x in out["timing"].items() if k != "rounds"}
    out["answer_head"] = (res.get("answer") or "")[:300]
    return out


# =========================================================================== checks, judge, rating, summary

NUMBER = re.compile(r"[-\u2212]?\d[\d,\u202f\u00a0]*(?:\.\d+)?(?:[eE][-+]?\d+)?|[-\u2212]?\.\d+")
ANSWER = re.compile(r"answer\W{0,12}?(?:is\W{1,6}?)?(?=[\w$\u20ac\u00a3(\-\u2212.\\])", re.I)


def last_answer(text: str) -> str:
    """What stands after the last "Answer:", up to the end of its line; "" when there is none."""
    at = [m.end() for m in ANSWER.finditer(text or "")]
    return text[at[-1]:].split("\n", 1)[0].strip() if at else ""


def says_number(text: str, want: float, tol: float) -> tuple[bool, str]:
    """Is the final answer this number? Without an "Answer:" line the last number in the text counts."""
    line = last_answer(text)
    found = NUMBER.findall(line)[:1] or NUMBER.findall(text or "")[-1:]
    if not found:
        return False, "no number in the answer"
    try:
        got = float(re.sub(r"[,\u202f\u00a0]", "", found[0]).replace("\u2212", "-"))
    except ValueError:
        return False, f"can't read {found[0][:40]}"
    return abs(got - want) <= tol + 1e-9 * max(1.0, abs(want)), f"answered {found[0][:40]}"


def says_choice(text: str, want: str) -> tuple[bool, str]:
    line = last_answer(text).replace("*", "").replace("\\boxed{", "").strip(" ($")
    m = re.match(r"([A-Za-z])(?![A-Za-z])", line) or next(iter(re.finditer(r"(?:^|\n)\W*([A-Z])\W*\s*\Z", text or "")), None)
    return (m[1].upper() == want.strip().upper(), f"answered {m[1].upper()}") if m else (False, "no letter in the answer")


def score_of(checks: list[dict]) -> float | None:
    """How much was right, 0 to 1: a check in the box may say how many of its points it found."""
    if not checks:
        return None
    return round(statistics.mean(c.get("score", 1.0 if c["ok"] else 0.0) for c in checks), 3)


def short_of_memory(text: str, code: int) -> bool:
    return code == 137 or re.search(r"(Page|Target) crashed|\bMemoryError\b|Cannot allocate memory", text) is not None


def more_memory(box) -> bool:
    """A new box with twice the memory (3 GB at most) for a check that ran out of it. The work folder stays."""
    m = re.fullmatch(r"(\d+)([mg])", str(getattr(box, "memory", "")).lower())
    now = int(m[1]) * (1024 if m[2] == "g" else 1) if m else 0
    if not now or now >= 3072:
        return False
    box.renew()
    box.memory = f"{min(3072, now * 2)}m"
    return True


def run_checks(checks: list[dict], res: dict, box, work: Path) -> list[dict]:
    out = []
    answer = res.get("answer") or ""
    names = [c["name"] for r in res.get("rounds") or [] for c in r["calls"]]
    st = res.get("stats") or {}
    for c in checks:
        k, ok, detail, more = c["kind"], False, "", {}
        try:
            if k in ("contains", "not_contains"):
                hay, needle = (answer, c["value"]) if c.get("case") else (answer.lower(), c["value"].lower())
                ok = (needle in hay) == (k == "contains")
            elif k == "regex":
                ok = re.search(c["value"], answer, re.S) is not None
            elif k in ("file_exists", "file_contains"):
                rel = c["path"].replace("\\", "/")
                rel = rel[len("/work/"):] if rel.startswith("/work/") else rel.lstrip("/")
                f = (work / rel).resolve()
                inside = f == work.resolve() or work.resolve() in f.parents
                ok = inside and f.is_file()
                if ok and k == "file_contains":
                    ok = c["value"] in f.read_text(encoding="utf-8", errors="replace")
                detail = "" if ok else ("not found" if not (inside and f.exists()) else "text not in file")
            elif k == "script":
                if box is None:
                    detail = "no box to run it in"
                else:
                    text, code = box.exec(c["value"], 300)
                    if code != 0 and short_of_memory(text, code) and more_memory(box):   # the marks must not depend on that
                        text, code = box.exec(c["value"], 300)
                    ok, detail = code == 0, f"exit {code}: {text[-300:]}"
                    m = re.search(r"^SCORE (\d+)/(\d+)\s*\Z", text, re.M)   # labtests: what is missing, then the points
                    if m and int(m[2]) >= max(1, int(m[1])):
                        more = {"score": round(int(m[1]) / int(m[2]), 3)}
                        detail = f"{m[1]} of {m[2]} right" + (f"\n{text[:m.start()].strip()[-1500:]}" if text[:m.start()].strip() else "")
            elif k == "number":
                ok, detail = says_number(answer, float(c["value"]), float(c.get("tol") or 0))
            elif k == "choice":
                ok, detail = says_choice(answer, c["value"])
            elif k == "tool_called":
                ok = c["value"] in names
            elif k == "tool_not_called":
                ok = c["value"] not in names
            elif k == "max_rounds":
                ok, detail = (st.get("rounds") or 0) <= c["value"], f"{st.get('rounds')} rounds"
            elif k == "max_seconds":
                ok, detail = (st.get("seconds") or 0) <= c["value"], f"{st.get('seconds')} s"
            elif k == "max_tokens":
                ok, detail = (st.get("gen_tokens") or 0) <= c["value"], f"{st.get('gen_tokens')} tokens"
        except Exception as e:  # noqa: BLE001
            ok, detail = False, f"check failed to run: {e}"
        out.append({**c, **more, "ok": bool(ok), "detail": detail})
    return out


def judge_one(engine: Engine, test: dict, res: dict) -> dict:
    actions = []
    for r in res.get("rounds") or []:
        for c in r["calls"]:
            actions.append(f"- {c['name']}({(c.get('arguments') or '')[:300]}) -> {c.get('status')}: "
                           f"{(c.get('output') or '')[:300]}")
    task = "\n\n".join(f"Message {i + 1}: {t}" for i, t in enumerate(test["turns"]))
    user = (f"TASK\n{task}\n\nRUBRIC\n{test.get('rubric') or DEFAULT_RUBRIC}\n\nWHAT THE ASSISTANT DID ({len(actions)} actions)\n"
            + ("\n".join(actions[-40:]) or "(no actions)") + f"\n\nFINAL ANSWER\n{(res.get('answer') or '')[:8000]}")
    t0 = time.monotonic()
    try:
        r = engine.complete({"messages": [{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": user}],
                             "temperature": 0, "max_tokens": 400, "chat_template_kwargs": {"enable_thinking": False}})
        text = (((r.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}
    score, reason = None, text
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            j = json.loads(m.group(0))
            score, reason = j.get("score"), j.get("reason") or ""
        except ValueError:
            pass
    if score is None:
        m = re.search(r"\b(10|[1-9])\b", text)
        score = int(m.group(1)) if m else None
    try:
        score = max(1, min(10, int(score))) if score is not None else None
    except (TypeError, ValueError):
        score = None
    return {"score": score, "reason": str(reason)[:1000], "ms": round((time.monotonic() - t0) * 1000)}


def _mean_sd(xs: list[float]) -> dict | None:
    xs = [x for x in xs if x is not None]
    if not xs:
        return None
    return {"mean": round(statistics.mean(xs), 2), "sd": round(statistics.pstdev(xs), 2) if len(xs) > 1 else 0.0,
            "n": len(xs), "min": round(min(xs), 2), "max": round(max(xs), 2)}


TIMES = ("first_text_ms", "read_ms", "read_tps", "write_ms", "write_tps", "actions_ms", "other_ms", "total_ms",
         "read_tokens", "reused_tokens", "written_tokens")


def _timing_summary(cs: list[dict]) -> dict | None:
    """Average, spread, fastest and slowest over the tests that finished; None for runs from before there were times."""
    done = [c for c in cs if c.get("timing") and not c.get("error") and not c.get("stopped")]
    if not done:
        return None

    def used(key):
        return [c["used"][key] for c in done if (c.get("used") or {}).get(key) is not None]
    out = {k: _mean_sd([c["timing"].get(k) for c in done]) for k in TIMES}
    return {**out, "n": len(done), "gpu_peak_mb": max(used("gpu_peak_mb"), default=None),
            "gpu_total_mb": max(used("gpu_total_mb"), default=None), "ram_low_gb": min(used("ram_low_gb"), default=None),
            "gpu_load": (_mean_sd(used("gpu_load")) or {}).get("mean"), "cpu_load": (_mean_sd(used("cpu_load")) or {}).get("mean")}


def by_category(plan: dict, cells: dict[str, dict], vi: int) -> dict:
    """The ready-made tests' results per category: {category: {"cells", "passed", "score"}}."""
    out: dict[str, dict] = {}
    for key, c in cells.items():
        v, tid = key.split("/")[:2]
        cat = (plan["tests"].get(tid) or {}).get("category")
        if v != str(vi) or not cat or c.get("invalid") or c.get("stopped"):
            continue
        g = out.setdefault(cat, {"cells": 0, "passed": 0, "score": 0.0})
        g["cells"] += 1
        g["passed"] += bool(c.get("passed"))
        g["score"] += c.get("score") or 0.0   # an error is nothing right
    return {k: {**g, "score": round(g["score"] / g["cells"], 3)} for k, g in out.items()}


def summarize(plan: dict, cells: dict[str, dict]) -> list[dict]:
    out = []
    for vi, v in enumerate(plan["suite"]["variants"]):
        every = [c for k, c in cells.items() if k.split("/")[0] == str(vi)]
        # one that ran with other settings, or that the person stopped halfway, says nothing about the model
        cs = [c for c in every if not c.get("invalid") and not c.get("stopped")]
        st = [c.get("stats") or {} for c in cs]
        out.append({
            "variant": vi, "label": v["label"], "profile": v["profile"], "cells": len(cs),
            "passed": sum(1 for c in cs if c.get("passed")),
            "pass_rate": round(sum(1 for c in cs if c.get("passed")) / len(cs), 3) if cs else None,
            "errors": sum(1 for c in every if c.get("error") and not c.get("stopped")),
            "invalid": sum(1 for c in every if c.get("invalid")),
            "seconds": _mean_sd([s.get("seconds") for s in st]),
            "gen_tokens": _mean_sd([s.get("gen_tokens") for s in st]),
            "tok_s": _mean_sd([s.get("tok_s") for s in st]),
            "rounds": _mean_sd([s.get("rounds") for s in st]),
            "judge": _mean_sd([(c.get("judge") or {}).get("score") for c in cs]),
            "rating": _mean_sd([(c.get("rating") or {}).get("score") for c in cs]),
            "timing": _timing_summary(cs),
        })
        cats = by_category(plan, cells, vi)
        if cats:   # every category counts the same, however many tests it has
            out[-1].update(categories=cats, score=round(statistics.mean(g["score"] for g in cats.values()), 3))
    return out


# =========================================================================== stored runs

def runs_dir(data_dir: Path) -> Path:
    d = lab.root(data_dir) / "runs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def summary_of(r: dict):
    """A stored run's summary. One saved before v77 counted a test the person had stopped as wrong: worked out again."""
    cells = r.get("cells") or {}
    if r.get("state") in ("queued", "running") or not any(c.get("stopped") for c in cells.values()):
        return r.get("summary")
    try:
        return summarize(r["plan"], cells)
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):   # a damaged file: as it was saved
        return r.get("summary")


def list_runs(data_dir: Path, limit: int = 200) -> list[dict]:
    out = []
    for d in sorted(runs_dir(data_dir).iterdir(), reverse=True):
        r = lab.read_json(d / "run.json")
        if not isinstance(r, dict):
            continue
        s = r.get("plan", {}).get("suite", {})
        out.append({"id": r.get("id"), "suite": s.get("name"), "suite_id": s.get("id"), "state": r.get("state"),
                    "created": r.get("created"), "started": r.get("started"), "finished": r.get("finished"),
                    "done": r.get("done"), "total": r.get("total"), "by": r.get("by"),
                    "variants": [v["label"] for v in s.get("variants") or []], "summary": summary_of(r)})
        if len(out) >= limit:
            break
    return out


def _run_path(data_dir: Path, run_id: str) -> Path:
    if not isinstance(run_id, str) or not re.match(r"^run-[0-9]{8}-[0-9]{6}-[0-9a-f]{4}$", run_id):
        raise lab.LabError("bad run id")
    d = runs_dir(data_dir) / run_id
    if not (d / "run.json").exists():
        raise lab.LabError(f"no run {run_id}")
    return d


def get_run(data_dir: Path, run_id: str) -> dict:
    r = lab.read_json(_run_path(data_dir, run_id) / "run.json")
    if isinstance(r, dict) and "summary" in r:
        r["summary"] = summary_of(r)
    return r


def cell_dir(data_dir: Path, run_id: str, key: str) -> Path:
    m = re.match(r"^(\d{1,2})/([a-z0-9][a-z0-9_-]{0,63})/(\d{1,3})$", key or "")
    if not m:
        raise lab.LabError("bad cell")
    d = _run_path(data_dir, run_id) / "cells" / f"v{m.group(1)}" / m.group(2) / f"r{m.group(3)}"
    if not d.exists():
        raise lab.LabError("no such cell")
    return d


def _events(d: Path) -> list[dict]:
    """What happened in one answer, step by step, for the page. The requests stay in the file: they only repeat it."""
    ev = []
    try:
        lines = (d / "events.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return ev
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:   # its last line may be half written
            continue
        if not isinstance(e, dict) or e.get("kind") == "request":
            continue
        if e.get("kind") == "response":
            e["calls"] = len(e.get("calls") or [])   # each one has its own line
        ev.append(e)
    return ev


def _work(d: Path) -> Path | None:
    return next((w for w in (d / "work", d.parent / "work-shared") if w.is_dir()), None)


def _given_until(d: Path) -> float | None:
    """When the box was ready: what is older was put there for the test. The first line of the first try's events."""
    for x in (d, d.parent / "r1"):
        try:
            with open(x / "events.jsonl", encoding="utf-8") as f:
                e = json.loads(f.readline() or "{}")
            if e.get("kind") == "box":
                return float(e["t"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return None


_made: dict[str, tuple[int, dict]] = {}   # finished answers don't change: looked through once


def made(data_dir: Path, run_id: str, run: dict) -> dict[str, dict]:
    """For the overview of a run: per finished answer its folder, what to show of it and how many files it made."""
    out = {}
    for key in run.get("cells") or {}:
        try:
            d = cell_dir(data_dir, run_id, key)
            stamp = (d / "result.json").stat().st_mtime_ns
        except (lab.LabError, OSError):
            continue
        work = _work(d)
        if work is None:
            continue
        had = _made.get(str(d))
        if not had or had[0] != stamp:
            files, _ = showfiles.listing(work, _given_until(d))
            if len(_made) > 5000:
                _made.clear()
            had = _made[str(d)] = (stamp, {"best": showfiles.best(files), "files": sum(1 for f in files if not f.get("by"))})
        if had[1]["best"] or had[1]["files"]:
            out[key] = {**had[1], "folder": work}
    return out


def get_cell(data_dir: Path, run_id: str, key: str, events: bool = False) -> dict:
    d = cell_dir(data_dir, run_id, key)
    out = {"result": lab.read_json(d / "result.json") or {}}
    if events:
        out["events"] = _events(d)
    work = _work(d)
    out["files"], out["count"] = [], 0
    if work:
        out["folder"] = str(work)   # to open them yourself
        out["files"], out["count"] = showfiles.listing(work, _given_until(d))
    return out


def cell_file(data_dir: Path, run_id: str, key: str, path: str, limit: int = 200_000) -> str:
    d = cell_dir(data_dir, run_id, key)
    work = (d / "work" if (d / "work").exists() else d.parent / "work-shared").resolve()
    f = (work / path).resolve()
    if work not in f.parents or not f.is_file() or f.is_symlink():
        raise lab.LabError("no such file")
    return f.read_bytes()[:limit].decode("utf-8", "replace")


PICTURES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp", ".svg": "image/svg+xml"}


def cell_picture(data_dir: Path, run_id: str, key: str, path: str) -> dict:
    """A picture a model left, to be shown as an image only (an SVG can't run anything in an <img>)."""
    d = cell_dir(data_dir, run_id, key)
    work = (d / "work" if (d / "work").exists() else d.parent / "work-shared").resolve()
    f = (work / path).resolve()
    if work not in f.parents or not f.is_file() or f.suffix.lower() not in PICTURES:
        raise lab.LabError("no such picture")
    if f.stat().st_size > 12_000_000:
        raise lab.LabError("that picture is too big to show")
    return {"type": PICTURES[f.suffix.lower()], "data": base64.b64encode(f.read_bytes()).decode()}


def rate(data_dir: Path, run_id: str, key: str, score, thumbs=None, note: str = "", by: str = "") -> dict:
    d = cell_dir(data_dir, run_id, key)
    res = lab.read_json(d / "result.json") or {}
    score = lab._num(score, "score", 0, 10, integer=True)
    rating = {"score": score, "thumbs": thumbs if thumbs in ("up", "down") else None,
              "note": lab._text(note, "note", 5000), "by": by, "at": time.time()}
    res["rating"] = rating
    lab.write_json(d / "result.json", res)
    run = get_run(data_dir, run_id)
    if key in (run.get("cells") or {}):
        run["cells"][key]["rating"] = rating
        run["summary"] = summarize(run["plan"], run["cells"])
        lab.write_json(_run_path(data_dir, run_id) / "run.json", run)
    return rating


def plan_for(data_dir: Path, suite_id: str) -> dict:
    """A frozen plan from the suite and tests as they are now."""
    s = lab.get(data_dir, "suites", suite_id)
    tests = {t: {k: v for k, v in lab.get(data_dir, "tests", t).items() if k not in ("id", "updated", "by")}
             for t in s["tests"]}
    suite = {k: v for k, v in s.items() if k not in ("updated", "by")}
    return {"suite": suite, "tests": tests, "hash": _plan_hash(suite, tests)}


def _plan_hash(suite: dict, tests: dict) -> str:
    return hashlib.sha256(json.dumps([suite, tests], sort_keys=True).encode()).hexdigest()[:12]


def with_resources(plan: dict, choices: list) -> dict:
    """The plan with every variant once per ticked resource choice (lab.clean_resources; "active" = what is active when
    the run starts), for this run only: they take the place of the variants' own choices. A plan made by this function
    before (run again) goes back to its variants first."""
    if not isinstance(choices, list):
        raise lab.LabError("resources must be a list of choices")
    if not choices:
        return plan
    clean = []
    for c in choices:
        c = lab.clean_resources(c)
        if c not in clean:
            clean.append(c)
    bases, seen = [], []
    for v in plan["suite"]["variants"]:
        b = {k: x for k, x in v.items() if k not in ("resources", "frozen", "base_label")}
        b["label"] = v.get("base_label") or v["label"]
        same = {k: x for k, x in b.items() if k != "label"}
        if (v.get("resources") or v.get("base_label")) and same in seen:
            continue  # it only differed in the resources that are being replaced
        seen.append(same)
        bases.append(b)
    if len(bases) * len(clean) > MAX_VARIANTS:
        raise lab.LabError(f"{len(bases)} variants with {len(clean)} resource settings each is more than {MAX_VARIANTS} "
                           "to compare: tick fewer")
    out = []
    for b in bases:
        for c in clean:
            v = {**b, "base_label": b["label"], "label": f"{b['label']} · {lab.resources_label(c)}"}
            if c is not None:
                v["resources"] = c
            out.append(v)
    labels = [v["label"] for v in out]
    for i, v in enumerate(out):  # two sets of own values
        if labels.count(v["label"]) > 1:
            v["label"] += f" {labels[:i + 1].count(labels[i])}"
    suite = {**plan["suite"], "variants": out}
    return {**plan, "suite": suite, "hash": _plan_hash(suite, plan["tests"])}


# =========================================================================== CSV

CSV_HEAD = ["run", "suite", "test", "test name", "repeat", "variant", "profile", "model", "resources", "result", "error",
            "started", "finished", "first text s", "reading s", "tokens read", "tokens reused", "reading tokens/s",
            "writing s", "tokens written", "writing tokens/s", "actions s", "other s", "total s", "rounds", "actions",
            "peak GPU memory MB", "lowest free RAM GB", "average GPU load %", "average CPU load %", "model load s",
            "layers on GPU", "layers", "chat memory", "threads", "cores", "priority", "judge", "rating"]


def _csv_cell(v):
    """A spreadsheet runs text that starts with one of these as a formula: a quote in front keeps it text."""
    if v is None:
        return ""
    if isinstance(v, str) and (v[:1] in ("\t", "\r", "\n") or v.lstrip()[:1] in ("=", "+", "-", "@")):
        return "'" + v
    return v


def _clock_text(t) -> str | None:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)) if t else None


def export_csv(data_dir: Path, run_id: str) -> str:
    """One row per test and repeat of every variant, also the ones that never ran. What a run didn't record is empty."""
    run = get_run(data_dir, run_id)
    suite, tests, cells = run["plan"]["suite"], run["plan"]["tests"], run.get("cells") or {}
    setups = run.get("setups") or []
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(CSV_HEAD)

    def secs(ms):
        return round(ms / 1000, 3) if ms is not None else None
    for vi, v in enumerate(suite["variants"]):
        setup = (setups[vi] if vi < len(setups) else None) or {}
        got = setup.get("got") or {}
        load = got.get("load_seconds") if got.get("load_seconds") is not None else secs(setup.get("load_ms"))
        res = (v.get("frozen") or {}).get("label") or (lab.resources_label(v["resources"]) if v.get("resources") else None)
        for tid in suite["tests"]:
            for rep in range(1, suite["repeat"] + 1):
                key = f"{vi}/{tid}/{rep}"
                c = cells.get(key) or {}
                st, t, u = c.get("stats") or {}, c.get("timing") or {}, c.get("used") or {}
                when = t
                if c and not t:  # an older run: its times of day are only in the full result
                    when = lab.read_json(runs_dir(data_dir) / run_id / "cells" / f"v{vi}" / tid / f"r{rep}" / "result.json") or {}
                result = "not run" if not c else "stopped" if c.get("stopped") else "not loaded" if c.get("not_loaded") \
                    else "doesn't count" if c.get("invalid") \
                    else "error" if c.get("error") else "passed" if c.get("passed") else "failed"
                w.writerow([_csv_cell(x) for x in (
                    run_id, suite.get("name"), tid, tests[tid]["name"], rep, v["label"], v["profile"], c.get("model"), res,
                    result, c.get("error"), _clock_text(when.get("started")), _clock_text(when.get("finished")),
                    secs(t.get("first_text_ms", st.get("first_ms"))), secs(t.get("read_ms")), t.get("read_tokens"),
                    t.get("reused_tokens"), t.get("read_tps"), secs(t.get("write_ms")),
                    t.get("written_tokens", st.get("gen_tokens")), t.get("write_tps", st.get("tok_s")),
                    secs(t.get("actions_ms")), secs(t.get("other_ms")), secs(t["total_ms"]) if t else st.get("seconds"),
                    st.get("rounds"), st.get("tool_calls"), u.get("gpu_peak_mb"), u.get("ram_low_gb"), u.get("gpu_load"),
                    u.get("cpu_load"), load, got.get("on_gpu"), got.get("layers"), got.get("context"), got.get("threads"),
                    got.get("cores"), got.get("priority"), (c.get("judge") or {}).get("score"),
                    (c.get("rating") or {}).get("score"))])
    return buf.getvalue()

