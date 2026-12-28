#!/usr/bin/env python3
"""aictl: run YSSLabs, a local, configurable AI model.

One engine (llama.cpp llama-server) sits behind one gateway (gateway.py), which serves the
web app, the API and the chat history. Front-ends (cli, web, app) run one at a time; the
server can also be another, more powerful machine on your network.

Usage (or use the ai.ps1 / ai.sh wrappers):
  python aictl.py doctor                      check this computer (RAM, CPU, GPU, Docker)
  python aictl.py pull [model]                download a model's weights once (default: the default profile's model)
  python aictl.py start cli|web|app|api [--profile NAME]
  python aictl.py serve                       run the gateway in this window (what `start` runs in the background)
  python aictl.py stop                        stop the front-end, gateway and engine (frees the RAM)
  python aictl.py status
  python aictl.py share on|off|qr|link            use it from your phone / other PCs on your network (QR code to sign in)
  python aictl.py unload                      free the model's memory; the app stays open and reloads it when needed
  python aictl.py shortcuts                   desktop shortcuts to start and stop it with a double-click
  python aictl.py setup [--server|--client LINK]  the installer: the app, its icons and (if wanted) the AI itself
  python aictl.py connect LINK|local          which computer runs the AI (also in the app: Settings → Server)
  python aictl.py find                        list the PCs on your network that share the assistant
  python aictl.py engine                      download a ready-made llama.cpp engine (runtime = "native")
  python aictl.py bench [--profile NAME]      measure speed (tokens/second)
  python aictl.py models | profiles

Standard library only: needs Python 3.11+ and nothing else.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import ipaddress
import json
import os
import platform
import re
import secrets
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

import atomic
import certs
import config_edit
import pace
import promptlib
import resources

certs.install()  # a fresh Windows PC lacks most root certificates: let Windows fetch one when needed

ROOT = Path(__file__).resolve().parent  # the program: code and the web app


def _home() -> Path:
    """Where this PC's own things live: config, .env, chats and logs, engine, models.
    The installed app keeps them apart from the program (install.json, written by the installer), so
    installing an update never touches them. A plain folder (a git checkout) keeps everything in itself."""
    if os.environ.get("AI_HOME"):
        return Path(os.environ["AI_HOME"])
    try:
        return Path(json.loads((ROOT / "install.json").read_text(encoding="utf-8"))["home"])
    except (OSError, ValueError, KeyError, TypeError):
        return ROOT


HOME = _home()
CONFIG = Path(os.environ.get("LOCAL_AI_CONFIG", HOME / "config.toml"))
RUN = Path(os.environ.get("LOCAL_AI_RUN", HOME / ".run"))
ENV_FILE = Path(os.environ.get("LOCAL_AI_ENV", HOME / ".env"))
STATE = RUN / "state.json"
HF = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")
FRONTENDS = ("cli", "web", "app", "api")
IS_WIN = os.name == "nt"
VERSION = "0.3.0"


class AiError(Exception):
    """A problem the user can fix; printed without a traceback."""


class Stopped(AiError):
    """The person stopped a download (the progress callback returned False). Never a reason to try another way."""


class RestartNeeded(AiError):
    """Windows must restart to finish (WSL 2, Windows Sandbox). Exit code 3010, as Windows installers use:
    the installer then restarts (if allowed) and carries on after the next sign-in."""


# --------------------------------------------------------------------------- config

def seed_home() -> None:
    """First start of an installed copy: its settings start as the shipped defaults (never overwritten)."""
    if HOME != ROOT and not CONFIG.exists() and (ROOT / "config.toml").exists():
        HOME.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / "config.toml", CONFIG)


NAME = "YSSLabs"
OLD_NAME = "YSSVirus Assistant"   # what the app was called up to v84: still in people's settings files, icons and folders


def load_config(path: Path | None = None) -> dict:
    if path is None:
        seed_home()
    path = Path(path or CONFIG)
    if not path.exists():
        raise AiError(f"config not found: {path}")
    with atomic.patient(lambda: open(path, "rb")) as f:  # it may be being saved
        cfg = tomllib.load(f)
    cfg["_path"] = str(path.resolve())
    eng = cfg.setdefault("engine", {})
    srv = cfg.setdefault("server", {})
    # older configs kept the public host/port under [engine]
    srv.setdefault("host", eng.pop("host", "127.0.0.1"))
    srv.setdefault("port", eng.pop("port", 8080))
    for k, v in {"runtime": "docker", "backend": "cuda", "engine_port": 8081, "models_dir": "models",
                 "adapters_dir": "adapters", "default_profile": "chat", "threads": 0, "server_binary": "",
                 "vision_on_gpu": False, "idle_unload_minutes": 0}.items():
        eng.setdefault(k, v)
    if srv.get("name") == OLD_NAME:
        srv["name"] = NAME   # the settings file itself stays as it is
    for k, v in {"name": NAME, "data_dir": "data", "history": True, "require_token": "auto",
                 "auth": "accounts", "trust_this_pc": True, "max_upload_mb": 25, "cors_origins": []}.items():
        srv.setdefault(k, v)
    cfg.setdefault("client", {}).setdefault("server", "local")
    mem = cfg.setdefault("memory", {})
    for k, v in {"on": True, "recall_snippets": 2, "recall_chars": 160, "max_file_mb": 2,
                 "sources": ["chat", "file", "activity"]}.items():
        mem.setdefault(k, v)
    models, profiles = cfg.setdefault("models", {}), cfg.setdefault("profiles", {})
    if eng["runtime"] not in ("docker", "native"):
        raise AiError("engine.runtime must be 'docker' or 'native'")
    if int(eng["engine_port"]) == int(srv["port"]):
        raise AiError("engine.engine_port and server.port must be different")
    if not isinstance(eng["idle_unload_minutes"], (int, float)) or eng["idle_unload_minutes"] < 0:
        raise AiError("engine.idle_unload_minutes must be 0 (never) or a number of minutes")
    if srv["require_token"] not in ("auto", True, False):
        raise AiError("server.require_token must be \"auto\", true or false")
    if srv["auth"] not in AUTH_MODES:
        raise AiError("server.auth must be \"accounts\", \"token\" or \"off\"")
    promptlib.resolve_profiles(profiles)   # "@code", or the one-line prompt from before v83, stands for a base template
    for name, p in profiles.items():
        if p.get("model") not in models:
            raise AiError(f"profile '{name}' uses model '{p.get('model')}', which is not under [models]")
        for lora in p.get("loras", []):
            if not 0.0 <= float(lora.get("scale", 1.0)) <= 1.0:
                raise AiError(f"profile '{name}': LoRA scale must be between 0.0 and 1.0")
    if eng["default_profile"] not in profiles:
        raise AiError(f"engine.default_profile '{eng['default_profile']}' is not under [profiles]")
    return cfg


def dir_of(cfg: dict, key: str, section: str = "engine") -> Path:
    p = Path(cfg[section][key])
    return p if p.is_absolute() else HOME / p


def profile(cfg: dict, name: str | None) -> tuple[str, dict]:
    name = name or cfg["engine"]["default_profile"]
    if name not in cfg["profiles"]:
        raise AiError(f"unknown profile '{name}'. Choose from: {', '.join(cfg['profiles'])}")
    return name, cfg["profiles"][name]


def dotenv() -> dict:
    """KEY=VALUE pairs from the project's .env (git-ignored). Real environment variables win."""
    out = {}
    try:
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    return out


def access_token() -> str:
    return os.environ.get("AI_TOKEN") or dotenv().get("AI_TOKEN", "")


def is_loopback(host: str) -> bool:
    if host in ("localhost", ""):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


AUTH_MODES = ("accounts", "token", "off")


def auth_mode(cfg: dict) -> str:
    """accounts: users with passwords (and two-step codes). token: the old single AI_TOKEN password.
    off: no sign-in at all."""
    return cfg["server"].get("auth", "accounts")


def token_required(cfg: dict) -> bool:
    """Only for auth = "token": does the shared AI_TOKEN password have to be given?"""
    if auth_mode(cfg) != "token":
        return False
    rt = cfg["server"]["require_token"]
    return rt is True or (rt == "auto" and not is_loopback(cfg["server"]["host"]))


def auth_summary(cfg: dict) -> str:
    mode = auth_mode(cfg)
    if mode == "accounts":
        return "accounts (username, password, optional two-step code)"
    if mode == "token":
        return "shared password (AI_TOKEN)" if token_required(cfg) else "off (this computer only)"
    return "off: anyone who can reach it can use it"


def is_remote(cfg: dict) -> bool:
    return str(cfg["client"]["server"]).strip().lower() not in ("", "local")


def engine_url(cfg: dict) -> str:
    return f"http://127.0.0.1:{cfg['engine']['engine_port']}"


def gateway_url(cfg: dict) -> str:
    """Where the AI is: the chosen other computer, or this one."""
    if is_remote(cfg):
        return str(cfg["client"]["server"]).rstrip("/")
    return local_url(cfg)


def local_url(cfg: dict) -> str:
    """This computer's gateway, which the app always opens (it relays to the other computer if one is chosen)."""
    host = cfg["server"]["host"]
    host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    return f"http://{host}:{cfg['server']['port']}"


# --------------------------------------------------------------------------- sharing & settings

def write_atomic(path: Path, text: str, private: bool = False) -> None:
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    if private and not IS_WIN:
        os.chmod(tmp, 0o600)
    atomic.replace(tmp, path)


def toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    return json.dumps(str(v))


def set_config_value(path: str | Path, section: str, key: str, value) -> None:
    """Change one `key = value` line inside [section] of config.toml, keeping comments and layout."""
    path = Path(path)
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    start, end = None, len(lines)
    for i, line in enumerate(lines):
        st = line.strip()
        if st.startswith("[") and not st.startswith("[["):
            if start is not None:
                end = i
                break
            if st.split("#")[0].strip() == f"[{section}]":
                start = i
    new_val = toml_value(value)
    if start is None:
        lines.append(f"\n[{section}]\n{key} = {new_val}\n")
    else:
        pat = re.compile(rf'^(\s*{re.escape(key)}\s*=\s*)("(?:[^"\\]|\\.)*"|[^#\r\n]*?)([ \t]*(?:#.*)?)(\r?\n?)$')
        for i in range(start + 1, end):
            m = pat.match(lines[i])
            if m:
                lines[i] = f"{m.group(1)}{new_val}{m.group(3)}{m.group(4)}"
                break
        else:
            lines.insert(start + 1, f"{key} = {new_val}\n")
    text = "".join(lines)
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise AiError(f"couldn't update {path.name} safely ({e}); edit [{section}] {key} by hand") from e
    write_atomic(path, text)


def ensure_token() -> tuple[str, bool]:
    """The server password (AI_TOKEN). Creates a strong one in .env if there is none. (token, created)"""
    tok = access_token()
    if tok:
        return tok, False
    tok = secrets.token_urlsafe(32)
    set_env_value("AI_TOKEN", tok)
    return tok, True


def set_env_value(key: str, value: str) -> None:
    """Set KEY=value in .env (created from .env.example if missing), keeping the other lines."""
    example = ROOT / ".env.example"
    text = ENV_FILE.read_text(encoding="utf-8") if ENV_FILE.exists() else (
        example.read_text(encoding="utf-8") if example.exists() else "")
    if re.search(rf"^{re.escape(key)}=.*$", text, re.M):
        text = re.sub(rf"^{re.escape(key)}=.*$", lambda _: f"{key}={value}", text, count=1, flags=re.M)
    else:
        text += ("\n" if text and not text.endswith("\n") else "") + f"{key}={value}\n"
    write_atomic(ENV_FILE, text, private=True)


def is_sharing(cfg: dict) -> bool:
    return not is_loopback(str(cfg["server"]["host"]))


def lan_ips() -> list[str]:
    """This computer's addresses on the local network, the one with the default route first."""
    found: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # TEST-NET: picks the default route, sends nothing
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except OSError:
        pass
    out = []
    for ip in found:
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if a.is_private and not a.is_loopback and not a.is_link_local and ip not in out:
            out.append(ip)
    return out


def share_urls(cfg: dict) -> list[str]:
    host = str(cfg["server"]["host"])
    port = cfg["server"]["port"]
    ips = lan_ips() if host in ("0.0.0.0", "::", "") else [host]
    return [f"http://{ip}:{port}" for ip in ips]


def set_sharing(cfg: dict, on: bool) -> tuple[dict, bool]:
    """Turn network sharing on/off in config.toml (and make a password if needed). (new cfg, token created)"""
    if is_remote(cfg):
        raise AiError("this computer uses another machine as its server ([client] server); share from that one")
    created = False
    if on and auth_mode(cfg) == "token":  # with accounts, people sign in with their own password
        _, created = ensure_token()
    set_config_value(cfg["_path"], "server", "host", "0.0.0.0" if on else "127.0.0.1")
    return load_config(cfg["_path"]), created


def qr_module():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import qr
    return qr


def accounts(cfg: dict):
    """The user store (auth.py) in the server's data folder."""
    qr_module()  # puts ROOT on sys.path
    import auth
    return auth.Accounts(dir_of(cfg, "data_dir", "server"), issuer=cfg["server"].get("name", "YSSLabs"))


def share_token(cfg: dict, label: str) -> str:
    """What goes after #token= in a sign-in link. With accounts: a new token for the PC's owner
    (listed and revocable in Settings, Account). Otherwise the shared AI_TOKEN password."""
    if auth_mode(cfg) != "accounts":
        return access_token()
    owner = accounts(cfg).owner()
    if not owner:
        raise AiError("make your account first: open the app on this PC (ai start web), or run: ai user add <name>")
    return accounts(cfg).new_token(owner["name"], label)


def print_share(cfg: dict, qr: bool = True) -> None:
    urls = share_urls(cfg)
    if not urls:
        print("Sharing is on, but this computer doesn't seem to be on a network right now.")
        return
    url = urls[0]
    print(f"\nOn your phone or another PC, open:  {BOLD}{url}{RESET}")
    for other in urls[1:]:
        print(f"  (or {other})")
    if not qr and auth_mode(cfg) == "accounts":
        print("People sign in with their own account. For a sign-in QR code: ai share qr")
        return
    tok = share_token(cfg, "QR code (command line)")
    if tok:
        if IS_WIN:
            os.system("")  # turn on ANSI colours in the Windows console
        art = qr_module().to_terminal(qr_module().qr_matrix(f"{url}/#token={tok}"))
        try:
            print("\n" + art + "\n")
        except UnicodeEncodeError:
            print("(this console can't draw the QR code; it's also in the app under Settings → Server)")
        print("Scan it with the phone's camera: it opens the app and signs you in.")
        print("Treat the code like a password: anyone who scans it can use your assistant.")


SHARE_TIPS = """Tips:
  • Windows asks once whether Python may accept connections: allow it on Private networks only.
  • Keep the PC awake (Settings → System → Power) or the phone loses it.
  • Reserve this PC's address in your router (DHCP reservation) so the address above keeps working.
  • Home network or VPN only: this is plain http, so don't open it to the internet."""


def gateway_running() -> bool:
    gw = read_state().get("gateway") or {}
    return bool(gw.get("pid") and pid_alive(gw["pid"]))


def cmd_share(cfg: dict, action: str) -> None:
    if is_remote(cfg):
        raise AiError("this computer uses another machine as its server ([client] server); run `ai share` there")
    if action in ("qr", "link"):
        if not is_sharing(cfg):
            raise AiError("sharing is off. Turn it on with: ai share on")
        if action == "qr":
            return print_share(cfg)
        urls, tok = share_urls(cfg), share_token(cfg, "Link (command line)")
        if not urls or not tok:
            raise AiError("no network address or password yet; run: ai share on")
        print(f"{urls[0]}/#token={tok}")
        print("Paste this into the installer on the other computer. It contains the password: keep it private.",
              file=sys.stderr)
        return
    on = action == "on"
    if on == is_sharing(cfg) and (not on or access_token()):
        print("Already shared on your network." if on else "Already only on this PC.")
        if on:
            print_share(cfg, qr=False)
        return
    running = gateway_running()
    new, created = set_sharing(cfg, on)
    if created:
        print(f"Made a password for the server (AI_TOKEN in {ENV_FILE.name}).")
    if running:
        stop_gateway()
        ensure_gateway(new)
    if on:
        print("Sharing is on." + ("" if running else " It takes effect when you start it: ai start web"))
        print_share(new, qr=False)
        print("\n" + SHARE_TIPS)
    else:
        print("Sharing is off: only this PC can use the assistant now.")


# --------------------------------------------------------------------------- state

STATE_LOCK = threading.RLock()  # the gateway's threads all read and rewrite state.json: one at a time


def _in_use(fn):
    """Windows refuses to open or replace a file another process (`ai` on the command line) has open at that moment."""
    for _ in range(100):
        try:
            return fn()
        except PermissionError:
            time.sleep(0.01)
    return fn()


def read_state() -> dict:
    try:
        with STATE_LOCK:
            return json.loads(_in_use(STATE.read_text))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def write_state(state: dict) -> None:
    RUN.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(f".{os.getpid()}.tmp")
    with STATE_LOCK:
        tmp.write_text(json.dumps(state, indent=2))
        _in_use(lambda: os.replace(tmp, STATE))


def update_state(**changes) -> dict:
    """Read-modify-write: set keys (None removes one). Safe between the gateway's threads."""
    with STATE_LOCK:
        state = read_state()
        for k, v in changes.items():
            if v is None:
                state.pop(k, None)
            else:
                state[k] = v
        write_state(state)
        return state


def quiet_children() -> None:
    """Windows gives a console program its own window, in front of everything, when the program that starts it has no
    console (the server, the desktop shortcut). Here such a program gets a hidden one, unless a window was asked for."""
    if os.name != "nt" or getattr(subprocess.Popen, "yss_quiet", False):
        return
    import ctypes
    start = subprocess.Popen.__init__
    asked = subprocess.CREATE_NEW_CONSOLE | subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW

    def init(self, *a, **kw):
        flags = kw.get("creationflags", 0)
        if len(a) < 14 and not flags & asked and not ctypes.windll.kernel32.GetConsoleCP():   # 0: no console here
            kw["creationflags"] = flags | subprocess.CREATE_NO_WINDOW
        start(self, *a, **kw)
    subprocess.Popen.__init__ = init
    subprocess.Popen.yss_quiet = True


quiet_children()


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    if IS_WIN:
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)   # asked directly: no tasklist program each time
        k.OpenProcess.restype = wintypes.HANDLE
        h = k.OpenProcess(0x00100000, False, int(pid))   # SYNCHRONIZE: only to see whether it has ended
        if not h:
            return ctypes.get_last_error() == 5   # access denied: it's there, but not ours
        h = wintypes.HANDLE(h)
        try:
            return k.WaitForSingleObject(h, 0) == 0x102   # WAIT_TIMEOUT: still running
        finally:
            k.CloseHandle(h)
    try:
        if os.waitpid(pid, os.WNOHANG)[0] == pid:  # our own child that already exited: reap it
            return False
    except ChildProcessError:
        pass  # not our child
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def kill_pid(pid: int | None) -> None:
    if not pid_alive(pid):
        return
    if IS_WIN:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        for _ in range(100):   # it answers before the program is gone; a big model still holds its memory until then
            if not pid_alive(pid):
                return
            time.sleep(0.1)
        return
    try:
        os.killpg(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            return
    for _ in range(50):
        if not pid_alive(pid):
            return
        time.sleep(0.1)
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def detach_kwargs() -> dict:
    if IS_WIN:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}   # one hidden console for it and all it starts
    return {"start_new_session": True}


# --------------------------------------------------------------------------- HTTP

def http_json(url: str, body=None, timeout: float = 30, headers: dict | None = None, method: str | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def auth_headers(cfg: dict | None = None) -> dict:
    t = remote_token(cfg) if cfg and is_remote(cfg) else access_token()
    return {"Authorization": f"Bearer {t}"} if t else {}


def healthy(cfg: dict) -> bool:
    """Is the engine (llama-server) up with a model loaded?"""
    try:
        with urllib.request.urlopen(engine_url(cfg) + "/health", timeout=3) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError):
        return False


def gateway_up(cfg: dict) -> bool:
    try:
        with urllib.request.urlopen(local_url(cfg) + "/api/status", timeout=3) as r:
            return r.status == 200
    except urllib.error.HTTPError as e:
        # 502: our gateway is up, but the other computer it relays to isn't answering
        return e.code == 401 or e.code == 502 and (e.headers.get("Server") or "").startswith("YSSVirusAssistant")
    except (urllib.error.URLError, OSError):
        return False


# --------------------------------------------------------------------------- models

OLLAMA = os.environ.get("OLLAMA_REGISTRY", "https://registry.ollama.ai").rstrip("/")
OLLAMA_LAYERS = {"model": "application/vnd.ollama.image.model", "projector": "application/vnd.ollama.image.projector"}
GGUF_MAGIC = b"GGUF"


def model_source(model: dict) -> tuple[str, str]:
    """Where a [models.x] comes from: ("hf", owner/repo), ("ollama", name:tag) or ("url", https link)."""
    for kind, key in (("hf", "repo"), ("ollama", "ollama"), ("url", "url"), ("local", "local")):
        if model.get(key):
            return kind, str(model[key])
    raise AiError("this model has no repo, ollama, url or local in config.toml")


def source_label(model: dict) -> str:
    kind, ref = model_source(model)
    if kind == "hf":
        return f"{ref} [{model.get('quant', '?')}]"
    if kind == "ollama":
        return f"ollama {ref}"
    if kind == "local":
        return "made on this PC"
    return f"link {urllib.parse.urlsplit(ref).hostname}"


def _safe_part(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s).strip("._")[:80] or "x"


def model_dir(cfg: dict, model: dict) -> Path:
    kind, ref = model_source(model)
    if kind == "hf":
        return dir_of(cfg, "models_dir") / ref.replace("/", "__")
    if kind == "ollama":
        return dir_of(cfg, "models_dir") / ("ollama__" + _safe_part(ref.replace("/", "_").replace(":", "_")))
    if kind == "local":   # made on this PC (training.py): nothing to download
        return dir_of(cfg, "models_dir") / f"trained__{_safe_part(ref)}"
    u = urllib.parse.urlsplit(ref)
    return dir_of(cfg, "models_dir") / f"url__{_safe_part(u.hostname or '')}__{_safe_part(Path(u.path).stem)}"


