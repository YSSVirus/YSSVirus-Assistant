"""Tools the owner makes by hand, and per-tool settings for the built-in ones (standard library only).

data/custom_tools.json        {"version": 1, "tools": [tool, ...]}
data/custom_tools-trash.json  {"version": 1, "tools": [tool + "deleted", ...]}   (deleted tools, restorable)
data/tool_settings.json       {"version": 1, "tools": {"read_file": {"enabled": false, "description": "..."}}}

A tool: {"name": "my_ping", "label": "Ping", "description": "what the AI is told", "kind": ...,
         "inputs": [{"name", "type", "description", "required"}], "enabled": true, ...kind fields}
Kinds:
  command      "script" (PowerShell on Windows, bash elsewhere). {input} in the script becomes a reference to an
               environment variable (YSS_IN_<NAME>): the value itself is never pasted into the script text.
               Always needs the person's OK (it runs a command) and whole-PC access, like run_powershell.
  web          "method" GET|POST, "url" with {input} only in the path/query (values URL-encoded), "body" (JSON,
               POST only; "{x}" alone keeps the input's type), "headers". Public addresses only, unless
               "home_network" is on: then private addresses of exactly that host (never this PC itself).
  sandbox      "os" linux|windows, "language", "code"; inputs become variables set at the top of the script,
               quoted for that language. Runs in the sandbox like run_sandboxed; "network" asks first.
  instruction  "text": no action; the AI gets the saved text back (a stored how-to it can pull in).
"""
from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import atomic

NAME_RX = re.compile(r"^my_[a-z0-9_]{1,40}$")
INPUT_RX = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]{0,30})\}")
KINDS = ("command", "web", "sandbox", "instruction")
TYPES = ("string", "integer", "number", "boolean")
MAX_TOOLS = 100
MAX_INPUTS = 12
MAX_VALUE = 10_000
WEB_MAX_BYTES = 2_000_000
WEB_TIMEOUT = 20
SANDBOX_LANGS = {"linux": ("bash", "sh", "python"), "windows": ("powershell",)}
BAD_HEADERS = {"host", "content-length", "transfer-encoding", "connection", "cookie"}

_lock = threading.Lock()
_cache: dict[str, tuple[tuple, object]] = {}


class CustomError(Exception):
    """Shown to the person (editing) or the model (running) as is."""


# ---------------------------------------------------------------------------- files

def tools_file(data_dir) -> Path:
    return Path(data_dir) / "custom_tools.json"


def trash_file(data_dir) -> Path:
    return Path(data_dir) / "custom_tools-trash.json"


def settings_file(data_dir) -> Path:
    return Path(data_dir) / "tool_settings.json"


FILE_NAMES = ("custom_tools.json", "custom_tools-trash.json", "tool_settings.json")


def _read(path: Path, default):
    """Read a JSON file, cached on its size and change time. A broken file reads as empty (never crashes a chat)."""
    try:
        st = path.stat()
    except OSError:
        return copy.deepcopy(default)
    key = (st.st_mtime_ns, st.st_size)
    hit = _cache.get(str(path))
    if hit and hit[0] == key:
        return copy.deepcopy(hit[1])
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return copy.deepcopy(default)
    _cache[str(path)] = (key, data)
    return copy.deepcopy(data)


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    atomic.replace(tmp, path)
    _cache.pop(str(path), None)


def load(data_dir) -> list[dict]:
    if not data_dir:
        return []
    d = _read(tools_file(data_dir), {"tools": []})
    out = []
    for t in (d.get("tools") if isinstance(d, dict) else None) or []:
        try:
            out.append(validate(t))
        except CustomError:
            continue  # a hand-edited broken entry is skipped, not fatal
    return out


def get(data_dir, name: str) -> dict | None:
    return next((t for t in load(data_dir) if t["name"] == name), None)


def trash(data_dir) -> list[dict]:
    d = _read(trash_file(data_dir), {"tools": []})
    return [t for t in (d.get("tools") if isinstance(d, dict) else None) or [] if isinstance(t, dict) and t.get("name")]


# ---------------------------------------------------------------------------- checking a tool

