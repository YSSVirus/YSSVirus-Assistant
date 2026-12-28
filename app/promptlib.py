"""The template library: ready-made prompts (prompts_ready.py) and each person's own, plus which ones they starred.

A template is a "role" (how the assistant works: a system prompt for a chat or a profile) or a "task" (a message with blanks).
A person's own are in data/templates/<person>.json. The ready-made ones can't be changed: "change" makes a copy of its own.
A deleted one stays in the file under `removed`.

Folders: an own template is in the folder its `cat` names. A ready-made one can be put in a folder too (`filed`); it stays in its
own group as well. `folders` keeps the names, so an empty folder stays. Deleting a folder never deletes what is in it.

Profiles: `resolve` turns a profile's system prompt into the text that is used. "@code" stands for a base template, and the
one-line prompts that profiles came with until v82 stand for the base that replaced them, so config.toml needn't change.

Standard library only.
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from pathlib import Path

import atomic
import prompts_ready

KINDS = ("role", "task")
MAX_OWN = 300
MAX_TEXT = 20000    # as long as a system prompt may be (config_edit.py)
MAX_TITLE = 80
MAX_WHAT = 160
MAX_CAT = 40
MAX_FOLDERS = 100
BASE_IDS = tuple(x[0] for x in prompts_ready.BASE)
OWN_CAT = "My templates"

_lock = threading.RLock()


class TemplateError(Exception):
    """Something the person should hear about."""


def ready() -> list[dict]:
    """The ready-made templates, the base ones first."""
    out = [{"id": i, "kind": "role", "cat": "Base", "title": t, "what": w, "text": x} for i, t, w, x in prompts_ready.BASE]
    out += [{"id": i, "kind": "role", "cat": "Specialists", "title": t, "what": w, "text": x} for i, t, w, x in prompts_ready.ROLES]
    return out + [{"id": i, "kind": "task", "cat": c, "title": t, "what": w, "text": x} for i, c, t, w, x in prompts_ready.TASKS]


READY = {t["id"]: t for t in ready()}


def resolve(text):
    """The system prompt a profile really uses."""
    if not isinstance(text, str):
        return text
    t = text.strip()
    base = t[1:] if t.startswith("@") and t[1:] in READY and READY[t[1:]]["kind"] == "role" else prompts_ready.OLD.get(t)
    return READY[base]["text"] if base else text


def short(text):
    """The other way round: a base template that wasn't changed is saved as "@code", so it follows later improvements."""
    t = text.replace("\r\n", "\n").strip() if isinstance(text, str) else None
    return next((f"@{i}" for i in BASE_IDS if READY[i]["text"] == t), text)


def resolve_profiles(profiles: dict) -> dict:
    """These profiles with their system prompts as they are used (changed in place)."""
    for p in profiles.values():
        if isinstance(p, dict) and isinstance(p.get("system"), str):
            p["system"] = resolve(p["system"])
    return profiles


# ---------------------------------------------------------------------------- a person's own

def _file(data_dir: Path, person: str) -> Path:
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", person or "owner").strip(".") or "owner"
    return Path(data_dir) / "templates" / f"{name[:64]}.json"


def _read(data_dir: Path, person: str) -> dict:
    p = _file(data_dir, person)
    try:
        d = json.loads(atomic.patient(lambda: p.read_text(encoding="utf-8")))
    except FileNotFoundError:
        d = {}
    except (OSError, ValueError) as e:   # never write over something that can't be read
        raise TemplateError(f"your saved templates can't be read ({p.name}: {type(e).__name__}); nothing was changed") from None
    if not isinstance(d, dict):
        raise TemplateError(f"your saved templates can't be read ({p.name}); nothing was changed")
    own = [t for t in d.get("own") or [] if isinstance(t, dict) and isinstance(t.get("id"), str) and isinstance(t.get("text"), str)]
    return {**d, "own": own, "stars": [s for s in d.get("stars") or [] if isinstance(s, str)], "removed": d.get("removed") or [],
            "folders": [f for f in d.get("folders") or [] if isinstance(f, str) and f],
            "filed": {k: v for k, v in (d.get("filed") if isinstance(d.get("filed"), dict) else {}).items() if k in READY and isinstance(v, str) and v}}


def _folders(d: dict) -> list[str]:
    """Every folder, also one that only a template names, by name."""
    names = {}
    for f in [*d["folders"], *d["filed"].values(), *(str(t.get("cat") or "") for t in d["own"])]:
        if f and f != OWN_CAT:
            names.setdefault(f.casefold(), f)
    return sorted(names.values(), key=str.casefold)


def _write(data_dir: Path, person: str, d: dict) -> None:
    p = _file(data_dir, person)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    atomic.replace(tmp, p)


def listing(data_dir: Path, person: str) -> dict:
    error = ""
    try:
        d = _read(data_dir, person)
    except TemplateError as e:   # the ready-made ones still work
        d, error = {"own": [], "stars": [], "folders": [], "filed": {}}, str(e)
    stars = set(d["stars"])
    folders = _folders(d)
    real = {f.casefold(): f for f in folders}
    own = [{k: t.get(k, "") for k in ("id", "kind", "cat", "title", "what", "text", "from")} | {"mine": True, "folder": real.get(str(t.get("cat") or "").casefold(), "")} for t in d["own"]]
    given = [{**t, "folder": real.get(d["filed"].get(t["id"], "").casefold(), "")} for t in READY.values()]
    return {"templates": [{**t, "star": t["id"] in stars} for t in own + given], "base": list(BASE_IDS), "folders": folders,
            **({"error": error} if error else {})}