def ollama_ref(ref: str) -> tuple[str, str]:
    """"gemma4:12b" -> ("library/gemma4", "12b"); "someone/model" -> ("someone/model", "latest")."""
    name, _, tag = ref.partition(":")
    return (name if "/" in name else f"library/{name}"), (tag or "latest")


def ollama_manifest(ref: str) -> dict:
    """The registry's manifest for an Ollama model (a JSON API, the same one `ollama pull` reads)."""
    name, tag = ollama_ref(ref)
    url = f"{OLLAMA}/v2/{name}/manifests/{urllib.parse.quote(tag)}"
    try:
        return http_json(url, timeout=60, headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"})
    except urllib.error.HTTPError as e:
        raise AiError(f"the Ollama library said {e.code} for {ref}: check the name and tag") from e
    except urllib.error.URLError as e:
        raise AiError(f"can't reach {OLLAMA}: {e.reason}") from e


def ollama_files(model: dict) -> list[dict]:
    ref = model["ollama"]
    layers = ollama_manifest(ref).get("layers") or []
    name, _ = ollama_ref(ref)
    out = []
    for kind, fname in (("model", "model.gguf"), ("projector", "mmproj.gguf")):
        if kind == "projector" and not model.get("mmproj"):
            continue
        lay = next((x for x in layers if x.get("mediaType") == OLLAMA_LAYERS[kind]), None)
        if not lay:
            if kind == "model":
                raise AiError(f"{ref} has no model file in the Ollama library")
            raise AiError(f"{ref} has no vision file (projector) in the Ollama library")
        digest = str(lay.get("digest") or "")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise AiError(f"the Ollama library sent an odd file id for {ref}")
        out.append({"name": fname, "url": f"{OLLAMA}/v2/{name}/blobs/{digest}", "size": int(lay.get("size") or 0),
                    "sha256": digest[7:]})
    return out


def _public_opener():
    """An opener that refuses any address that isn't public, on every redirect too (links people paste)."""
    import websearch
    return urllib.request.build_opener(websearch._Hop), websearch


def url_files(model: dict) -> list[dict]:
    url = model["url"]
    opener, ws = _public_opener()
    try:
        ws.public_only(url)
        with opener.open(urllib.request.Request(url, method="HEAD"), timeout=60) as r:
            size = int(r.headers.get("Content-Length") or 0)
    except ws.WebError as e:
        raise AiError(str(e)) from e
    except urllib.error.HTTPError as e:
        raise AiError(f"{urllib.parse.urlsplit(url).hostname} answered {e.code} for that link") from e
    except (urllib.error.URLError, OSError) as e:
        raise AiError(f"can't reach {urllib.parse.urlsplit(url).hostname}: {getattr(e, 'reason', e)}") from e
    return [{"name": "model.gguf", "url": url, "size": size or None, "sha256": None, "public_only": True}]


def source_files(model: dict) -> list[dict]:
    """What to download for a model: [{"name", "url", "size", "sha256"}] (sha256 None when the source has none)."""
    kind, ref = model_source(model)
    if kind == "ollama":
        return ollama_files(model)
    if kind == "url":
        return url_files(model)
    if kind == "local":
        raise AiError("this model was made on this PC and has nothing to download: its file models/trained__"
                      f"{_safe_part(ref)}/model.gguf is missing. Model Comparison & Training → Train a model → Use in chats puts it back")
    return [{"name": Path(f["path"]).name, "url": f"{HF}/{ref}/resolve/main/{f['path']}", "size": f.get("size"),
             "sha256": (f.get("lfs") or {}).get("oid")} for f in hf_files(model)]


def pick_files(tree: list[dict], pattern: str, mmproj: bool = False) -> list[dict]:
    """GGUF files from a repo listing whose name contains `pattern` (vision projectors only when mmproj)."""
    q = pattern.lower()
    files = [f for f in tree if f.get("type") == "file" and f["path"].lower().endswith(".gguf")
             and q in Path(f["path"]).name.lower() and ("mmproj" in f["path"].lower()) == mmproj]
    if not files:
        return []
    # Several matches (e.g. Q4_K_M and UD-Q4_K_M): prefer the exact name match, then the shortest name.
    exact = [f for f in files if Path(f["path"]).stem.lower().endswith(q) or f"-{q}-" in Path(f["path"]).name.lower()]
    files = exact or files
    folders = {str(Path(f["path"]).parent) for f in files}
    if len(folders) > 1:  # quant split into a folder: keep the first folder's parts only
        first = sorted(folders)[0]
        files = [f for f in files if str(Path(f["path"]).parent) == first]
    if not any("-of-" in f["path"] for f in files):
        files = [min(files, key=lambda f: len(f["path"]))]
    return sorted(files, key=lambda f: f["path"])


def hf_tree(model: dict) -> list[dict]:
    url = f"{HF}/api/models/{model['repo']}/tree/main?recursive=true"
    try:
        return http_json(url, timeout=60)
    except urllib.error.HTTPError as e:
        raise AiError(f"Hugging Face said {e.code} for {model['repo']}: check the repo name in config.toml") from e
    except urllib.error.URLError as e:
        raise AiError(f"can't reach {HF}: {e.reason}. Pulling needs internet once; running doesn't.") from e


def hf_files(model: dict, tree: list[dict] | None = None) -> list[dict]:
    tree = hf_tree(model) if tree is None else tree
    files = pick_files(tree, model["quant"])
    if not files:
        raise AiError(f"no .gguf file matching quant '{model['quant']}' in {model['repo']}")
    if model.get("mmproj"):
        proj = pick_files(tree, model["mmproj"], mmproj=True)
        if not proj:
            raise AiError(f"no vision file (mmproj) matching '{model['mmproj']}' in {model['repo']}")
        files += proj[:1]
    return files


def local_model_file(cfg: dict, model: dict, mmproj: bool = False) -> Path | None:
    d = model_dir(cfg, model)
    if not d.exists():
        return None
    if model_source(model)[0] != "hf":  # Ollama and links are saved under fixed names
        if mmproj and not model.get("mmproj"):
            return None
        f = d / ("mmproj.gguf" if mmproj else "model.gguf")
        return f if f.is_file() else None
    q = (model.get("mmproj") if mmproj else model["quant"]) or ""
    if not q:
        return None
    found = sorted(p for p in d.rglob("*.gguf")
                   if q.lower() in p.name.lower() and ("mmproj" in p.name.lower()) == mmproj)
    if not found:
        return None
    firsts = [p for p in found if "-00001-of-" in p.name]
    return firsts[0] if firsts else min(found, key=lambda p: len(p.name))


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _keep_bad(path: Path) -> Path:
    """Move a file aside as <name>.bad (or .bad2, .bad3 ... so an earlier one is never overwritten)."""
    base = path.with_suffix("") if path.suffix == ".part" else path
    bad, n = base.with_name(base.name + ".bad"), 1
    while bad.exists():
        n += 1
        bad = base.with_name(f"{base.name}.bad{n}")
    path.replace(bad)
    return bad


def _not_gguf(part: Path) -> AiError:
    bad = _keep_bad(part)
    return AiError(f"that download isn't a GGUF model file (kept as {bad.name}); llama.cpp can only load .gguf models")


# A dropped connection (Wi-Fi, mobile hotspot, a proxy that cuts long downloads) makes Python's HTTP reader
# simply stop, with no error. So every download checks it got every byte and carries on from where it stopped.
DOWNLOAD_TRIES = 12        # drops in a row with no progress before giving up (about 4 minutes; the .part stays)
_DROPS = (ConnectionError, TimeoutError, http.client.IncompleteRead, http.client.RemoteDisconnected, ssl.SSLError)


def _range_start(r) -> int | None:
    """Where a 206 reply really starts ("Content-Range: bytes 100-199/200" -> 100), None if it doesn't say."""
    m = re.match(r"\s*bytes\s+(\d+)-", r.headers.get("Content-Range") or "")
    return int(m.group(1)) if m else None


def download(url: str, dest: Path, size: int | None, on_progress=None, opener=None, magic: bytes | None = None) -> None:
    """Resumable download (a .part file is kept). `on_progress(dict)` replaces the console line; when it
    returns False the download stops (the .part stays, so the next try resumes). With `magic` (models: GGUF_MAGIC)
    the file must start with those bytes: anything else is kept as .bad and refused. `opener` checks redirects.
    A connection that drops or ends early is picked up again where it stopped; the file is only finished once it
    has exactly the expected number of bytes."""
    part = dest.with_suffix(dest.suffix + ".part")
    have = part.stat().st_size if part.exists() else 0
    if magic and have >= len(magic):
        with open(part, "rb") as f:
            head = f.read(len(magic))
        if head != magic:  # checked after closing: Windows can't rename an open file
            raise _not_gguf(part)
    if size and have > size:  # an older or different file: it can never become the right one
        _keep_bad(part)
        have = 0
    expect, drops, t0, start = size, 0, time.time(), have
    while not (expect and have == expect):
        req = urllib.request.Request(url, headers={"Range": f"bytes={have}-"} if have else {})
        got_before = have
        try:
            with (opener.open(req, timeout=60) if opener else urllib.request.urlopen(req, timeout=60)) as r:
                if have and (r.status != 206 or _range_start(r) not in (None, have)):
                    have = 0  # server ignored the range (or sent another part): start over
                length = int(r.headers.get("Content-Length") or 0)
                if not expect and length:
                    expect = have + length
                first = bool(magic) and not have
                with open(part, "ab" if have else "wb") as f:
                    while chunk := r.read(1 << 20):
                        if first:
                            first = False
                            if chunk[:len(magic)] != magic:
                                f.write(chunk)
                                f.close()
                                raise _not_gguf(part)
                        f.write(chunk)
                        have += len(chunk)
                        rate = (have - start) / max(time.time() - t0, 1e-6) / 1e6
                        if on_progress:
                            if on_progress({"phase": "download", "file": dest.name, "done": have,
                                            "total": expect or 0, "rate": round(max(rate, 0), 1)}) is False:
                                raise Stopped("stopped (the part already downloaded is kept; starting again resumes)")
                            continue
                        pct = f"{100 * have / expect:5.1f}%" if expect else ""
                        print(f"\r  {dest.name}: {have / 1e9:6.2f} GB {pct}  {max(rate, 0):5.1f} MB/s",
                              end="", flush=True)
            if not expect:  # the server never said how big it is: take what came
                break
            if have > expect:
                bad = _keep_bad(part)
                raise AiError(f"{dest.name} came out bigger than the server said ({have} of {expect} bytes; "
                              f"kept as {bad.name}). Something on this network is changing downloads.")
            if have == expect:
                break
            why = "the connection ended early"
        except urllib.error.HTTPError as e:
            if e.code == 416 and expect and have == expect:
                break
            raise
        except urllib.error.URLError as e:
            if certs.is_cert_error(e) or not isinstance(e.reason, OSError):
                raise
            why = f"the connection dropped ({e.reason})"
        except _DROPS as e:
            if isinstance(e, ssl.SSLCertVerificationError):
                raise
            why = f"the connection dropped ({e.__class__.__name__})"
        drops = 0 if have > got_before else drops + 1
        if drops >= DOWNLOAD_TRIES:
            raise AiError(f"{dest.name}: {why}, {drops} times in a row without getting further. "
                          f"{have / 1e9:.2f} GB is kept; starting again carries on from there.")
        if not on_progress:
            print(f"\n  {dest.name}: {why} at {have / 1e9:.2f} GB, carrying on …")
        time.sleep(min(2 ** min(drops, 5), 30) if drops else 1)
        if on_progress and on_progress({"phase": "download", "file": dest.name, "done": have,
                                        "total": expect or 0, "rate": 0}) is False:
            raise Stopped("stopped (the part already downloaded is kept; starting again resumes)")
    if not on_progress:
        print()
    part.replace(dest)


def _resume_from_bad(dest: Path, size: int | None, want: str | None) -> None:
    """Older versions finished a download whose connection had ended early, so its checksum failed and it was kept
    as .bad. Such a file is the right start of the file: carry on from it instead of from zero. Only when the
    source publishes a checksum (it's checked again at the end) and only a .bad shorter than the real file."""
    part = dest.with_name(dest.name + ".part")
    bad = dest.with_name(dest.name + ".bad")
    if not (want and size) or part.exists() or not bad.is_file() or not 0 < bad.stat().st_size < size:
        return
    with open(bad, "rb") as f:
        if f.read(len(GGUF_MAGIC)) != GGUF_MAGIC:
            return
    bad.replace(part)
    print(f"  {dest.name}: carrying on from the earlier unfinished download ({part.stat().st_size / 1e9:.2f} GB)")


# A PC whose memory flips the odd bit (seen 2026-12-15: a few single-bit flips per 30 GB, in different places on
# every download) never gets a whole file right. But two complete copies are almost never wrong in the same place,
# so they can be mended piece by piece: where they agree the piece is kept; where they differ that piece is fetched
# again and a version is kept only once two sources match. The whole file must still pass its SHA-256.
REPAIR_BLOCK = 64 << 20    # piece size: 64 MB
REPAIR_FETCHES = 4         # fresh downloads of one disputed piece before giving up on it


def _full_copies(dest: Path, size: int | None) -> list[Path]:
    """Complete earlier copies of dest kept as .bad, .bad2 ... (the right size and a GGUF start), oldest first."""
    if not size:
        return []
    out = []
    for p in sorted(dest.parent.glob(dest.name + ".bad*"), key=lambda p: (len(p.name), p.name)):
        if not re.fullmatch(re.escape(dest.name) + r"\.bad\d*", p.name) or not p.is_file():
            continue
        if p.stat().st_size != size:
            continue
        with open(p, "rb") as f:
            if f.read(len(GGUF_MAGIC)) == GGUF_MAGIC:
                out.append(p)
    return out


def _fetch_range(url: str, start: int, length: int, opener=None) -> bytes:
    """Bytes start..start+length-1 of url, trying again when the connection drops. Refuses a reply that isn't
    exactly that piece (a server that ignores Range sends the whole file: that can't be used to mend one piece)."""
    drops = 0
    while True:
        req = urllib.request.Request(url, headers={"Range": f"bytes={start}-{start + length - 1}"})
        try:
            with (opener.open(req, timeout=60) if opener else urllib.request.urlopen(req, timeout=60)) as r:
                if r.status != 206 or _range_start(r) != start:
                    raise AiError("the server doesn't send single pieces of a file, so it can't be mended")
                data = r.read(length + 1)
            if len(data) == length:
                return data
            if len(data) > length:
                raise AiError("the server sent more than the piece that was asked for")
            why = "the connection ended early"
        except urllib.error.URLError as e:
            if isinstance(e, urllib.error.HTTPError) or certs.is_cert_error(e) or not isinstance(e.reason, OSError):
                raise
            why = f"the connection dropped ({e.reason})"
        except _DROPS as e:
            if isinstance(e, ssl.SSLCertVerificationError):
                raise
            why = f"the connection dropped ({e.__class__.__name__})"
        drops += 1
        if drops >= DOWNLOAD_TRIES:
            raise AiError(f"fetching a piece again failed: {why}, {drops} times in a row")
        time.sleep(min(2 ** min(drops, 5), 30))


def _repair_from_copies(url: str, dest: Path, size: int, want: str, copies: list[Path], on_progress=None,
                        opener=None) -> bool:
    """Build dest from two or more complete but damaged copies. Per piece, a version is used only when two sources
    (the copies, plus fresh downloads of that piece) match exactly. Returns True only when the mended file passes
    the published SHA-256; it is never put in place otherwise. The copies themselves are left untouched."""
    if len(copies) < 2 or not want:
        return False
    out = dest.with_name(dest.name + ".mend")
    if shutil.disk_usage(dest.parent).free < size + (1 << 30):
        print(f"  {dest.name}: not enough free disk space to mend it from the earlier copies")
        return False
    print(f"  {dest.name}: mending it from {len(copies)} earlier copies ({', '.join(p.name for p in copies)})")
    fixed = fetched = 0
    hs = [open(p, "rb") for p in copies]
    try:
        with open(out, "wb") as w:
            for start in range(0, size, REPAIR_BLOCK):
                n = min(REPAIR_BLOCK, size - start)
                seen = []  # every version of this piece read or fetched so far
                for h in hs:
                    h.seek(start)
                    seen.append(h.read(n))
                good = next((v for i, v in enumerate(seen) if v in seen[i + 1:]), None)
                if good is not None and any(v != good for v in seen):
                    fixed += 1  # the copies disagree, but two of them already match
                tries = 0
                while good is None:
                    if tries >= REPAIR_FETCHES:
                        raise AiError(f"piece at {start / 1e9:.2f} GB came out different every time "
                                      f"({len(seen)} versions)")
                    tries += 1
                    fetched += 1
                    v = _fetch_range(url, start, n, opener)
                    good = v if v in seen else None
                    seen.append(v)
                    if good is not None:
                        fixed += 1
                w.write(good)
                if on_progress and on_progress({"phase": "repair", "file": dest.name, "done": start + n,
                                                "total": size, "rate": 0}) is False:
                    raise Stopped("stopped (the earlier copies are kept; starting again mends it again)")
                if not on_progress:
                    print(f"\r  {dest.name}: {100 * (start + n) / size:5.1f}% checked, {fixed} piece(s) mended",
                          end="", flush=True)
    except (AiError, urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:
        # Any failure (a refused or dropped piece, a certificate or disk error) leaves the normal download to try:
        # mending is only ever a shortcut. URLError/HTTPError and ssl errors are OSErrors too.
        if not on_progress:
            print()
        out.unlink(missing_ok=True)  # our own half-built file; the copies stay
        if isinstance(e, Stopped):
            raise
        print(f"  {dest.name}: couldn't mend it ({e.__class__.__name__}: {e}); downloading it again instead")
        return False
    finally:
        for h in hs:
            h.close()
    if not on_progress:
        print(f"\n  {dest.name}: {fixed} piece(s) mended, {fetched} fetched again; checking SHA-256 …",
              end="", flush=True)
    if on_progress and on_progress({"phase": "verify", "file": dest.name, "done": 0, "total": size,
                                    "rate": 0}) is False:
        out.unlink(missing_ok=True)
        raise Stopped("stopped")
    if sha256(out) != want:
        bad = out.with_name(dest.name + ".mended.bad")  # only the latest failed mend is kept, never a pile of them
        out.replace(bad)
        print(f" doesn't match (kept as {bad.name})")
        return False
    print(" ok")
    out.replace(dest)
    return True


LOCK_GRACE = 5.0  # seconds an empty pull lock counts as a download that is just starting


def _pull_lock(d: Path):
    """One download of a model folder at a time across processes (the app and `ai pull` in a window): a lock file in
    RUN holding the pid. A lock whose process is gone is taken over. Returns the lock path; remove it when done."""
    RUN.mkdir(parents=True, exist_ok=True)
    lock = RUN / f"pull-{hashlib.sha256(str(d.resolve()).lower().encode()).hexdigest()[:16]}.lock"
    for _ in range(3):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                raw = lock.read_text(encoding="ascii").strip()
            except FileNotFoundError:
                continue  # the other download just finished: try again
            except OSError:
                raw = ""  # can't be read (Windows: still being written): like an empty lock, live for LOCK_GRACE
            try:
                # abs(): a lock dated in the future (clock changed) counts by its distance, so it can't stay young forever
                age = abs(time.time() - lock.stat().st_mtime)
            except FileNotFoundError:
                continue
            except OSError:
                age = LOCK_GRACE  # can't even be looked at: not a download just starting
            pid = int(raw) if raw.isdigit() else 0
            # an empty lock is a download that created it a moment ago and hasn't written its pid yet:
            # only one that has stayed empty for LOCK_GRACE seconds is left over from a crash
            if (pid and pid_alive(pid)) or (not raw and age < LOCK_GRACE):
                raise AiError("this model is already being downloaded (in the app or another window); "
                              "wait for that to finish, or stop it first") from None
            try:
                lock.unlink(missing_ok=True)  # left by a download that crashed
            except OSError:
                raise AiError("couldn't take the download lock for this model; try again") from None
            continue
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(str(os.getpid()))
        return lock
    raise AiError("couldn't take the download lock for this model; try again")


def cmd_pull(cfg: dict, name: str | None, on_progress=None) -> None:
    if name is None:
        name = cfg["profiles"][cfg["engine"]["default_profile"]]["model"]
    if name not in cfg["models"]:
        raise AiError(f"unknown model '{name}'. Choose from: {', '.join(cfg['models'])}")
    d = model_dir(cfg, cfg["models"][name])
    d.mkdir(parents=True, exist_ok=True)
    lock = _pull_lock(d)  # so cleaning up a stale .mend below can never hit another download's file
    try:
        _pull(cfg, name, on_progress)
    finally:
        lock.unlink(missing_ok=True)


def _pull(cfg: dict, name: str, on_progress=None) -> None:
    if name is None:
        name = cfg["profiles"][cfg["engine"]["default_profile"]]["model"]
    if name not in cfg["models"]:
        raise AiError(f"unknown model '{name}'. Choose from: {', '.join(cfg['models'])}")
    model = cfg["models"][name]
    if model_source(model)[0] == "local" and local_model_file(cfg, model):
        return   # made on this PC: the file is already in its place
    files = source_files(model)
    need = sum(f.get("size") or 0 for f in files)
    d = model_dir(cfg, model)
    d.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(d).free
    print(f"{name}: {source_label(model)}{' + vision' if model.get('mmproj') else ''}"
          f" → {len(files)} file(s), {need / 1e9:.1f} GB")
    if need > free:
        raise AiError(f"not enough disk space in {d}: need {need / 1e9:.1f} GB, have {free / 1e9:.1f} GB")
    opener = _public_opener()[0] if any(f.get("public_only") for f in files) else None
    for f in files:
        dest = d / f["name"]
        want = f.get("sha256")
        dest.with_name(dest.name + ".mend").unlink(missing_ok=True)  # our own half-built mend from a crash or Ctrl-C
        if f.get("public_only"):
            import websearch
            try:
                websearch.public_only(f["url"])
            except websearch.WebError as e:
                raise AiError(str(e)) from e
        if dest.exists() and f.get("size") and dest.stat().st_size == f.get("size"):
            print(f"  {dest.name}: already downloaded")
        elif _repair_from_copies(f["url"], dest, f.get("size"), want, _full_copies(dest, f.get("size")),
                                 on_progress, opener):
            continue  # mended and its SHA-256 already checked
        else:
            _resume_from_bad(dest, f.get("size"), want)
            download(f["url"], dest, f.get("size"), on_progress, opener=opener, magic=GGUF_MAGIC)
        if want:
            if on_progress and on_progress({"phase": "verify", "file": dest.name, "done": 0,
                                            "total": f.get("size") or 0, "rate": 0}) is False:
                raise Stopped("stopped")
            print(f"  {dest.name}: checking SHA-256 …", end="", flush=True)
            got = sha256(dest)
            if got != want:
                bad = _keep_bad(dest)
                print(" doesn't match")
                if _repair_from_copies(f["url"], dest, f.get("size"), want, _full_copies(dest, f.get("size")),
                                       on_progress, opener):
                    continue
                again = len(_full_copies(dest, f.get("size"))) < 2
                raise AiError(f"{dest.name} arrived complete but its contents don't match what {source_label(model)}"
                              f" published (kept as {bad.name}). "
                              + ("Download it again: with two complete copies the app mends the file piece by piece. "
                                 if again else "")
                              + "If every download of it fails, either something on this network (antivirus web "
                              "scanning, a proxy or filter) is changing downloads, or this PC's memory is flipping "
                              "bits: test the memory (MemTest86) or try with fewer memory sticks.")
            print(" ok")
    print(f"Done. Model saved in {d}")


# --------------------------------------------------------------------------- engine capabilities

def parse_caps(help_text: str) -> dict:
    """What this llama-server build supports, read from its --help (flag names change between versions)."""
    flags = sorted(set(re.findall(r"(?<![\w-])(--?[a-zA-Z][\w-]*)", help_text)))
    lora_colon = bool(re.search(r"--lora-scaled\s+\S*FNAME:SCALE", help_text))
    return {"flags": flags, "lora_colon": lora_colon}


def compose_cmd(cfg: dict) -> list[str]:
    files = ["-f", str(ROOT / "docker-compose.yml")]
    if cfg["engine"]["backend"] == "cuda":
        files += ["-f", str(ROOT / "docker-compose.gpu.yml")]
    return ["docker", "compose", "--project-directory", str(ROOT), *files]


def compose_env(cfg: dict, args: list[str]) -> dict:
    env = dict(os.environ)
    env.update({
        "ENGINE_ARGS": " ".join(json.dumps(a) if " " in a else a for a in args),
        "ENGINE_PORT": str(cfg["engine"]["engine_port"]),
        "BACKEND": cfg["engine"]["backend"],
        "MODELS_DIR": str(dir_of(cfg, "models_dir")),
        "ADAPTERS_DIR": str(dir_of(cfg, "adapters_dir")),
    })
    return env


def server_binary(cfg: dict) -> str:
    b = cfg["engine"].get("server_binary") or shutil.which("llama-server") or shutil.which("llama-server.exe")
    if b and not Path(b).is_absolute():
        b = str(HOME / b)  # relative to this PC's folder, not to wherever the command was run
    if not b or not Path(b).exists():
        raise AiError("llama-server not found. Set engine.server_binary in config.toml (see README: native setup)")
    return b


def engine_command(cfg: dict) -> list[str]:
    """How to launch the native engine. A .py stand-in (the tests' fake server) runs through this Python,
    because Windows can't execute a script directly."""
    b = server_binary(cfg)
    return [sys.executable, b] if b.lower().endswith(".py") else [b]


def engine_caps(cfg: dict) -> dict:
    """Run `llama-server --help` once per binary/image and cache what it supports."""
    if cfg["engine"]["runtime"] == "native":
        b = server_binary(cfg)
        check_vc_runtime()
        key = f"native:{Path(b).resolve()}:{os.stat(b).st_mtime_ns}"
        cmd, env = [*engine_command(cfg), "--help"], None
    else:
        if not shutil.which("docker"):
            raise AiError("docker not found. Install Docker Desktop, or set engine.runtime = \"native\"")
        image = f"local-ai-engine:{cfg['engine']['backend']}"
        img = subprocess.run(["docker", "image", "inspect", image, "--format", "{{.Id}}"],
                             capture_output=True, text=True).stdout.strip()
        if not img and IS_WIN:
            raise AiError("the engine isn't set up on this PC yet. Open Settings → Server → Set up this PC (it "
                          "downloads the ready-made engine), or run: ai engine. To build it in Docker instead "
                          "(10-20+ minutes, Docker gets half the RAM): docker compose build engine")
        if not img:
            print("Building the engine image (llama.cpp, once; 10-20 minutes) …")
            env = compose_env(cfg, ["--help"])
            if subprocess.run([*compose_cmd(cfg), "build", "engine"], env=env).returncode:
                raise AiError("building the engine image failed (see output above)")
            img = subprocess.run(["docker", "image", "inspect", image, "--format", "{{.Id}}"],
                                 capture_output=True, text=True).stdout.strip()
        key = f"docker:{img}"
        cmd = [*compose_cmd(cfg), "run", "--rm", "--no-deps", "--entrypoint", "llama-server", "engine", "--help"]
        env = compose_env(cfg, ["--help"])
    cache = RUN / "caps.json"
    try:
        saved = json.loads(cache.read_text())
        if saved.get("key") == key:
            return saved["caps"]
    except (FileNotFoundError, json.JSONDecodeError, KeyError):
        pass
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=180, env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise AiError(f"couldn't run llama-server --help: {e}") from e
    text = out.stdout + out.stderr
    if "--port" not in text:
        raise AiError("llama-server --help gave no usable output; is engine.server_binary a llama-server?")
    caps = parse_caps(text)
    RUN.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"key": key, "caps": caps}))
    return caps


