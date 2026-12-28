"""Edit models and profiles in config.toml from the app (standard library only).

Every save:
  1. copies config.toml to data/config-backups/ first (never deleted),
  2. changes only the keys it was asked to change, keeping every comment and the rest of the file,
  3. reads the result back with tomllib and checks that it holds exactly what was asked
     (anything else, for example a value written over several lines by hand, is refused and nothing changes),
  4. replaces the file in one step (write to a temp file, then rename).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import tomllib
import urllib.parse
from pathlib import Path

import atomic
import promptlib

NAME_RX = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")
REPO_RX = re.compile(r"^[A-Za-z0-9][\w.-]{0,95}/[\w.-]{1,96}$")
FLAG_RX = re.compile(r"^-{1,2}[A-Za-z][\w-]*$")
OLLAMA_RX = re.compile(r"^(?:[a-z0-9][a-z0-9._-]{0,63}/)?[a-z0-9][a-z0-9._-]{0,63}(?::[A-Za-z0-9][\w.-]{0,63})?$")
SOURCES = ("repo", "ollama", "url", "local")  # where a model's files come from: exactly one per [models.x]
MAX_BACKUPS_LISTED = 50

# field -> (type, *limits). Only these keys are written from the app; any other key already in a section stays.
PROFILE_FIELDS = {
    "description": ("str", 300),
    "model": ("model",),
    "temperature": ("float", 0.0, 2.0),
    "top_p": ("float", 0.01, 1.0),
    "system": ("text", 20000),
    "loras": ("loras",),
}
MODEL_FIELDS = {
    "repo": ("repo",),
    "ollama": ("ollama",),
    "url": ("url",),
    "local": ("local",),
    "quant": ("str", 120),
    "context": ("int", 512, 1048576),
    "gpu_layers": ("int", 0, 999),
    "cpu_moe": ("bool",),
    "mmproj": ("str", 120),
    "extra_args": ("args",),
    "note": ("str", 500),
}
REQUIRED = {"profiles": ("model",), "models": ()}  # models: one of SOURCES (and quant with repo), see source_problem
FIELDS = {"profiles": PROFILE_FIELDS, "models": MODEL_FIELDS}

_lock = threading.Lock()


class ConfigError(Exception):
    """A change that can't be made: the message is shown in the app as is."""


# ---------------------------------------------------------------------------- values

