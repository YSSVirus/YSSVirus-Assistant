"""Phone notifications when an answer finishes (Settings -> Phone notifications).

Uses ntfy (https://ntfy.sh): the person installs the free ntfy app on their phone and subscribes to a
private, random channel name ("topic") that this module makes. When the web app reports a finished
answer, the gateway posts a short note to that topic. Nothing from the answer itself is sent: only
"Answer ready", how long it took and (if the person leaves it on) the chat's title.

Settings are kept per person in data/notify.json. The topic is the only secret: whoever knows it can
read the notes, so it is long and random, and can be replaced with one click.
"""
from __future__ import annotations

import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_SERVER = "https://ntfy.sh"
WHEN = ("away", "long", "always")  # away = long AND the app not on screen
DEFAULTS = {"on": False, "topic": "", "server": DEFAULT_SERVER, "when": "away", "min_seconds": 30,
            "title": True, "errors": True}


def took_text(seconds: float) -> str:
    """How long an answer took: "42 s", "3 min 5 s", "1 h 12 min"."""
    s = int(max(0, seconds))
    if s >= 3600:
        return f"{s // 3600} h {(s % 3600) // 60} min"
    return f"{s // 60} min {s % 60} s" if s >= 60 else f"{s} s"


def new_topic() -> str:
    return "yss-" + secrets.token_urlsafe(18).replace("_", "x").replace("-", "y").lower()


def clean_server(s: str) -> str:
    s = (s or "").strip().rstrip("/")
    if not s:
        return DEFAULT_SERVER
    p = urllib.parse.urlparse(s)
    if p.scheme not in ("http", "https") or not p.netloc or p.query or p.fragment:
        raise ValueError("the ntfy server must be an http(s) address, like https://ntfy.sh")
    return s


class Notifier:
    def __init__(self, data_dir: Path, sender=None):
        self.path = Path(data_dir) / "notify.json"
        self.lock = threading.Lock()
        self.sender = sender or self._post  # tests swap this out
        self.last: dict[str, float] = {}     # person -> last send time (flood guard)

    # ------------------------------------------------------------------ settings
    def _all(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def get(self, user: str) -> dict:
        with self.lock:
            cur = self._all().get(user) or {}
        out = {**DEFAULTS, **{k: v for k, v in cur.items() if k in DEFAULTS}}
        return out

    def view(self, user: str) -> dict:
        s = self.get(user)
        sub = f"{s['server']}/{s['topic']}" if s["topic"] else ""
        return {**s, "subscribe_url": sub, "app_link": "https://ntfy.sh/app"}

    def update(self, user: str, data: dict) -> dict:
        with self.lock:
            every = self._all()
            s = {**DEFAULTS, **{k: v for k, v in (every.get(user) or {}).items() if k in DEFAULTS}}
            if "on" in data:
                s["on"] = data["on"] is True
            if "when" in data:
                if data["when"] not in WHEN:
                    raise ValueError("when must be one of: " + ", ".join(WHEN))
                s["when"] = data["when"]
            if "min_seconds" in data:
                s["min_seconds"] = max(0, min(3600, int(data["min_seconds"])))
            for k in ("title", "errors"):
                if k in data:
                    s[k] = data[k] is True
            if "server" in data:
                s["server"] = clean_server(str(data["server"]))
            if data.get("new_topic") is True or (s["on"] and not s["topic"]):
                s["topic"] = new_topic()
            every[user] = s
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(every, indent=2), encoding="utf-8")
            tmp.replace(self.path)
        return self.view(user)

    # ------------------------------------------------------------------ sending
    @staticmethod
    def should(s: dict, seconds: float, hidden: bool, error: bool) -> bool:
        if not (s["on"] and s["topic"]):
            return False
        if error and not s["errors"]:
            return False
        if s["when"] == "always":
            return True
        if seconds < s["min_seconds"]:
            return False
        return s["when"] == "long" or hidden

    def answer_done(self, user: str, data: dict) -> dict:
        """The web app finished an answer. Sends (in the background) when the person's settings say so."""
        s = self.get(user)
        try:
            seconds = max(0.0, float(data.get("seconds") or 0))
        except (TypeError, ValueError):
            seconds = 0.0
        hidden, error = data.get("hidden") is True, bool(data.get("error"))
        if data.get("stopped") is True or not self.should(s, seconds, hidden, error):
            return {"sent": False}
        now = time.time()
        if now - self.last.get(user, 0) < 5:  # one burst of answers = one ping
            return {"sent": False, "reason": "too_soon"}
        self.last[user] = now
        took = took_text(seconds)
        at = time.strftime("%H:%M", time.localtime(now))  # this PC's clock, so it matches the times in the chat
        chat = str(data.get("chat_title") or "").strip()[:80] if s["title"] else ""
        if error:
            title, body, tags = "Answer stopped with an error", f"At {at}, after {took}." + (f" Chat: {chat}" if chat else ""), "warning"
        else:
            title, body, tags = "Answer ready", f"Done at {at} (took {took})." + (f" Chat: {chat}" if chat else ""), "white_check_mark"
        self._send_bg(s, title, body, tags)
        return {"sent": True}

    def needs_input(self, user: str) -> dict:
        """An answer running on the AI PC waits for the person's OK (they may have walked away): ping when
        notifications are on, whatever "when" says, at most one ping per burst. Nothing from the answer itself."""
        s = self.get(user)
        if not (s["on"] and s["topic"]):
            return {"sent": False}
        now = time.time()
        if now - self.last.get(user, 0) < 5:
            return {"sent": False, "reason": "too_soon"}
        self.last[user] = now
        self._send_bg(s, "Waiting for your OK", "An answer on your PC is paused until you allow or deny an action.", "raised_hand")
        return {"sent": True}

    def test(self, user: str) -> dict:
        s = self.get(user)
        if not s["topic"]:
            raise ValueError("turn phone notifications on first")
        ok, err = self.sender(s, "YSSVirus Assistant", "Test: phone notifications work.", "bell")
        return {"sent": ok, "error": err}

    def _send_bg(self, s, title, body, tags):
        threading.Thread(target=self.sender, args=(s, title, body, tags), daemon=True).start()

    @staticmethod
    def _post(s: dict, title: str, body: str, tags: str) -> tuple[bool, str]:
        url = f"{s['server']}/{urllib.parse.quote(s['topic'])}"
        req = urllib.request.Request(url, data=body.encode("utf-8"), method="POST",
                                     headers={"Title": title, "Tags": tags, "User-Agent": "YSSVirus-Assistant"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return 200 <= r.status < 300, ""
        except (urllib.error.URLError, OSError, ValueError) as e:
            return False, str(getattr(e, "reason", e))[:200]