def _text(v, what: str, most: int, line: bool = True, need: bool = True) -> str:
    if v is None:
        v = ""
    if not isinstance(v, str):
        raise TemplateError(f"{what} must be text")
    v = " ".join(v.split()) if line else v.replace("\r\n", "\n").strip()
    try:
        v.encode("utf-8")
    except UnicodeEncodeError:
        raise TemplateError(f"{what} has characters that can't be saved") from None
    if need and not v:
        raise TemplateError(f"{what} is empty")
    if len(v) > most:
        raise TemplateError(f"{what} is too long ({len(v):,} characters; at most {most:,})")
    return v


def _known(d: dict, name: str) -> str:
    """The folder as it is written, whatever the capitals."""
    got = next((f for f in _folders(d) if f.casefold() == name.casefold()), None)
    if got is None:
        raise TemplateError(f"there is no folder “{name}”")
    return got


def _new_name(d: dict, name, but: str = "") -> str:
    name = _text(name, "the folder's name", MAX_CAT)
    taken = {f.casefold() for f in _folders(d) if f != but} | {OWN_CAT.casefold(), "starred"}
    if name.casefold() in taken:
        raise TemplateError(f"there is already a folder “{name}”")
    if not but and len(_folders(d)) >= MAX_FOLDERS:
        raise TemplateError(f"you have {MAX_FOLDERS} folders; delete one first")
    return name


def change(data_dir: Path, person: str, data: dict) -> dict:
    """save (new, or `id` of an own one), delete, star, move (into `folder`, "" = out of it), and folder_new, folder_rename (`to`),
    folder_delete by `name`. Returns the new listing; `id` is the one that was saved."""
    act = data.get("action")
    with _lock:
        d = _read(data_dir, person)
        own = {t["id"]: t for t in d["own"]}
        tid = data.get("id")
        if tid is not None and not isinstance(tid, str):
            raise TemplateError("id must be text")
        if act == "save":
            kind = data.get("kind")
            if kind not in KINDS:
                raise TemplateError("a template is a role or a task")
            t = {"kind": kind, "title": _text(data.get("title"), "the name", MAX_TITLE), "what": _text(data.get("what"), "what it is for", MAX_WHAT, need=False),
                 "cat": _text(data.get("cat"), "the group", MAX_CAT, need=False) or OWN_CAT, "text": _text(data.get("text"), "the text", MAX_TEXT, line=False)}
            if tid:
                if tid not in own:
                    raise TemplateError("only your own templates can be changed; save it as a copy")
                own[tid].update(t, changed=int(time.time() * 1000))
            else:
                if len(own) >= MAX_OWN:
                    raise TemplateError(f"you have {MAX_OWN} templates of your own; delete one first")
                tid = f"my-{uuid.uuid4().hex[:12]}"
                src = data.get("from")
                d["own"].insert(0, {"id": tid, **t, "created": int(time.time() * 1000), **({"from": src} if src in READY else {})})
        elif act == "delete":
            if tid not in own:
                raise TemplateError("only your own templates can be deleted")
            d["own"] = [t for t in d["own"] if t["id"] != tid]
            d["stars"] = [s for s in d["stars"] if s != tid]
            d["removed"] = [*d["removed"], {**own[tid], "removed": int(time.time() * 1000)}]
        elif act == "star":
            if tid not in own and tid not in READY:
                raise TemplateError("there is no such template")
            d["stars"] = [s for s in d["stars"] if s != tid] + ([tid] if data.get("on") else [])
        elif act == "move":
            to = _text(data.get("folder"), "the folder", MAX_CAT, need=False)
            to = _known(d, to) if to else ""
            if tid in own:
                own[tid]["cat"] = to or OWN_CAT
            elif tid in READY:
                d["filed"].pop(tid, None)
                if to:
                    d["filed"][tid] = to
            else:
                raise TemplateError("there is no such template")
        elif act == "folder_new":
            _new_name(d, data.get("name"))
            d["folders"].append(_text(data.get("name"), "the folder's name", MAX_CAT))
        elif act in ("folder_rename", "folder_delete"):
            old = _known(d, _text(data.get("name"), "the folder's name", MAX_CAT))
            new = _new_name(d, data.get("to"), old) if act == "folder_rename" else ""
            same = lambda f: str(f or "").casefold() == old.casefold()  # noqa: E731
            d["folders"] = [f for f in d["folders"] if not same(f)] + ([new] if new else [])
            d["filed"] = {k: new if same(v) else v for k, v in d["filed"].items() if new or not same(v)}
            for t in d["own"]:
                if same(t.get("cat")):
                    t["cat"] = new or OWN_CAT
        else:
            raise TemplateError("unknown action")
        _write(data_dir, person, d)
    return {**listing(data_dir, person), "id": tid}