def toml_value(v) -> str:
    """One TOML value on one line (strings JSON-quoted: a valid TOML basic string)."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        r = repr(v)
        return r if any(c in r for c in ".eEn") else r + ".0"
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{k} = {toml_value(x)}" for k, x in v.items()) + " }"
    raise ConfigError(f"can't write a {type(v).__name__} into config.toml")


def clean_value(kind: str, field: str, v, models: dict):
    """Check and normalise one value from the app. Raises ConfigError with a plain message."""
    spec = FIELDS[kind][field]
    t = spec[0]
    label = field.replace("_", " ")
    if t in ("str", "text"):
        if not isinstance(v, str):
            raise ConfigError(f"{label} must be text")
        v = v.strip() if t == "str" else v.replace("\r\n", "\n")
        if len(v) > spec[1]:
            raise ConfigError(f"{label} is too long (at most {spec[1]} characters)")
        if "\x00" in v:
            raise ConfigError(f"{label} contains a null character")
        if t == "str" and "\n" in v:
            raise ConfigError(f"{label} must be one line")
        return v
    if t == "float":
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ConfigError(f"{label} must be a number")
        v = float(v)
        if not (spec[1] <= v <= spec[2]):
            raise ConfigError(f"{label} must be between {spec[1]:g} and {spec[2]:g}")
        return round(v, 4)
    if t == "int":
        if isinstance(v, bool) or not isinstance(v, (int, float)) or int(v) != v:
            raise ConfigError(f"{label} must be a whole number")
        v = int(v)
        if not (spec[1] <= v <= spec[2]):
            raise ConfigError(f"{label} must be between {spec[1]} and {spec[2]}")
        return v
    if t == "bool":
        if not isinstance(v, bool):
            raise ConfigError(f"{label} must be on or off")
        return v
    if t == "model":
        if not isinstance(v, str) or v not in models:
            raise ConfigError(f"unknown model '{v}'")
        return v
    if t == "repo":
        if not isinstance(v, str) or not REPO_RX.match(v.strip()):
            raise ConfigError("repo must look like owner/name (a Hugging Face repository)")
        return v.strip()
    if t == "ollama":
        if not isinstance(v, str) or not OLLAMA_RX.match(v.strip()):
            raise ConfigError("an Ollama model looks like name:tag, for example gemma4:12b")
        return v.strip()
    if t == "url":
        u = urllib.parse.urlsplit(v.strip() if isinstance(v, str) else "")
        if u.scheme != "https" or not u.hostname or not u.path.lower().endswith(".gguf") or len(v) > 2000 \
                or any(c in v for c in "\x00\r\n ") or u.username or u.password:
            raise ConfigError("a download link must be an https address of one .gguf file")
        return v.strip()
    if t == "local":
        if not isinstance(v, str) or not NAME_RX.match(v.strip()):
            raise ConfigError("a model made on this PC is named like a model: small letters, digits, dots and dashes")
        return v.strip()
    if t == "args":
        if not isinstance(v, list) or len(v) > 64:
            raise ConfigError("engine flags must be a list (at most 64 items)")
        out = []
        for a in v:
            if not isinstance(a, str) or not a.strip() or len(a) > 200 or "\x00" in a or "\n" in a:
                raise ConfigError("each engine flag must be one line of text (at most 200 characters)")
            out.append(a.strip())
        return out
    if t == "loras":
        if not isinstance(v, list) or len(v) > 16:
            raise ConfigError("loras must be a list (at most 16)")
        out = []
        for a in v:
            if not isinstance(a, dict) or not isinstance(a.get("file"), str) or not a["file"].strip():
                raise ConfigError("each lora needs a file name")
            f = a["file"].strip()
            if "/" in f or "\\" in f or ".." in f or len(f) > 200:
                raise ConfigError("a lora file is a plain file name inside adapters_dir")
            s = a.get("scale", 1.0)
            if isinstance(s, bool) or not isinstance(s, (int, float)) or not (0 <= s <= 1):
                raise ConfigError("a lora's scale must be between 0 and 1")
            out.append({"file": f, "scale": round(float(s), 4)})
        return out
    raise ConfigError(f"unknown field {field}")  # pragma: no cover


def source_problem(m: dict) -> str | None:
    """A model needs exactly one place its files come from: a Hugging Face repo (+ quant), an Ollama name, a link."""
    have = [k for k in SOURCES if m.get(k)]
    if not have:
        return "needed: repo (a Hugging Face repository), or else an ollama name or a .gguf download url"
    if len(have) > 1:
        return f"a model comes from one place only; this one has {' and '.join(have)}"
    if have == ["repo"] and not m.get("quant"):
        return "needed: quant (which .gguf file in the repository)"
    return None


def flag_warnings(extra_args: list[str], caps: dict | None) -> list[str]:
    """Engine flags this llama-server build doesn't list in its --help (a warning, never a refusal)."""
    known = set((caps or {}).get("flags") or [])
    if not known:
        return []
    return [f"{a} isn't a flag this engine build knows" for a in extra_args
            if a.startswith("-") and FLAG_RX.match(a) and a not in known and not re.match(r"^-\d", a)]


# ---------------------------------------------------------------------------- the file

def _header(line: str) -> str | None:
    s = line.split("#", 1)[0].strip()
    if s.startswith("[") and not s.startswith("[[") and s.endswith("]"):
        return s[1:-1].strip()
    return None


def _find_section(lines: list[str], section: str) -> tuple[int | None, int]:
    """(index of the [section] line or None, index where the section's body ends).
    The end leaves out the comment/blank block just before the next header: it belongs to that header."""
    start, end = None, len(lines)
    for i, line in enumerate(lines):
        h = _header(line)
        if h is None:
            continue
        if start is not None:
            end = i
            break
        if h == section:
            start = i
    if start is None:
        return None, end
    j = end
    while j > start + 1 and (lines[j - 1].strip() == "" or lines[j - 1].lstrip().startswith("#")):
        j -= 1
    return start, j


KEY_LINE = r'^(\s*{key}\s*=\s*)("(?:[^"\\]|\\.)*"|\'[^\']*\'|[^#\r\n]*?)([ \t]*(?:#.*)?)(\r?\n?)$'