def _text(t: dict, key: str, limit: int, required: bool = True, one_line: bool = False) -> str:
    v = t.get(key, "")
    if v is None:
        v = ""
    if not isinstance(v, str):
        raise CustomError(f"{key} must be text")
    v = v.replace("\r\n", "\n")
    if one_line:
        v = v.strip()
        if "\n" in v:
            raise CustomError(f"{key} must be one line")
    if required and not v.strip():
        raise CustomError(f"{key} is needed")
    if len(v) > limit:
        raise CustomError(f"{key} is too long (at most {limit:,} characters)")
    if "\x00" in v:
        raise CustomError(f"{key} contains a null character")
    return v


def _url_parts(url: str) -> urllib.parse.SplitResult:
    probe = PLACEHOLDER.sub("x", url)
    u = urllib.parse.urlsplit(probe)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise CustomError("the address must start with http:// or https:// and name a host")
    raw = urllib.parse.urlsplit(url)
    if "{" in raw.netloc or "}" in raw.netloc or "{" in raw.scheme:
        raise CustomError("inputs can only go in the path or query of the address, never in the host")
    if u.username or u.password:
        raise CustomError("put sign-in details in headers, not in the address")
    return u


def validate(t, builtin_names=()) -> dict:
    """Check a tool from the app (or the file) and return it cleaned. Raises CustomError."""
    if not isinstance(t, dict):
        raise CustomError("a tool must be an object")
    name = t.get("name")
    if not isinstance(name, str) or not NAME_RX.match(name):
        raise CustomError("the name must start with my_ and use only lower-case letters, digits and _ (at most 43)")
    if name in builtin_names:
        raise CustomError(f"{name} is a built-in tool's name")
    kind = t.get("kind")
    if kind not in KINDS:
        raise CustomError("kind must be one of: " + ", ".join(KINDS))
    out = {"name": name, "kind": kind,
           "label": _text(t, "label", 60, required=False, one_line=True) or name[3:].replace("_", " ").capitalize(),
           "description": _text(t, "description", 2000),
           "enabled": t.get("enabled", True) is not False}
    inputs, seen = [], set()
    raw_inputs = t.get("inputs") or []
    if not isinstance(raw_inputs, list) or len(raw_inputs) > MAX_INPUTS:
        raise CustomError(f"inputs must be a list (at most {MAX_INPUTS})")
    for i in raw_inputs:
        if not isinstance(i, dict) or not isinstance(i.get("name"), str) or not INPUT_RX.match(i["name"]):
            raise CustomError("each input needs a name: lower-case letters, digits and _, starting with a letter")
        if i["name"] in seen:
            raise CustomError(f"two inputs are called {i['name']}")
        seen.add(i["name"])
        typ = i.get("type", "string")
        if typ not in TYPES:
            raise CustomError(f"input {i['name']}: type must be one of " + ", ".join(TYPES))
        inputs.append({"name": i["name"], "type": typ, "required": i.get("required", True) is not False,
                       "description": _text(i, "description", 300, required=False, one_line=True)})
    out["inputs"] = inputs
    names = {i["name"] for i in inputs}

    def placeholders_known(*texts):
        used = set()
        for s in texts:
            used |= set(PLACEHOLDER.findall(s))
        unknown = used - names
        if unknown:
            raise CustomError("these {placeholders} aren't inputs: " + ", ".join(sorted(unknown)))

    if kind == "command":
        out["script"] = _text(t, "script", 20000)
        shell = t.get("shell") or ("powershell" if os.name == "nt" else "bash")
        if shell not in ("powershell", "bash"):
            raise CustomError("shell must be powershell or bash")
        out["shell"] = shell
        out["timeout_seconds"] = _int(t.get("timeout_seconds"), 1, 600, 120, "timeout")
        placeholders_known(out["script"])
    elif kind == "web":
        method = str(t.get("method") or "GET").upper()
        if method not in ("GET", "POST"):
            raise CustomError("method must be GET or POST")
        out["method"] = method
        out["url"] = _text(t, "url", 2000, one_line=True)
        _url_parts(out["url"])
        out["home_network"] = t.get("home_network") is True
        headers = t.get("headers") or {}
        if not isinstance(headers, dict) or len(headers) > 20:
            raise CustomError("headers must be an object (at most 20)")
        clean = {}
        for k, v in headers.items():
            if not isinstance(k, str) or not re.match(r"^[A-Za-z0-9-]{1,64}$", k) or k.lower() in BAD_HEADERS:
                raise CustomError(f"header {k!r} isn't allowed")
            if not isinstance(v, str) or len(v) > 2000 or "\n" in v or "\r" in v:
                raise CustomError(f"header {k} must be one line of text")
            clean[k] = v
        out["headers"] = clean
        body = t.get("body")
        if method == "GET" and body not in (None, "", {}):
            raise CustomError("a GET request has no body")
        if method == "POST":
            if body in (None, ""):
                body = {}
            if len(json.dumps(body)) > 20000:
                raise CustomError("the body is too big (20,000 characters)")
            out["body"] = body
            placeholders_known(out["url"], json.dumps(body))
        else:
            placeholders_known(out["url"])
    elif kind == "sandbox":
        osn = t.get("os") or "linux"
        if osn not in SANDBOX_LANGS:
            raise CustomError("os must be linux or windows")
        lang = t.get("language") or SANDBOX_LANGS[osn][0]
        if lang not in SANDBOX_LANGS[osn]:
            raise CustomError(f"{osn} sandbox tools use: " + ", ".join(SANDBOX_LANGS[osn]))
        out.update(os=osn, language=lang, code=_text(t, "code", 20000), network=t.get("network") is True,
                   timeout_seconds=_int(t.get("timeout_seconds"), 1, 600, 120, "timeout"))
        placeholders_known(out["code"])
    else:  # instruction
        out["text"] = _text(t, "text", 20000)
    for k in ("created", "updated"):
        if isinstance(t.get(k), (int, float)):
            out[k] = float(t[k])
    return out


