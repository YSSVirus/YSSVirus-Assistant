"""Accounts for YSSVirus Assistant: users, passwords, two-step codes, sessions and sign-in tokens.

Standard library only (like aictl.py and gateway.py). Everything lives in two private files in the
data folder:

  users.json     users (scrypt password hashes, role, tools permission, authenticator secret,
                 hashed recovery codes) and API tokens (only their SHA-256 is stored)
  sessions.json  signed-in browsers (only the SHA-256 of each session id is stored)

Nothing here trusts the network: the gateway decides who is asking (cookie, Bearer token, or this
PC itself) and calls these functions.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import struct
import threading
import time
from pathlib import Path

import atomic

SESSION_SECONDS = 30 * 86400
TICKET_SECONDS = 300           # between the password step and the two-step code
TOTP_STEP, TOTP_DIGITS = 30, 6
SCRYPT = {"n": 2**14, "r": 8, "p": 1}
USERNAME = re.compile(r"^[A-Za-z0-9._-]{2,32}$")
MIN_PASSWORD = 8
ROLES = ("admin", "user")
TOOLS = ("none", "this_pc", "all")  # who may run system tools: nobody / only from the PC itself / from any device
TOKEN_PREFIX = "yss_"


class AuthError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


# --------------------------------------------------------------------------- primitives

def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, dklen=32, maxmem=64 * 2**20, **SCRYPT)
    return "scrypt${n}${r}${p}${s}${h}".format(**SCRYPT, s=base64.b64encode(salt).decode(),
                                                 h=base64.b64encode(dk).decode())


def check_password(password: str, stored: str) -> bool:
    try:
        kind, n, r, p, s, h = stored.split("$")
        if kind != "scrypt":
            return False
        dk = hashlib.scrypt(password.encode(), salt=base64.b64decode(s), n=int(n), r=int(r), p=int(p),
                            dklen=32, maxmem=64 * 2**20)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(dk, base64.b64decode(h))


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def totp(secret: str, step: int) -> str:
    """RFC 6238 (HMAC-SHA1, 30 s, 6 digits), the kind every authenticator app shows."""
    key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    mac = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    num = (struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % 10**TOTP_DIGITS
    return str(num).zfill(TOTP_DIGITS)


def totp_match(secret: str, code: str, now: float | None = None, last_step: int = -1) -> int | None:
    """The time step a code belongs to (one step either side for clock drift), or None.
    A step at or before last_step is refused, so a code can't be used twice."""
    code = re.sub(r"\s", "", code or "")
    if not re.fullmatch(r"\d{6}", code):
        return None
    now_step = int((time.time() if now is None else now) // TOTP_STEP)
    for step in (now_step, now_step - 1, now_step + 1):
        if step > last_step and hmac.compare_digest(totp(secret, step), code):
            return step
    return None


def otpauth_uri(secret: str, user: str, issuer: str) -> str:
    from urllib.parse import quote
    return (f"otpauth://totp/{quote(issuer)}:{quote(user)}?secret={secret}&issuer={quote(issuer)}"
            f"&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_STEP}")


def new_recovery_codes(n: int = 8) -> list[str]:
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return ["-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(2)) for _ in range(n)]


# --------------------------------------------------------------------------- store

class Accounts:
    """Users, API tokens and sessions, kept in data_dir. Thread-safe within one process."""

    def __init__(self, data_dir: Path, issuer: str = "YSSVirus Assistant"):
        self.dir = Path(data_dir)
        self.users_file = self.dir / "users.json"
        self.sessions_file = self.dir / "sessions.json"
        self.issuer = issuer
        self.lock = threading.RLock()
        self.tickets: dict[str, dict] = {}  # password accepted, waiting for the two-step code

    # ---------------------------------------------------------------- files

    def _read(self, path: Path, empty: dict) -> dict:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else empty
        except (FileNotFoundError, ValueError):
            return empty

    def _write(self, path: Path, data: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        atomic.replace(tmp, path)

    def _db(self) -> dict:
        db = self._read(self.users_file, {})
        db.setdefault("users", [])
        db.setdefault("tokens", [])
        return db

    def _sessions(self) -> dict:
        s = self._read(self.sessions_file, {})
        now = time.time()
        return {k: v for k, v in s.items() if isinstance(v, dict) and v.get("expires", 0) > now}

    # ---------------------------------------------------------------- users

    def has_users(self) -> bool:
        return any(not u.get("disabled") for u in self._db()["users"])

    def _find(self, db: dict, name: str) -> dict | None:
        name = (name or "").strip().lower()
        return next((u for u in db["users"] if u["name"].lower() == name), None)

    @staticmethod
    def public(u: dict) -> dict:
        return {"name": u["name"], "role": u["role"], "tools": u.get("tools", "none"),
                "owner": bool(u.get("owner")), "mfa": bool(u.get("totp")), "disabled": bool(u.get("disabled")),
                "created": u.get("created"), "last_login": u.get("last_login"),
                "recovery_left": len(u.get("recovery", [])), "google": u.get("google")}

    def list_users(self) -> list[dict]:
        return [self.public(u) for u in self._db()["users"]]

    def owner(self) -> dict | None:
        """The PC's owner: the account made first (on the PC itself). Falls back to the first active admin."""
        users = [u for u in self._db()["users"] if not u.get("disabled")]
        u = next((x for x in users if x.get("owner")), None) or next((x for x in users if x["role"] == "admin"), None)
        return self.public(u) if u else None

    def get(self, name: str) -> dict | None:
        u = self._find(self._db(), name)
        return self.public(u) if u else None

    def add_user(self, name: str, password: str, role: str = "user", tools: str = "none",
                 owner: bool = False) -> dict:
        name = (name or "").strip()
        if not USERNAME.fullmatch(name):
            raise AuthError("bad_username", "use 2-32 letters, digits, dots, dashes or underscores")
        check_strength(password)
        if role not in ROLES or tools not in TOOLS:
            raise AuthError("bad_value", "unknown role or tools setting")
        with self.lock:
            db = self._db()
            if self._find(db, name):
                raise AuthError("exists", f"there is already a user called {name}", 409)
            u = {"name": name, "hash": hash_password(password), "role": role, "tools": tools,
                 "created": int(time.time())}
            if owner and not any(x.get("owner") for x in db["users"]):
                u["owner"] = True
            db["users"].append(u)
            self._write(self.users_file, db)
        return self.public(u)

    def update_user(self, name: str, *, role: str | None = None, tools: str | None = None,
                    disabled: bool | None = None, password: str | None = None, mfa_off: bool = False) -> dict:
        with self.lock:
            db = self._db()
            u = self._find(db, name)
            if not u:
                raise AuthError("no_user", "no such user", 404)
            if role is not None:
                if role not in ROLES:
                    raise AuthError("bad_value", "unknown role")
                u["role"] = role
            if tools is not None:
                if tools not in TOOLS:
                    raise AuthError("bad_value", "unknown tools setting")
                u["tools"] = tools
            if disabled is not None:
                u["disabled"] = bool(disabled)
            if password is not None:
                check_strength(password)
                u["hash"] = hash_password(password)
            if mfa_off:
                for k in ("totp", "totp_last", "totp_pending", "recovery"):
                    u.pop(k, None)
            admins = [x for x in db["users"] if x["role"] == "admin" and not x.get("disabled")]
            if not admins:
                raise AuthError("last_admin", "keep at least one active admin")
            self._write(self.users_file, db)
            if disabled or password is not None:
                self.revoke_sessions(u["name"])
                if disabled:
                    self._revoke_tokens(u["name"])
        return self.public(u)

    # ---------------------------------------------------------------- password + two-step sign-in

    def check_login(self, name: str, password: str) -> dict:
        """Step 1. Returns {"user": public} when done, or {"ticket": id} when a two-step code is needed."""
        db = self._db()
        u = self._find(db, name)
        # hash something anyway so a missing user takes as long as a wrong password
        ok = check_password(password or "", u["hash"] if u else hash_password("x"))
        if not u or not ok or u.get("disabled"):
            raise AuthError("wrong_login", "wrong username or password", 401)
        if u.get("totp"):
            tid = secrets.token_urlsafe(24)
            with self.lock:
                now = time.time()
                self.tickets = {k: v for k, v in self.tickets.items() if v["expires"] > now}
                self.tickets[sha(tid)] = {"user": u["name"], "expires": now + TICKET_SECONDS}
            return {"ticket": tid}
        self._stamp_login(u["name"])
        return {"user": self.public(u)}

    def check_code(self, ticket: str, code: str) -> dict:
        """Step 2: an authenticator code, or one of the recovery codes (each works once)."""
        with self.lock:
            t = self.tickets.get(sha(ticket or ""))
            if not t or t["expires"] < time.time():
                raise AuthError("ticket_expired", "that took too long; sign in again", 401)
            db = self._db()
            u = self._find(db, t["user"])
            if not u or u.get("disabled"):
                raise AuthError("wrong_login", "wrong username or password", 401)
            if not self._use_code(u, code):
                raise AuthError("wrong_code", "that code isn't right", 401)
            self._write(self.users_file, db)
            self.tickets.pop(sha(ticket), None)
        self._stamp_login(u["name"])
        return {"user": self.public(u)}

    def _use_code(self, u: dict, code: str) -> bool:
        step = totp_match(u.get("totp", ""), code, last_step=int(u.get("totp_last", -1))) if u.get("totp") else None
        if step is not None:
            u["totp_last"] = step
            return True
        h = sha((code or "").strip().lower())
        if h in u.get("recovery", []):
            u["recovery"].remove(h)
            return True
        return False

    def _stamp_login(self, name: str) -> None:
        with self.lock:
            db = self._db()
            u = self._find(db, name)
            if u:
                u["last_login"] = int(time.time())
                self._write(self.users_file, db)

    def change_password(self, name: str, old: str, new: str) -> None:
        u = self._find(self._db(), name)
        if not u or not check_password(old or "", u["hash"]):
            raise AuthError("wrong_password", "the current password isn't right", 401)
        self.update_user(name, password=new)

    # ---------------------------------------------------------------- authenticator app

    def mfa_begin(self, name: str) -> dict:
        with self.lock:
            db = self._db()
            u = self._find(db, name)
            if not u:
                raise AuthError("no_user", "no such user", 404)
            secret = new_totp_secret()
            u["totp_pending"] = secret
            self._write(self.users_file, db)
        return {"secret": secret, "uri": otpauth_uri(secret, u["name"], self.issuer)}

    def mfa_confirm(self, name: str, code: str) -> list[str]:
        """Turn the pending secret on once a code from the app matches. Returns new recovery codes."""
        with self.lock:
            db = self._db()
            u = self._find(db, name)
            if not u or not u.get("totp_pending"):
                raise AuthError("no_pending", "start setting up the authenticator first")
            step = totp_match(u["totp_pending"], code)
            if step is None:
                raise AuthError("wrong_code", "that code isn't right; check the phone's clock", 401)
            u["totp"], u["totp_last"] = u.pop("totp_pending"), step
            codes = new_recovery_codes()
            u["recovery"] = [sha(c) for c in codes]
            self._write(self.users_file, db)
        return codes

    def new_recovery(self, name: str) -> list[str]:
        with self.lock:
            db = self._db()
            u = self._find(db, name)
            if not u or not u.get("totp"):
                raise AuthError("no_mfa", "turn on two-step sign-in first")
            codes = new_recovery_codes()
            u["recovery"] = [sha(c) for c in codes]
            self._write(self.users_file, db)
        return codes

    def mfa_off(self, name: str, password: str) -> None:
        u = self._find(self._db(), name)
        if not u or not check_password(password or "", u["hash"]):
            raise AuthError("wrong_password", "the password isn't right", 401)
        self.update_user(name, mfa_off=True)

    # ---------------------------------------------------------------- sessions (browser cookies)

    def new_session(self, name: str, device: str = "", ip: str = "") -> str:
        sid = secrets.token_urlsafe(32)
        with self.lock:
            s = self._sessions()
            now = int(time.time())
            s[sha(sid)] = {"id": secrets.token_hex(6), "user": name, "created": now,
                           "expires": now + SESSION_SECONDS, "device": device[:120], "ip": ip}
            self._write(self.sessions_file, s)
        return sid

    def session_user(self, sid: str) -> dict | None:
        if not sid:
            return None
        rec = self._sessions().get(sha(sid))
        if not rec:
            return None
        u = self._find(self._db(), rec["user"])
        return self.public(u) | {"session": rec["id"]} if u and not u.get("disabled") else None

    def list_sessions(self, name: str) -> list[dict]:
        return [{k: v for k, v in r.items() if k != "user"} for r in self._sessions().values()
                if r["user"].lower() == name.lower()]

    def end_session(self, sid: str) -> None:
        with self.lock:
            s = self._sessions()
            s.pop(sha(sid or ""), None)
            self._write(self.sessions_file, s)

    def revoke_session(self, name: str, short_id: str) -> None:
        with self.lock:
            s = self._sessions()
            s = {k: v for k, v in s.items() if not (v["user"].lower() == name.lower() and v["id"] == short_id)}
            self._write(self.sessions_file, s)

    def revoke_sessions(self, name: str) -> None:
        with self.lock:
            s = {k: v for k, v in self._sessions().items() if v["user"].lower() != name.lower()}
            self._write(self.sessions_file, s)

    # ---------------------------------------------------------------- API tokens (links, other PCs, apps)

    def new_token(self, name: str, label: str) -> str:
        tok = TOKEN_PREFIX + secrets.token_urlsafe(32)
        with self.lock:
            db = self._db()
            if not self._find(db, name):
                raise AuthError("no_user", "no such user", 404)
            db["tokens"].append({"id": secrets.token_hex(6), "user": self._find(db, name)["name"],
                                 "label": (label or "Sign-in link")[:60], "hash": sha(tok),
                                 "created": int(time.time())})
            self._write(self.users_file, db)
        return tok

    def token_user(self, tok: str) -> dict | None:
        if not tok or not tok.startswith(TOKEN_PREFIX):
            return None
        db = self._db()
        h = sha(tok)
        rec = next((t for t in db["tokens"] if hmac.compare_digest(t["hash"], h)), None)
        if not rec:
            return None
        u = self._find(db, rec["user"])
        if not u or u.get("disabled"):
            return None
        if time.time() - rec.get("last_used", 0) > 300:  # don't rewrite the file on every request
            with self.lock:
                rec["last_used"] = int(time.time())
                self._write(self.users_file, db)
        return self.public(u) | {"token": rec["id"]}

    def list_tokens(self, name: str | None = None) -> list[dict]:
        return [{k: v for k, v in t.items() if k != "hash"} for t in self._db()["tokens"]
                if name is None or t["user"].lower() == name.lower()]

    def revoke_token(self, name: str | None, token_id: str) -> None:
        with self.lock:
            db = self._db()
            db["tokens"] = [t for t in db["tokens"]
                            if not (t["id"] == token_id and (name is None or t["user"].lower() == name.lower()))]
            self._write(self.users_file, db)

    def _revoke_tokens(self, name: str) -> None:
        with self.lock:
            db = self._db()
            db["tokens"] = [t for t in db["tokens"] if t["user"].lower() != name.lower()]
            self._write(self.users_file, db)


def check_strength(password: str) -> None:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise AuthError("weak_password", f"use at least {MIN_PASSWORD} characters")
    if len(password) > 256:
        raise AuthError("weak_password", "that password is too long")
