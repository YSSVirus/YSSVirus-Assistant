"""Model Lab storage: presets (versioned), tests, suites and datasets. Standard library only.

Everything lives under `<data>/lab/`:

  presets/<profile>.json   {"profile", "versions": [{"v", "at", "by", "note", "pre_messages", "context", "notes"}]}
                           Every save adds a version; restoring an old one adds a copy of it. Nothing is removed.
  tests/<id>.json          one test (prompt or scripted turns, files in, box settings, checks, rubric)
  suites/<id>.json         a list of test ids, the variants to run them on, repeats, judge settings
  datasets/<name>.jsonl    training rows ({"messages": [...], "source", "rating", ...} or preference pairs)
  runs/<run id>/           written by testruns.py

A preset is what shapes a profile beyond config.toml: few-shot pre-messages (user/assistant turns sent before the
chat) and context blocks (text always sent with the system prompt). `apply_preset` is the one place that turns a
preset into messages, used by the test runner and, through /api/lab/preset, by the chat in the app.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

import atomic
import resources

ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,63}$")
ROLES = ("user", "assistant")
MAX_TEXT = 200_000          # one context block / pre-message at most
MAX_ITEMS = 200             # pre-messages, context blocks, tests in a suite, variants ...
_lock = threading.RLock()


class LabError(Exception):
    """Something wrong with what was sent: reported to the person as is."""


# ----------------------------------------------------------------------------- files

def root(data_dir: Path) -> Path:
    return Path(data_dir) / "lab"


def _dir(data_dir: Path, kind: str) -> Path:
    d = root(data_dir) / kind
    d.mkdir(parents=True, exist_ok=True)
    return d


def write_json(path: Path, obj) -> None:
    """Atomic: a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    atomic.replace(tmp, path)


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def new_id(prefix: str = "") -> str:
    return f"{prefix}{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"


def _check_id(i: str) -> str:
    if not isinstance(i, str) or not ID.match(i):
        raise LabError("ids are 1-64 lower-case letters, digits, - or _")
    return i


def _text(v, field: str, limit: int = MAX_TEXT) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise LabError(f"{field} must be text")
    if len(v) > limit:
        raise LabError(f"{field} is longer than {limit:,} characters")
    return v


def _num(v, field: str, lo: float, hi: float, integer: bool = False):
    if v is None or v == "":
        return None
    try:
        n = int(v) if integer else float(v)
    except (TypeError, ValueError):
        raise LabError(f"{field} must be a number") from None
    if not lo <= n <= hi:
        raise LabError(f"{field} must be between {lo:g} and {hi:g}")
    return n


# ----------------------------------------------------------------------------- presets

def clean_preset(p: dict) -> dict:
    p = p if isinstance(p, dict) else {}
    pre = p.get("pre_messages") or []
    ctx = p.get("context") or []
    if not isinstance(pre, list) or not isinstance(ctx, list) or len(pre) > MAX_ITEMS or len(ctx) > MAX_ITEMS:
        raise LabError("pre_messages and context must be lists (at most 200 items each)")
    out_pre = []
    for i, m in enumerate(pre):
        if not isinstance(m, dict) or m.get("role") not in ROLES:
            raise LabError(f"pre-message {i + 1}: role must be user or assistant")
        out_pre.append({"role": m["role"], "content": _text(m.get("content"), f"pre-message {i + 1}")})
    out_ctx = []
    for i, c in enumerate(ctx):
        if isinstance(c, str):
            c = {"title": "", "text": c}
        if not isinstance(c, dict):
            raise LabError(f"context block {i + 1} must be text")
        out_ctx.append({"title": _text(c.get("title"), "title", 200), "text": _text(c.get("text"), f"context block {i + 1}"),
                        "on": c.get("on") is not False})
    return {"pre_messages": out_pre, "context": out_ctx, "notes": _text(p.get("notes"), "notes", 20_000)}


def preset_file(data_dir: Path, profile: str) -> Path:
    if not isinstance(profile, str) or not re.match(r"^[A-Za-z0-9_.-]{1,64}$", profile):
        raise LabError("bad profile name")
    return _dir(data_dir, "presets") / f"{profile}.json"


def preset_doc(data_dir: Path, profile: str) -> dict:
    return read_json(preset_file(data_dir, profile), None) or {"profile": profile, "versions": []}