# --------------------------------------------------------------------------- engine

def engine_args(cfg: dict, prof: dict, runtime: str, caps: dict) -> list[str]:
    """llama-server arguments for a profile, for this build's flag dialect. Docker paths are container paths."""
    has = set(caps["flags"]).__contains__
    model = cfg["models"][prof["model"]]
    path = local_model_file(cfg, model)
    if path is None:
        raise AiError(f"model '{prof['model']}' isn't downloaded yet. Download it in the app (Settings → Server → "
                      f"Set up this PC, or the Models page), or run: ai pull {prof['model']}")
    models, adapters = dir_of(cfg, "models_dir"), dir_of(cfg, "adapters_dir")

    def mapped(p: Path, base: Path, mount: str) -> str:
        return f"{mount}/{p.relative_to(base).as_posix()}" if runtime == "docker" else str(p)

    def need(flag: str, why: str) -> None:
        if not has(flag):
            raise AiError(f"this llama-server has no {flag} ({why}). Use a newer llama.cpp build")

    args = ["-m", mapped(path, models, "/models"),
            "--host", "0.0.0.0" if runtime == "docker" else "127.0.0.1",
            "--port", "8080" if runtime == "docker" else str(cfg["engine"]["engine_port"]),
            "-c", str(model.get("context", 8192)),
            "-ngl", str(model.get("gpu_layers", 99)),
            "--alias", prof["model"]]
    if has("--jinja"):
        args.append("--jinja")
    if has("--no-webui"):
        args.append("--no-webui")  # the gateway serves the app
    if model.get("cpu_moe"):
        if has("--cpu-moe"):
            args.append("--cpu-moe")
        elif has("--n-cpu-moe"):
            args += ["--n-cpu-moe", "999"]
        else:
            need("--cpu-moe", "needed to keep MoE experts in RAM")
    if runtime == "docker" and IS_WIN and has("--no-mmap"):
        args.append("--no-mmap")  # mmap over the WSL2 file share is very slow; read the file into RAM once
    if cfg["engine"].get("threads"):
        args += ["-t", str(cfg["engine"]["threads"])]
    if model.get("mmproj"):
        proj = local_model_file(cfg, model, mmproj=True)
        if proj is None:
            raise AiError(f"vision file for '{prof['model']}' isn't downloaded yet. Download it in the app "
                          f"(Settings → Server → Set up this PC, or the Models page), or run: ai pull {prof['model']}")
        need("--mmproj", "needed for image input")
        args += ["--mmproj", mapped(proj, models, "/models")]
        if not cfg["engine"].get("vision_on_gpu") and has("--no-mmproj-offload"):
            args.append("--no-mmproj-offload")
    for lora in prof.get("loras", []):
        f = adapters / lora["file"]
        if not f.exists():
            raise AiError(f"LoRA file not found: {f}")
        need("--lora-scaled", "needed for fine-tunes")
        p, s = mapped(f, adapters, "/adapters"), str(float(lora.get("scale", 1.0)))
        args += ["--lora-scaled", f"{p}:{s}"] if caps.get("lora_colon") else ["--lora-scaled", p, s]
    args += [str(a) for a in model.get("extra_args", [])]
    return args


def start_engine(cfg: dict, args: list[str]) -> dict:
    runtime = cfg["engine"]["runtime"]
    for d in (RUN, dir_of(cfg, "models_dir"), dir_of(cfg, "adapters_dir")):
        d.mkdir(parents=True, exist_ok=True)
    if runtime == "docker":
        print("Starting engine container …")
        r = subprocess.run([*compose_cmd(cfg), "up", "-d", "engine"], env=compose_env(cfg, args))
        if r.returncode:
            raise AiError("docker compose failed to start the engine (see output above)")
        return {"runtime": "docker", "pid": None}
    with open(RUN / "engine.log", "ab") as log:
        (RUN / "slots").mkdir(exist_ok=True)   # what it has read can be kept here while a tool needs the memory (parking.py)
        p = subprocess.Popen([*engine_command(cfg), *args], stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             env={**os.environ, "LLAMA_ARG_SLOT_SAVE_PATH": str((RUN / "slots").resolve())}, **detach_kwargs())
    return {"runtime": "native", "pid": p.pid, "process": resources.process_info(p.pid)}


class EngineStopped(AiError):
    """Someone unloaded the model while it was being loaded."""


def stop_engine(cfg: dict, own: bool = False) -> None:
    """`own`: only to load it again with other settings. Any other stop also ends a load that is going on."""
    eng = read_state().get("engine") or {}
    if eng.get("runtime") == "docker":
        subprocess.run([*compose_cmd(cfg), "stop", "engine"], env=compose_env(cfg, eng.get("args", [])))
    elif eng.get("pid"):
        kill_pid(eng["pid"])
    update_state(engine=None, **({} if own else {"engine_stopped": time.time()}))


def wait_healthy(cfg: dict, timeout: float = 900, quiet: bool = False) -> None:
    t0 = time.time()
    if not quiet:
        print("Loading model into memory", end="", flush=True)
    while time.time() - t0 < timeout:
        if healthy(cfg):
            if not quiet:
                print(f" ready ({time.time() - t0:.0f}s)")
            return
        eng = read_state().get("engine") or {}
        if eng.get("runtime") == "native" and not pid_alive(eng.get("pid")):
            if not quiet:
                print()
            raise AiError(f"llama-server exited during start-up. See {RUN / 'engine.log'}")
        if not quiet:
            print(".", end="", flush=True)
        time.sleep(1 if quiet else 2)
    if not quiet:
        print()
    raise AiError("engine did not become ready in time (see engine log / `docker compose logs engine`)")


def engine_plan(cfg: dict, prof: dict) -> dict:
    """What the engine would be started with for this profile and the active resource settings (resources.py):
    {"args": today's command, "request": what is compared with the running engine, "res", "shape", "has"}."""
    caps = engine_caps(cfg)
    args, has = engine_args(cfg, prof, cfg["engine"]["runtime"], caps), set(caps["flags"]).__contains__
    res = resources.current(cfg, read_state())
    path = local_model_file(cfg, cfg["models"][prof["model"]])
    shape = resources.shape(path) if path else None
    try:
        return {"args": args, "request": resources.request(args, res["settings"], shape, has), "res": res,
                "shape": shape, "has": has}
    except resources.ResourceError as e:
        raise AiError(f"resource settings '{res['label']}': {e}") from None


def engine_fits(cfg: dict, prof_name: str | None) -> None:
    """Raises AiError when these settings can't be used with this profile's model (nothing is loaded)."""
    if prof_name in cfg["profiles"]:
        engine_plan(cfg, cfg["profiles"][prof_name])


def engine_same(cfg: dict, prof_name: str) -> bool:
    """Was the running engine started with exactly what this profile and the resource settings ask for?"""
    eng = read_state().get("engine") or {}
    want = engine_plan(cfg, profile(cfg, prof_name)[1])["request"]
    return eng.get("request", eng.get("args")) == want and eng.get("runtime") == cfg["engine"]["runtime"]


def engine_mark() -> list | None:
    """Changes whenever the engine is loaded again, unloaded, or gets another priority or other cores."""
    eng = read_state().get("engine")
    return [eng.get("since"), eng.get("pid"), eng.get("soft")] if eng else None


def update_engine(**changes) -> dict:
    """Change keys of the loaded engine's entry in state.json (nothing when none is loaded)."""
    with STATE_LOCK:
        state = read_state()
        if state.get("engine") and any(state["engine"].get(k) != v for k, v in changes.items()):
            state["engine"].update(changes)
            write_state(state)
        return state


def soften_engine(settings: dict | None, again: bool = False) -> None:
    """Priority and cores of the running engine, at once."""
    eng = read_state().get("engine")
    if eng:
        got = resources.soften(eng, settings, again)
        with STATE_LOCK:
            if (read_state().get("engine") or {}).get("pid") == eng.get("pid"):  # not another one loaded just now
                update_engine(**got)


def fit_here(cfg: dict, plan: dict, load, say) -> tuple[str | None, dict]:
    """"Fit this PC": load, look whether the graphics card really holds it, and take the next step of
    resources.fit_steps when it doesn't. What worked is remembered, so the next load goes straight there."""
    s, shape, has = plan["res"]["settings"], plan["shape"], plan["has"]
    args = list(plan["args"])
    if has("--batch-size") and not {"-b", "--batch-size"} & set(args):
        args += ["-b", "512"]  # it reads in smaller pieces: a slow PC shows progress sooner
    engine = str(server_binary(cfg)) if cfg["engine"]["runtime"] == "native" else f"docker:{cfg['engine']['backend']}"
    ctx = s["context"] or int(resources.value_of(args, resources.CTX_FLAGS) or 8192)
    steps, card = resources.fit_steps(ctx, shape["moe"]), resources.gpu()["total"]
    memo, key = RUN / "fit-here.json", json.dumps([resources._memo_key(shape, args, engine), card])
    first = min(int((resources.read_memo(memo).get(key) or {}).get("step") or 0), len(steps) - 1)
    for i, step in enumerate(steps):
        last, c = i == len(steps) - 1, step["context"] or ctx
        plain = not step.get("half") and not step.get("gpu")
        if i < first or (plain and shape["moe"] and resources.guess_base(shape, args, c) > card * resources.MB):
            continue  # known not to fit, or more than the whole card
        try:
            if plain:
                fit = resources.fill(args, {**s, "context": step["context"] or s["context"]}, shape, stop=lambda: stop_engine(cfg, own=True),
                                     load=lambda a: load(a, ["finding what fits"]), free_mb=resources.gpu_free,
                                     memo=RUN / "gpu-fit.json", engine=engine, say=say, has=has)
            else:
                say("Loading with half of the model on the graphics card" if step.get("half") else "Loading without the graphics card")
                load(resources.fit_args(args, s, shape, step, has), ["finding what fits"])
                fit = {"on_gpu": 0, "of": len(shape["layers"]), "free_mb": resources.gpu_free(), "target_mb": resources.FITS_MB, "loads": 1}
        except resources.GaveUp:
            raise
        except (AiError, resources.ResourceError):
            if last:
                raise
            stop_engine(cfg, own=True)
            continue
        free = fit.get("free_mb")
        if last or free is None or free >= resources.FITS_MB:
            resources.write_memo(memo, key, {"step": i})
            fit.pop("short", None), fit.pop("suggest_context", None)
            how = [f"chat memory is {c // 1024}k instead of {ctx // 1024}k" if c < ctx else "",
                   "half of the model is on the graphics card" if step.get("half") else "",
                   "the graphics card is too small for it, so it runs without" if step.get("gpu") else ""]
            how = [x for x in how if x]
            return (f"To fit this PC, {' and '.join(how)}" if how else fit.pop("note", None)), fit
        say(f"It doesn't fit on the graphics card with {c // 1024}k of chat memory; trying less")
        stop_engine(cfg, own=True)
    raise AiError("the model couldn't be loaded on this PC")


def load_engine(cfg: dict, prof_name: str, prof: dict, plan: dict, quiet: bool, say) -> None:
    """Start the engine with the plan's settings and wait until it is ready. Nothing may be loaded."""
    runtime, s, shape, t0 = cfg["engine"]["runtime"], plan["res"]["settings"], plan["shape"], time.time()
    stopped = read_state().get("engine_stopped")

    def load(args: list[str], request: list[str]) -> None:
        if read_state().get("engine_stopped") != stopped:  # between two tries
            raise resources.GaveUp("the engine was stopped while it was loading")
        started = start_engine(cfg, args)
        eng = {**started, "args": args, "request": request, "model": prof["model"], "since": time.time(),
               "resources": {k: plan["res"][k] for k in ("name", "label")},
               "layers": len(shape["layers"]) if shape else None, "moe": bool(shape and shape["moe"])}
        update_state(engine={**eng, **resources.soften(eng, s)}, profile=prof_name)
        try:
            wait_healthy(cfg, quiet=quiet)
        except AiError:
            if not read_state().get("engine"):  # someone stopped it: don't try again with fewer layers
                raise resources.GaveUp("the engine was stopped while it was loading") from None
            raise
        soften_engine(s, again=True)  # once more now that it is ready

    def tight() -> str | None:
        """A big chat memory in normal memory can leave too little for everything else."""
        free = ram_info()[1] if s and s.get("memory") == "ram" else None
        return (f"only {free:.1f} GB of normal memory is free with this chat memory, so the whole PC may get slow; a smaller one helps"
                if free is not None and free < resources.LOW_RAM_GB else None)

    if s and plan["res"]["name"] == "fit" and shape and resources.gpu():
        note, fit = fit_here(cfg, plan, load, say)
        update_engine(request=plan["request"], fit=fit, load_seconds=round(time.time() - t0, 1), note=note)
        return
    if s and s["gpu"] == "fill" and shape and resources.gpu():
        engine = str(server_binary(cfg)) if runtime == "native" else f"docker:{cfg['engine']['backend']}"
        fit = resources.fill(plan["args"], s, shape, load=lambda a: load(a, ["finding what fits"]),
                             stop=lambda: stop_engine(cfg, own=True), free_mb=resources.gpu_free, memo=RUN / "gpu-fit.json",
                             engine=engine, say=say, has=plan["has"])
        note = fit.pop("note", None) or tight()
        update_engine(request=plan["request"], fit=fit, load_seconds=round(time.time() - t0, 1), note=note)
        return
    load(resources.merge(plan["args"], s, shape, has=plan["has"]), plan["request"])
    note = "how much fits couldn't be worked out here, so the graphics card is used as the model is set up"
    update_engine(load_seconds=round(time.time() - t0, 1), note=note if s and s["gpu"] == "fill" else tight())


def ensure_engine(cfg: dict, prof_name: str, quiet: bool = False, say=lambda text: None) -> dict:
    """Start the engine for a profile; restart only if model, LoRA or resource settings changed. Returns state.
    `say(text)` hears what a longer load is doing. A model whose safety check found something is never loaded."""
    import models_lib
    import models_safety
    prof_name, prof = profile(cfg, prof_name)
    runtime = cfg["engine"]["runtime"]
    plan = engine_plan(cfg, prof)
    eng = read_state().get("engine") or {}
    same = eng.get("request", eng.get("args")) == plan["request"] and eng.get("runtime") == runtime
    if same and healthy(cfg):
        update_engine(**resources.soften(eng, plan["res"]["settings"]),
                      resources={k: plan["res"][k] for k in ("name", "label")})
        return update_state(profile=prof_name)
    problem = models_safety.refusal(dir_of(cfg, "data_dir", "server"), prof["model"],
                                    models_lib.own_files(sys.modules[__name__], cfg, cfg["models"][prof["model"]]))
    if problem:
        raise AiError(problem)
    if eng:
        if not quiet:
            print("Engine settings changed: reloading …" if not same else "Engine not responding: restarting …")
        stop_engine(cfg, own=True)
    elif healthy(cfg):
        raise AiError(f"something else is using port {cfg['engine']['engine_port']}. "
                      "Change engine.engine_port in config.toml")
    try:
        load_engine(cfg, prof_name, prof, plan, quiet, say if quiet else print)
    except resources.GaveUp as e:
        raise EngineStopped(str(e)) from None
    except resources.ResourceError as e:
        raise AiError(str(e)) from None
    return read_state()


# --------------------------------------------------------------------------- gateway process

def check_server_auth(cfg: dict) -> None:
    if auth_mode(cfg) == "off" and not is_loopback(str(cfg["server"]["host"])):
        raise AiError("server.auth = \"off\" only works on this computer (host = \"127.0.0.1\"); "
                      "use \"accounts\" to share it with other devices")
    if token_required(cfg) and not access_token():
        raise AiError("this server is reachable from other devices, so it needs a password: put a long random "
                      "AI_TOKEN=... in .env (see .env.example), or set server.host back to \"127.0.0.1\"")


def ensure_gateway(cfg: dict) -> None:
    gw = read_state().get("gateway") or {}
    if gw.get("pid") and pid_alive(gw["pid"]) and gateway_up(cfg):
        return
    if gateway_up(cfg):
        raise AiError(f"something else is using port {cfg['server']['port']}. Change server.port in config.toml")
    check_server_auth(cfg)
    RUN.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "LOCAL_AI_CONFIG": cfg["_path"], "LOCAL_AI_RUN": str(RUN), "LOCAL_AI_ENV": str(ENV_FILE)}
    with open(RUN / "gateway.log", "ab") as log:
        p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "serve"], stdout=log,
                             stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env, **detach_kwargs())
    update_state(gateway={"pid": p.pid, "url": local_url(cfg)})
    for _ in range(100):
        if gateway_up(cfg):
            return
        if not pid_alive(p.pid):
            break
        time.sleep(0.1)
    raise AiError(f"the gateway didn't start. See {RUN / 'gateway.log'}")


def stop_gateway() -> None:
    gw = read_state().get("gateway") or {}
    kill_pid(gw.get("pid"))
    update_state(gateway=None)


def cmd_serve(cfg: dict) -> None:
    check_server_auth(cfg)
    sys.path.insert(0, str(ROOT))
    import gateway
    gateway.serve(sys.modules[__name__], cfg)


