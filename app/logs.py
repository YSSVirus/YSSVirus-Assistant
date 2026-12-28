"""Logs kept by the gateway, in data/logs/ (standard library only, like aictl.py and gateway.py).

- Activity log (activity.jsonl): one line per change: sign-ins, accounts and access, connections to other
  PCs, sharing, adapters (LoRA), models loaded or unloaded, and the assistant's actions (tools). Secrets
  (passwords, tokens, codes) are never written. Over 5 MB the file is gzipped beside it and a new one starts;
  nothing is ever deleted.
- Conversation log (chats-YYYY-MM.jsonl.gz): every message of the chats saved on this server, with the
  model's thinking and the actions it took, the steps of a chain or a called AI ("st") and the improved text
  that was sent instead of the person's ("im"), appended once per new or changed message. Compact: short keys,
  gzip, attachments by name only. Deleting or regenerating a chat doesn't remove what was logged.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

import atomic

ROTATE_BYTES = 5_000_000
_SECRET = re.compile(r"pass|token|secret|code|otp|recovery|cookie|key", re.I)
_SAFE = {"exit_code", "status"}


class _Secret:
    @staticmethod
    def search(k: str) -> bool:
        return k not in _SAFE and bool(_SECRET.search(k))


SECRET = _Secret()
MAX_STR = 300


def clean(value, depth: int = 0, limit: int = MAX_STR):
    """What may go in the log: secrets dropped, long strings cut, nesting limited."""
    if isinstance(value, dict):
        if depth > 2:
            return "…"
        return {str(k): clean(v, depth + 1, limit) for k, v in value.items() if not SECRET.search(str(k))}
    if isinstance(value, list):
        return [clean(v, depth + 1, limit) for v in value[:20]] + (["…"] if len(value) > 20 else [])
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + "…"
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:limit]


def _lines_newest_first(paths: list[Path], max_lines: int) -> list[str]:
    out: list[str] = []
    for p in paths:
        try:
            if p.suffix == ".gz":
                with gzip.open(p, "rt", encoding="utf-8", errors="replace") as f:
                    lines = f.read().splitlines()
            else:
                lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except (OSError, EOFError, gzip.BadGzipFile):
            continue
        out.extend(reversed(lines))
        if len(out) >= max_lines:
            break
    return out[:max_lines]


class ActivityLog:
    KINDS = ("signin", "access", "connection", "adapter", "model", "tool", "chats", "memory", "system", "lab", "training")

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.dir = self.data_dir / "logs"
        self.file = self.dir / "activity.jsonl"
        self.lock = threading.Lock()

    def add(self, kind: str, action: str, who: dict | None = None, ip: str = "", ok: bool = True, **details) -> dict:
        user = details.pop("user", None)
        limit = 2000 if kind == "tool" else MAX_STR  # the exact command someone allowed is worth keeping
        entry = {"t": round(time.time(), 1), "kind": kind, "action": str(action)[:80],
                 "user": (who or {}).get("name") or user or ("owner" if who else "-"),
                 "via": (who or {}).get("via"), "ip": ip, "ok": bool(ok)}
        entry.update({k: clean(v, 0, limit) for k, v in details.items()
                      if v is not None and not SECRET.search(k) and k not in entry})
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        with self.lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            if self.file.exists() and self.file.stat().st_size > ROTATE_BYTES:
                stem, n = f"activity-{time.strftime('%Y%m%d-%H%M%S')}", 0
                while (old := self.dir / f"{stem}{f'-{n}' if n else ''}.jsonl.gz").exists():
                    n += 1  # never overwrite an older part
                with open(self.file, "rb") as src, gzip.open(old, "wb") as dst:
                    dst.write(src.read())
                self.file.write_text("", encoding="utf-8")
            with open(self.file, "a", encoding="utf-8") as f:
                f.write(line)
        return entry

    def files(self) -> list[Path]:
        """Newest first: the current file, the gzipped older ones, then the old tools.log (before data/logs)."""
        def order(p: Path):  # activity-YYYYmmdd-HHMMSS[-n].jsonl.gz
            parts = p.name[len("activity-"):-len(".jsonl.gz")].split("-")
            return parts[0], parts[1] if len(parts) > 1 else "", int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        older = sorted(self.dir.glob("activity-*.jsonl.gz"), key=order, reverse=True) if self.dir.exists() else []
        legacy = self.data_dir / "tools.log"
        return [self.file, *older] + ([legacy] if legacy.exists() else [])

    def read(self, who: dict | None = None, kind: str | None = None, limit: int = 200) -> list[dict]:
        """Newest first. Admins (or who=None, the CLI) see everyone's; others only their own."""
        mine = None if who is None or who.get("role") == "admin" else (who.get("name") or "owner")
        out = []
        for line in _lines_newest_first(self.files(), 20000):
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if "kind" not in e:  # an entry from the old tools.log (folder changes were logged there too)
                e = {**e, "kind": "access", "action": "folders", "details": e.get("args")} if e.get("tool") == "access"                     else {**e, "kind": "tool", "action": e.get("tool")}
            if kind and e.get("kind") != kind:
                continue
            if mine and e.get("user") != mine:
                continue
            if e.get("kind") == "tool":
                e.setdefault("tool", e.get("action"))
            out.append(e)
            if len(out) >= limit:
                break
        return out