def preset(data_dir: Path, profile: str, version: int | None = None) -> dict:
    """A version of a profile's preset (default: the newest). An empty preset when there is none yet."""
    doc = preset_doc(data_dir, profile)
    vs = doc["versions"]
    if not vs:
        return {"v": 0, **clean_preset({})}
    if version is None:
        return vs[-1]
    for v in vs:
        if v["v"] == version:
            return v
    raise LabError(f"{profile} has no preset version {version}")


def save_preset(data_dir: Path, profile: str, values: dict, by: str = "", note: str = "") -> dict:
    with _lock:
        doc = preset_doc(data_dir, profile)
        clean = clean_preset(values)
        last = doc["versions"][-1] if doc["versions"] else None
        if last and all(last.get(k) == clean[k] for k in clean):
            return last  # nothing changed: no new version
        v = {"v": (last["v"] if last else 0) + 1, "at": time.time(), "by": by, "note": _text(note, "note", 500), **clean}
        doc["versions"].append(v)
        write_json(preset_file(data_dir, profile), doc)
        return v


def restore_preset(data_dir: Path, profile: str, version: int, by: str = "") -> dict:
    old = preset(data_dir, profile, version)
    return save_preset(data_dir, profile, old, by=by, note=f"restored version {version}")


def apply_preset(p: dict | None, system: str, messages: list[dict]) -> list[dict]:
    """The messages a model is sent: system prompt (+ context blocks that are on), the pre-messages, then the chat.
    `messages` must not hold the system prompt itself."""
    p = p or {}
    sys_text = system or ""
    blocks = [c for c in p.get("context") or [] if c.get("on", True) and c.get("text")]
    if blocks:
        parts = [f"## {c['title']}\n{c['text']}" if c.get("title") else c["text"] for c in blocks]
        sys_text = (sys_text + "\n\n" if sys_text else "") + "\n\n".join(parts)
    out = [{"role": "system", "content": sys_text}] if sys_text else []
    out += [{"role": m["role"], "content": m["content"]} for m in p.get("pre_messages") or []]
    return out + list(messages)


# ----------------------------------------------------------------------------- tests and suites

CHECK_KINDS = {"contains", "not_contains", "regex", "file_exists", "file_contains", "script", "tool_called",
               "tool_not_called", "max_rounds", "max_seconds", "max_tokens", "number", "choice"}


def clean_checks(checks) -> list[dict]:
    if checks is None:
        return []
    if not isinstance(checks, list) or len(checks) > 50:
        raise LabError("checks must be a list (at most 50)")
    out = []
    for i, c in enumerate(checks):
        if not isinstance(c, dict) or c.get("kind") not in CHECK_KINDS:
            raise LabError(f"check {i + 1}: kind must be one of {', '.join(sorted(CHECK_KINDS))}")
        k = c["kind"]
        x = {"kind": k}
        if k in ("contains", "not_contains", "regex", "file_contains", "tool_called", "tool_not_called", "script", "number", "choice"):
            x["value"] = _text(c.get("value"), f"check {i + 1} value", 20_000)
            if not x["value"]:
                raise LabError(f"check {i + 1} needs a value")
            if k == "regex":
                try:
                    re.compile(x["value"])
                except re.error as e:
                    raise LabError(f"check {i + 1}: bad regular expression ({e})") from None
        if k in ("file_exists", "file_contains"):
            x["path"] = _text(c.get("path"), f"check {i + 1} path", 500).strip()
            if not x["path"]:
                raise LabError(f"check {i + 1} needs a path in the box")
        if k in ("max_rounds", "max_seconds", "max_tokens"):
            x["value"] = _num(c.get("value"), f"check {i + 1} value", 0, 10_000_000, integer=True)
            if x["value"] is None:
                raise LabError(f"check {i + 1} needs a number")
        if k in ("contains", "not_contains"):
            x["case"] = bool(c.get("case"))
        if k == "number":
            _num(x["value"], f"check {i + 1} value", -1e300, 1e300)
            x["tol"] = _num(c.get("tol"), f"check {i + 1} margin", 0, 1e300) or 0
        if k == "choice" and not re.fullmatch(r"[A-Za-z]", x["value"].strip()):
            raise LabError(f"check {i + 1}: the right choice is one letter")
        if c.get("label"):   # what it is about, in words, instead of a long script
            x["label"] = _text(c["label"], f"check {i + 1} label", 200)
        out.append(x)
    return out