def _int(v, lo, hi, default, label):
    if v in (None, ""):
        return default
    if isinstance(v, bool) or not isinstance(v, (int, float)) or int(v) != v or not lo <= v <= hi:
        raise CustomError(f"{label} must be a whole number from {lo} to {hi}")
    return int(v)


# ---------------------------------------------------------------------------- saving

def save(data_dir, tool: dict, builtin_names=(), old_name: str | None = None) -> dict:
    """Add a tool, or replace the one called old_name (renaming it if the name changed)."""
    t = validate(tool, builtin_names)
    with _lock:
        cur = load(data_dir)
        now = time.time()
        if old_name is not None:
            prev = next((x for x in cur if x["name"] == old_name), None)
            if not prev:
                raise CustomError(f"there's no tool called {old_name}")
            if t["name"] != old_name and any(x["name"] == t["name"] for x in cur):
                raise CustomError(f"a tool called {t['name']} already exists")
            t["created"] = prev.get("created", now)
            t["updated"] = now
            cur = [t if x["name"] == old_name else x for x in cur]
        else:
            if any(x["name"] == t["name"] for x in cur):
                raise CustomError(f"a tool called {t['name']} already exists")
            if len(cur) >= MAX_TOOLS:
                raise CustomError(f"at most {MAX_TOOLS} tools")
            t["created"] = t["updated"] = now
            cur.append(t)
        _write(tools_file(data_dir), {"version": 1, "tools": cur})
    return t


def set_enabled(data_dir, name: str, on: bool) -> dict:
    with _lock:
        cur = load(data_dir)
        hit = next((x for x in cur if x["name"] == name), None)
        if not hit:
            raise CustomError(f"there's no tool called {name}")
        hit["enabled"] = bool(on)
        hit["updated"] = time.time()
        _write(tools_file(data_dir), {"version": 1, "tools": cur})
    return hit


