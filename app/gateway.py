"""Gateway for YSSLabs: the one server every front-end talks to.

  /                 the web app (web/)
  /v1/*, /completion, /props, /lora-adapters, /slots, /health
                    proxied to llama-server (streams pass straight through; closing the
                    browser's connection cancels the generation)
  /api/*            status, profiles, profile switching, LoRA, chat history, sign-in, accounts

Sign-in (`[server] auth`): "accounts" (default) = users with passwords and optional two-step codes
(auth.py); "token" = the old single AI_TOKEN password; "off" = nobody signs in. With accounts, the
PC itself (a loopback client asking for localhost) counts as its owner when `trust_this_pc` is on,
so the desktop icon needs no typing; every other device signs in.

When another computer runs the AI (`[client] server`, chosen in Settings â†’ Server â†’ AI runs on),
this gateway relays /api and the engine paths to it with its saved password, so the app always
opens from this computer and the dropdown can switch back and forth.

Standard library only. Started by `aictl.py serve` (or `ai start ...`), which passes itself in
as `ctl` so this module reuses its config, engine and system helpers.
"""
from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import os
import platform
import re
import select
import socket
import sqlite3
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import auth  # noqa: E402  (next to this file; standard library only)
import atomic
import config_edit
import custom_tools
import sandbox
import tools
import websearch  # noqa: E402  (system tools: files and PowerShell, with approval)
import logs  # noqa: E402  (activity log and conversation log in data/logs)
import brainmap  # noqa: E402  (the network view: what the chats have in common)
import promptlib  # noqa: E402  (prompt templates, and what the profiles' prompts stand for)
import parking  # noqa: E402  (borrow from the model, or unload it, for a tool that has too little memory)
import projectmap  # noqa: E402  (what the assistant remembers about a project folder)
import memory  # noqa: E402  (long-term memory: a search index of chats, shared files and the activity log)
import notify  # noqa: E402  (phone notifications through ntfy when an answer finishes)
import voice  # noqa: E402  (talking to the assistant: speech to text with whisper.cpp on this PC)
import trainkit  # noqa: E402  (PyTorch for training, the build picked for this PC)
import training  # noqa: E402  (training models on this PC: trainer.py runs in its own process)
import chains  # noqa: E402  (saved chains of AI steps, and the settings for calling other AIs)
import lab  # noqa: E402  (Model Lab: presets, tests, suites, datasets)
import labpack  # noqa: E402  (the Lab's ready-made benchmark tests)
import testruns  # noqa: E402  (unattended test runs in isolated boxes)
import cad  # noqa: E402  (CAD models: making, opening and drawing them)
import showfiles  # noqa: E402  (showing the files a test or a chat made)
import wordstore  # noqa: E402  (words and rules people settled, for translating any language)
import makefile  # noqa: E402  (PDF, Word, Excel and PowerPoint from what an answer holds)
import testgen  # noqa: E402  (writing Lab tests with a model)
import gcal  # noqa: E402  (Google Calendar connector: encrypted sign-in, per-person access level and ask table)
import schedule  # noqa: E402  (tools on a timer: allowed on this PC, signed, checked again on every run)
import gmail  # noqa: E402  (Gmail: search, read, drafts, send; per-person access levels)
import models_safety  # noqa: E402  (is a model file safe, who made it)
import software  # noqa: E402  (Settings -> Software library: what each thing needs, installing it)
import models_lib  # noqa: E402  (Models page: installed models, the library, install from links, remove)
import switchqueue  # noqa: E402  (model and resource changes that wait until nothing uses the model)
import resources  # noqa: E402  (how much of the PC the model may use)
import pace  # noqa: E402  (speed, engines that stopped, what suits this PC)
import resourcectl  # noqa: E402  (changing that from the app, and Auto)
import runner  # noqa: E402  (answers that run on this PC, so the device that asked can go away)
import browser  # noqa: E402  (the isolated browser)
import browserkit  # noqa: E402  (what it needs, and installing it)
import livebrowser  # noqa: E402  (the live browser and the sandbox for the app being tried out)

# Requests that make the model work. After one is cancelled, the next waits for the engine to let go of it (settle):
# up to SETTLE_MAX seconds (llama-server checks between steps, and on a slow PC one step can take a minute), and
# only within SETTLE_AFTER seconds of the cancel.
GEN_PATHS = ("/v1/chat/completions", "/v1/completions", "/completion", "/chat/completions")
TOOLS_NEXT = re.compile(rb'"finish_reason"\s*:\s*"tool_calls"')
SETTLE_AFTER = 120.0
SETTLE_MAX = 180.0
SETTLE_POLL = 0.05

PROXY_PREFIXES = ("/v1/", "/completion", "/props", "/lora-adapters", "/slots", "/health", "/tokenize",
                  "/detokenize")
# Requests that change something -> (activity log kind, default action). The body's "action" wins.
AUDIT = {"/api/login": ("signin", "sign in"), "/api/logout": ("signin", "sign out"),
         "/api/account": ("access", "account"), "/api/users": ("access", "people"),
         "/api/profile": ("model", "switch"), "/api/tools/access": ("access", "folders"),
         "/api/chats/import": ("chats", "import"), "/api/logs/settings": ("system", "log settings"),
         "/api/config": ("model", "config"), "/api/tools/custom": ("access", "tools"),
         "/api/notify": ("system", "phone notifications"),
         "/api/calendar": ("access", "calendar"),
         "/api/schedules": ("access", "schedules"),
         "/api/gmail": ("access", "gmail"),
         "/api/projects": ("access", "project memory"),
         "/api/words": ("access", "words for translating"),
         "/api/templates": ("access", "templates"),
         "/api/models": ("model", "models"),
         "/api/tools/live/settings": ("system", "live browser settings"),
         "/api/tools/library": ("system", "software library"),
         "/api/voice": ("system", "voice"),
         "/api/training": ("training", "training")}
# These endpoints carry big texts (system prompts, scripts, headers that may hold keys): only these keys are logged.
AUDIT_KEYS = {"/api/config": ("kind", "name", "rename_from", "new", "backup", "link"),
              "/api/notify": ("on", "when", "min_seconds", "title", "errors", "server", "new_topic"),
              "/api/tools/custom": ("name", "old_name", "enabled", "kind"),
              "/api/gmail": ("level", "ask_every_send", "recipients", "user"),  # never the client secret
              "/api/models": ("name", "id", "link", "quant", "path", "profile", "freed_gb", "mode"),
              "/api/tools/library": ("action", "names", "function", "on"),
              "/api/templates": ("action", "id", "kind", "on", "name", "to", "folder"),
              "/api/words": ("action", "from", "to"),
              "/api/voice": ("action", "model", "threads"),
              "/api/training": ("action", "id", "name", "size", "way", "steps", "parent", "on")}
SERVER_KIND = {"use": "connection", "forget": "connection", "share": "connection", "link": "access",
               "setup": "model", "setup_cancel": "model",
               "load": "model", "unload": "model", "idle": "model", "shortcuts": "system", "shutdown": "system",
               "docker_setup": "system", "resources": "model", "adapt": "model"}
PAGE_ID = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
CHAT_ID =re.compile(r"^[a-z0-9-]{8,40}$")
SESSION_SECONDS = 30 * 86400
LOGIN_TRIES = 10  # failed logins per minute per address
MIME = {
    ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json", ".webmanifest": "application/manifest+json",
    ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".woff2": "font/woff2",
    ".wasm": "application/wasm", ".txt": "text/plain; charset=utf-8", ".md": "text/plain; charset=utf-8",
}
CSP = ("default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
       "script-src 'self' 'wasm-unsafe-eval'; worker-src 'self' blob:; connect-src 'self'; font-src 'self'; "
       "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")


def draw_csp(host: str) -> str:
    own = f"http://{host}/ https://{host}/" if re.fullmatch(r"[A-Za-z0-9.:\[\]_-]{1,255}", host or "") else "'none'"
    return (f"sandbox allow-scripts; default-src 'none'; script-src {own}; style-src 'unsafe-inline'; img-src data:; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'self'")


def _key_owner(person) -> bool:
    return not person or str(person).lower() == "owner"