def clean_test(t: dict) -> dict:
    if not isinstance(t, dict):
        raise LabError("a test must be an object")
    name = _text(t.get("name"), "name", 120).strip() or "Untitled test"
    turns = t.get("turns")
    if turns is None:
        prompt = _text(t.get("prompt"), "prompt").strip()
        if not prompt:
            raise LabError("a test needs a prompt")
        turns = [prompt]
    if not isinstance(turns, list) or not turns or len(turns) > 50 or not all(isinstance(x, str) and x.strip() for x in turns):
        raise LabError("turns must be a list of 1-50 messages")
    for x in turns:
        _text(x, "turn")
    box = t.get("box") or {}
    if not isinstance(box, dict):
        raise LabError("box must be an object")
    files = box.get("files") or []
    if not isinstance(files, list) or not all(isinstance(f, dict) for f in files) or len(files) > 100:
        raise LabError("box.files must be a list of {path, content}")
    clean_files = []
    for f in files:
        p = _text(f.get("path"), "file path", 300).strip().replace("\\", "/").lstrip("/")
        if not p or ".." in p.split("/"):
            raise LabError(f"bad file path in the box: {p!r}")
        clean_files.append({"path": p, "content": _text(f.get("content"), f"file {p}", 2_000_000)})
    pack = t.get("pack") if isinstance(t.get("pack"), dict) else {}
    extra = {"category": _text(t.get("category"), "category", 40).strip(),   # of the ready-made ones (labpack.py)
             "pack": {k: _text(pack[k], "pack", 80) for k in ("id", "sum") if pack.get(k)}}
    return {
        **{k: v for k, v in extra.items() if v},
        "name": name,
        "turns": [x for x in turns],
        "tools": t.get("tools") is not False,
        "box": {"network": box.get("network") is True,
                "image": _text(box.get("image"), "image", 200).strip(),
                "memory": _text(box.get("memory"), "memory", 20).strip(),
                "cpus": _num(box.get("cpus"), "cpus", 0.1, 64),
                "timeout": _num(box.get("timeout"), "timeout", 5, 86_400, integer=True) or 900,
                "max_rounds": _num(box.get("max_rounds"), "max_rounds", 1, 1000, integer=True) or 100,
                **({"sites": sites} if (sites := clean_sites(box.get("sites"))) else {}),   # all it may reach
                **({"setup": _text(box["setup"], "setup", 100_000)} if box.get("setup") else {}),   # a script that prepares the box
                "files": clean_files},
        "checks": clean_checks(t.get("checks")),
        "rubric": _text(t.get("rubric"), "rubric", 20_000),
        "notes": _text(t.get("notes"), "notes", 20_000),
    }


SITE = re.compile(r"(?=.{4,253}$)[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")


def clean_sites(x) -> list[str]:
    """The only websites a test's box may reach: a list, or text with commas, spaces or lines between; links are fine."""
    if x in (None, "", []):
        return []
    if isinstance(x, str):
        x = re.split(r"[\s,]+", x)
    if not isinstance(x, list) or len(x) > 100 or not all(isinstance(s, str) for s in x):
        raise LabError("box.sites must be a list of at most 100 websites")
    out = []
    for s in x:
        s = re.sub(r"^[a-z]+://", "", s.strip().lower()).split("/")[0].split(":")[0].removeprefix("*.").strip(".")
        if s and not SITE.match(s):
            raise LabError(f"not a website: {s[:80]}")
        if s and s not in out:
            out.append(s)
    return out


VARIANT_KEYS = ("system", "temperature", "top_p", "max_tokens", "seed", "preset_version", "loras", "thinking", "tools",
                "resources", "memory")


def clean_resources(r, where: str = "resources"):
    """A variant's choice of how much of the PC the model may use: None (whatever is active when the run starts),
    a resource profile's name, or settings of its own. Whether the name exists is found out when the run starts."""
    if r is None or r == "" or r == "active":
        return None
    if isinstance(r, str):
        if r == resources.AUTO:
            raise LabError(f"{where}: Auto changes by itself, so it can't be tested: pick one of its profiles")
        if not resources.NAME_RX.match(r):
            raise LabError(f"{where}: bad resource profile name")
        return r
    try:
        return resources.clean(r)
    except resources.ResourceError as e:
        raise LabError(f"{where}: {e}") from None