def remove(data_dir, name: str) -> dict:
    """Move a tool to the trash (data/custom_tools-trash.json). Nothing is ever really deleted."""
    with _lock:
        cur = load(data_dir)
        hit = next((x for x in cur if x["name"] == name), None)
        if not hit:
            raise CustomError(f"there's no tool called {name}")
        bin_ = trash(data_dir)
        bin_.append({**hit, "deleted": time.time()})
        _write(trash_file(data_dir), {"version": 1, "tools": bin_})  # trash first: a crash never loses it
        _write(tools_file(data_dir), {"version": 1, "tools": [x for x in cur if x["name"] != name]})
    return hit


def restore(data_dir, name: str, builtin_names=()) -> dict:
    """Bring back the most recently deleted tool with that name (it stays in the trash file as history)."""
    with _lock:
        bin_ = trash(data_dir)
        hits = [x for x in bin_ if x.get("name") == name]
        if not hits:
            raise CustomError(f"{name} isn't in the deleted tools")
        cur = load(data_dir)
        if any(x["name"] == name for x in cur):
            raise CustomError(f"a tool called {name} already exists; rename that one first")
        t = validate({k: v for k, v in hits[-1].items() if k != "deleted"}, builtin_names)
        t["updated"] = time.time()
        cur.append(t)
        _write(tools_file(data_dir), {"version": 1, "tools": cur})
        bin_ = [x for x in bin_ if x is not hits[-1]] + [{**hits[-1], "restored": time.time()}]
        _write(trash_file(data_dir), {"version": 1, "tools": bin_})
    return t


def export(data_dir) -> dict:
    return {"version": 1, "kind": "yssvirus-custom-tools", "exported": time.time(), "tools": load(data_dir)}


def import_(data_dir, payload, builtin_names=()) -> dict:
    """Add the tools in an export file. Names that already exist are skipped (and listed), never overwritten."""
    if not isinstance(payload, dict) or not isinstance(payload.get("tools"), list):
        raise CustomError("that isn't an export of custom tools")
    added, skipped, bad = [], [], []
    for raw in payload["tools"][:MAX_TOOLS]:
        try:
            t = validate(raw, builtin_names)
        except CustomError as e:
            bad.append(f"{(raw or {}).get('name', '?') if isinstance(raw, dict) else '?'}: {e}")
            continue
        try:
            save(data_dir, t, builtin_names)
            added.append(t["name"])
        except CustomError as e:
            skipped.append(f"{t['name']}: {e}")
    return {"added": added, "skipped": skipped, "invalid": bad}


# ---------------------------------------------------------------------------- built-in tool settings

def builtin_settings(data_dir) -> dict:
    if not data_dir:
        return {}
    d = _read(settings_file(data_dir), {"tools": {}})
    raw = d.get("tools") if isinstance(d, dict) else None
    out = {}
    for k, v in (raw or {}).items():
        if isinstance(k, str) and isinstance(v, dict):
            s = {}
            if v.get("enabled") is False:
                s["enabled"] = False
            if v.get("described") is True:
                s["described"] = True
            if isinstance(v.get("description"), str) and v["description"].strip():
                s["description"] = v["description"][:2000]
            if s:
                out[k] = s
    return out


def set_builtin(data_dir, name: str, known, *, enabled=None, description=None, described=None) -> dict:
    """Turn a built-in tool on/off, or change what the AI is told it does ("" = back to the built-in text)."""
    if name not in known:
        raise CustomError(f"no built-in tool called {name}")
    with _lock:
        cur = builtin_settings(data_dir)
        s = dict(cur.get(name) or {})
        if described is not None:  # an on-call tool (tools.ON_CALL) that is always described in full
            if not isinstance(described, bool):
                raise CustomError("described must be true or false")
            s.pop("described", None)
            if described:
                s["described"] = True
        if enabled is not None:
            if not isinstance(enabled, bool):
                raise CustomError("enabled must be true or false")
            if enabled:
                s.pop("enabled", None)
            else:
                s["enabled"] = False
        if description is not None:
            if not isinstance(description, str):
                raise CustomError("description must be text")
            d = description.replace("\r\n", "\n").strip()
            if len(d) > 2000 or "\x00" in d:
                raise CustomError("description: at most 2,000 characters")
            if d:
                s["description"] = d
            else:
                s.pop("description", None)
        if s:
            cur[name] = s
        else:
            cur.pop(name, None)
        _write(settings_file(data_dir), {"version": 1, "tools": cur})
    return s


