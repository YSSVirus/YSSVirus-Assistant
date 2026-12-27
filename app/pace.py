"""How well the model runs on this PC, and what to do when it doesn't (v65).

  Pace   the reading and writing speed the engine reports, also in the middle of an answer that takes hours
  Guard  tells an engine that has really stopped from one that is only slow: it looks at the processor time and memory
         traffic of the engine's process, never only at how long it was quiet
  advice what would suit this PC better: less chat memory, a smaller model, or another PC
  report the facts about this PC as text, for whoever helps (no chats, no names, no addresses, no passwords)

Standard library only. The gateway owns the threads; everything here can be tested without an engine.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import statistics
import subprocess
import threading
import time
from pathlib import Path

import resources

GB = 1e9
# graphics or normal memory the model's own numbers need, GB (Qwen4's lookup table stays on the SSD, so not its file size)
NEEDS = {"qwen4-35b": 24.7, "qwen4-35b-q6": 29.2, "qwen36-35b": 21.5, "gpt-oss-20b": 12.1, "qwen35-4b": 2.7}
LADDER = ("qwen4-35b", "gpt-oss-20b", "qwen35-4b")   # best first; each next one is lighter
HEADROOM = 5.2        # GB of RAM for Windows, other programs and the chat memory
MIN_CONTEXT = 32768   # a smaller model gets at least this: the instructions and tools alone take about 6,000 tokens

SLOW_WRITE = 3.0      # tokens a second; under this an ordinary answer takes many minutes
SLOW_READ = 25.0      # ...and under this the instructions alone take over four minutes
SPILLED_MB = 120      # less graphics memory free than this after loading: part of the model is in slow shared memory

QUIET = 180.0         # seconds without a word from the engine before its process is looked at
DEAD_LOOKS = 4        # so many looks in a row without any work: it has stopped
LOOK_EVERY = 45.0
QUIET_MAX = 3600.0    # quiet for this long: given up on, even when it seems to work
MAX_RESTARTS = 2      # an hour


# ---------------------------------------------------------------------------- speed

class Pace:
    def __init__(self, now=time.time):
        self.now, self.lock, self.mark = now, threading.Lock(), None
        self.clear()

    def clear(self) -> None:
        self.reads, self.writes, self.live, self._next = [], [], None, 0.0

    def loaded(self, mark) -> None:
        """Another model or other settings: what was measured before says nothing any more."""
        if mark != self.mark:
            with self.lock:
                self.mark = mark
                self.clear()

    def heard(self, chunk: bytes, end: bool = False) -> None:
        """A piece of the engine's stream. Looked into at most every two seconds, and at the end."""
        t = self.now()
        if not end and t < self._next:
            return
        self._next = t + 2
        for line in reversed(chunk.split(b"\n")):
            if not line.startswith(b"data: {"):
                continue
            try:
                d = json.loads(line[6:])
            except ValueError:
                continue
            p, tm = d.get("prompt_progress"), d.get("timings")
            if isinstance(p, dict):
                n, ms = (p.get("processed") or 0) - (p.get("cache") or 0), p.get("time_ms") or 0
                left = (p.get("total") or 0) - (p.get("processed") or 0)
                self.live = {"rate": 1000 * n / ms, "ms": ms, "left": left} if n > 0 and ms > 0 else None
                return
            if isinstance(tm, dict):
                self.live = None
                if end or (d.get("choices") or [{}])[0].get("finish_reason"):
                    self._finished(tm)
                return

    def _finished(self, tm: dict) -> None:
        with self.lock:
            for n, rate, least, kept in ((tm.get("prompt_n"), tm.get("prompt_per_second"), 200, self.reads),
                                         (tm.get("predicted_n"), tm.get("predicted_per_second"), 30, self.writes)):
                if n and rate and n >= least:
                    kept.append(float(rate))
                    del kept[:-6]

    def speeds(self) -> dict:
        """{"read", "write"} tokens a second. The first read after loading comes from the disk, so one isn't enough;
        a read that has been going on for two minutes is."""
        with self.lock:
            read = statistics.median(self.reads) if len(self.reads) >= 2 else None
            write = statistics.median(self.writes) if self.writes else None
        live = self.live
        if live and live["ms"] >= 120_000:
            read = live["rate"]
        return {"read": round(read, 1) if read else None, "write": round(write, 1) if write else None}


# ---------------------------------------------------------------------------- slow, or stopped?

def process_work(pid: int) -> tuple[float, int] | None:
    """(processor seconds, page faults) of a process so far; None when that can't be read. A model that is being
    fetched from the disk uses little processor time, but it causes page faults."""
    try:
        if resources.IS_WIN:
            class Counters(ctypes.Structure):
                _fields_ = [("cb", ctypes.c_ulong), ("faults", ctypes.c_ulong), *((f"n{i}", ctypes.c_size_t) for i in range(8))]
            with resources._opened(pid, 0x0400 | 0x0010) as (k, h):
                t = [ctypes.c_ulonglong() for _ in range(4)]
                c = Counters(ctypes.sizeof(Counters))
                if not k.GetProcessTimes(h, *(ctypes.byref(x) for x in t)) or \
                        not k.K32GetProcessMemoryInfo(h, ctypes.byref(c), c.cb):
                    return None
                return (t[2].value + t[3].value) / 1e7, c.faults
        s = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()
        return (int(s[11]) + int(s[12])) / os.sysconf("SC_CLK_TCK"), int(s[7]) + int(s[9])
    except (OSError, ValueError, IndexError, AttributeError):
        return None