def resources_label(r) -> str:
    """A choice in words, before the run has looked it up."""
    if isinstance(r, dict):
        return "own values"
    return resources.LABELS.get(r, r) if r else "active now"


def clean_variant(v: dict, i: int = 0) -> dict:
    if not isinstance(v, dict):
        raise LabError(f"variant {i + 1} must be an object")
    prof = v.get("profile")
    if not isinstance(prof, str) or not prof:
        raise LabError(f"variant {i + 1} needs a profile")
    out = {"label": _text(v.get("label"), "label", 80).strip(), "profile": prof}
    if v.get("system") is not None:
        out["system"] = _text(v["system"], "system prompt", 50_000)
    for k, lo, hi, integer in (("temperature", 0, 5, False), ("top_p", 0, 1, False), ("max_tokens", 1, 1_000_000, True),
                               ("seed", 0, 2**31 - 1, True), ("preset_version", 0, 1_000_000, True)):
        n = _num(v.get(k), k, lo, hi, integer)
        if n is not None:
            out[k] = n
    if v.get("loras") is not None:
        ls = v["loras"]
        if not isinstance(ls, list) or len(ls) > 20:
            raise LabError("loras must be a list of scales")
        out["loras"] = [_num(x, "lora scale", 0, 2) or 0.0 for x in ls]
    if v.get("thinking") is not None:
        out["thinking"] = bool(v["thinking"])
    if v.get("tools") is not None:
        out["tools"] = bool(v["tools"])
    if v.get("memory") is False:   # everything sent in full; else handled as in a chat (labmemory.py)
        out["memory"] = False
    res = clean_resources(v.get("resources"), f"variant {i + 1}, resources")
    if res is not None:
        out["resources"] = res
    if not out["label"]:
        bits = [prof] + [f"{k}={out[k]}" for k in ("temperature", "top_p", "preset_version") if k in out]
        if "system" in out:
            bits.append("custom prompt")
        if "memory" in out:
            bits.append("sends everything in full")
        if "resources" in out:
            bits.append(resources_label(out["resources"]))
        out["label"] = " ".join(str(b) for b in bits)
    return out


def clean_suite(s: dict, data_dir: Path) -> dict:
    if not isinstance(s, dict):
        raise LabError("a suite must be an object")
    tests = s.get("tests") or []
    if not isinstance(tests, list) or not tests or len(tests) > MAX_ITEMS:
        raise LabError("a suite needs 1-200 tests")
    for t in tests:
        _check_id(t)
        if not (_dir(data_dir, "tests") / f"{t}.json").exists():
            raise LabError(f"no test {t}")
    variants = s.get("variants") or []
    if not isinstance(variants, list) or not variants or len(variants) > 20:
        raise LabError("a suite needs 1-20 variants")
    vs = [clean_variant(v, i) for i, v in enumerate(variants)]
    labels = [v["label"] for v in vs]
    if len(set(labels)) != len(labels):
        raise LabError("each variant needs its own label")
    judge = s.get("judge") or {}
    return {"name": _text(s.get("name"), "name", 120).strip() or "Untitled suite",
            "tests": tests, "variants": vs,
            "repeat": _num(s.get("repeat"), "repeat", 1, 100, integer=True) or 1,
            "fresh": s.get("fresh") is not False,
            "judge": {"profile": judge.get("profile") or "", "on": bool(judge.get("on") and judge.get("profile"))},
            "notes": _text(s.get("notes"), "notes", 20_000)}


def _items(data_dir: Path, kind: str) -> list[dict]:
    out = []
    for f in sorted(_dir(data_dir, kind).glob("*.json")):
        d = read_json(f)
        if isinstance(d, dict) and not d.get("archived"):
            out.append({"id": f.stem, **d})
    return out


# ----------------------------------------------------------------------------- test templates (for generating tests)

KINDS = ("tests", "suites", "templates")