# ---------------------------------------------------------------------------- as a tool for the model

def spec(t: dict) -> dict:
    props, req = {}, []
    for i in t["inputs"]:
        props[i["name"]] = {"type": i["type"], "description": i["description"] or i["name"]}
        if i["required"]:
            req.append(i["name"])
    return {"type": "function", "function": {"name": t["name"], "description": t["description"],
                                             "parameters": {"type": "object", "properties": props, "required": req}}}


def needs_approval(t: dict, args=None) -> bool:
    """Commands always; web: POST or the home network; sandbox: with internet; instructions never."""
    k = t["kind"]
    if k == "command":
        return True
    if k == "web":
        return t["method"] != "GET" or t["home_network"]
    if k == "sandbox":
        return t["network"]
    return False


def check_args(t: dict, args) -> dict:
    """The model's arguments, checked against the tool's inputs and turned into the right types."""
    if not isinstance(args, dict):
        raise CustomError("the arguments must be an object")
    out = {}
    known = {i["name"]: i for i in t["inputs"]}
    extra = [k for k in args if k not in known]
    if extra:
        raise CustomError("unknown inputs: " + ", ".join(sorted(map(str, extra))))
    for name, i in known.items():
        if name not in args or args[name] is None or args[name] == "":
            if i["required"]:
                raise CustomError(f"input {name} is needed")
            continue
        v = args[name]
        typ = i["type"]
        try:
            if typ == "boolean":
                if isinstance(v, str) and v.lower() in ("true", "false"):
                    v = v.lower() == "true"
                if not isinstance(v, bool):
                    raise ValueError
            elif typ == "integer":
                if isinstance(v, bool):
                    raise ValueError
                if isinstance(v, str):
                    v = int(v.strip())
                if isinstance(v, float) and v.is_integer():
                    v = int(v)
                if not isinstance(v, int):
                    raise ValueError
            elif typ == "number":
                if isinstance(v, bool):
                    raise ValueError
                v = float(v) if isinstance(v, str) else v
                if not isinstance(v, (int, float)) or v != v or v in (float("inf"), float("-inf")):
                    raise ValueError
            else:
                if isinstance(v, (dict, list)):
                    raise ValueError
                v = str(v)
                if len(v) > MAX_VALUE:
                    raise CustomError(f"input {name} is too long (at most {MAX_VALUE:,} characters)")
                if "\x00" in v:
                    raise CustomError(f"input {name} contains a null character")
        except (ValueError, TypeError):
            raise CustomError(f"input {name} must be a {typ}") from None
        out[name] = v
    return out


def env_name(name: str) -> str:
    return "YSS_IN_" + name.upper()