# --------------------------------------------------------------------------- front-ends

def stop_frontend() -> None:
    fe = read_state().get("frontend") or {}
    if fe.get("pid") and fe["pid"] != os.getpid():
        print(f"Closing the running '{fe.get('mode')}' front-end …")
        kill_pid(fe["pid"])
    update_state(frontend=None)


def find_browser() -> str | None:
    candidates = []
    if IS_WIN:
        for base in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", ""),
                     os.environ.get("LOCALAPPDATA", "")):
            candidates += [Path(base) / "Microsoft/Edge/Application/msedge.exe",
                           Path(base) / "Google/Chrome/Application/chrome.exe"]
        return next((str(c) for c in candidates if c.exists()), None)
    if sys.platform == "darwin":
        mac = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
               "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
        return next((c for c in mac if Path(c).exists()), None)
    return next((shutil.which(b) for b in ("chromium", "chromium-browser", "google-chrome", "microsoft-edge")
                 if shutil.which(b)), None)


def api(cfg: dict, path: str, body=None, method: str | None = None, timeout: float = 30):
    """Call the gateway (local or remote) with the access token."""
    try:
        return http_json(gateway_url(cfg) + path, body, timeout=timeout, headers=auth_headers(cfg), method=method)
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise AiError("the server wants a password: set AI_TOKEN in .env to the server's token") from e
        try:
            msg = json.loads(e.read()).get("error", {}).get("message", "")
        except Exception:
            msg = ""
        raise AiError(f"server said {e.code} for {path}{': ' + msg if msg else ''}") from e
    except urllib.error.URLError as e:
        raise AiError(f"can't reach the server at {gateway_url(cfg)}: {e.reason}") from e


def is_unauthorized(e: Exception) -> bool:
    """Did the server answer 401 (nobody signed in)?"""
    c = e.__cause__
    return isinstance(c, urllib.error.HTTPError) and c.code == 401


def switch_profile_remote(cfg: dict, name: str, quiet: bool = False) -> None:
    """Ask the gateway to switch profile and wait until the engine is ready again."""
    api(cfg, "/api/profile", {"name": name})
    t0 = time.time()
    while time.time() - t0 < 900:
        st = api(cfg, "/api/status")["engine"]
        if st.get("state") == "ready" and st.get("profile") == name:
            return
        if st.get("state") == "error":
            raise AiError(f"switching failed: {st.get('error', 'see the server log')}")
        if not quiet:
            print(".", end="", flush=True)
        time.sleep(1)
    raise AiError("the server took too long to load the model")


def cmd_start(cfg: dict, mode: str, prof_name: str | None, no_load: bool = False) -> None:
    url = local_url(cfg)
    stop_frontend()
    if is_remote(cfg):
        if mode in ("web", "app"):
            ensure_gateway(cfg)  # the app opens here; this gateway relays to the other computer
        else:
            url = gateway_url(cfg)
            api(cfg, "/api/status", timeout=8)  # reachable, password right
        if prof_name:
            print(f"Switching the server to profile {prof_name}", end="", flush=True)
            switch_profile_remote(cfg, prof_name)
            print(" ready")
    elif mode in ("web", "app"):
        # open the window at once; the app shows the model loading
        prof_name, _ = profile(cfg, prof_name or read_state().get("profile"))
        ensure_gateway(cfg)
        st = api(cfg, "/api/status").get("engine") or {}
        if not (st.get("state") == "ready" and st.get("profile") == prof_name):
            try:
                api(cfg, "/api/server", {"action": "load", "profile": prof_name})
            except AiError as e:
                # A new install has no owner account yet (or this PC isn't trusted), so the server won't
                # load a model for us. Open the window anyway: it asks to make the account or sign in,
                # and the model loads with the first message.
                if not is_unauthorized(e):
                    raise
                print("Sign in (or make the owner's account) in the window; the model loads after that.")
    elif no_load and mode == "api":
        ensure_gateway(cfg)  # the server only (after an update when no model was loaded)
    else:
        prof_name, _ = profile(cfg, prof_name or read_state().get("profile"))
        ensure_engine(cfg, prof_name)
        ensure_gateway(cfg)
    if mode == "api":
        print(f"Server ready: {url} (web app, OpenAI-compatible API at {url}/v1). Stop with: ai stop")
    elif mode == "web":
        print(f"Web app: {url}")
        webbrowser.open(url)
        update_state(frontend={"mode": "web", "pid": None})
    elif mode == "app":
        browser = find_browser()
        if not browser:
            raise AiError("no Edge/Chrome/Chromium found for app mode; use `ai start web` instead")
        p = subprocess.Popen([browser, f"--app={url}", f"--user-data-dir={RUN / 'app-profile'}",
                              "--window-size=1200,860"], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, **detach_kwargs())
        update_state(frontend={"mode": "app", "pid": p.pid})
        print(f"App window opened ({url}). Close it or start another mode to switch.")
    elif mode == "cli":
        update_state(frontend={"mode": "cli", "pid": os.getpid()})
        try:
            chat_loop(cfg)
        finally:
            if (read_state().get("frontend") or {}).get("pid") == os.getpid():
                update_state(frontend=None)


def cmd_stop(cfg: dict) -> None:
    stop_frontend()
    stop_gateway()
    stop_engine(cfg)
    print("Stopped. Memory is free again." if not is_remote(cfg) else
          "Stopped here. The AI on the other computer keeps running.")


def cmd_unload(cfg: dict) -> None:
    """Free the model's memory but keep the app reachable (it loads the model again when needed)."""
    if is_remote(cfg) or gateway_up(cfg):
        http_json(gateway_url(cfg) + "/api/server", {"action": "unload"}, headers=auth_headers(cfg))
    else:
        stop_engine(cfg)
    print("Model unloaded: its memory is free. The app stays reachable and loads it again when you send a message.")


def ico_from_png(png: bytes, size: int) -> bytes:
    """A Windows .ico that wraps one PNG image (supported since Windows Vista)."""
    import struct
    head = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(png), 6 + 16)
    return head + entry + png


def shortcut_targets() -> tuple[str, str]:
    exe = Path(sys.executable)
    gui = exe.with_name("pythonw.exe") if IS_WIN else exe
    return str(gui if gui.exists() else exe), str(Path(__file__).resolve())


def cmd_shortcuts(cfg: dict) -> list[Path]:
    """Desktop shortcuts: "YSSLabs" (start the app) and "Stop YSSLabs"."""
    name = cfg["server"].get("name", "YSSLabs")
    py, script = shortcut_targets()
    made: list[Path] = []
    # The ids stay as they were, so a Linux update replaces its old icons instead of adding new ones.
    pairs = [(name, "--gui start app", "yssvirus-assistant"), (f"Stop {name}", "--gui stop", "yssvirus-assistant-stop")]
    if IS_WIN:
        RUN.mkdir(parents=True, exist_ok=True)
        ico = RUN / "app.ico"
        ico.write_bytes(ico_from_png((ROOT / "web" / "icons" / "icon-192.png").read_bytes(), 192))
        q = lambda v: str(v).replace("'", "''")  # noqa: E731  PowerShell single-quote escaping
        ps = ["$s = New-Object -ComObject WScript.Shell"]
        # on the desktop and in the Start menu (so it can be pinned to the taskbar)
        for folder in ("Desktop", "Programs"):
            ps.append(f"$d = [Environment]::GetFolderPath('{folder}')")
            for label, args, _ in pairs:
                ps += [f"$l = $s.CreateShortcut((Join-Path $d '{q(label)}.lnk'))", f"$l.TargetPath = '{q(py)}'",
                       f"$l.Arguments = '\"{q(script)}\" {args}'", f"$l.WorkingDirectory = '{q(ROOT)}'",
                       f"$l.IconLocation = '{q(ico)}'", "$l.Save()",
                       "Write-Output (Join-Path $d '" + q(label) + ".lnk')"]
            if name != OLD_NAME:   # the icons from before the app got its new name, when they are this app's
                for label in (OLD_NAME, f"Stop {OLD_NAME}"):
                    ps += [f"$o = Join-Path $d '{q(label)}.lnk'",
                           "if ((Test-Path $o) -and $s.CreateShortcut($o).Arguments -like '*aictl.py*') { Remove-Item $o }"]
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", "; ".join(ps)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise AiError(f"couldn't create the shortcuts: {r.stderr.strip() or r.stdout.strip()}")
        made = [Path(x.strip()) for x in r.stdout.splitlines() if x.strip()]
    elif sys.platform.startswith("linux"):
        icon = ROOT / "web" / "icons" / "icon-192.png"
        apps = Path.home() / ".local" / "share" / "applications"
        apps.mkdir(parents=True, exist_ok=True)
        desk = Path.home() / "Desktop"
        for label, args, slug in pairs:
            text = (f"[Desktop Entry]\nType=Application\nName={label}\nExec=\"{py}\" \"{script}\" {args}\n"
                    f"Path={ROOT}\nIcon={icon}\nTerminal=false\nCategories=Utility;\n")
            for folder in (apps, desk if desk.is_dir() else None):
                if folder:
                    f = folder / f"{slug}.desktop"
                    f.write_text(text, encoding="utf-8")
                    f.chmod(0o755)
                    made.append(f)
    else:
        raise AiError("shortcuts are made for Windows and Linux; on this system use `ai start app` and `ai stop`")
    for f in made:
        print(f"Created {f}")
    return made


# --------------------------------------------------------------------------- setup: connect, engine, installer

GITHUB_API = os.environ.get("LOCAL_AI_GITHUB_API", "https://api.github.com")
LLAMA_REPO = "ggml-org/llama.cpp"


def parse_server_link(text: str) -> tuple[str, str]:
    """A server address as people paste it → (base URL, password or "").

    Takes the sign-in link (`http://192.168.1.20:8080/#token=…`, from the QR code or `ai share link`),
    a plain address (`192.168.1.20`, `192.168.1.20:8080`, `http://pc.lan:8080/`) or `local`.
    """
    text = text.strip().strip('"').strip("'")
    if text.lower() in ("", "local"):
        return "local", ""
    tok = ""
    if "#" in text:
        text, frag = text.split("#", 1)
        m = re.search(r"(?:^|&)token=([^&]+)", frag)
        tok = urllib.parse.unquote(m.group(1)) if m else ""
    if "://" not in text:
        text = "http://" + text
    u = urllib.parse.urlsplit(text)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise AiError(f"that doesn't look like an address: {text!r}. It looks like http://192.168.1.20:8080")
    host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
    return f"{u.scheme}://{host}:{u.port or 8080}", tok


def servers_file(cfg: dict) -> Path:
    """Other computers this one has used, with their passwords (git-ignored, private)."""
    return dir_of(cfg, "data_dir", "server") / "servers.json"


def saved_servers(cfg: dict) -> list[dict]:
    try:
        data = json.loads(servers_file(cfg).read_text(encoding="utf-8"))
        return [x for x in data.get("servers", []) if isinstance(x, dict) and x.get("url")]
    except (OSError, ValueError, AttributeError):
        return []


def write_servers(cfg: dict, servers: list[dict]) -> None:
    f = servers_file(cfg)
    f.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(f, json.dumps({"servers": servers}, indent=2), private=True)


def remote_token(cfg: dict) -> str:
    url = str(cfg["client"]["server"]).rstrip("/")
    hit = next((x for x in saved_servers(cfg) if x["url"] == url), None)
    return (hit or {}).get("token") or access_token()  # older setups kept it in AI_TOKEN


def unreachable(url: str, e: BaseException) -> AiError:
    """Why another PC's assistant can't be reached, in words a person can act on."""
    why = getattr(e, "reason", e)
    if url.startswith("https://") and isinstance(why, ssl.SSLError) and not certs.is_cert_error(e):
        plain = "http://" + url[len("https://"):]
        return AiError(f"{url} doesn't speak https: the assistant shares over plain http. Use {plain} "
                       "(or the sign-in link that PC shows), unless you put an https proxy in front of it.")
    if isinstance(why, str) and "certificate" in why:  # certs.py already explained it
        return AiError(f"can't reach {url}: {why}")
    return AiError(f"can't reach {url} ({why}). Is the assistant running there with sharing on "
                   "(Settings → Server → Phone & other devices)? On another network the address has to be one "
                   "this PC can reach (the same Wi-Fi, a VPN, or a forwarded port).")


def check_server(url: str, tok: str) -> None:
    """Make sure `url` is the assistant and accepts this password (raises AiError if not)."""
    try:
        http_json(url + "/api/server", timeout=8, headers={"Authorization": f"Bearer {tok}"} if tok else {})
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise AiError("that PC didn't accept the sign-in. Sign in again with its username and password "
                          "(or paste a sign-in link from that PC)") from e
        raise AiError(f"the server at {url} answered {e.code}; is it the assistant?") from e
    except (urllib.error.URLError, OSError) as e:
        raise unreachable(url, e) from e


def sign_in_remote(url: str, username: str = "", password: str = "", ticket: str = "", code: str = "",
                   label: str = "") -> dict:
    """Sign in to another PC's assistant with a username and password (then the two-step code, if it asks)
    and get a sign-in token for this PC to keep, so nobody has to copy tokens around.
    Returns {"token": ...} or {"mfa": True, "ticket": ...} (call again with ticket + code)."""
    body = {"ticket": ticket, "code": code} if ticket else {"username": username, "password": password}
    body.update(want_token=True, label=(label or f"{platform.node()} (this app)")[:60])
    try:
        out = http_json(url + "/api/login", body, timeout=15)
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read() or b"{}").get("error") or {}
        except ValueError:
            err = {}
        if e.code == 429:
            raise AiError("too many wrong tries on that PC; wait a minute") from e
        if err.get("code") == "bad_request":
            raise AiError("that PC still uses a single password: paste its sign-in link instead") from e
        raise AiError({"wrong_code": "that code isn't right", "ticket_expired": "that took too long; sign in again"}
                      .get(err.get("code"), "wrong username or password for that PC")) from e
    except (urllib.error.URLError, OSError) as e:
        raise unreachable(url, e) from e
    if out.get("mfa"):
        return {"mfa": True, "ticket": out["ticket"]}
    if not out.get("token"):
        raise AiError("that PC didn't hand out a sign-in token (is it updated?). Paste its sign-in link instead")
    return {"token": out["token"]}


def ask_sign_in(url: str) -> str:
    """Terminal: ask for the other PC's username, password (and code) and return a sign-in token."""
    import getpass
    print(f"Sign in to the assistant on {url}")
    res = sign_in_remote(url, input("Username: ").strip(), getpass.getpass("Password: "))
    if res.get("mfa"):
        res = sign_in_remote(url, ticket=res["ticket"], code=input("6-digit code from your authenticator app: "))
    return res["token"]


def connect(cfg: dict, link: str, token: str | None = None, name: str | None = None, check: bool = True) -> dict:
    """Choose which computer runs the AI: `local`, or another one (its sign-in link or address).

    The other computer is remembered with its password, so switching back later needs nothing typed.
    Returns the new config.
    """
    url, tok = parse_server_link(link)
    if url == "local":
        set_config_value(cfg["_path"], "client", "server", "local")
        return load_config(cfg["_path"])
    servers = saved_servers(cfg)
    old = next((x for x in servers if x["url"] == url), {})
    tok = token or tok or old.get("token", "")
    if check:
        check_server(url, tok)
    entry = {"url": url, "name": (name or "").strip()[:60] or old.get("name") or urllib.parse.urlsplit(url).hostname,
             "token": tok}
    write_servers(cfg, [entry] + [x for x in servers if x["url"] != url])
    if is_sharing(cfg):  # a PC that uses another one's AI doesn't share its own
        set_config_value(cfg["_path"], "server", "host", "127.0.0.1")
    set_config_value(cfg["_path"], "client", "server", url)
    return load_config(cfg["_path"])


def probe_server(url: str, timeout: float) -> dict | None:
    """Is the assistant at `url`? Its unauthenticated /api/status says so (and its PC's name)."""
    try:
        with urllib.request.urlopen(url + "/api/status", timeout=timeout) as r:
            if not (r.headers.get("Server") or "").startswith("YSSVirusAssistant"):
                return None
            st = json.loads(r.read() or b"{}")
    except (OSError, ValueError):  # HTTPError included: e.g. a PC relaying to a PC that's off
        return None
    if not isinstance(st, dict) or "version" not in st or st.get("relay"):
        return None  # a PC that itself uses another PC's AI: list the one that runs it instead
    return {"url": url, "name": st.get("host") or urllib.parse.urlsplit(url).hostname,
            "password": bool((st.get("auth") or {}).get("required"))}


def discover(cfg: dict, ports: list[int] | None = None, timeout: float = 0.8) -> list[dict]:
    """PCs on the home network that share the assistant: every address in this PC's /24, on the usual port.

    Only answers from the assistant count (its Server header and /api/status). This PC itself is left out.
    """
    from concurrent.futures import ThreadPoolExecutor
    own = lan_ips()
    ports = sorted(set(ports or [int(cfg["server"]["port"]), 8080]))
    me = {(ip, int(cfg["server"]["port"])) for ip in own}
    urls = []
    for ip in own:
        net = ipaddress.ip_network(f"{ip}/24", strict=False)
        for host in net.hosts():
            for port in ports:
                if (str(host), port) not in me:
                    urls.append(f"http://{host}:{port}")
    with ThreadPoolExecutor(max_workers=128) as pool:
        found = [x for x in pool.map(lambda u: probe_server(u, timeout), urls) if x]
    seen, out = set(), []
    for x in found:
        if x["url"] not in seen:
            seen.add(x["url"])
            out.append(x)
    return sorted(out, key=lambda x: ipaddress.ip_address(urllib.parse.urlsplit(x["url"]).hostname).packed)


def cmd_find(cfg: dict) -> None:
    print("Looking for the assistant on your network …")
    found = discover(cfg)
    if not found:
        print("None found. On the PC that runs the AI, turn on Settings → Server → Phone & other devices "
              "(or `ai share on`), and check both PCs are on the same network.")
        return
    for x in found:
        print(f"  {x['name']:24} {x['url']}" + ("  (needs its password)" if x["password"] else ""))
    print("Use one with: ai connect <address>   (or in the app: Settings → Server → AI runs on)")


def forget_server(cfg: dict, url: str) -> None:
    url = url.rstrip("/")
    if is_remote(cfg) and gateway_url(cfg) == url:
        raise AiError("that PC is the one in use; choose another first")
    write_servers(cfg, [x for x in saved_servers(cfg) if x["url"] != url])


def server_choices(cfg: dict) -> dict:
    """For the app's "AI runs on" dropdown (no passwords)."""
    return {"current": gateway_url(cfg) if is_remote(cfg) else "local",
            "servers": [{"url": x["url"], "name": x.get("name") or x["url"]} for x in saved_servers(cfg)]}


def cmd_connect(cfg: dict, link: str) -> dict:
    """`ai connect LINK|local`: same as the app's Settings → Server → "AI runs on"."""
    running = gateway_running()
    url, tok = parse_server_link(link)
    known = next((x for x in saved_servers(cfg) if x["url"] == url), None)
    if url != "local" and not tok and not known and (probe_server(url, 5) or {}).get("password"):
        tok = ask_sign_in(url)  # an address without a link: sign in with that PC's username and password
    new = connect(cfg, link, token=tok or None)
    if running:  # the open app follows
        stop_gateway()
        ensure_gateway(new)
    if is_remote(new):
        stop_engine(cfg)  # free this computer's memory
        print(f"Connected: the AI on {gateway_url(new)} answers from now on.")
    else:
        print("This computer runs the AI itself again.")
    return new


# The llama.cpp build this app is tested with (Qwen4 needs b13132+). Setup downloads it first and checks it
# against these SHA-256s; only when GitHub no longer has it does it take the newest numbered build (checked
# against the SHA-256 GitHub publishes for each file).
ENGINE_PIN = "b13132"
ENGINE_SHA256 = {
    ("b13132", "llama-b13132-bin-win-cuda-12.4-x64.zip"): "5f65acd7c7f9c00be902b79d7fc40d405203c2bd3447672f331f5b237d99aeb9",
    ("b13132", "cudart-llama-bin-win-cuda-12.4-x64.zip"): "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6",
}


VCREDIST_URL = "https://aka.ms/vs/17/release/vc_redist.x64.exe"
VCREDIST_DLLS = ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll")


def missing_vc_runtime() -> list[str]:
    """llama.cpp's Windows builds need Microsoft's Visual C++ runtime; a fresh Windows may not have it
    (then Windows shows "vcruntime140.dll was not found" and the engine never starts)."""
    if not IS_WIN:
        return []
    sysdir = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    return [d for d in VCREDIST_DLLS if not (sysdir / d).exists()]


def check_vc_runtime() -> None:
    gone = missing_vc_runtime()
    if gone:
        raise AiError(f"this PC is missing Microsoft's Visual C++ runtime ({', '.join(gone)}), which the engine needs. "
                      f"Install it from Microsoft: {VCREDIST_URL} (asks for administrator rights once), then load the model again")


def engine_asset_patterns(backend: str) -> list[str]:
    """Release file names (regexes) for a llama.cpp build that runs here. Several = all needed."""
    if IS_WIN:
        if backend == "cuda":
            # GTX 10-series (Pascal) needs CUDA 12.x: CUDA 13 builds dropped it
            return [r"^llama-.*-bin-win-cuda-12\.\d+-x64\.zip$", r"^cudart-.*-win-cuda-12\.\d+-x64\.zip$"]
        return [r"^llama-.*-bin-win-(cpu|avx2)-x64\.zip$"]
    if sys.platform.startswith("linux") and platform.machine() in ("x86_64", "AMD64"):
        return [r"^llama-.*-bin-ubuntu-x64\.(zip|tar\.gz)$"]
    raise AiError("there's no ready-made engine for this system; use runtime = \"docker\" "
                  "or build llama.cpp and set engine.server_binary")


def safe_extract(archive: Path, dest: Path) -> None:
    import tarfile
    import zipfile
    dest = dest.resolve()
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as z:
            for n in z.namelist():
                if not (dest / n).resolve().is_relative_to(dest):
                    raise AiError(f"refusing to unpack {archive.name}: it has an unsafe path ({n})")
            z.extractall(dest)
    else:
        with tarfile.open(archive) as t:
            for m in t.getmembers():
                target = dest / m.name
                inside = target.resolve().is_relative_to(dest)
                if m.issym():
                    inside = inside and (target.parent / m.linkname).resolve().is_relative_to(dest)
                elif m.islnk():
                    inside = inside and (dest / m.linkname).resolve().is_relative_to(dest)
                if not inside or not (m.isfile() or m.isdir() or m.issym() or m.islnk()):
                    raise AiError(f"refusing to unpack {archive.name}: it has an unsafe entry ({m.name})")
            t.extractall(dest)