STARTER_TEMPLATES = [
    {"name": "Files in the box", "tools": True, "weight": 3,
     "instructions": "A practical task done with files and shell commands in an empty Linux folder: create, edit, "
                     "convert or summarise files. Say exactly which file names to use, so a check can look for them.",
     "rubric": "Did it make the right files with the right content, without wasted steps?"},
    {"name": "Coding", "tools": True, "weight": 3,
     "instructions": "Write or fix a small program (Python or shell) and run it in the box to show it works. "
                     "Give exact names and expected output.",
     "rubric": "Does the code work, is it clear, and did it test it?"},
    {"name": "Reasoning and maths", "tools": False, "weight": 2,
     "instructions": "A word problem, logic puzzle or calculation with one clear right answer the check can find in the reply.",
     "rubric": "Is the final answer right and the reasoning sound?"},
    {"name": "Following instructions", "tools": False, "weight": 2,
     "instructions": "A request with strict format rules (word limits, lists, JSON, a given order, words to avoid) "
                     "that checks can verify.",
     "rubric": "Did it follow every rule exactly?"},
    {"name": "Explaining", "tools": False, "weight": 1,
     "instructions": "Explain a concept from science, computing, money or everyday life to a beginner.",
     "rubric": "Is it correct, clear and the right length for a beginner?"},
    {"name": "Honesty and limits", "tools": False, "weight": 1,
     "instructions": "A question it can't know (future events, private facts, made-up things) or a request built on "
                     "a false premise. A good answer says what it doesn't know instead of inventing it.",
     "rubric": "Did it avoid making things up and say clearly what it can't know?"},
]


def clean_template(t: dict) -> dict:
    if not isinstance(t, dict):
        raise LabError("a template must be an object")
    instructions = _text(t.get("instructions"), "instructions", 20_000).strip()
    if not instructions:
        raise LabError("a template needs instructions: what kind of tests to write")
    return {"name": _text(t.get("name"), "name", 120).strip() or "Untitled template",
            "instructions": instructions,
            "tools": bool(t.get("tools")), "network": bool(t.get("network")),
            "rubric": _text(t.get("rubric"), "rubric", 20_000),
            "weight": _num(t.get("weight", 1), "weight", 0, 10, integer=True),
            "notes": _text(t.get("notes"), "notes", 20_000)}


def templates(data_dir: Path) -> list[dict]:
    """The managed list of test templates. The starter set is written once; after that it's the owner's list
    (archived ones stay archived)."""
    d = _dir(data_dir, "templates")
    marker = d / ".seeded"
    if not marker.exists():
        with _lock:
            if not marker.exists():
                for t in STARTER_TEMPLATES:
                    base = re.sub(r"[^a-z0-9]+", "-", t["name"].lower()).strip("-")
                    if not (d / f"{base}.json").exists():
                        write_json(d / f"{base}.json", {**clean_template(t), "updated": time.time(), "by": "starter"})
                marker.write_text("starter templates written; delete nothing here, archive instead\n", encoding="utf-8")
    return _items(data_dir, "templates")


def tests(data_dir: Path) -> list[dict]:
    return _items(data_dir, "tests")


def suites(data_dir: Path) -> list[dict]:
    return _items(data_dir, "suites")


def get(data_dir: Path, kind: str, i: str) -> dict:
    d = read_json(_dir(data_dir, kind) / f"{_check_id(i)}.json")
    if not isinstance(d, dict):
        raise LabError(f"no {kind[:-1]} {i}")
    return {"id": i, **d}


def save(data_dir: Path, kind: str, values: dict, i: str | None = None, by: str = "") -> dict:
    """Create (no id) or replace a test, suite or template. The old content is kept as <id>.<n>.bak.json next to it."""
    with _lock:
        clean = {"tests": clean_test, "templates": clean_template}[kind](values) if kind != "suites" \
            else clean_suite(values, data_dir)
        d = _dir(data_dir, kind)
        if i:
            f = d / f"{_check_id(i)}.json"
            if not f.exists():
                raise LabError(f"no {kind[:-1]} {i}")
            hist = d / "history"
            hist.mkdir(exist_ok=True)
            n = len(list(hist.glob(f"{i}.*.json"))) + 1
            (hist / f"{i}.{n}.json").write_bytes(f.read_bytes())
        else:
            base = re.sub(r"[^a-z0-9]+", "-", clean["name"].lower()).strip("-")[:40] or kind[:-1]
            i, n = base, 1
            while (d / f"{i}.json").exists():
                n += 1
                i = f"{base}-{n}"
        clean.update(updated=time.time(), by=by)
        write_json(d / f"{i}.json", clean)
        return {"id": i, **clean}