def as_text(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def command_script(t: dict) -> str:
    """The script with each {input} turned into a reference to its environment variable."""
    if t["shell"] == "powershell":
        return PLACEHOLDER.sub(lambda m: f"$env:{env_name(m.group(1))}", t["script"])
    return PLACEHOLDER.sub(lambda m: '"${' + env_name(m.group(1)) + '}"', t["script"])


def command_env(t: dict, values: dict) -> dict:
    """Every input as YSS_IN_<NAME> (missing optional ones as empty text)."""
    return {env_name(i["name"]): as_text(values.get(i["name"], "")) for i in t["inputs"]}


def preview(t: dict, values: dict) -> str:
    """For the Allow card and the risk check: the script/address with the values shown in place."""
    def fill(s, enc=None):
        return PLACEHOLDER.sub(lambda m: (enc or as_text)(values.get(m.group(1), "")), s)
    k = t["kind"]
    if k == "command":
        return fill(t["script"])
    if k == "web":
        url = build_url(t, values)
        return f"{t['method']} {url}" + (f"\n\n{json.dumps(build_body(t, values), ensure_ascii=False)[:2000]}"
                                         if t["method"] == "POST" else "")
    if k == "sandbox":
        return fill(t["code"])
    return t["text"][:2000]


def build_url(t: dict, values: dict) -> str:
    return PLACEHOLDER.sub(lambda m: urllib.parse.quote(as_text(values.get(m.group(1), "")), safe=""), t["url"])


def build_body(t: dict, values: dict):
    def walk(x):
        if isinstance(x, str):
            m = PLACEHOLDER.fullmatch(x)
            if m:
                return values.get(m.group(1))
            return PLACEHOLDER.sub(lambda mm: as_text(values.get(mm.group(1), "")), x)
        if isinstance(x, list):
            return [walk(y) for y in x]
        if isinstance(x, dict):
            return {k: walk(v) for k, v in x.items()}
        return x
    return walk(t.get("body") or {})


def _q_bash(v: str) -> str:
    return "'" + v.replace("'", "'\"'\"'") + "'"


def _q_ps(v: str) -> str:
    return "'" + v.replace("'", "''") + "'"


def sandbox_code(t: dict, values: dict) -> str:
    """The script with the inputs set as variables at the top, each value quoted for the language."""
    lang = t["language"]
    lines = []
    for i in t["inputs"]:
        v = values.get(i["name"])
        n = i["name"]
        if lang == "python":
            lines.append(f"{n} = {v!r}")  # repr of str/int/float/bool/None is a Python literal
        elif lang == "powershell":
            if isinstance(v, bool):
                lines.append(f"${n} = ${'true' if v else 'false'}")
            elif isinstance(v, (int, float)):
                lines.append(f"${n} = {v!r}")
            else:
                lines.append(f"${n} = {_q_ps(as_text(v) if v is not None else '')}")
        else:
            lines.append(f"{n}={_q_bash(as_text(v) if v is not None else '')}")
    if lang == "python":
        body = PLACEHOLDER.sub(lambda m: m.group(1), t["code"])
    elif lang == "powershell":
        body = PLACEHOLDER.sub(lambda m: f"${m.group(1)}", t["code"])
    else:
        body = PLACEHOLDER.sub(lambda m: '"${' + m.group(1) + '}"', t["code"])
    return "\n".join(lines + [body])


def _check_web_host(url: str, t: dict, websearch) -> None:
    if t["home_network"]:
        want = urllib.parse.urlsplit(PLACEHOLDER.sub("x", t["url"])).hostname
        got = urllib.parse.urlsplit(url).hostname
        if (got or "").lower() != (want or "").lower():
            raise CustomError(f"this tool may only reach {want}")
        websearch.public_only(url, allow_private=True)  # never this PC itself (the assistant, the engine)
    else:
        websearch.public_only(url)


def web_request(t: dict, values: dict, websearch) -> str:
    url = build_url(t, values)
    _check_web_host(url, t, websearch)

    class Hop(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            _check_web_host(newurl, t, websearch)  # a redirect may not lead elsewhere either
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    data = None
    headers = {"User-Agent": websearch.UA, **t["headers"]}
    if t["method"] == "POST":
        data = json.dumps(build_body(t, values), ensure_ascii=False).encode("utf-8")
        headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=headers, method=t["method"])
    host = urllib.parse.urlsplit(url).hostname
    try:
        with urllib.request.build_opener(Hop).open(req, timeout=WEB_TIMEOUT) as r:
            body = r.read(WEB_MAX_BYTES + 1)
            status, ctype, cs = r.status, r.headers.get_content_type(), r.headers.get_content_charset() or "utf-8"
    except urllib.error.HTTPError as e:
        body = e.read(WEB_MAX_BYTES + 1) if e.fp else b""
        status, ctype, cs = e.code, e.headers.get_content_type() if e.headers else "", "utf-8"
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise CustomError(f"couldn't reach {host}: {getattr(e, 'reason', e)}") from None
    cut = len(body) > WEB_MAX_BYTES
    text = body[:WEB_MAX_BYTES].decode(cs, "replace")
    if "json" in ctype:
        try:
            text = json.dumps(json.loads(text), indent=2, ensure_ascii=False)
        except ValueError:
            pass
    return f"HTTP {status} ({ctype or 'unknown type'})" + (" [cut at 2 MB]" if cut else "") + "\n\n" + (text or "(empty)")