def edit_text(text: str, section: str, set_: dict, unset: tuple = (), create: bool = False) -> str:
    """Set and remove keys inside [section], keeping comments. With create, a missing section is added at the end."""
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += nl
    start, end = _find_section(lines, section)
    if start is None:
        if not create:
            raise ConfigError(f"[{section}] isn't in config.toml")
        if lines and lines[-1].strip():
            lines.append(nl)
        lines.append(f"[{section}]{nl}")
        start, end = len(lines) - 1, len(lines)
    for key in unset:
        pat = re.compile(KEY_LINE.format(key=re.escape(key)))
        for i in range(start + 1, end):
            if pat.match(lines[i]):
                del lines[i]
                end -= 1
                break
    for key, val in set_.items():
        pat = re.compile(KEY_LINE.format(key=re.escape(key)))
        for i in range(start + 1, end):
            m = pat.match(lines[i])
            if m:
                lines[i] = f"{m.group(1)}{toml_value(val)}{m.group(3)}{m.group(4) or nl}"
                break
        else:
            lines.insert(end, f"{key} = {toml_value(val)}{nl}")
            end += 1
    return "".join(lines)


def remove_section_text(text: str, section: str) -> str:
    lines = text.splitlines(keepends=True)
    start, end = _find_section(lines, section)
    if start is None:
        raise ConfigError(f"[{section}] isn't in config.toml")
    del lines[start:end]
    # don't leave a pile of blank lines where it was
    while start < len(lines) and start > 0 and lines[start].strip() == "" and lines[start - 1].strip() == "":
        del lines[start]
    return "".join(lines)


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    atomic.replace(tmp, path)


def backup_dir(data_dir: Path) -> Path:
    return Path(data_dir) / "config-backups"


def backup(path: Path, data_dir: Path) -> Path:
    d = backup_dir(data_dir)
    d.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    n = 0
    while True:
        dest = d / f"config-{stamp}-{n:03d}.toml"
        if not dest.exists():
            break
        n += 1
    shutil.copy2(path, dest)
    return dest


def backups(data_dir: Path) -> list[dict]:
    d = backup_dir(data_dir)
    if not d.is_dir():
        return []
    files = sorted(d.glob("config-*.toml"), reverse=True)
    return [{"name": f.name, "at": f.stat().st_mtime, "bytes": f.stat().st_size} for f in files[:MAX_BACKUPS_LISTED]]


def _load(path: Path) -> tuple[str, dict]:
    raw = atomic.patient(Path(path).read_bytes).decode("utf-8")
    try:
        return raw, tomllib.loads(raw)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"config.toml can't be read right now ({e}); fix it by hand first") from None


def _commit(path: Path, data_dir: Path, new_text: str, check) -> Path:
    """Validate new_text (TOML + `check(parsed)`), back up the old file, then replace it."""
    try:
        parsed = tomllib.loads(new_text)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"the change would break config.toml ({e}): that part is probably written over several "
                          "lines, so change it by hand in config.toml. Nothing was changed.") from None
    check(parsed)
    b = backup(path, data_dir)
    _write_atomic(Path(path), new_text)
    return b


# ---------------------------------------------------------------------------- operations

def view(path: Path) -> dict:
    """Everything the editor shows: every model and profile with their editable fields (and other keys)."""
    _, cfg = _load(path)
    eng = cfg.get("engine") or {}
    return {"models": cfg.get("models") or {}, "profiles": cfg.get("profiles") or {},
            "default_profile": eng.get("default_profile", "chat"),
            "fields": {k: {f: list(v) for f, v in d.items()} for k, d in FIELDS.items()},
            "required": {k: list(v) for k, v in REQUIRED.items()}}