class Guard:
    """Watches requests that are at the engine. `add()` gives a watch with .last (news) and .why (set when it was cut)."""

    class Watch:
        def __init__(self, t):
            self.last, self.why = t, ""

    def __init__(self, now=time.time, work=process_work):
        self.now, self.work = now, work
        self.watches: set = set()
        self.seen, self.looked, self.dead, self.restarts = None, 0.0, 0, []

    def add(self) -> "Guard.Watch":
        w = self.Watch(self.now())
        self.watches.add(w)
        return w

    def drop(self, w) -> None:
        self.watches.discard(w)

    def look(self, pid: int | None) -> str:
        """"" = fine or only slow, "stopped" = it does nothing any more, "quiet" = no news for far too long."""
        t, waiting = self.now(), list(self.watches)
        quiet = min((t - w.last for w in waiting), default=0)
        if quiet < QUIET:
            self.seen, self.dead = None, 0
            return ""
        if quiet >= QUIET_MAX:
            return "quiet"
        if t - self.looked < LOOK_EVERY or not pid:
            return ""
        self.looked = t
        now, before = self.work(pid), self.seen
        self.seen = now
        if now is None or before is None:
            return ""
        idle = now[0] - before[0] < 0.5 and 0 <= now[1] - before[1] < 50
        self.dead = self.dead + 1 if idle else 0
        return "stopped" if self.dead >= DEAD_LOOKS else ""

    def cut(self, why: str) -> None:
        for w in list(self.watches):
            w.why = why
        self.seen, self.dead = None, 0

    def may_restart(self) -> bool:
        t = self.now()
        self.restarts = [x for x in self.restarts if t - x < 3600]
        return len(self.restarts) < MAX_RESTARTS


# ---------------------------------------------------------------------------- what suits this PC

def need_gb(name: str, size_gb: float | None = None) -> float | None:
    return NEEDS.get(name, size_gb)


def suggest(models, ram_gb: float | None, lighter_than: float | None = None) -> str | None:
    """The best model of the ladder this PC has the memory for; `lighter_than` GB: the best one that needs less."""
    for name in LADDER:
        if name in models and ram_gb and NEEDS[name] + HEADROOM <= ram_gb and (lighter_than is None or NEEDS[name] < lighter_than - 1):
            return name
    return None


def advise(*, model: str, need: float | None, models, ram_gb: float | None, gpu: dict | None, resources_name: str,
           speeds: dict, slow_ok: bool = False) -> dict | None:
    """What to tell the person, or None when it runs well: {"kind", "text", "do": "fit" | "model" | "other", "model"}.
    `slow_ok`: the person chose settings that are slow by name (chat memory in RAM), so slowness alone is no news."""
    def smaller(kind, text):
        m = suggest(models, ram_gb, need)
        return {"kind": kind, "text": text, "do": "model" if m else "other", "model": m}

    fitted = resources_name == "fit"
    if need and ram_gb and need + 2 > ram_gb:
        return smaller("too_big", f"{model} needs about {need:.0f} GB of memory and this PC has {ram_gb:.0f} GB, so it keeps "
                                  "reading it from the disk. Answers can take hours.")
    if gpu and gpu["free"] < SPILLED_MB and not fitted:
        return {"kind": "spilled", "do": "fit", "model": None,
                "text": f"{model} doesn't fit on this PC's {gpu['total'] / 1024:.0f} GB graphics card with this much chat memory, "
                        "so part of it runs from much slower memory. Answers can take hours."}
    r, w = speeds.get("read"), speeds.get("write")
    if not slow_ok and ((r and r < SLOW_READ) or (w and w < SLOW_WRITE)):
        how = " and ".join(x for x in (f"reads {r:g}" if r else "", f"writes {w:g}" if w else "") if x)
        text = f"{model} is slow on this PC: it {how} tokens a second."
        if gpu and not fitted:
            return {"kind": "slow", "do": "fit", "model": None, "text": text}
        return smaller("slow", text)
    return None


# ---------------------------------------------------------------------------- facts for whoever helps

BAD = re.compile(r"error|warn|fail|timeout|out of memory|exception", re.I)


def log_trouble(path: Path, lines: int = 12) -> list[str]:
    """The last lines of the engine's log that sound like trouble. It holds no text of chats (the engine logs none)."""
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 400_000))
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return []
    seen: dict[str, int] = {}  # each trouble once, the newest last: one repeated line must not hide the others
    for x in text.splitlines():
        if BAD.search(x) and "common_fit_params" not in x:  # that one comes with every load and means nothing here
            x = re.sub(r"^[\d.:]+\s+", "", x.strip())[:240]  # without the engine's clock
            seen[x] = seen.pop(x, 0) + 1
    return [x + (f" ({n} times)" if n > 1 else "") for x, n in seen.items()][-lines:]


def scrub(text: str) -> str:
    """Without the person's Windows name and folders, and without addresses on the network."""
    text = re.sub(r"(?i)([a-z]:[\\/]+users[\\/]+|/home/|/Users/)[^\\/\s\"']+", r"\1<me>", text)
    return re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", lambda m: m[0] if m[0].startswith("127.") else "<address>", text)


def windows_version() -> str:
    if not resources.IS_WIN:
        return ""
    try:
        return subprocess.run(["cmd", "/c", "ver"], capture_output=True, text=True, timeout=10,
                              creationflags=subprocess.CREATE_NO_WINDOW).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def report(rows: list[tuple[str, object]], trouble: list[str]) -> str:
    out = ["YSSVirus Assistant, about this PC"]
    out += [f"{k}: {v}" for k, v in rows if v not in (None, "", [])]
    out += ["", "Last trouble in the engine's log:", *trouble] if trouble else ["", "No trouble in the engine's log."]
    return scrub("\n".join(out))