class Gateway:
    def __init__(self, ctl, cfg: dict):
        self.ctl, self.cfg = ctl, cfg
        srv = cfg["server"]
        self.web = (ctl.ROOT / "web").resolve()
        # which version of the web app this gateway serves (the cache name in sw.js): open pages compare it on
        # every status poll and reload themselves when an update was installed (phones keep pages open for days)
        try:
            m = re.search(r'CACHE = "([^"]+)"', (self.web / "sw.js").read_text(encoding="utf-8"))
            self.app_build = m.group(1) if m else ""
        except OSError:
            self.app_build = ""
        self.token = ctl.access_token()
        self.mode = ctl.auth_mode(cfg)
        self.auth_required = self.mode == "accounts" or ctl.token_required(cfg)
        self.trust_local = bool(srv.get("trust_this_pc", True))
        self.accounts = auth.Accounts(ctl.dir_of(cfg, "data_dir", "server"), issuer=srv.get("name", "YSSLabs"))
        self.default_account()
        self.data_dir = ctl.dir_of(cfg, "data_dir", "server")
        self.tools_on = bool(srv.get("tools", True))
        self.tools_elevated = bool(srv.get("tools_elevated", False))  # allow commands while running as administrator
        self.tools_per_minute = max(1, int(srv.get("tools_per_minute", 30)))
        self.tool_runs: dict[str, list[float]] = {}  # person -> recent run times (a runaway loop stops here)
        # The live internet and the sandboxes ([server] web, search, searxng_url, sandbox_*; BRAVE_API_KEY in .env)
        ctl.apply_web_sandbox(cfg)
        # The assistant's own files are never reachable through a tool, whatever is shared.
        tools.protect(ctl.ROOT, getattr(ctl, "HOME", None), self.data_dir, cfg.get("_path"), ctl.ENV_FILE)
        tools.DATA_DIR = self.data_dir  # hand-made tools and per-tool settings (Settings â†’ Tools)
        self.activity = logs.ActivityLog(self.data_dir)
        self.live = livebrowser.Live(self.data_dir, cfg, ram=ctl.ram_info, blocked=tools.is_protected)
        self.parking = parking.Parking(self)   # a tool that needs more memory than is free
        sandbox.LENDER = self.parking.make_room
        browser.KIT = self.live.kit  # one installed browser for reading pages and for the live one
        tools.LIVE_ON = self.live.s["on"]
        self.chains = chains.Chains(self.data_dir)  # Settings -> Chains and helpers
        # Answers that keep going on this PC when the phone goes to sleep: a window-less browser page runs them
        self.runs = runner.Runs(base_url=lambda: f"http://127.0.0.1:{int(self.cfg['server'].get('port', 8080))}",
                                browser=getattr(ctl, "find_browser", lambda: None),
                                kill=getattr(ctl, "kill_pid", lambda pid: None))
        self.chats_dir = (ctl.dir_of(cfg, "data_dir", "server") / "chats") if srv.get("history", True) else None
        self.chat_log = logs.ChatLog(self.data_dir) if srv.get("chat_log", True) else None
        if self.chats_dir:
            self.chats_dir.mkdir(parents=True, exist_ok=True)
        # Long-term memory ([memory] in config.toml): indexed in the background, never in a request's path
        mcfg = cfg.get("memory") or {}
        self.memory = memory.Memory(self.data_dir / "memory", mcfg) if mcfg.get("on", True) else None
        tools.MEMORY_ON = bool(self.memory)
        tools.JS_CHECK = self.live.node.check_js
        # Google Calendar: the OAuth client comes from .env (GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET), never config.toml
        env = ctl.dotenv() if hasattr(ctl, "dotenv") else {}
        self.calendar = gcal.Calendar(self.data_dir,
                                      os.environ.get("GOOGLE_CLIENT_ID") or env.get("GOOGLE_CLIENT_ID", ""),
                                      os.environ.get("GOOGLE_CLIENT_SECRET") or env.get("GOOGLE_CLIENT_SECRET", ""))
        # Tools on a timer ([schedule] in config.toml): see schedule.py for every limit
        self.schedule = schedule.Scheduler(self.data_dir, cfg, runner=self.schedule_run)
        self.mem_pending: dict[str, tuple[str, Path]] = {}  # chat file -> (memory owner, path), indexed soon
        self.mem_cond = threading.Condition()
        self.mem_rebuilding: set[str] = set()
        self.mem_settle = 2.0  # seconds to let a burst of saves settle before indexing
        self.notifier = notify.Notifier(self.data_dir)  # Settings -> Phone notifications
        self.voice = voice.Voice(self.data_dir, ctl.HOME, ctl)  # Settings -> Voice (speech to text on this PC)
        # Training (Model Comparison & Training → Train a model): PyTorch only once a person picked Fast or Simple
        self.trainkit = trainkit.TrainKit(ctl.HOME, self.data_dir)
        self.training = training.Training(self, self.trainkit)
        # Settings -> Software library: the extra tools, Docker, voice and training, picked by a person
        self.library = software.Library(self.live.kits, self.voice, lambda: ctl.open_console(["docker", "setup"]),
                                        lambda start: sandbox.ensure_docker() if start else sandbox.status()["linux"]["ok"],
                                        lambda: any(p.is_file() for p in sandbox.docker_paths()) or sandbox.status()["linux"]["ok"],
                                        train=self.trainkit)
        # Gmail ([gmail] on; GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET in .env): each person connects their own
        self.gmail = gmail.Gmail(self.data_dir, *self.google_client(), on=bool((cfg.get("gmail") or {}).get("on", True)))
        self.max_body = int(srv.get("max_upload_mb", 25)) * 2**20
        self.cors = set(srv.get("cors_origins") or [])
        self.switch_lock = threading.Lock()
        self.switching: dict | None = None  # {"profile", "since", "error", "done"}
        self.store_lock = threading.Lock()
        self.setup_job: dict | None = None  # "Set up this PC to run the AI": download progress
        self.model_queue: list[str] = []  # Models page: downloads waiting for the one running
        self.setup_lock = threading.Lock()
        self.lab_run: "testruns.Run | None" = None  # the test run going now (one at a time)
        self.lab_lock = threading.Lock()
        self.shows = showfiles.Shows()  # addresses for looking at the files an AI made
        self.lab_gen = None  # the latest test generation (testgen.Job)
        self.fails: dict[str, list[float]] = {}
        self.summaries: dict[str, tuple[float, dict]] = {}
        self._props: tuple[object, dict] | None = None
        self._gpu: tuple[float, str | None] = (0.0, None)
        self._cpu: str | None = None
        # model in memory: activity tracking, idle unload, manual unload
        self.idle_minutes = float(cfg["engine"].get("idle_unload_minutes", 0) or 0)
        self.last_active = time.time()
        self.busy = 0
        self.busy_lock = threading.Lock()
        self.unloaded: dict | None = None  # {"reason": "idle"|"manual", "at": time}
        # requests to the model now passing through, and when one was last cancelled (see settle())
        self.gen_live = 0
        self.cancelled_at = 0.0
        self.queue = switchqueue.SwitchQueue(self)  # changes that wait until nothing uses the model
        self.res = resourcectl.Control(self)
        self.pace, self.guard = pace.Pace(), pace.Guard()
        self._advice: tuple[float, dict | None] = (0.0, None)
        self.model_check: dict | None = None  # the safety check going on, or how the last one ended
        self.auto_done: set[str] = set()      # models Auto already moved away from (once each, so it never goes in circles)
        self.streams: dict = {}  # live streams -> "has its browser gone?" check (which cancels it when it has)
        # serving: rebind when sharing changes, exit on shutdown
        self.server = None
        self.rebind = False
        self.exiting = False

    def reload_settings(self, cfg: dict) -> None:
        """Pick up a changed config/password (sharing switched on or off)."""
        self.cfg = cfg
        self.token = self.ctl.access_token()
        self.mode = self.ctl.auth_mode(cfg)
        self.auth_required = self.mode == "accounts" or self.ctl.token_required(cfg)
        self.trust_local = bool(cfg["server"].get("trust_this_pc", True))

    # ------------------------------------------------------------------ auth

    def session_value(self) -> str:
        exp = int(time.time()) + SESSION_SECONDS
        sig = hmac.new(self.token.encode(), str(exp).encode(), hashlib.sha256).hexdigest()
        return f"{exp}.{sig}"

    def valid_session(self, value: str) -> bool:
        try:
            exp, sig = value.split(".", 1)
            if int(exp) < time.time():
                return False
        except ValueError:
            return False
        want = hmac.new(self.token.encode(), exp.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, want)

    def default_account(self) -> None:
        """First start: make the owner's account from AI_ADMIN_USER / AI_ADMIN_PASSWORD in .env, if both are set
        (the installer can fill them in). Never touches existing accounts. The password stays only in .env."""
        if self.mode != "accounts" or self.accounts.has_users():
            return
        env = self.ctl.dotenv()
        name = os.environ.get("AI_ADMIN_USER") or env.get("AI_ADMIN_USER", "")
        pw = os.environ.get("AI_ADMIN_PASSWORD") or env.get("AI_ADMIN_PASSWORD", "")
        if not (name and pw):
            return
        try:
            self.accounts.add_user(name, pw, role="admin", tools="this_pc", owner=True)
            print(f"made the owner's account {name} from .env", flush=True)
        except auth.AuthError as e:
            print(f"couldn't make the account from .env (AI_ADMIN_USER / AI_ADMIN_PASSWORD): {e.message}", flush=True)

    LEGACY = {"name": "owner", "role": "admin", "tools": "this_pc", "owner": True, "via": "password"}

    def identify(self, headers, local: bool) -> dict | None:
        """Who is asking: {"name", "role", "tools", "owner", "via"}, or None (must sign in).
        `local` = a loopback client that addressed this PC by a localhost name (not DNS rebinding)."""
        if not self.auth_required:
            return {**self.LEGACY, "tools": "this_pc" if local else "none", "via": "open"}
        bearer = headers.get("Authorization", "")
        bearer = bearer[7:].strip() if bearer.startswith("Bearer ") else ""
        cookie = ""
        for part in headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "ai_session":
                cookie = v
        if self.token and bearer and hmac.compare_digest(bearer.encode(), self.token.encode()):
            return dict(self.LEGACY)  # the old shared password (AI_TOKEN): other PCs and phones set up before accounts
        if self.mode == "token":
            return dict(self.LEGACY) if cookie and self.valid_session(cookie) else None
        if bearer:
            u = self.accounts.token_user(bearer)
            return self.who(u, "token") if u else None
        if cookie:
            if self.token and self.valid_session(cookie):
                return dict(self.LEGACY)  # signed in with the old shared password
            u = self.accounts.session_user(cookie)
            if u:
                return self.who(u, "session")
        if local:
            owner = self.accounts.owner()
            if not owner:  # first run: only the PC itself may make the owner's account
                return {"name": None, "role": "admin", "tools": "none", "owner": True, "via": "setup"}
            if self.trust_local:
                return self.who(owner, "this_pc")
        return None

    def runner_who(self, run: dict) -> dict | None:
        """The person a runner page acts for, with the trust of the device that started the run."""
        if not self.auth_required:
            return {**self.LEGACY, "tools": "this_pc" if run["local"] else "none", "via": "runner", "run": run["id"]}
        u = self.accounts.get(run["person"]) if run["person"] else None
        if u and not u.get("disabled"):
            return {**self.who(u, "runner"), "run": run["id"]}
        if not u and _key_owner(run["person"]) and (self.mode == "token" or self.token):
            return {**self.LEGACY, "via": "runner", "run": run["id"]}
        return None

    @staticmethod
    def who(u: dict, via: str) -> dict:
        return {"name": u["name"], "role": u["role"], "tools": u.get("tools", "none"),
                "owner": bool(u.get("owner")), "via": via, "mfa": u.get("mfa", False)}

    def user_chats(self, who: dict) -> Path:
        """The owner keeps the original chats folder; everyone else gets their own."""
        if who.get("owner") or not who.get("name"):
            return self.chats_dir
        d = self.chats_dir / "users" / who["name"].lower()
        d.mkdir(parents=True, exist_ok=True)
        return d

    def login_allowed(self, ip: str) -> bool:
        now = time.time()
        recent = [t for t in self.fails.get(ip, []) if now - t < 60]
        self.fails[ip] = recent
        return len(recent) < LOGIN_TRIES

    # ------------------------------------------------------------------ system tools

    def tools_allowed(self, who: dict | None, local: bool) -> tuple[bool, str]:
        """May this person run tools here? Checked on every run, never only in the app."""
        if not self.tools_on:
            return False, "tools are turned off on this PC ([server] tools = false in config.toml)"
        perm = (who or {}).get("tools", "none")
        if not who or who.get("via") == "setup" or perm == "none":
            return False, "your account isn't allowed to use tools here (an admin can change it under People)"
        if perm == "this_pc" and not local:
            return False, "your account may only use tools when signed in on this PC itself (an admin can allow other devices)"
        return True, ""

    def tool_scope(self, who: dict | None) -> "tools.Scope":
        """The folders this person shared with the assistant on this PC, or the whole PC."""
        return tools.Scope.from_dict(tools.access_for(self.data_dir, (who or {}).get("name") or "owner"))

    def google_client(self) -> tuple[str, str]:
        env = self.ctl.dotenv()
        return (os.environ.get("GOOGLE_CLIENT_ID") or env.get("GOOGLE_CLIENT_ID", ""),
                os.environ.get("GOOGLE_CLIENT_SECRET") or env.get("GOOGLE_CLIENT_SECRET", ""))

    def tools_info(self, who: dict | None, local: bool) -> dict:
        ok, why = self.tools_allowed(who, local)
        access = tools.access_for(self.data_dir, (who or {}).get("name") or "owner")
        person = (who or {}).get("name") or "owner"
        call = self.call_defs(who)
        return {"allowed": ok, "reason": why, "host": platform.node(),
                **({"call_tools": call, "call_default": self.call_default()} if call else {}),  # only when calling other AIs is on
                "os": f"{platform.system()} {platform.release()}",
                "home": str(tools.home()), "desktop": str(tools.desktop()), "shell": tools.SHELL,
                "access": access, "can_change_access": bool(ok and local),
                "suggested": [str(p) for p in (tools.desktop(), tools.home() / "Documents", tools.home() / "Downloads")
                              if p.is_dir()],
                "web": {"on": tools.WEB_ON, "provider": websearch.provider(), "name": websearch.NAMES[websearch.provider()]},
                "sandbox": sandbox.status() if ok else {},
                "tools": tools.on_call(tools.definitions(tools.Scope.from_dict(access))
                                       + schedule.definitions(self.schedule.s["on"]) + self.cal_defs(who, local)
                                       + self.gmail.definitions(person)) if ok else [],
                # tools that only reach the person's own things (memory, their calendar): offered even without
                # system-tool permission; each has its own permission
                "memory_tools": tools.on_call((tools.memory_definitions() if self.memory else []) + self.cal_defs(who, local)),
                "calendar": self.cal_summary(who, local),
                "gmail": self.gmail.settings(person)}

    # ------------------------------------------------------------------ chains and calling other AIs (chains.py)

    def call_defs(self, who: dict | None) -> list[dict]:
        """ask_model, run_chain and save_chain (answered by the app). Never a reason for the tools list to fail."""
        try:
            state = self.chains.load()
            if not state["calls"]["on"]:
                return []
            info = self.profiles()
        except (chains.ChainError, self.ctl.AiError, OSError) as e:
            print(f"chains: {e}", flush=True)
            return []
        usable = {n: p["description"] for n, p in info["profiles"].items()
                  if (info["models"].get(p["model"]) or {}).get("downloaded")}
        return tools.call_definitions(state["calls"], state["chains"], usable, (who or {}).get("role") == "admin")

    def call_default(self) -> bool:
        """Whether a chat starts with sub-agents (ask_model) on; each chat can switch them itself."""
        try:
            return bool(self.chains.load()["calls"].get("default"))
        except (chains.ChainError, OSError):
            return False

    def chains_view(self, state: dict, who: dict | None) -> dict:
        try:
            info = self.profiles()
        except (self.ctl.AiError, OSError):
            info = None  # config.toml can't be read right now: the chains still show
        return chains.view(state, (who or {}).get("role") == "admin", info)

    # ------------------------------------------------------------------ Google Calendar

    @staticmethod
    def cal_person(who: dict | None) -> tuple[str, bool]:
        """Whose calendar settings: the owner (any sign-in) shares one, everyone else has their own."""
        who = who or {}
        owner = bool(who.get("owner")) or not who.get("name")
        return ("owner" if owner else str(who["name"])), owner

    def cal_allowed(self, who: dict | None, local: bool) -> tuple[bool, str]:
        """May this person use the calendar tools from where they are? Checked on every call."""
        if not who or who.get("via") == "setup":
            return False, "sign in first"
        person, owner = self.cal_person(who)
        s = self.calendar.settings(person, owner)
        if s["use"] == "off":
            return False, "Google Calendar is off for this account (Settings â†’ Google Calendar)"
        if s["use"] == "this_pc" and not local:
            return False, "Google Calendar may only be used on the PC that runs the assistant (Settings â†’ Google Calendar)"
        return True, ""

    def google_other(self, who: dict | None, leaving: str) -> str:
        """Gmail and Google Calendar share one Google OAuth client, and Google's revoke cancels the whole grant
        for that client and account. So disconnecting one revokes at Google only when the other isn't still
        connected for the same person; returns the other's name ("gmail" / "calendar") when it is."""
        try:
            if leaving == "gmail" and self.calendar.connected(self.cal_person(who)[0]):
                return "calendar"
            if leaving == "calendar" and self.gmail.connected((who or {}).get("name") or "owner"):
                return "gmail"
        except (OSError, ValueError):
            pass
        return ""

    def cal_defs(self, who: dict | None, local: bool) -> list[dict]:
        try:
            ok, _ = self.cal_allowed(who, local)
            person, owner = self.cal_person(who)
            if not ok or not self.calendar.configured or not self.calendar.status(person, owner)["connected"]:
                return []
            return gcal.definitions(self.calendar.settings(person, owner)["access"])
        except gcal.CalendarError:
            return []

    def cal_summary(self, who: dict | None, local: bool) -> dict:
        ok, why = self.cal_allowed(who, local)
        person, owner = self.cal_person(who)
        st = self.calendar.status(person, owner)
        return {"allowed": ok, "reason": why, "connected": st["connected"], "access": st["access"]}

    RISK_ORDER = {"low": 0, "medium": 1, "high": 2}

    def schedule_check(self, tool: str, args: dict) -> tuple[bool, dict, str | None]:
        """What schedule.py needs to know about one action: (known, risk, hand-made kind)."""
        if not tools.known(tool) or tool in tools.MEMORY_TOOLS:
            return tool in tools.SPECS, {"risk": "low", "reasons": []}, None
        off = tools.disabled_reason(tool)
        if off:
            raise schedule.ScheduleError(off)
        t = tools.custom(tool)
        return True, tools.assess(tool, args), (t or {}).get("kind")

    def schedule_run(self, job: dict) -> dict:
        """One scheduled run, checked again as if it were new: the account, its tool permission, the prompt
        mode, the tool, the risk (never higher than when it was allowed), the folders (tools.run checks the
        scope) and the rate limit. Logged like every action, with how = "schedule"."""
        person, tool, args = job["person"], job["tool"], job["args"]
        who = self.accounts.get(person)
        if self.mode == "accounts" and (not who or who.get("disabled")):
            return {"ok": False, "output": "", "pause": f"the account {person} no longer exists or is disabled"}
        who = who or {"name": person, "role": "admin", "tools": "all"}
        if not self.tools_on:
            return {"ok": False, "output": "", "skip": "tools are turned off on this PC"}
        if who.get("tools", "none") == "none":
            return {"ok": False, "output": "", "pause": f"{person} may no longer use tools here"}
        access = tools.access_for(self.data_dir, person)
        if access["prompt_mode"] == "strict":
            return {"ok": False, "output": "", "skip": "Strict Prompt is on, so nothing runs without asking"}
        try:
            known, risk, kind = self.schedule_check(tool, args)
        except schedule.ScheduleError as e:
            return {"ok": False, "output": "", "pause": str(e)}
        why = schedule.schedulable(tool, args, known=known, risk=risk, custom_kind=kind, s=self.schedule.s)
        if why:
            return {"ok": False, "output": "", "pause": why}
        if self.RISK_ORDER.get(risk["risk"], 2) > self.RISK_ORDER.get(job.get("risk"), 0):
            return {"ok": False, "output": "", "pause": f"it is now {risk['risk']} risk (it was {job.get('risk')} "
                    "when you allowed it): " + "; ".join(risk.get("reasons") or [])}
        if not self.tool_rate_ok(who):
            self.tools_log(who, "schedule", tool, args, {"ok": False, "blocked": "rate_limit"}, 0, True, risk["risk"], "schedule")
            return {"ok": False, "output": "", "skip": "too many actions this minute"}
        t0 = time.monotonic()
        res = tools.run(tool, args, data_dir=self.data_dir, run_id=f"sched-{job['id']}", scope=self.tool_scope(who),
                        allow_elevated=self.tools_elevated, read_max=self.read_max() if tool == "read_file" else 0)
        ms = int((time.monotonic() - t0) * 1000)
        self.tools_log(who, "schedule", tool, args, {**res, "schedule": job["id"]}, ms, True, risk["risk"], "schedule")
        return res

    def tools_log(self, who: dict, ip: str, name: str, args: dict, res: dict, ms: int, approved: bool,
                  risk: str = "", how: str = "") -> None:
        """One action in the activity log (what ran, never what it printed). `how`: why it could run:
        asked (the person allowed it), chat / forever (a saved rule), mode (the prompt mode doesn't ask)."""
        self.activity.add("tool", name, who or {}, ip, ok=bool(res.get("ok")), tool=name, args=args or {},
                          approved=approved, ms=ms, exit_code=res.get("exit_code"), **({"how": how} if how else {}),
                          output_chars=len(res.get("output") or ""), **({"risk": risk} if risk else {}),
                          **({"blocked": res["blocked"]} if res.get("blocked") else {}),
                          **({"schedule": res["schedule"]} if res.get("schedule") else {}))

    def tool_rate_ok(self, who: dict | None) -> bool:
        """At most tools_per_minute actions per person per minute."""
        key = (who or {}).get("name") or "owner"
        now = time.monotonic()
        recent = [t for t in self.tool_runs.get(key, []) if now - t < 60]
        ok = len(recent) < self.tools_per_minute
        if ok:
            recent.append(now)
        self.tool_runs[key] = recent
        return ok

    def tools_history(self, who: dict, limit: int = 200) -> list[dict]:
        return self.activity.read(who, kind="tool", limit=limit)

    def log_chat(self, chat: dict, who: dict | None) -> None:
        """Add a saved chat's new or changed messages to the conversation log. Never breaks a save."""
        if not self.chat_log:
            return
        try:
            self.chat_log.record(chat, (who or {}).get("name") or "owner")
        except (OSError, ValueError, TypeError) as e:
            print(f"conversation log: {e}", flush=True)

    def logs_info(self, who: dict | None) -> dict:
        admin = (who or {}).get("role") == "admin"
        return {"chat_log": bool(self.chat_log), "history": bool(self.chats_dir), "can_change": admin,
                "chat_log_bytes": self.chat_log.size() if self.chat_log else 0, "kinds": list(logs.ActivityLog.KINDS)}

    def set_chat_log(self, on: bool) -> None:
        self.ctl.set_config_value(self.cfg["_path"], "server", "chat_log", bool(on))
        self.cfg["server"]["chat_log"] = bool(on)
        self.chat_log = logs.ChatLog(self.data_dir) if on else None

    # ------------------------------------------------------------------ long-term memory

    @staticmethod
    def mem_user(who: dict | None) -> str:
        """Whose memory: the owner (with any sign-in: account, old password, no password) shares one, like the
        chats folder; everyone else has their own."""
        who = who or {}
        return "owner" if who.get("owner") or not who.get("name") else str(who["name"])

    def mem_names(self, who: dict | None) -> set[str]:
        """The names this person's entries carry in the activity log."""
        if self.mem_user(who) != "owner":
            return {str(who["name"])}
        o = self.accounts.owner() if self.mode == "accounts" else None
        return {"owner", *([o["name"]] if o else []), *([who["name"]] if (who or {}).get("name") else [])}

    def mem_people(self) -> list[dict]:
        """Everyone who has memory here, as who-dicts (for the background refresh)."""
        out = [dict(self.LEGACY)]
        if self.mode == "accounts":
            out += [self.who(u, "memory") for u in self.accounts.list_users() if not u.get("disabled") and not u.get("owner")]
        return out

    def memory_soon(self, who: dict | None, path: Path) -> None:
        """Re-index a saved chat in a moment (a chat is saved many times while an answer is written)."""
        if not self.memory:
            return
        with self.mem_cond:
            self.mem_pending[str(path)] = (self.mem_user(who), path)
            self.mem_cond.notify()

    def memory_worker(self) -> None:
        while not self.exiting:
            with self.mem_cond:
                while not self.mem_pending and not self.exiting:
                    self.mem_cond.wait(5)
            time.sleep(self.mem_settle)
            with self.mem_cond:
                jobs, self.mem_pending = list(self.mem_pending.values()), {}
            for user, path in jobs:
                try:
                    chat = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
                    if chat:
                        self.memory.index_chat(user, chat)
                    else:
                        self.memory.drop_source(user, "chat", path.stem)
                except (OSError, ValueError, memory.sqlite3.Error) as e:
                    print(f"memory: {e}", flush=True)

    def memory_refresh(self, who: dict | None, chats: bool = False) -> dict:
        """Bring one person's memory up to date: shared files, the activity log, and (chats=True) every chat."""
        m, user, out = self.memory, self.mem_user(who), {}
        if chats and self.chats_dir:
            base = self.user_chats(who or {})
            n = 0
            for p in base.glob("*.json"):
                try:
                    n += bool(m.index_chat(user, json.loads(p.read_text(encoding="utf-8"))))
                except (OSError, ValueError):
                    continue
            out["chats"] = n
        perm = (who or {}).get("tools", "none")
        scope = self.tool_scope(who)
        if perm != "none" and scope.folders and not scope.everywhere:
            out["files"] = m.scan_files(user, [str(f) for f in scope.folders],
                                        lambda p: scope.allows(p) and not tools.is_protected(p))
        names = self.mem_names(who)
        entries = [e for e in self.activity.read(None, limit=20000) if e.get("user") in names and e.get("kind") != "memory"]
        out["activity"] = m.index_activity(user, entries)
        return out

    def memory_rebuild(self, who: dict | None) -> None:
        """Empty the index and read everything again (forgotten things stay forgotten)."""
        user = self.mem_user(who)
        if user in self.mem_rebuilding:
            return
        self.mem_rebuilding.add(user)
        try:
            self.memory.clear_index(user)
            self.memory_refresh(who, chats=True)
        finally:
            self.mem_rebuilding.discard(user)

    def memory_watch(self) -> None:
        """Every 10 minutes: shared files and new activity for everyone. The first time, also every saved chat."""
        time.sleep(20)
        while not self.exiting and self.memory:
            for who in self.mem_people():
                try:
                    if not self.memory.prefs(self.mem_user(who))["on"]:
                        continue
                    first = not self.memory.get(self.mem_user(who), "indexed_at")
                    self.memory_refresh(who, chats=first)
                    if first:
                        self.memory.put(self.mem_user(who), indexed_at=time.time())
                except (OSError, ValueError, memory.sqlite3.Error) as e:
                    print(f"memory: {e}", flush=True)
            for _ in range(600):
                if self.exiting:
                    return
                time.sleep(1)

    def trash_chats(self, who: dict | None, ids: list[str]) -> int:
        """Move chats to data/chat-trash/<date>/<person>/ (restorable: copy them back into the chats folder)."""
        if not self.chats_dir or not ids:
            return 0
        dest = self.data_dir / "chat-trash" / time.strftime("%Y-%m-%d") / memory.safe_name(self.mem_user(who))
        with self.store_lock:
            moved = memory.trash_chats(self.user_chats(who or {}), dest, ids)
            for p in moved:
                self.summaries.pop(str(p), None)
        return len(moved)

    def project_ok(self, who: dict | None):
        """May project memory look at this path? The person's own shared folders, never the assistant's own files."""
        scope = self.tool_scope(who)
        return lambda p: scope.allows(p) and not tools.is_protected(p)

    def project_note(self, who: dict | None, args: dict) -> dict:
        try:
            p = tools.resolve(str(args.get("path") or ""))
            root = projectmap.root_of(str(self.tool_scope(who).check(p)), self.project_ok(who))
            if not root:
                raise projectmap.ProjectError("that isn't in a project folder")
            return {"ok": True, "output": projectmap.remark(self.data_dir, (who or {}).get("name") or "owner", root, args.get("text")), "truncated": False}
        except (projectmap.ProjectError, tools.ToolError, OSError) as e:
            return {"ok": False, "output": f"Error: {e}", "truncated": False}

    def memory_tool(self, who: dict | None, name: str, args: dict, approved: bool) -> dict:
        """search_memory and forget_memory: answered here, on the person's own memory."""
        user = self.mem_user(who)
        if not self.memory:
            return {"ok": False, "output": "Memory is turned off on this PC.", "truncated": False}
        if name == "search_memory":
            q = str(args.get("query") or "").strip()
            if not q:
                return {"ok": False, "output": "Error: give the words to look for (query).", "truncated": False}
            kind = args.get("kind") if args.get("kind") in memory.KINDS else None
            limit = max(1, min(int(args.get("limit") or 8) if str(args.get("limit") or "").isdigit() else 8, 20))
            res = self.memory.search(user, {"query": q, "kind": kind}, limit=limit)
            if not res["items"]:
                return {"ok": True, "output": f"Nothing in memory matches {q!r}.", "truncated": False}
            lines = [f"{res['total']} match(es) for {q!r}, best first (from memory: may be outdated; ids are for forget_memory):"]
            for it in res["items"]:
                when = time.strftime("%Y-%m-%d", time.localtime(it["created"] or 0))
                where = {"chat": f'chat "{it["title"]}"', "file": f"file {it['source']}", "activity": it["title"]}[it["kind"]]
                lines.append(f"#{it['id']} Â· {where} Â· {when}: {memory.plain(it['snippet'])}")
            return {"ok": True, "output": "\n".join(lines), "truncated": res["total"] > len(res["items"])}
        if name == "forget_memory":
            if not approved:
                return {"ok": False, "output": "Error: forgetting needs the person's Allow.", "truncated": False}
            ids = [i for i in (args.get("ids") or []) if str(i).isdigit()] if isinstance(args.get("ids"), list) else []
            q = str(args.get("query") or "").strip()
            if not ids and not q:
                return {"ok": False, "output": "Error: give the ids (from search_memory) or the words to forget.", "truncated": False}
            res = self.memory.forget(user, ids=ids) if ids else self.memory.forget(user, f={"query": q})
            self.activity.add("memory", "forget", who or {}, "", count=res["count"], by="assistant",
                              filter={"ids": len(ids)} if ids else {"query": q[:80]})
            return {"ok": True, "output": f"Forgot {res['count']} item(s). The chats themselves were not deleted.",
                    "truncated": False}
        return {"ok": False, "output": f"unknown tool {name!r}", "truncated": False}

    def memory_info(self, who: dict | None) -> dict:
        if not self.memory:
            return {"on_here": False}
        user = self.mem_user(who)
        return {"on_here": True, "rebuilding": user in self.mem_rebuilding, **self.memory.stats(user),
                "recall_snippets": self.memory.settings["recall_snippets"], "recall_chars": self.memory.settings["recall_chars"]}

    # ------------------------------------------------------------------ relay to another computer

    @property
    def relay(self) -> bool:
        return self.ctl.is_remote(self.cfg)

    def relay_name(self) -> str:
        url = self.ctl.gateway_url(self.cfg)
        return next((x.get("name") or url for x in self.ctl.saved_servers(self.cfg) if x["url"] == url), url)

    def relay_conn(self, timeout: float):
        u = urlsplit(self.ctl.gateway_url(self.cfg))
        cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
        return cls(u.hostname, u.port or (443 if u.scheme == "https" else 80), timeout=timeout)

    def relay_headers(self) -> dict:
        tok = self.ctl.remote_token(self.cfg)
        return {"Authorization": f"Bearer {tok}"} if tok else {}

    def relay_json(self, method: str, path: str, body=None, timeout: float = 8) -> tuple[int, dict]:
        conn = self.relay_conn(timeout)
        try:
            conn.request(method, path, body=None if body is None else json.dumps(body).encode(),
                         headers={"Content-Type": "application/json", **self.relay_headers()})
            r = conn.getresponse()
            raw = r.read()
            try:
                return r.status, json.loads(raw) if raw else {}
            except ValueError:
                return 502, {"error": {"code": "bad_upstream", "message": "the other PC didn't answer like the assistant"}}
        finally:
            conn.close()

    def server_info(self, local: bool) -> dict:
        """Settings â†’ Server: this computer's sharing, or the other computer's settings, plus the dropdown."""
        if self.relay:
            try:
                code, info = self.relay_json("GET", "/api/server")
                if code != 200:
                    info = {"error": (info.get("error") or {}).get("message") or f"the other PC answered {code}"}
            except OSError as e:
                info = {"error": f"can't reach {self.relay_name()} ({e.__class__.__name__})"}
            info.update(local=False, sharing=False)  # sharing and shutting down belong to that PC
            info.pop("link", None)
        else:
            info = self.share_info(local)
        if local:  # only this PC may choose (and sees the saved list)
            info["choices"] = self.ctl.server_choices(self.cfg)
            info["setup"] = self.setup_status()
            try:  # can this PC run the AI itself? (engine and default model present; no internet needed)
                cfg = self.ctl.load_config(self.cfg["_path"])
                m = cfg["profiles"][cfg["engine"]["default_profile"]]["model"]
                info["host_ready"] = self.ctl.has_engine(cfg) and self.ctl.local_model_file(cfg, cfg["models"][m]) is not None
            except (self.ctl.AiError, KeyError, OSError):
                info["host_ready"] = False
        return info

    # ------------------------------------------------------------------ set up this PC to run the AI

    def setup_status(self) -> dict | None:
        j = self.setup_job
        if not j:
            return None
        out = {k: v for k, v in j.items() if k != "cancel"}
        if out.get("state") == "done" and "vc_runtime_missing" in out:
            out["vc_runtime_missing"] = self.ctl.missing_vc_runtime()  # live: the hint goes once it's installed
        return out

    def start_setup(self, model: str, use_after: bool, who: dict | None, replaces: str = "") -> tuple[int, dict]:
        """Download the engine (if missing) and a model in the background, then (optionally) let this PC
        run the AI. Progress: /api/server -> setup. One at a time; Stop keeps what's downloaded (it resumes)."""
        if model not in self.cfg["models"]:
            return 400, {"error": {"code": "unknown_model", "message": f"unknown model '{model}'"}}
        with self.setup_lock:
            if self.setup_job and self.setup_job["state"] == "running":
                return 409, {"error": {"code": "busy", "message": "a setup is already running"}}
            self.setup_job = {"state": "running", "model": model, "step": "check", "file": "", "done": 0, "total": 0,
                              "rate": 0, "phase": "", "error": "", "started": time.time(), "cancel": False}
        threading.Thread(target=self._setup_run, args=(model, use_after, who, replaces), daemon=True).start()
        return 202, {"ok": True, "setup": self.setup_status()}

    def cancel_setup(self) -> tuple[int, dict]:
        if self.setup_job and self.setup_job["state"] == "running":
            self.setup_job["cancel"] = True
        return 200, {"ok": True, "setup": self.setup_status()}

    def _setup_run(self, model: str, use_after: bool, who: dict | None, replaces: str = "") -> None:
        job = self.setup_job

        def progress(p: dict) -> bool:
            job.update(p)
            return not job["cancel"]

        try:
            cfg = self.ctl.load_config(self.cfg["_path"])
            if not self.ctl.has_engine(cfg):  # also with runtime = "docker" and no Docker: it switches to native
                job["step"] = "engine"
                cfg = self.ctl.cmd_engine_install(cfg, on_progress=progress)
            job.update(step="model", file="", done=0, total=0, rate=0)
            self.ctl.cmd_pull(cfg, model, on_progress=progress)
            self.check_download(cfg, model, job, progress)
            # a fresh Windows has no Visual C++ runtime: say so where the person sees setup finish, not only in a console
            job.update(step="done", state="done", phase="", vc_runtime_missing=self.ctl.missing_vc_runtime(),
                       vc_runtime_url=self.ctl.VCREDIST_URL)
            cfg = self.ctl.load_config(self.cfg["_path"])
            if replaces and replaces != model and replaces in cfg["models"]:
                cfg = self.ctl.repoint(cfg, replaces, model)
            if use_after:
                cfg = self.ctl.fit_by_default(cfg)
                self.reload_settings(cfg)
                if self.ctl.is_remote(cfg):
                    self.use_server({"server": "local"})
                prof = next((p for p, v in cfg["profiles"].items() if v.get("model") == model
                             and p == cfg["engine"]["default_profile"]), None) \
                    or next((p for p, v in cfg["profiles"].items() if v.get("model") == model), None)
                if prof:
                    job["profile"] = prof
                    if replaces and self.reloads(prof):  # asked for because this model is too much: an answer waits and goes on
                        self.revive("restart", prof)
                    elif self.reloads(prof):  # never under someone's answer
                        person = (who or {}).get("name") or "owner"
                        self.queue_switch(prof, f"{person}|setup", person)
                    else:
                        self.start_switch(prof)
            self.activity.add("model", "setup done", who, "", model=model, profile=job.get("profile"))
        except Exception as e:  # noqa: BLE001  (shown in the app; the job must never die silently)
            job.update(state="stopped" if job["cancel"] else "error", error=str(e))
            self.activity.add("model", "setup " + job["state"], who, "", ok=False, model=model, error=str(e))
        self._next_download(who)

    # ---- is a model file safe? (models_safety.py)

    def check_download(self, cfg: dict, model: str, job: dict, progress) -> None:
        """Right after a download, before anything loads it. Something unsafe ends the setup; the file stays where it is."""
        job.update(phase="safety", file="", done=0, total=0, rate=0)
        rec = self.safety_check(cfg, model, hashed=self.ctl.model_source(cfg["models"][model])[0] != "url",
                                step=lambda **k: progress({"phase": "safety", "file": k.get("text", "")}))
        if rec and rec["level"] == "bad":
            why = "; ".join(r["text"] for r in rec["checks"] if r["ok"] is False)
            raise self.ctl.AiError(f"it was downloaded, but the safety check found a problem, so it won't be loaded: {why}. "
                                   "Settings → Models has the details; you can delete it there.")

    def safety_check(self, cfg: dict, model: str, hashed: bool, step) -> dict | None:
        rec = models_safety.check(self.ctl, cfg, model, models_lib.own_files(self.ctl, cfg, cfg["models"][model]),
                                  cat=models_lib.load_catalog(self.ctl.ROOT), hashed=hashed, step=step)
        if rec:
            models_safety.save(self.data_dir, model, rec)
        return rec

    def start_check(self, name: str, who: dict | None) -> None:
        cfg = self.ctl.load_config(self.cfg["_path"])
        if name not in cfg["models"]:
            raise models_lib.ModelsError(f"there's no model called '{name}'")
        if name == self.downloading():
            raise models_lib.ModelsError("it is still downloading; it is checked by itself afterwards")
        if self.ctl.local_model_file(cfg, cfg["models"][name]) is None:
            raise models_lib.ModelsError("it isn't downloaded, so there is nothing to check")
        with self.setup_lock:
            if self.model_check and self.model_check["state"] == "running":
                raise models_lib.ModelsError(f"{self.model_check['model']} is being checked right now")
            job = self.model_check = {"state": "running", "model": name, "text": "Starting", "done": 0, "total": 0, "cancel": False,
                                      "started": time.time(), "error": ""}

        def step(**k) -> bool:
            job.update(k)
            return not job["cancel"]

        def run():
            try:
                rec = self.safety_check(cfg, name, False, step)
                job.update(state="done", level=rec["level"] if rec else "note")
                self.activity.add("model", "safety check", who, "", ok=job["level"] != "bad", model=name, result=job["level"])
            except Exception as e:  # noqa: BLE001  (shown on the page)
                job.update(state="stopped" if job["cancel"] else "error", error=str(e))
        threading.Thread(target=run, daemon=True, name="model-check").start()

    # ---- Auto: a better model for this PC (models_lib.pick)

    AUTO = ("offer", "switch", "off")

    def auto_mode(self) -> str:
        try:
            m = json.loads((Path(self.data_dir) / "model-auto.json").read_text(encoding="utf-8")).get("mode")
        except (OSError, ValueError, AttributeError):
            m = None
        return m if m in self.AUTO else "offer"

    def set_auto(self, mode: str) -> None:
        if mode not in self.AUTO:
            raise models_lib.ModelsError("Auto can offer, switch or be off")
        path = Path(self.data_dir) / "model-auto.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"mode": mode}), encoding="utf-8")
        atomic.replace(tmp, path)
        self.auto_done.clear()
        self._advice = (0.0, None)

    def better_model(self, cfg: dict, name: str, need: float | None) -> dict | None:
        """The library's pick that needs less than this one, for the advice: {"id", "name", "size_gb", "have", "listed_as"}."""
        rows = models_lib.installed(self.ctl, cfg)["models"]
        e = models_lib.pick(models_lib.load_catalog(self.ctl.ROOT), models_lib.machine(self.ctl, cfg), "everyday", rows,
                            skip=(name,), lighter_than=need)
        return {k: e.get(k) for k in ("id", "name", "size_gb", "have", "listed_as")} if e else None

    def is_dense(self, cfg: dict, name: str, size: float | None) -> bool:
        """Is this a model whose every word needs all of it, too big for the graphics card?"""
        src, ref = self.ctl.model_source(cfg["models"][name])
        e = models_lib.entry_of(models_lib.load_catalog(self.ctl.ROOT),
                                {"source": src, "ref": ref, "quant": cfg["models"][name].get("quant"), "have": True})
        return models_lib.fit(size, e or models_lib.guess_shape(f"{ref}-{name}"), models_lib.machine(self.ctl, cfg), True)["level"] == "slow"

    def profile_for(self, model: str) -> str:
        """The profile that uses this model; a new one with the model's name when there is none."""
        cfg = self.ctl.load_config(self.cfg["_path"])
        have = [p for p, v in cfg["profiles"].items() if v.get("model") == model]
        if have:
            return cfg["engine"]["default_profile"] if cfg["engine"]["default_profile"] in have else have[0]
        name, n = model, 2
        while name in cfg["profiles"]:
            name, n = f"{model[:36]}-{n}", n + 1
        config_edit.save(Path(cfg["_path"]), self.data_dir, "profiles", name,
                         {"model": model, "description": f"{model} (picked on the Models page)"}, new=True)
        self.reload_settings(self.ctl.load_config(cfg["_path"]))
        return name

    def auto_look(self) -> None:
        """Auto set to "switch": move to a better model that is already on this PC, once nobody is using the model."""
        if self.auto_mode() != "switch" or self.switch_busy():
            return
        a = self.advice()
        if not a or a["now"] in self.auto_done or a["do"] not in ("model", "library"):
            return
        to = a["model"] if a["do"] == "model" and a.get("have") else (a.get("pick") or {}).get("listed_as") if (a.get("pick") or {}).get("have") else None
        if to:
            self.auto_done.add(a["now"])
            self.activity.add("model", "auto switch", None, "", model=to, instead_of=a["now"], why=a["kind"])
            self.queue_switch(self.profile_for(to), "auto|models", "Auto")

    def use_server(self, data: dict) -> tuple[int, dict]:
        """The "AI runs on" dropdown: `local`, a saved computer, or a new one (link/address + password)."""
        was_sharing = self.ctl.is_sharing(self.cfg)
        token = str(data.get("token") or "") or None
        try:
            if not token and (data.get("username") or data.get("ticket")):
                url, _ = self.ctl.parse_server_link(str(data.get("server") or ""))
                res = self.ctl.sign_in_remote(url, str(data.get("username", "")), str(data.get("password", "")),
                                              str(data.get("ticket", "")), str(data.get("code", "")))
                if res.get("mfa"):
                    return 200, {"ok": False, "mfa": True, "ticket": res["ticket"]}
                token = res["token"]
            cfg = self.ctl.connect(self.cfg, str(data.get("server") or ""), token, str(data.get("name") or "") or None)
        except self.ctl.AiError as e:
            return 400, {"error": {"code": "connect_failed", "message": str(e)}}
        if self.ctl.is_remote(cfg):
            with self.switch_lock:  # free this computer's memory: the other one answers now
                self.switching, self._props = None, None
                self.ctl.stop_engine(self.cfg)
        self.unloaded = None
        self.reload_settings(cfg)
        if was_sharing and not self.ctl.is_sharing(cfg):
            self.request_rebind()
        return 200, {"ok": True, **self.ctl.server_choices(cfg)}

    # ------------------------------------------------------------------ engine state

    def engine_request(self, method: str, path: str, body: bytes | None = None, timeout: float = 5):
        conn = http.client.HTTPConnection("127.0.0.1", int(self.cfg["engine"]["engine_port"]), timeout=timeout)
        try:
            conn.request(method, path, body=body, headers={"Content-Type": "application/json"})
            r = conn.getresponse()
            return r.status, r.read()
        finally:
            conn.close()

    # ------------------------------------------------------------------ model in memory

    def touch(self, delta: int = 0) -> None:
        with self.busy_lock:
            self.busy += delta
            self.last_active = time.time()

    def settle(self) -> float:
        """Before a new request to the model: when one was just cancelled (Stop, a note that cuts in, a retry), wait
        until the engine has let go of it. llama-server notices a closed connection only between steps, and a request
        that arrives before then goes to an empty slot and reads the whole chat again (minutes on a slow PC, and two
        copies of a long chat may not fit: on a 4 GB card that crashed the engine). Once the old slot is free, the
        engine picks it again by what it already read. Returns the seconds waited."""
        with self.busy_lock:
            checks = list(self.streams.values())
        for gone in checks:  # a browser that stopped a moment ago: notice it now, not at the next chunk
            gone()
        if time.time() - self.cancelled_at > SETTLE_AFTER:
            return 0.0
        t0 = time.time()
        while time.time() - t0 < SETTLE_MAX:
            try:
                code, out = self.engine_request("GET", "/slots", timeout=2)
                busy = sum(1 for s in json.loads(out) if s.get("is_processing")) if code == 200 else 0
            except (OSError, ValueError, AttributeError, TypeError):
                break  # no /slots (or no engine): nothing to wait for
            with self.busy_lock:
                live = self.gen_live
            if busy <= live:
                break
            time.sleep(SETTLE_POLL)
        return time.time() - t0

    def gen(self, delta: int) -> None:
        with self.busy_lock:
            self.gen_live += delta

    def unload(self, reason: str) -> tuple[int, dict]:
        with self.switch_lock:
            if self.switching and not self.switching.get("done"):
                return 409, {"error": {"code": "busy", "message": "a model is loading; try again when it's ready"}}
            self.unloaded = {"reason": reason, "at": time.time()}  # before stopping: status reads both
            self._props = None
            self.ctl.stop_engine(self.cfg)
        return 200, {"ok": True}

    # ---- does it run well here? (pace.py)

    def revive(self, why: str, profile: str | None = None) -> tuple[int, dict]:
        """Load the engine afresh now, also under a running answer: that one waits for the model and goes on."""
        prof = profile or self.ctl.read_state().get("profile") or self.cfg["engine"]["default_profile"]
        self.guard.cut(why)
        code, out = self.unload("restart")
        return self.start_switch(prof) if code == 200 else (code, out)

    def guard_look(self) -> None:
        eng = self.ctl.read_state().get("engine") or {}
        why = self.guard.look(eng.get("pid")) if eng else ""
        if not why:
            return
        again = self.guard.may_restart()
        self.activity.add("model", "engine stopped responding", None, "", False, why=why, restarted=again, model=eng.get("model"))
        if again:
            self.guard.restarts.append(self.guard.now())
            self.revive("restart")
        else:
            self.guard.cut("gave up")
            self.unload("hung")

    def guard_watch(self) -> None:
        while not self.exiting:
            time.sleep(15)
            try:
                self.guard_look()
            except Exception as e:  # noqa: BLE001  (the watch itself must never end)
                print(f"guard: {e}", flush=True)
            try:
                self.auto_look()
            except Exception as e:  # noqa: BLE001
                print(f"auto: {e}", flush=True)

    def advice(self) -> dict | None:
        """What would suit this PC better, or None (worked out at most twice a minute)."""
        if time.time() - self._advice[0] < 30:
            return self._advice[1]
        out = None
        try:
            st, cfg = self.ctl.read_state(), self.cfg
            eng = st.get("engine") or {}
            if self.auto_mode() != "off" and eng and not self.relay and self.engine_state() == "ready" and not self.lab_status_busy():
                self.pace.loaded(eng.get("since"))
                got, models = resources.report(st) or {}, self.cfg["models"]
                name = eng.get("model") or ""
                path = self.ctl.local_model_file(self.cfg, models[name]) if name in models else None
                out = pace.advise(model=name, need=pace.need_gb(name, path.stat().st_size / 1e9 if path else None), models=models,
                                  ram_gb=self.ctl.ram_gb(), gpu=resources.gpu() if got.get("gpu") else None,
                                  resources_name=(eng.get("resources") or {}).get("name") or resources.AS_NOW, speeds=self.pace.speeds(),
                                  slow_ok=got.get("memory") == "ram")
                if out:
                    out.update(now=name, context=got.get("context"))
                    size = path.stat().st_size / 1e9 if path else None
                    dense = out["kind"] == "slow" and self.is_dense(cfg, name, size)
                    if dense or (not out["model"] and out["do"] == "other"):
                        # none of the usual ones, or a dense model on a small card: a mixture-of-experts one may be bigger and faster
                        out["pick"] = self.better_model(cfg, name, None if dense else pace.need_gb(name, size))
                        out.update(do="library", model=None) if out["pick"] else None
                    if out["model"]:
                        out["have"] = self.ctl.local_model_file(self.cfg, models[out["model"]]) is not None
        except Exception as e:  # noqa: BLE001  (advice only: the status must never fail for it)
            print(f"advice: {e}", flush=True)
        self._advice = (time.time(), out)
        return out

    def lab_status_busy(self) -> bool:
        return (self.lab_status() or {}).get("state") in switchqueue.LAB_BUSY

    def adapt(self, data: dict, who: dict | None) -> tuple[int, dict]:
        """The button under the advice: {} = "Fit this PC", {"model"} = also a lighter model for every AI that uses this one."""
        cfg = self.ctl.load_config(self.cfg["_path"])
        model, self._advice = data.get("model"), (0.0, None)
        if model is not None and (model not in cfg["models"] or model not in pace.LADDER):
            return 400, {"error": {"code": "unknown_model", "message": "that model can't be picked here"}}
        sec = resources.section(cfg)
        if sec.get("active") != "fit":
            config_edit.save_resources(Path(cfg["_path"]), self.data_dir, {**sec, "active": "fit"})
        self.reload_settings(self.ctl.load_config(cfg["_path"]))
        if model is None:
            return self.revive("restart")
        prof = cfg["profiles"].get(self.ctl.read_state().get("profile")) or cfg["profiles"][cfg["engine"]["default_profile"]]
        return self.start_setup(model, True, who, replaces=prof["model"])

    def pc_report(self) -> str:
        cfg, st = self.ctl.load_config(self.cfg["_path"]), self.ctl.read_state()
        eng, sysi, g, speeds = st.get("engine") or {}, self.system(), resources.gpu(), self.pace.speeds()
        got, now = resources.report(st) or {}, time.time()
        runs = []
        for r in self.runs.runs.values():
            w = (r.get("live") or {}).get("work") or {}
            if r["state"] in switchqueue.RUN_ACTIVE:
                runs.append(f"{r['state']}, started {round((now - r['created']) / 60)} min ago, doing: {w.get('phase') or '?'}, "
                            f"last news {round(w.get('quiet') or 0)} s ago" + (", waits for an answer from you" if r.get("ask") else ""))
        try:
            version = (self.ctl.ROOT.parent / "version.txt").read_text(encoding="utf-8").strip()
        except OSError:
            version = ""
        rows = [("App", f"{self.app_build} {version}"), ("Windows", pace.windows_version()),
                ("Processor", f"{sysi['cpu']}, {sysi['cores']} threads"),
                ("Memory", f"{sysi['ram_total'] or 0:.0f} GB, {sysi['ram_free'] or 0:.0f} GB free"),
                ("Graphics card", sysi["gpu"] or "no NVIDIA card found"), ("Graphics memory", g and f"{g['used']} of {g['total']} MB used, {g['free']} free"),
                ("Engine", self.engine_state()), ("Loaded", eng.get("model")), ("Profile", st.get("profile")),
                ("Resources", f"{(eng.get('resources') or {}).get('name') or 'as-now'}: chat memory {got.get('context')}, threads {got.get('threads')}, "
                              f"expert layers on the card {got.get('on_gpu')} of {got.get('layers')}, loaded in {got.get('load_seconds')} s" if eng else None),
                ("Engine settings", " ".join(str(a) for a in eng.get("args") or [] if ".gguf" not in str(a))),
                ("Note", got.get("note")), ("Reads", speeds["read"] and f"{speeds['read']} tokens a second"),
                ("Writes", speeds["write"] and f"{speeds['write']} tokens a second"),
                ("Reading now", self.pace.live and f"{self.pace.live['left']} tokens left at {self.pace.live['rate']:.1f} a second"),
                ("Restarted by itself in the last hour", len(self.guard.restarts) or None), ("Answers going on", "; ".join(runs) or "none"),
                ("Models here", ", ".join(n for n, m in cfg["models"].items() if self.ctl.local_model_file(cfg, m))),
                ("Load error", (self.switching or {}).get("error")), ("Setup", (self.setup_job or {}).get("error"))]
        return pace.report(rows, pace.log_trouble(self.ctl.RUN / "engine.log"))

    def load(self, name: str | None, key: str = "", person: str = "") -> tuple[int, dict]:
        name = name or self.ctl.read_state().get("profile") or self.cfg["engine"]["default_profile"]
        return self.plain_switch(name, key, person)

    def set_idle(self, minutes: float) -> tuple[int, dict]:
        if minutes < 0 or minutes > 24 * 60:
            return 400, {"error": {"code": "bad_value", "message": "minutes must be between 0 and 1440"}}
        self.ctl.set_config_value(self.cfg["_path"], "engine", "idle_unload_minutes",
                                  int(minutes) if float(minutes).is_integer() else minutes)
        self.idle_minutes = float(minutes)
        self.cfg["engine"]["idle_unload_minutes"] = minutes
        self.touch()
        return 200, {"ok": True, "idle_minutes": minutes}

    def idle_watch(self) -> None:
        """Unload the model after idle_unload_minutes without requests (0 = never)."""
        while not self.exiting:
            mins = self.res.idle_minutes()
            time.sleep(min(30.0, max(0.2, mins * 60 / 6)) if mins else 5)
            if not mins or self.busy or time.time() - self.last_active < mins * 60:
                continue
            eng = self.ctl.read_state().get("engine") or {}
            # a model loaded outside the gateway (`ai start api` while it was running) gets a full idle window
            if eng and time.time() - float(eng.get("since") or 0) < mins * 60:
                continue
            if eng and self.engine_state() == "ready":
                self.unload("idle")
                self.activity.add("model", "auto-unload", None, "", user="(idle timer)", minutes=mins,
                                  profile=self.ctl.read_state().get("profile"))
                print(f"model unloaded after {mins:g} idle minutes (it loads again on the next message)", flush=True)

    def share_info(self, local: bool) -> dict:
        sharing = self.ctl.is_sharing(self.cfg)
        urls = self.ctl.share_urls(self.cfg) if sharing else []
        out = {"sharing": sharing, "urls": urls, "local": local, "idle_minutes": self.idle_minutes,
               "port": self.cfg["server"]["port"]}
        out["links"] = self.mode == "accounts"
        if sharing and urls and self.token and self.mode == "token":
            link = f"{urls[0]}/#token={self.token}"
            qr = self.ctl.qr_module()
            out["qr_svg"] = qr.to_svg(qr.qr_matrix(link))
            if local:  # the sign-in link to paste into the installer on another PC: this PC only
                out["link"] = link
        return out

    def set_share(self, on: bool) -> tuple[int, dict]:
        if on == self.ctl.is_sharing(self.cfg) and (not on or self.token):
            return 200, {"ok": True, "changed": False}
        cfg, _ = self.ctl.set_sharing(self.cfg, on)
        self.reload_settings(cfg)
        self.request_rebind()
        return 200, {"ok": True, "changed": True}

    def request_rebind(self) -> None:
        """Re-listen on the new host after the current response has gone out."""
        self.rebind = True

        def later():
            time.sleep(0.3)
            if self.server:
                self.server.shutdown()
        threading.Thread(target=later, daemon=True).start()

    def shutdown(self) -> None:
        """Stop the engine and this gateway (the app's "Shut down")."""
        self.exiting = True
        self.runs.shutdown()
        self.live.shutdown()
        sandbox.sweep_workdirs(every=True)
        try:
            self.ctl.stop_engine(self.cfg)
        finally:
            st = self.ctl.read_state().get("gateway") or {}
            if st.get("pid") == os.getpid():
                self.ctl.update_state(gateway=None)
            self.request_rebind()

    def engine_state(self) -> str:
        sw = self.switching
        if sw and not sw.get("done"):
            return "loading"
        try:
            code, _ = self.engine_request("GET", "/health", timeout=2)
            return "ready" if code == 200 else "loading"
        except OSError:
            return "error" if sw and sw.get("error") else "stopped"

    def props(self, state: dict) -> dict:
        key = (state.get("engine") or {}).get("since")
        if self._props and self._props[0] == key:
            return self._props[1]
        try:
            code, body = self.engine_request("GET", "/props", timeout=3)
            data = json.loads(body) if code == 200 else {}
        except (OSError, ValueError):
            data = {}
        if data:
            self._props = (key, data)
        return data

    def read_max(self) -> int:
        """tools.run's ceiling on a read_file part: from the loaded model's context (cached /props), else the idle bound."""
        try:
            props = self.props(self.ctl.read_state())
        except Exception:
            props = {}
        return tools.read_ceiling((props.get("default_generation_settings") or {}).get("n_ctx") or props.get("n_ctx"))

    def system(self) -> dict:
        total, free = self.ctl.ram_info()
        if time.time() - self._gpu[0] > (3600 if self._gpu[1] else 60):   # a card's name doesn't change
            try:
                self._gpu = (time.time(), self.ctl.gpu_name())
            except Exception:
                self._gpu = (time.time(), None)
        if self._cpu is None:
            self._cpu = self.ctl.cpu_name()
        return {"cpu": self._cpu, "cores": os.cpu_count(), "ram_total": total, "ram_free": free,
                "gpu": self._gpu[1]}

    def status(self, who: dict | None, key: str = "", switch_id: str = "") -> dict:
        ok = who is not None and who.get("via") != "setup"
        base = {"name": self.cfg["server"].get("name", "YSSLabs"), "version": self.ctl.VERSION, "app": self.app_build,
                "host": self.ctl.platform.node(),  # the PC's name, so other PCs can list it when it's shared
                "auth": {"required": self.auth_required, "ok": ok, "mode": self.mode,
                         "setup": bool(who and who.get("via") == "setup"),
                         "user": {k: who.get(k) for k in ("name", "role", "tools", "via", "mfa")} if ok else None}}
        if not ok:
            return base
        st = self.ctl.read_state()
        eng = st.get("engine") or {}
        state = self.engine_state()
        props = self.props(st) if state == "ready" else {}
        was = self.parking.was
        if was and state != "ready":   # away for a moment for a tool (parking.py): the same model comes back
            eng, props = was["state"], was["props"]
        gen = props.get("default_generation_settings") or {}
        sw = self.switching or {}
        base.update({
            "engine": {
                "state": state,
                "profile": sw.get("profile") if state == "loading" and sw else st.get("profile"),
                "model": eng.get("model"),
                "n_ctx": gen.get("n_ctx") or (props.get("n_ctx")),
                "vision": bool((props.get("modalities") or {}).get("vision")),
                "build": props.get("build_info"),
                "model_path": Path(props.get("model_path", "")).name or None,
                "since": eng.get("since"),
                "loading_since": sw.get("since") if state == "loading" else None,
                "error": sw.get("error"),
                "unloaded": (self.unloaded or {}).get("reason") if state == "stopped" else None,
                "idle_minutes": self.res.idle_minutes(),
                "note": sw.get("note") if state == "loading" else None,  # finding out how many layers fit ...
            },
            "resources": self.res.brief(), "advice": self.advice(),
            "sharing": self.ctl.is_sharing(self.cfg),
            "system": self.system(),
            "storage": {"server": self.chats_dir is not None},
            "limits": {"max_upload_mb": self.max_body // 2**20},
            "lab": self.lab_status(),
            # the caller's model change that waits, loads or failed (?switch=<id>: that one, also how it ended)
            "switch": self.queue.view(key, who.get("name") or "owner", switch_id),
            # a chain is over and this profile isn't back yet: the next message is meant for it, not for what is loaded
            "back_to": self.queue.back_to(),
            # everything that waits, with whose answer is in the way: for admins only
            "switch_queue": self.queue.waiting() if who.get("role") == "admin" and not key.startswith("run:") else None,
            # answers can run on this PC (keep going when the phone sleeps): needs server history and a browser here
            "runs": bool(self.chats_dir is not None and not self.relay and self.runs.available()),
            # this PC's clock: times in chats are shown in its time zone on every device (minutes east of UTC)
            "clock": {"offset": int((time.localtime().tm_gmtoff or 0) // 60), "now": int(time.time() * 1000)},
        })
        return base

    def profiles(self) -> dict:
        cfg = self.ctl.load_config(self.cfg["_path"])
        models = {}
        for name, m in cfg["models"].items():
            models[name] = {"note": m.get("note", ""), "quant": m.get("quant"), "context": m.get("context"),
                            "downloaded": self.ctl.local_model_file(cfg, m) is not None,
                            "vision": bool(m.get("mmproj"))}
        profs = {name: {"model": p["model"], "system": p.get("system", ""),
                        "temperature": p.get("temperature", 0.7), "top_p": p.get("top_p", 0.9),
                        "loras": p.get("loras", []), "description": p.get("description", "")}
                 for name, p in cfg["profiles"].items()}
        return {"profiles": profs, "models": models, "default": cfg["engine"]["default_profile"]}

    # ------------------------------------------------------------------ Settings â†’ Models (config.toml editor)

    def config_view(self, can_edit: bool) -> dict:
        path = Path(self.cfg["_path"])
        try:
            v = config_edit.view(path)
            promptlib.resolve_profiles(v.get("profiles") or {})   # the editor shows the prompt that is used
        except config_edit.ConfigError as e:
            return {"error": str(e), "can_edit": False}
        status = {}
        try:
            cfg = self.ctl.load_config(str(path))
        except self.ctl.AiError as e:
            return {**v, "error": str(e), "can_edit": False, "status": {}}
        for name, m in cfg["models"].items():
            try:
                have = self.ctl.local_model_file(cfg, m) is not None
            except (KeyError, OSError):
                have = False
            status[name] = {"downloaded": have,
                            "used_by": sorted(p for p, pv in cfg["profiles"].items() if pv.get("model") == name)}
        st = self.ctl.read_state()
        eng = st.get("engine") or {}
        loaded = st.get("profile") if eng else None
        needs_reload = False
        if loaded and loaded in cfg["profiles"] and not self.relay:
            try:  # would the engine start with other arguments now? (a model setting changed)
                needs_reload = not self.ctl.engine_same(cfg, loaded)
            except Exception:  # noqa: BLE001  (a missing file etc.: nothing to compare)
                needs_reload = False
        return {**v, "status": status, "loaded": loaded, "loaded_model": eng.get("model"), "needs_reload": needs_reload,
                "can_edit": can_edit, "backups": config_edit.backups(self.data_dir)[:10],
                "setup": self.setup_status(), "relay": self.relay}

    def config_change(self, data: dict, who: dict | None) -> tuple[int, dict]:
        """One change from the Models editor. Every save backs config.toml up first (data/config-backups)."""
        path = Path(self.cfg["_path"])
        act = data.get("action")
        warnings: list[str] = []
        extra: dict = {}
        try:
            if act == "save":
                kind, name = data.get("kind"), data.get("name")
                rename = data.get("rename_from")
                st = self.ctl.read_state()
                res = config_edit.save(path, self.data_dir, kind, name, data.get("values") or {},
                                       new=data.get("new") is True, rename_from=rename if isinstance(rename, str) else None)
                extra["backup"] = res["backup"]
                if kind == "profiles" and isinstance(rename, str) and rename != name and st.get("profile") == rename:
                    self.ctl.update_state(profile=name)  # the loaded profile was renamed
                if kind == "models" and res["section"].get("extra_args"):
                    try:
                        warnings = config_edit.flag_warnings(res["section"]["extra_args"],
                                                             self.ctl.engine_caps(self.ctl.load_config(str(path))))
                    except Exception:  # noqa: BLE001  (no engine yet: nothing to check against)
                        warnings = []
            elif act == "delete":
                kind, name = data.get("kind"), str(data.get("name") or "")
                if kind == "profiles" and (self.ctl.read_state().get("engine") and self.ctl.read_state().get("profile") == name):
                    return 400, {"error": {"code": "in_use", "message": "this profile is loaded right now; switch to another one first"}}
                extra["backup"] = config_edit.delete(path, self.data_dir, kind, name)["backup"]
            elif act == "default":
                extra["backup"] = config_edit.set_default_profile(path, self.data_dir, str(data.get("name") or ""))["backup"]
            elif act == "undo":
                extra.update(config_edit.undo(path, self.data_dir, data.get("backup")))
            elif act == "hf_look":
                return 200, self.hf_look(str(data.get("link") or ""))
            elif act == "add_model":
                look = config_edit.parse_hf_link(str(data.get("link") or data.get("repo") or ""))
                cfg = self.ctl.load_config(str(path))
                quant = str(data.get("quant") or look.get("quant") or "").strip()
                if not quant:
                    raise config_edit.ConfigError("pick which file (quant) to use")
                name = str(data.get("name") or "") or config_edit.suggest_name(look["repo"], quant, cfg["models"])
                values = {"repo": look["repo"], "quant": quant}
                for k in ("context", "gpu_layers", "cpu_moe", "mmproj", "note", "extra_args"):
                    if data.get(k) not in (None, ""):
                        values[k] = data[k]
                values.setdefault("context", 8192)
                values.setdefault("gpu_layers", 99)
                res = config_edit.save(path, self.data_dir, "models", name, values, new=True)
                extra.update(backup=res["backup"], name=name)
            else:
                return 400, {"error": {"code": "bad_action", "message": "unknown action"}}
        except config_edit.ConfigError as e:
            return 400, {"error": {"code": "config", "message": str(e)}}
        except self.ctl.AiError as e:
            return 400, {"error": {"code": "config", "message": str(e)}}
        try:  # the launcher must still accept the file; if not, put the old one straight back
            cfg = self.ctl.load_config(str(path))
        except self.ctl.AiError as e:
            config_edit.undo(path, self.data_dir, extra.get("backup"))
            return 400, {"error": {"code": "config", "message": f"{e}; the change was undone"}}
        self.reload_settings(cfg)
        if act == "add_model" and data.get("download") is True:
            code, job = self.start_setup(extra["name"], False, who)
            extra["setup"] = job.get("setup")
            if code >= 400:
                warnings.append((job.get("error") or {}).get("message", "the download couldn't start"))
        return 200, {"ok": True, "warnings": warnings, **extra, **self.config_view(True)}

    def hf_look(self, link: str) -> dict:
        """What a Hugging Face link offers: its model files (quants, sizes) and vision files."""
        try:
            look = config_edit.parse_hf_link(link)
        except config_edit.ConfigError as e:
            return {"error": str(e)}
        try:
            tree = self.ctl.hf_tree({"repo": look["repo"]})
        except self.ctl.AiError as e:
            return {**look, "error": str(e)}
        quants = config_edit.quants_in_tree(tree)
        if not quants:
            return {**look, "error": "that repository has no .gguf model files (llama.cpp needs GGUF)"}
        quant = look.get("quant") or ""
        taken = self.ctl.load_config(self.cfg["_path"])["models"]
        return {**look, "quants": quants, "mmproj": config_edit.mmproj_in_tree(tree),
                "name": config_edit.suggest_name(look["repo"], quant or quants[0]["quant"], taken)}

    # ------------------------------------------------------------------ Models page (installed, library, remove)

    def downloading(self) -> str | None:
        j = self.setup_job
        return j["model"] if j and j.get("state") == "running" else None

    def models_view(self) -> dict:
        cfg = self.ctl.load_config(self.cfg["_path"])
        mach = models_lib.machine(self.ctl, cfg)
        inst = models_lib.installed(self.ctl, cfg, self.downloading())
        have = {(r["source"], r["ref"], (r.get("quant") or "").lower()) for r in inst["models"] if r["have"]}
        listed = {(r["source"], r["ref"], (r.get("quant") or "").lower()) for r in inst["models"]}
        cat = models_lib.load_catalog(self.ctl.ROOT)
        lib = []
        for e in cat["models"]:
            src = e["source"]
            key = ("hf", src["hf"], src.get("quant", "").lower()) if src.get("hf") else ("ollama", src.get("ollama", ""), "")
            here = key in have
            lib.append({**e, "type": models_lib.kind(e), "fit": models_lib.fit(e["size_gb"], e, mach, installed=here, need_gb=e.get("need_gb")),
                        "origin": models_lib.origin_of(cat, e), "installed": here, "listed": key in listed})
        recs = models_safety.records(self.data_dir)
        for r in inst["models"]:
            e = models_lib.entry_of(cat, r)
            shape = e or models_lib.guess_shape(r["ref"] + "-" + r["name"])
            if shape.get("moe"):
                r.update(moe=True, total_b=shape.get("total_b"), active_b=shape.get("active_b"))
            r["fit"] = models_lib.fit(r["bytes"] / 1e9 if r["bytes"] else None, shape, mach, installed=True,
                                      need_gb=pace.NEEDS.get(r["name"]) or (e or {}).get("need_gb"))
            r["origin"] = {**models_safety.origin(cat, r["ref"]), **({"vendor": e["maker"]} if e else {})} if r["source"] == "hf" \
                else models_lib.origin_of(cat, e) if e and r["source"] == "ollama" else None
            rec = models_safety.record_for(recs, r["name"], [p for p in models_lib.own_files(self.ctl, cfg, cfg["models"][r["name"]])
                                                             if p.name.lower().endswith(".gguf")]) if r["have"] else None
            r["check"] = {k: rec.get(k) for k in ("at", "level", "checks", "accepted")} if rec else None
        picks = {}
        for goal, label in models_lib.GOALS.items():
            e = models_lib.pick(cat, mach, goal, inst["models"])
            picks[goal] = {"label": label, **({"id": e["id"], "name": e["name"], "size_gb": e["size_gb"], "fit": e["fit"], "have": e["have"],
                           "listed_as": e["listed_as"], "loaded": e["loaded"], "vision": e.get("vision"), "tags": e.get("tags"),
                           "origin": models_lib.origin_of(cat, e), "why": models_lib.why_pick(e, goal)} if e else {})}
        ck = self.model_check
        return {"machine": mach, "auto": {"mode": self.auto_mode(), "picks": picks, "advice": self.advice()},
                "check": {k: v for k, v in ck.items() if k != "cancel"} if ck else None, **inst, "library": lib, "kinds": models_lib.KINDS, "checked": cat.get("checked"),
                "setup": self.setup_status(), "queue": list(self.model_queue)}

    def queue_download(self, name: str, who: dict | None) -> dict:
        """One download at a time (gw.setup_job); more wait in gw.model_queue and start one after another."""
        with self.setup_lock:
            busy = self.setup_job and self.setup_job["state"] == "running"
            if busy:
                if name != self.setup_job["model"] and name not in self.model_queue:
                    self.model_queue.append(name)
                return {"queued": True}
        code, job = self.start_setup(name, False, who)
        if code >= 400:
            raise models_lib.ModelsError((job.get("error") or {}).get("message", "the download couldn't start"))
        return {"queued": False}

    def _next_download(self, who: dict | None) -> None:
        with self.setup_lock:
            if self.setup_job and self.setup_job.get("state") == "stopped":
                self.model_queue.clear()  # Stop means stop: queued ones don't start by themselves
                return
            nxt = self.model_queue.pop(0) if self.model_queue else None
        if nxt and nxt in self.ctl.load_config(self.cfg["_path"])["models"]:
            self.start_setup(nxt, False, who)

    def models_change(self, data: dict, who: dict | None) -> tuple[int, dict]:
        act = str(data.get("action") or "")
        path = Path(self.cfg["_path"])
        out: dict = {"ok": True}
        try:
            cfg = self.ctl.load_config(str(path))
            if act == "search":
                return 200, {"ok": True, "results": models_lib.hf_search(self.ctl, str(data.get("q") or ""),
                                                                             cat=models_lib.load_catalog(self.ctl.ROOT))}
            if act == "look":
                mach = models_lib.machine(self.ctl, cfg)
                if data.get("id"):
                    e = models_lib.catalog_entry(self.ctl.ROOT, str(data["id"]))
                    src = e["source"]
                    text = src.get("hf") or ("ollama:" + src.get("ollama", ""))
                    found = models_lib.look(self.ctl, cfg, text, mach)
                    if src.get("quant") and found.get("kind") == "hf":
                        q = next((x["quant"] for x in found["quants"] if src["quant"].lower() in x["quant"].lower()), None)
                        if q:
                            found["quant"] = q
                            found["name"] = config_edit.suggest_name(found["repo"], q, cfg["models"])
                    for k in ("moe", "total_b", "active_b"):
                        if e.get(k) is not None:
                            found[k] = e[k]
                    found.update(guessed=False, catalog=e["id"], context=e.get("context"),
                                 name=models_lib._name_from(e["id"], cfg["models"]))
                    if src.get("mmproj") and found.get("kind") == "hf":
                        found["mmproj_pick"] = next((x for x in found["mmproj"] if src["mmproj"].lower() in x.lower()), "")
                    elif e.get("vision") and found.get("mmproj"):  # it reads images only with this file
                        found["mmproj_pick"] = next((x for x in found["mmproj"] if re.search(r"(?<!b)f16", x, re.I)), found["mmproj"][0])
                    if found.get("kind") == "hf":
                        for q in found["quants"]:
                            need = e.get("need_gb") if q["quant"] == found["quant"] else None
                            q["fit"] = models_lib.fit(q["bytes"] / 1e9, found, mach, need_gb=need)
                            if q["quant"] == found["quant"]:
                                found.update(size_gb=round(q["bytes"] / 1e9, 1), fit=q["fit"])
                    else:
                        found["fit"] = models_lib.fit(found.get("size_gb"), found, mach)
                else:
                    found = models_lib.look(self.ctl, cfg, str(data.get("link") or ""), mach)
                if (found.get("fit") or {}).get("level") in ("slow", "tight", "too_big", "no_space"):
                    b = models_lib.pick(models_lib.load_catalog(self.ctl.ROOT), mach, "everyday",
                                        models_lib.installed(self.ctl, cfg)["models"])
                    found["better"] = {k: b[k] for k in ("id", "name", "size_gb", "have")} if b else None
                return 200, {"ok": True, "found": found}
            if act == "install":
                found = data.get("found") if isinstance(data.get("found"), dict) else {}
                # what to download is looked up again here, never taken from the page as is
                text = {"hf": found.get("repo"), "ollama": "ollama:" + str(found.get("ollama") or ""),
                        "url": found.get("url")}.get(found.get("kind"))
                if not text:
                    raise models_lib.ModelsError("look the model up first")
                again = models_lib.look(self.ctl, cfg, str(text), models_lib.machine(self.ctl, cfg))
                if again["kind"] == "hf" and data.get("quant") and \
                        str(data["quant"]) not in {q["quant"] for q in again["quants"]}:
                    raise models_lib.ModelsError("that file isn't in the repository")
                if again["kind"] == "hf" and data.get("mmproj") and str(data["mmproj"]) not in again["mmproj"]:
                    raise models_lib.ModelsError("that vision file isn't in the repository")
                if (again.get("scan") or {}).get("ok") is False:
                    # the scan covers the whole repo; only a flagged file that would really be downloaded counts
                    want = {"repo": again["repo"], "quant": str(data.get("quant") or again["quant"])}
                    if data.get("mmproj"):
                        want["mmproj"] = str(data["mmproj"])
                    names = [f["name"] for f in self.ctl.source_files(want)]
                    clean, words = models_safety.scan_result(models_safety.repo_info(self.ctl, again["repo"]), names)
                    if clean is False:
                        raise models_lib.ModelsError(f"not installed: {words}. Pick another file or another model.")
                for k in ("moe",):
                    if isinstance(found.get(k), bool):
                        again[k] = found[k]
                values = models_lib.model_values(again, data)
                name = str(data.get("name") or again.get("name") or "")
                res = config_edit.save(path, self.data_dir, "models", name, values, new=True)
                out.update(backup=res["backup"], name=name)
                prof = str(data.get("profile") or "").strip()
                if prof:
                    pres = config_edit.save(path, self.data_dir, "profiles", prof,
                                            {"model": name, "description": f"{name} (added from the Models page)"}, new=True)
                    out["profile"] = prof
                    out["profile_backup"] = pres["backup"]
            elif act == "download":
                name = str(data.get("name") or "")
                if name not in cfg["models"]:
                    raise models_lib.ModelsError(f"there's no model called '{name}'")
                out["name"] = name
            elif act == "remove":
                res = models_lib.remove_model(self.ctl, cfg, self.data_dir, str(data.get("name") or ""),
                                              str(data.get("confirm") or ""), downloading=self.downloading())
                with self.setup_lock:
                    if data.get("name") in self.model_queue:
                        self.model_queue.remove(data.get("name"))
                out.update(res)
            elif act == "remove_orphan":
                if self.downloading():
                    raise models_lib.ModelsError("a download is running (its unfinished file looks unused): wait or stop it first")
                out.update(models_lib.remove_orphan(self.ctl, cfg, str(data.get("path") or ""), str(data.get("confirm") or "")))
            elif act == "check":
                self.start_check(str(data.get("name") or ""), who)
            elif act == "check_cancel":
                if self.model_check:
                    self.model_check["cancel"] = True
            elif act == "accept":  # the person read what was found and wants to load it all the same
                name = str(data.get("name") or "")
                rec = models_safety.records(self.data_dir).get(name)
                if not rec or data.get("confirm") != name:
                    raise models_lib.ModelsError("type the model's name to confirm")
                models_safety.save(self.data_dir, name, {**rec, "accepted": time.time()})
            elif act == "auto":
                self.set_auto(str(data.get("mode") or ""))
            elif act == "use":  # "Pick for me": the library's model, downloaded first when it isn't here
                e = models_lib.catalog_entry(self.ctl.ROOT, str(data.get("id") or ""))
                row = models_lib.row_of(e, models_lib.installed(self.ctl, cfg)["models"])
                if row:
                    name = row["name"]
                else:
                    src, name = e["source"], models_lib._name_from(e["id"], cfg["models"])
                    mach = models_lib.machine(self.ctl, cfg)
                    found = models_lib.look(self.ctl, cfg, src.get("hf") or "ollama:" + src["ollama"], mach)
                    if (found.get("scan") or {}).get("ok") is False:
                        raise models_lib.ModelsError(f"not installed: {found['scan']['text']}")
                    values = {"repo": src["hf"], "quant": src["quant"]} if src.get("hf") else {"ollama": src["ollama"]}
                    if e.get("vision"):
                        proj = found.get("mmproj") or []
                        want = (src.get("mmproj") or "f16").lower()
                        eye = next((x for x in proj if want in x.lower()), proj[0] if proj else "") if src.get("hf") else "projector"
                        if eye:
                            values["mmproj"] = eye
                    values.update(context=int(e.get("context") or 32768), gpu_layers=99, **({"cpu_moe": True} if e.get("moe") else {}))
                    out["backup"] = config_edit.save(path, self.data_dir, "models", name, values, new=True)["backup"]
                prof = self.profile_for(name)
                out.update(name=name, profile=prof, have=bool(row and row["have"]))
                if out["have"]:
                    person = (who or {}).get("name") or "owner"
                    code, res = self.queue_switch(prof, f"{person}|models", person)
                    if code >= 400:
                        return code, res
            elif act == "cancel":
                with self.setup_lock:
                    self.model_queue.clear()
                self.cancel_setup()
            elif act == "unqueue":
                with self.setup_lock:
                    if data.get("name") in self.model_queue:
                        self.model_queue.remove(data.get("name"))
            else:
                return 400, {"error": {"code": "bad_action", "message": "unknown action"}}
        except (models_lib.ModelsError, config_edit.ConfigError, self.ctl.AiError) as e:
            return 400, {"error": {"code": "models", "message": str(e)}}
        try:
            cfg = self.ctl.load_config(str(path))
        except self.ctl.AiError as e:
            if out.get("backup"):  # the first backup is from before this change, profile included
                config_edit.undo(path, self.data_dir, out["backup"])
            return 400, {"error": {"code": "config", "message": f"{e}; the change was undone"}}
        self.reload_settings(cfg)
        if act == "use" and not out["have"]:
            code, job = self.start_setup(out["name"], True, who)
            if code >= 400:  # another download is going on: this one waits, and is loaded by hand
                try:
                    out.update(self.queue_download(out["name"], who))
                except models_lib.ModelsError as e:
                    out["warning"] = str(e)
        if act in ("install", "download") and (act == "download" or data.get("download") is not False):
            try:
                out.update(self.queue_download(out["name"], who))
            except models_lib.ModelsError as e:
                out["warning"] = str(e)
        return 200, {**out, **self.models_view()}

    # ------------------------------------------------------------------ Settings â†’ Tools (hand-made tools)

    def tools_page(self, who: dict | None, local: bool) -> dict:
        person = (who or {}).get("name") or "owner"
        access = tools.access_for(self.data_dir, person)
        scope = tools.Scope.from_dict(access)
        always = {r["tool"] for r in access["always"] if r.get("args") is None}
        settings = custom_tools.builtin_settings(self.data_dir)
        builtins = []
        for group, names in tools.GROUPS.items():
            for n in names:
                if n not in tools.SPECS:
                    continue
                risky, spec = tools.SPECS[n]
                s = settings.get(n) or {}
                why = ""
                if n == tools.SHELL and not scope.everywhere:
                    why = "needs access to the whole PC"
                elif n in tools.WEB_TOOLS and not tools.WEB_ON:
                    why = "web access is off on this PC"
                elif n in tools.LIVE_TOOLS and not tools.LIVE_ON:
                    why = "the live browser is off"
                elif n in tools.MEMORY_TOOLS and not tools.MEMORY_ON:
                    why = "long-term memory is off ([memory] in config.toml)"
                builtins.append({"name": n, "group": group, "enabled": s.get("enabled", True) is not False,
                                 "description": s.get("description", ""),
                                 "default_description": spec["function"]["description"],
                                 "params": spec["function"]["parameters"], "risky": risky, "always": n in always,
                                 "unavailable": why})
        mine = [{**t, "risky": custom_tools.needs_approval(t), "always": t["name"] in always,
                 "unavailable": tools.custom_unavailable(t, scope)} for t in custom_tools.load(self.data_dir)]
        admin = (who or {}).get("role") == "admin"
        return {"builtins": builtins, "custom": mine,
                "on_call": [{"name": n, "described": bool((settings.get(n) or {}).get("described"))} for n in tools.ON_CALL],
                "trash": [{"name": t["name"], "label": t.get("label", ""), "kind": t.get("kind", ""),
                           "deleted": t.get("deleted", 0)} for t in custom_tools.trash(self.data_dir)
                          if not t.get("restored")][-50:],
                "can_edit": bool(admin and local), "admin": admin, "prompt_mode": access["prompt_mode"],
                "shell": "powershell" if tools.IS_WIN else "bash", "web_on": tools.WEB_ON,
                "everywhere": scope.everywhere}

    def function_on(self, name: str, names) -> bool | None:
        """For the software library: is this function switched on? None: it has no switch of its own."""
        if not names:
            return None
        return not any(tools.disabled_reason(t) for t in names) and (name != "browser" or bool(self.live.s["on"]))

    def switch_busy(self) -> bool:
        return bool(self.switching and not self.switching.get("done"))

    def claim_switch(self, name: str | None, force: bool = False) -> dict | None:
        """For the queue: mark the model as loading, but only if no request uses it. Requests that come after this
        are told the model is loading (`exclusive`), so none can slip in between the check and the reload."""
        with self.switch_lock, self.busy_lock:
            if self.switch_busy() or self.busy and not force:  # force: an admin chose to cut the running answer off
                return None
            self.switching = {"profile": name, "since": time.time(), "error": None, "done": False, "exclusive": True}
            self.unloaded = None
            self.last_active = time.time()
            return self.switching

    def same_engine(self, name: str) -> bool:
        """Is the running engine already right for this profile (only its instructions differ)? Then nothing reloads."""
        try:
            cfg = self.ctl.load_config(self.cfg["_path"])
            return self.ctl.engine_same(cfg, name) and self.engine_state() == "ready"
        except self.ctl.AiError:
            return False

    def reloads(self, name: str) -> bool:
        """Would switching to this profile now reload a model that is loaded, or change a Lab variant's priority and
        cores? Then it has to wait its turn, whoever asks and however."""
        if not self.ctl.read_state().get("engine") or self.engine_state() not in ("ready", "loading"):
            return False
        if not self.same_engine(name):
            return True
        if not self.res.lab_busy():
            return False
        s = self.res.current()["settings"]
        want = {"priority": s["priority"], "cores": s["cores"]} if s else None
        return want != self.ctl.read_state()["engine"].get("soft")

    def plain_switch(self, name: str, key: str = "", person: str = "") -> tuple[int, dict]:
        """A switch without "wait": at once when nothing is reloaded, else in the queue like every other one."""
        if not self.switch_busy() and name in self.ctl.load_config(self.cfg["_path"])["profiles"] and self.reloads(name):
            return self.queue_switch(name, key, person)
        return self.start_switch(name, key)

    def switch_check(self, name: str, key: str) -> tuple[int, dict]:
        """What a switch would do, asked before the person is: does it reload, and what would it wait for now."""
        if name not in self.ctl.load_config(self.cfg["_path"])["profiles"]:
            return 400, {"error": {"code": "unknown_profile", "message": f"unknown profile '{name}'"}}
        why = None if self.queue.sole(key) else (self.queue.work(key) or (None,))[0]
        return 200, {"ok": True, "reload": not self.same_engine(name), "why": why}

    def queue_switch(self, name: str, key: str, person: str, run_id: str = "", step: bool = False,
                     restore: bool = False) -> tuple[int, dict]:
        """Switch as soon as nothing else uses the model (POST /api/profile with "wait"). A step of an answer that
        needs no reload goes on at once and leaves the active profile alone: other answers may be using its texts.
        `restore`: the end of a chain puts the profile back it started with, the active profile too, once nobody else
        is answering. That also happens after the chain's page or run is gone, unless someone chose another profile.
        When the same page goes on before that, the first profile is still the one put back in the end."""
        if name not in self.ctl.load_config(self.cfg["_path"])["profiles"]:
            return 400, {"error": {"code": "unknown_profile", "message": f"unknown profile '{name}'"}}
        if restore:
            left, kept = self.ctl.read_state().get("profile"), self.queue.put_back(key)

            def back(item):
                if self.ctl.read_state().get("profile") == item["left"]:
                    self.ctl.ensure_engine(self.ctl.load_config(self.cfg["_path"]), item["profile"], quiet=True,
                                           say=self.loading_note)
            if kept and kept["left"] == left:
                kept["after"] = False
                return 202, {"ok": True, "profile": kept["profile"], "waiting": not self.same_engine(kept["profile"]),
                             "id": kept["id"]}
            waits = not self.same_engine(name)
            item = self.queue.add("profile", back, key=key, person=person, profile=name, own=True, lasts=True,
                                  more={"left": left})
            return 202, {"ok": True, "profile": name, "waiting": waits, "id": item["id"]}
        if step:
            self.queue.hold(key)  # first, so no queued change can take the model between the check and the answer
            self.queue.next_step(key)
            if self.same_engine(name):
                return 202, {"ok": True, "profile": name, "waiting": False,
                             "id": self.queue.done_now("profile", key=key, person=person, profile=name)}

        elif not self.switch_busy() and self.engine_state() == "ready" and not self.reloads(name):
            code, obj = self.start_switch(name, key)  # nothing to load (only its texts differ): nothing to wait for
            if code == 202:
                return code, {**obj, "waiting": False,
                              "id": self.queue.done_now("profile", key=key, person=person, profile=name)}

        def apply(item):
            was = self.ctl.read_state().get("profile")
            self.ctl.ensure_engine(self.ctl.load_config(self.cfg["_path"]), name, quiet=True, say=self.loading_note)
            if step:
                self.queue.moved(key, was, name)
        item = self.queue.add("profile", apply, key=key, person=person, profile=name, run_id=run_id, own=step)
        return 202, {"ok": True, "profile": name, "waiting": True, "id": item["id"]}

    def loading_note(self, text: str) -> None:
        """What a load that takes more than one try is doing (shown while it loads)."""
        if self.switching:
            self.switching["note"] = text

    def start_switch(self, name: str, key: str = "", res: dict | None = None) -> tuple[int, dict]:
        cfg = self.ctl.load_config(self.cfg["_path"])
        if res:  # a Lab variant's own resource settings
            cfg["_resources"] = res
        if name not in cfg["profiles"]:
            return 400, {"error": {"code": "unknown_profile", "message": f"unknown profile '{name}'"}}
        with self.switch_lock:
            if self.switching and not self.switching.get("done"):
                return 409, {"error": {"code": "busy", "message": "a model is already loading"}}
            self.switching = {"profile": name, "since": time.time(), "error": None, "done": False}
            self.unloaded = None
            self.touch()
        if key:
            self.queue.plain_switch(key)

        def run():
            sw = self.switching
            try:
                self.ctl.ensure_engine(cfg, name, quiet=True, say=self.loading_note)
                self.queue.loaded()
            except Exception as e:  # report any failure to the UI
                sw["error"] = str(e)
            finally:
                sw["done"] = True

        threading.Thread(target=run, daemon=True).start()
        return 202, {"ok": True, "profile": name}

    # ------------------------------------------------------------------ Model Lab test runs

    def lab_status(self) -> dict | None:
        r = self.lab_run
        if not r:
            return None
        st = r.state
        return {k: st.get(k) for k in ("id", "state", "phase", "profile", "done", "total", "current", "error", "restoring")} \
            | {"paused": r.paused.is_set(), "suite": r.plan["suite"].get("name")}

    def lab_engine(self, by: str = "") -> "testruns.Engine":
        def load(name: str, res: dict | None = None) -> None:
            for _ in range(600):  # someone else's model switch: wait for it, then ask for ours
                code, obj = self.start_switch(name, res=res)
                if code != 409:
                    break
                time.sleep(1)
            if code >= 400:
                raise testruns.RunError((obj.get("error") or {}).get("message") or f"couldn't load {name}")
            while not self.switching.get("done"):
                time.sleep(0.5)
            if self.switching.get("error"):
                raise testruns.RunError(f"loading {name} failed: {self.switching['error']}")

        def current():
            return self.ctl.read_state().get("profile") if self.engine_state() == "ready" else None

        def right(name, res):
            cfg = self.ctl.load_config(self.cfg["_path"])
            if res:
                cfg["_resources"] = res
            return self.engine_state() == "ready" and self.ctl.engine_same(cfg, name)

        def later(name):  # the run is over: from now on it is a waiting change of the person who started it
            mark, person, left = self.ctl.engine_mark(), by or "owner", self.ctl.read_state().get("profile")

            def back(item):
                # not when someone chose another one since, also one that needed no loading
                if self.ctl.engine_mark() == mark and self.ctl.read_state().get("profile") == left:
                    self.ctl.ensure_engine(self.ctl.load_config(self.cfg["_path"]), name, quiet=True, say=self.loading_note)
            self.queue.add("profile", back, key=f"{person}|lab", person=person, profile=name)
            return True
        return testruns.Engine(self.cfg["engine"]["engine_port"], load=load, current=current,
                               idle=lambda: not self.queue.others(), touch=self.touch, waits_for=self.queue.others,
                               right=right, mark=self.ctl.engine_mark, later=later,
                               ram=self.ctl.ram_info, report=lambda: resources.report(self.ctl.read_state()),
                               resolve=lambda c: resources.resolve(self.ctl.load_config(self.cfg["_path"]), c,
                                                                   self.ctl.read_state()))

    def lab_profile(self, name: str) -> dict:
        _, prof = self.ctl.profile(self.ctl.load_config(self.cfg["_path"]), name)
        return prof

    def gen_status(self) -> dict | None:
        return self.lab_gen.snapshot() if self.lab_gen else None

    def start_gen(self, request: dict, who: dict | None) -> tuple[int, dict]:
        """Generate test drafts with a model (testgen). One at a time, and never while a test run goes."""
        cfg = self.ctl.load_config(self.cfg["_path"])
        if str((request or {}).get("profile") or "") not in cfg["profiles"]:
            return 400, {"error": {"code": "unknown_profile", "message": "pick a profile that exists to write the tests"}}
        with self.lab_lock:
            if self.lab_run and self.lab_run.state["state"] in ("queued", "running"):
                return 409, {"error": {"code": "busy", "message": "a test run is going: generate tests after it"}}
            if self.lab_gen and self.lab_gen.state["state"] in ("queued", "running"):
                return 409, {"error": {"code": "busy", "message": "tests are already being generated"}}
            job = testgen.Job(self.data_dir, request, self.lab_engine(), by=(who or {}).get("name") or "")
            self.lab_gen = job
        threading.Thread(target=job.execute, daemon=True, name=f"lab-{job.state['id']}").start()
        return 202, {"ok": True, "gen": job.snapshot()}

    def start_lab(self, plan: dict, who: dict | None) -> tuple[int, dict]:
        cfg = self.ctl.load_config(self.cfg["_path"])
        names = {v["profile"] for v in plan["suite"]["variants"]}
        if plan["suite"].get("judge", {}).get("on"):
            names.add(plan["suite"]["judge"]["profile"])
        missing = sorted(n for n in names if n not in cfg["profiles"])
        if missing:
            return 400, {"error": {"code": "unknown_profile", "message": f"unknown profile(s): {', '.join(missing)}"}}
        with self.lab_lock:
            if self.lab_run and self.lab_run.state["state"] in ("queued", "running"):
                return 409, {"error": {"code": "busy", "message": "a test run is already going: stop it or wait"}}
            if self.lab_gen and self.lab_gen.state["state"] in ("queued", "running"):
                return 409, {"error": {"code": "busy", "message": "tests are being generated: wait or stop that first"}}
            run = testruns.Run(self.data_dir, plan, cfg, self.lab_engine((who or {}).get("name") or ""), self.lab_profile,
                               by=(who or {}).get("name") or "")
            run.save()
            self.lab_run = run
        threading.Thread(target=run.execute, daemon=True, name=f"lab-{run.id}").start()
        return 202, {"ok": True, "run": {"id": run.id, "total": len(run.order())}}

    # ------------------------------------------------------------------ chat store

    def chat_path(self, cid: str, base: Path | None = None) -> Path:
        return (base or self.chats_dir) / f"{cid}.json"

    def summary(self, path: Path) -> dict | None:
        mt = path.stat().st_mtime
        hit = self.summaries.get(str(path))
        if hit and hit[0] == mt:
            return hit[1]
        try:
            c = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        s = {"id": c.get("id", path.stem), "title": c.get("title") or "New chat", "updated": c.get("updated", 0),
             "created": c.get("created", 0), "profile": c.get("profile"), "pinned": bool(c.get("pinned")),
             "count": len(c.get("messages") or [])}
        self.summaries[str(path)] = (mt, s)
        return s

    @staticmethod
    def chat_text(c: dict) -> str:
        parts = [c.get("title") or ""]
        for m in c.get("messages") or []:
            if isinstance(m.get("content"), str):
                parts.append(m["content"])
            for a in m.get("attachments") or []:
                parts.append(a.get("name", ""))
        return "\n".join(parts).lower()

    def list_chats(self, q: str = "", base: Path | None = None) -> list[dict]:
        out = []
        q = q.strip().lower()
        for p in (base or self.chats_dir).glob("*.json"):
            s = self.summary(p)
            if not s:
                continue
            if q:
                try:
                    if q not in self.chat_text(json.loads(p.read_text(encoding="utf-8"))):
                        continue
                except (OSError, ValueError):
                    continue
            out.append(s)
        return sorted(out, key=lambda s: s["updated"], reverse=True)

    def write_chat(self, chat: dict, base: Path | None = None) -> dict:
        p = self.chat_path(chat["id"], base)
        with self.store_lock:
            if p.exists():
                try:
                    old = json.loads(p.read_text(encoding="utf-8"))
                    if old.get("updated", 0) > chat.get("updated", 0):
                        return old  # last write wins
                except (OSError, ValueError):
                    pass
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(chat, ensure_ascii=False), encoding="utf-8")
            atomic.replace(tmp, p)
        return chat

    @staticmethod
    def valid_chat(cid: str, chat) -> str | None:
        if not CHAT_ID.match(cid or ""):
            return "invalid chat id"
        if not isinstance(chat, dict) or not isinstance(chat.get("messages", []), list):
            return "a chat must be an object with a messages list"
        if chat.get("id", cid) != cid:
            return "id in body doesn't match the URL"
        return None


def make_handler(gw: Gateway):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "YSSVirusAssistant"
        _body_read = True  # set per request in route(); True for errors raised before routing
        sys_version = ""

        def setup(self):
            super().setup()
            try:
                self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass

        _csp = None   # other rules for this one answer (a page a model wrote)

        def log_request(self, code="-", size="-"):
            if self._csp:  # its address is a key: never in a log
                return
            if isinstance(code, int) and code >= 400 or str(code).startswith(("4", "5")):
                super().log_request(code, size)

        # -------------------------------------------------------------- helpers

        def end_headers(self):
            n = int(self.headers.get("Content-Length") or 0) if not self._body_read else 0
            if 0 < n <= 65536:
                # answered without reading a small body (refused early): read it now, so the leftover bytes
                # aren't taken as the next request, and so Windows doesn't reset the connection (losing this
                # answer) when a socket closes with unread data
                try:
                    self.rfile.read(n)
                except OSError:
                    pass
                self._body_read = True
            elif n:
                # a big unread body: end the connection instead of reading it all
                self.send_header("Connection", "close")
                self.close_connection = True
            self.send_header("Content-Security-Policy", self._csp or CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Permissions-Policy", "camera=(), microphone=(self), geolocation=()")  # mic: Voice
            self.send_header("Cross-Origin-Opener-Policy", "same-origin")
            origin = self.headers.get("Origin")
            if origin and origin in gw.cors:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Access-Control-Allow-Credentials", "true")
                self.send_header("Vary", "Origin")
            super().end_headers()

        def send_bytes(self, code: int, data: bytes, ctype: str, headers: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def send_response(self, code, message=None):
            self._status = code
            super().send_response(code, message)

        def audit(self, path: str) -> None:
            """Every request that changes something goes to the activity log, from this one place.
            Secrets in the body (passwords, tokens, codes) are dropped by logs.clean."""
            m = self.command
            if m not in ("POST", "PUT", "DELETE") or getattr(self, "_status", 0) == 0:
                return
            data = getattr(self, "_json", None)
            data = data if isinstance(data, dict) else {}
            if path == "/api/server":
                act = str(data.get("action") or "")
                kind = SERVER_KIND.get(act)
                if not kind or (act in ("load", "unload", "idle", "resources") and gw.relay) \
                        or (act == "resources" and data.get("do", "view") == "view"):
                    return  # a scan; or relayed: the AI PC logs it
                action, details = act, {k: v for k, v in data.items() if k != "action"}
            elif path.startswith("/api/chats/") and m == "DELETE":
                kind, action, details = "chats", "delete", {"chat": path.rsplit("/", 1)[1]}
            elif path == "/api/runs" or path.startswith("/api/runs/"):
                act = path[len("/api/runs"):].strip("/").split("/")
                act = act[1] if len(act) == 2 else "start" if act == [""] else ""
                if act not in ("start", "stop", "answer", "steer"):
                    return  # the runner page's own beats and its claim aren't logged one by one
                kind, action = "chats", f"answer on this PC: {act}"
                details = {k: v for k, v in data.items() if k in ("chat_id", "msg_id", "mode", "answer")}
            elif path == "/lora-adapters" or path == "/api/lora":
                raw = getattr(self, "_raw", b"") or b""
                try:
                    details = {"adapters": json.loads(raw)} if raw else {}
                except ValueError:
                    details = {}
                kind, action = "adapter", "set"
            elif path.startswith("/api/lab/"):
                kind, action = "lab", path[len("/api/lab/"):][:80]
                details = {k: v for k, v in data.items() if k in ("id", "profile", "suite", "run", "key", "name", "score",
                                                                   "thumbs", "restore", "repeat", "rerun", "mode",
                                                                   "count", "template")}
            elif path == "/api/tools/live":
                if data.get("action") not in ("pause", "resume", "takeover", "handback", "close"):
                    return  # the person's own clicks and typing in the live browser: never logged
                kind, action, details = "system", f"live browser: {data['action']}", {"chat": str(data.get("chat") or "")[:64]}
            elif path == "/api/chains":
                kind, action, details = "model", f"chains: {str(data.get('action') or 'change')[:40]}", chains.logged(data)
            elif path in AUDIT:
                kind, action = AUDIT[path]
                action = "cancel switch" if path == "/api/profile" and m == "DELETE" else str(data.get("action") or action)
                keep = AUDIT_KEYS.get(path)
                src = data if keep is None else {**data, **(data.get("tool") or {} if isinstance(data.get("tool"), dict) else {})}
                details = {k: v for k, v in src.items() if k != "action" and (keep is None or k in keep)}
            else:
                return
            who = self._who if isinstance(self._who, dict) else None
            status = self._status
            user = data.get("username") if path == "/api/login" else None
            try:
                gw.activity.add(kind, action, who, self.client_address[0], ok=200 <= status < 300, status=status,
                                user=user, details=details or None)
            except OSError as e:
                print(f"activity log: {e}", flush=True)

        def send_json(self, code: int, obj, headers: dict | None = None):
            self.send_bytes(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json",
                            {"Cache-Control": "no-store", **(headers or {})})

        def error(self, code: int, kind: str, message: str):
            self.send_json(code, {"error": {"code": kind, "message": message}})

        def read_body(self) -> bytes | None:
            body = self._read_body()
            self._raw = body if body is not None and len(body) <= 65536 else b""
            return body

        def _read_body(self) -> bytes | None:
            self._body_read = True
            n = int(self.headers.get("Content-Length") or 0)
            if n > gw.max_body:
                if n <= 4 * gw.max_body:  # read it first, or the sender gets a reset instead of this answer
                    left = n
                    while left > 0 and (chunk := self.rfile.read(min(left, 1 << 20))):
                        left -= len(chunk)
                self.error(413, "too_large", f"request is larger than {gw.max_body // 2**20} MB")
                self.close_connection = True
                return None
            return self.rfile.read(n) if n else b""

        def read_json(self):
            body = self.read_body()
            if body is None:
                return None, False
            try:
                self._json = json.loads(body) if body else None
                return self._json, True
            except ValueError:
                self.error(400, "bad_json", "the request body isn't valid JSON")
                return None, False

        # -------------------------------------------------------------- routing

        def do_GET(self):
            self.route()

        def do_HEAD(self):
            self.route()

        def do_POST(self):
            self.route()

        def do_PUT(self):
            self.route()

        def do_DELETE(self):
            self.route()

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Voice-Context, X-Page")
            self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def local_client(self) -> bool:
            return gw.ctl.is_loopback(self.client_address[0])

        def runner_run(self) -> dict | None:
            """The run whose runner page sent this request (its token, from this PC's loopback only), or None."""
            if getattr(self, "_run", Ellipsis) is Ellipsis:
                b = self.headers.get("Authorization", "")
                tok = b[7:].strip() if b.startswith("Bearer ") else ""
                self._run = gw.runs.by_token(tok) if tok and self.local_client() else None
            return self._run

        def local_trusted(self) -> bool:
            """On the PC itself, asking for it by a localhost name. A web page that points its own domain
            at 127.0.0.1 (DNS rebinding) sends its own name in Host, so it never counts as this PC.
            A runner page counts as the device that started its run, never as this PC on its own."""
            run = self.runner_run()
            if run is not None:
                return bool(run["local"])
            if not self.local_client():
                return False
            host = self.headers.get("Host", "")
            host = host[1:host.index("]")] if host.startswith("[") and "]" in host else host.rsplit(":", 1)[0]
            return host.lower() in ("localhost", "127.0.0.1", "::1") or host.startswith("127.")

        def me(self) -> dict | None:
            if self._who is Ellipsis:
                run = self.runner_run()
                self._who = gw.runner_who(run) if run is not None else gw.identify(self.headers, self.local_trusted())
            return self._who

        def caller_key(self) -> str:
            """Who is asking, for the switch queue: the run whose page this is, else this one page (its random X-Page
            id, always with the person's name, so knowing an id is no use to anyone else). Programs and older pages
            send none: the person on this device."""
            run = self.runner_run()
            if run is not None:
                return f"run:{run['id']}"
            page = self.headers.get("X-Page", "")
            return f"{self.person().lower()}|" + (f"page:{page}" if PAGE_ID.match(page) else self.client_address[0])

        def switch_caller(self, run_id: str) -> tuple[str, str]:
            """(key, run id) of a queued switch. Only your own, running answer can be named as the one that asks."""
            run = self.runner_run()
            if run is None and run_id:
                run = gw.runs.get(run_id, self.me().get("name"))
            if run is None:
                return self.caller_key(), ""
            if run["state"] not in runner.ACTIVE or (run_id and run_id != run["id"]):
                raise runner.RunError(409, "ended", "that answer isn't running")
            return f"run:{run['id']}", run["id"]

        def signed_in(self) -> bool:
            w = self.me()
            return w is not None and w.get("via") != "setup"

        def host_ok(self) -> bool:
            """Without a password, answer only requests addressed to this PC (blocks DNS rebinding)."""
            if gw.auth_required or gw.ctl.is_sharing(gw.cfg):
                return True
            host = self.headers.get("Host", "")
            host = host[1:host.index("]")] if host.startswith("[") and "]" in host else host.rsplit(":", 1)[0]
            return host.lower() in ("localhost", "127.0.0.1", "::1") or host.startswith("127.")

        def origin_ok(self) -> bool:
            """Changes must come from this app, not from another website open in the same browser."""
            if self.command in ("GET", "HEAD", "OPTIONS"):
                return True
            origin = self.headers.get("Origin")
            if origin is None:
                return True  # not a browser page (CLI, scripts)
            return origin in (f"http://{self.headers.get('Host', '')}", f"https://{self.headers.get('Host', '')}") \
                or origin in gw.cors

        def route(self):
            self._who = Ellipsis
            self._run = Ellipsis
            self._json = self._raw = None
            self._status = 0
            self._body_read = False
            self._csp = None
            url = urlsplit(self.path)
            path = url.path
            try:
                if path.startswith(showfiles.ROOT):
                    return self.show_file(path, parse_qs(url.query))
                if path.startswith("/api/") or path.startswith(PROXY_PREFIXES):
                    if not self.host_ok():
                        return self.error(403, "bad_host", "open the app at http://127.0.0.1 or localhost")
                    if not self.origin_ok():
                        return self.error(403, "bad_origin", "requests from other websites aren't allowed")
                if gw.relay and (path.startswith("/api/") or path.startswith(PROXY_PREFIXES)) \
                        and path not in ("/api/server", "/api/login", "/api/logout", "/api/logs/activity", "/api/makefile") \
                        and not path.startswith("/api/tools"):
                    if not self.signed_in():
                        return self.error(401, "unauthorized", "log in first")
                    return self.relay()
                if path.startswith("/api/"):
                    try:
                        return self.api(path, parse_qs(url.query))
                    finally:
                        self.audit(path)
                if path.startswith(PROXY_PREFIXES):
                    if not self.signed_in():
                        return self.error(401, "unauthorized", "log in first")
                    if path.startswith("/slots") and self.command != "GET":   # saving and clearing what was read is parking.py's alone
                        return self.error(403, "not_allowed", "only the app itself does this")
                    try:
                        return self.proxy()
                    finally:
                        if path == "/lora-adapters":
                            self.audit(path)
                if self.command in ("GET", "HEAD"):
                    return self.static(path)
                return self.error(404, "not_found", "no such endpoint")
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                self.close_connection = True

        def show_file(self, path: str, query: dict):
            """A file an AI made, by its ticket (showfiles.py). No sign-in: the ticket is the key, and a page a model
            wrote runs without anyone's sign-in. Whatever is answered here carries the sandbox rules."""
            ticket, _, rel = path[len(showfiles.ROOT):].partition("/")
            self._csp = showfiles.page_csp(self.headers.get("Host", ""), ticket)
            if self.command not in ("GET", "HEAD"):
                return self.error(405, "method", "GET only")
            if not self.host_ok():
                return self.error(403, "bad_host", "open the app at http://127.0.0.1 or localhost")
            if gw.relay and not gw.shows.has(ticket):
                return self.relay()   # made on the PC that runs the AI
            f = gw.shows.find(ticket, unquote(rel))
            if f is None:
                return self.error(404, "not_found", "that file isn't there (any more); open the result again")
            if (query.get("as") or [""])[0] == "view" and showfiles.kind_of(f.name) == "cad":   # turned into triangles first, in the CAD box
                try:
                    f = cad.drawn(f, gw.data_dir)
                except (cad.CadError, OSError) as e:
                    return self.error(503, "cant_draw", str(e))
            try:
                return showfiles.send(self, f, download=(query.get("download") or [""])[0] == "1")
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                raise
            except OSError as e:
                return self.error(404, "not_found", f"that file can't be read: {e.strerror or e}")

        # -------------------------------------------------------------- static files

        def make_file(self):
            """A real file from what an answer holds (makefile.py). It goes to the page that asked, nowhere on this PC."""
            data, good = self.read_json()
            if not good:
                return
            data = data if isinstance(data, dict) else {}
            name, text = str(data.get("name") or ""), data.get("text")
            try:
                if data.get("view"):
                    if not isinstance(text, str) or len(text) > makefile.MAX_TEXT:
                        raise makefile.MakeError("that is too much text for one file")
                    return self.send_json(200, {"sheets": makefile.view(text)})
                pics = data.get("pictures")
                out, ctype = makefile.make(name, text, pics if isinstance(pics, list) else [], str(data.get("paper") or "a4"), gw.ctl.find_browser)
            except makefile.MakeError as e:
                return self.error(422, "cant_make", str(e)[:1].upper() + str(e)[1:])
            return self.send_bytes(200, out, ctype, {"Cache-Control": "no-store"})

        def static(self, path: str):
            rel = unquote(path).lstrip("/") or "index.html"
            target = (gw.web / rel).resolve()
            if gw.web not in target.parents and target != gw.web or not target.is_file():
                if "." not in Path(rel).name:  # an app route: serve the app
                    target = gw.web / "index.html"
                else:
                    return self.error(404, "not_found", "file not found")
            st = target.stat()
            etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
            immutable = rel.startswith("vendor/")
            if rel == "draw.html":   # draws diagrams a model wrote: a box without this app's sign-in, storage or network
                self._csp = draw_csp(self.headers.get("Host", ""))
            headers = {"ETag": etag,
                       "Cache-Control": "public, max-age=31536000, immutable" if immutable else "no-cache"}
            if self.headers.get("If-None-Match") == etag:
                self.send_response(304)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            ctype = MIME.get(target.suffix.lower(), "application/octet-stream")
            self.send_bytes(200, target.read_bytes(), ctype, headers)

        # -------------------------------------------------------------- relay to another computer

        def relay(self, body: bytes | None = None):
            """Pass this request to the computer that runs the AI, streaming answers straight through."""
            if body is None and self.command in ("POST", "PUT"):
                body = self.read_body()
                if body is None:
                    return
            path = self.path
            conn = gw.relay_conn(900 if path.startswith(PROXY_PREFIXES) else 60)
            try:
                conn.request(self.command, path, body=body, headers={
                    "Content-Type": self.headers.get("Content-Type", "application/json"),
                    "Accept": self.headers.get("Accept", "*/*"),
                    **({"Range": self.headers["Range"]} if self._csp and self.headers.get("Range") else {}),
                    # a long talk's earlier text (voice), so the AI PC's whisper gets the same context
                    **({"X-Voice-Context": self.headers["X-Voice-Context"]} if self.headers.get("X-Voice-Context") else {}),
                    # which page asks: everyone here shares one sign-in on that PC (switchqueue)
                    **({"X-Page": self.headers["X-Page"]} if PAGE_ID.match(self.headers.get("X-Page", "")) else {}),
                    **gw.relay_headers()})
                resp = conn.getresponse()
            except OSError:
                conn.close()
                return self.error(502, "relay_offline", f"can't reach {gw.relay_name()}, the PC that runs the AI. "
                                  "Is it on, with the assistant running and sharing on?")
            ctype = resp.getheader("Content-Type", "application/octet-stream")
            if "text/event-stream" not in ctype:
                data = resp.read()
                conn.close()
                if urlsplit(path).path == "/api/status" and resp.status == 200:
                    try:
                        st = json.loads(data)
                        st["relay"] = {"url": gw.ctl.gateway_url(gw.cfg), "name": gw.relay_name()}
                        if not (st.get("auth") or {}).get("ok", True):
                            # the saved sign-in stopped working: the app asks for that PC's username and password
                            st["auth"] = {"required": True, "ok": False, "mode": "accounts", "relay": True}
                        data = json.dumps(st, ensure_ascii=False).encode()
                    except ValueError:
                        pass
                if resp.status == 401:
                    return self.error(401, "unauthorized", f"{gw.relay_name()} didn't accept the saved password")
                headers = {"Cache-Control": "no-store"}
                for k in ("Content-Disposition", *(("Content-Range", "Accept-Ranges", "Access-Control-Allow-Origin") if self._csp else ())):
                    if resp.getheader(k):
                        headers[k] = resp.getheader(k)
                return self.send_bytes(resp.status, data, ctype, headers)
            self.send_response(resp.status)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            try:
                while chunk := resp.read1(65536):
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass  # the browser stopped: closing the other connection cancels the generation there
            finally:
                try:
                    conn.sock and conn.sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                conn.close()

        def relay_login(self):
            """Signing in while relaying: check the password with the other PC and remember it."""
            ip = self.client_address[0]
            if not self.local_client():
                return self.error(403, "local_only", "sign in on this PC itself")
            if not gw.login_allowed(ip):
                return self.error(429, "too_many_tries", "too many wrong tries; wait a minute")
            data, good = self.read_json()
            if not good:
                return
            data = data if isinstance(data, dict) else {}
            tok = str(data.get("token", "")).strip()
            url = gw.ctl.gateway_url(gw.cfg)
            try:
                if not tok:  # username + password (+ code) for the other PC: it hands this PC a token
                    res = gw.ctl.sign_in_remote(url, str(data.get("username", "")), str(data.get("password", "")),
                                                str(data.get("ticket", "")), str(data.get("code", "")))
                    if res.get("mfa"):
                        return self.send_json(200, {"ok": False, "mfa": True, "ticket": res["ticket"]})
                    tok = res["token"]
                cfg = gw.ctl.connect(gw.cfg, url, token=tok)
            except gw.ctl.AiError as e:
                gw.fails.setdefault(ip, []).append(time.time())
                return self.error(401, "wrong_token", str(e))
            gw.reload_settings(cfg)
            return self.send_json(200, {"ok": True})

        # -------------------------------------------------------------- proxy

        def proxy(self):
            work = self.command == "POST"
            if work:
                gw.touch(+1)
            try:
                self._proxy()
            finally:
                if work:
                    gw.touch(-1)

        def _proxy(self):
            body = self.read_body() if self.command in ("POST", "PUT") else None
            if body is None and self.command in ("POST", "PUT"):
                return
            gen = self.command == "POST" and self.path.split("?")[0] in GEN_PATHS
            if not gen:
                return self._forward(body, False)
            if gw.switch_busy() and gw.switching.get("exclusive"):  # a queued change just took the free model
                return self.error(503, "engine_loading", "the model is loading; try again in a moment")
            key = self.caller_key()
            gw.queue.began(key)
            self._asked_tools = False
            try:
                return self._generate(body)
            finally:
                gw.queue.ended(key, more=self._asked_tools)

        def _generate(self, body):
            gw.settle()
            gw.gen(+1)
            released = [False]

            def release():  # stops counting as live the moment its browser is seen gone (or when it ends)
                with gw.busy_lock:
                    if not released[0]:
                        released[0] = True
                        gw.gen_live -= 1
            self._release = release
            try:
                self._forward(body, True)
            finally:
                release()

        def _forward(self, body, gen: bool):
            conn = http.client.HTTPConnection("127.0.0.1", int(gw.cfg["engine"]["engine_port"]), timeout=None if gen else 900)
            # no time limit on an answer: a slow PC may need long for one piece. The guard tells slow from stopped.
            watch_ = gw.guard.add() if gen else None
            try:
                return self._forward_on(conn, body, gen, watch_)
            finally:
                if watch_:
                    gw.guard.drop(watch_)

        def _cut(self, why: str) -> tuple[str, str]:
            return ("engine_gave_up", "The AI stopped responding again and again, so it was unloaded. Settings → Server has a report about this PC") \
                if why == "gave up" else ("engine_restarted", "The AI was loaded again")

        def _forward_on(self, conn, body, gen: bool, watch_):
            try:
                conn.request(self.command, self.path, body=body,
                             headers={"Content-Type": self.headers.get("Content-Type", "application/json"),
                                      "Accept": self.headers.get("Accept", "*/*")})
                resp = conn.getresponse()
            except OSError:
                conn.close()
                if watch_ and watch_.why:
                    code, text = self._cut(watch_.why)
                    return self.error(503, "engine_loading" if code == "engine_restarted" else code, text)
                state = gw.engine_state()
                if state == "loading":
                    return self.error(503, "engine_loading", "the model is loading; try again in a moment")
                if gw.unloaded:
                    return self.error(503, "engine_stopped", "the model was unloaded to free memory; load it again")
                return self.error(503, "engine_stopped", "the engine isn't running. Start it with `ai start web`")
            if resp.status == 503:
                resp.read()
                conn.close()
                return self.error(503, "engine_loading", "the model is loading; try again in a moment")
            ctype = resp.getheader("Content-Type", "application/octet-stream")
            if "text/event-stream" not in ctype:
                data = resp.read()
                conn.close()
                return self.send_bytes(resp.status, data, ctype, {"Cache-Control": "no-store"})
            self.send_response(resp.status)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            # Notice at once when the browser goes away, even while the engine sends nothing (reading a long
            # prompt): every half second, and whenever a new request to the model comes in (settle). Closing
            # upstream then cancels the work in the engine.
            client = self.connection
            done = threading.Event()

            def gone() -> bool:
                if done.is_set():
                    return False
                try:
                    readable, _, _ = select.select([client], [], [], 0)
                    if not readable:
                        return False
                    still = client.recv(1, socket.MSG_PEEK)
                except (OSError, ValueError):
                    still = b""
                if still:
                    return False  # it sent more (never expected here): not gone
                if gen:
                    gw.cancelled_at = time.time()
                    self._release()
                done.set()
                try:
                    conn.sock and conn.sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                return True

            def watch():
                while not done.wait(0.5):
                    gone()

            key = object()
            with gw.busy_lock:
                gw.streams[key] = gone
            threading.Thread(target=watch, daemon=True).start()
            tail = b""
            try:
                while chunk := resp.read1(65536):
                    if watch_:
                        watch_.last = time.time()
                        gw.pace.heard(chunk)
                    if gen:  # it ends by asking for actions: this answer comes back with their results (switchqueue)
                        tail = tail[-2048:] + chunk
                        self._asked_tools = self._asked_tools or TOOLS_NEXT.search(tail) is not None
                    self.wfile.write(chunk)
                    self.wfile.flush()
                if gen:
                    gw.pace.heard(tail, end=True)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError, ValueError, http.client.HTTPException):
                # the browser stopped: closing upstream below cancels the generation; the next request waits
                # until the engine has let go of it (settle)
                if gen and not done.is_set():
                    gw.cancelled_at = time.time()
            finally:
                if watch_ and watch_.why and not done.is_set():  # the page must not take this for the end of the answer
                    code, text = self._cut(watch_.why)
                    try:
                        self.wfile.write(b"\n\ndata: " + json.dumps({"error": {"type": code, "message": text}}).encode() + b"\n\n")
                        self.wfile.flush()
                    except (OSError, ValueError):
                        pass
                done.set()
                with gw.busy_lock:
                    gw.streams.pop(key, None)
                try:
                    conn.sock and conn.sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                conn.close()

        # -------------------------------------------------------------- API

        def api(self, path: str, query: dict):
            m = self.command
            if path == "/api/status" and m in ("GET", "HEAD"):
                return self.send_json(200, gw.status(self.me(), self.caller_key(), (query.get("switch") or [""])[0]))
            if path == "/api/login" and m == "POST":
                return self.relay_login() if gw.relay else self.login()
            if path == "/api/logout" and m == "POST":
                self.me()  # who signed out, for the activity log
                for part in self.headers.get("Cookie", "").split(";"):
                    k, _, v = part.strip().partition("=")
                    if k == "ai_session":
                        gw.accounts.end_session(v)
                return self.send_json(200, {"ok": True},
                                      {"Set-Cookie": "ai_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"})
            if path == "/api/account" and m == "POST" and (self.me() or {}).get("via") == "setup":
                return self.account()  # first run on the PC itself: make the owner's account
            if not self.signed_in():
                return self.error(401, "unauthorized", "log in first")
            if path == "/api/account":
                return self.account()
            if path == "/api/users":
                return self.users()
            if path == "/api/makefile" and m == "POST":
                return self.make_file()
            if path == "/api/server" and m == "GET":
                return self.send_json(200, gw.server_info(self.local_client()))
            if path == "/api/server" and m == "POST":
                return self.server_action()
            if path == "/api/profiles" and m == "GET":
                return self.send_json(200, gw.profiles())
            if path == "/api/profile" and m == "POST":
                data, good = self.read_json()
                if not good:
                    return
                data = data if isinstance(data, dict) else {}
                if data.get("now"):  # an admin: apply a waiting change at once, whatever that cuts off
                    if (self.me() or {}).get("role") != "admin" or self.runner_run() is not None:
                        return self.error(403, "admin_only", "only an admin can apply a waiting change at once")
                    r = gw.queue.apply_now(str(data["now"]), confirm=data.get("confirm") is True)
                    if r is None:
                        return self.error(404, "not_waiting", "that change isn't waiting any more")
                    if r:
                        who = f" ({r['by']})" if r["by"] else ""
                        return self.send_json(409, {"error": {"code": "interrupts", "message":
                                              f"{r['interrupts']}{who}: applying this now cuts that off", **r}})
                    return self.send_json(202, {"ok": True, "id": data["now"]})
                if data.get("check"):
                    code, obj = gw.switch_check(str(data.get("name", "")), self.caller_key())
                    return self.send_json(code, obj)
                if data.get("wait") is not True:
                    code, obj = gw.plain_switch(str(data.get("name", "")), self.caller_key(), self.person())
                    return self.send_json(code, obj)
                try:
                    key, run_id = self.switch_caller(str(data.get("run_id") or ""))
                except runner.RunError as e:
                    return self.error(e.status, e.code, e.message)
                code, obj = gw.queue_switch(str(data.get("name", "")), key, self.person(), run_id,
                                            step=data.get("step") is True or bool(run_id),
                                            restore=data.get("restore") is True)
                return self.send_json(code, obj)
            if path == "/api/profile" and m == "DELETE":
                run = self.runner_run()
                try:
                    gone = gw.queue.cancel(self.caller_key(), self.person(), id=(query.get("id") or [""])[0],
                                           admin=run is None and (self.me() or {}).get("role") == "admin")
                except PermissionError as e:
                    return self.error(403, "not_yours", str(e))
                return self.send_json(200, {"ok": True, "cancelled": gone})
            if path == "/api/answering" and m == "POST":  # a page's beat while it works on an answer (switchqueue)
                data, good = self.read_json()
                if not good:
                    return
                if not isinstance(data, dict) or not isinstance(data.get("on"), bool):
                    return self.error(400, "bad_value", "on must be true or false")
                gw.queue.beat(self.caller_key(), data["on"])
                return self.send_json(200, {"ok": True})
            if path == "/api/lora" and m == "POST":
                body = self.read_body()
                if body is None:
                    return
                try:
                    code, out = gw.engine_request("POST", "/lora-adapters", body)
                except OSError:
                    return self.error(503, "engine_stopped", "the engine isn't running")
                return self.send_bytes(code, out, "application/json")
            if path == "/api/config":
                me = self.me() or {}
                can_edit = me.get("role") == "admin" and self.local_trusted()
                if m == "GET":
                    return self.send_json(200, gw.config_view(can_edit))
                if m != "POST":
                    return self.error(405, "method", "GET or POST")
                data, good = self.read_json()
                if not good:
                    return
                if me.get("role") != "admin":
                    return self.error(403, "admin_only", "only an admin can change models and profiles")
                if not self.local_trusted():
                    return self.error(403, "local_only", "models and profiles can only be changed on the PC that runs the AI")
                code, obj = gw.config_change(data if isinstance(data, dict) else {}, me)
                return self.send_json(code, obj)
            if path == "/api/chains":
                return self.chains_api()
            if path == "/api/models":
                return self.models_api()
            if path == "/api/tools" or path.startswith("/api/tools/"):
                return self.tools_api(path, query)
            if path == "/api/logs" or path.startswith("/api/logs/"):
                return self.logs_api(path, query)
            if path == "/api/memory" or path.startswith("/api/memory/"):
                return self.memory_api(path)
            if path == "/api/templates":
                return self.templates_api()
            if path in ("/api/words", "/api/words/for"):
                return self.words_api(path, query)
            if path == "/api/network":
                return self.network_api()
            if path in ("/api/projects", "/api/projects/for"):
                return self.projects_api(path)
            if path == "/api/notify" or path.startswith("/api/notify/"):
                return self.notify_api(path)
            if path == "/api/training" or path.startswith("/api/training/"):
                return self.training_api(path)
            if path == "/api/voice" or path.startswith("/api/voice/"):
                return self.voice_api(path, query)
            if path == "/api/lab" or path.startswith("/api/lab/"):
                return self.lab_api(path, query)
            if path == "/api/calendar":
                return self.calendar_api()
            if path == "/api/schedules":
                return self.schedules_api(path, query)
            if path == "/api/gmail":
                return self.gmail_api()
            if path == "/api/runs" or path.startswith("/api/runs/"):
                return self.runs_api(path, query)
            if path.startswith("/api/chats"):
                if gw.chats_dir is None:
                    return self.error(404, "history_off", "server history is turned off (server.history)")
                return self.chats(path, query)
            return self.error(404, "not_found", "no such endpoint")

        def chains_api(self):
            """Saved chains and their settings: anyone who can chat reads them (their chats use them), admins change
            them, from any device."""
            m, me = self.command, self.me() or {}
            try:
                if m in ("GET", "HEAD"):
                    return self.send_json(200, gw.chains_view(gw.chains.load(), me))
                if m != "POST":
                    return self.error(405, "method", "GET or POST")
                data, good = self.read_json()
                if not good:
                    return
                if me.get("role") != "admin":
                    return self.error(403, "admin_only", "only an admin can change chains")
                if self.runner_run() is not None and not (isinstance(data, dict) and data.get("action") == "save"
                                                          and isinstance(data.get("chain"), dict) and not data["chain"].get("id")):
                    # an answer on this PC may add the chain its person said yes to, never change or delete one
                    return self.error(403, "new_only", "an answer can only add a new chain")
                state = gw.chains.change(data if isinstance(data, dict) else {})
                return self.send_json(200, gw.chains_view(state, me))
            except chains.Stale as e:  # with the current state, so the page can show it straight away
                now = gw.chains_view(gw.chains.load(), me)
                return self.send_json(e.status, {**now, "error": {"code": e.code, "message": str(e), "current": now}})
            except chains.ChainError as e:
                return self.error(e.status, e.code, str(e))

        def models_api(self):
            """Models page. Admins only; anything that downloads, deletes or changes config.toml only on this PC
            itself (local_trusted). Searching and looking things up only read from the internet."""
            me = self.me() or {}
            if me.get("role") != "admin":
                return self.error(403, "admin_only", "only an admin can manage models")
            m = self.command
            if m in ("GET", "HEAD"):
                try:
                    return self.send_json(200, {**gw.models_view(), "can_edit": self.local_trusted()})
                except gw.ctl.AiError as e:
                    return self.error(500, "config", str(e))
            if m != "POST":
                return self.error(405, "method", "GET or POST")
            data, good = self.read_json()
            if not good:
                return
            data = data if isinstance(data, dict) else {}
            if str(data.get("action") or "") not in ("search", "look") and not self.local_trusted():
                return self.error(403, "local_only", "models can only be installed or removed on the PC that runs the AI")
            code, obj = gw.models_change(data, me)
            if code == 200 and obj.get("freed") is not None:
                self._json = {**data, "freed_gb": round(obj["freed"] / 1e9, 2)}  # for the activity log
            return self.send_json(code, {**obj, "can_edit": self.local_trusted()} if code == 200 else obj)

        def lab_api(self, path: str, query: dict):
            """Model Lab. Admins only. Reading works from any device; presets (they change how chats behave) only
            change on this PC; starting a run only from this PC (it uses Docker and the engine); stopping, pausing,
            tests, suites, ratings and datasets from any admin device."""
            m = self.command
            me = self.me() or {}
            if path == "/api/lab/preset/active" and m in ("GET", "HEAD"):
                # what chats with this profile send besides the chat (pre-messages, context blocks): every signed-in
                # person's chats use it, so anyone who can chat may read it; only admins on this PC change it
                prof = (query.get("profile") or [""])[0]
                try:
                    p = lab.preset(gw.data_dir, prof) if prof else {"v": 0, "pre_messages": [], "context": []}
                except lab.LabError as e:
                    return self.error(400, "bad_request", str(e))
                return self.send_json(200, {"v": p.get("v", 0), "pre_messages": p.get("pre_messages") or [],
                                            "context": [c for c in p.get("context") or [] if c.get("on", True)]})
            if me.get("role") != "admin":
                return self.error(403, "admin_only", "model comparison and training is for admins")
            local = self.local_trusted()
            q = lambda k: (query.get(k) or [""])[0]  # noqa: E731
            data = None
            if m == "POST":
                data, good = self.read_json()
                if not good:
                    return
                data = data if isinstance(data, dict) else {}
            elif m not in ("GET", "HEAD"):
                return self.error(405, "method", "GET or POST")
            d = gw.data_dir
            who = me.get("name") or ""
            parts = [unquote(x) for x in path.split("/")[3:]]  # /api/lab/<a>/<b>/<c>
            a = parts[0] if parts else ""
            try:
                if not a and m == "GET":
                    cfg = gw.ctl.load_config(gw.cfg["_path"])
                    return self.send_json(200, {
                        "tests": lab.tests(d), "suites": lab.suites(d), "datasets": lab.datasets(d),
                        "templates": lab.templates(d), "gen": gw.gen_status(),
                        "runs": testruns.list_runs(d, 100), "job": gw.lab_status(),
                        "profiles": {n: {"model": p.get("model"), "description": p.get("description", ""),
                                         "system": p.get("system", ""), "temperature": p.get("temperature"),
                                         "top_p": p.get("top_p"), "loras": p.get("loras") or []}
                                     for n, p in cfg["profiles"].items()},
                        "current": gw.ctl.read_state().get("profile"), "resources": gw.res.brief(),
                        "docker": sandbox.status()["linux"], "can_run": local, "can_edit_presets": local,
                        "image": sandbox.SETTINGS["image"]})
                if a == "bench":   # the ready-made tests (labpack.py)
                    if m == "POST":
                        known = gw.ctl.load_config(gw.cfg["_path"])["profiles"]
                        profs = data.get("profiles") if isinstance(data.get("profiles"), list) else []
                        if not all(isinstance(p, str) and p in known for p in profs):
                            return self.error(400, "unknown_profile", "unknown profile")
                        cats = data.get("categories") if isinstance(data.get("categories"), list) else []
                        return self.send_json(200, {"ok": True, **labpack.add(d, cats, data.get("level"), profs, by=who)})
                    up = sandbox.status()["linux"]["ok"]
                    return self.send_json(200, {**labpack.view(d), "kits": {"browser": gw.live.kit.view(up), "media": gw.live.media.view(up), "cad": gw.live.cad.view(up)}})
                if a == "generate":
                    if m == "GET":
                        return self.send_json(200, {"gen": gw.gen_status()})
                    if parts[1:] == ["stop"]:
                        if gw.lab_gen:
                            gw.lab_gen.stop.set()
                        return self.send_json(200, {"ok": True})
                    if not local:
                        return self.error(403, "local_only", "tests can only be generated on the PC that runs the AI")
                    code, obj = gw.start_gen(data, me)
                    return self.send_json(code, obj)
                if a in ("tests", "suites", "templates"):
                    kind = a
                    if m == "GET" and len(parts) == 2:
                        return self.send_json(200, lab.get(d, kind, parts[1]))
                    if m == "POST" and len(parts) == 1:
                        item = lab.save(d, kind, data.get("values") or {}, data.get("id") or None, by=who)
                        return self.send_json(200, {"ok": True, "item": item})
                    if m == "POST" and parts[1:] == ["archive"]:
                        lab.archive(d, kind, str(data.get("id") or ""))
                        return self.send_json(200, {"ok": True})
                if a == "preset":
                    if m == "GET":
                        return self.send_json(200, lab.preset_doc(d, q("profile")))
                    if not local:
                        return self.error(403, "local_only", "presets can only be changed on the PC that runs the AI")
                    prof = str(data.get("profile") or "")
                    if prof not in gw.ctl.load_config(gw.cfg["_path"])["profiles"]:
                        return self.error(400, "unknown_profile", f"unknown profile '{prof}'")
                    if data.get("restore") is not None:
                        v = lab.restore_preset(d, prof, int(data["restore"]), by=who)
                    else:
                        v = lab.save_preset(d, prof, data.get("values") or {}, by=who, note=str(data.get("note") or ""))
                    return self.send_json(200, {"ok": True, "version": v})
                if a == "runs":
                    if m == "GET" and len(parts) == 1:
                        return self.send_json(200, {"runs": testruns.list_runs(d, 200), "job": gw.lab_status()})
                    if m == "POST" and len(parts) == 1:
                        if not local:
                            return self.error(403, "local_only", "runs can only be started on the PC that runs the AI")
                        if data.get("rerun"):
                            plan = testruns.get_run(d, str(data["rerun"]))["plan"]
                        else:
                            plan = testruns.plan_for(d, str(data.get("suite") or ""))
                        if data.get("repeat"):
                            plan["suite"]["repeat"] = lab._num(data["repeat"], "repeat", 1, 100, integer=True)
                        if data.get("variants"):
                            plan["suite"]["variants"] = [lab.clean_variant(v, i) for i, v in enumerate(data["variants"])]
                        if data.get("resources"):  # compare the same tests under several resource settings
                            plan = testruns.with_resources(plan, data["resources"])
                        code, obj = gw.start_lab(plan, me)
                        return self.send_json(code, obj)
                    run_id = parts[1] if len(parts) > 1 else ""
                    rest = parts[2] if len(parts) > 2 else ""
                    if m == "GET" and not rest:
                        r = gw.lab_run
                        out = {**r.snapshot(), "paused": r.paused.is_set()} if r and r.id == run_id else testruns.get_run(d, run_id)
                        made = testruns.made(d, run_id, out)
                        for x in made.values():
                            x["show"] = gw.shows.give(x.pop("folder"), who)
                        return self.send_json(200, {**out, "made": made})
                    if m == "GET" and rest == "export":
                        return self.send_bytes(200, testruns.export_csv(d, run_id).encode("utf-8-sig"), "text/csv; charset=utf-8",
                                               {"Cache-Control": "no-store", "Content-Disposition":
                                                f'attachment; filename="run-{run_id}.csv"'})
                    if m == "GET" and rest == "cell":
                        out = testruns.get_cell(d, run_id, q("key"), events=q("events") == "1")
                        if out.get("folder"):
                            out["show"] = gw.shows.give(Path(out["folder"]), who)
                        return self.send_json(200, out)
                    if m == "GET" and rest == "picture":
                        return self.send_json(200, testruns.cell_picture(d, run_id, q("key"), q("path")))
                    if m == "GET" and rest == "file":
                        text = testruns.cell_file(d, run_id, q("key"), q("path"))
                        return self.send_bytes(200, text.encode("utf-8"), "text/plain; charset=utf-8",
                                               {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
                    if m == "POST" and rest in ("stop", "pause", "resume", "now"):
                        r = gw.lab_run
                        if not r or r.id != run_id or r.state["state"] not in ("queued", "running"):
                            return self.error(409, "not_running", "that run isn't going")
                        if rest == "now":  # don't wait any longer with putting the model back
                            if not r.state.get("restoring"):
                                return self.error(409, "not_waiting", "that run isn't waiting to load a model again")
                            found = gw.queue.answers()
                            if found and data.get("confirm") is not True:
                                name = f" ({found[1]})" if found[1] else ""
                                return self.send_json(409, {"error": {"code": "interrupts", "by": found[1], "message":
                                                      f"{found[0]}{name}: applying this now cuts that off"}})
                            r.hurry.set()
                        elif rest == "stop" and r.state.get("restoring"):
                            r.leave.set()  # the tests are over: this ends the waiting
                        elif rest == "stop":
                            r.stop.set()
                            for b in list(r.boxes):
                                b.kill()
                        elif rest == "pause":
                            r.paused.set()
                        else:
                            if not local:
                                return self.error(403, "local_only", "resume a run on the PC that runs the AI")
                            r.paused.clear()
                        return self.send_json(200, {"ok": True})
                    if m == "POST" and rest == "rate":
                        rating = testruns.rate(d, run_id, str(data.get("key") or ""), data.get("score"),
                                               data.get("thumbs"), str(data.get("note") or ""), by=who)
                        r = gw.lab_run
                        if r and r.id == run_id and data.get("key") in r.cells:
                            r.cells[data["key"]]["rating"] = rating
                        return self.send_json(200, {"ok": True, "rating": rating})
                if a == "datasets":
                    name = parts[1] if len(parts) > 1 else ""
                    if m == "GET" and len(parts) == 2:
                        return self.send_json(200, {"name": name, "rows": lab.dataset(d, name)})
                    if m == "GET" and parts[2:] == ["export"]:
                        text = lab.export(d, name, q("kind") or "sft", float(q("min") or 0))
                        fname = f"{name}-{q('kind') or 'sft'}.jsonl".replace(" ", "_")
                        return self.send_bytes(200, text.encode("utf-8"), "application/x-ndjson",
                                               {"Cache-Control": "no-store",
                                                "Content-Disposition": f'attachment; filename="{fname}"'})
                    if m == "POST" and len(parts) == 1:
                        rows = lab.add_rows(d, str(data.get("name") or ""), data.get("rows"))
                        return self.send_json(200, {"ok": True, "rows": rows})
                    if m == "POST" and parts[1:] == ["remove"]:
                        lab.remove_row(d, str(data.get("name") or ""), str(data.get("id") or ""))
                        return self.send_json(200, {"ok": True})
                return self.error(404, "not_found", "no such model comparison endpoint")
            except lab.LabError as e:
                return self.error(400, "bad_request", str(e))
            except (ValueError, TypeError) as e:
                return self.error(400, "bad_request", str(e))

        def tools_api(self, path: str, query: dict):
            """System tools. `target: "ai_pc"` runs them on the PC that runs the AI (when this PC uses another
            one's); otherwise here. The PC that runs a tool checks that person's permission and logs it."""
            m = self.command
            local = self.local_trusted()
            me = self.me()
            if path == "/api/tools" and m == "GET":
                info = gw.tools_info(me, local)
                if gw.relay:
                    info.pop("call_tools", None); info.pop("call_default", None)  # chains and other AIs are the AI PC's, not this one's
                    try:
                        code, other = gw.relay_json("GET", "/api/tools", timeout=8)
                        if code == 200 and other.get("call_tools"):
                            info["call_tools"] = other.pop("call_tools")
                            info["call_default"] = bool(other.pop("call_default", False))
                        info["ai_pc"] = {"name": gw.relay_name(), **(other if code == 200 else
                                         {"allowed": False, "reason": (other.get("error") or {}).get("message", f"HTTP {code}")})}
                    except OSError:
                        info["ai_pc"] = {"name": gw.relay_name(), "allowed": False, "reason": f"can't reach {gw.relay_name()}"}
                return self.send_json(200, info)
            if path == "/api/tools/log" and m == "GET":
                if gw.relay and (query.get("on") or [""])[0] == "ai_pc":
                    try:
                        code, out = gw.relay_json("GET", "/api/tools/log", timeout=8)
                    except OSError:
                        return self.error(502, "relay_offline", f"can't reach {gw.relay_name()}")
                    return self.send_json(code, out)
                return self.send_json(200, {"entries": gw.tools_history(me)})
            if path == "/api/tools/access" and m == "POST":
                return self.tools_access()
            if path == "/api/tools/custom":
                return self.tools_custom(query)
            if path in ("/api/tools/live", "/api/tools/live/settings"):
                return self.live_api(path, query)
            if path == "/api/tools/view" and m == "POST":
                return self.view_files()
            if path == "/api/tools/library":
                return self.library_api()
            if m != "POST" or path not in ("/api/tools/run", "/api/tools/cancel", "/api/tools/check"):
                return self.error(404, "not_found", "no such endpoint")
            data, good = self.read_json()
            if not good:
                return
            data = data if isinstance(data, dict) else {}
            run_id = str(data.get("run_id") or "")[:64]
            if str(data.get("name") or "") in tools.CALL_TOOLS and path != "/api/tools/cancel":
                return self.error(400, "app_tool", tools.CALL_TOOLS_MSG.format(name=data["name"]))
            if path == "/api/tools/run":  # opening a public page asks once a chat has seen things from this PC
                gw.live.note_tool(str(data.get("chat_id") or "")[:64], str(data.get("name") or ""))
            if str(data.get("name") or "") in tools.MEMORY_TOOLS and path != "/api/tools/cancel":
                return self.memory_tool_call(path, data)
            if str(data.get("name") or "") in gcal.TOOLS and path != "/api/tools/cancel":
                return self.calendar_tool_call(path, data)
            if str(data.get("name") or "") in gmail.TOOLS and path != "/api/tools/cancel":
                return self.gmail_tool_call(path, data)  # the person's Gmail key lives on this PC: never relayed
            if data.get("target") == "ai_pc" and gw.relay:
                name = str(data.get("name") or "")
                wait = 30 + (min(int((data.get("args") or {}).get("timeout_seconds") or tools.DEFAULT_TIMEOUT), tools.MAX_TIMEOUT)
                             if name == tools.SHELL and isinstance(data.get("args"), dict)
                             else tools.MAX_TIMEOUT if name == "download_file"
                             else 1900 if name == "fetch_page"  # the first browser use downloads its image
                             else 5400 if name == "decompile"  # installing Ghidra, then the first look at a big program
                             else 5400 if name == "cad"        # the same: installing first, then two tries at most
                             else 1900 + livebrowser.TURN_SECS if name in livebrowser.TOOLS  # ...and the person may take over
                             else tools.MAX_TIMEOUT + sandbox.BOOT_SECONDS + 60 if name in ("run_sandboxed", "make_media") else 60)
                try:
                    code, out = gw.relay_json("POST", path, {**data, "target": "here"}, timeout=wait)
                except OSError:
                    return self.error(502, "relay_offline", f"can't reach {gw.relay_name()}, the PC that runs the AI")
                return self.send_json(code, out)
            if path == "/api/tools/cancel":
                if data.get("answer"):  # an answer is over: the files its sandbox runs kept go
                    return self.send_json(200, {"ok": sandbox.drop_workdir(f"{(me or {}).get('name') or 'owner'}|{str(data.get('chat_id') or '')[:64]}",
                                                                           str(data["answer"])[:64])})
                return self.send_json(200, {"ok": tools.cancel(run_id) or gw.live.cancel(run_id)})
            ok, why = gw.tools_allowed(me, local)
            if not ok:
                return self.error(403, "tools_not_allowed", why)
            if str(data.get("name") or "") in schedule.TOOLS:
                return self.schedule_tool_call(path, data, me, local)
            name, args = str(data.get("name") or ""), data.get("args")
            if isinstance(args, str):  # models sometimes send the arguments as a JSON string
                try:
                    args = json.loads(args or "{}")
                except ValueError:
                    return self.send_json(200, {"ok": False, "output": "Error: the arguments aren't valid JSON", "truncated": False})
            args = args if isinstance(args, dict) else {}
            risk = tools.assess(name, args)
            person = (me or {}).get("name") or "owner"
            access = tools.access_for(gw.data_dir, person)
            chat = str(data.get("chat_id") or "")[:64]
            live = name in livebrowser.TOOLS
            if live:
                risk = gw.live.assess(name, args, person, chat, show=path == "/api/tools/check")
            dec = tools.decide(name, args, risk["risk"], access, chat)
            if live:
                dec = gw.live.decide(name, args, risk, access, person, chat, dec, lambda: self.chat_saw_local(chat))
            # the isolated browser or Node.js isn't installed: ask an admin, whatever the prompt mode (others get told who can)
            install = gw.live.needs_install(name, args, person, chat) if (me or {}).get("role") == "admin" else ""
            if install:
                risk = {**risk, "risk": "high" if risk["risk"] == "high" else "medium",
                        "reasons": [*gw.live.kit_for(install).question(), *risk["reasons"]]}
                dec = {**dec, "ask": True, "how": None, "forever_ok": False}
            can_save = local and dec["forever_ok"]  # saving a permission only on the PC itself, like sharing folders
            if path == "/api/tools/check":  # before the Allow card: how risky, why, and whether to ask (changes nothing)
                return self.send_json(200, {**risk, "risky": tools.needs_approval(name, args), "host": platform.node(),
                                            **dec, "prompt_mode": access["prompt_mode"], "can_save": can_save,
                                            **({"install": install} if install else {})})
            approved = data.get("approved") is True
            ip = self.client_address[0]
            how = dec["how"] if not dec["ask"] else "asked"
            if dec["ask"] and not approved:
                why = (f"{gw.live.kit_for(install).name} has to be installed first" if install
                       else "this action changes things" if tools.needs_approval(name, args)
                       else "the Strict Prompt asks before every action")
                return self.error(403, "needs_approval", why + ", so the person has to allow it first")
            if dec["ask"] and risk["risk"] == "high" and data.get("high") is not True:  # a fresh Allow on the high-risk card
                gw.tools_log(me, ip, name, args, {"ok": False, "blocked": "high_risk_unconfirmed"}, 0, approved, "high")
                return self.error(403, "needs_approval_high", "this action is high-risk ("
                                  + "; ".join(risk["reasons"]) + "), so the person has to allow it on its own")
            remember = data.get("remember")
            if dec["ask"] and remember in ("chat", "exact", "tool"):
                if not can_save:
                    return self.error(403, "cant_remember", "this permission can't be saved here"
                                      + (" (only on the PC itself)" if not local else " (high risk or Strict Prompt)"))
                if remember == "chat" and not chat:
                    return self.error(400, "bad_request", "allowing for this chat needs the chat's id")
                tools.set_access(gw.data_dir, person, add_rule={
                    "tool": name, "args": None if remember == "tool" else tools.args_key(args),
                    **({"chat": chat, "title": str(data.get("chat_title") or "")} if remember == "chat" else {})})
                gw.activity.add("access", "remember", me or {}, ip, ok=True, tool=name, scope=remember,
                                args=args if remember != "tool" else {})
            if not gw.tool_rate_ok(me):
                gw.tools_log(me, ip, name, args, {"ok": False, "blocked": "rate_limit"}, 0, approved, risk["risk"])
                return self.error(429, "too_many", f"more than {gw.tools_per_minute} actions in a minute: "
                                  "stopped in case something is looping. Wait a minute and try again.")
            t0 = time.monotonic()
            if install:
                gw.activity.add("access", f"{install}_install", me or {}, ip, ok=True, tool=name)
            failed = gw.live.install(run_id, install) if install and not live else ""   # the live one shows its steps in its panel
            res = {"ok": False, "output": f"Error: {gw.live.kit_for(install).name} wasn't installed: {failed}", "truncated": False} if failed else \
                gw.project_note(me, args) if name == "project_note" and not tools.disabled_reason(name) else \
                gw.parking.run(name, me, ip, lambda: gw.live.run(name, args, person=person, chat=chat, run_id=run_id, scope=gw.tool_scope(me),
                                                                 install=install)) if live else \
                gw.parking.run(name, me, ip, lambda: tools.run(name, args, data_dir=gw.data_dir, run_id=run_id, scope=gw.tool_scope(me),
                            allow_elevated=gw.tools_elevated, read_max=gw.read_max() if name == "read_file" else 0,
                            box=(f"{person}|{chat}", str(data["answer"])[:64]) if chat and data.get("answer") else None,
                            pictures=bool(chat), person=person))
            ms = int((time.monotonic() - t0) * 1000)
            gw.tools_log(me, ip, name, args, res, ms, approved, risk["risk"], how or "")
            found = tools.outline(name, args, gw.tool_scope(me)) if res.get("ok") else None
            return self.send_json(200, {**res, **({"outline": found} if found else {}), "ms": ms, "host": platform.node(), "risk": risk["risk"], "how": how})

        def chat_saw_local(self, chat: str) -> bool:
            """Does the saved chat hold results from this PC (from before this gateway started)?"""
            if gw.chats_dir is None or not CHAT_ID.match(chat):
                return True  # nothing to look at: ask
            try:
                return livebrowser.saw_local(json.loads(gw.chat_path(chat, gw.user_chats(self.me())).read_text(encoding="utf-8")))
            except FileNotFoundError:
                return False  # a new chat: what it did so far is in gw.live.local
            except (OSError, ValueError):
                return True

        def live_api(self, path: str, query: dict):
            """The live browser's picture, taking over, and its settings (shapes: livebrowser.py). Only for the person
            whose chat it is; what they type is never logged (audit() skips "input")."""
            m, me = self.command, self.me()
            person = (me or {}).get("name") or "owner"
            local = self.local_trusted()
            data = {}
            if m == "POST":
                data, good = self.read_json()
                if not good:
                    return
                data = data if isinstance(data, dict) else {}
            elif m != "GET":
                return self.error(405, "method", "GET or POST")
            if self.runner_run() is not None and m == "POST":
                return self.error(403, "not_yours", "only the person can do this, not the page that runs the answer")
            if gw.relay and "ai_pc" in (data.get("target"), (query.get("on") or [""])[0]):
                body = {k: v for k, v in data.items() if k != "target"} if m == "POST" else None
                ask = "&".join(f"{k}={v}" for k, v in (("chat", re.sub(r"[^a-z0-9-]", "", (query.get("chat") or [""])[0])[:40]),
                                                       ("since", re.sub(r"\D", "", (query.get("since") or ["0"])[0])[:12])) if v)
                try:
                    code, out = gw.relay_json(m, path + (f"?{ask}" if m == "GET" and ask else ""), body, timeout=70)
                except OSError:
                    return self.error(502, "relay_offline", f"can't reach {gw.relay_name()}")
                return self.send_json(code, out)
            try:
                if path == "/api/tools/live/settings":
                    admin = (me or {}).get("role") == "admin"
                    up = sandbox.status()["linux"]["ok"]
                    if m == "POST" and "install" in data:  # fixed, checked files only, so from any device
                        what = data["install"]
                        if what not in gw.live.kits:
                            return self.error(400, "bad_request", f"install must be one of {', '.join(gw.live.kits)}")
                        if not admin:
                            return self.error(403, "admin_only", f"only an admin can install {gw.live.kit_for(what).name}")
                        gw.activity.add("access", f"{what}_install", me or {}, self.client_address[0], ok=True)
                        gw.live.kit_for(what).start(lambda: sandbox.ensure_docker())
                    elif m == "POST":
                        off_only = data.get("on") is False and not set(data) & set(livebrowser.LIMITS)
                        if not admin:
                            return self.error(403, "admin_only", "only an admin can change the live browser's settings")
                        if not local and not off_only:
                            return self.error(403, "local_only", "this can only be changed on this PC itself (turning it off works from any device)")
                        gw.live.change(data)
                        tools.LIVE_ON = gw.live.s["on"]
                    return self.send_json(200, {**gw.live.settings(), "can_change": bool(admin and local), "can_turn_off": admin,
                                                "can_install": admin, "kit": gw.live.kit.view(up), "node": gw.live.node.view(up),
                                                "ghidra": gw.live.ghidra.view(up), "cad": gw.live.cad.view(up)})
                can = gw.tools_allowed(me, local)[0]
                if m == "GET":
                    since = (query.get("since") or ["0"])[0]
                    return self.send_json(200, gw.live.view(person, (query.get("chat") or [""])[0][:64],
                                                            int(since) if since.isdigit() else 0, can))
                return self.send_json(200, gw.live.act(person, str(data.get("chat") or "")[:64], data, can))
            except livebrowser.LiveError as e:
                return self.error(e.status, e.code, str(e))

        def schedule_tool_call(self, path: str, data: dict, me: dict | None, local: bool):
            """schedule_task / list_schedules / cancel_schedule. Making a schedule always asks, on a high-risk
            card, whatever the prompt mode (No Prompt too), and only on this PC itself."""
            name, args = str(data.get("name")), data.get("args")
            if isinstance(args, str):
                try:
                    args = json.loads(args or "{}")
                except ValueError:
                    return self.send_json(200, {"ok": False, "output": "Error: the arguments aren't valid JSON", "truncated": False})
            args = args if isinstance(args, dict) else {}
            person = (me or {}).get("name") or "owner"
            access = tools.access_for(gw.data_dir, person)
            ip = self.client_address[0]
            base = {"host": platform.node(), "prompt_mode": access["prompt_mode"], "forever_ok": False, "can_save": False}
            fail = lambda msg: self.send_json(200, {"ok": False, "output": f"Error: {msg}", "truncated": False,  # noqa: E731
                                                    "host": platform.node(), "risk": "low"})
            if name == "list_schedules":
                if path == "/api/tools/check":
                    return self.send_json(200, {**base, "risk": "low", "reasons": [], "risky": False,
                                                "ask": access["prompt_mode"] == "strict", "how": None})
                info = gw.schedule.list(person)
                jid = str(args.get("id") or "")
                res = {jid: gw.schedule.read_results(jid, min(10, max(1, int(args.get("results") or 3))))} \
                    if jid and any(j["id"] == jid for j in info["jobs"]) else None
                out = {"ok": True, "output": schedule.text_list(info, res), "truncated": False}
                gw.tools_log(me, ip, name, args, out, 0, False, "low")
                return self.send_json(200, {**out, "host": platform.node(), "risk": "low"})
            if name == "cancel_schedule":
                jid = str(args.get("id") or "")
                if path == "/api/tools/check":
                    return self.send_json(200, {**base, "risk": "medium", "risky": True, "how": None,
                                                "reasons": [f"stops the schedule {jid} for good (kept in the trail)"],
                                                "ask": access["prompt_mode"] != "none"})
                if access["prompt_mode"] != "none" and data.get("approved") is not True:
                    return self.error(403, "needs_approval", "stopping a schedule needs the person's OK")
                try:
                    j = gw.schedule.remove(person, jid, by=f"{person} (via the assistant)")
                except schedule.ScheduleError as e:
                    return fail(str(e))
                out = {"ok": True, "output": f"Removed the schedule {j['id']} ({j['title']}).", "truncated": False}
                gw.tools_log(me, ip, name, args, out, 0, data.get("approved") is True, "medium")
                return self.send_json(200, {**out, "host": platform.node(), "risk": "medium"})
            # schedule_task
            why = ""
            if not self.local_trusted():
                why = "a schedule can only be allowed on the PC that runs it, not from another device"
            elif access["prompt_mode"] == "strict":
                why = "Strict Prompt is on, so nothing may run without asking: schedules are off"
            try:
                plan = None if why else gw.schedule.plan(person, args, check=gw.schedule_check)
            except (schedule.ScheduleError, ValueError, TypeError) as e:
                why = str(e)
            if path == "/api/tools/check":
                if why:  # nothing to allow: the run says why at once
                    return self.send_json(200, {**base, "risk": "low", "reasons": [], "risky": True, "ask": False, "how": None})
                return self.send_json(200, {**base, "risk": "high", "risky": True, "ask": True, "how": None,
                                            "reasons": gw.schedule.reasons(plan)})
            if why:
                gw.tools_log(me, ip, name, args, {"ok": False, "blocked": "schedule_refused"}, 0, False, "high")
                return fail(why)
            if data.get("approved") is not True or data.get("high") is not True:
                gw.tools_log(me, ip, name, args, {"ok": False, "blocked": "high_risk_unconfirmed"}, 0, False, "high")
                return self.error(403, "needs_approval_high", "a schedule runs on its own later, so the person has to "
                                  "allow it on its own card first")
            try:
                j = gw.schedule.create(person, plan, ip)
            except schedule.ScheduleError as e:
                return fail(str(e))
            nxt = time.strftime("%Y-%m-%d %H:%M", time.localtime(j["next_run"])) if j["next_run"] else "-"
            out = {"ok": True, "truncated": False,
                   "output": f"Scheduled {j['id']}: {j['tool']} {j['when']} (first run {nxt}, until "
                             f"{time.strftime('%Y-%m-%d', time.localtime(j['expires']))}). The person can pause or "
                             "remove it in Settings â†’ Schedules. Read its results later with list_schedules."}
            gw.tools_log(me, ip, name, args, {**out, "schedule": j["id"]}, 0, True, "high", "asked")
            return self.send_json(200, {**out, "host": platform.node(), "risk": "high", "how": "asked"})

        def schedules_api(self, path: str, query: dict):
            """Settings â†’ Schedules. Taking power away (pause, remove, pause all) works from any signed-in
            device; giving it back (resume, run now, resume all) only on this PC itself."""
            me = self.me()
            if not me or me.get("via") == "setup":
                return self.error(401, "unauthorized", "sign in first")
            person = me.get("name") or "owner"
            admin = me.get("role") == "admin"
            everyone = admin and (query.get("all") or [""])[0] == "1"
            if self.command == "GET":
                info = gw.schedule.list(None if everyone else person)
                jid = (query.get("results") or [""])[0]
                if jid:
                    if not any(j["id"] == jid for j in info["jobs"]):
                        return self.error(404, "not_found", "no such schedule")
                    return self.send_json(200, {"results": gw.schedule.read_results(jid, 20)})
                return self.send_json(200, {**info, "can_resume": self.local_trusted(), "admin": admin})
            if self.command != "POST":
                return self.error(405, "method", "method not allowed")
            data, good = self.read_json()
            if not good:
                return
            data = data if isinstance(data, dict) else {}
            act, jid = str(data.get("action") or ""), str(data.get("id") or "")
            owner = None if admin else person  # an admin may pause or remove anyone's
            try:
                if act == "pause":
                    j = gw.schedule.pause(owner, jid, f"paused by {person}")
                elif act == "remove":
                    j = gw.schedule.remove(owner, jid, by=person)
                elif act == "pause_all":
                    if not admin:
                        n = gw.schedule.pause_person(person, f"paused by {person}")
                        return self.send_json(200, {"ok": True, "paused": n})
                    gw.schedule.set_paused_all(True)
                    return self.send_json(200, {"ok": True})
                elif act in ("resume", "run_now", "resume_all"):
                    if not self.local_trusted():
                        return self.error(403, "local_only", "turning schedules back on only works on this PC itself "
                                          "(pausing and removing work from any device)")
                    if act == "resume_all":
                        if not admin:
                            return self.error(403, "admin_only", "only an admin can turn all schedules back on")
                        gw.schedule.set_paused_all(False)
                        return self.send_json(200, {"ok": True})
                    ok, why = gw.tools_allowed(me, True)
                    if not ok:
                        return self.error(403, "tools_not_allowed", why)
                    if act == "resume":
                        j = gw.schedule.resume(person, jid)
                    else:
                        gw.schedule.find(gw.schedule.load(), person, jid)
                        res = gw.schedule.run_job(jid, by_hand=True)
                        return self.send_json(200, {"ok": bool(res.get("ok")), "output": str(res.get("output") or "")[:schedule.RESULT_CHARS]})
                else:
                    return self.error(400, "bad_request", "action must be pause, resume, remove, run_now, pause_all or resume_all")
            except schedule.ScheduleError as e:
                return self.error(400, "schedule", str(e))
            return self.send_json(200, {"ok": True, "job": j})

        def gmail_tool_call(self, path: str, data: dict):
            """gmail_*: the person's own Gmail, connected on this PC. Needs their tools permission and the Gmail
            level they chose; drafts follow the prompt mode, sends are always high risk (and ask even in No
            Prompt unless the person turned that off). Checked here on every call, never only in the app."""
            me, local = self.me(), self.local_trusted()
            ok, why = gw.tools_allowed(me, local)
            if not ok:
                return self.error(403, "tools_not_allowed", why)
            name, args = str(data.get("name")), data.get("args")
            if isinstance(args, str):
                try:
                    args = json.loads(args or "{}")
                except ValueError:
                    return self.send_json(200, {"ok": False, "output": "Error: the arguments aren't valid JSON", "truncated": False})
            args = args if isinstance(args, dict) else {}
            person = (me or {}).get("name") or "owner"
            # logs keep who and what kind of action (recipients, ids), never the email text
            logged = {k: v for k, v in args.items() if k in ("query", "id", "to", "cc", "reply_to_id", "max_results")}
            risk = gw.gmail.assess(person, name, args)
            access = tools.access_for(gw.data_dir, person)
            chat = str(data.get("chat_id") or "")[:64]
            dec = tools.decide(name, args, risk["risk"], access, chat)
            if name == "gmail_send" and gw.gmail.settings(person)["ask_every_send"]:
                dec = {**dec, "ask": True, "how": None, "forever_ok": False}
            can_save = local and dec["forever_ok"]
            if path == "/api/tools/check":
                return self.send_json(200, {**risk, "risky": tools.needs_approval(name, args), "host": platform.node(),
                                            **dec, "prompt_mode": access["prompt_mode"], "can_save": can_save,
                                            "unavailable": gw.gmail.allowed(person, name)})
            approved = data.get("approved") is True
            ip = self.client_address[0]
            how = dec["how"] if not dec["ask"] else "asked"
            if dec["ask"] and not approved:
                return self.error(403, "needs_approval", "this action needs the person's Allow first")
            if dec["ask"] and risk["risk"] == "high" and data.get("high") is not True:
                gw.tools_log(me, ip, name, logged, {"ok": False, "blocked": "high_risk_unconfirmed"}, 0, approved, "high")
                return self.error(403, "needs_approval_high", "sending an email is high-risk ("
                                  + "; ".join(risk["reasons"]) + "), so the person has to allow it on its own")
            remember = data.get("remember")
            if dec["ask"] and remember in ("chat", "exact", "tool"):
                if not can_save:
                    return self.error(403, "cant_remember", "this permission can't be saved here")
                if remember == "chat" and not chat:
                    return self.error(400, "bad_request", "allowing for this chat needs the chat's id")
                tools.set_access(gw.data_dir, person, add_rule={
                    "tool": name, "args": None if remember == "tool" else tools.args_key(args),
                    **({"chat": chat, "title": str(data.get("chat_title") or "")} if remember == "chat" else {})})
                gw.activity.add("access", "remember", me or {}, ip, ok=True, tool=name, scope=remember,
                                args=logged if remember != "tool" else {})
            if not gw.tool_rate_ok(me):
                gw.tools_log(me, ip, name, logged, {"ok": False, "blocked": "rate_limit"}, 0, approved, risk["risk"])
                return self.error(429, "too_many", f"more than {gw.tools_per_minute} actions in a minute: "
                                  "stopped in case something is looping. Wait a minute and try again.")
            t0 = time.monotonic()
            res = gw.gmail.run(person, name, args)
            ms = int((time.monotonic() - t0) * 1000)
            gw.tools_log(me, ip, name, logged, res, ms, approved, risk["risk"], how or "")
            return self.send_json(200, {**res, "ms": ms, "host": platform.node(), "risk": risk["risk"], "how": how})

        def gmail_api(self):
            """Settings â†’ Gmail for the signed-in person. Connecting (Google sign-in opens a page that answers on
            this PC's 127.0.0.1), raising the level, loosening options and saving the Google client are only on
            this PC itself. Lowering the level, tightening options and disconnecting work from any signed-in device."""
            m, me, local = self.command, self.me(), self.local_trusted()
            if not self.signed_in():
                return self.error(401, "unauthorized", "sign in first")
            person = (me or {}).get("name") or "owner"
            if m == "GET":
                return self.send_json(200, {**gw.gmail.settings(person), "this_pc": local})
            if m != "POST":
                return self.error(405, "method", "GET or POST")
            data, good = self.read_json()
            if not good:
                return
            data = data if isinstance(data, dict) else {}
            act = data.get("action")
            try:
                if act == "disconnect":
                    other = gw.google_other(me, "gmail")
                    out = gw.gmail.disconnect(person, revoke=not other)
                    if other:
                        out = {**out, "revoke_skipped": other}
                elif act == "set":
                    change = {k: data[k] for k in ("level", "ask_every_send", "recipients") if k in data}
                    if not gw.gmail.narrows(person, change) and not local:
                        return self.error(403, "local_only", "this can only be widened on the PC that runs the AI "
                                          "(lowering access works from any device)")
                    out = gw.gmail.change(person, **change)
                elif act == "connect":
                    if not local:
                        return self.error(403, "local_only", "connect Gmail on the PC that runs the AI itself")
                    ok, why = gw.tools_allowed(me, True)
                    if not ok:
                        return self.error(403, "tools_not_allowed", why)
                    return self.send_json(200, gw.gmail.start_connect(person, str(data.get("level") or "read")))
                elif act == "client":
                    if (me or {}).get("role") != "admin" or not local:
                        return self.error(403, "admin_only", "only an admin on the PC itself can set the Google client")
                    cid, sec = str(data.get("client_id") or "").strip(), str(data.get("client_secret") or "").strip()
                    if not cid.endswith(".apps.googleusercontent.com") or not sec or any(c in cid + sec for c in "\r\n= "):
                        return self.error(400, "bad_client", "paste the client ID (ends in .apps.googleusercontent.com) "
                                          "and the client secret of a Google OAuth client of type Desktop app")
                    gw.ctl.set_env_value("GOOGLE_CLIENT_ID", cid)
                    gw.ctl.set_env_value("GOOGLE_CLIENT_SECRET", sec)
                    gw.gmail.client_id, gw.gmail.client_secret = cid, sec
                    gw.calendar.client_id, gw.calendar.client_secret = cid, sec  # one client serves both
                    out = gw.gmail.settings(person)
                else:
                    return self.error(400, "bad_action", "unknown action")
            except gmail.GmailError as e:
                return self.error(400, "gmail", str(e))
            return self.send_json(200, {**out, "this_pc": local})

        def memory_tool_call(self, path: str, data: dict):
            """search_memory / forget_memory: the person's own memory on this PC, so no system-tool permission
            is needed, but forgetting still needs their Allow."""
            me, name = self.me(), str(data.get("name"))
            args = data.get("args")
            if isinstance(args, str):
                try:
                    args = json.loads(args or "{}")
                except ValueError:
                    return self.send_json(200, {"ok": False, "output": "Error: the arguments aren't valid JSON", "truncated": False})
            args = args if isinstance(args, dict) else {}
            risky = tools.needs_approval(name, args)
            if path == "/api/tools/check":
                n = len(args.get("ids") or []) if isinstance(args.get("ids"), list) else 0
                why = [f"forgets {n} item(s) from your memory" if n else f"forgets everything in your memory matching {str(args.get('query') or '')[:60]!r}",
                       "the chats themselves stay"] if risky else []
                return self.send_json(200, {"risk": "medium" if risky else "low", "reasons": why, "risky": risky,
                                            "host": platform.node()})
            approved = data.get("approved") is True
            if risky and not approved:
                return self.error(403, "needs_approval", "this action changes things, so the person has to allow it first")
            if not gw.tool_rate_ok(me):
                return self.error(429, "too_many", f"more than {gw.tools_per_minute} actions in a minute: "
                                  "stopped in case something is looping. Wait a minute and try again.")
            t0 = time.monotonic()
            res = gw.memory_tool(me, name, args, approved)
            ms = int((time.monotonic() - t0) * 1000)
            gw.tools_log(me, self.client_address[0], name, args, res, ms, approved, "medium" if risky else "low")
            return self.send_json(200, {**res, "ms": ms, "host": platform.node(), "risk": "medium" if risky else "low"})

        def voice_api(self, path: str, query: dict):
            """Voice: anyone signed in can turn a recording into text; setting it up (downloads) and changing it
            only an admin on this PC itself. The recording is never stored or logged (voice.py)."""
            m, me = self.command, self.me() or {}
            can_edit = me.get("role") == "admin" and self.local_trusted()
            try:
                if path == "/api/voice" and m in ("GET", "HEAD"):
                    return self.send_json(200, {**gw.voice.status(), "can_edit": can_edit})
                if path == "/api/voice/transcribe" and m == "POST":
                    body = self.read_body()
                    if body is None:
                        return
                    lang = (query.get("lang") or ["auto"])[0]
                    prompt = unquote(self.headers.get("X-Voice-Context") or "")[:2000]
                    return self.send_json(200, gw.voice.transcribe(body, lang, gw.mem_user(me), prompt))
                if path == "/api/voice/speak" and m == "POST":
                    # an answer read aloud with the natural voice made on this PC (Piper); the text isn't logged or kept
                    data, good = self.read_json()
                    if not good:
                        return
                    data = data if isinstance(data, dict) else {}
                    wav = gw.voice.speak(str(data.get("text") or ""), data.get("rate", 1), gw.mem_user(me))
                    return self.send_bytes(200, wav, "audio/wav", {"Cache-Control": "no-store"})
                if path == "/api/voice" and m == "POST":
                    data, good = self.read_json()
                    if not good:
                        return
                    data = data if isinstance(data, dict) else {}
                    if not can_edit:
                        return self.error(403, "local_only", "voice can only be set up or changed by an admin on the PC that runs the AI")
                    act = str(data.get("action") or "")
                    if act == "setup":
                        return self.send_json(202, {**gw.voice.start_setup(str(data.get("model") or voice.DEFAULT_MODEL)), "can_edit": True})
                    if act == "cancel":
                        return self.send_json(200, {**gw.voice.cancel_setup(), "can_edit": True})
                    return self.send_json(200, {**gw.voice.update(data), "can_edit": True})
            except voice.VoiceError as e:
                return self.error(e.status, e.code, str(e))
            except (TypeError, ValueError) as e:
                return self.error(400, "bad_request", str(e))
            return self.error(404, "not_found", "no such endpoint")

        def notify_api(self, path: str):
            """The signed-in person's phone notifications: settings, a test ping, and "an answer finished"."""
            m, me = self.command, self.me()
            user = gw.mem_user(me)
            def with_qr(v: dict) -> dict:
                qr = gw.ctl.qr_module()
                return {**v, "qr_svg": qr.to_svg(qr.qr_matrix(v["subscribe_url"])) if v.get("subscribe_url") else ""}
            if path == "/api/notify" and m == "GET":
                return self.send_json(200, with_qr(gw.notifier.view(user)))
            if m != "POST":
                return self.error(404, "not_found", "no such endpoint")
            data, good = self.read_json()
            if not good:
                return
            data = data if isinstance(data, dict) else {}
            try:
                if path == "/api/notify":
                    return self.send_json(200, with_qr(gw.notifier.update(user, data)))
                if path == "/api/notify/test":
                    return self.send_json(200, gw.notifier.test(user))
                if path == "/api/notify/done":
                    return self.send_json(200, gw.notifier.answer_done(user, data))
            except (TypeError, ValueError) as e:
                return self.error(400, "bad_request", str(e))
            return self.error(404, "not_found", "no such endpoint")

        def calendar_tool_call(self, path: str, data: dict):
            """calendar_*: the person's own Google Calendar. Its own permission (Settings â†’ Google Calendar), its
            own access level, and whether to ask comes from the per-prompt-mode table there, checked here on every
            call (the app's `approved` alone is never enough)."""
            me, name = self.me(), str(data.get("name"))
            local = self.local_trusted()
            ok, why = gw.cal_allowed(me, local)
            if not ok:
                return self.error(403, "calendar_not_allowed", why)
            args = data.get("args")
            if isinstance(args, str):
                try:
                    args = json.loads(args or "{}")
                except ValueError:
                    return self.send_json(200, {"ok": False, "output": "Error: the arguments aren't valid JSON", "truncated": False})
            args = args if isinstance(args, dict) else {}
            person, owner = gw.cal_person(me)
            s = gw.calendar.settings(person, owner)
            risk = gcal.assess(name, args, s)
            pm = tools.access_for(gw.data_dir, (me or {}).get("name") or "owner")["prompt_mode"]
            ask = gcal.decide(risk["kinds"], pm, s)
            risky = risk["kinds"] != ["read"]
            if path == "/api/tools/check":
                return self.send_json(200, {"risk": risk["risk"], "reasons": risk["reasons"], "risky": risky,
                                            "host": platform.node(), "ask": ask, "how": None if ask else "mode",
                                            "forever_ok": False, "can_save": False, "prompt_mode": pm})
            approved = data.get("approved") is True
            if ask and not approved:
                return self.error(403, "needs_approval", "your Google Calendar settings ask before this, so the "
                                  "person has to allow it first")
            if not gw.tool_rate_ok(me):
                return self.error(429, "too_many", f"more than {gw.tools_per_minute} actions in a minute: "
                                  "stopped in case something is looping. Wait a minute and try again.")
            t0 = time.monotonic()
            res = gcal.run(gw.calendar, person, s, name, args)
            ms = int((time.monotonic() - t0) * 1000)
            gw.tools_log(me, self.client_address[0], name, args, res, ms, approved, risk["risk"],
                         "asked" if ask else "mode")
            return self.send_json(200, {**res, "ms": ms, "host": platform.node(), "risk": risk["risk"],
                                        "how": "asked" if ask else "mode"})

        def calendar_api(self):
            """Settings â†’ Google Calendar. GET: status. POST {action}: connect / cancel / disconnect / settings /
            calendars. An admin may pass `person` to set someone else's settings. Anything that gives the assistant
            more room (connect, wider use/level/calendars, fewer asks) only on the PC itself; taking room away
            (disconnect, stricter settings) from any signed-in device."""
            m, me = self.command, self.me()
            if not self.signed_in() or (me or {}).get("via") == "setup":
                return self.error(401, "unauthorized", "sign in first")
            local = self.local_trusted()
            cal = gw.calendar
            if m == "GET":
                person, owner = gw.cal_person(me)
                st = cal.status(person, owner)
                return self.send_json(200, {**st, **gw.cal_summary(me, local), "local": local,
                                            "admin": (me or {}).get("role") == "admin"})
            if m != "POST":
                return self.error(404, "not_found", "no such endpoint")
            data, good = self.read_json()
            if not good:
                return
            data = data if isinstance(data, dict) else {}
            act = str(data.get("action") or "")
            person, owner = gw.cal_person(me)
            target = me
            if data.get("person") and str(data["person"]) != (me or {}).get("name"):
                if (me or {}).get("role") != "admin":
                    return self.error(403, "admin_only", "only an admin can change someone else's calendar settings")
                u = gw.accounts.get(str(data["person"])) if hasattr(gw.accounts, "get") else None
                if not u:
                    return self.error(404, "no_such_user", "no such person")
                target = gw.who(u, "admin")
                person, owner = gw.cal_person(target)
                if act not in ("settings", "disconnect"):
                    return self.error(400, "bad_request", "for someone else only settings and disconnect")
            try:
                if act == "connect":
                    if not local:
                        return self.error(403, "local_only", "connect Google Calendar on the PC that runs the "
                                          "assistant (Google sends the browser back to that PC)")
                    level = cal.settings(person, owner)["access"]
                    return self.send_json(200, {"url": cal.start_signin(person, level)})
                if act == "cancel":
                    cal.cancel_signin(person)
                    return self.send_json(200, {"ok": True})
                if act == "disconnect":
                    other = gw.google_other(target, "calendar")
                    revoked = cal.disconnect(person, revoke=not other)
                    return self.send_json(200, {"ok": True, "revoked_at_google": revoked,
                                                **({"revoke_skipped": other} if other else {})})
                if act == "settings":
                    cur = cal.settings(person, owner)
                    new = gcal._clean({**cur, **{k: data[k] for k in ("use", "access", "calendars") if k in data},
                                       "ask": {mm: {**cur["ask"][mm], **((data.get("ask") or {}).get(mm) or {})}
                                               for mm in gcal.MODES} if isinstance(data.get("ask"), dict) else cur["ask"]},
                                      owner)
                    if gcal.looser(cur, new) and not local:
                        return self.error(403, "local_only", "giving the assistant more calendar access only works on "
                                          "the PC that runs it; taking access away works from anywhere")
                    if person != gw.cal_person(me)[0] and gcal.looser(cur, new) and (me or {}).get("role") != "admin":
                        return self.error(403, "admin_only", "only an admin can do that")
                    return self.send_json(200, cal.save_settings(person, owner, new))
                if act == "calendars":  # the calendars on the connected account, to choose from
                    items = cal.api(person, "GET", "/users/me/calendarList", query={"maxResults": 100}).get("items") or []
                    return self.send_json(200, {"items": [{"id": "primary" if c.get("primary") else c.get("id"),
                                                           "name": str(c.get("summary") or "")[:120],
                                                           "role": c.get("accessRole", "")} for c in items]})
            except gcal.CalendarError as e:
                return self.error(400, "calendar", str(e))
            return self.error(400, "bad_request", "unknown action")

        def templates_api(self):
            """The template library (promptlib.py): the ready-made ones and the person's own."""
            m, me = self.command, self.me()
            if not self.signed_in():
                return self.error(401, "unauthorized", "sign in first")
            person = (me or {}).get("name") or "owner"
            if m == "GET":
                return self.send_json(200, promptlib.listing(gw.data_dir, person))
            if m != "POST":
                return self.error(405, "method", "GET or POST")
            data, good = self.read_json()
            if not good:
                return
            if self.runner_run() is not None:
                return self.error(403, "not_yours", "only the person can change this, not the page that runs the answer")
            try:
                return self.send_json(200, promptlib.change(gw.data_dir, person, data if isinstance(data, dict) else {}))
            except promptlib.TemplateError as e:
                return self.error(400, "bad_request", str(e))

        def network_api(self):
            """This person's own chats and what they have in common (brainmap.py), for the network view."""
            if not self.signed_in():
                return self.error(401, "unauthorized", "sign in first")
            if self.command != "GET":
                return self.error(405, "method", "GET")
            person = (self.me() or {}).get("name") or "owner"
            try:
                roots = [p["root"] for p in projectmap.listing(gw.data_dir, person)["projects"]]
            except (OSError, ValueError, KeyError):
                roots = []
            return self.send_json(200, brainmap.network(gw.user_chats(self.me()), roots))

        def words_api(self, path: str, query: dict):
            """What this person settled about words and languages (wordstore.py), and what of it occurs in a text."""
            if not self.signed_in():
                return self.error(401, "unauthorized", "sign in first")
            person, m = (self.me() or {}).get("name") or "owner", self.command
            if path == "/api/words" and m == "GET":
                return self.send_json(200, wordstore.listing(gw.data_dir, person, (query.get("q") or [""])[0][:200]))
            if m != "POST":
                return self.error(405, "method", "GET or POST")
            data, good = self.read_json()
            if not good:
                return
            d = data if isinstance(data, dict) else {}
            if path == "/api/words/for":
                langs = [x for x in d["langs"] if isinstance(x, str)] if isinstance(d.get("langs"), list) else []
                try:
                    return self.send_json(200, {"text": wordstore.for_text(gw.data_dir, person, str(d.get("text") or ""), langs)})
                except (OSError, sqlite3.Error):  # it only helps: never in the way of a question
                    return self.send_json(200, {"text": ""})
            act = d.get("action")
            items = d.get("items") if isinstance(d.get("items"), list) else []
            rules = [r for r in d["rules"] if isinstance(r, str)] if isinstance(d.get("rules"), list) else []
            try:
                if act == "known":
                    return self.send_json(200, {"known": wordstore.known(gw.data_dir, person, d.get("from"), d.get("to"), items, rules)})
                if act == "export":
                    return self.send_json(200, {"text": wordstore.export(gw.data_dir, person)})
                if self.runner_run() is not None:
                    return self.error(403, "not_yours", "only the person can change this, not the page that runs the answer")
                if act == "add":
                    return self.send_json(200, wordstore.add(gw.data_dir, person, d.get("from"), d.get("to"), items, rules))
                if act == "import":
                    return self.send_json(200, {"added": wordstore.bring(gw.data_dir, person, d.get("text"), d.get("from"), d.get("to"))})
                if act == "remove":
                    pair = d.get("pair") if isinstance(d.get("pair"), list) and len(d["pair"]) == 2 else None
                    ids = {k: d[k] for k in ("word", "rule") if isinstance(d.get(k), int)}
                    if not pair and not ids:
                        raise wordstore.WordsError("say what to remove")
                    wordstore.remove(gw.data_dir, person, pair=pair, **ids)
                    return self.send_json(200, {"ok": True})
            except wordstore.WordsError as e:
                return self.error(400, "bad_request", str(e)[:1].upper() + str(e)[1:])
            except sqlite3.Error as e:
                return self.error(500, "words", f"The words can't be read or saved right now ({e})")
            return self.error(400, "bad_request", "action must be add, known, import, export or remove")

        def projects_api(self, path: str):
            """What the assistant remembers about project folders (projectmap.py): the person's own, on this PC."""
            m, me = self.command, self.me()
            if not self.signed_in():
                return self.error(401, "unauthorized", "sign in first")
            person = (me or {}).get("name") or "owner"
            if path == "/api/projects" and m == "GET":
                return self.send_json(200, projectmap.listing(gw.data_dir, person))
            if m != "POST":
                return self.error(405, "method", "GET or POST")
            data, good = self.read_json()
            if not good:
                return
            data = data if isinstance(data, dict) else {}
            if path == "/api/projects/for":  # what goes with a question about these paths
                paths = data.get("paths") if isinstance(data.get("paths"), list) else []
                if data.get("target") == "ai_pc" and gw.relay:
                    try:
                        code, out = gw.relay_json("POST", path, {"paths": paths}, timeout=6)
                    except OSError:
                        code, out = 200, {"project": None}
                    return self.send_json(200, out if code == 200 else {"project": None})
                if not gw.tools_allowed(me, self.local_trusted())[0] or tools.disabled_reason("read_file"):
                    return self.send_json(200, {"project": None})
                try:
                    found = projectmap.for_paths(gw.data_dir, person, paths, gw.project_ok(me), tools.file_parts)
                    if found and not tools.disabled_reason("project_note"):
                        found["text"] += projectmap.HOW_TO_REMEMBER
                    return self.send_json(200, {"project": found})
                except (OSError, ValueError):  # it only helps: never in the way of a question
                    return self.send_json(200, {"project": None})
            if self.runner_run() is not None:
                return self.error(403, "not_yours", "only the person can change this, not the page that runs the answer")
            try:
                return self.send_json(200, projectmap.change(gw.data_dir, person, data))
            except projectmap.ProjectError as e:
                return self.error(400, "bad_request", str(e))

        def memory_api(self, path: str):
            """The signed-in person's own memory: look through it, forget one item, a batch or everything."""
            m, me = self.command, self.me()
            if not self.signed_in():
                return self.error(401, "unauthorized", "sign in first")
            if path == "/api/memory" and m == "GET":
                return self.send_json(200, gw.memory_info(me))
            if m != "POST":
                return self.error(404, "not_found", "no such endpoint")
            data, good = self.read_json()
            if not good:
                return
            data = data if isinstance(data, dict) else {}
            if not gw.memory:
                return self.error(404, "memory_off", "memory is turned off on this PC ([memory] on = false)")
            user, ip = gw.mem_user(me), self.client_address[0]
            f = data.get("filter") if isinstance(data.get("filter"), dict) else {}
            f = {k: f[k] for k in ("query", "kind", "source", "before", "after", "older_days") if f.get(k) not in (None, "")}
            try:
                f = {k: (str(v)[:300] if k in ("query", "kind", "source") else float(v)) for k, v in f.items()}
            except (TypeError, ValueError):
                return self.error(400, "bad_filter", "dates and days must be numbers")
            if path == "/api/memory/search":
                try:
                    limit, offset = int(data.get("limit") or 50), max(0, int(data.get("offset") or 0))
                except (TypeError, ValueError):
                    limit, offset = 50, 0
                return self.send_json(200, gw.memory.search(user, f, limit, offset))
            if path == "/api/memory/recall":
                text = str(data.get("text") or "")[:4000]
                return self.send_json(200, {"items": gw.memory.recall(user, text, str(data.get("chat") or "")[:64])})
            if path == "/api/memory/forget":
                ids = data.get("ids") if isinstance(data.get("ids"), list) else None
                everything = data.get("all") is True
                if not (ids or f or everything):
                    return self.error(400, "nothing_chosen", "choose items, a filter, or everything")
                dry = data.get("dry_run") is True
                res = gw.memory.forget(user, ids=ids, f=f if not ids else None, everything=everything, dry_run=dry)
                if dry:
                    return self.send_json(200, {**res, "delete_chats": gw.memory.prefs(user)["delete_chats"]})
                delete = data.get("delete_chats") is True
                gw.memory.put(user, delete_chats=delete)  # the box is ticked the same way next time
                res["chats_deleted"] = gw.trash_chats(me, res["chats"]) if delete else 0
                for cid in res["chats"] if delete else []:
                    gw.memory.forget_chat(user, cid)
                gw.activity.add("memory", "forget all" if everything else "forget", me or {}, ip, count=res["count"],
                                filter=("everything" if everything else {"ids": len(ids)} if ids else f),
                                chats_deleted=res["chats_deleted"])
                return self.send_json(200, {**res, "stats": gw.memory_info(me)})
            if path == "/api/memory/forget_chat":
                cid = str(data.get("chat") or "")
                if not CHAT_ID.match(cid):
                    return self.error(400, "bad_id", "invalid chat id")
                gw.memory.forget_chat(user, cid)
                gw.activity.add("memory", "forget chat", me or {}, ip, chat=cid)
                return self.send_json(200, gw.memory_info(me))
            if path == "/api/memory/settings":
                kv = {k: data[k] for k in ("on", "recall") if isinstance(data.get(k), bool)}
                if isinstance(data.get("sources"), list):
                    kv["sources"] = [s for s in data["sources"] if s in memory.KINDS]
                gw.memory.put(user, **kv)  # off stops indexing and recall; what's stored stays until forgotten
                gw.activity.add("memory", "settings", me or {}, ip, details=kv)
                return self.send_json(200, gw.memory_info(me))
            if path == "/api/memory/rebuild":
                threading.Thread(target=gw.memory_rebuild, args=(me,), daemon=True).start()
                gw.activity.add("memory", "rebuild", me or {}, ip)
                return self.send_json(202, {"ok": True})
            if path == "/api/memory/unforget":
                n = gw.memory.unforget(user)
                gw.activity.add("memory", "unforget", me or {}, ip, count=n)
                threading.Thread(target=gw.memory_rebuild, args=(me,), daemon=True).start()
                return self.send_json(200, {"count": n})
            return self.error(404, "not_found", "no such endpoint")

        def logs_api(self, path: str, query: dict):
            """The activity log (everyone sees their own; admins everyone's) and the conversation log."""
            m, me = self.command, self.me()
            q = lambda k: (query.get(k) or [""])[0]  # noqa: E731
            if path == "/api/logs" and m == "GET":
                return self.send_json(200, gw.logs_info(me))
            if path == "/api/logs/activity" and m == "GET":
                if gw.relay and q("on") == "ai_pc":
                    try:
                        code, out = gw.relay_json("GET", "/api/logs/activity?" + "&".join(
                            f"{k}={q(k)}" for k in ("kind", "limit") if q(k)), timeout=8)
                    except OSError:
                        return self.error(502, "relay_offline", f"can't reach {gw.relay_name()}")
                    return self.send_json(code, out)
                kind = q("kind") or None
                if kind and kind not in logs.ActivityLog.KINDS:
                    return self.error(400, "bad_kind", "unknown kind")
                try:
                    limit = max(1, min(int(q("limit") or 200), 2000))
                except ValueError:
                    limit = 200
                return self.send_json(200, {"entries": gw.activity.read(me, kind=kind, limit=limit)})
            if path == "/api/logs/chats" and m == "GET":
                if not gw.chat_log:
                    return self.error(404, "off", "the conversation log is off")
                user = None if (me or {}).get("role") == "admin" and q("all") == "1" else ((me or {}).get("name") or "owner")
                lines = [json.dumps(e, ensure_ascii=False) for e in gw.chat_log.entries(user, q("chat") or None)]
                body = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
                return self.send_bytes(200, body, "application/x-ndjson", {
                    "Content-Disposition": f'attachment; filename="ysslabs-conversation-log-{time.strftime("%Y%m%d")}.jsonl"',
                    "Cache-Control": "no-store"})
            if path == "/api/logs/settings" and m == "POST":
                data, good = self.read_json()
                if not good:
                    return
                if (me or {}).get("role") != "admin":
                    return self.error(403, "admin_only", "only an admin can change this")
                if isinstance((data or {}).get("chat_log"), bool):
                    gw.set_chat_log(data["chat_log"])
                return self.send_json(200, gw.logs_info(me))
            return self.error(404, "not_found", "no such endpoint")

        def tools_access(self):
            """Share a folder, stop sharing one, or allow the whole PC. Only on the PC itself (loopback and a
            localhost Host): a phone or another PC can never widen what the assistant may touch here."""
            data, good = self.read_json()
            if not good:
                return
            data = data if isinstance(data, dict) else {}
            me = self.me()
            if data.get("target") == "ai_pc":
                if not self.narrows(data):
                    return self.error(403, "local_only", f"change this on {gw.relay_name() or 'the AI PC'} itself")
                try:  # taking permissions away on the AI PC works from anywhere, like here
                    code, out = gw.relay_json("POST", "/api/tools/access", {**data, "target": "here"}, timeout=15)
                except OSError:
                    return self.error(502, "relay_offline", f"can't reach {gw.relay_name()}")
                return self.send_json(code, out)
            person = (me or {}).get("name") or "owner"
            if data.get("user") and data["user"] != person:
                if (me or {}).get("role") != "admin":
                    return self.error(403, "admin_only", "only an admin can change someone else's tool settings")
                person = str(data["user"])[:64]
            cur = tools.access_for(gw.data_dir, person)
            if self.narrows(data, cur):
                # Only taking permissions away: works from any signed-in device (a phone can revoke everything).
                if not me or me.get("via") == "setup":
                    return self.error(403, "tools_not_allowed", "sign in first")
            else:
                if not self.local_trusted():
                    return self.error(403, "local_only", "this can only be changed on this PC itself "
                                      "(taking permissions away works from any device)")
                ok, why = gw.tools_allowed(me, True)
                if not ok:
                    return self.error(403, "tools_not_allowed", why)
            pm = data.get("prompt_mode")
            if pm == "none" and cur["prompt_mode"] != "none" and data.get("confirm") != "no prompt":
                return self.error(400, "confirm", "No Prompt runs every action without asking: send confirm \"no prompt\"")
            rule = data.get("remove_rule") if isinstance(data.get("remove_rule"), dict) else None
            try:
                access = tools.set_access(gw.data_dir, person, mode=data.get("mode"), add=data.get("add"),
                                          remove=data.get("remove"), prompt_mode=pm, remove_rule=rule,
                                          remove_chat=str(data["remove_chat"])[:64] if data.get("remove_chat") else None,
                                          revoke_all=data.get("revoke_all") is True)
            except tools.ToolError as e:
                return self.error(400, "bad_folder", str(e))
            if data.get("revoke_all") is True:  # Revoke all stops this person's schedules too
                gw.schedule.pause_person(person, "paused by Revoke all")
            if data.get("revoke_all") is True:  # "Revoke all" also switches Gmail off (the connection stays)
                try:
                    gw.gmail.change(person, level="off")
                except gmail.GmailError:
                    pass
            return self.send_json(200, {"access": access})  # logged by audit() as kind "access"

        def view_files(self):
            """Look at a file (or the files of a folder) an action in a chat made: {path} -> {show, files}. Only what the
            person shared, checked again for every file that is then loaded."""
            data, good = self.read_json()
            if not good:
                return
            data, me = data if isinstance(data, dict) else {}, self.me()
            if data.get("target") == "ai_pc" and gw.relay:
                try:
                    code, out = gw.relay_json("POST", "/api/tools/view", {**data, "target": "here"}, timeout=20)
                except OSError:
                    return self.error(502, "relay_offline", f"can't reach {gw.relay_name()}, the PC that runs the AI")
                return self.send_json(code, out)
            good, why = gw.tools_allowed(me, self.local_trusted())
            if not good or self.runner_run() is not None:
                return self.error(403, "not_allowed", why or "only a person can look at files")
            if data.get("cad"):   # a CAD model an action made (cad.Kept): only the person's own
                folder = cad.Kept(gw.data_dir).folder(data["cad"], (me or {}).get("name") or "owner")
                if folder is None:
                    return self.error(404, "not_found", "this model isn't kept any more: only the newest are. Ask for it again, or open the saved file")
                files, _n = showfiles.listing(folder)
                files = [f for f in files if f["path"] != "about.json"]
                show = gw.shows.give(folder, (me or {}).get("name") or "", frozenset(f["path"] for f in files))
                return self.send_json(200, {"show": show, "files": files, "count": len(files)})
            try:
                p = Path(os.path.realpath(tools.resolve(data.get("path"))))
                scope = gw.tool_scope(me)
                scope.check(p)
                if p.is_dir():
                    if scope.is_root(p):
                        return self.error(400, "whole_folder", "that is a whole shared folder, not what an action made")
                    folder, only, (files, n) = p, None, showfiles.listing(p)
                elif p.is_file():
                    folder, only, n = p.parent, frozenset([p.name]), 1
                    files = [{"path": p.name, "size": p.stat().st_size, "kind": showfiles.kind_of(p.name)}]
                else:
                    return self.error(404, "not_found", f"{p.name} isn't there any more")
            except tools.ToolError as e:
                return self.error(403, "not_allowed", str(e))
            except OSError as e:
                return self.error(404, "not_found", f"that can't be read: {e.strerror or e}")
            show = gw.shows.give(folder, (me or {}).get("name") or "", only, ok=lambda f: gw.tool_scope(me).check(f))
            return self.send_json(200, {"show": show, "files": files, "count": n, "folder": str(folder)})

        def training_api(self, path: str):
            """Model Comparison & Training → Train a model. Admins only; starting and installing only on this PC itself,
            stopping from any device (taking away is always easy)."""
            m, me, local = self.command, self.me() or {}, self.local_trusted()
            if me.get("role") != "admin" or me.get("via") == "setup":
                return self.error(403, "admin_only", "only an admin can train models")
            t = gw.training
            try:
                if m == "GET":
                    rid = path[len("/api/training/"):] if path.startswith("/api/training/") else ""
                    return self.send_json(200, t.detail(rid) if rid else {**t.view(), "can_edit": local})
                if m != "POST":
                    return self.error(405, "method", "GET or POST")
                data, good = self.read_json()
                if not good:
                    return
                data = data if isinstance(data, dict) else {}
                act, who = data.get("action"), {**me, "owner": me.get("owner")}
                if act not in ("stop", "view") and not local:
                    return self.error(403, "local_only", "training is started and changed on this PC itself (stopping works from any device)")
                if act == "start":
                    out = t.start(data, who)
                elif act == "resume":
                    out = t.resume(str(data.get("id")), who)
                elif act == "stop":
                    out = t.stop(str(data.get("id")), who)
                elif act == "use":
                    out = t.use_in_chats(str(data.get("id")), who)
                elif act == "archive":
                    out = t.archive(str(data.get("id")), bool(data.get("on", True)))
                elif act == "way":
                    gw.trainkit.choose(str(data.get("way")))
                    out = t.view()
                else:
                    return self.error(400, "bad_action", "unknown action")
                return self.send_json(200, out)
            except (training.TrainError, trainkit.KitError) as e:
                return self.error(400, "training", str(e))

        def library_api(self):
            """Settings -> Software library: what the assistant can do, the software that needs, installing it (fixed, checked
            files) and switching a function on or off. Admins only. Docker and voice, and switching something on, only on this
            PC itself; switching off works from any device, like everywhere."""
            m, me, local = self.command, self.me() or {}, self.local_trusted()
            if me.get("role") != "admin" or me.get("via") == "setup":
                return self.error(403, "admin_only", "only an admin can manage the software library")
            if m == "POST":
                data, good = self.read_json()
                if not good:
                    return
                data = data if isinstance(data, dict) else {}
                act = data.get("action")
                if act == "install":
                    names = [str(n) for n in data.get("names") or [] if isinstance(n, str)]
                    names = names if set(names) <= set(software.SOFTWARE) else [n for n in names if n not in software.SOFTWARE]
                    try:
                        here_only = [n for n in software.needs(names) if software.SOFTWARE[n][4] != "kit" and not gw.library.have(n)]
                    except KeyError:
                        return self.error(400, "bad_request", f"there is no software called {', '.join(names)[:80]}")
                    if here_only and not local:
                        return self.error(403, "local_only", f"{software.SOFTWARE[here_only[0]][0]} can only be installed on this PC itself")
                    if gw.relay and {"listen", "speak"} & set(names):
                        return self.error(400, "relayed", f"voice runs on {gw.relay_name()}: set it up there")
                    try:
                        gw.library.install(names)
                    except ValueError as e:
                        return self.error(400, "bad_request", str(e))
                    except RuntimeError as e:
                        return self.error(409, "busy", str(e))
                elif act == "cancel":
                    gw.library.cancel()
                elif act == "switch":
                    f = software.FUNCTIONS.get(str(data.get("function")))
                    on = data.get("on")
                    if not f or not f[3] or not isinstance(on, bool):
                        return self.error(400, "bad_request", "that can't be switched")
                    if on and not local:
                        return self.error(403, "local_only", "switching something on only works on this PC itself (switching off works from any device)")
                    for t in f[3]:
                        custom_tools.set_builtin(gw.data_dir, t, tools.SPECS, enabled=on)
                    if data["function"] == "browser":
                        gw.live.change({"on": on})
                        tools.LIVE_ON = gw.live.s["on"]
                else:
                    return self.error(400, "bad_action", "unknown action")
            elif m != "GET":
                return self.error(405, "method", "GET or POST")
            view = gw.library.view(gw.function_on)
            if gw.relay:   # the microphone and the voice belong to the PC that runs the AI
                view["software"] = [x for x in view["software"] if x["kind"] != "voice"]
                view["functions"] = [x for x in view["functions"] if not {"listen", "speak"} & set(x["needs"])]
            return self.send_json(200, {**view, "can_edit": local})

        def tools_custom(self, query: dict):
            """Settings â†’ Tools: built-in tools on/off and their descriptions, hand-made tools, "never ask" per tool.
            Admins only. Anything that adds or widens works only on this PC itself; switching off, deleting and
            "ask again" work from any signed-in admin device (taking things away is always easy)."""
            m, me, local = self.command, self.me() or {}, self.local_trusted()
            if me.get("role") != "admin" or me.get("via") == "setup":
                return self.error(403, "admin_only", "only an admin can manage tools")
            if m == "GET":
                if (query.get("export") or [""])[0] == "1":
                    body = json.dumps(custom_tools.export(gw.data_dir), indent=2, ensure_ascii=False).encode("utf-8")
                    return self.send_bytes(200, body, "application/json", {
                        "Content-Disposition": f'attachment; filename="ysslabs-tools-{time.strftime("%Y%m%d")}.json"',
                        "Cache-Control": "no-store"})
                return self.send_json(200, gw.tools_page(me, local))
            if m != "POST":
                return self.error(405, "method", "GET or POST")
            data, good = self.read_json()
            if not good:
                return
            data = data if isinstance(data, dict) else {}
            act = data.get("action")
            narrowing = (act == "delete" or (act in ("enable", "builtin") and data.get("enabled") is False
                                              and data.get("description") is None)
                         or (act == "always" and data.get("on") is False))
            if not narrowing and not local:
                return self.error(403, "local_only", "tools can only be added or widened on this PC itself "
                                  "(switching tools off and deleting them works from any device)")
            builtin_names = set(tools.SPECS) | {"run_powershell", "run_shell"}
            person = me.get("name") or "owner"
            out: dict = {}
            try:
                if act == "save":
                    old = data.get("old_name") if isinstance(data.get("old_name"), str) else None
                    t = custom_tools.save(gw.data_dir, data.get("tool"), builtin_names, old)
                    if old and old != t["name"]:  # a renamed tool doesn't keep the old name's "never ask"
                        tools.set_access(gw.data_dir, person, remove_rule={"tool": old, "args": None})
                    out["name"] = t["name"]
                elif act == "delete":
                    name = str(data.get("name") or "")
                    custom_tools.remove(gw.data_dir, name)
                    tools.set_access(gw.data_dir, person, remove_rule={"tool": name, "args": None})
                elif act == "restore":
                    out["name"] = custom_tools.restore(gw.data_dir, str(data.get("name") or ""), builtin_names)["name"]
                elif act == "enable":
                    custom_tools.set_enabled(gw.data_dir, str(data.get("name") or ""), data.get("enabled") is True)
                elif act == "described":
                    custom_tools.set_builtin(gw.data_dir, str(data.get("name") or ""), tools.ON_CALL, described=data.get("on"))
                elif act == "builtin":
                    custom_tools.set_builtin(gw.data_dir, str(data.get("name") or ""), tools.SPECS,
                                             enabled=data.get("enabled"), description=data.get("description"))
                elif act == "import":
                    out["imported"] = custom_tools.import_(gw.data_dir, data.get("payload"), builtin_names)
                elif act == "always":
                    name = str(data.get("name") or "")
                    if not tools.known(name):
                        return self.error(400, "bad_tool", f"no tool called {name}")
                    if data.get("on") is True:
                        if tools.access_for(gw.data_dir, person)["prompt_mode"] == "strict":
                            return self.error(400, "strict", "the Strict Prompt asks before every action and ignores "
                                              "saved permissions; choose another prompt mode first")
                        tools.set_access(gw.data_dir, person, add_rule={"tool": name, "args": None})
                    else:
                        tools.set_access(gw.data_dir, person, remove_rule={"tool": name, "args": None})
                else:
                    return self.error(400, "bad_action", "unknown action")
            except (custom_tools.CustomError, tools.ToolError) as e:
                return self.error(400, "bad_tool", str(e))
            return self.send_json(200, {"ok": True, **out, **gw.tools_page(me, local)})

        @staticmethod
        def narrows(data: dict, cur: dict | None = None) -> bool:
            """Does this access change only take permissions away (so any signed-in device may send it)?"""
            loosen = ("add", "mode", "prompt_mode")
            if any(data.get(k) not in (None, "") for k in loosen):
                pm, mode = data.get("prompt_mode"), data.get("mode")
                if data.get("add") or (mode not in (None, "", "folders")):
                    return False
                if pm not in (None, ""):
                    order = {"none": 0, "minimal": 1, "standard": 2, "strict": 3}
                    if pm not in order or (pm != "strict" and (cur is None or order[pm] < order.get(cur["prompt_mode"], 2))):
                        return False
            return any(data.get(k) for k in ("revoke_all", "remove_rule", "remove_chat", "remove", "mode", "prompt_mode"))

        def server_action(self):
            data, good = self.read_json()
            if not good:
                return
            data = data or {}
            act = data.get("action")
            if self.me().get("role") != "admin":
                return self.error(403, "admin_only", "only an admin can change the server")
            if act == "link":
                return self.sign_in_link(str(data.get("label") or "Sign-in link"))
            if act == "docker_setup":  # opens a window on this PC's screen (and maybe an administrator prompt)
                if not self.local_trusted():
                    return self.error(403, "local_only", "set up Docker on this PC itself")
                try:
                    gw.ctl.open_console(["docker", "setup"])
                except (gw.ctl.AiError, OSError) as e:
                    return self.error(400, "docker_failed", str(e))
                return self.send_json(200, {"ok": True})
            if act in ("host", "setup", "setup_cancel"):
                if not self.local_trusted():  # big downloads onto this PC: only from its own screen
                    return self.error(403, "local_only", "set up the AI on this PC itself")
                if act == "host":
                    try:
                        rep = gw.ctl.host_report(gw.ctl.load_config(gw.cfg["_path"]), sizes=bool(data.get("sizes")))
                    except gw.ctl.AiError as e:
                        return self.error(400, "host_failed", str(e))
                    return self.send_json(200, {**rep, "setup": gw.setup_status()})
                if act == "setup_cancel":
                    code, obj = gw.cancel_setup()
                    return self.send_json(code, obj)
                model = str(data.get("model") or "")
                old = gw.cfg["profiles"][gw.cfg["engine"]["default_profile"]]["model"] if data.get("adapt") is True else ""
                code, obj = gw.start_setup(model, data.get("use", True) is not False, self.me(), replaces=old)
                return self.send_json(code, obj)
            if act in ("use", "forget", "scan"):
                if not self.local_client():
                    return self.error(403, "local_only", "choose the AI's computer on this PC itself")
                if act == "scan":
                    return self.send_json(200, {"found": gw.ctl.discover(gw.cfg), **gw.ctl.server_choices(gw.cfg)})
                if act == "forget":
                    try:
                        gw.ctl.forget_server(gw.cfg, str(data.get("server") or ""))
                    except gw.ctl.AiError as e:
                        return self.error(400, "forget_failed", str(e))
                    return self.send_json(200, {"ok": True, **gw.ctl.server_choices(gw.cfg)})
                code, obj = gw.use_server(data)
                return self.send_json(code, obj)
            if gw.relay and act in ("unload", "load", "idle", "resources"):
                return self.relay(json.dumps(data).encode())
            if act == "report":
                return self.send_json(200, {"text": gw.pc_report()})
            if act == "adapt":
                if gw.relay:
                    return self.error(403, "local_only", "change this on the PC that runs the AI")
                m = data.get("model")
                if m and not self.local_trusted() and m in gw.cfg["models"] and not gw.ctl.local_model_file(gw.cfg, gw.cfg["models"][m]):
                    return self.error(403, "local_only", "a model can only be downloaded on that PC itself: open the app there")
                code, obj = gw.adapt(data, self.me())
                return self.send_json(code, obj)
            if act == "unload":
                code, obj = gw.unload("manual")
            elif act == "load":
                code, obj = gw.load(data.get("profile"), self.caller_key(), self.person())
            elif act == "resources":  # the screen's data (do: view), or a change (resources.changed)
                code, obj = (200, gw.res.view()) if data.get("do", "view") == "view" else \
                    gw.res.change({k: v for k, v in data.items() if k != "action"}, self.caller_key(), self.person())
            elif act == "idle":
                try:
                    code, obj = gw.set_idle(float(data.get("minutes")))
                except (TypeError, ValueError):
                    code, obj = 400, {"error": {"code": "bad_value", "message": "minutes must be a number"}}
            elif act == "share":
                if not self.local_client():
                    return self.error(403, "local_only", "sharing can only be changed on the server PC itself")
                try:
                    code, obj = gw.set_share(bool(data.get("on")))
                except gw.ctl.AiError as e:
                    return self.error(400, "share_failed", str(e))
                headers = {}
                if gw.mode == "token" and gw.auth_required and gw.token:  # this browser stays signed in after the switch
                    headers["Set-Cookie"] = (f"ai_session={gw.session_value()}; HttpOnly; SameSite=Strict; Path=/; "
                                             f"Max-Age={SESSION_SECONDS}")
                return self.send_json(code, obj, headers)
            elif act == "shortcuts":
                if not self.local_client():
                    return self.error(403, "local_only", "shortcuts can only be made on the server PC itself")
                try:
                    made = gw.ctl.cmd_shortcuts(gw.cfg)
                except gw.ctl.AiError as e:
                    return self.error(400, "shortcuts_failed", str(e))
                code, obj = 200, {"ok": True, "files": [str(f) for f in made]}
            elif act == "shutdown":
                if not self.local_client():
                    return self.error(403, "local_only", "shut it down from the server PC itself")
                self.send_json(200, {"ok": True})
                threading.Thread(target=gw.shutdown, daemon=True).start()
                return
            else:
                code, obj = 400, {"error": {"code": "bad_action", "message": "unknown action"}}
            return self.send_json(code, obj)

        def session_cookie(self, name: str) -> str:
            sid = gw.accounts.new_session(name, self.headers.get("User-Agent", ""), self.client_address[0])
            return f"ai_session={sid}; HttpOnly; SameSite=Strict; Path=/; Max-Age={auth.SESSION_SECONDS}"

        def failed(self, ip: str, e: auth.AuthError):
            gw.fails.setdefault(ip, []).append(time.time())
            time.sleep(0.4)  # slow down guessing
            return self.error(e.status, e.code, e.message)

        def login(self):
            """Sign in. {username, password} â†’ done, or {"mfa": true, "ticket"} â†’ {ticket, code} â†’ done.
            {token} also works: an API token (sign-in link) or, with auth = "token", the old AI_TOKEN."""
            ip = self.client_address[0]
            if not gw.auth_required:
                return self.send_json(200, {"ok": True})
            if not gw.login_allowed(ip):
                return self.error(429, "too_many_tries", "too many wrong tries; wait a minute")
            data, good = self.read_json()
            if not good:
                return
            data = data if isinstance(data, dict) else {}
            tok = str(data.get("token", "")).strip()
            if tok:
                if gw.token and hmac.compare_digest(tok.encode(), gw.token.encode()):
                    gw.fails.pop(ip, None)
                    cookie = (f"ai_session={gw.session_value()}; HttpOnly; SameSite=Strict; Path=/; "
                              f"Max-Age={SESSION_SECONDS}")
                    return self.send_json(200, {"ok": True}, {"Set-Cookie": cookie})
                u = gw.accounts.token_user(tok) if gw.mode == "accounts" else None
                if u:
                    gw.fails.pop(ip, None)
                    return self.send_json(200, {"ok": True}, {"Set-Cookie": self.session_cookie(u["name"])})
                return self.failed(ip, auth.AuthError("wrong_token", "that sign-in link or token isn't valid", 401))
            if gw.mode != "accounts":
                return self.error(400, "bad_request", "this server signs in with its token")
            try:
                if data.get("ticket"):
                    res = gw.accounts.check_code(str(data["ticket"]), str(data.get("code", "")))
                else:
                    res = gw.accounts.check_login(str(data.get("username", "")), str(data.get("password", "")))
            except auth.AuthError as e:
                return self.failed(ip, e)
            if "ticket" in res:
                return self.send_json(200, {"ok": False, "mfa": True, "ticket": res["ticket"]})
            gw.fails.pop(ip, None)
            out = {"ok": True, "user": res["user"]["name"]}
            if data.get("want_token"):  # another PC or the phone app signing in: it keeps a token, not a cookie
                label = str(data.get("label") or "") or self.device_label()
                out["token"] = gw.accounts.new_token(res["user"]["name"], label)
            return self.send_json(200, out, {"Set-Cookie": self.session_cookie(res["user"]["name"])})

        def device_label(self) -> str:
            ua = self.headers.get("User-Agent", "")
            kind = "Android" if "Android" in ua else "iPhone/iPad" if ("iPhone" in ua or "iPad" in ua) else \
                "Windows" if "Windows" in ua else "Mac" if "Mac OS" in ua else "Linux" if "Linux" in ua else "Device"
            return f"{kind} app sign-in"

        def account(self):
            """The signed-in user's own account. First run on the PC itself: {action: "setup"} makes the owner."""
            me = self.me()
            acc = gw.accounts
            if self.command == "GET":
                if not me.get("name"):
                    return self.send_json(200, {"user": None, "mode": gw.mode})
                return self.send_json(200, {
                    "user": acc.get(me["name"]), "via": me["via"], "mode": gw.mode,
                    "trust_this_pc": gw.trust_local, "this_pc": self.local_trusted(),
                    "sessions": acc.list_sessions(me["name"]), "tokens": acc.list_tokens(me["name"]),
                    "legacy_password": bool(gw.token) and me["role"] == "admin"})
            if self.command != "POST":
                return self.error(405, "method", "method not allowed")
            data, good = self.read_json()
            if not good:
                return
            data = data if isinstance(data, dict) else {}
            act = data.get("action")
            try:
                if act == "setup":
                    if me.get("via") != "setup" or acc.has_users():
                        return self.error(403, "already_set_up", "the owner's account already exists")
                    u = acc.add_user(str(data.get("username", "")), str(data.get("password", "")),
                                     role="admin", tools="this_pc", owner=True)
                    acc._stamp_login(u["name"])
                    return self.send_json(200, {"ok": True, "user": u},
                                          {"Set-Cookie": self.session_cookie(u["name"])})
                if not me.get("name"):
                    return self.error(403, "no_account", "this sign-in has no account of its own")
                name = me["name"]
                if act == "password":
                    acc.change_password(name, str(data.get("old", "")), str(data.get("new", "")))
                    return self.send_json(200, {"ok": True}, {"Set-Cookie": self.session_cookie(name)})
                if act == "mfa_begin":
                    out = acc.mfa_begin(name)
                    qr = gw.ctl.qr_module()
                    return self.send_json(200, {**out, "qr_svg": qr.to_svg(qr.qr_matrix(out["uri"]))})
                if act == "mfa_confirm":
                    return self.send_json(200, {"ok": True, "recovery": acc.mfa_confirm(name, str(data.get("code", "")))})
                if act == "mfa_off":
                    acc.mfa_off(name, str(data.get("password", "")))
                    return self.send_json(200, {"ok": True})
                if act == "recovery":
                    if not auth.check_password(str(data.get("password", "")), acc._find(acc._db(), name)["hash"]):
                        raise auth.AuthError("wrong_password", "the password isn't right", 401)
                    return self.send_json(200, {"ok": True, "recovery": acc.new_recovery(name)})
                if act == "token_revoke":
                    acc.revoke_token(name, str(data.get("id", "")))
                    return self.send_json(200, {"ok": True})
                if act == "session_revoke":
                    acc.revoke_session(name, str(data.get("id", "")))
                    return self.send_json(200, {"ok": True})
                if act == "legacy_off":
                    if me["role"] != "admin":
                        return self.error(403, "admin_only", "only an admin can do that")
                    gw.ctl.set_env_value("AI_TOKEN", "")
                    gw.reload_settings(gw.cfg)
                    return self.send_json(200, {"ok": True})
            except auth.AuthError as e:
                return self.error(e.status, e.code, e.message)
            return self.error(400, "bad_action", "unknown action")

        def users(self):
            """Admins: list, add and change users (users are disabled, never deleted)."""
            if self.me().get("role") != "admin":
                return self.error(403, "admin_only", "only an admin can manage users")
            acc = gw.accounts
            if self.command == "GET":
                return self.send_json(200, {"users": acc.list_users()})
            if self.command != "POST":
                return self.error(405, "method", "method not allowed")
            data, good = self.read_json()
            if not good:
                return
            data = data if isinstance(data, dict) else {}
            try:
                if data.get("action") == "add":
                    u = acc.add_user(str(data.get("username", "")), str(data.get("password", "")),
                                     role=str(data.get("role", "user")), tools=str(data.get("tools", "none")))
                    return self.send_json(200, {"ok": True, "user": u})
                if data.get("action") == "update":
                    kw = {k: data[k] for k in ("role", "tools", "disabled", "password") if k in data}
                    u = acc.update_user(str(data.get("username", "")), mfa_off=bool(data.get("mfa_off")), **kw)
                    return self.send_json(200, {"ok": True, "user": u})
            except auth.AuthError as e:
                return self.error(e.status, e.code, e.message)
            return self.error(400, "bad_action", "unknown action")

        def sign_in_link(self, label: str):
            """A new sign-in token for the signed-in user, as a link and QR code (shown once)."""
            me = self.me()
            if gw.mode != "accounts" or not me.get("name"):
                return self.error(400, "no_accounts", "sign-in links need accounts (server.auth = \"accounts\")")
            urls = gw.ctl.share_urls(gw.cfg) if gw.ctl.is_sharing(gw.cfg) else []
            if not urls:
                return self.error(400, "not_shared", "turn on sharing first, so other devices can reach this PC")
            tok = gw.accounts.new_token(me["name"], label[:60])
            link = f"{urls[0]}/#token={tok}"
            qr = gw.ctl.qr_module()
            return self.send_json(200, {"ok": True, "link": link, "qr_svg": qr.to_svg(qr.qr_matrix(link))})

        def person(self):
            w = self.me() or {}
            return w.get("name") or "owner"

        def runs_api(self, path: str, query: dict):
            """Answers that run on this PC. The device that asks starts, watches, answers and stops a run; the runner
            page (its own token) claims, reads its job, beats and finishes."""
            m = self.command
            rest = path[len("/api/runs"):].strip("/")
            parts = rest.split("/") if rest else []
            try:
                if len(parts) == 2 and parts[1] == "claim" and m == "POST":
                    # before sign-in: the runner page trades its one-time code for the run's token (this PC only)
                    if not self.local_client():
                        return self.error(403, "local_only", "runner pages run on the PC itself")
                    data, good = self.read_json()
                    if not good:
                        return
                    tok = gw.runs.claim(parts[0], str((data or {}).get("code", "")))
                    return self.send_json(200, {"token": tok})
                if gw.chats_dir is None:
                    return self.error(404, "history_off", "answers on this PC need server history (server.history)")
                run = self.runner_run()
                if run is not None:  # the runner page itself
                    if not parts or parts[0] != run["id"]:
                        return self.error(403, "other_run", "a runner page may only touch its own run")
                    if len(parts) == 2 and parts[1] == "job" and m == "GET":
                        return self.send_json(200, gw.runs.job(run))
                    if len(parts) == 2 and parts[1] == "beat" and m == "POST":
                        raw = self.read_body()
                        if raw is None:
                            return
                        if len(raw) > runner.LIVE_MAX:
                            return self.error(413, "too_big", "live answer too big")
                        try:
                            data = json.loads(raw or b"{}")
                        except ValueError:
                            return self.error(400, "bad_json", "send JSON")
                        data = data if isinstance(data, dict) else {}
                        before = (run.get("ask") or {}).get("id")
                        out = gw.runs.beat(run, data.get("live"), data.get("ask"), data.get("state"), data.get("steer_seen"))
                        now_ask = (run.get("ask") or {}).get("id")
                        if now_ask and now_ask != before:  # a new question: the person may be away from every screen
                            try:
                                gw.notifier.needs_input(gw.mem_user(self.me()))
                            except Exception:  # noqa: BLE001  (a ping is a nicety, never a reason to fail the run)
                                pass
                        return self.send_json(200, out)
                    if len(parts) == 2 and parts[1] == "done" and m == "POST":
                        data, good = self.read_json()
                        if not good:
                            return
                        data = data if isinstance(data, dict) else {}
                        gw.runs.finish(run, str(data.get("state") or "done"), str(data.get("error") or "")[:500])
                        return self.send_json(200, {"ok": True})
                    return self.error(404, "not_found", "no such runner endpoint")
                if not self.signed_in():
                    return self.error(401, "unauthorized", "log in first")
                person = self.person()
                if not parts:
                    if m == "GET":
                        chat = (query.get("chat") or [""])[0]
                        return self.send_json(200, {"runs": gw.runs.list_for(person, chat or None),
                                                    "available": gw.runs.available()})
                    if m == "POST":
                        data, good = self.read_json()
                        if not good:
                            return
                        data = data if isinstance(data, dict) else {}
                        cid, mid = str(data.get("chat_id", "")), str(data.get("msg_id", ""))
                        if not CHAT_ID.match(cid) or not mid or len(mid) > 100:
                            return self.error(400, "bad_request", "send chat_id and msg_id")
                        if not gw.chat_path(cid, gw.user_chats(self.me())).exists():
                            return self.error(404, "not_found", "save the chat first")
                        r = gw.runs.start(self.me().get("name"), self.local_trusted(), cid, mid, str(data.get("mode") or "send"))
                        return self.send_json(200, r)
                    return self.error(405, "method", "GET or POST")
                run = gw.runs.get(parts[0], person)
                if len(parts) == 1 and m == "GET":
                    return self.send_json(200, gw.runs.view(run))
                if len(parts) == 2 and parts[1] == "stop" and m == "POST":
                    self.read_json()
                    gw.runs.stop(run)
                    gw.live.close_chat(run["person"], run["chat_id"], "closed: the answer was stopped")
                    return self.send_json(200, gw.runs.view(run))
                if len(parts) == 2 and parts[1] == "answer" and m == "POST":
                    data, good = self.read_json()
                    if not good:
                        return
                    data = data if isinstance(data, dict) else {}
                    gw.runs.answer(run, str(data.get("ask_id", "")), str(data.get("answer", "")), self.local_trusted())
                    return self.send_json(200, gw.runs.view(run))
                if len(parts) == 2 and parts[1] == "steer" and m == "POST":
                    # a note for the running answer (only the person who started it: runs.get checks that)
                    data, good = self.read_json()
                    if not good:
                        return
                    data = data if isinstance(data, dict) else {}
                    note = gw.runs.steer(run, data.get("text"), self.local_trusted())
                    return self.send_json(200, {"note": note, "run": gw.runs.view(run)})
                return self.error(404, "not_found", "no such endpoint")
            except runner.RunError as e:
                return self.error(e.status, e.code, e.message)

        def chats(self, path: str, query: dict):
            m = self.command
            base = gw.user_chats(self.me())
            if path == "/api/chats" and m == "GET":
                return self.send_json(200, gw.list_chats((query.get("q") or [""])[0], base))
            if path == "/api/chats/export" and m == "GET":
                chats = []
                for p in sorted(base.glob("*.json")):
                    try:
                        chats.append(json.loads(p.read_text(encoding="utf-8")))
                    except (OSError, ValueError):
                        pass
                return self.send_json(200, chats, {
                    "Content-Disposition": f'attachment; filename="ysslabs-chats-{time.strftime("%Y%m%d")}.json"'})
            if path == "/api/chats/import" and m == "POST":
                data, good = self.read_json()
                if not good:
                    return
                if not isinstance(data, list):
                    return self.error(400, "bad_request", "send a list of chats")
                done = skipped = 0
                for c in data:
                    cid = str((c or {}).get("id", "")) if isinstance(c, dict) else ""
                    if gw.valid_chat(cid, c):
                        skipped += 1
                        continue
                    stored = gw.write_chat(c, base)
                    if stored is c:
                        gw.log_chat(c, self.me())
                        gw.memory_soon(self.me(), gw.chat_path(cid, base))
                    done += stored is c
                    skipped += stored is not c
                return self.send_json(200, {"imported": done, "skipped": skipped})
            cid = path[len("/api/chats/"):]
            if not CHAT_ID.match(cid):
                return self.error(400, "bad_id", "invalid chat id")
            p = gw.chat_path(cid, base)
            if m in ("PUT", "DELETE"):
                busy = gw.runs.active_for_chat(self.person(), cid)
                if busy is not None and self.runner_run() is not busy:
                    # the answer is being written on this PC: only its runner page may save this chat meanwhile
                    return self.error(409, "running", "an answer is running on the PC for this chat; wait or stop it")
            if m == "GET":
                if not p.exists():
                    return self.error(404, "not_found", "no such chat")
                return self.send_bytes(200, p.read_bytes(), "application/json", {"Cache-Control": "no-store"})
            if m == "PUT":
                data, good = self.read_json()
                if not good:
                    return
                problem = gw.valid_chat(cid, data)
                if problem:
                    return self.error(400, "bad_chat", problem)
                data["id"] = cid
                last = (data.get("messages") or [None])[-1]
                if isinstance(last, dict) and last.get("done"):
                    gw.queue.answer_over(self.caller_key())
                stored = gw.write_chat(data, base)
                if stored is data:
                    gw.log_chat(data, self.me())
                    gw.memory_soon(self.me(), p)
                return self.send_json(200, stored)
            if m == "DELETE":
                with gw.store_lock:
                    p.unlink(missing_ok=True)
                    gw.summaries.pop(str(p), None)
                person = (self.me() or {}).get("name") or "owner"
                if any(r.get("chat") == cid for r in tools.access_for(gw.data_dir, person)["chat_rules"]):
                    tools.set_access(gw.data_dir, person, remove_chat=cid)  # its "allowed in this chat" go with it
                gw.memory_soon(self.me(), p)  # gone, so its memory goes too
                return self.send_json(200, {"ok": True})
            return self.error(405, "method", "method not allowed")

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        """A client that hangs up (a closed tab, a phone going to sleep, a restart) is one quiet line in the log, not a
        traceback; anything else still gets the full traceback."""
        err = sys.exc_info()[1]
        if isinstance(err, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, TimeoutError)):
            print(f"{client_address[0]} disconnected ({type(err).__name__})", flush=True)
            return
        super().handle_error(request, client_address)


def make_server(ctl, cfg: dict) -> tuple[Server, Gateway]:
    gw = Gateway(ctl, cfg)
    srv = Server((cfg["server"]["host"], int(cfg["server"]["port"])), make_handler(gw))
    return srv, gw


def serve_loop(gw: Gateway, srv: Server) -> None:
    """Serve until shut down; re-listen on the new address when sharing is switched on or off."""
    handler = srv.RequestHandlerClass
    threading.Thread(target=gw.idle_watch, daemon=True).start()
    threading.Thread(target=gw.res.watch, daemon=True, name="resources").start()
    threading.Thread(target=gw.guard_watch, daemon=True, name="guard").start()
    threading.Thread(target=gw.parking.after_start, daemon=True, name="parked").start()
    if gw.schedule.s["on"]:
        threading.Thread(target=gw.schedule.loop, daemon=True, name="schedules").start()
    if gw.memory:
        threading.Thread(target=gw.memory_worker, daemon=True).start()
        threading.Thread(target=gw.memory_watch, daemon=True).start()
    while True:
        gw.server, gw.rebind = srv, False
        cfg = gw.cfg
        print(f"{cfg['server'].get('name')} gateway on {cfg['server']['host']}:{cfg['server']['port']}"
              f" (engine on port {cfg['engine']['engine_port']}, password {'on' if gw.auth_required else 'off'}, "
              f"history {'on' if gw.chats_dir else 'off'}, idle unload "
              f"{f'{gw.idle_minutes:g} min' if gw.idle_minutes else 'off'})", flush=True)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            gw.exiting = True
        finally:
            srv.server_close()
        if gw.exiting or not gw.rebind:
            gw.exiting = True
            gw.runs.shutdown()  # no runner page outlives its server
            gw.live.shutdown()  # nor a live browser
            sandbox.sweep_workdirs(every=True)  # nor the files an answer's sandbox runs kept
            return
        for _ in range(50):  # the old socket may take a moment to free
            try:
                srv = Server((gw.cfg["server"]["host"], int(gw.cfg["server"]["port"])), handler)
                break
            except OSError:
                time.sleep(0.1)
        else:
            print("couldn't listen on the new address; going back to this PC only", flush=True)
            cfg, _ = gw.ctl.set_sharing(gw.cfg, False)
            gw.reload_settings(cfg)
            srv = Server((cfg["server"]["host"], int(cfg["server"]["port"])), handler)


def serve(ctl, cfg: dict) -> None:
    srv, gw = make_server(ctl, cfg)
    serve_loop(gw, srv)


if __name__ == "__main__":
    sys.exit("run `python aictl.py serve` instead")