def cmd_engine_install(cfg: dict, on_progress=None) -> dict:
    """Download a ready-made llama.cpp for this computer and switch to runtime = "native"."""
    backend = cfg["engine"]["backend"] if gpu_name() else "cpu"
    if not IS_WIN:
        backend = "cpu"  # llama.cpp's Linux release zips are CPU builds; use Docker for CUDA on Linux
    pats = engine_asset_patterns(backend)
    hdr = {"Accept": "application/vnd.github+json", "User-Agent": "local-ai"}
    releases = []
    try:
        try:  # the build this app was tested with first, then the newest numbered builds
            releases.append(http_json(f"{GITHUB_API}/repos/{LLAMA_REPO}/releases/tags/{ENGINE_PIN}", timeout=30, headers=hdr))
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
        newest = http_json(f"{GITHUB_API}/repos/{LLAMA_REPO}/releases?per_page=30", timeout=30, headers=hdr)
        releases += newest if isinstance(newest, list) else []
    except (urllib.error.URLError, OSError) as e:
        raise AiError(f"couldn't ask GitHub for the latest llama.cpp release ({e}). Check the internet "
                      "connection, or download it by hand (README: native setup)") from e
    # First release that has every file we need. Not just "releases/latest": that has pointed at a
    # release with no Windows CUDA zips (v1.1.1, Dec 2026) while the numbered b… builds still had them.
    # GitHub marks every numbered build (b13132 …) "prerelease": that is how llama.cpp publishes them.
    rel, picked = None, []
    for cand in releases:
        if not isinstance(cand, dict) or cand.get("draft"):
            continue
        if cand.get("prerelease") and not re.fullmatch(r"b\d+", cand.get("tag_name") or ""):
            continue
        assets = cand.get("assets", [])
        got = []
        for pat in pats:
            match = sorted((a for a in assets if re.match(pat, a["name"])), key=lambda a: a["name"], reverse=True)
            if not match:
                break
            got.append(match[0])
        else:
            rel, picked = cand, got
            break
    if rel is None:
        raise AiError(f"no recent llama.cpp release has files matching {', '.join(pats)}. "
                      "Download it by hand (README: native setup)")
    tag = re.sub(r"[^\w.-]", "_", rel.get("tag_name") or "latest")
    dest = HOME / "engine" / tag
    dest.mkdir(parents=True, exist_ok=True)
    # every file must be checkable (our pin, else GitHub's published digest): one that isn't is never downloaded or run
    wants = {a["name"]: ENGINE_SHA256.get((tag, a["name"])) or (a.get("digest") or "").removeprefix("sha256:").lower()
             for a in picked}
    unchecked = [n for n, w in wants.items() if not re.fullmatch(r"[0-9a-f]{64}", w or "")]
    if unchecked:
        raise AiError(f"llama.cpp {tag} has no published checksum for {', '.join(unchecked)}, so it can't be checked "
                      "and wasn't downloaded. Try again later, or download it by hand (README: native setup)")
    print(f"Downloading the engine: llama.cpp {tag} ({backend.upper()}) …")
    for a in picked:
        f = dest / a["name"]
        if not f.exists():
            download(a["browser_download_url"], f, a.get("size"), on_progress)
        want = wants[a["name"]]
        if sha256(f) != want:
            bad = _keep_bad(f)
            raise AiError(f"{a['name']} doesn't match its published checksum (kept as {bad.name}). Try again; "
                          "if it happens again, the download or this PC's memory is changing data")
        safe_extract(f, dest)
        f.unlink()
    exe = "llama-server.exe" if IS_WIN else "llama-server"
    found = sorted(dest.rglob(exe), key=lambda p: len(p.parts))
    if not found:
        raise AiError(f"the download didn't contain {exe}; see {dest}")
    binary = found[0]
    if not IS_WIN:
        binary.chmod(0o755)
    set_config_value(cfg["_path"], "engine", "runtime", "native")
    set_config_value(cfg["_path"], "engine", "server_binary", binary.as_posix())
    if backend == "cpu":
        set_config_value(cfg["_path"], "engine", "backend", "cpu")
    print(f"Engine ready: {binary}")
    if missing_vc_runtime():
        print(f"Before it can run: install Microsoft's Visual C++ runtime from {VCREDIST_URL}")
    return load_config(cfg["_path"])


_SIZES: dict[str, float] = {}  # model name -> GB on disk (asked from Hugging Face once per run)


def model_size_gb(cfg: dict, name: str) -> float | None:
    m = (cfg.get("models") or {}).get(name) or {}
    if m.get("local"):
        f = local_model_file(cfg, m)
        return round(f.stat().st_size / 1e9, 2) if f else None
    if name not in _SIZES:
        try:
            _SIZES[name] = round(sum(f.get("size") or 0 for f in source_files(cfg["models"][name])) / 1e9, 1)
        except (AiError, urllib.error.URLError, OSError, KeyError, ValueError):
            return None
    return _SIZES[name]


def ram_gb() -> float | None:
    """This PC's memory in GB, as file sizes are counted."""
    total, _ = ram_info()
    return total * 2**30 / 1e9 if total else None


def repoint(cfg: dict, old: str, new: str) -> dict:
    """Every profile that uses the model `old` uses `new` from now on (config.toml is backed up first). Returns the config."""
    path, data = Path(cfg["_path"]), dir_of(cfg, "data_dir", "server")
    if (cfg["models"][new].get("context") or 0) < pace.MIN_CONTEXT:
        config_edit.save(path, data, "models", new, {"context": pace.MIN_CONTEXT})
    for name, p in cfg["profiles"].items():
        if p.get("model") == old and not p.get("loras"):  # a fine-tune belongs to its own model
            config_edit.save(path, data, "profiles", name, {"model": new})
    return load_config(cfg["_path"])


def fit_by_default(cfg: dict) -> dict:
    """A PC that is set up now starts with "Fit this PC", unless somebody chose something."""
    sec = resources.section(cfg)
    if "active" in sec:
        return cfg
    config_edit.save_resources(Path(cfg["_path"]), dir_of(cfg, "data_dir", "server"), {**sec, "active": "fit"})
    return load_config(cfg["_path"])


def host_report(cfg: dict, sizes: bool = False) -> dict:
    """Can this PC run the AI, and what's missing? For Settings → Server → "Set up this PC".
    `sizes` asks Hugging Face for each model's download size (needs internet, a few seconds)."""
    ram, ram_free = ram_info()
    mdir = dir_of(cfg, "models_dir")
    probe = mdir if mdir.exists() else ROOT
    default = cfg["profiles"][cfg["engine"]["default_profile"]]["model"]
    models = []
    for name, m in cfg["models"].items():
        have = local_model_file(cfg, m) is not None and (not m.get("mmproj") or local_model_file(cfg, m, True) is not None)
        models.append({"name": name, "have": have, "note": m.get("note", ""), "repo": m.get("repo"), "quant": m.get("quant"), "source": source_label(m),
                       "profiles": [p for p, v in cfg["profiles"].items() if v.get("model") == name],
                       **({"size_gb": model_size_gb(cfg, name)} if sizes and not have else {})})
    engine = has_engine(cfg)
    have_default = next(x["have"] for x in models if x["name"] == default)
    return {"ram_gb": round(ram, 1) if ram else None, "ram_free_gb": round(ram_free, 1) if ram_free else None,
            "gpu": gpu_name(), "cores": os.cpu_count(), "disk_free_gb": round(shutil.disk_usage(probe).free / 1e9, 1),
            "models_dir": str(mdir), "engine": engine, "runtime": cfg["engine"]["runtime"],
            "docker_missing": cfg["engine"]["runtime"] == "docker" and not engine,
            "vc_runtime_missing": missing_vc_runtime(), "vc_runtime_url": VCREDIST_URL,
            "default_model": default, "suggested": pace.suggest(cfg["models"], ram_gb()) or default,
            "models": models, "ready": engine and have_default}


def has_engine(cfg: dict) -> bool:
    if cfg["engine"]["runtime"] == "docker":
        # On Windows Docker is there for sandboxes and the browser; the engine itself would have to be built
        # (10-20+ minutes, longer than a load waits) and Docker's VM gets only half the RAM. Setup puts the
        # ready-made engine in instead (cmd_engine_install switches to native), as `ai setup` does.
        return bool(shutil.which("docker")) and not IS_WIN
    try:
        server_binary(cfg)
        return True
    except AiError:
        return False


def ask(question: str, default: bool = True) -> bool:
    hint = "[Y/n]" if default else "[y/N]"
    while True:
        a = input(f"{question} {hint} ").strip().lower()
        if not a:
            return default
        if a in ("y", "yes", "n", "no"):
            return a.startswith("y")


def cmd_setup(cfg: dict, role: str | None = None, link: str | None = None, share: bool | None = None,
              pull: bool | None = None, start: bool | None = None) -> None:
    """The installer: the app and its icons, and (if wanted) the AI itself on this computer.

    Which computer runs the AI is chosen later in the app (Settings → Server → AI runs on).
    Asks only what wasn't given on the command line: `ai setup --server --no-start`,
    `ai setup --client LINK` and `ai setup --no-pull --no-start` run without questions.
    """
    name = cfg["server"].get("name", "YSSLabs")
    print(f"\n{BOLD}{name} setup{RESET}\n")
    if role == "client":
        cfg = cmd_connect(cfg, link or "")
    model = cfg["profiles"][cfg["engine"]["default_profile"]]["model"]
    have_model = local_model_file(cfg, cfg["models"][model]) is not None
    if role != "client" and not (have_model and has_engine(cfg)):
        if pull is None and role != "server":
            ram, _ = ram_info()
            print("The AI can run on this computer, or on another computer at home that you pick in the app "
                  "(Settings → Server → AI runs on). Running it here needs ~25 GB of disk"
                  + (f"; this computer has {ram:.0f} GB of RAM, and 32 GB or more is best." if ram else "."))
            pull = ask("Download the AI to run it on this computer?", default=bool(ram and ram >= 30))
        if pull or (pull is None and role == "server"):
            # on Windows the ready-made engine is simpler than Docker (no WSL memory limits) and often faster
            if not has_engine(cfg) or (IS_WIN and cfg["engine"]["runtime"] == "docker"):
                print("\nInstalling the engine (llama.cpp) …")
                cfg = cmd_engine_install(cfg)
            if not have_model:
                lighter = pace.suggest(cfg["models"], ram_gb())
                if lighter and lighter != model and pace.LADDER.index(lighter) > (pace.LADDER.index(model) if model in pace.LADDER else 99):
                    print(f"{model} is too big for this PC's memory, so it gets {lighter} instead.")
                    cfg, model = repoint(cfg, model, lighter), lighter
                cmd_pull(cfg, model)
                cfg = fit_by_default(cfg)
        else:
            print("Skipped. To use another computer's AI, open the app → Settings → Server → AI runs on.")
    if share is not None and not is_remote(cfg) and share != is_sharing(cfg):
        cfg, _ = set_sharing(cfg, share)
    print()
    try:
        cmd_shortcuts(cfg)
    except AiError as e:
        print(f"(no shortcuts: {e})")
    print(f"\n{BOLD}Done.{RESET} Double-click '{name}' on the desktop to open it, and 'Stop {name}' to stop it "
          "and free the memory. Which computer runs the AI: Settings → Server → AI runs on.")
    if start is None:
        start = ask("Open it now?")
    if start:
        cmd_start(cfg, "app" if find_browser() else "web", None)


def cmd_import(cfg: dict, folder: str) -> dict:
    """Bring over the settings, chats, logs and .env of an existing setup (e.g. the folder it ran from
    before it was installed). Copies, never moves: the old folder keeps working. Models and the engine
    stay where they are (no copy of tens of GB): the settings point at them."""
    src = Path(folder).expanduser().resolve()
    if not (src / "config.toml").exists():
        raise AiError(f"no config.toml in {src}: that isn't a YSSLabs folder")
    if src == HOME.resolve():
        raise AiError("that's this PC's own folder already")
    with open(src / "config.toml", "rb") as f:
        old = tomllib.load(f)
    HOME.mkdir(parents=True, exist_ok=True)
    if CONFIG.exists():  # keep the current settings, just in case
        shutil.copy2(CONFIG, CONFIG.with_name(f"config.toml.before-import-{time.strftime('%Y%m%d-%H%M%S')}"))
    shutil.copy2(src / "config.toml", CONFIG)
    eng, srv = old.get("engine", {}), old.get("server", {})
    absolute = lambda v: str(Path(v) if Path(v).is_absolute() else src / v).replace("\\", "/")  # noqa: E731
    for key in ("models_dir", "adapters_dir"):
        set_config_value(CONFIG, "engine", key, absolute(eng.get(key) or key.split("_")[0]))
    if eng.get("server_binary"):
        set_config_value(CONFIG, "engine", "server_binary", absolute(eng["server_binary"]))
    data_old = Path(absolute(srv.get("data_dir") or "data"))
    data_new = dir_of(load_config(CONFIG), "data_dir", "server")
    copied = 0
    if data_old.is_dir() and data_old.resolve() != data_new.resolve():
        for p in data_old.rglob("*"):
            dst = data_new / p.relative_to(data_old)
            if p.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
            elif not dst.exists():  # never overwrite what's already here
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dst)
                copied += 1
    if (src / ".env").exists() and not ENV_FILE.exists():
        shutil.copy2(src / ".env", ENV_FILE)
        if not IS_WIN:
            os.chmod(ENV_FILE, 0o600)
    print(f"Imported from {src}: settings, {copied} files of chats/logs/accounts" +
          (", .env" if ENV_FILE.exists() else "") + ". Models and the engine are used from where they are.")
    return load_config(CONFIG)


def report_gui_error(msg: str) -> None:
    """Started from a desktop icon there is no console: show the error in a window instead."""
    try:
        RUN.mkdir(parents=True, exist_ok=True)
        with open(RUN / "launcher.log", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass
    title = "YSSLabs"
    try:
        if IS_WIN:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, msg, title, 0x10)
        elif shutil.which("notify-send"):
            subprocess.run(["notify-send", "-u", "critical", title, msg], timeout=10)
    except Exception:
        pass


def cmd_status(cfg: dict) -> None:
    url = gateway_url(cfg)
    fe = read_state().get("frontend")
    alive = fe and (fe.get("pid") is None or pid_alive(fe.get("pid")))
    try:
        st = api(cfg, "/api/status", timeout=5)
        eng = st["engine"]
        print(f"server:    {url} (gateway up{', remote' if is_remote(cfg) else ''})")
        print(f"engine:    {eng['state']}" + (f" · profile {eng.get('profile')} · model {eng.get('model')}"
                                              f" · context {eng.get('n_ctx')}" if eng["state"] == "ready" else ""))
    except AiError as e:
        print(f"server:    {url} (not reachable: {e})")
        if not is_remote(cfg):
            print(f"engine:    {'running' if healthy(cfg) else 'stopped'}")
    print(f"front-end: {fe['mode'] if alive else 'none'}")
    if not is_remote(cfg):
        if is_sharing(cfg):
            urls = share_urls(cfg)
            print(f"sharing:   on your network: {urls[0] if urls else '(no network address found)'}"
                  "  (ai share qr shows the phone QR code)")
        else:
            print("sharing:   only this PC (ai share on to use it from your phone)")


# --------------------------------------------------------------------------- CLI chat

DIM, RESET, BOLD = "\033[2m", "\033[0m", "\033[1m"

HELP = """commands:
  /profile [name]     show or switch profile (switching model reloads the engine)
  /lora [id scale]    show loaded LoRA adapters, or set one's strength (0.0-1.0) live
  /system [text]      show or replace the system prompt
  /think              show/hide the model's reasoning
  /reset              forget the conversation
  /exit               quit (the server keeps running; `ai stop` frees the RAM)"""


def stream_chat(cfg: dict, messages: list[dict], prof: dict, show_think: bool):
    """Yield (kind, text) pieces from the gateway's OpenAI-compatible streaming endpoint."""
    body = {"model": prof["model"], "messages": messages, "stream": True,
            "temperature": prof.get("temperature", 0.7), "top_p": prof.get("top_p", 0.9)}
    req = urllib.request.Request(gateway_url(cfg) + "/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **auth_headers(cfg)})
    with urllib.request.urlopen(req, timeout=600) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                return
            chunk = json.loads(data)
            if not chunk.get("choices"):
                continue
            delta = chunk["choices"][0].get("delta", {})
            if delta.get("reasoning_content") and show_think:
                yield "think", delta["reasoning_content"]
            if delta.get("content"):
                yield "text", delta["content"]


def chat_loop(cfg: dict) -> None:
    if IS_WIN:
        os.system("")  # turn on ANSI colours in the Windows console
    st = api(cfg, "/api/status")
    profs = api(cfg, "/api/profiles")["profiles"]
    prof_name = st["engine"].get("profile") or cfg["engine"]["default_profile"]
    prof = profs.get(prof_name) or next(iter(profs.values()))
    messages = [{"role": "system", "content": prof.get("system", "")}]
    show_think = False
    print(f"{BOLD}{st.get('name', 'local-ai')}{RESET} · profile {prof_name} · model {prof['model']} · /help")
    while True:
        try:
            user = input(f"\n{BOLD}you>{RESET} ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not user:
            continue
        if user.startswith("/"):
            cmd, _, rest = user[1:].partition(" ")
            rest = rest.strip()
            if cmd in ("exit", "quit", "q"):
                return
            try:
                if cmd == "help":
                    print(HELP)
                elif cmd == "reset":
                    messages = messages[:1]
                    print("(conversation cleared)")
                elif cmd == "think":
                    show_think = not show_think
                    print(f"(reasoning {'shown' if show_think else 'hidden'})")
                elif cmd == "system":
                    if rest:
                        messages[0]["content"] = rest
                    print(f"system: {messages[0]['content']}")
                elif cmd == "profile":
                    if not rest:
                        print(f"current: {prof_name}. available: {', '.join(profs)}")
                        continue
                    if rest not in profs:
                        print(f"error: unknown profile '{rest}'")
                        continue
                    print(f"(loading {rest}", end="", flush=True)
                    switch_profile_remote(cfg, rest)
                    prof_name, prof = rest, profs[rest]
                    messages = [{"role": "system", "content": prof.get("system", "")}]
                    print(f") profile {prof_name}, model {prof['model']}; conversation cleared")
                elif cmd == "lora":
                    if rest:
                        lid, scale = rest.split()
                        api(cfg, "/api/lora", [{"id": int(lid), "scale": float(scale)}])
                    for a in api(cfg, "/lora-adapters"):
                        print(f"  [{a['id']}] {Path(a['path']).name}  scale {a['scale']}")
                else:
                    print(f"unknown command /{cmd}. /help lists them")
            except (AiError, ValueError) as e:
                print(f"error: {e}")
            continue
        messages.append({"role": "user", "content": user})
        print(f"{BOLD}ai>{RESET} ", end="", flush=True)
        reply, last = [], None
        try:
            for kind, text in stream_chat(cfg, messages, prof, show_think):
                if kind == "think":
                    print(f"{DIM}{text}{RESET}", end="", flush=True)
                else:
                    if last == "think":
                        print("\n")
                    reply.append(text)
                    print(text, end="", flush=True)
                last = kind
        except KeyboardInterrupt:
            print(f"\n{DIM}(stopped){RESET}")
        except urllib.error.HTTPError as e:
            code = ""
            try:
                code = json.loads(e.read()).get("error", {}).get("code", "")
            except Exception:
                pass
            messages.pop()
            if code == "engine_stopped":
                print(f"{DIM}(the model was unloaded to free memory; loading it again", end="", flush=True)
                try:
                    switch_profile_remote(cfg, prof_name)
                    print(f"){RESET} send your message again")
                except AiError as err:
                    print(f")\nerror: {err}")
            else:
                print(f"\nthe server said {e.code}{': ' + code if code else ''}")
            continue
        except urllib.error.URLError as e:
            print(f"\nerror talking to the server: {e}. Is it running? (`ai status`)")
            messages.pop()
            continue
        print()
        messages.append({"role": "assistant", "content": "".join(reply)})


# --------------------------------------------------------------------------- bench & doctor

BENCH_PROMPT = ("Explain, step by step, how a hash map handles collisions, compare chaining with open "
                "addressing, and give a short Python example of each. ") * 4


def cmd_bench(cfg: dict, prof_name: str | None, rounds: int = 2) -> None:
    if is_remote(cfg):
        if prof_name:
            switch_profile_remote(cfg, prof_name, quiet=True)
    else:
        prof_name, _ = profile(cfg, prof_name or read_state().get("profile"))
        ensure_engine(cfg, prof_name)
        ensure_gateway(cfg)
    eng = api(cfg, "/api/status")["engine"]
    print(f"Benchmarking profile {eng.get('profile')} (model {eng.get('model')}), {rounds} rounds …")
    gen = []
    for i in range(rounds):
        t0 = time.time()
        r = api(cfg, "/completion", {"prompt": BENCH_PROMPT, "n_predict": 128, "cache_prompt": False,
                                     "temperature": 0}, timeout=900)
        t = r.get("timings", {})
        if t.get("predicted_n") == 0:
            print(f"  round {i + 1}: the model stopped before writing anything (no speed to measure)")
            continue
        gen.append(t.get("predicted_per_second", 0.0))
        print(f"  round {i + 1}: read prompt {t.get('prompt_per_second', 0.0):6.1f} tok/s · "
              f"write {gen[-1]:5.1f} tok/s · {time.time() - t0:.1f}s total")
    if not gen:
        raise AiError("the model wrote nothing in any round, so there is no speed to report. "
                      "Try another profile, or time a normal chat (the stats under each answer)")
    g = max(gen)
    verdict = "good" if g >= 8 else "usable but slow" if g >= 4 else "too slow: see README → Speed"
    print(f"Best write speed: {g:.1f} tok/s ({verdict}). Target ≥ 8 tok/s.")


def ram_info() -> tuple[float | None, float | None]:
    """(total, available) system memory in GiB."""
    try:
        if IS_WIN:
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.ullTotalPhys / 2**30, m.ullAvailPhys / 2**30
        if sys.platform == "darwin":
            total = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout)
            vm = subprocess.run(["vm_stat"], capture_output=True, text=True).stdout
            page = int(re.search(r"page size of (\d+)", vm).group(1))
            free = sum(int(re.search(rf"{k}:\s+(\d+)", vm).group(1)) for k in ("Pages free", "Pages inactive"))
            return total / 2**30, free * page / 2**30
        info = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                info[k] = int(v.split()[0])
        return info["MemTotal"] / 2**20, info.get("MemAvailable", info.get("MemFree", 0)) / 2**20
    except Exception:
        return None, None


LEND_EVERY = 20   # seconds between two tries
_lent = {"t": -1e9}
_lend_lock = threading.Lock()


def lend_memory(need: float) -> bool:
    """A tool is about to start and less than `need` GB is free: borrow from the loaded model (resources.lend). True when it was done."""
    with _lend_lock:
        free = ram_info()[1]
        if free is None or free >= need or time.monotonic() - _lent["t"] < LEND_EVERY:
            return False
        eng = read_state().get("engine") or {}
        if eng.get("runtime") != "native" or not eng.get("pid"):
            return False
        _lent["t"] = time.monotonic()
        try:
            if not resources.lend(eng["pid"], eng.get("process")):
                return False
        except OSError:
            return False
        print(f"memory: {free:.1f} GB was free and a tool needs {need:.1f}: borrowed from the idle model, {ram_info()[1] or 0:.1f} GB free now", flush=True)
        return True


def gpu_name() -> str | None:
    if not shutil.which("nvidia-smi"):
        return None
    out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
                         capture_output=True, text=True).stdout.strip()
    return out.splitlines()[0] if out else None