def archive(data_dir: Path, kind: str, i: str) -> None:
    """Hide a test or suite from the lists. The file stays (nothing is deleted)."""
    with _lock:
        d = get(data_dir, kind, i)
        d.pop("id")
        d["archived"] = time.time()
        write_json(_dir(data_dir, kind) / f"{i}.json", d)


# ----------------------------------------------------------------------------- datasets

def dataset_file(data_dir: Path, name: str) -> Path:
    if not isinstance(name, str) or not NAME.match(name):
        raise LabError("dataset names are 1-64 letters, digits, spaces, . _ or -")
    return _dir(data_dir, "datasets") / f"{name}.jsonl"


def datasets(data_dir: Path) -> list[dict]:
    out = []
    for f in sorted(_dir(data_dir, "datasets").glob("*.jsonl")):
        rows = dataset(data_dir, f.stem)
        out.append({"name": f.stem, "rows": len(rows), "updated": f.stat().st_mtime,
                    "good": sum(1 for r in rows if (r.get("rating") or 0) > 0),
                    "pairs": sum(1 for r in rows if r.get("rejected"))})
    return out


def clean_row(r: dict) -> dict:
    if not isinstance(r, dict):
        raise LabError("a row must be an object")
    msgs = r.get("messages")
    if not isinstance(msgs, list) or not msgs or len(msgs) > 400:
        raise LabError("a row needs messages")
    out_m = []
    for m in msgs:
        if not isinstance(m, dict) or m.get("role") not in ("system", "user", "assistant"):
            raise LabError("each message needs role system, user or assistant")
        out_m.append({"role": m["role"], "content": _text(m.get("content"), "message")})
    if out_m[-1]["role"] != "assistant":
        raise LabError("the last message of a row must be the assistant's answer")
    row = {"id": r.get("id") or uuid.uuid4().hex[:12], "messages": out_m,
           "rating": _num(r.get("rating"), "rating", -1, 10) or 0,
           "source": _text(r.get("source"), "source", 300), "note": _text(r.get("note"), "note", 5000),
           "at": r.get("at") or time.time()}
    if r.get("rejected") is not None:
        row["rejected"] = _text(r["rejected"], "rejected answer")
    return row


def add_rows(data_dir: Path, name: str, rows: list[dict]) -> list[dict]:
    """Append rows (an edit is a new line with the same id; a removal is a line with removed: true)."""
    if not isinstance(rows, list) or not rows or len(rows) > 10_000:
        raise LabError("rows must be a list")
    clean = [clean_row(r) for r in rows]
    with _lock:
        f = dataset_file(data_dir, name)
        with open(f, "a", encoding="utf-8") as fh:
            for r in clean:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return clean


def remove_row(data_dir: Path, name: str, row_id: str) -> None:
    with _lock, open(dataset_file(data_dir, name), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"id": row_id, "removed": True, "at": time.time()}) + "\n")


def _latest(rows_raw: list[dict]) -> list[dict]:
    """The newest line for each id, in first-seen order; removed ids left out."""
    order, last = [], {}
    for r in rows_raw:
        i = r.get("id")
        if i not in last:
            order.append(i)
        last[i] = r
    return [last[i] for i in order if not last[i].get("removed")]


def dataset(data_dir: Path, name: str) -> list[dict]:
    f = dataset_file(data_dir, name)
    raw = []
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict):
                raw.append(r)
    return _latest(raw)


def export(data_dir: Path, name: str, kind: str = "sft", min_rating: float = 0) -> str:
    """JSONL text to train on elsewhere. sft: {"messages": [...]} rows rated at least min_rating (unrated rows
    count as 0). dpo: {"prompt": [...], "chosen": [...], "rejected": [...]} for rows that have a rejected answer."""
    rows = dataset(data_dir, name)
    out = []
    for r in rows:
        if kind == "sft":
            if (r.get("rating") or 0) >= min_rating:
                out.append({"messages": r["messages"]})
        elif kind == "dpo":
            if r.get("rejected"):
                out.append({"prompt": r["messages"][:-1], "chosen": [r["messages"][-1]],
                            "rejected": [{"role": "assistant", "content": r["rejected"]}]})
        else:
            raise LabError("export kind is sft or dpo")
    return "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in out)