def save(path: Path, data_dir: Path, kind: str, name: str, values: dict, *, new: bool = False,
         rename_from: str | None = None) -> dict:
    """Create or change one [models.x] / [profiles.x]. `values` holds only editable fields; a value of None
    removes that key (back to the built-in default). Returns {"backup", "section"}."""
    if kind not in FIELDS:
        raise ConfigError("kind must be models or profiles")
    if not isinstance(name, str) or not NAME_RX.match(name):
        raise ConfigError("names use lower-case letters, digits, '.', '_' or '-' (at most 40, starting with a letter or digit)")
    if not isinstance(values, dict):
        raise ConfigError("values must be an object")
    if isinstance(values.get("system"), str):
        values = {**values, "system": promptlib.short(values["system"])}
    unknown = [k for k in values if k not in FIELDS[kind]]
    if unknown:
        raise ConfigError(f"these can't be set from the app: {', '.join(sorted(unknown))}")
    with _lock:
        text, cfg = _load(path)
        section = cfg.get(kind) or {}
        models = cfg.get("models") or {}
        if rename_from is not None:
            if rename_from not in section:
                raise ConfigError(f"there's no {kind[:-1]} called '{rename_from}'")
            if name != rename_from and name in section:
                raise ConfigError(f"a {kind[:-1]} called '{name}' already exists")
        elif new and name in section:
            raise ConfigError(f"a {kind[:-1]} called '{name}' already exists")
        elif not new and name not in section:
            raise ConfigError(f"there's no {kind[:-1]} called '{name}'")
        set_, unset = {}, []
        for k, v in values.items():
            if v is None:
                if k in REQUIRED[kind]:
                    raise ConfigError(f"{k} is needed")
                unset.append(k)
            else:
                set_[k] = clean_value(kind, k, v, models)
        old = dict(section.get(rename_from if rename_from is not None else name) or {})
        want = {**old, **set_}
        for k in unset:
            want.pop(k, None)
        missing = [k for k in REQUIRED[kind] if k not in want]
        if missing:
            raise ConfigError(f"needed: {', '.join(missing)}")
        if kind == "models" and (why := source_problem(want)):
            raise ConfigError(why)
        renaming = rename_from is not None and rename_from != name
        if renaming:
            # the old section keeps its comments: rename its header line, then edit in place
            lines = text.splitlines(keepends=True)
            s, _ = _find_section(lines, f"{kind}.{rename_from}")
            lines[s] = re.sub(r"\[[^\]]+\]", f"[{kind}.{name}]", lines[s], count=1)
            text = "".join(lines)
        new_text = edit_text(text, f"{kind}.{name}", set_, tuple(unset), create=new and not renaming)
        if renaming and kind == "models":  # profiles that used the old name follow it
            for p, pv in (cfg.get("profiles") or {}).items():
                if pv.get("model") == rename_from:
                    new_text = edit_text(new_text, f"profiles.{p}", {"model": name})
        if renaming and kind == "profiles" and (cfg.get("engine") or {}).get("default_profile") == rename_from:
            new_text = edit_text(new_text, "engine", {"default_profile": name})

        def check(parsed):
            got = (parsed.get(kind) or {}).get(name)
            if got != want:
                raise ConfigError(f"[{kind}.{name}] is written in a way the app can't edit safely (for example a value "
                                  "over several lines); change it by hand in config.toml. Nothing was changed.")
            if renaming and rename_from in (parsed.get(kind) or {}):
                raise ConfigError("the rename didn't take; nothing was changed")
            for other_kind in FIELDS:  # nothing else may change
                for other, val in (cfg.get(other_kind) or {}).items():
                    if (other_kind, other) in ((kind, name), (kind, rename_from)):
                        continue
                    pv = (parsed.get(other_kind) or {}).get(other)
                    if renaming and kind == "models" and other_kind == "profiles" and val.get("model") == rename_from:
                        val = {**val, "model": name}
                    if pv != val:
                        raise ConfigError(f"saving would also change [{other_kind}.{other}]; nothing was changed")
            if parsed.get("server") != cfg.get("server") or parsed.get("client") != cfg.get("client"):
                raise ConfigError("saving would also change other settings; nothing was changed")
            pe, ce = dict(parsed.get("engine") or {}), dict(cfg.get("engine") or {})
            if renaming and kind == "profiles" and ce.get("default_profile") == rename_from:
                ce["default_profile"] = name
            if pe != ce:
                raise ConfigError("saving would also change engine settings; nothing was changed")

        b = _commit(Path(path), data_dir, new_text, check)
    return {"backup": b.name, "section": want}