def cpu_name() -> str:
    try:
        if IS_WIN:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip() or platform.processor()
        if sys.platform == "darwin":
            return subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True,
                                  text=True).stdout.strip()
        for line in open("/proc/cpuinfo"):
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return platform.processor() or "unknown"


def cmd_doctor(cfg: dict) -> None:
    print(f"OS:      {platform.system()} {platform.release()} ({platform.machine()})")
    print(f"CPU:     {cpu_name()} · {os.cpu_count()} logical cores")
    ram, free = ram_info()
    print(f"RAM:     {ram:.1f} GB ({free:.1f} GB free)" if ram else "RAM:     unknown")
    if shutil.which("nvidia-smi"):
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version,compute_cap",
                              "--format=csv,noheader"], capture_output=True, text=True).stdout.strip()
        print(f"GPU:     {out or 'nvidia-smi gave no output'}")
    else:
        print("GPU:     no NVIDIA driver found (nvidia-smi missing); CPU-only or set backend = \"cpu\"")
    print(f"Docker:  {'found' if shutil.which('docker') else 'not found'}")
    md = dir_of(cfg, "models_dir")
    md.mkdir(parents=True, exist_ok=True)
    print(f"Disk:    {shutil.disk_usage(md).free / 1e9:.0f} GB free in {md}")
    print(f"Server:  {gateway_url(cfg)}" + (" (remote)" if is_remote(cfg) else
                                           f" · sign-in: {auth_summary(cfg)}"))
    print("Models:")
    for name, m in cfg["models"].items():
        f = local_model_file(cfg, m)
        size = sum(p.stat().st_size for p in f.parent.glob("*.gguf")) / 2**30 if f else 0
        fits = "" if not (f and ram) else ("  fits in RAM" if size + 4 < ram else "  WON'T FIT in RAM")
        vision = " + vision" if m.get("mmproj") and local_model_file(cfg, m, mmproj=True) else ""
        print(f"  {name:14} {'downloaded ' + f'{size:.1f} GB' + vision if f else 'not downloaded'}{fits}")


def cmd_tools(cfg: dict, action: str, value: str | None = None, user: str | None = None) -> None:
    """`ai tools on|off|log|access|share|unshare|whole-pc`: the assistant's actions on this PC (same as the app's
    wrench button and Settings → Tools)."""
    if action in ("mode", "always", "revoke-all"):
        return cmd_permissions(cfg, action, value, user)
    if action in ("access", "share", "unshare", "whole-pc"):
        import tools
        data = dir_of(cfg, "data_dir", "server")
        if not user:
            try:
                user = (accounts(cfg).owner() or {}).get("name")
            except Exception:  # noqa: BLE001  (no accounts yet: the PC's own identity)
                user = None
            user = user or "owner"
        try:
            if action == "share":
                if not value:
                    raise AiError("which folder? ai tools share <folder>")
                tools.set_access(data, user, add=value)
            elif action == "unshare":
                if not value:
                    raise AiError("which folder? ai tools unshare <folder>")
                tools.set_access(data, user, remove=value)
            elif action == "whole-pc":
                if value not in ("on", "off"):
                    raise AiError("ai tools whole-pc on|off")
                tools.set_access(data, user, mode="everywhere" if value == "on" else "folders")
        except tools.ToolError as e:
            raise AiError(str(e)) from None
        a = tools.access_for(data, user)
        if a["mode"] == "everywhere":
            print(f"{user}: the assistant may use the whole PC, and run commands (each change still asks first).")
        else:
            print(f"{user}: the assistant may only use these folders (no commands):")
            print("\n".join(f"  {f}" for f in a["folders"]) or "  (none yet: ai tools share <folder>)")
        return
    if action in ("on", "off"):
        set_config_value(cfg["_path"], "server", "tools", action == "on")
        print(f"Tools are {action} on this PC. Restart the app (ai stop, then ai start web) to apply.")
        return
    cmd_log(cfg, "tool")


MODE_NAMES = {"none": "No Prompt (Highest Security Risk)", "minimal": "Minimal Prompt (High Security Risk)",
              "standard": "Standard Prompt (Medium Security Risk)", "strict": "Strict Prompt (Lowest Security Risk)"}


def cmd_permissions(cfg: dict, action: str, value: str | None = None, user: str | None = None) -> None:
    """`ai tools mode [none|minimal|standard|strict]`, `ai tools always [list|remove N|clear]`,
    `ai tools revoke-all`: how often the assistant asks, and what was allowed for good (same as the app's
    shield button). Works even when the app won't open."""
    import tools
    data = dir_of(cfg, "data_dir", "server")
    if not user:
        try:
            user = (accounts(cfg).owner() or {}).get("name")
        except Exception:  # noqa: BLE001
            user = None
        user = user or "owner"
    a = tools.access_for(data, user)
    try:
        if action == "mode" and value:
            if value not in tools.PROMPT_MODES:
                raise AiError("ai tools mode none|minimal|standard|strict")
            if value == "none" and a["prompt_mode"] != "none":
                print("No Prompt runs every action, high-risk ones included, without asking.")
                if input('Type "no prompt" to switch: ').strip().lower() != "no prompt":
                    raise AiError("not changed")
            a = tools.set_access(data, user, prompt_mode=value)
        elif action == "revoke-all":
            n = len(a["always"]) + len(a["chat_rules"])
            a = tools.set_access(data, user, revoke_all=True)
            print(f"Removed {n} saved permission(s).")
        elif action == "always" and value in ("remove", "clear"):
            if value == "clear":
                for r in a["always"]:
                    tools.set_access(data, user, remove_rule=r)
            else:
                raise AiError("ai tools always remove <number>  (numbers from: ai tools always)")
            a = tools.access_for(data, user)
        elif action == "always" and value and value.isdigit():
            raise AiError("ai tools always remove <number>")
    except tools.ToolError as e:
        raise AiError(str(e)) from None
    print(f"{user}: {MODE_NAMES[a['prompt_mode']]}")
    if action in ("always", "revoke-all") or a["always"] or a["chat_rules"]:
        print("Allowed forever:" if a["always"] else "Allowed forever: (nothing)")
        for i, r in enumerate(a["always"], 1):
            print(f"  {i}. {r['tool']}: " + ("every action" if r["args"] is None else r["args"][:150]))
        if a["chat_rules"]:
            print(f"Allowed in chats: {len(a['chat_rules'])} action(s) (remove them in the app, or ai tools revoke-all)")


def cmd_always_remove(cfg: dict, number: int | None, user: str | None = None) -> None:
    import tools
    data = dir_of(cfg, "data_dir", "server")
    user = user or (accounts(cfg).owner() or {}).get("name") or "owner"
    rules = tools.access_for(data, user)["always"]
    if not number or not 1 <= number <= len(rules):
        raise AiError(f"ai tools always remove <1-{len(rules)}>" if rules else "nothing is allowed forever")
    tools.set_access(data, user, remove_rule=rules[number - 1])
    cmd_permissions(cfg, "always", None, user)


def apply_web_sandbox(cfg: dict) -> None:
    """[server] web / search / searxng_url / sandbox_* and BRAVE_API_KEY (.env) into the two modules."""
    import browser
    import sandbox
    import tools
    import websearch
    srv = cfg["server"]
    tools.WEB_ON = bool(srv.get("web", True))
    browser.SETTINGS["mode"] = str(srv.get("browser", "auto"))
    if srv.get("browser_memory"):
        browser.SETTINGS["memory"] = str(srv["browser_memory"])
    websearch.configure(brave_key=os.environ.get("BRAVE_API_KEY") or dotenv().get("BRAVE_API_KEY", ""),
                        searxng_url=str(srv.get("searxng_url", "")), provider=str(srv.get("search", "auto")))
    sandbox.SETTINGS.update({k: srv[f"sandbox_{k}"] for k in ("image", "memory", "cpus") if f"sandbox_{k}" in srv})


DOCKER_URL = "https://desktop.docker.com/win/main/amd64/Docker%20Desktop%20Installer.exe"
DOCKER_SIGNER = "Docker Inc"


def _ps(script: str, timeout: int = 120) -> subprocess.CompletedProcess:
    """A one-line PowerShell script, read from stdin (never pasted into a command line, never -EncodedCommand:
    antivirus programs flag encoded command lines)."""
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", "-"], input=script + "\n",
                          capture_output=True, text=True, timeout=timeout, creationflags=0x08000000 if os.name == "nt" else 0)


class Declined(AiError):
    """The person said no to Windows' administrator prompt."""


def run_elevated(exe: str, args: str, timeout: int = 1800) -> int:
    """Run one Windows program with administrator rights and wait for it: Windows shows its own prompt, and the
    program's window stays visible. Only for the steps that need it (turning on WSL 2 or Windows Sandbox), and
    always the tool itself (wsl.exe, dism.exe), never a script. Returns its exit code; raises Declined."""
    import ctypes
    from ctypes import wintypes

    class SEI(ctypes.Structure):  # SHELLEXECUTEINFOW
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SEI)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    # SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC; SW_SHOWNORMAL
    sei = SEI(cbSize=ctypes.sizeof(SEI), fMask=0x40 | 0x100, lpVerb="runas", lpFile=exe, lpParameters=args, nShow=1)
    if not shell32.ShellExecuteExW(ctypes.byref(sei)):
        err = ctypes.get_last_error()
        if err == 1223:  # ERROR_CANCELLED: the prompt was declined
            raise Declined("the administrator prompt was declined")
        raise AiError(f"couldn't start {Path(exe).name} as administrator: {ctypes.FormatError(err)}")
    try:
        if kernel32.WaitForSingleObject(sei.hProcess, timeout * 1000) != 0:
            raise AiError(f"{Path(exe).name} didn't finish in {timeout // 60} minutes")
        code = wintypes.DWORD()
        kernel32.GetExitCodeProcess(sei.hProcess, ctypes.byref(code))
        return code.value
    finally:
        kernel32.CloseHandle(sei.hProcess)


def system_tool(name: str) -> str:
    """Full path of a program in Windows' System32 (never looked up on PATH)."""
    return str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / name)


def windows_edition() -> str:
    """Windows' product name and edition from the registry, e.g. "Windows 10 Pro (Professional)"."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as k:
            name = winreg.QueryValueEx(k, "ProductName")[0]
            try:
                ed = winreg.QueryValueEx(k, "EditionID")[0]
            except OSError:
                ed = ""
    except OSError:
        return ""
    return f"{name} ({ed})" if ed else str(name)


def is_home_edition(caption: str) -> bool:
    """Windows Home has no Windows Sandbox. Home's EditionID is Core (CoreN, CoreSingleLanguage, ...)."""
    return "home" in caption.lower() or "(core" in caption.lower()


def wsl_version() -> str:
    """WSL's version, or "" when only Windows' old built-in WSL (or none) is there."""
    try:
        r = subprocess.run(["wsl.exe", "--version"], capture_output=True, timeout=30,
                           creationflags=0x08000000 if os.name == "nt" else 0)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    out = r.stdout.decode("utf-16-le", "replace") if r.stdout[:2] != b"WS" else r.stdout.decode("utf-8", "replace")
    m = re.search(r"WSL[^:\n]*:\s*([0-9][0-9.]+)", out.replace("\x00", ""))
    return m.group(1) if r.returncode == 0 and m else ""


def signer_ok(path: Path, signer: str) -> tuple[bool, str]:
    r = _ps(f"$s = Get-AuthenticodeSignature -LiteralPath '{str(path).replace(chr(39), chr(39) * 2)}'; "
            "\"$($s.Status)|$($s.SignerCertificate.Subject)\"")
    status, _, subject = (r.stdout or "").strip().partition("|")
    return status == "Valid" and signer.lower() in subject.lower(), f"{status} {subject}".strip()


def wslconfig_cap(cfg: dict, cap: str | None = None) -> str:
    """Cap the memory of WSL (Docker's VM) in %UserProfile%/.wslconfig, so sandboxes and the browser can't
    crowd out the AI model. Never changes an existing memory= line, backs the file up first, and is skipped
    when the engine itself runs in Docker (that needs a big VM; README: Docker)."""
    cap = cap if cap is not None else str(cfg["server"].get("docker_memory_cap", "4GB"))
    if not cap:
        return "left .wslconfig alone (docker_memory_cap is empty)"
    if cfg["engine"].get("runtime") == "docker":
        return "left .wslconfig alone: the AI engine runs in Docker here and needs a big VM (README: Docker)"
    f = Path.home() / ".wslconfig"
    text = f.read_text(encoding="utf-8", errors="replace") if f.exists() else ""
    sec = re.search(r"(?ms)^\[wsl2\]\s*$(.*?)(?=^\[|\Z)", text)
    if sec and re.search(r"(?mi)^\s*memory\s*=", sec.group(1)):
        return f"kept the memory limit already in {f}"
    if f.exists():
        shutil.copy2(f, f.with_name(f".wslconfig.before-yss-{time.strftime('%Y%m%d-%H%M%S')}"))
    if sec:
        text = text[:sec.end(0)].rstrip("\n") + f"\nmemory={cap}\n" + text[sec.end(0):]
    else:
        text = (text.rstrip("\n") + "\n\n" if text.strip() else "") + f"[wsl2]\nmemory={cap}\n"
    f.write_text(text, encoding="utf-8")
    return f"set memory={cap} for Docker's VM in {f} (applies after Docker restarts)"


def docker_running() -> bool:
    import sandbox
    return sandbox.status(fresh=True)["linux"]["ok"]


def start_docker(wait: int = 240) -> bool:
    import sandbox
    return sandbox.ensure_docker(wait)


def cmd_docker(cfg: dict, action: str, yes: bool = False, prepare: bool = True) -> None:
    """`ai docker status|setup|start|prepare`: the Docker that runs the Linux sandbox and the web browser.
    setup uses an existing Docker Desktop wherever it's installed; otherwise installs it for this Windows user
    (no admin; WSL 2 needs one administrator prompt the first time). Docker's licence is shown by Docker
    Desktop itself on its first start, never accepted for you."""
    import browser
    import sandbox
    apply_web_sandbox(cfg)
    found = next((p for p in sandbox.docker_paths() if p.is_file()), None)
    if action == "status":
        st = sandbox.status(fresh=True)["linux"]
        print(f"Docker: {found or 'not installed'}")
        print(f"Running: {'yes' if st['ok'] else 'no'}" + ("" if st["ok"] else f"  ({st['how']})"))
        print(f"WSL: {wsl_version() or 'not set up (or Windows old built-in WSL)'}")
        if st["ok"]:
            for img in (sandbox.SETTINGS["image"], browser.IMAGE):
                r = subprocess.run(sandbox.DOCKER + ["image", "inspect", img], capture_output=True, timeout=30,
                                   creationflags=0x08000000 if os.name == "nt" else 0)
                print(f"Image {img}: {'ready' if r.returncode == 0 else 'not downloaded yet (ai docker prepare)'}")
        return
    if action == "start":
        print("Docker is running." if start_docker() else "Docker didn't start (ai docker status).")
        return
    if action == "prepare":
        if not start_docker():
            raise AiError("Docker isn't running: ai docker setup")
        browser.ensure_network()
        print("Downloading the sandbox and browser images if needed (the browser one is about 2 GB, once) ...")
        pulled = browser.ensure_images()
        print("Pulled: " + (", ".join(pulled) or "nothing, all there") + ". Sandboxes and the browser are ready.")
        return
    # setup
    if os.name != "nt":
        raise AiError("on Linux, install Docker Engine (docs.docker.com/engine/install) and let your user run it")
    if found:
        print(f"Docker is installed at {found.parent.parent.parent}: using it where it is.")
    else:
        if not yes and not ask("Install Docker Desktop for this Windows user (about 600 MB download)? It runs the "
                               "Linux sandbox and the isolated web browser. Free for personal use and small "
                               "businesses; Docker shows its terms when it first starts.", True):
            print("Skipped. Run ai docker setup any time.")
            return
        if not wsl_version():
            print("Docker needs WSL 2. Turning it on takes one administrator prompt (Windows asks you to allow it); "
                  "its own window shows the progress ...")
            try:
                run_elevated(system_tool("wsl.exe"), "--install --no-distribution --web-download")
            except Declined:
                raise AiError("WSL 2 isn't set up: the administrator prompt was declined. Run ai docker setup to try again.") from None
            if not wsl_version():
                raise RestartNeeded("WSL 2 is installed but Windows must restart to finish. After the restart, "
                                    "run ai docker setup again (the installer does that for you).")
        dl = HOME / "downloads"
        dl.mkdir(parents=True, exist_ok=True)
        inst = dl / "Docker Desktop Installer.exe"
        print(f"Downloading Docker Desktop to {inst} ...")
        download(DOCKER_URL, inst, None)
        ok, who = signer_ok(inst, DOCKER_SIGNER)
        if not ok:
            raise AiError(f"the downloaded installer isn't validly signed by {DOCKER_SIGNER} ({who}); not running it. "
                          f"It's kept at {inst}.")
        print(f"Signature OK ({who}). Installing for this user (no administrator rights needed) ...")
        r = subprocess.run([str(inst), "install", "--user", "--quiet", "--backend=wsl-2"], timeout=3600)
        if r.returncode:
            raise AiError(f"Docker Desktop's installer stopped with code {r.returncode}")
        sandbox.DOCKER[:] = sandbox.find_docker()
        print("Docker Desktop is installed (in your user's Programs folder).")
    print(wslconfig_cap(cfg))
    print("Starting Docker Desktop. The first time, it shows its terms: accept them there to finish ...")
    if start_docker(wait=600):
        if prepare:
            cmd_docker(cfg, "prepare")
        else:
            print("Docker is running.")
    else:
        print("Docker isn't running yet. Once Docker Desktop is open (and set to Linux containers), run: ai docker prepare")


SOFTWARE = {   # `ai software`, the installer and the app's library use the same names (software.py)
    "browser": "the isolated browser", "node": "Node.js for the sandbox", "cad": "the CAD tools", "ghidra": "Ghidra", "media": "the video tools",
    "listen": "speech to text", "speak": "the natural voice", "train_fast": "training on the graphics card (Fast)",
    "train_simple": "training on the processor (Simple)"}


def kits(cfg: dict) -> dict:
    """The extra tools that live in Docker, by name: {name: browserkit.Kit}."""
    import browser
    import browserkit
    import cad
    import decompile
    import labpack
    apply_web_sandbox(cfg)

    def docker(*args, timeout: int = 60, stdin: bytes | None = None):
        try:
            return browser._d(*args, timeout=timeout, stdin=stdin)
        except browser.BrowserError:
            return None
    data = dir_of(cfg, "data_dir", "server")
    web = browserkit.Kit(data, docker=docker)
    return {"browser": web, "node": browserkit.NodeKit(data, docker=docker), "media": labpack.MediaKit(web, data, docker=docker),
            "cad": cad.CadKit(web, data, docker=docker), "ghidra": decompile.GhidraKit(data, docker=docker)}


def cmd_software(cfg: dict, action: str, names: list[str], yes: bool = False) -> None:
    """`ai software status|setup [names]`: the extra tools the app can use. Most run only inside Docker's virtual machine;
    voice and training (PyTorch, trainkit.py) run on this PC."""
    import browserkit
    bad = [n for n in names if n not in SOFTWARE]
    if bad:
        raise AiError(f"unknown: {', '.join(bad)}. There is {', '.join(SOFTWARE)}")
    import voice
    import trainkit
    all_, wanted = kits(cfg), names or list(SOFTWARE)
    talk = voice.Voice(dir_of(cfg, "data_dir", "server"), HOME, sys.modules[__name__])
    train = trainkit.TrainKit(HOME, dir_of(cfg, "data_dir", "server"))
    if action == "status":
        up = docker_running() if any(n in all_ for n in wanted) else False
        for n in wanted:
            if n.startswith("train_"):
                it = train.item(n[6:])
                state = "installed" if it["installed"] else f"not installed (ai software setup {n})" if it["can"] else f"doesn't fit this PC: {it['why']}"
                print(f"{n:12} {SOFTWARE[n]}: {state}" + (f", PyTorch {it['build_label']} build" if it["can"] else ""))
                continue
            there = all_[n].installed(up) if n in all_ else talk.status()["ready"] if n == "listen" else talk.tts_status()["ready"]
            print(f"{n:8} {SOFTWARE[n]}: {'installed' if there else f'not installed (ai software setup {n})'}")
        if not up and any(n in all_ for n in wanted):
            print("Docker isn't running, so this is what was there last time.")
        return
    if not names:
        raise AiError(f"say what to install, e.g. ai software setup cad. There is {', '.join(SOFTWARE)}")
    failed = []
    docker = start_docker() if any(n in all_ for n in wanted) else False   # voice doesn't need it
    if not docker and all(n in all_ for n in wanted):
        raise AiError("the extra tools need Docker, and that isn't running: ai docker setup")
    for n in wanted:
        title = SOFTWARE[n][0].upper() + SOFTWARE[n][1:]
        there = title + (" are" if title.endswith("tools") else " is")
        if n.startswith("train_"):
            try:
                print(f"{SOFTWARE[n][0].upper() + SOFTWARE[n][1:]}: {setup_train(train, n[6:], yes)}.")
            except trainkit.KitError as e:
                failed.append(f"{SOFTWARE[n]} isn't installed: {e}")
                print(failed[-1])
            continue
        if n not in all_:
            try:
                print(f"{there} {setup_voice(talk, n, yes)}.")
            except voice.VoiceError as e:
                failed.append(f"{there}n't installed: {e}")
                print(failed[-1])
            continue
        if not docker:
            failed.append(f"{there}n't installed: Docker isn't running (ai docker setup)")
            print(failed[-1])
            continue
        kit = all_[n]
        if kit.installed(fresh=True):
            print(f"{there} already installed.")
            continue
        if not yes and not ask(". ".join(kit.question()[1:]) + ". Install it?", True):
            print(f"Skipped. Run ai software setup {n} any time.")
            continue
        try:
            kit.install(say=print)
            print(f"{there} installed.")
        except browserkit.KitError as e:   # the others are still worth trying
            failed.append(f"{there}n't installed: {e}")
            print(failed[-1])
    if failed:
        raise AiError("; ".join(failed))