def _text(v) -> str:
    if isinstance(v, str):
        return v
    if isinstance(v, list):  # OpenAI-style parts: keep the text, name the rest
        return "\n".join(p.get("text", "") if isinstance(p, dict) and p.get("type") == "text" else "[image]"
                         for p in v)
    return "" if v is None else str(v)


def _written(m: dict) -> dict:
    """What a model wrote (an answer, or one step of it): text and thinking whole, actions by name and cut arguments."""
    rounds = m.get("rounds") or []
    text = "\n\n".join([_text(r.get("content")) for r in rounds if r.get("content")] + [_text(m.get("content"))]).strip()
    think = "\n---\n".join(x for x in [*(_text(r.get("reasoning")) for r in rounds), _text(m.get("reasoning"))] if x).strip()
    e = {"x": text}
    if think:
        e["th"] = think
    if m.get("think_ms"):
        e["ms"] = m["think_ms"]
    if m.get("model"):
        e["md"] = m["model"]
    calls = [[c.get("name"), clean(c.get("arguments") or "")[:200] if isinstance(c.get("arguments"), str)
              else clean(c.get("arguments")), c.get("status")] for r in rounds for c in r.get("calls") or []]
    if calls:
        e["tl"] = calls
    if m.get("error"):
        e["err"] = clean(m["error"])
    if m.get("stopped"):
        e["stop"] = True
    return e


def _step(s: dict) -> dict:
    """A step: name, profile, how it ended, when it started and how long it took (ms), then what it wrote. What it was
    given isn't logged: that is the person's message and other steps' text, which are here already, and file text."""
    e = {"n": str(s.get("name") or "")[:80], "p": str(s.get("profile") or "")[:80], "s": str(s.get("state") or "")[:20],
         **{k: s[f] for k, f in (("at", "started"), ("took", "ms")) if isinstance(s.get(f), (int, float))}}
    if s.get("instead"):  # the person chose the model that was loaded
        e["p2"] = str(s["instead"])[:80]
    if s.get("why"):
        e["why"] = clean(str(s["why"]))
    return {**e, **_written(s)}


def compact_message(m: dict) -> dict:
    """One message in a few short keys. Text and thinking are kept whole; attachments only by name."""
    e = {"r": "u" if m.get("role") == "user" else "a", "m": str(m.get("id", ""))[:40], **_written(m)}
    improved = m.get("improved")
    if isinstance(improved, dict) and improved.get("text"):  # what the model really got; "x" is what the person wrote
        e["im"] = _text(improved["text"])
    steps = [_step(s) for s in m.get("steps") or [] if isinstance(s, dict)]
    if any("at" in s for s in steps):
        e["st"] = steps
    atts = [a.get("name") or a.get("kind") or "file" for a in m.get("attachments") or [] if isinstance(a, dict)]
    if atts:
        e["at"] = atts
    return e


class ChatLog:
    """Append-only, compact log of every conversation saved on this server."""

    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "logs"
        self.index_file = self.dir / "chats-index.json"
        self.lock = threading.Lock()
        self._index: dict | None = None

    def _load_index(self) -> dict:
        if self._index is None:
            try:
                self._index = json.loads(self.index_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._index = {}
        return self._index

    def record(self, chat: dict, user: str) -> int:
        """Log the messages of `chat` that are new or changed since last time. Returns how many."""
        cid = str(chat.get("id", ""))
        msgs = [m for m in chat.get("messages") or [] if isinstance(m, dict)]
        with self.lock:
            idx = self._load_index()
            seen = idx.setdefault(cid, {})
            out = []
            now = round(time.time(), 1)
            for m in msgs:
                e = compact_message(m)
                if not e["x"] and not e.get("th") and not e.get("tl") and not e.get("st"):
                    continue  # still streaming / empty
                h = hashlib.sha1(json.dumps(e, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]
                key = e["m"] or h
                if seen.get(key) == h:
                    continue
                e = {"t": now, "u": user, "c": cid, **({"ed": 1} if key in seen else {}), **e}
                if not out:
                    e["ti"] = str(chat.get("title") or "")[:120]
                seen[key] = h
                out.append(e)
            if not out:
                return 0
            self.dir.mkdir(parents=True, exist_ok=True)
            data = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in out).encode("utf-8")
            with open(self.dir / f"chats-{time.strftime('%Y-%m')}.jsonl.gz", "ab") as f:
                f.write(gzip.compress(data))  # one gzip member per save: a valid multi-member file
            tmp = self.index_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(idx, ensure_ascii=False), encoding="utf-8")
            atomic.replace(tmp, self.index_file)
            return len(out)

    def files(self) -> list[Path]:
        return sorted(self.dir.glob("chats-*.jsonl.gz")) if self.dir.exists() else []

    def size(self) -> int:
        return sum(p.stat().st_size for p in self.files())

    def entries(self, user: str | None = None, chat: str | None = None):
        """Oldest first. user=None: everyone's."""
        for p in self.files():
            try:
                with gzip.open(p, "rt", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        try:
                            e = json.loads(line)
                        except ValueError:
                            continue
                        if (user is None or e.get("u") == user) and (chat is None or e.get("c") == chat):
                            yield e
            except (OSError, EOFError, gzip.BadGzipFile):
                continue