def delete(path: Path, data_dir: Path, kind: str, name: str) -> dict:
    """Remove one [models.x] / [profiles.x]. Refused while something uses it. Model files on disk stay."""
    if kind not in FIELDS:
        raise ConfigError("kind must be models or profiles")
    with _lock:
        text, cfg = _load(path)
        section = cfg.get(kind) or {}
        if name not in section:
            raise ConfigError(f"there's no {kind[:-1]} called '{name}'")
        if kind == "models":
            users = sorted(p for p, v in (cfg.get("profiles") or {}).items() if v.get("model") == name)
            if users:
                raise ConfigError(f"profiles use this model: {', '.join(users)}. Point them at another model first.")
        else:
            if (cfg.get("engine") or {}).get("default_profile", "chat") == name:
                raise ConfigError("this is the default profile; make another profile the default first")
            if len(section) <= 1:
                raise ConfigError("the last profile can't be deleted")
        new_text = remove_section_text(text, f"{kind}.{name}")

        def check(parsed):
            if name in (parsed.get(kind) or {}):
                raise ConfigError("it is still there after removing; nothing was changed")
            left = {k: v for k, v in section.items() if k != name}
            if (parsed.get(kind) or {}) != left:
                raise ConfigError("removing would change other entries; nothing was changed")
            other = "profiles" if kind == "models" else "models"
            if (parsed.get(other) or {}) != (cfg.get(other) or {}) or parsed.get("engine") != cfg.get("engine") \
                    or parsed.get("server") != cfg.get("server"):
                raise ConfigError("removing would change other settings; nothing was changed")

        b = _commit(Path(path), data_dir, new_text, check)
    return {"backup": b.name}


def set_default_profile(path: Path, data_dir: Path, name: str) -> dict:
    with _lock:
        text, cfg = _load(path)
        if name not in (cfg.get("profiles") or {}):
            raise ConfigError(f"there's no profile called '{name}'")
        new_text = edit_text(text, "engine", {"default_profile": name}, create=True)

        def check(parsed):
            if (parsed.get("engine") or {}).get("default_profile") != name:
                raise ConfigError("couldn't set the default profile; nothing was changed")

        b = _commit(Path(path), data_dir, new_text, check)
    return {"backup": b.name}


def save_resources(path: Path, data_dir: Path, section: dict) -> dict:
    """Write the whole [resources] part (resources.changed made it): plain keys, and one [resources.<name>] each."""
    def split(sec):
        return ({k: v for k, v in sec.items() if not isinstance(v, dict)}, {k: v for k, v in sec.items() if isinstance(v, dict)})
    with _lock:
        text, cfg = _load(path)
        old_keys, old_subs = split(cfg.get("resources") or {})
        keys, subs = split(section)
        if keys != old_keys:
            text = edit_text(text, "resources", {k: v for k, v in keys.items() if old_keys.get(k) != v},
                             tuple(k for k in old_keys if k not in keys), create=True)
        for name in old_subs:
            if name not in subs:
                text = remove_section_text(text, f"resources.{name}")
        for name, vals in subs.items():
            old = old_subs.get(name)
            if old != vals:
                text = edit_text(text, f"resources.{name}", {k: v for k, v in vals.items() if (old or {}).get(k) != v},
                                 tuple(k for k in old or {} if k not in vals), create=True)

        def check(parsed):
            if (parsed.get("resources") or {}) != section:
                raise ConfigError("[resources] is written in a way the app can't edit safely; change it by hand in "
                                  "config.toml. Nothing was changed.")
            if {k: v for k, v in parsed.items() if k != "resources"} != {k: v for k, v in cfg.items() if k != "resources"}:
                raise ConfigError("saving would also change other settings; nothing was changed")

        b = _commit(Path(path), data_dir, text, check)
    return {"backup": b.name}


def undo(path: Path, data_dir: Path, backup_name: str | None = None) -> dict:
    """Put a backup back (the newest by default). The current file is backed up first, so undo can be undone."""
    with _lock:
        d = backup_dir(data_dir)
        files = sorted(d.glob("config-*.toml"), reverse=True) if d.is_dir() else []
        if backup_name is not None:
            if not re.match(r"^config-[\d-]+\.toml$", str(backup_name)):
                raise ConfigError("unknown backup")
            files = [f for f in files if f.name == backup_name]
        if not files:
            raise ConfigError("there's no earlier version to go back to")
        src = files[0]
        text = src.read_bytes().decode("utf-8")
        try:
            tomllib.loads(text)
        except tomllib.TOMLDecodeError as e:
            raise ConfigError(f"that backup can't be read ({e})") from None
        b = backup(Path(path), data_dir)
        _write_atomic(Path(path), text)
    return {"restored": src.name, "backup": b.name}