def setup_train(train, way: str, yes: bool) -> str:
    """PyTorch for training (trainkit.py), the build picked for this PC, waiting until it is there. Returns how it went."""
    import trainkit
    it = train.item(way)
    if it["installed"] and not it["better"]:
        return "already installed"
    if not it["can"]:
        raise trainkit.KitError(it["why"])
    if not yes and not ask(f"Download PyTorch {trainkit.TORCH} ({it['build_label']} build, about {it['mb'] / 1000:.1f} GB, from download.pytorch.org "
                           "and PyPI, every file checked)?", True):
        return "skipped"
    said = [""]

    def say(t):
        if t != said[0]:
            print(t)
            said[0] = t
    j = train.install(way, wait=True, say=say)
    if j["state"] != "done":
        raise trainkit.KitError(j["error"] or "it stopped before the end")
    return f"installed (PyTorch {it['build_label']} build)"


def setup_voice(talk, name: str, yes: bool) -> str:
    """Speech to text ("listen") or the natural voice ("speak"), waiting until it is there. Returns how it went."""
    import voice
    ready = lambda: talk.status()["ready"] if name == "listen" else talk.tts_status()["ready"]   # noqa: E731
    if ready():
        return "already installed"
    if not yes and not ask(f"Download {SOFTWARE[name]} (about {160 if name == 'listen' else 90} MB, from GitHub and Hugging Face, checked)?", True):
        return "skipped"
    talk.start_setup(talk.status()["model"] if name == "listen" else "tts")
    said = ""
    while (talk.job_view() or {}).get("state") == "running":
        j = talk.job_view()
        line = f"Downloading {j['file']}: {j['done'] / 1e6:.0f} of {j['total'] / 1e6:.0f} MB" if j.get("total") else ""
        if line and line != said:
            print(line)
            said = line
        time.sleep(2)
    if not ready():
        raise voice.VoiceError((talk.job_view() or {}).get("error") or "it stopped before the end")
    return "installed"


def cmd_ghidra(cfg: dict, action: str, yes: bool = False) -> None:
    """`ai ghidra status|setup`: from v79, the same as `ai software ... ghidra`."""
    cmd_software(cfg, action, ["ghidra"], yes)


def finish_setup_first() -> bool:
    """After a restart that Setup was waiting for: the first time the app is opened from its icon, show the Setup
    window to finish (Docker after WSL 2, Windows Sandbox), then carry on opening the app. Setup never makes
    itself start at sign-in (no Run/RunOnce entry, no scheduled task). Returns True if Setup was shown."""
    state = HOME / ".run" / "setup-resume.json"
    gui = ROOT.parent / "setup" / "setup-gui.ps1"
    if os.name != "nt" or not state.is_file() or not gui.is_file():
        return False
    try:
        st = json.loads(state.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        st = {}
    args = [system_tool(r"WindowsPowerShell\v1.0\powershell.exe"), "-NoProfile", "-ExecutionPolicy", "RemoteSigned",
            "-File", str(gui), "-Resume", "-FromApp"]
    if st.get("root"):
        args += ["-Root", str(st["root"])]
    if st.get("test"):
        args.append("-Test")
    # the Setup window is the visible part; its PowerShell host gets no console window of its own
    subprocess.run(args, creationflags=0x08000000)
    return True


def open_console(args: list[str]) -> None:
    """Run `ai <args>` in its own console window on this PC's screen (it waits for Enter before closing)."""
    if os.name != "nt":
        raise AiError("only on Windows; run ai " + " ".join(args) + " in a terminal")
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe" and py.with_name("python.exe").exists():
        py = py.with_name("python.exe")
    subprocess.Popen([str(py), str(ROOT / "aictl.py"), *args], env={**os.environ, "YSS_PAUSE": "1"},
                     creationflags=0x00000010)  # CREATE_NEW_CONSOLE


def cmd_web(cfg: dict, action: str, value: str | None) -> None:
    """`ai web status|on|off|search <words>|read <address>`: the live internet (same as the assistant's tools)."""
    import websearch
    apply_web_sandbox(cfg)
    if action in ("on", "off"):
        set_config_value(cfg["_path"], "server", "web", action == "on")
        print(f"Web search and page reading are {action}. Restart the app (ai stop, then ai start web) to apply.")
        return
    if action == "status":
        on = cfg["server"].get("web", True)
        print(f"Web access: {'on' if on else 'off'}. Search: {websearch.NAMES[websearch.provider()]}.")
        if websearch.provider() == "basic":
            print("For full web results put a free Brave Search API key in .env as BRAVE_API_KEY (README: Web search).")
        return
    if not value:
        raise AiError(f"ai web {action} needs {'some words' if action == 'search' else 'a web address'}")
    try:
        print(websearch.search(value) if action == "search" else websearch.fetch(value))
    except websearch.WebError as e:
        raise AiError(str(e)) from None


# Windows' own tool turns the feature on, in its own visible window (it shows a progress bar).
WSB_DISM_ARGS = "/Online /Enable-Feature /FeatureName:Containers-DisposableClientVM /All /NoRestart"


def windows_sandbox_setup(yes: bool = False) -> str:
    """Turn on Windows Sandbox (Windows 10/11 Pro, Enterprise, Education) after asking: one administrator prompt,
    then a restart. Returns "on", "restart", "skipped", "declined", "unsupported" or "failed"."""
    import sandbox
    if os.name != "nt":
        print("Windows Sandbox is only on Windows; Linux scripts use Docker (ai docker setup).")
        return "unsupported"
    if sandbox.WSB_EXE.exists():
        print("Windows Sandbox is on.")
        return "on"
    caption = windows_edition()
    if is_home_edition(caption):
        print(f"Windows Sandbox needs Windows 10/11 Pro, Enterprise or Education; this PC has {caption}. "
              "Windows scripts can't be sandboxed here; Linux ones still can (Docker).")
        return "unsupported"
    if not yes and not ask("Turn on Windows Sandbox, so the assistant can test Windows scripts (PowerShell, cmd) in a "
                           "throwaway virtual machine? It takes one administrator prompt, then a restart of the PC.", True):
        print("Skipped. Run ai sandbox setup any time.")
        return "skipped"
    print("Windows asks for administrator permission to turn the feature on (Windows' DISM tool, in its own window) ...")
    try:
        code = run_elevated(system_tool("Dism.exe"), WSB_DISM_ARGS)
    except Declined:
        print("Windows Sandbox wasn't turned on: the administrator prompt was declined.")
        return "declined"
    except AiError as e:
        print(f"Windows Sandbox wasn't turned on ({e}).")
        return "failed"
    if code == 3010 or (code == 0 and not sandbox.WSB_EXE.exists()):
        print("Windows Sandbox is turned on. Restart the PC to finish; after that the assistant can use it.")
        return "restart"
    if code == 0:
        print("Windows Sandbox is on.")
        return "on"
    print(f"Turning on Windows Sandbox failed (DISM code {code}). Virtualization must be on in the BIOS/UEFI.")
    return "failed"


def cmd_sandbox(cfg: dict, action: str, value: str | None, os_name: str, language: str | None,
                network: bool, timeout: int, yes: bool = False) -> None:
    """`ai sandbox status`: which sandboxes this PC has. `ai sandbox setup`: turn on Windows Sandbox (asks).
    `ai sandbox run <script>`: run a script file in one."""
    import sandbox
    apply_web_sandbox(cfg)
    if action == "status":
        for k, v in sandbox.status(fresh=True).items():
            ready = "ready" if v["ok"] else "starts when needed" if v.get("startable") else "not available"
            print(f"{k:8} {v['engine']}: {ready}")
            if not v["ok"]:
                print(f"         {v['how']}")
        return
    if action == "setup":
        if windows_sandbox_setup(yes) == "restart":
            raise RestartNeeded("restart the PC to finish turning on Windows Sandbox")
        return
    if not value:
        raise AiError("which script? ai sandbox run <file> [--os linux|windows]")
    script = Path(value)
    if not script.is_file():
        raise AiError(f"no such file: {script}")
    if not language:
        language = {".py": "python", ".sh": "bash", ".ps1": "powershell", ".cmd": "cmd", ".bat": "cmd"}.get(
            script.suffix.lower(), "bash" if os_name == "linux" else "powershell")
    root = sandbox.new_workdir(dir_of(cfg, "data_dir", "server") / "sandbox")
    try:
        r = sandbox.run(os_name, language, script.read_text(encoding="utf-8", errors="replace"), root,
                        max(1, timeout), network=network)
        print(r["output"])
        print(f"[exit code {r['exit_code']}; sandbox wiped]")
    except sandbox.SandboxError as e:
        raise AiError(str(e)) from None
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _activity_line(e: dict) -> str:
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(e.get("t", 0)))
    if e.get("kind") == "tool":
        arg = (e.get("args") or {}).get("command") or (e.get("args") or {}).get("path") or ""
        what = f"{e.get('tool') or e.get('action')}  {str(arg)[:100]}"
        result = "ok" if e.get("ok") else f"exit {e['exit_code']}" if e.get("exit_code") is not None else "failed"
    else:
        d = e.get("details") or {}
        extra = "  ".join(f"{k}={v}" for k, v in d.items() if v not in (None, "", [], {}))[:120] if isinstance(d, dict) else ""
        what = f"{e.get('kind')}: {e.get('action')}" + (f"  {extra}" if extra else "")
        result = "ok" if e.get("ok") else f"refused ({e.get('status')})" if e.get("status") else "failed"
    return f"{when}  {e.get('user')}  {what}  {result}"


def cmd_log(cfg: dict, kind: str | None = None, chats: bool = False, user: str | None = None,
            chat: str | None = None, limit: int = 50) -> None:
    """`ai log [kind]`: the activity log (sign-ins, access, connections, adapters, models, tools);
    `ai log --chats`: the conversation log, compact (same as Settings → Activity log / History)."""
    import logs
    data = dir_of(cfg, "data_dir", "server")
    if chats:
        n = 0
        for e in logs.ChatLog(data).entries(user, chat):
            n += 1
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(e.get("t", 0)))
            if e.get("ti"):
                print(f"\n== {e['ti']}  ({e.get('c')}, {e.get('u')})")
            who = "you" if e.get("r") == "u" else (e.get("md") or "assistant")
            if e.get("th"):
                print(f"  {when} {who} thought: {' '.join(e['th'].split())[:200]}")
            for c in e.get("tl") or []:
                print(f"  {when} {who} used {c[0]} ({c[2]})")
            print(f"  {when} {who}{' (edited)' if e.get('ed') else ''}: {' '.join((e.get('x') or '').split())[:300]}")
        if not n:
            print("The conversation log is empty.")
        return
    if kind and kind not in logs.ActivityLog.KINDS:
        raise AiError(f"kind must be one of: {', '.join(logs.ActivityLog.KINDS)}")
    entries = logs.ActivityLog(data).read(None, kind=kind, limit=limit)
    if not entries:
        print("Nothing has run yet." if kind == "tool" else "Nothing logged yet.")
    for e in reversed(entries):
        print(_activity_line(e))


def cmd_user(cfg: dict, action: str, name: str | None, role: str | None, tools: str | None) -> None:
    """Accounts from the command line: the way back in when nobody can sign in to the app."""
    import getpass
    acc = accounts(cfg)
    import auth
    try:
        if action == "list":
            users = acc.list_users()
            if not users:
                print("No accounts yet. Open the app on this PC to make yours, or: ai user add <name>")
            for u in users:
                flags = [u["role"], f"tools: {u['tools']}"] + (["two-step on"] if u["mfa"] else []) +                         (["owner"] if u["owner"] else []) + (["DISABLED"] if u["disabled"] else [])
                print(f"  {u['name']:20} {', '.join(flags)}")
            return
        if not name:
            raise AiError(f"which user? ai user {action} <name>")
        if action == "add":
            pw = getpass.getpass(f"Password for {name}: ")
            if getpass.getpass("Again: ") != pw:
                raise AiError("the passwords don't match")
            first = not acc.has_users()
            u = acc.add_user(name, pw, role or ("admin" if first else "user"),
                             tools or ("this_pc" if first else "none"), owner=first)
            print(f"Added {u['name']} ({u['role']}{', owner of this PC' if u['owner'] else ''}).")
        elif action == "passwd":
            pw = getpass.getpass(f"New password for {name}: ")
            if getpass.getpass("Again: ") != pw:
                raise AiError("the passwords don't match")
            acc.update_user(name, password=pw)
            print(f"Changed {name}'s password and signed them out everywhere.")
        elif action == "mfa-reset":
            acc.update_user(name, mfa_off=True)
            print(f"Two-step sign-in is off for {name}; they can turn it on again in Settings, Account.")
        elif action in ("disable", "enable"):
            acc.update_user(name, disabled=action == "disable")
            print(f"{name} is {action}d.")
        elif action == "set":
            acc.update_user(name, role=role, tools=tools)
            print(f"Updated {name}.")
    except auth.AuthError as e:
        raise AiError(e.message) from None


def cmd_models(cfg: dict, action: str | None, value: str | None, quant: str | None, name: str | None,
               yes_delete: str | None, vision: bool, download: bool) -> None:
    """ai models [installed | catalog | search Q | install ID-or-link | remove NAME --yes-delete NAME]."""
    import config_edit
    import models_lib
    if action in (None, "installed"):
        inst = models_lib.installed(sys.modules[__name__], cfg)
        for r in inst["models"]:
            mark = "✓" if r["have"] else ("…" if r["partial"] else " ")
            used = f"  profiles: {', '.join(r['profiles'])}" if r["profiles"] else ""
            print(f"{mark} {r['name']:22} {r['bytes'] / 1e9:6.1f} GB  {r['label']}{'  [loaded]' if r['loaded'] else ''}{used}")
        for o in inst["orphans"]:
            print(f"  unused: {o['path']}  {o['bytes'] / 1e9:.1f} GB")
        return
    mach = models_lib.machine(sys.modules[__name__], cfg)
    if action == "catalog":
        for e in models_lib.load_catalog(ROOT)["models"]:
            f = models_lib.fit(e.get("size_gb"), e, mach)
            src = e["source"].get("hf") or "ollama " + e["source"].get("ollama", "")
            print(f"{e['id']:32} {e.get('size_gb', 0):6.1f} GB  {f['level']:9} {e['maker']:10} {src}")
        return
    try:
        if action == "search":
            for r in models_lib.hf_search(sys.modules[__name__], value or ""):
                print(f"{r['repo']:60} {r['downloads']:>10} downloads  {r['updated']}")
            return
        if action == "install":
            text = value or ""
            try:
                e = models_lib.catalog_entry(ROOT, text)
                text = e["source"].get("hf") or "ollama:" + e["source"]["ollama"]
                quant = quant or e["source"].get("quant")
            except models_lib.ModelsError:
                e = None
            found = models_lib.look(sys.modules[__name__], cfg, text, mach)
            if found["kind"] == "hf" and quant:
                q = next((x["quant"] for x in found["quants"] if quant.lower() in x["quant"].lower()), None)
                if not q:
                    raise AiError(f"no file matching '{quant}'; there are: {', '.join(x['quant'] for x in found['quants'])}")
                found["quant"] = q
            mm = ""
            if vision and found["kind"] == "hf":
                want = (e or {}).get("source", {}).get("mmproj") or "F16"
                mm = next((x for x in found["mmproj"] if want.lower() in x.lower()), found["mmproj"][0] if found["mmproj"] else "")
            if e:
                for k in ("moe", "total_b", "active_b"):
                    if e.get(k) is not None:
                        found[k] = e[k]
            values = models_lib.model_values(found, {"quant": found.get("quant"), "mmproj": mm, "vision": vision,
                                                     "context": (e or {}).get("context")})
            name = name or (models_lib._name_from(e["id"], cfg["models"]) if e else found["name"])
            config_edit.save(Path(cfg["_path"]), dir_of(cfg, "data_dir", "server"), "models", name, values, new=True)
            print(f"Added {name} ({found.get('size_gb') or '?'} GB, {found.get('fit', {}).get('reason', '')}).")
            if download:
                cmd_pull(load_config(cfg["_path"]), name)
            return
        if action == "remove":
            res = models_lib.remove_model(sys.modules[__name__], cfg, dir_of(cfg, "data_dir", "server"), value or "",
                                          yes_delete or "")
            print(f"Removed {value}: {res['freed'] / 1e9:.1f} GB freed ({len(res['files'])} file(s)). "
                  f"config.toml was backed up first ({res['backup']}).")
            for f in res["failed"]:
                print(f"  couldn't delete {f}")
            return
    except (models_lib.ModelsError, config_edit.ConfigError) as ex:
        raise AiError(str(ex)) from ex
    raise AiError("ai models [installed | catalog | search <words> | install <library id or link> | remove <name> --yes-delete <name>]")


def cmd_list(cfg: dict, what: str) -> None:
    if what == "models":
        for name, m in cfg["models"].items():
            mark = "✓" if local_model_file(cfg, m) else " "
            print(f"{mark} {name:14} {source_label(m)}  {m.get('note', '')}")
    else:
        for name, p in cfg["profiles"].items():
            loras = ", ".join(f"{x['file']}@{x.get('scale', 1.0)}" for x in p.get("loras", [])) or "none"
            print(f"  {name:10} model {p['model']:14} temp {p.get('temperature', 0.7)}  loras: {loras}")


# --------------------------------------------------------------------------- main

def utf8_console() -> None:
    """Windows consoles default to a code page (cp1252) that can't print ✓ or →; never crash on output."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):  # replaced or closed streams (pythonw, tests)
            pass


def cmd_memory(cfg: dict, action: str, words: list[str], user: str | None, kind: str | None, older: str | None,
               query: str | None, delete_chats: bool, yes: bool, n: int) -> None:
    """Long-term memory: look in it, forget one item / a batch / everything, rebuild it, switch it on or off."""
    import auth
    import logs
    import memory
    import tools as T
    data = dir_of(cfg, "data_dir", "server")
    M = memory.Memory(data / "memory", cfg.get("memory"))
    owner = (auth.Accounts(data).owner() or {}).get("name")
    person = "owner" if not user or (owner and user.lower() == owner.lower()) or user.lower() == "owner" else user
    chats = data / "chats" if person == "owner" else data / "chats" / "users" / person.lower()
    log = logs.ActivityLog(data)
    say = lambda k, **d: log.add("memory", k, None, "cli", user=owner or "owner" if person == "owner" else person, **d)  # noqa: E731

    def show(it):
        when = time.strftime("%Y-%m-%d", time.localtime(it["created"] or 0))
        print(f"  #{it['id']:<6} {it['kind']:<8} {when}  {it['title'][:40]:<40}  {memory.plain(it['snippet'])[:90]}")

    def ask(text):
        if yes:
            return True
        return input(f"{text} [y/N] ").strip().lower() in ("y", "yes")

    def trash(ids):
        moved = memory.trash_chats(chats, data / "chat-trash" / time.strftime("%Y-%m-%d") / memory.safe_name(person), ids)
        for cid in ids:
            M.forget_chat(person, cid)
        return len(moved)

    if action == "status":
        for p in ([person] if user else (M.people() or [person])):
            s = M.stats(p)
            print(f"{p}: {s['items']} items ({', '.join(f'{k} {v}' for k, v in s['by_kind'].items())}), "
                  f"{s['bytes'] / 2**20:.1f} MB, {s['forgotten']} forgotten; memory {'on' if s['on'] else 'off'}, "
                  f"automatic recall {'on' if s['recall'] else 'off'}")
        print(f"Stored in {M.root}" + ("" if cfg["memory"].get("on", True) else " (turned off: [memory] on = false)"))
        return
    if action == "search":
        if not words and not (kind or older):
            raise AiError("give the words to look for, e.g. ai memory search docker sandbox")
        res = M.search(person, {"query": " ".join(words), "kind": kind, "older_days": parse_days(older)}, limit=n)
        print(f"{res['total']} match(es){', showing ' + str(len(res['items'])) if res['total'] > len(res['items']) else ''}:")
        for it in res["items"]:
            show(it)
        return
    if action in ("forget", "clear"):
        ids = [w.lstrip("#") for w in words if w.lstrip("#").isdigit()]
        f = {k: v for k, v in {"kind": kind, "older_days": parse_days(older), "query": query or " ".join(
             w for w in words if not w.lstrip("#").isdigit())}.items() if v}
        everything = action == "clear"
        if not (everything or ids or f):
            raise AiError("say what to forget: item ids (from ai memory search), or --kind / --older / --query, "
                          "or use ai memory clear for everything")
        pre = M.forget(person, ids=ids or None, f=None if ids or everything else f, everything=everything, dry_run=True)
        what = "everything" if everything else f"{len(ids)} chosen item(s)" if ids else f"everything matching {f}"
        print(f"This forgets {pre['count']} item(s) from {person}'s memory ({what})."
              + (f" They come from {len(pre['chats'])} chat(s)." if pre["chats"] else ""))
        if delete_chats and pre["chats"]:
            print(f"--delete-chats: those {len(pre['chats'])} chat(s) also move to {data / 'chat-trash'} (copy back to restore).")
        if not pre["count"] and not everything:
            return
        if not ask("Go ahead?"):
            print("Nothing changed.")
            return
        res = M.forget(person, ids=ids or None, f=None if ids or everything else f, everything=everything)
        moved = trash(res["chats"]) if delete_chats else 0
        M.put(person, delete_chats=delete_chats)
        say("forget all" if everything else "forget", count=res["count"], chats_deleted=moved,
            filter="everything" if everything else {"ids": len(ids)} if ids else f)
        print(f"Forgot {res['count']} item(s)" + (f" and moved {moved} chat(s) to the chat trash." if moved else "."))
        return
    if action == "rebuild":
        M.clear_index(person)
        done = sum(bool(M.index_chat(person, json.loads(p.read_text(encoding="utf-8")))) for p in chats.glob("*.json")) \
            if chats.exists() else 0
        acc = T.access_for(data, owner if person == "owner" and owner else person)
        files = M.scan_files(person, acc["folders"], lambda p: not T.is_protected(p)) \
            if acc["mode"] == "folders" and acc["folders"] else {"files": 0}
        names = {"owner", owner} if person == "owner" else {person}
        act = M.index_activity(person, [e for e in log.read(None, limit=20000) if e.get("user") in names and e.get("kind") != "memory"])
        M.put(person, indexed_at=time.time())
        say("rebuild")
        print(f"Rebuilt {person}'s memory: {done} chat(s), {files.get('files', 0)} file(s), {act} activity item(s). "
              f"Forgotten things stayed forgotten.")
        return
    if action == "unforget":
        if not ask(f"Let everything {person} told the memory to forget be remembered again (from the next rebuild)?"):
            print("Nothing changed.")
            return
        print(f"{M.unforget(person)} forgotten item(s) may be remembered again. Run ai memory rebuild to bring them back now.")
        say("unforget")
        return
    if action in ("on", "off"):
        M.put(person, on=action == "on")
        say("settings", details={"on": action == "on"})
        print(f"Memory {action} for {person}." + (" What's stored stays until you forget it." if action == "off" else ""))
        return
    raise AiError(f"unknown memory action {action!r}")


def lab_profile_info(cfg: dict):
    """name -> the profile's settings, for test runs (read fresh from config.toml each time)."""
    def info(name: str) -> dict:
        _, prof = profile(load_config(cfg["_path"]), name)
        return prof
    return info


def lab_engine(cfg: dict):
    """A test-run engine link for runs started from the command line (no gateway in between)."""
    import testruns

    def current():
        return read_state().get("profile") if healthy(cfg) else None
    def load(p, res=None):
        c = load_config(cfg["_path"])
        ensure_engine({**c, "_resources": res} if res else c, p, quiet=True)

    def right(p, res):
        c = load_config(cfg["_path"])
        return healthy(cfg) and engine_same({**c, "_resources": res} if res else c, p)
    return testruns.Engine(cfg["engine"]["engine_port"], load=load, current=current,
                           ram=ram_info, report=lambda: resources.report(read_state()), right=right, mark=engine_mark,
                           resolve=lambda choice: resources.resolve(load_config(cfg["_path"]), choice, read_state()))


RES_KEYS = {"gpu": str, "layers": int, "free_gb": float, "context": int, "memory": str, "threads": int, "cores": int, "priority": str,
            "idle": float}
AUTO_KEYS = {"away": str, "using": str, "away_minutes": int, "games": str}


def cmd_resources(cfg: dict, action: str, name: str | None, values: list[str]) -> None:
    """How much of the PC the model may use, from the command line (the same requests as the app's screen)."""
    import config_edit
    live = is_remote(cfg) or gateway_up(cfg)
    if action == "show":
        if live:
            v = api(cfg, "/api/server", {"action": "resources", "do": "view"})
        else:
            sec, st = resources.section(cfg), read_state()
            v = {"active": resources.active(sec), "label": resources.current(cfg, st)["label"], "engine": resources.report(st),
                 "profiles": [{"name": n, "settings": resources.settings(sec, n)} for n in resources.names(sec)],
                 "live": {"gpu": resources.gpu()}}
        print(f"Active: {v['label']}" + (f" (Auto{': ' + v['why'] if v.get('why') else ''})" if v["active"] == "auto" else ""))
        if w := v.get("waiting"):
            print(f"Waiting: {w['label']} ({w['why'] or w['state']})")
        if e := v.get("engine"):
            on = f"{e['on_gpu']} of {e['layers']} layers on the graphics card · " if e["layers"] else ""
            print(f"Engine: {on}chat memory {e['context']} · threads {e['threads'] or 'default'} · cores {e['cores']} · "
                  f"priority {e['priority'] or 'not set'}")
        if g := v["live"].get("gpu"):
            print(f"Graphics memory: {g['used']} of {g['total']} MB used, {g['free']} MB free")
        for p in v["profiles"]:
            print(f"  {p['name']:<16} " + " ".join(f"{k}={x}" for k, x in p["settings"].items()))
        return
    data = {"do": action, "label" if action == "new" else "name": name}
    if action in ("save", "new", "auto"):
        kinds, vals = AUTO_KEYS if action == "auto" else RES_KEYS, {}
        for item in [x for x in (name, *values) if x] if action == "auto" else values:
            k, eq, x = item.partition("=")
            if not eq or k not in kinds:
                raise AiError(f"'{item}': use setting=value, with one of: {', '.join(kinds)}")
            try:
                vals[k] = None if x == "default" else x in ("on", "true", "yes") if k == "games" else kinds[k](x)
            except ValueError:
                raise AiError(f"'{item}': that isn't a number") from None
        data = {"do": "auto", **vals} if action == "auto" else {**data, "values": vals}
    if live:
        r = api(cfg, "/api/server", {"action": "resources", **data})
        print("It is applied as soon as nothing uses the model (see: ai resources)." if r.get("waiting") else "Done.")
        return
    try:
        sec, _ = resources.changed(resources.section(cfg), data)
        config_edit.save_resources(Path(cfg["_path"]), dir_of(cfg, "data_dir", "server"), sec)
    except (resources.ResourceError, config_edit.ConfigError) as e:
        raise AiError(str(e)) from None
    print("Saved. It counts from the next time the model loads.")


def cmd_lab(cfg: dict, action: str, value: str | None, repeat: int | None, kind: str, out: str | None) -> None:
    """Model comparison (the lab) from the command line: list tests/suites/runs, run a suite, show a run, export a dataset."""
    import threading
    import lab
    import testruns
    data = dir_of(cfg, "data_dir", "server")
    if action == "list":
        print("Suites:")
        for s in lab.suites(data):
            print(f"  {s['id']:<30} {len(s['tests'])} test(s) x {len(s['variants'])} variant(s) x {s['repeat']}  {s['name']}")
        print("Tests:")
        for t in lab.tests(data):
            print(f"  {t['id']:<30} {t['name']}")
        print("Runs (newest first):")
        for r in testruns.list_runs(data, 20):
            print(f"  {r['id']}  {r['state']:<8} {r['done']}/{r['total']}  {r['suite']}")
        print("Datasets:")
        for d in lab.datasets(data):
            print(f"  {d['name']:<30} {d['rows']} rows")
        return
    if action == "run":
        if not value:
            raise AiError("which suite? ai lab run <suite id> (see ai lab list)")
        try:
            plan = testruns.plan_for(data, value)
        except lab.LabError as e:
            raise AiError(str(e)) from None
        if repeat:
            plan["suite"]["repeat"] = repeat
        if gateway_up(cfg):  # the gateway coordinates with chats and the app shows progress
            import urllib.request
            req = urllib.request.Request(f"{local_url(cfg)}/api/lab/runs", method="POST",
                                         data=json.dumps({"suite": value, "repeat": repeat}).encode(),
                                         headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    run_id = json.loads(r.read())["run"]["id"]
            except Exception as e:  # noqa: BLE001
                raise AiError(f"the gateway didn't start the run: {e}") from None
            print(f"Started {run_id} in the running assistant (watch it in the app: Model Comparison → Results).")
            return
        run = testruns.Run(data, plan, cfg, lab_engine(cfg), lab_profile_info(cfg), by="cli")
        print(f"Running {run.id}: {len(run.order())} cell(s) …")
        t = threading.Thread(target=run.execute, daemon=True)
        t.start()
        last = -1
        try:
            while t.is_alive():
                t.join(2)
                st = run.state
                if st["done"] != last:
                    last = st["done"]
                    print(f"  {st['done']}/{st['total']}  {st.get('phase') or ''}")
        except KeyboardInterrupt:
            run.stop.set()
            t.join()
        value = run.id
        action = "show"
    if action == "show":
        if not value:
            raise AiError("which run? ai lab show <run id>")
        try:
            r = testruns.get_run(data, value)
        except lab.LabError as e:
            raise AiError(str(e)) from None
        print(f"{r['id']}  {r['state']}  {r['done']}/{r['total']}  suite: {r['plan']['suite']['name']}")
        for s in r.get("summary") or []:
            secs = (s.get("seconds") or {}).get("mean")
            judge = (s.get("judge") or {}).get("mean")
            print(f"  {s['label']:<40} passed {s['passed']}/{s['cells']}  {secs if secs is not None else '-'} s"
                  + (f"  judge {judge}" if judge is not None else ""))
        print(f"Logs: {testruns.runs_dir(data) / r['id']}")
        return
    if action == "export":
        if not value:
            raise AiError("which dataset? ai lab export <name> [--kind sft|dpo] [--out file]")
        try:
            text = lab.export(data, value, kind)
        except lab.LabError as e:
            raise AiError(str(e)) from None
        if out:
            p = Path(out)
            if p.exists():
                raise AiError(f"{p} already exists (nothing is overwritten)")
            p.write_text(text, encoding="utf-8")
            print(f"Wrote {text.count(chr(10))} row(s) to {p}")
        else:
            sys.stdout.write(text)
        return
    raise AiError(f"unknown lab action {action!r}")


def parse_days(v: str | None) -> float | None:
    """'30', '30d', '2w' -> days."""
    if not v:
        return None
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([dw]?)\s*", v.lower())
    if not m:
        raise AiError("--older takes days, like 30 or 30d (or weeks, like 2w)")
    return float(m.group(1)) * (7 if m.group(2) == "w" else 1)


def main(argv: list[str] | None = None) -> int:
    utf8_console()
    ap = argparse.ArgumentParser(prog="ai", description="Run YSSLabs, your local AI model.")
    ap.add_argument("--gui", action="store_true", help=argparse.SUPPRESS)  # started from a desktop icon
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start", help="start a front-end (and the server if needed)")
    s.add_argument("mode", choices=FRONTENDS)
    s.add_argument("--profile", "-p")
    s.add_argument("--no-load", action="store_true",
                   help="api only: start the server without loading a model (it loads with the first message)")
    sub.add_parser("serve", help="run the gateway in this window")
    sub.add_parser("stop", help="stop everything and free the memory")
    im = sub.add_parser("import", help="bring over settings, chats and accounts from an existing setup's folder")
    im.add_argument("folder")
    sub.add_parser("where", help="show where the program and this PC's data are")
    sub.add_parser("status")
    sh = sub.add_parser("share", help="use it from your phone / other PCs on your network")
    sh.add_argument("action", choices=("on", "off", "qr", "link"))
    sub.add_parser("unload", help="free the model's memory but keep the app reachable")
    sub.add_parser("shortcuts", help="desktop shortcuts to start and stop it")
    st = sub.add_parser("setup", help="the installer: the app, its icons and (if wanted) the AI itself")
    role = st.add_mutually_exclusive_group()
    role.add_argument("--server", action="store_const", const="server", dest="role", help="download the AI to run here")
    role.add_argument("--client", metavar="LINK", help="use the AI on another computer (its sign-in link)")
    st.add_argument("--share", action=argparse.BooleanOptionalAction, default=None, help="let other devices use it")
    st.add_argument("--pull", action=argparse.BooleanOptionalAction, default=None, help="download the model now")
    st.add_argument("--start", action=argparse.BooleanOptionalAction, default=None, help="open it when done")
    c = sub.add_parser("connect", help="which computer runs the AI: another one's address (asks for your username and password there), or `local`")
    c.add_argument("link")
    sub.add_parser("engine", help="download a ready-made llama.cpp engine")
    sub.add_parser("find", help="list the PCs on your network that share the assistant")
    p = sub.add_parser("pull", help="download a model once")
    p.add_argument("model", nargs="?")
    b = sub.add_parser("bench", help="measure speed")
    b.add_argument("--profile", "-p")
    sub.add_parser("doctor", help="check this computer")
    mo = sub.add_parser("models", help="installed models, the library, search, install, remove (deletes files)")
    mo.add_argument("action", nargs="?", choices=("installed", "catalog", "search", "install", "remove"))
    mo.add_argument("value", nargs="?", help="search words, a library id or link to install, or the model to remove")
    mo.add_argument("--quant", help="which file to install from a Hugging Face repository")
    mo.add_argument("--name", help="the name to give it in the app")
    mo.add_argument("--vision", action="store_true", help="also download the vision (image input) file")
    mo.add_argument("--no-download", action="store_true", help="only add it to the list")
    mo.add_argument("--yes-delete", metavar="NAME", help="remove: type the model's name again to delete its files")
    sub.add_parser("profiles")
    us = sub.add_parser("user", help="accounts: list, add, passwd, mfa-reset, disable, enable, set")
    us.add_argument("action", choices=("list", "add", "passwd", "mfa-reset", "disable", "enable", "set"))
    us.add_argument("name", nargs="?")
    us.add_argument("--role", choices=("admin", "user"))
    us.add_argument("--tools", choices=("none", "this_pc", "all"), help="who may let the AI run actions")
    tl = sub.add_parser("tools", help="the assistant's actions on this PC: on, off, log (what ran), access, "
                                      "share/unshare <folder>, whole-pc on|off")
    tl.add_argument("action", choices=("on", "off", "log", "access", "share", "unshare", "whole-pc",
                                       "mode", "always", "revoke-all"))
    tl.add_argument("value", nargs="?", help="a folder (share/unshare), on/off (whole-pc), "
                                             "none|minimal|standard|strict (mode), list|remove|clear (always)")
    tl.add_argument("number", nargs="?", type=int, help="which rule (always remove N)")
    tl.add_argument("--user", help="whose access (default: the PC's owner)")
    wb = sub.add_parser("web", help="the live internet: status, on, off, search <words>, read <address>")
    wb.add_argument("action", choices=("status", "on", "off", "search", "read"))
    wb.add_argument("value", nargs="*")
    sb = sub.add_parser("sandbox", help="isolated script runs: status, setup (turn on Windows Sandbox), or run <script> "
                                        "(Docker for Linux, Windows Sandbox for Windows)")
    sb.add_argument("action", choices=("status", "setup", "run"))
    sb.add_argument("--yes", action="store_true", help="setup: don't ask before turning on Windows Sandbox")
    sb.add_argument("value", nargs="?", help="the script file (run)")
    sb.add_argument("--os", dest="sb_os", choices=("linux", "windows"), default="linux")
    sb.add_argument("--language", choices=("bash", "sh", "python", "powershell", "cmd"))
    sb.add_argument("--network", action="store_true", help="let the script use the internet")
    sb.add_argument("--timeout", type=int, default=300, help="seconds (default 300)")
    dk = sub.add_parser("docker", help="Docker for the sandbox and the web browser: status, setup (uses an existing "
                                       "install or installs it for you), start, prepare (download images)")
    dk.add_argument("action", choices=("status", "setup", "start", "prepare"))
    dk.add_argument("--yes", action="store_true", help="don't ask before installing")
    dk.add_argument("--no-prepare", action="store_true", help="setup: don't download the images now")
    sw = sub.add_parser("software", help="extra tools (browser, node, cad, ghidra, media, listen, speak): status, setup <names>")
    sw.add_argument("action", nargs="?", default="status", choices=("status", "setup"))
    sw.add_argument("names", nargs="*", help="browser, node, cad, ghidra, media, listen (speech to text), speak (natural voice)")
    sw.add_argument("--yes", action="store_true", help="don't ask before downloading")
    gh = sub.add_parser("ghidra", help="Ghidra, to look inside programs (in Docker's virtual machine): status, setup")
    gh.add_argument("action", choices=("status", "setup"))
    gh.add_argument("--yes", action="store_true", help="don't ask before downloading it")
    mm = sub.add_parser("memory", help="long-term memory: status, search <words>, forget <ids | --kind/--older/--query>, "
                                       "clear (everything), rebuild, unforget, on, off")
    mm.add_argument("action", choices=("status", "search", "forget", "clear", "rebuild", "unforget", "on", "off"))
    mm.add_argument("words", nargs="*", help="search: words; forget: item ids (or words)")
    mm.add_argument("--user", help="whose memory (default: the PC's owner)")
    mm.add_argument("--kind", choices=("chat", "file", "activity"))
    mm.add_argument("--older", help="only items older than this, e.g. 30d or 2w")
    mm.add_argument("--query", help="forget: only items matching these words")
    mm.add_argument("--delete-chats", action="store_true", help="forget/clear: also move the chats they came from to the chat trash")
    mm.add_argument("--yes", action="store_true", help="don't ask first")
    mm.add_argument("-n", type=int, default=30, help="search: how many results (default 30)")
    rs = sub.add_parser("resources", help="how much of the PC the model may use: show, use <profile>, save <profile> "
                                          "setting=value ..., new, delete, reset, cancel, auto away=full using=light ...")
    rs.add_argument("action", nargs="?", default="show",
                    choices=("show", "use", "save", "new", "delete", "reset", "auto", "cancel"))
    rs.add_argument("name", nargs="?", help="as-now, full, balanced, light, large, huge, auto or one of your own")
    rs.add_argument("values", nargs="*", help="setting=value (gpu, layers, free_gb, context, threads, cores, priority, "
                                              "idle; the value 'default' resets it)")
    lb = sub.add_parser("lab", help="Model comparison: list, run <suite>, show <run>, export <dataset>")
    lb.add_argument("action", choices=("list", "run", "show", "export"))
    lb.add_argument("value", nargs="?", help="suite id (run), run id (show), dataset name (export)")
    lb.add_argument("--repeat", type=int, help="run: repeat each test this many times (default: the suite's)")
    lb.add_argument("--kind", choices=("sft", "dpo"), default="sft", help="export: chat rows (sft) or preference pairs (dpo)")
    lb.add_argument("--out", help="export: write to this new file instead of the screen")
    lg = sub.add_parser("log", help="the activity log (sign-ins, access, connections, adapters, models, tools), "
                                    "or --chats for the conversation log")
    lg.add_argument("kind", nargs="?", help="signin, access, connection, adapter, model, tool, chats or system")
    lg.add_argument("--chats", action="store_true", help="the conversation log (messages and thinking), compact")
    lg.add_argument("--user", help="only this person (conversation log)")
    lg.add_argument("--chat", help="only this chat id (conversation log)")
    lg.add_argument("-n", type=int, default=50, help="how many activity entries (default 50)")
    a = ap.parse_args(argv)
    try:
        cfg = load_config()
        if a.cmd == "start":
            if a.gui and a.mode == "app":
                finish_setup_first()
            cmd_start(cfg, a.mode, a.profile, no_load=getattr(a, "no_load", False))
        elif a.cmd == "serve":
            cmd_serve(cfg)
        elif a.cmd == "stop":
            cmd_stop(cfg)
        elif a.cmd == "import":
            cmd_import(cfg, a.folder)
        elif a.cmd == "where":
            print(f"Program: {ROOT}\nData:    {HOME}\nConfig:  {CONFIG}")
        elif a.cmd == "status":
            cmd_status(cfg)
        elif a.cmd == "share":
            cmd_share(cfg, a.action)
        elif a.cmd == "unload":
            cmd_unload(cfg)
        elif a.cmd == "shortcuts":
            cmd_shortcuts(cfg)
        elif a.cmd == "setup":
            cmd_setup(cfg, "client" if a.client else a.role, a.client, a.share, a.pull, a.start)
        elif a.cmd == "connect":
            cmd_connect(cfg, a.link)
        elif a.cmd == "engine":
            cmd_engine_install(cfg)
        elif a.cmd == "find":
            cmd_find(cfg)
        elif a.cmd == "pull":
            cmd_pull(cfg, a.model)
        elif a.cmd == "bench":
            cmd_bench(cfg, a.profile)
        elif a.cmd == "doctor":
            cmd_doctor(cfg)
        elif a.cmd == "user":
            cmd_user(cfg, a.action, a.name, a.role, a.tools)
        elif a.cmd == "log":
            cmd_log(cfg, a.kind, a.chats, a.user, a.chat, a.n)
        elif a.cmd == "tools":
            if a.action == "always" and a.value == "remove":
                cmd_always_remove(cfg, a.number, a.user)
            else:
                cmd_tools(cfg, a.action, a.value, a.user)
        elif a.cmd == "web":
            cmd_web(cfg, a.action, " ".join(a.value) or None)
        elif a.cmd == "software":
            cmd_software(cfg, a.action, a.names, a.yes)
        elif a.cmd == "ghidra":
            cmd_ghidra(cfg, a.action, a.yes)
        elif a.cmd == "docker":
            try:
                cmd_docker(cfg, a.action, a.yes, not a.no_prepare)
            finally:
                if os.environ.get("YSS_PAUSE"):
                    input("\nPress Enter to close this window.")
        elif a.cmd == "memory":
            cmd_memory(cfg, a.action, a.words, a.user, a.kind, a.older, a.query, a.delete_chats, a.yes, a.n)
        elif a.cmd == "resources":
            cmd_resources(cfg, a.action, a.name, a.values)
        elif a.cmd == "lab":
            cmd_lab(cfg, a.action, a.value, a.repeat, a.kind, a.out)
        elif a.cmd == "sandbox":
            cmd_sandbox(cfg, a.action, a.value, a.sb_os, a.language, a.network, a.timeout, a.yes)
        elif a.cmd == "models":
            cmd_models(cfg, a.action, a.value, a.quant, a.name, a.yes_delete, a.vision, not a.no_download)
        else:
            cmd_list(cfg, a.cmd)
    except RestartNeeded as e:
        print(f"restart needed: {e}", file=sys.stderr)
        return 3010
    except AiError as e:
        print(f"error: {e}", file=sys.stderr)
        if a.gui or sys.stderr is None:
            report_gui_error(str(e))  # started from a desktop icon: no console to read it in
        return 1
    except EOFError:
        print("\nerror: this needs answers typed in a terminal (or use the command-line options)", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