# ---------------------------------------------------------------------------- Hugging Face links

SPLIT_RX = re.compile(r"-\d{5}-of-\d{5}$", re.I)


def parse_hf_link(link: str) -> dict:
    """"https://huggingface.co/owner/repo[/blob|resolve/main/path/file.gguf]" or "owner/repo" ->
    {"repo", "file"?, "quant"?}. The quant is the file's name without .gguf (and without -00001-of-00003)."""
    s = (link or "").strip()
    if not s:
        raise ConfigError("paste a Hugging Face link or owner/name")
    if "://" in s:
        u = urllib.parse.urlsplit(s)
        if u.scheme not in ("http", "https") or (u.hostname or "").lower() not in ("huggingface.co", "www.huggingface.co", "hf.co"):
            raise ConfigError("only huggingface.co links can be added")
        parts = [urllib.parse.unquote(p) for p in u.path.split("/") if p]
    else:
        parts = [p for p in s.split("/") if p]
    if len(parts) < 2:
        raise ConfigError("the link needs owner/name")
    repo = f"{parts[0]}/{parts[1]}"
    if not REPO_RX.match(repo) or parts[0] in ("datasets", "spaces", "api"):
        raise ConfigError("that isn't a model repository link")
    out = {"repo": repo}
    if len(parts) >= 5 and parts[2] in ("blob", "resolve", "tree"):
        f = "/".join(parts[4:])
        if f.lower().endswith(".gguf"):
            name = Path(f).name
            if "mmproj" in name.lower():
                raise ConfigError("that's a vision add-on (mmproj); link the model file itself")
            out["file"] = f
            out["quant"] = SPLIT_RX.sub("", name[:-5])
    return out


QUANT_RX = re.compile(r"(?:^|[-_.])((?:UD-)?(?:I?Q\d[\w]*|F16|BF16|F32|MXFP4\w*))$", re.I)


def quants_in_tree(tree: list[dict]) -> list[dict]:
    """The model files in a repo listing, grouped: [{"quant", "files", "bytes", "label"}] (vision files apart)."""
    groups: dict[str, dict] = {}
    for f in tree:
        p = f.get("path") or ""
        if f.get("type") != "file" or not p.lower().endswith(".gguf") or "mmproj" in p.lower() or "imatrix" in p.lower():
            continue  # vision add-ons and importance matrices (used to make quants) aren't models
        stem = SPLIT_RX.sub("", Path(p).name[:-5])
        if re.match(r"(?:dflash|dspark|eagle|mtp|draft)\d*[-_]", stem, re.I):
            continue  # a helper that guesses ahead for the real model, not a model to talk to
        g = groups.setdefault(stem, {"quant": stem, "files": 0, "bytes": 0})
        g["files"] += 1
        g["bytes"] += int(f.get("size") or 0)
    out = []
    for g in groups.values():
        m = QUANT_RX.search(g["quant"])
        g["label"] = m.group(1) if m else g["quant"]
        out.append(g)
    return sorted(out, key=lambda g: g["bytes"])


def mmproj_in_tree(tree: list[dict]) -> list[str]:
    return sorted({Path(f["path"]).name for f in tree if f.get("type") == "file"
                   and f.get("path", "").lower().endswith(".gguf") and "mmproj" in f["path"].lower()})


def suggest_name(repo: str, quant: str, taken) -> str:
    base = re.sub(r"[^a-z0-9.-]+", "-", repo.split("/", 1)[1].lower()).strip("-.")
    base = re.sub(r"-?gguf$", "", base)[:28] or "model"
    q = re.sub(r"[^a-z0-9]+", "", (QUANT_RX.search(quant).group(1) if quant and QUANT_RX.search(quant) else "").lower())[:8]
    name = f"{base}-{q}" if q else base
    name = name if NAME_RX.match(name) else "model"
    n, cand = 2, name
    while cand in taken:
        cand = f"{name[:36]}-{n}"
        n += 1
    return cand
