"""Runs INSIDE the live browser's container (livebrowser.py sends this file in). It drives Chromium with Playwright.

It reads one JSON command per line on stdin and answers with one line "YSS:{json}" on stdout; when stdin closes (the
assistant stopped or crashed) it ends, and the container goes with it. Playwright is imported only in main(), so the
rules here can be tested without a browser (tests/test_livebrowser.py).

The rules it enforces, whatever the model asks for:
  - Gate: on public pages, requests that send data while the AI is in control are held until the person allowed them.
    Once the AI has typed something, everything is held and the filter is shut too. An OK lets out the requests that were
    shown and nothing else; what was typed stays held for every site it wasn't allowed to go to.
  - Going away from a page with typed text nobody allowed out throws that whole browser profile away (cookies, storage).
  - An allowed request is sent without following redirects by itself: to another site it needs a new OK, and data is
    never passed on to one.
  - The app being tried out has a profile of its own. Its page reaches only sites the person allowed (the filter checks),
    and public pages never open in it.
  - No typing into password, card or one-time-code fields on public pages, no clicks or keys inside bot checks, no downloads.
  - What the person typed while in control is taken out of everything that goes back (text, addresses, pictures).
  - inspect, network and har only look. Cookies, sign-in headers, tokens and what is in fields are left out (mask), and of a
    request made while the person had control neither the data nor the answer is shown.
"""
from __future__ import annotations

import asyncio
import base64
import html
import ipaddress
import json
import os
import re
import sys
import time
from urllib.parse import parse_qsl, quote, quote_plus, unquote_plus, urljoin, urlsplit

APP = "yss-app"             # the app container's name on its own network (livebrowser.APP_HOST)
CLICK_SECS = 10             # a request this soon after a click counts as caused by it, also on the next page
FIELD_SECS = 5                # at Hand back a page gets so long to say what is in the fields the person typed in
LOOK_SECS = 8                 # how long the page may take to say what is on it
ACTION_SECS = 85              # one action in all; the other side waits 90
HOLD_SECS = 600             # held requests are dropped after this long
HOLD_MAX = 20               # requests held at once; more are refused
TEXT_MAX = 6000             # characters of page text in one look
BOXES_MAX = 700             # things the person can point at in one picture
ITEMS_MAX = 80              # numbered elements in one look
SHOT_MAX = 200_000          # bytes a picture for the model should stay under
FRAMES_MAX = 60             # more frames than this in a page can't be checked for a picture
PAGE_TEXT = 200_000         # characters read from one frame (SCAN_JS cuts there)
URL_SHOWN, BODY_SHOWN = 500, 300   # characters of a held request on the Allow card; it says when there is more
NET_MAX = 500               # requests remembered; the oldest go first
NET_BODY = 200_000          # characters kept of what one request brought or sent
HAR_MAX = 4_000_000         # characters of all of them in one HAR file
HTML_MAX = 6000             # characters of an element's HTML in one look at it
KEYS = {"Enter", "Tab", "Shift+Tab", "Escape", "Backspace", "Delete", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight",
        "Home", "End", "PageUp", "PageDown", "Space"}   # no letters: text goes through "type", which checks the field
QUIET_KINDS = ("script", "stylesheet", "image", "font", "media")
CAPTCHA_HOSTS = re.compile(r"(^|\.)(hcaptcha\.com|recaptcha\.net|challenges\.cloudflare\.com|arkoselabs\.com|funcaptcha\.com"
                           r"|captcha-delivery\.com|geo\.captcha-delivery\.com|perimeterx\.net|px-captcha\.net)$", re.I)
PAY_HOSTS = re.compile(r"(^|\.)(js\.stripe\.com|checkout\.stripe\.com|braintreegateway\.com|adyen\.com|checkout\.com"
                       r"|paypal\.com|squareup\.com|squarecdn\.com|klarna\.com|worldpay\.com)$", re.I)
SECRET_AUTO = re.compile(r"\b(cc-[a-z-]+|current-password|new-password|one-time-code)\b", re.I)
SECRET_WORDS = re.compile(r"pass(word|wort|code|phrase)|passwd|\bpwd\b|\bpin\b|card.?(number|no|num|holder)|credit.?card|kreditkarte"
                          r"|\bcc.?(num|number|exp|csc|cvc|cvv)|\bcv[cv]2?\b|card.?verif|\bexp\W{0,3}(date|month|year|mm)|\bexpires?\b|security.?code|\biban\b|account.?number|routing.?number"
                          r"|sort.?code|\bssn\b|social.?security|one.?time|\botp\b|2fa|verification.?code|expir(y|ation)|valid (thru|until)"
                          r"|\b(mm|m) ?/? ?(yy|jj|aa)(yy|jj|aa)?\b|(name|names) on (the |your )?card|cardholder"
                          # German, Dutch, Scandinavian, Finnish
                          r"|kennwort|kennzahl|geheim.?(zahl|nummer)|karten.?(nummer|nr|inhaber)|prüf.?(ziffer|nummer)|gültig bis|ablaufdatum|bestätigungs.?code|sicherheits.?code"
                          r"|wachtwoord|kaart.?(nummer|houder)|verval.?datum|beveiligings.?code|lösenord|passord|adgangskode|kort.?(nummer|nr|innehav)"
                          r"|udløb|utløp|salasana|kortin numero"
                          # French, Spanish, Portuguese, Italian, Romanian
                          r"|mot de passe|code (secret|de sécurité|de vérification)|(numéro|titulaire|nom).{0,12}carte|cryptogramme|date d.expiration"
                          r"|contraseña|\bclave\b|(número|titular|nombre).{0,14}tarjeta|caducidad|vencimiento|código de (seguridad|verificación)"
                          r"|\bsenha\b|(número|titular|nome).{0,12}cartão|validade|código de (segurança|verificação)"
                          r"|(numero|titolare|intestatario|nome).{0,12}carta|intestatario|scadenza|codice di (sicurezza|verifica)|parol[aă]"
                          # Polish, Czech, Hungarian, Turkish, Greek, Russian, Ukrainian
                          r"|hasło|numer karty|heslo|číslo karty|jelszó|kártyaszám|şifre|kart (numarası|no)|son kullanma|κωδικ[οό]ς|αριθμός κάρτας"
                          r"|парол|(номер|держател|владел).{0,6}карт|срок действия|код (подтверждения|безопасности)|термін дії"
                          # Japanese, Chinese, Korean, Arabic, Hebrew, Hindi
                          r"|パスワード|暗証番号|カード(番号|名義)|有効期限|セキュリティ ?コード|認証コード|密[码碼]|口令|卡[号號]|持卡人|有效期|[验驗][证證][码碼]|安全[码碼]"
                          r"|비밀번호|카드 ?번호|유효 ?기간|인증 ?번호|보안 ?코드|كلمة (المرور|السر)|رقم البطاقة|סיסמ|מספר כרטיס|पासवर्ड|कार्ड (नंबर|संख्या)", re.I)
# Headers with the values this browser gives them by itself. Any other header, and any other value, can carry data and is
# shown on the Allow card. (A page can't set origin, host, connection, sec-... itself; cookies and the referrer are dealt
# with on their own.)
USUAL_HEADERS = re.compile("|".join((
    r"(origin|host|connection|cookie|referer|sec-[a-z0-9-]+): .*",
    r"accept: (\*/\*|application/json(, text/plain, \*/\*|, text/javascript, \*/\*; q=0\.01)?|text/event-stream|text/css,\*/\*;q=0\.1"
    r"|text/html,application/xhtml\+xml,application/xml;q=0\.9,(image/jxl,)?(image/avif,)?image/webp,(image/apng,)?\*/\*;q=0\.8"
    r"(,application/signed-exchange;v=b3;q=0\.[79])?|image/avif,image/webp,image/apng,image/svg\+xml,image/\*,\*/\*;q=0\.8)",
    r"accept-language: en-US(,en;q=0\.9)?", r"accept-encoding: gzip, deflate(, br)?(, zstd)?", r"content-length: \d{1,10}",
    r"content-type: (application/json|application/x-www-form-urlencoded|text/plain)(; ?charset=utf-8)?",
    r"user-agent: Mozilla/5\.0 \(X11; Linux (x86_64|aarch64)\) AppleWebKit/537\.36 \(KHTML, like Gecko\) (Headless)?Chrome/\d{2,3}(\.0){3} Safari/537\.36",
    r"(cache-control|pragma): (no-cache|no-store|max-age=0)", r"upgrade-insecure-requests: 1", r"dnt: 1", r"priority: u=[0-7](, ?i)?", r"range: bytes=0-")), re.I)


# What Playwright says when an element's page went away, as after a sign-in: then there is nothing left to read.
GONE = re.compile(r"context was destroyed|cannot find context|(been|target|page|context) closed|disposed|detached|not attached|because of a navigation|crashed", re.I)
VALUE_JS = """(e) => { try { const v = e.isContentEditable ? e.innerText : e.value;
  return v == null ? '' : typeof v === 'string' || typeof v === 'number' ? String(v) : null; } catch (x) { return null; } }"""
NO_PICTURE = "no picture: something the person typed may be in it and couldn't be hidden. Work from \"look\" instead"


# How Chromium is started. The features are Playwright 1.66's own list (another one takes its place) plus LocalNetworkAccessChecks: a page
# that app_page() hands over counts as "from outside" for it, so the app couldn't reach its own server. Public pages are kept from the
# app and the home network by on_route, the profiles' proxies and the filter.
ARGS = ["--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp", "--disable-dev-shm-usage",
        "--no-first-run", "--no-pings", "--disable-background-networking",
        "--disable-features=LocalNetworkAccessChecks,AvoidUnnecessaryBeforeUnloadCheckSync,DestroyProfileOnBrowserClose,HttpsUpgrades,"
        "HttpsFirstBalancedModeAutoEnable,LensOverlay,MediaRouter,PaintHolding,SuppressFullscreenFromUnfocusedView,ThirdPartyStoragePartitioning,"
        "AvoidCorsURLLoaderRestartOnRedirect,TcpPortRandomizationWin,OptimizationHints,NetworkTimeServiceQuerying,AimEnabled,PreconnectToSearch,"
        "msForceBrowserSignIn,msEdgeUpdateLaunchServicesPreferredVersion"]


LAST_SECS = 0.2   # for the last requests of a page that is left to come in


class Refused(Exception):
    """An action the rules don't allow: the message goes back to the model."""


# ---------------------------------------------------------------------------- pure rules

def is_secret_field(d: dict) -> bool:
    """A password, card or code field? `d` is what FIELD_JS read from the element."""
    if str(d.get("type") or "").lower() == "password" or d.get("dots"):
        return True
    if SECRET_AUTO.search(str(d.get("autocomplete") or "")):
        return True
    if PAY_HOSTS.search(str(d.get("frame") or "")):
        return True
    words = " ".join(str(d.get(k) or "") for k in ("name", "id", "label", "placeholder"))
    return bool(SECRET_WORDS.search(re.sub(r"[_\-]+", " ", re.sub(r"([a-z])([A-Z])", r"\1 \2", words))))


def is_card_number(text: str) -> bool:
    """A number with the check digit of a payment card, whatever the field is called."""
    for m in re.finditer(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)", str(text or "")):
        d = [int(c) for c in m[0] if c.isdigit()][::-1]
        if len(set(d)) > 1 and (sum(d[0::2]) + sum(sum(divmod(2 * x, 10)) for x in d[1::2])) % 10 == 0:
            return True
    return False


def host_of(url: str) -> str:
    """The site's name; "" for one with anything odd in it: names are passed on in lists, and a comma would make two."""
    try:
        host = (urlsplit(url or "").hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    return host if re.fullmatch(r"[a-z0-9_.-]+|[0-9a-f:.]+", host) else ""


def web_host(url: str) -> str:
    """The site of a web page; "" for the browser's own pages (blank, its error page)."""
    return host_of(url) if (url or "").lower().startswith(("http://", "https://")) else ""


def is_captcha(url: str) -> bool:
    u = urlsplit(url or "")
    host = u.hostname or ""
    return bool(CAPTCHA_HOSTS.search(host)) or (host.endswith(("google.com", "gstatic.com")) and "/recaptcha/" in u.path)


def public_literal(host: str) -> bool:
    """False for an address written as a number that isn't on the public internet (names are the filter's job)."""
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return True


def _flat(s: str) -> str:
    return re.sub(r"\s+", "", s or "").lower()


def fields_of(url: str, body: str = "") -> list[tuple[str, str]]:
    """(name, value) of everything a request says in so many words: its address, form fields, JSON."""
    u = urlsplit(url or "")
    out = [("", x) for x in unquote_plus(u.path).split("/")] + parse_qsl(u.query, True)
    if body:
        out.append(("", body))
        try:
            todo = [("", json.loads(body))]
            while todo:
                k, v = todo.pop()
                if isinstance(v, (dict, list)):
                    todo += v.items() if isinstance(v, dict) else [(k, x) for x in v]
                else:
                    out.append((k, str(v)))
        except (ValueError, RecursionError):
            out += parse_qsl(body, True)
            out += re.findall(r'(?i)\bname="([^"\r\n]*)"\r?\n\r?\n([^\r\n]*)\r?\n--', body)
    return [(_flat(k), _flat(v)) for k, v in out]


class Gate:
    """Which requests of a page may go out. where = "app" (the person's own work) or "web" (public pages)."""

    def __init__(self, now=time.monotonic):
        self.now = now
        self.person = False      # the person has control: nothing is held, but for what the AI had typed...
        self.acted = False       # ...until they click or press Enter themselves
        self.taken = False       # the person had control before: pages may be signed in, so sending is always held
        self.typed: dict[str, set[str]] = {}   # what the AI typed on public pages -> sites the person let it go to
        self.words: dict[str, str] = {}        # the same text as it was typed, for the Allow card
        self.names: dict[str, set[str]] = {}   # ...and the names of the fields it was typed in
        self.dirty = False       # ...and it is still in the open page
        self.sites: set[str] = set()   # public sites the app's own page may reach
        self.clicked = False     # the AI clicked something in this document
        self.last_click = -1e9
        self.form_until = -1e9   # a form is probably being sent right now

    def click(self, form: bool = False) -> None:
        self.clicked, self.last_click = True, self.now()
        if form:
            self.form_until = self.now() + CLICK_SECS

    def type(self, text: str, names=()) -> None:
        self.click()
        t = _flat(text)
        if t:
            self.dirty = True
            self.typed.setdefault(t, set()).clear()   # typed again: an earlier OK was for the earlier time
            self.words[t] = text
            self.names.setdefault(t, set()).update(_flat(n) for n in names if _flat(n))

    def forget(self) -> None:
        for d in (self.typed, self.words, self.names):
            d.clear()

    def touched(self) -> bool:
        """Did the AI or the person do anything in the page that is open? Then what it sends asks first, also while it is being left."""
        return bool(self.typed or self.taken or self.clicked or self.now() - self.last_click < CLICK_SECS)

    def opened(self) -> None:
        """The AI goes to another address by itself: the old page is gone."""
        self.dirty = self.clicked = False
        self.last_click = self.form_until = -1e9

    def new_document(self, led: bool = False) -> None:
        """`led`: the person's own click or Enter brought it, in the page they clicked."""
        self.clicked = False
        if self.person and self.acted and led:
            self.dirty = False

    def approve(self, url: str, body: str = "") -> None:
        """The person allowed this one request. Typed text that is plainly in it may be at that site from now on; anything
        else that was typed stays held."""
        said = fields_of(url, body)
        plain = {t for t in self.typed if self._plain(t, said)}
        for t, sites in self.typed.items():
            if t in plain or any(t in p for p in plain):   # a part of what they saw tells nothing new
                sites.add(host_of(url))

    def _plain(self, t: str, said: list) -> bool:
        """Is this text really in the request? Something short turns up in any address by accident, so it only counts as a
        whole value, and one or two letters only in the field they were typed in."""
        if len(t) >= 6:
            return any(t in v for _, v in said)
        return any(v == t and (len(t) >= 3 or k in self.names.get(t, ())) for k, v in said)

    def missing(self, url: str) -> list[str]:
        """What the AI typed and nobody allowed to go to this site, as it was typed."""
        return [self.words.get(t, t) for t, sites in self.typed.items() if host_of(url) not in sites]

    def act(self, host: str) -> None:
        """The person clicked or pressed Enter: what the AI had filled in goes along with that, to this site."""
        self.acted = True
        if self.dirty and host:
            for sites in self.typed.values():
                sites.add(host)

    def sent_by_person(self, url: str) -> None:
        """Their click sent the page on to this site."""
        self.act(host_of(url))

    def unsent(self) -> bool:
        """Typed text that nobody allowed to go anywhere."""
        return any(not sites for sites in self.typed.values())

    def cleared(self, host: str) -> bool:
        """Everything typed may be at this site."""
        return bool(self.typed) and all(host in sites for sites in self.typed.values())

    def control(self, person: bool) -> None:
        self.person, self.acted = person, False
        if person:
            self.taken = True
            self.last_click = self.form_until = -1e9

    @property
    def shut(self) -> bool:
        """Should the filter let nothing out, but to sites that may have all of it?"""
        return self.dirty and not (self.person and self.acted)

    def through(self) -> set[str]:
        """Sites the filter lets through while it is shut."""
        return set.intersection(*self.typed.values()) if self.typed else set()

    @staticmethod
    def _hay(url: str, body: str = "") -> str:
        return _flat(unquote_plus(url or "")) + "\n" + _flat(unquote_plus(body or ""))

    def carries_typed(self, url: str, body: str = "") -> bool:
        hay, host = self._hay(url, body), host_of(url)
        return any(len(t) >= 3 and host not in sites and t in hay for t, sites in self.typed.items())

    def judge(self, where: str, method: str, url: str, kind: str) -> str:
        """"go", "hold" (until the person allows it), "block", "public" (a public page in the app's own profile), or "wait"
        (the person has control, but the AI's text is in the page and they haven't clicked yet)."""
        u, host = urlsplit(url or ""), host_of(url)
        if u.scheme in ("data", "blob", "about"):
            return "go"
        if u.scheme not in ("http", "https", "ws", "wss"):
            return "block"
        if where == "app" and host == APP:
            return "go"
        if not host or "." not in host and ":" not in host or host.endswith((".localhost", ".local", ".internal", ".lan", ".home")) \
                or not public_literal(host):
            return "block"   # the filter refuses these too, on the address it really connects to
        sends = method.upper() not in ("GET", "HEAD", "OPTIONS") or kind in ("ping", "websocket")
        if where == "app":   # also while the person has control: a click there isn't an OK for what the app's code sends
            if kind == "document":
                return "public"
            return "hold" if sends or host not in self.sites or self.dirty or self.carries_typed(url) else "go"
        if self.person:
            return "wait" if not self.acted and (self.dirty and not self.cleared(host) or self.carries_typed(url)) else "go"
        if self.dirty and not self.cleared(host) or self.carries_typed(url):
            return "hold"
        if kind == "document" and self.now() < self.form_until:
            return "hold"
        if sends and (self.taken or self.typed or self.clicked or self.now() - self.last_click < CLICK_SECS):
            return "hold"
        return "go"


class Secrets:
    """What the person typed while in control. It stays here and is taken out of everything that goes back."""

    def __init__(self):
        self.words: set[str] = set()
        self.run = ""

    def text(self, t: str) -> None:
        self.run += t
        while len(self.run) > 4000:   # long typing is remembered in pieces, never forgotten
            self.add(self.run[:2000])
            self.run = self.run[2000:]

    def key(self, k: str) -> None:
        if k == "Backspace":
            self.flush(keep=True)
            self.run = self.run[:-1]
        elif k in ("Enter", "Tab", "Shift+Tab", "Escape"):
            self.flush()

    def flush(self, keep: bool = False) -> None:
        self.add(self.run)
        if not keep:
            self.run = ""

    def add(self, s: str) -> None:
        s = (s or "").strip()
        for i in range(0, len(s), 4000):
            if len(s[i:i + 4000].strip()) >= 3:
                self.words.add(s[i:i + 4000].strip())

    def _forms(self) -> list[str]:
        out = set()
        for w in self.words | ({self.run.strip()} if len(self.run.strip()) >= 3 else set()):
            # a page may show only the start of something long, so its pieces count too
            for p in [w] + ([w[i:i + 24].strip() for i in range(0, len(w) - 11, 24)] if len(w) > 48 else []):
                out |= {p, quote(p), quote(p, safe=""), quote_plus(p), json.dumps(p)[1:-1], re.sub(r"\s+", " ", p)}
        return sorted((f for f in out if len(f) >= 3), key=len, reverse=True)

    def nodes(self, texts: list[str]) -> list[int]:
        """Which of these pieces of a page hold something typed, also when it is spread over several of them."""
        flat, owner = [], []
        for i, t in enumerate(texts):
            f = _flat(t)
            flat.append(f)
            owner += [i] * len(f)
        hay, hit = "".join(flat), set()
        for f in {_flat(f) for f in self._forms()}:
            at = hay.find(f) if len(f) >= 3 else -1
            while at >= 0:
                hit.update(owner[at:at + len(f)])
                at = hay.find(f, at + 1)
        return sorted(hit)

    def scrub(self, s):
        if isinstance(s, str):
            for f in self._forms():
                s = re.sub(re.escape(f), "[typed by the person]", s, flags=re.I)
            return s
        if isinstance(s, list):
            return [self.scrub(x) for x in s]
        if isinstance(s, dict):
            return {k: self.scrub(v) for k, v in s.items()}
        return s


def clean(s, n: int = 120) -> str:
    s = re.sub(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]+", " ", str(s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[:n - 1] + "…"


SECRET_KEY = r"[\w.\-]*(?:token|secret|passw(?:or)?d|api[_\-]?key|session(?!storage)|authorization|csrf|xsrf|signature|credential|cookie)[\w.\-]*"
_KEY = SECRET_KEY.replace("*", "{0,100}")   # in a search: a page of odd text can't make it slow
_MASKS = [(re.compile(p, re.I), to) for p, to in (
    (r'("' + _KEY + r'"\s*:\s*)"(?:[^"\\]|\\.)*"', r'\1"(hidden)"'),                       # JSON
    (r'(\\"' + _KEY + r'\\"\s*:\s*)\\"[^"\\]*\\"', r'\1\\"(hidden)\\"'),                   # JSON inside a string
    (r"((?:^|[?&;#])" + _KEY + r"=)[^&\s\"'<>#;]+", r"\1(hidden)"),                          # an address or a form
    (r'(name="' + _KEY + r'"\r?\n(?:[^\r\n]+\r?\n)*\r?\n)[^\r\n]*', r"\1(hidden)"),          # a form sent in parts
    (r"(?<![\w.\-])(" + _KEY + r"""["']?\s*[:=]\s*)(["'`])(?:\\.|(?!\2)[^\\\r\n])+\2""", r"\1\2(hidden)\2"),  # a script or an attribute
    (r"\b(bearer|basic)\s+[\w.~+/=\-]{8,}", r"\1 (hidden)"),
    (r"\beyJ[\w\-]{8,}\.[\w\-]{8,}\.[\w\-]*", "(hidden token)"))]


def secret_name(name) -> bool:
    """Is this the name of a header, field or value that signs somebody in?"""
    name = str(name or "")
    return not name.lower().startswith("access-control-") and bool(re.fullmatch(SECRET_KEY, name, re.I))


def mask(s: str) -> str:
    """Text without the tokens, passwords and keys in it, whoever they belong to."""
    for p, to in _MASKS:
        s = p.sub(to, s)
    return s


# a tag that never ends counts to the end of the text: every start matches, so nothing is ever read twice
_TAG = re.compile(r"<([a-z][\w\-]*)\b(?:[^>\"']|\"[^\"]*(?:\"|$)|'[^']*(?:'|$))*(?:>|$)", re.I)
_VALUE = r"""\s*=\s*)(?:"[^"]*"|'[^']*'|[^\s"'>]+)"""   # an attribute's value; a page's own file has all three ways of writing it


def plain_html(s: str) -> str:
    """HTML without what is in its fields and without tokens."""
    def tag(m):
        t, name = m[0], m[1].lower()
        if name == "input" or name == "meta" and re.search(r"""\s(?:name|property|http-equiv)\s*=\s*["']?""" + _KEY + r"""["'\s/>]""", t, re.I):
            t = re.sub(r"(\s(?:value|content)" + _VALUE, r'\1"(not shown)"', t, flags=re.I)
        return re.sub(r"(\s" + _KEY + _VALUE, r'\1"(hidden)"', t, flags=re.I)
    s = _TAG.sub(tag, s)
    return mask(re.sub(r"(<textarea\b[^>]{0,2000}>).*?(</textarea>|$)", r"\1(not shown)\2", s, flags=re.I | re.S))


def timings(t: dict) -> tuple[dict, float]:
    """Playwright's times of a request (milliseconds from its start, -1 = unknown) as the parts a HAR file has, and the whole."""
    def at(k):
        v = t.get(k)
        return float(v) if isinstance(v, (int, float)) and v >= 0 else -1

    def part(a, b):
        return round(max(0.0, at(b) - at(a)), 2) if at(a) >= 0 and at(b) >= 0 else -1
    first = [at(k) for k in ("domainLookupStart", "connectStart", "requestStart") if at(k) >= 0]
    out = {"blocked": round(first[0], 2) if first else -1, "dns": part("domainLookupStart", "domainLookupEnd"),
           "connect": part("connectStart", "connectEnd"), "ssl": part("secureConnectionStart", "connectEnd"), "send": 0,
           "wait": part("requestStart", "responseStart"), "receive": part("responseStart", "responseEnd")}
    return out, round(max(at("responseEnd"), at("responseStart"), 0), 2)


def item_line(n: int, d: dict) -> str:
    """One numbered line of a look: 3 button "Save" / 4 field "Email" = "a@b" / 5 link "Home" -> /home"""
    out = f"[{n}] {d.get('role') or d.get('tag')} \"{clean(d.get('label'), 100)}\""
    if d.get("hidden_value"):
        out += f" = ({d['hidden_value']})"
    elif d.get("value"):
        out += f" = \"{clean(d['value'], 100)}\""
    if d.get("href"):
        out += f" -> {clean(d['href'], 120)}"
    for k in ("checked", "disabled", "offscreen"):
        if d.get(k):
            out += f" ({k if k != 'offscreen' else 'scroll to see it'})"
    return out


# ---------------------------------------------------------------------------- what is read from a page

# Everything a person could use, in the order it is on the page, plus the visible text.
SCAN_JS = r"""(max) => {
  const sel = 'a[href],button,input:not([type=hidden]),textarea,select,summary,[role=button],[role=link],[role=tab],[role=menuitem],'
    + '[role=checkbox],[role=radio],[role=switch],[role=option],[role=combobox],[role=textbox],[contenteditable=""],[contenteditable=true],[onclick],[tabindex]:not([tabindex="-1"])';
  const all = [];
  const walk = (root) => { for (const e of root.querySelectorAll('*')) { if (e.matches(sel)) all.push(e); if (e.shadowRoot) walk(e.shadowRoot); } };
  walk(document);
  const els = [], items = [];
  for (const e of all) {
    if (els.length >= max) break;
    const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    if (r.width < 2 || r.height < 2 || s.visibility === 'hidden' || s.display === 'none') continue;
    const tag = e.tagName.toLowerCase(), type = (e.type || '').toLowerCase();
    const lab = e.labels && e.labels.length ? [...e.labels].map((l) => l.innerText).join(' ') : '';
    const btn = tag === 'input' && ['button', 'submit', 'reset', 'image'].includes(type);
    const field = (tag === 'input' && !btn) || tag === 'textarea' || tag === 'select' || e.isContentEditable;
    const box = type === 'checkbox' || type === 'radio';
    items.push({ tag, type, role: e.getAttribute('role') || (tag === 'a' ? 'link' : btn || tag === 'button' ? 'button' : box ? type : tag === 'select' ? 'choice' : field ? 'field' : tag),
      label: e.getAttribute('aria-label') || lab || (btn ? e.value || e.alt : '') || (field ? e.placeholder || e.name || e.id : '') || (field ? '' : e.innerText) || e.title || (e.querySelector && e.querySelector('img[alt]') || {}).alt || '',
      value: field && !box ? (tag === 'select' ? (e.selectedOptions[0] || {}).text || '' : e.isContentEditable ? e.innerText : e.value) : '',
      field, name: e.name || '', id: e.id || '', placeholder: e.placeholder || '', autocomplete: e.autocomplete || '',
      dots: !!s.webkitTextSecurity && s.webkitTextSecurity !== 'none', checked: !!e.checked, disabled: !!e.disabled,
      href: tag === 'a' ? e.getAttribute('href') : '', offscreen: r.bottom < 0 || r.top > innerHeight });
    els.push(e);
  }
  return { els, items, text: document.body ? document.body.innerText.slice(0, 200000) : '', more: all.length > els.length && els.length >= max };
}"""

# Parts of the person's own app that are on the page but not to be seen, outermost ones only, those that look like they should be shown
# first. (A game's HUD had the classes "hidden show" and .hidden{display:none !important}: nothing on the page said so.)
HIDDEN_JS = r"""(max) => {
  const skip = new Set(['script', 'style', 'template', 'noscript', 'link', 'meta', 'title', 'head', 'br', 'option', 'source', 'track', 'param', 'datalist', 'defs', 'symbol']);
  const shown = /^(?:is-|js-)?(?:show|shown|visible|active|open|opened|displayed)$/i;
  const name = (e) => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + [...e.classList].slice(0, 4).map((c) => '.' + c).join('');
  const how = (e) => { const s = getComputedStyle(e); return s.display === 'none' ? 'display' : s.visibility === 'hidden' ? 'visibility' : Number(s.opacity) === 0 ? 'opacity' : ''; };
  const rule = (e, prop) => {
    let hit = '';
    const walk = (list) => { for (const x of list || []) { try {
      if (x.selectorText !== undefined) { const v = x.style.getPropertyValue(prop); if (v && ['none', 'hidden', '0'].includes(v) && e.matches(x.selectorText)
        && (!hit.includes('!important') || x.style.getPropertyPriority(prop))) hit = x.selectorText + ' { ' + prop + ': ' + v + (x.style.getPropertyPriority(prop) ? ' !important' : '') + ' }'; }
      else if (x.media ? matchMedia(x.media.mediaText).matches : x.cssRules) walk(x.cssRules);
    } catch (err) { /* a rule this browser can't match */ } } };
    if (['none', 'hidden', '0'].includes(e.style.getPropertyValue(prop))) return 'its own style="' + prop + ': ' + e.style.getPropertyValue(prop) + '"';
    if (prop === 'display' && e.hasAttribute('hidden')) hit = 'the hidden attribute';
    for (const s of [...document.styleSheets, ...document.adoptedStyleSheets]) { if (s.disabled) continue; try { walk(s.cssRules); } catch (err) { /* another site's sheet */ } }
    return hit || prop;
  };
  const out = [];
  let n = 0;
  const go = (e) => { for (const c of e.children) {
    if (++n > 5000) return;
    if (skip.has(c.tagName.toLowerCase())) continue;
    const prop = how(c);
    if (!prop) { go(c); continue; }
    const text = (c.textContent || '').replace(/\s+/g, ' ').trim();
    if (!c.id && !text && !c.classList.length) continue;
    const want = [...c.classList].find((k) => shown.test(k)) || '';
    out.push({ name: name(c), text: text.slice(0, 60), want, why: rule(c, prop).slice(0, 160) });
  } };
  if (document.body) go(document.body);
  out.sort((a, b) => !!b.want - !!a.want);
  return { parts: out.slice(0, max), more: Math.max(0, out.length - max) };
}"""
HIDDEN_MAX = 8

# One element, read again right before it is used (a page can change a field after it was listed).
FIELD_JS = r"""(e) => {
  const s = getComputedStyle(e), tag = e.tagName.toLowerCase(), type = (e.type || '').toLowerCase();
  const form = e.form || e.closest && e.closest('form');
  return { tag, type, name: e.name || '', id: e.id || '', placeholder: e.placeholder || '', autocomplete: e.autocomplete || '',
    label: (e.getAttribute('aria-label') || '') + ' ' + (e.labels ? [...e.labels].map((l) => l.innerText).join(' ') : ''),
    dots: !!s.webkitTextSecurity && s.webkitTextSecurity !== 'none', editable: tag === 'textarea' || tag === 'select' || e.isContentEditable
      || (tag === 'input' && !['button', 'submit', 'reset', 'image', 'checkbox', 'radio', 'file', 'range', 'color'].includes(type)),
    sends: !!form && ((tag === 'button' && type !== 'button' && type !== 'reset') || (tag === 'input' && ['submit', 'image'].includes(type))),
    in_form: !!form, frame: location.hostname, url: location.href }; }"""

# One element as a browser's own "Inspect" shows it. What is typed in a field is never read here.
INSPECT_JS = r"""(e, max) => {
  const s = getComputedStyle(e), r = e.getBoundingClientRect(), n = (k) => parseFloat(s[k]) || 0, tag = e.tagName.toLowerCase();
  const name = (x) => x.tagName.toLowerCase() + (x.id ? '#' + x.id : '') + [...x.classList].slice(0, 3).map((c) => '.' + c).join('');
  const up = []; for (let p = e; p && p.tagName && up.length < 12; p = p.parentElement || (p.getRootNode().host || null)) up.unshift(name(p));
  const four = (a, b) => ['Top', 'Right', 'Bottom', 'Left'].map((k) => n(a + k + b)).join(' ');
  const keys = ['display', 'position', 'top', 'right', 'bottom', 'left', 'zIndex', 'float', 'boxSizing', 'overflow', 'color', 'backgroundColor', 'backgroundImage',
    'opacity', 'visibility', 'fontFamily', 'fontSize', 'fontWeight', 'lineHeight', 'textAlign', 'whiteSpace', 'borderRadius', 'boxShadow', 'transform', 'transition',
    'animationName', 'cursor', 'pointerEvents', 'flexDirection', 'flexWrap', 'flexGrow', 'flexShrink', 'flexBasis', 'justifyContent', 'alignItems', 'gap',
    'gridTemplateColumns', 'gridTemplateRows', 'minWidth', 'maxWidth', 'minHeight', 'maxHeight'];
  const dull = new Set(['none', 'normal', 'auto', 'static', 'visible', '0px', 'start', 'row', 'nowrap', '0', '1', 'rgba(0, 0, 0, 0)', 'content-box']);
  const style = keys.filter((k) => s[k] && (k === 'display' || k === 'position' || !dull.has(s[k]))).map((k) => [k.replace(/[A-Z]/g, (c) => '-' + c.toLowerCase()), s[k].slice(0, 5000)]);
  const rules = []; let closed = 0;
  const walk = (list, inside) => { for (const x of list || []) {
    if (rules.length >= 40) return;
    try {
      if (x.selectorText !== undefined) { if (e.matches(x.selectorText)) rules.push((inside ? inside + ' ' : '') + x.cssText.slice(0, 20000)); if (x.cssRules && x.cssRules.length) walk(x.cssRules, inside); }
      else if (x.styleSheet) { if (!x.media || matchMedia(x.media.mediaText).matches) walk(x.styleSheet.cssRules, inside); }
      else if (x.media ? matchMedia(x.media.mediaText).matches : x.cssRules) walk(x.cssRules, x.media ? '@media ' + x.media.mediaText : inside);
    } catch (err) { /* a rule this browser can't match */ }
  } };
  const root = e.getRootNode();
  for (const sheet of [...document.styleSheets, ...(root !== document && root.styleSheets ? root.styleSheets : []), ...(root.adoptedStyleSheets || [])]) {
    if (sheet.disabled) continue;
    let list = null; try { list = sheet.cssRules; } catch (err) { closed++; }
    walk(list, '');
  }
  const why = [];
  if (s.display === 'none') why.push('display is none');
  if (s.visibility === 'hidden') why.push('visibility is hidden');
  if (Number(s.opacity) === 0) why.push('opacity is 0');
  if (!r.width || !r.height) why.push('it has no size');
  for (let p = e.parentElement; p; p = p.parentElement) if (getComputedStyle(p).display === 'none') { why.push(name(p) + ' around it is display none'); break; }
  const x = r.left + r.width / 2, y = r.top + r.height / 2;
  let cover = '';
  if (x < 0 || y < 0 || x > innerWidth || y > innerHeight) why.push('its middle is outside the window (scroll to it)');
  else if (!why.length) { const at = (root.elementFromPoint ? root : document).elementFromPoint(x, y); if (at && at !== e && !e.contains(at) && !at.contains(e)) cover = name(at); }
  return { tag, path: up.join(' > '), attrs: [...e.attributes].slice(0, 60).map((a) => [a.name, a.value.slice(0, 20000)]), html: e.outerHTML.slice(0, max), length: e.outerHTML.length,
    box: { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width * 10) / 10, h: Math.round(r.height * 10) / 10, margin: four('margin', ''), border: four('border', 'Width'), padding: four('padding', ''),
      scroll: e.scrollWidth > e.clientWidth + 1 || e.scrollHeight > e.clientHeight + 1 ? e.scrollWidth + ' x ' + e.scrollHeight + ' of content in ' + e.clientWidth + ' x ' + e.clientHeight : '' },
    style, rules, closed, why, cover, children: [...e.children].slice(0, 20).map(name), more: Math.max(0, e.children.length - 20), shadow: !!e.shadowRoot };
}"""

# What the person can point at (Select, Circle): everything visible in the window, with where it is. What is inside a
# button or link counts as that button or link; a field says its name, never what is in it.
BOXES_JS = r"""(max) => {
  const use = 'a[href],button,input,textarea,select,summary,label,[role=button],[role=link],[role=tab],[role=menuitem],[contenteditable=""],[contenteditable=true]';
  const out = [], W = innerWidth, H = innerHeight;
  const walk = (root) => { for (const e of root.children || []) {
    if (out.length >= max) return;
    const tag = e.tagName.toLowerCase();
    if (['script', 'style', 'noscript', 'template', 'head', 'option'].includes(tag)) continue;
    const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    if (s.display === 'none') continue;
    const x = Math.max(0, r.left), y = Math.max(0, r.top), x2 = Math.min(W, r.right), y2 = Math.min(H, r.bottom);
    const used = e.matches(use);
    if (tag !== 'html' && tag !== 'body' && x2 - x >= 6 && y2 - y >= 6 && s.visibility !== 'hidden' && s.opacity !== '0') {
      const at = (e.getRootNode().elementFromPoint ? e.getRootNode() : document).elementFromPoint((x + x2) / 2, (y + y2) / 2);
      if (!at || at === e || e.contains(at) || at.contains(e) || e.shadowRoot) {
        const type = (e.type || '').toLowerCase(), btn = tag === 'input' && ['button', 'submit', 'reset', 'image'].includes(type);
        const field = (tag === 'input' && !btn) || tag === 'textarea' || tag === 'select' || e.isContentEditable;
        const big = (x2 - x) * (y2 - y) > W * H * 0.6;
        const words = e.getAttribute('aria-label') || (field ? (e.labels && e.labels.length ? [...e.labels].map((l) => l.innerText).join(' ') : e.placeholder || e.name || '')
          : btn ? e.value || e.alt : e.alt || (big ? '' : e.innerText)) || e.title || '';
        out.push({ role: e.getAttribute('role') || (tag === 'a' ? 'link' : btn ? 'button' : tag === 'img' || tag === 'svg' ? 'picture' : field ? 'field' : /^h[1-6]$/.test(tag) ? 'heading' : tag),
          label: String(words).slice(0, 400), sel: tag + (e.id ? '#' + e.id : '') + [...e.classList].slice(0, 3).map((c) => '.' + c).join(''),
          x: Math.round(x), y: Math.round(y), w: Math.round(x2 - x), h: Math.round(y2 - y) });
      }
    }
    if (!used && tag !== 'svg') { if (e.shadowRoot) walk(e.shadowRoot); walk(e); }
  } };
  walk(document);
  return out;
}"""

# What can be read in a picture: text and field values, also in shadow DOM, only what is visible. The driver picks the
# ones with something the person typed, by number, and hides those. `odd`: something here can show text that can't be read.
NODES_JS = r"""() => { const nodes = [], texts = [];
  let odd = '';
  const seen = (e) => { const s = getComputedStyle(e); return s.visibility !== 'hidden' && s.display !== 'none'; };
  const put = (e, t) => { if (!t || !t.trim() || !seen(e)) return; if (nodes.length >= 20000) { odd = 'too much text'; return; } nodes.push(e); texts.push(t); };
  const big = (n) => { const r = n.getBoundingClientRect(); return r.width > 20 && r.height > 8 && seen(n); };
  const drawn = (c) => ['backgroundImage', 'borderImageSource', 'maskImage', 'listStyleImage', 'content'].some((k) => /url\(|image-set\(|paint\(|element\(/.test(c[k] || ''));
  const walk = (root) => {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
    while (w.nextNode()) {
      const n = w.currentNode;
      if (n.nodeType === 3) { const p = n.parentElement || (root.host || null); if (p && !['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE'].includes(p.tagName)) put(p, n.data); continue; }
      const tag = n.tagName.toUpperCase();
      if (tag === 'INPUT' || tag === 'TEXTAREA') { if (n.type !== 'password' && n.type !== 'hidden') put(n, '\u0000' + n.value + '\u0000' + (n.value ? '' : n.placeholder || '')); }
      else if (tag === 'SELECT') put(n, '\u0000' + [...n.selectedOptions].map((o) => o.text).join(' ') + '\u0000');
      else if (['CANVAS', 'OBJECT', 'EMBED', 'VIDEO'].includes(tag) && big(n)) odd = odd || 'a drawing (' + tag.toLowerCase() + ')';
      // the page (or its site) can write typed text into any picture, and nothing here can read it there
      if ((['IMG', 'IMAGE'].includes(tag) || tag === 'INPUT' && n.type === 'image' || drawn(getComputedStyle(n))) && big(n)) odd = odd || 'a picture in it';
      for (const k of ['::before', '::after']) { const s = getComputedStyle(n, k), c = s.content; if (c && c !== 'none' && drawn(s) && seen(n)) odd = odd || 'a picture in it'; if (c && c !== 'none' && c !== 'normal' && c.length > 4) put(n, '\u0000' + c + '\u0000'); }
      if (n.shadowRoot) walk(n.shadowRoot);
    }
  };
  walk(document.documentElement || document);
  return { nodes, texts, odd }; }"""
HIDE_JS = r"""(h, list) => { h.old = list.map((i) => h.nodes[i]).filter(Boolean).map((e) => [e, e.getAttribute('style')]);
  for (const [e] of h.old) e.style.setProperty('visibility', 'hidden', 'important'); }"""
SHOW_JS = r"""(h) => { for (const [e, s] of h.old || []) s === null ? e.removeAttribute('style') : e.setAttribute('style', s); }"""

# Ways to send data that a request hook may not see (beacons while a page closes, shared workers): taken away.
INIT_JS = r"""(() => { try {
  Object.defineProperty(Navigator.prototype, 'sendBeacon', { value: () => false, configurable: false, writable: false });
  for (const k of ['SharedWorker', 'fetchLater', 'WebTransport', 'RTCPeerConnection', 'webkitRTCPeerConnection'])
    Object.defineProperty(window, k, { value: undefined, configurable: false, writable: false });
  const f = window.fetch, R = window.Request;
  Object.defineProperty(window, 'fetch', { configurable: false, writable: false, value: function (a, b) {
    return f.call(window, a instanceof R ? new R(a, { keepalive: false }) : a, b && b.keepalive ? { ...b, keepalive: false } : b); } });
  const at = Element.prototype.attachShadow;   // closed parts of a page can't be checked for a picture: open them
  Element.prototype.attachShadow = function (o) { return at.call(this, { ...o, mode: 'open' }); };
} catch (e) { /* the filter still holds */ } })()"""
# A worker's own web sockets are seen by no hook, so public pages get no workers. (The app's page keeps them: the filter
# lets it through only to sites the person allowed. Service workers are off everywhere.)
NO_WORKERS_JS = "(() => { try { Object.defineProperty(window, 'Worker', { value: undefined, configurable: false, writable: false }); } catch (e) {} })()"


# ---------------------------------------------------------------------------- the driver

class HeldPage:
    """A held page change. The page itself stays as it was; after the OK the browser is told to go there again, and that
    request (it comes back through on_route) gets the method, data and headers the person was shown."""

    def __init__(self, d, where: str, route):
        self.d, self.where, self.request, self.route = d, where, route.request, None
        self.how = {"method": route.request.method}
        if route.request.method not in ("GET", "HEAD"):
            self.how["post_data"] = route.request.post_data_buffer
        self.url, self.ready = "", None

    def is_it(self, q) -> bool:
        return q.url.split("#")[0] == self.url

    def came(self, route) -> None:
        self.d.coming, self.route = None, route
        self.ready.set()

    async def frame(self):
        try:
            f = self.request.frame
            if not f.is_detached() and not f.page.is_closed():
                return f
        except Exception:  # noqa: BLE001  (a new window: it had no frame yet)
            pass
        p = self.d.page
        if not p or self.d.where != self.where or p.url not in ("", "about:blank"):
            p = await (await self.d.context(self.where)).new_page()
        return p.main_frame

    async def again(self, url: str = "") -> None:
        if url:   # on to another site: only the address goes there
            self.how = {"method": "GET"}
        async with self.d.returning:
            frame = await self.frame()
            self.url, self.ready, self.d.coming = (url or self.request.url).split("#")[0], asyncio.Event(), self
            going = asyncio.ensure_future(self.d.quietly(frame.goto(self.url, wait_until="commit", timeout=60000)))
            came = asyncio.ensure_future(self.ready.wait())
            await asyncio.wait({going, came}, timeout=10, return_when=asyncio.FIRST_COMPLETED)
            self.d.coming = None
            came.cancel()
            if not self.route:
                going.cancel()
                raise Refused("the page is gone")
        if url:
            self.request = self.route.request

    async def fetch(self, **k):
        if not self.route:
            await self.again()
        return await self.route.fetch(**self.how, **k)

    async def fulfill(self, response) -> None:
        await self.route.fulfill(response=response)

    async def let_go(self) -> None:
        route, self.route = self.route, None
        if route:
            await route.fulfill(status=204)

    async def abort(self, why: str = "") -> None:
        await self.let_go()


class Driver:
    version = ""   # the browser's own, as in its user-agent

    def __init__(self, hello: dict, emit, now=time.monotonic):
        self.cfg, self.emit = hello, emit
        self.gate, self.secrets = Gate(now), Secrets()
        self.contexts: dict[str, object] = {}
        self.page, self.where = None, ""
        self.size = {"width": 1280, "height": 800}
        self.lean = int(hello.get("lean") or 0)   # short of memory: 1 no videos and fonts, 2 no pictures of public pages either
        self.els: list = []               # the element behind each number of the last look
        self.held: dict[str, list] = {}   # batch id -> [(route, info)]
        self.batch, self.batches = "", 0
        self.notes: list[str] = []        # page errors, dialogs, refused downloads: told once
        self.person_els: list = []        # fields the person typed in
        self.shut = "open"                # what the filter was told last
        self.window: set[str] = set()     # sites that get through a shut filter while an allowed request is sent there
        self.typed_in: set[str] = set()   # profiles the AI typed in on a public page
        self.person_in: set[str] = set()  # profiles the person typed in
        self.fell = ""                    # why there is no page any more, when it crashed
        self.coming = None                # a page change that was allowed and is being asked for again
        self.returning = asyncio.Lock()   # one of those at a time
        self.led = (None, 0.0)            # (page, until when): the person's last click there may still lead somewhere, once
        self.arriving = None              # the page in which that is now loading
        self.telling = asyncio.Lock()     # one switch of the filter at a time, so the last one counts
        self.serial = asyncio.Lock()      # the AI's actions and the person's never overlap; pictures don't wait for them
        self.typing = None                # the person's clicks and keys that are on their way to the page
        self.trail: list[tuple[str, str]] = []   # (where, address) of the pages that were loaded
        self.click_at = None
        self.net: list[dict] = []         # what was loaded: {n, q (the request), r (its answer), error, at, where, mine}
        self.net_by: dict = {}            # request -> its entry
        self.net_n, self.net_from = 0, 0  # requests so far; how many when the page of now was opened

    # -- the filter's own switches ----------------------------------------------

    async def tell_filter(self, line: str) -> None:
        host, _, port = self.cfg["proxy"].partition(":")
        r, w = await asyncio.wait_for(asyncio.open_connection(host, int(port or 3128)), 10)
        try:
            word, _, rest = line.partition(" ")
            w.write(f"{word} {self.cfg['control']} {rest}\r\n\r\n".encode())
            await w.drain()
            got = await asyncio.wait_for(r.readline(), 10)
        finally:
            w.close()
        if b" 200 " not in got:
            raise Refused("the browser's filter didn't answer, so nothing was typed or sent")

    async def gate_filter(self) -> None:
        """Shut or open the filter to match the gate. If it can't be shut, nothing may be typed."""
        async with self.telling:
            want = ("closed " + ",".join(sorted(self.gate.through() | self.window))).strip() if self.gate.shut else "open"
            if want != self.shut:
                await self.tell_filter("YSS-GATE " + want)
                self.shut = want

    async def allow_site(self, host: str) -> None:
        """The person allowed this site for the app's own page: the filter lets it through from now on."""
        if host and host not in self.gate.sites:
            await self.tell_filter("YSS-ALLOW " + host)
            self.gate.sites.add(host)

    # -- requests ----------------------------------------------------------------

    async def on_route(self, where: str, route) -> None:
        q = route.request
        if q.resource_type == "document" and self.coming and self.coming.is_it(q):
            return self.coming.came(route)   # allowed before: deliver() sends it
        verdict = self.gate.judge(where, q.method, q.url, q.resource_type)
        if where == "app" and host_of(q.url) == APP and not self.from_app(q):
            verdict = "block"   # a public page that got in here must not reach the app
        if verdict == "go" and self.too_heavy(where, q.resource_type):
            return await route.abort("blockedbyclient")
        if verdict == "go":
            if self.gate.person and self.gate.acted and where == "web":
                if q.resource_type != "document":
                    self.gate.approve(q.url, self.body_of(q)[0])
                elif self.top(q) and self.led_here(q):
                    self.gate.sent_by_person(q.url)
            if where == "app" and q.resource_type == "document" and host_of(q.url) == APP:
                return await self.app_page(route)
            return await route.continue_()
        if verdict == "wait":   # the panel says so for as long as it lasts
            return await self.refuse(route)
        if verdict == "block":
            self.note(f"refused: {q.url} is this PC, the home network, or not a web address")
            return await self.refuse(route)
        if verdict == "public":
            await self.refuse(route)
            return await self.public_link(q)
        if where == "web" and self.gate.dirty and q.resource_type in QUIET_KINDS:
            self.note("pictures, styles or scripts weren't loaded, because you typed on this page and they could carry that out")
            return await route.abort("blockedbyclient")
        body, size = self.body_of(q)
        if self.unreadable(q, body):
            self.note(f"an upload to {host_of(q.url)} was refused: what is in it can't be read here, so it can't be shown or sent on. "
                      "Ask the person to take over and send it themselves")
            return await self.refuse(route)
        cookies, kept = await self.cookies(where, q, q.url)
        page = HeldPage(self, where, route) if q.resource_type == "document" else None
        if self.gate.judge(where, q.method, q.url, q.resource_type) != verdict or not self.hold(where, page or route, {
                "method": q.method, "url": q.url, "body": body, "size": size, "headers": self.odd_headers(q), "cookies": bool(cookies), "kept": kept}) or page:
            await self.refuse(route)

    def too_heavy(self, where: str, kind: str) -> bool:
        return self.lean > 0 and (kind in ("media", "font") or self.lean > 1 and kind == "image" and where == "web")

    async def app_page(self, route) -> None:
        """A page of the app. Its redirects are looked at here: the browser would follow them unseen, and a public page must not even
        begin in this profile, where it could reach the app."""
        url, more, q = route.request.url, {}, route.request
        for _ in range(10):
            try:
                r = await route.fetch(max_redirects=0, **more)
            except Exception:  # noqa: BLE001  (it doesn't answer: the browser says so in its own way)
                return await route.abort("connectionfailed")
            to = {k.lower(): v for k, v in r.headers.items()}.get("location") if r.status in (301, 302, 303, 307, 308) else None
            if not to:
                return await route.fulfill(response=r)
            url = urljoin(url, to)
            if host_of(url) != APP:
                self.stray_note(url)
                return await self.refuse(route)
            if r.status not in (307, 308) or q.method in ("GET", "HEAD"):   # its cookies are kept already
                return await route.fulfill(status=200, content_type="text/html; charset=utf-8",
                                           body=f'<!doctype html><meta http-equiv="refresh" content="0;url={html.escape(url)}">')
            more = {"url": url}   # the same data once more, to the app itself
        self.note("the app redirected too often")
        await self.refuse(route)

    def stray_note(self, url: str) -> None:
        self.note(f"the app sent its page on to {url}. Public pages don't open there: use action \"open\" with that address")

    @staticmethod
    async def refuse(route) -> None:
        """Not let out. A page change gets "nothing new here" (204) as its answer, so the page stays as it is: a refused one would
        put the browser's error page in its place, and one that waits freezes the page."""
        if route.request.resource_type == "document":
            await route.fulfill(status=204)
        else:
            await route.abort("blockedbyclient")

    @staticmethod
    def unreadable(q, body: str) -> bool:
        """Does it send something that isn't in what we were given? The browser leaves files out of it."""
        if q.method.upper() in ("GET", "HEAD", "OPTIONS"):
            return False
        try:
            q.post_data_buffer  # noqa: B018
        except Exception:  # noqa: BLE001
            return True
        head = {k.lower(): v for k, v in (getattr(q, "headers", None) or {}).items()}
        m = re.match(r"(?i)multipart/form-data;.*boundary=\"?([^\";]+)", head.get("content-type") or "")
        if m:
            return f"--{m[1]}--" not in body or bool(re.search(r'(?im)^content-disposition:[^\r\n]*\bfilename="[^"\r\n]', body))
        return not body and bool(head.get("content-type")) and head.get("content-length") != "0"

    def same_site(self, q, url: str, jar: list) -> bool:
        """Does the request come from the same site it goes to, for every page around it? Without a list of all public
        suffixes only what is certain counts: the same name, one inside the other, or a cookie that covers both."""
        to, names, at = urlsplit(url), [], ""
        try:
            f = q.frame
            while f:
                names.append(f.url)
                f = f.parent_frame
        except Exception:  # noqa: BLE001  (no frame yet)
            names.append(self.page.url if self.page else "")
        for at in filter(web_host, names):
            a, b = web_host(at), host_of(url)
            if urlsplit(at).scheme != to.scheme:
                return False
            if a != b and not a.endswith("." + b) and not b.endswith("." + a) and not any(
                    a.endswith("." + d) and b.endswith("." + d) for d in (str(c.get("domain") or "")[1:] for c in jar if str(c.get("domain")).startswith(".")) if d):
                return False
        return True

    async def cookies(self, where: str, q, url: str) -> tuple[str, bool]:
        """The cookies that go with a request sent from here, and whether some stay behind. Playwright would send all of them,
        also those a browser holds back when another site asks (SameSite)."""
        try:
            jar = await self.contexts[where].cookies([url])
        except Exception:  # noqa: BLE001  (then none go)
            return "", False
        same, link = self.same_site(q, url, jar), q.resource_type == "document" and q.method.upper() == "GET" and self.top(q)
        go = [c for c in jar if same or not c.get("partitionKey") and (c.get("sameSite") == "None" or c.get("sameSite") != "Strict" and link)]
        return "; ".join(f"{c['name']}={c['value']}" for c in go), len(go) < len(jar)

    async def headers(self, i: dict, q, url: str) -> dict:
        """What an allowed request really carries: the headers the card named or this browser's usual ones, its cookies, and of
        the page's address no more than the site when something could be hidden in it."""
        out = {k.lower(): v for k, v in (getattr(q, "headers", None) or {}).items() if k.lower() not in ("cookie", "content-length")}
        out["cookie"] = (await self.cookies(i["where"], q, url))[0]
        if out.get("referer") and (i["where"] == "app" or self.gate.missing(url)):
            u = urlsplit(out["referer"])
            out["referer"] = f"{u.scheme}://{u.netloc}/"
        return out

    @staticmethod
    def body_of(q) -> tuple[str, int]:
        try:
            raw = q.post_data_buffer or b""
        except Exception:  # noqa: BLE001
            raw = b""
        return raw.decode("utf-8", "replace"), len(raw)

    @staticmethod
    def odd_headers(q) -> list[str]:
        """Headers the page added or changed itself: they can carry data as well as the body can."""
        out, body = [], Driver.body_of(q)[0]
        for k, v in (getattr(q, "headers", None) or {}).items():
            if k.lower() == "user-agent" and Driver.version:   # with exactly this browser's version it says nothing new
                v = v.replace(f"Chrome/{Driver.version} ", "Chrome/100.0.0.0 ")
            m = re.fullmatch(r"(?i)multipart/form-data; ?boundary=(\S+)", v) if k.lower() == "content-type" else None
            if not (m and body.startswith("--" + m[1])) and not USUAL_HEADERS.fullmatch(f"{k}: {v}"):
                out.append(f"{k}: {v}")
        return out

    def led_here(self, q) -> bool:
        """Is this new page what the person's click or Enter led to? Not a new window, not the same address once more (a page
        reloads itself like that), and only the first one."""
        try:
            page = q.frame.page
        except Exception:  # noqa: BLE001  (no frame yet: a new window)
            return False
        yes = page is self.led[0] and self.gate.now() < self.led[1] \
            and not (q.method.upper() == "GET" and q.url.split("#")[0] == str(page.url).split("#")[0])
        if yes:
            self.led, self.arriving = (None, 0.0), page
        elif page is self.arriving:   # the page itself went somewhere else instead
            self.arriving = None
        return yes

    @staticmethod
    def top(q) -> bool:
        """Is it asked for by the page itself, not by a frame inside it?"""
        try:
            return not q.frame.parent_frame
        except Exception:  # noqa: BLE001  (no frame yet: a new page)
            return True

    @staticmethod
    def from_app(q) -> bool:
        """Did the app's own page ask for this? (A frame without an address belongs to the one around it.)"""
        try:
            f = q.frame
            while f:
                if urlsplit(f.url).scheme in ("http", "https"):
                    return host_of(f.url) == APP
                f = f.parent_frame
        except Exception:  # noqa: BLE001  (no frame: the first page of all)
            pass
        return True

    async def public_link(self, q) -> None:
        """A public page never opens in the app's own profile: there it could reach the app."""
        try:
            page, top = q.frame.page, not q.frame.parent_frame
        except Exception:  # noqa: BLE001
            page, top = None, True
        if top and self.gate.person and q.method == "GET":   # the person clicked it: it opens where public pages belong
            ctx = await self.context("web")
            new = ctx.pages[-1] if ctx.pages else await ctx.new_page()
            self.page, self.where = new, "web"
            return await self.quietly(new.goto(q.url, wait_until="commit", timeout=20000))
        self.note(f"the app's page wanted to {'go to' if top else 'show, inside itself,'} the public page {q.url}. Public pages don't open "
                  "there" + (": use action \"open\" with that address" if top else ""))
        if top and page and page is not self.page or top and page and page.url in ("", "about:blank") and len(self.contexts["app"].pages) > 1:
            await self.quietly(page.close())

    def hold(self, where: str, route, info: dict, answer=None) -> bool:
        """Keep a request until the person allowed it. `route` None: only the site is asked for. `answer`: a redirect."""
        if sum(len(v) for v in self.held.values()) >= HOLD_MAX:
            return False
        if not self.batch:
            self.batches += 1
            self.batch = f"h{self.batches}"
        self.held.setdefault(self.batch, []).append((route, {"where": where, **info, "answer": answer}))
        self.tell_held()
        asyncio.get_running_loop().call_later(HOLD_SECS, lambda b=self.batch: asyncio.ensure_future(self.drop(b)))
        return True

    def shown(self, i: dict) -> dict:
        """What the person sees of a held request. What they typed is taken out first, then it is cut."""
        url, body = clean(self.secrets.scrub(i["url"]), 10**6), clean(self.secrets.scrub(i.get("body") or ""), 10**6)
        host = host_of(i["url"])
        out = {"method": i["method"], "url": url[:URL_SHOWN], "size": i.get("size") or 0, "preview": body[:BODY_SHOWN]}
        if len(url) > URL_SHOWN:
            out["url_length"] = len(url)
        if len(body) > BODY_SHOWN:
            out["preview_cut"] = True
        if i.get("headers"):
            out["headers"] = [clean(self.secrets.scrub(h), 120) for h in i["headers"][:10]] + (["and more"] if len(i["headers"]) > 10 else [])
        if i.get("from"):
            out["redirect_from"] = i["from"]
        out.update({k: True for k in ("cookies", "kept") if i.get(k)})
        may = self.gate.missing(i["url"])
        if may:
            out["may_get"] = [clean(self.secrets.scrub(t), 80) for t in may[-5:]] + (["and more"] if len(may) > 5 else [])
        if i["where"] == "app" and host not in self.gate.sites:
            out["site"] = host
        return out

    async def deliver(self, route, i: dict) -> None:
        """Send one allowed request. Its redirects are looked at here, one by one: Playwright shows them to no hook."""
        if route is None:
            return
        if i.get("answer") is not None:   # going on to another site was allowed, without the data
            if not isinstance(route, HeldPage):
                return await route.fulfill(response=i["answer"])
            await route.again(i["url"])
        q = route.request
        if i["where"] == "app" and i["method"] in ("GET", "HEAD"):   # the filter knows this page's sites, also after a redirect
            return await route.continue_(headers={k: v for k, v in (await self.headers(i, q, i["url"])).items() if k != "cookie"})
        url, more = i["url"], {}
        for _ in range(6):
            r = await route.fetch(max_redirects=0, headers=await self.headers(i, q, url), **more)
            to = {k.lower(): v for k, v in r.headers.items()}.get("location") if r.status in (301, 302, 303, 307, 308) else None
            if not to:
                return await route.fulfill(response=r)
            to = urljoin(url, to)
            passes_on = r.status in (307, 308) and i["method"] not in ("GET", "HEAD")   # the same data once more
            same = host_of(to) == host_of(url) and not (url.startswith("https:") and not to.startswith("https:"))
            if not same:
                if passes_on or self.gate.judge("web", "GET", to, "other") == "block":
                    self.note(f"{host_of(url)} wanted what was sent passed on to {host_of(to)}. That was refused")
                    return await route.abort("blockedbyclient")
                cookies, kept = await self.cookies(i["where"], q, to)
                if isinstance(route, HeldPage):
                    await route.let_go()
                if not self.hold(i["where"], route, {"method": "GET", "url": to, "from": host_of(url), "cookies": bool(cookies), "kept": kept}, answer=r):
                    await route.abort("blockedbyclient")
                return
            if not passes_on:
                return await route.fulfill(response=r)
            url, more = to, {"url": to}
        self.note(f"{host_of(url)} redirected too often")
        await route.abort("blockedbyclient")

    async def on_socket(self, where: str, ws) -> None:
        """A web socket: what it brings may come in; what the page sends follows the same rules as a request."""
        stray = where == "app" and host_of(ws.url) == APP and any(
            web_host(f.url) not in ("", APP) for p in self.contexts[where].pages for f in p.frames)
        if stray or self.gate.judge(where, "GET", ws.url, "websocket") != "go":
            self.note(f"a live connection to {clean(urlsplit(ws.url).hostname, 80)} was refused (it could send data)")
            return await ws.close()
        up = ws.connect_to_server()

        def out(m):
            if self.gate.judge(where, "GET", ws.url, "websocket") == "go":
                up.send(m)
            else:
                self.note(f"data for {clean(urlsplit(ws.url).hostname, 80)} was held back on a live connection")
        ws.on_message(out)

    def held_info(self) -> list[dict]:
        return self.secrets.scrub([{"id": k, "requests": [self.shown(i) for _, i in v]} for k, v in self.held.items() if v])

    def tell_held(self) -> None:
        self.emit({"event": "held", "held": self.held_info()})

    async def drop(self, batch: str = "") -> None:
        for k in [batch] if batch else list(self.held):
            for route, _ in self.held.pop(k, []):
                if route is None:
                    continue
                try:
                    await route.abort("blockedbyclient")
                except Exception:  # noqa: BLE001  (its page is gone)
                    pass
        self.tell_held()

    # -- pages -------------------------------------------------------------------

    def note(self, s: str) -> None:
        s = clean(self.secrets.scrub(str(s)), 400)   # taken out before it is cut: half a word would slip through
        if s not in self.notes and len(self.notes) < 30:
            self.notes.append(s)

    async def context(self, where: str):
        if where in self.contexts:
            return self.contexts[where]
        proxy = {"server": "http://" + self.cfg["app_proxy" if where == "app" else "proxy"], "username": "yss",
                 # with the scheme for the browser: that one name; bare for Playwright's own requests, that read it as every name ending
                 # in ".yss-app", which no real site has
                 "password": self.cfg["secret"], "bypass": ",".join(([f"{s}://{APP}" for s in ("http", "https", "ws", "wss")] + [APP]) * (where == "app") + ["<-loopback>"])}
        ctx = await self.browser.new_context(accept_downloads=False, viewport=self.size, locale="en-US",
                                             service_workers="block", proxy=proxy, permissions=[])
        await ctx.add_init_script(INIT_JS if where == "app" else INIT_JS + ";\n" + NO_WORKERS_JS)

        async def route(r):
            await self.on_route(where, r)

        async def sock(ws):
            await self.on_socket(where, ws)
        await ctx.route("**/*", route)
        await ctx.route_web_socket(re.compile(".*"), sock)
        ctx.on("page", lambda p: self.adopt(where, p))
        ctx.on("request", lambda q: self.net_add(where, q))
        ctx.on("response", lambda r: self.net_got(r.request, r=r))
        ctx.on("requestfinished", lambda q: self.net_done(q))
        ctx.on("requestfailed", lambda q: self.net_got(q, error=str(q.failure or "failed")))
        self.contexts[where] = ctx
        return ctx

    # -- what was loaded ---------------------------------------------------------

    def net_add(self, where: str, q) -> None:
        self.net_n += 1
        e = {"n": self.net_n, "q": q, "r": None, "error": "", "at": time.time(), "where": where, "mine": bool(self.gate.person)}
        self.net.append(e)
        self.net_by[q] = e
        while len(self.net) > NET_MAX:
            self.net_by.pop(self.net.pop(0)["q"], None)

    def net_got(self, q, r=None, error: str = "") -> None:
        e = self.net_by.get(q)
        if e:
            e["r"] = r or e["r"]
            e["error"] = "blocked by the app" if "BLOCKED_BY_CLIENT" in error else error
            e["mine"] = e["mine"] or bool(self.gate.person)

    def net_done(self, q) -> None:
        if q in self.net_by:
            self.net_by[q]["done"] = True

    async def entry(self, e: dict, body: bool = False) -> dict:
        """One request in the HAR format. Everything the person typed, cookies and tokens are out of it, before anything is cut."""
        q, r = e["q"], e["r"]

        async def ask(job, other):
            try:
                # an answer the page never reads never ends, and the browser gives nothing of it: don't wait for that
                return await asyncio.wait_for(job, 4 if e.get("done") else 0.3)
            except Exception:  # noqa: BLE001  (its page is gone, or it never ended)
                return other

        def text(s, html: bool = False) -> str:
            s = self.secrets.scrub(s)
            s = plain_html(s) if html else mask(s)
            return s if len(s) <= NET_BODY else s[:NET_BODY] + f"\n[{len(s) - NET_BODY} more characters weren't kept]"

        def heads(d) -> list[dict]:
            return [{"name": k, "value": f"(hidden, {len(v)} characters)" if secret_name(k) else text(v)} for k, v in (d or {}).items()]
        try:
            raw = dict(q.timing or {})
        except Exception:  # noqa: BLE001
            raw = {}
        parts, whole = timings(raw)
        size = await ask(q.sizes(), {}) if r else {}
        url = text(q.url)
        got = (r.headers if r else {}) or {}
        kind = got.get("content-type") or ""
        out = {"_n": e["n"], "_resourceType": q.resource_type, "_error": text(e["error"]) if e["error"] else "",
               "startedDateTime": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(e["at"])) + f".{int(e['at'] % 1 * 1000):03d}Z", "time": whole,
               "request": {"method": q.method, "url": url, "httpVersion": "", "cookies": [], "headers": [], "headersSize": size.get("requestHeadersSize", -1),
                           "queryString": [{"name": k, "value": "(hidden)" if secret_name(k) else v} for k, v in parse_qsl(urlsplit(url).query, keep_blank_values=True)],
                           "bodySize": size.get("requestBodySize", -1)},
               "response": {"status": r.status if r else 0, "statusText": r.status_text if r else "", "httpVersion": "", "cookies": [], "headers": [],
                            "content": {"size": size.get("responseBodySize", -1), "mimeType": kind}, "redirectURL": text(got.get("location") or ""),
                            "headersSize": size.get("responseHeadersSize", -1), "bodySize": size.get("responseBodySize", -1)},
               "cache": {}, "timings": parts}
        if e["mine"]:
            out["_note"] = "sent while the person had control: its data and its answer are not shown"
        if not body:
            return out
        out["request"]["headers"] = heads(await ask(q.all_headers(), q.headers))
        if r:
            out["response"]["headers"] = heads(await ask(r.all_headers(), got))
        if e["mine"]:
            return out
        sent, n = self.body_of(q)
        if n:
            sent = "(an upload: what is in it isn't shown)" if self.unreadable(q, sent) else text(sent)
            out["request"]["postData"] = {"mimeType": (q.headers or {}).get("content-type") or "", "text": sent}
        if r and re.search(r"text/|json|xml|javascript|ecmascript|x-www-form", kind, re.I) and size.get("responseBodySize", 0) <= 5_000_000:
            b = await ask(r.body(), None)
            if b is not None:
                out["response"]["content"].update(size=len(b), text=text(b.decode("utf-8", "replace"), "html" in kind.lower()))
            else:
                out["_note"] = ("what came back isn't kept any more: the page has moved on" if e.get("done") or e["error"] else
                                "what came back can't be shown: it is still loading, or the page never read it")
        return out

    async def do_network(self, c):
        """What the page loaded: all requests since it was opened (`all`: earlier pages too), or one (`n`) with everything in it."""
        self.need_page()
        if c.get("n"):
            e = next((x for x in self.net if str(x["n"]) == str(c["n"])), None)
            if not e:
                raise Refused(f"there is no request [{clean(c['n'], 20)}] (any more): use \"network\" without n for the list")
            return {**await self.state(), "entries": [await self.entry(e, True)]}
        now = [e for e in self.net if c.get("all") or e["n"] > self.net_from]
        return {**await self.state(), "entries": await asyncio.gather(*(self.entry(e) for e in now)), "before": len(self.net) - len(now)}

    async def do_har(self, c):
        """Everything that was loaded since the page was opened, with headers and text, for a HAR file."""
        self.need_page()
        end, room, out = time.monotonic() + 45, HAR_MAX, []
        todo = [e for e in self.net if e["n"] > self.net_from]
        while todo and time.monotonic() < end and room > 0:
            out.append(await self.entry(todo.pop(0), True))
            room -= len(json.dumps(out[-1]))
        for x in await asyncio.gather(*(self.entry(e) for e in todo)):
            out.append({**x, "_note": "headers and text left out: the file would get too big or take too long"})
        return {**await self.state(), "entries": out, "version": Driver.version}

    async def do_inspect(self, c):
        """One element, by its number or by a CSS selector, as a browser's own Inspect shows it."""
        page = self.need_page()
        if c.get("n"):
            el, info = await self.element(c["n"])
        else:
            sel = str(c.get("selector") or "").strip() or "body"
            if is_captcha(page.url):
                raise Refused("that is a bot check: it isn't looked into here")
            try:
                found = await asyncio.wait_for(page.query_selector_all(sel), LOOK_SECS)
            except asyncio.TimeoutError:
                raise Refused("the page is busy and didn't answer") from None
            except Exception as e:  # noqa: BLE001
                raise Refused(f"that selector doesn't work: {clean(str(e).splitlines()[0], 200)}") from None
            if not found:
                raise Refused(f"nothing on this page matches {clean(sel, 200)}")
            el, info = found[0], {"matches": len(found)}
        d = await asyncio.wait_for(el.evaluate(INSPECT_JS, PAGE_TEXT), LOOK_SECS)
        html_ = d["html"]
        if d["length"] > len(html_):   # it may end in the middle of a tag, or of something typed
            html_ = html_[:max(0, html_.rfind("<"))]
        html_ = plain_html(self.secrets.scrub(html_))
        start = max(0, int(c.get("start") or 0))
        attrs = [[k, "(not shown)" if k == "value" and d["tag"] in ("input", "textarea") or k == "content" and any(secret_name(v) for _, v in d["attrs"])
                  else "(hidden)" if secret_name(k) else mask(self.secrets.scrub(v))[:2000]] for k, v in d["attrs"]]
        seen = {k: self.secrets.scrub(d[k]) for k in ("tag", "path", "box", "style", "rules", "closed", "why", "cover", "children", "more", "shadow")}
        seen["style"] = [[k, v[:200]] for k, v in seen["style"]]
        seen["rules"] = [mask(x)[:500] for x in seen["rules"]]
        return {**await self.state(), "element": {**seen, "attrs": attrs, "matches": info.get("matches", 1), "html": html_[start:start + HTML_MAX],
                                                  "from": start, "length": len(html_)}}

    def adopt(self, where: str, page) -> None:
        """A new page (also one the site opened itself) becomes the one that is watched."""
        self.page, self.where = page, where
        page.on("console", lambda m: m.type == "error" and self.note("console error: " + m.text))
        page.on("pageerror", lambda e: self.note("page error: " + str(e)))
        page.on("requestfailed", lambda q: self.failed(where, q))
        page.on("response", lambda r: self.answered(where, r))
        page.on("framenavigated", lambda f: self.strayed(where, page, f))
        page.on("download", lambda d: self.note("a download was refused: downloads are off"))
        page.on("domcontentloaded", lambda _=None: self.loaded(where, page))
        page.on("dialog", lambda d: asyncio.ensure_future(self.dialog(where, d)))
        page.on("close", lambda _=None: self.closed(where, page))
        page.on("crash", lambda _=None: asyncio.ensure_future(self.crashed(where, page)))

    async def crashed(self, where: str, page) -> None:
        """A dead page answers nothing any more: it goes, so the next address gets a new one."""
        self.fell = "the page crashed: it most likely used too much memory. Open another address, or this one again"
        self.person_els = []
        await self.quietly(page.close())

    def closed(self, where: str, page) -> None:
        if self.page is page and where in self.contexts:
            left = [p for p in self.contexts[where].pages if p is not page]
            self.page = left[-1] if left else None

    def loaded(self, where: str, page) -> None:
        self.gate.new_document(led=page is self.arriving)
        if page is self.arriving:
            self.arriving = None
        if urlsplit(page.url).scheme in ("http", "https"):
            self.trail = (self.trail + [(where, page.url)])[-50:]

    def strayed(self, where: str, page, frame) -> None:
        """A redirect can still bring a public page into the app's profile: it is closed at once."""
        if where == "app" and web_host(frame.url) not in ("", APP):
            self.stray_note(frame.url)
            asyncio.ensure_future(self.shut_page(page))

    async def shut_page(self, page) -> None:
        """Close a page, emptied first: what a page asks for while it is being closed goes past on_route."""
        await self.quietly(page.goto("about:blank", timeout=5000))
        await self.quietly(page.close())

    def answered(self, where: str, r) -> None:
        if where != "app" or r.status < 400:
            return
        if r.status == 403 and host_of(r.url) != APP and host_of(r.url) not in self.gate.sites:
            return self.unknown_site(r.request)
        self.note(f"HTTP {r.status} for {r.url}")

    def failed(self, where: str, q) -> None:
        why = str(q.failure or "")
        if "BLOCKED_BY_CLIENT" in why or q.resource_type == "document" and "ERR_ABORTED" in why:   # refuse(), or a download: both are told
            return
        if where == "app" and host_of(q.url) not in (APP, *self.gate.sites) and ("TUNNEL" in why or getattr(q, "redirected_from", None)):
            return self.unknown_site(q)
        if q.resource_type in ("document", "script", "stylesheet", "fetch", "xhr"):
            self.note(f"couldn't load {q.url}: {why}")

    def unknown_site(self, q) -> None:
        """The filter stopped the app's page on its way (after a redirect) to a site nobody allowed: that can be asked for."""
        if q.resource_type == "document":
            return self.stray_note(q.url)
        host, back = host_of(q.url), getattr(q, "redirected_from", None)
        if not any(i["where"] == "app" and host_of(i["url"]) == host for v in self.held.values() for _, i in v):
            self.hold("app", None, {"method": q.method, "url": q.url, **({"from": host_of(back.url)} if back else {})})

    async def dialog(self, where: str, d) -> None:
        yes = self.gate.person or where == "app" or d.type in ("alert", "beforeunload")
        self.note(f"the page showed a {d.type}: \"{clean(d.message, 200)}\" ({'OK' if yes else 'Cancel'} was pressed)")
        await (d.accept() if yes else d.dismiss())

    async def settle(self, ms: int = 1500) -> None:
        await asyncio.sleep(0.3)
        for state, t in (("domcontentloaded", 5000), ("networkidle", ms)):
            try:
                await self.page.wait_for_load_state(state, timeout=t)
            except Exception:  # noqa: BLE001  (a busy or held page: what is there is shown)
                pass

    def need_page(self):
        if not self.page:
            raise Refused(self.fell or "no page is open yet: use action \"open\" first")
        return self.page

    # -- reading -----------------------------------------------------------------

    async def person_index(self, h) -> set[int]:
        out = set()
        for e in self.person_els:
            try:
                out.add(await h.evaluate("(h, e) => h.els.indexOf(e)", e))
            except Exception:  # noqa: BLE001  (another frame or page)
                pass
        return out - {-1}

    async def look(self, start: int = 0) -> dict:
        page = self.need_page()
        self.els, lines, texts, bot = [], [], [], False
        end = time.monotonic() + LOOK_SECS

        async def read(f):
            h = await f.evaluate_handle(SCAN_JS, max(0, ITEMS_MAX - len(self.els)))
            return h, await h.evaluate("(h) => ({ items: h.items, text: h.text, more: h.more })"), await self.person_index(h)
        for f in page.frames[:8]:
            if is_captcha(f.url):
                bot = True
                continue
            try:
                h, d, mine = await asyncio.wait_for(read(f), max(0.05, end - time.monotonic()))
            except asyncio.TimeoutError:
                self.note(f"{'the page' if f is page.main_frame else 'a part of the page'} is busy and didn't answer, so it isn't shown")
                continue
            except Exception:  # noqa: BLE001  (a frame that is just loading)
                continue
            for i, it in enumerate(d["items"]):
                it = self.secrets.scrub(it)   # before anything is cut
                it["frame"] = urlsplit(f.url).hostname or ""
                if it.get("value") and (i in mine or it["field"] and is_secret_field(it)):
                    it["hidden_value"] = "filled in by the person" if i in mine else "filled in, not shown"
                self.els.append((h, i, f))
                lines.append(item_line(len(self.els), it))
            cut = len(d["text"]) >= PAGE_TEXT
            d["text"] = self.secrets.scrub(d["text"])
            if cut:   # the end may be half of something typed
                d["text"] = d["text"][:-max([1, *map(len, self.secrets._forms())])]
            if d["more"]:
                lines.append("(more elements further down aren't listed)")
            texts.append(d["text"] if f is page.main_frame else f"\n[frame {f.url}]\n{d['text']}" if d["text"].strip() else "")
        text = self.secrets.scrub(re.sub(r"\n{3,}", "\n\n", "".join(texts)))
        hidden = await self.hidden_parts(page)
        out = {"items": self.secrets.scrub(lines), "text": text[start:start + TEXT_MAX], "from": start, "length": len(text), "bot_check": bot,
               **({"hidden": hidden} if hidden else {})}
        return out

    async def hidden_parts(self, page) -> dict:
        """What is on the app's own page and can't be seen (never asked of a public page: menus there are none of our business)."""
        if self.where != "app":
            return {}
        try:
            d = await asyncio.wait_for(page.evaluate(HIDDEN_JS, HIDDEN_MAX), 2)
        except Exception:  # noqa: BLE001  (busy, or just loading: the look itself stands)
            return {}
        return self.secrets.scrub(d) if isinstance(d, dict) and d.get("parts") else {}

    async def state(self) -> dict:
        p = self.page
        title = ""
        if p:
            try:
                title = await asyncio.wait_for(p.title(), 3)
            except Exception:  # noqa: BLE001
                pass
        return self.secrets.scrub({"url": self.secrets.scrub(p.url if p else "")[:1000], "title": clean(self.secrets.scrub(title), 150),
                                   "where": self.where if p else "", "holding": self.gate.shut,
                                   "size": {"w": self.size["width"], "h": self.size["height"]}, "click": self.click_at})

    async def result(self, look: bool = True) -> dict:
        out = await self.state()
        if look and self.page:
            out.update(await self.look())
        batch, self.batch = self.batch, ""   # what is held from now on is a new batch: an OK never covers it
        out["held_now"] = batch if self.held.get(batch) else ""
        out["held"] = self.held_info()
        out["notes"], self.notes = self.secrets.scrub(self.notes), []
        return out

    async def element(self, n):
        try:
            h, i, frame = self.els[int(n) - 1] if int(n) > 0 else self.els[len(self.els)]
        except (TypeError, ValueError, IndexError):
            raise Refused(f"there is no element [{n}] on this page now: use \"look\" and take a number from the list") from None
        el = (await h.evaluate_handle("(h, i) => h.els[i]", i)).as_element()
        try:
            info = await el.evaluate(FIELD_JS)
        except Exception:  # noqa: BLE001
            raise Refused("the page changed since the last look: look again") from None
        if is_captcha(frame.url) or is_captcha(info.get("url", "")):
            raise Refused("that is a bot check, and it isn't got round here: ask the person to take over for it")
        return el, info

    # -- what the AI may do ------------------------------------------------------

    async def leave(self) -> None:
        """The AI goes to another address. While the filter is still shut the old pages go away; if text was typed that
        nobody allowed out, their whole profile goes too: a page can keep it in a cookie or in storage and send it later."""
        await self.drop()
        if self.gate.unsent():
            await self.throw_away(self.typed_in)
            self.gate.forget()
            self.typed_in.clear()
            self.note("The browser was started afresh for this, so it is signed out and its cookies are gone: you had typed text on the last "
                      "page that the person hadn't allowed to be sent, and the page could have kept it. To avoid that, send or ask first")
        for ctx in self.contexts.values():
            for p in list(ctx.pages):
                if p is not self.page:
                    await self.shut_page(p)
        if self.page and self.gate.touched():   # before opened(): its last requests still count as sent after a click
            await self.quietly(self.page.goto("about:blank", timeout=5000))
            await asyncio.sleep(LAST_SECS)
        await self.drop()
        self.gate.opened()
        await self.gate_filter()

    async def throw_away(self, wheres) -> None:
        """Close these profiles with everything in them. If one can't be closed, the whole browser goes: nothing may run on unseen."""
        for where in set(wheres) & set(self.contexts):
            ctx = self.contexts.pop(where)
            self.page = None if self.where == where else self.page
            try:
                await asyncio.wait_for(ctx.close(), 10)
            except Exception as e:  # noqa: BLE001
                if isinstance(e, asyncio.TimeoutError) or not GONE.search(str(e)):
                    self.quit()
        self.person_els = []
        self.person_in.clear()

    @staticmethod
    def quit() -> None:
        os._exit(1)   # the container ends with it, and the other side says the browser stopped

    async def do_open(self, c):
        await self.leave()
        where = "app" if c.get("app") else "web"
        if self.page and self.where != where:
            await self.shut_page(self.page)
        ctx = await self.context(where)
        page = ctx.pages[-1] if ctx.pages else await ctx.new_page()
        self.page, self.where, self.click_at, self.fell = page, where, None, ""
        self.net_from = self.net_n   # "network" starts again with each page that is opened
        try:
            r = await page.goto(c["url"], wait_until="domcontentloaded", timeout=30000)
        except Exception as e:  # noqa: BLE001
            if self.batch in self.held:   # the address itself carries what was typed: it waits for the OK
                return {**await self.result(), "status": 0}
            msg = clean(self.secrets.scrub(str(e).splitlines()[0]), 300)
            if "ERR_TUNNEL_CONNECTION_FAILED" in msg or "ERR_PROXY" in msg:
                msg = "the filter refused it (home-network or local address, or a port other than 80/443), or the site can't be reached"
            elif "Download is starting" in msg or "ERR_ABORTED" in msg:
                msg = "that address is a download, and downloads are off"
            raise Refused(f"couldn't open it: {msg}") from None
        await self.settle(4000)
        return {**await self.result(), "status": r.status if r else 0}

    async def do_look(self, c):
        self.need_page()
        seen = await self.look(max(0, int(c.get("start") or 0)))
        return {**await self.result(look=False), **seen}

    async def mark(self, el) -> None:
        b = await el.bounding_box()
        self.click_at = {"x": int(b["x"] + b["width"] / 2), "y": int(b["y"] + b["height"] / 2), "at": time.time()} if b else None

    async def do_click(self, c):
        self.need_page()
        el, info = await self.element(c.get("n"))
        if self.where == "web":
            self.gate.click(form=bool(info.get("sends")))
        await el.scroll_into_view_if_needed(timeout=5000)
        await self.mark(el)
        await el.click(timeout=5000, no_wait_after=True)
        await self.settle()
        return await self.result()

    async def do_type(self, c):
        self.need_page()
        el, info = await self.element(c.get("n"))
        text = str(c.get("text") or "")
        public = self.where == "web" or info.get("frame") != APP
        if public and is_card_number(text):
            raise Refused("that looks like a payment card number: only the person may type it. Ask them to take over")
        if public and is_secret_field(info):
            raise Refused("that is a password, card or code field: only the person may fill it in. Ask them to take over")
        if not info.get("editable"):
            raise Refused("that isn't a field you can type in")
        if public and info["tag"] == "select":
            self.gate.click()   # one of the page's own choices, like clicking it
        elif public:
            self.gate.type(text, (info.get("name") or "", info.get("id") or ""))
            self.typed_in.add(self.where)
            await self.gate_filter()   # shut before the first letter: some pages send while you type
        await el.scroll_into_view_if_needed(timeout=5000)
        await self.mark(el)
        if info["tag"] == "select":
            await el.select_option(label=text, timeout=5000)
        else:
            await el.fill(text, timeout=5000)
        if c.get("enter") is True:
            if public:
                self.gate.click(form=bool(info.get("in_form")))
            await el.press("Enter", timeout=5000, no_wait_after=True)
        await self.settle()
        return await self.result()

    async def do_key(self, c):
        page, key = self.need_page(), str(c.get("key") or "")
        if key not in KEYS:
            raise Refused("keys you can press: " + ", ".join(sorted(KEYS)) + ". For text use \"type\"")
        if any(is_captcha(f.url) for f in page.frames):
            el, frame = await self.focused()
            info = {}
            if el and not is_captcha(frame.url):
                try:
                    info = await el.evaluate(FIELD_JS)
                except Exception:  # noqa: BLE001
                    pass
            if info.get("tag") not in ("a", "button", "input", "textarea", "select", "body", "summary") \
                    or info.get("tag") == "body" and key in ("Enter", "Space"):
                raise Refused("the bot check on this page may have the keyboard, and it isn't got round here: ask the person to take over for it")
        if self.where == "web":
            self.gate.click(form=key in ("Enter", "Space"))
        await page.keyboard.press(key)
        await self.settle()
        return await self.result()

    async def do_scroll(self, c):
        page = self.need_page()
        down = str(c.get("direction") or "down") != "up"
        await page.mouse.move(self.size["width"] / 2, self.size["height"] / 2)
        await page.mouse.wheel(0, int(self.size["height"] * 0.8) * (1 if down else -1))
        await self.settle(500)
        return await self.result()

    async def _again(self, how: str):
        page = self.need_page()
        if self.gate.touched():   # what was typed or clicked must not come along: the address is opened again on its own
            n = 2 if how == "go_back" else 1
            if len(self.trail) < n:
                raise Refused("there is no page to go back to")
            where, url = self.trail[-n]
            return await self.do_open({"url": url, "app": where == "app"})
        await self.drop()
        self.gate.opened()
        await self.gate_filter()
        self.net_from = self.net_n
        try:
            await getattr(page, how)(wait_until="domcontentloaded", timeout=30000)
        except Exception as e:  # noqa: BLE001
            self.note(str(e).splitlines()[0])
        await self.settle(4000)
        return await self.result()

    async def do_back(self, c):
        return await self._again("go_back")

    async def do_reload(self, c):
        return await self._again("reload")

    async def do_size(self, c):
        self.size = {"width": max(320, min(1280, int(c.get("width") or 1280))), "height": max(400, min(1280, int(c.get("height") or 800)))}
        for ctx in self.contexts.values():
            for p in ctx.pages:
                await p.set_viewport_size(self.size)
        if not self.page:
            return await self.result(look=False)
        await self.settle(500)
        return await self.result()

    async def find_typed(self, page, hide: list | None = None) -> int:
        """How many visible places in the page show something the person typed; with `hide` they are hidden. When a part of
        the page can't be checked, there is no picture."""
        n, frames = 0, page.frames
        if len(frames) > FRAMES_MAX:
            raise Refused(NO_PICTURE)
        for f in frames:
            try:
                h = await f.evaluate_handle(NODES_JS)
                d = await h.evaluate("(h) => ({ texts: h.texts, odd: h.odd })")
                hit = self.secrets.nodes(d["texts"])
                if hide is not None:
                    await h.evaluate(HIDE_JS, hit)
                    hide.append(h)
            except Exception:  # noqa: BLE001
                raise Refused(NO_PICTURE) from None
            if d["odd"]:
                raise Refused(f"{NO_PICTURE} (the page has {d['odd']})")
            n += len(hit)
        return n

    async def safe_picture(self) -> bytes:
        """The page as JPEG, at most 1280 px, small, without anything the person typed. Refused when that can't be made sure."""
        page = self.need_page()
        hidden, shown, raw = [], [], b""
        careful = bool(self.secrets._forms() or self.person_els)
        try:
            if careful:
                await self.find_typed(page, hidden)
            for e in self.person_els:
                try:
                    old = await e.evaluate("(e) => { const s = e.getAttribute('style'); e.style.setProperty('visibility', 'hidden', 'important'); return s; }")
                    shown.append((e, old))
                except Exception:  # noqa: BLE001  (its page is gone)
                    pass
            for q in (70, 50, 30):
                if careful and await self.find_typed(page):
                    raise Refused(NO_PICTURE)
                raw = await page.screenshot(type="jpeg", quality=q, scale="css", timeout=15000)
                if careful and await self.find_typed(page):   # the page wrote it again meanwhile
                    raise Refused(NO_PICTURE)
                if len(raw) <= SHOT_MAX:
                    break
        finally:
            for e, old in shown:   # in the opposite order: a field may be hidden twice
                try:
                    await e.evaluate("(e, s) => s === null ? e.removeAttribute('style') : e.setAttribute('style', s)", old)
                except Exception:  # noqa: BLE001
                    pass
            for h in hidden:
                try:
                    await h.evaluate(SHOW_JS)
                except Exception:  # noqa: BLE001
                    pass
        return raw

    async def do_snap(self, c):
        """The page standing still. `boxes`: for the person to mark things on, with everything they can point at. What they mark
        goes to the AI, so it follows the AI's rules: nothing they typed is in the picture or in the names."""
        page = self.need_page()
        out = {"image": "", "why": "", "items": []}
        if self.gate.person:
            self.secrets.flush()
            if not await asyncio.wait_for(self.read_fields(), FIELD_SECS):
                raise Refused("the page didn't answer")
        try:
            raw = await self.safe_picture()
            out["image"] = base64.b64encode(raw).decode() if len(raw) <= 2 * SHOT_MAX else ""
        except Refused as e:
            out["why"] = str(e)
        if c.get("boxes"):
            end = time.monotonic() + LOOK_SECS
            for f in page.frames[:8]:
                if is_captcha(f.url):
                    continue
                try:
                    at = {"x": 0, "y": 0} if f is page.main_frame else await (await f.frame_element()).bounding_box()
                    got = await asyncio.wait_for(f.evaluate(BOXES_JS, BOXES_MAX - len(out["items"])), max(0.05, end - time.monotonic()))
                except Exception:  # noqa: BLE001  (a frame that is just loading, or a busy page)
                    continue
                for b in self.secrets.scrub(got) if at else []:   # before anything is cut
                    out["items"].append({"role": clean(b["role"], 30), "label": clean(b["label"], 100), "sel": clean(b["sel"], 90),
                                         "x": b["x"] + int(at["x"]), "y": b["y"] + int(at["y"]), "w": b["w"], "h": b["h"]})
        return {**await self.state(), **out}

    async def do_screenshot(self, c):
        """A picture for the model."""
        raw = await self.safe_picture()
        out = await self.result(look=False)
        if len(raw) > 2 * SHOT_MAX:
            return {**out, "no_image": "the picture came out too big to keep"}
        return {**out, "image": base64.b64encode(raw).decode()}

    async def do_send(self, c):
        """The person allowed this batch: exactly the requests they were shown."""
        batch = str(c.get("id") or "")
        items = self.held.pop(batch, None)
        if not items:
            raise Refused("nothing is held under that id any more")
        count = int(c.get("count") or 0)
        items, later = items[:count], items[count:]   # the page may have added some after the person looked
        if later:
            self.batches += 1
            self.held[f"h{self.batches}"] = later
        self.batch = ""   # what the answers bring up is a new batch
        self.gate.form_until = -1e9
        for _, i in items:
            self.gate.approve(i["url"], i.get("body") or "")
        self.window = {host_of(i["url"]) for _, i in items}   # only these sites, only until this is done
        try:
            await self.gate_filter()
            for _, i in items:
                if i["where"] == "app":
                    await self.allow_site(host_of(i["url"]))

            async def one(route, i):
                try:
                    await self.deliver(route, i)
                except Exception:  # noqa: BLE001
                    self.note(f"a request to {host_of(i['url'])} didn't get through, or its page was gone already")
                    if route is not None:
                        await self.quietly(route.abort("failed"))
            await asyncio.gather(*(one(r, i) for r, i in items))
            if any(r is None for r, _ in items):
                self.note("that site is allowed for the app now: reload the page")
            self.tell_held()
            await self.settle(4000)
        finally:
            self.window = set()
            await self.gate_filter()
        return await self.result()

    # -- the person ----------------------------------------------------------------

    async def do_control(self, c):
        person = c.get("person") is True
        if person:
            await self.drop()
        self.gate.control(person)   # Hand back: shut first, whatever the page does next
        self.led, self.arriving = (None, 0.0), None
        await self.gate_filter()
        self.click_at = None
        self.notes, notice = [], ""
        if not person:
            self.secrets.flush()
            try:
                known = await asyncio.wait_for(self.read_fields(), FIELD_SECS)
            except asyncio.TimeoutError:
                known = False
            if not known:
                lost = {*self.person_in, self.where} & set(self.contexts)
                await self.drop()
                await self.throw_away(lost)
                self.typed_in -= lost
                if not self.typed_in:
                    self.gate.forget()
                    self.gate.opened()
                await self.gate_filter()
                notice = "The page didn't answer when you handed back, so it was closed and this browser started afresh. You are signed out there."
                self.note("The page didn't answer when the person handed back, so what they typed there couldn't be checked. It was closed and the "
                          "browser started afresh: it is signed out and its cookies are gone. Use \"open\" to go on")
        return {**await self.state(), "notice": notice}

    async def read_fields(self) -> bool:
        """What is in the fields the person typed in, so that it never comes back. False: it can't be told."""
        if self.page:
            await self.quietly(self.page.evaluate("() => 1"))   # does the page answer at all?
        for e in self.person_els:
            try:
                v = await e.evaluate(VALUE_JS)
            except Exception as x:  # noqa: BLE001
                if GONE.search(str(x)):
                    continue
                return False
            if not isinstance(v, str):
                return False
            self.secrets.add(v)
        return True

    async def run(self, c: dict) -> dict:
        """One command, in its turn. Hand back doesn't wait for that to shut the filter, nor for keys a stuck page doesn't take."""
        op = c.get("op")
        if op == "frame":
            return await self.handle(c)
        if op == "control" and c.get("person") is not True:
            self.gate.control(False)
            try:
                await self.gate_filter()
            except Exception:  # noqa: BLE001  (tried again below, and said)
                pass
            if self.typing and not self.typing.done():
                await asyncio.wait({self.typing}, timeout=FIELD_SECS)
                self.typing.cancel()
        async with self.serial:
            if op != "input":
                try:   # a page that never answers must not keep the next action waiting
                    return await asyncio.wait_for(self.handle(c), ACTION_SECS)
                except asyncio.TimeoutError:
                    return {"error": "the page didn't answer in time. Open another address, or this one again"}
            self.typing = asyncio.ensure_future(self.handle(c))
            try:
                return await self.typing
            except asyncio.CancelledError:
                return {"error": "the page didn't take that in time"}

    async def person_acts(self) -> None:
        """Before their click or Enter reaches the page: what the AI typed there may go with it."""
        self.led = (self.page, self.gate.now() + CLICK_SECS)
        self.gate.act(web_host(self.page.url) if self.where == "web" else "")
        await self.gate_filter()

    async def focused(self):
        """(element, frame) that has the keyboard."""
        frame, el = self.page.main_frame, None
        for _ in range(5):
            el = (await frame.evaluate_handle("() => { let e = document.activeElement; while (e && e.shadowRoot && e.shadowRoot.activeElement)"
                                              " e = e.shadowRoot.activeElement; return e; }")).as_element()
            inner = await el.content_frame() if el else None
            if not inner:
                break
            frame = inner
        return el, frame

    async def remember_field(self) -> None:
        """The field the person is typing in: its value is never shown to the AI."""
        self.person_in.add(self.where)
        el, _ = await self.focused()
        if not el:
            return
        for e in self.person_els:
            try:
                if await e.evaluate("(a, b) => a === b", el):
                    return
            except Exception:  # noqa: BLE001
                pass
        self.person_els.append(el)

    async def do_input(self, c):
        if not self.gate.person:
            raise Refused("the person doesn't have control")
        for e in c.get("events") or []:
            t = e.get("t")
            if not self.gate.person:   # handed back meanwhile
                raise Refused("the person doesn't have control")
            if t == "open":
                if self.gate.dirty:   # they leave the page by its address: what the AI typed there doesn't go along
                    await self.leave()
                ctx = await self.context("app" if e.get("app") else "web")
                page = ctx.pages[-1] if ctx.pages else await ctx.new_page()
                self.page, self.where = page, "app" if e.get("app") else "web"
                await self.quietly(page.goto(e["url"], wait_until="commit", timeout=20000))
                continue
            page = self.need_page()
            if t == "click":
                self.secrets.flush()
                if (e.get("button") or "left") == "left":
                    await self.person_acts()
                await page.mouse.click(e["x"], e["y"], button=e.get("button") or "left", click_count=e.get("count") or 1)
            elif t == "move":
                await page.mouse.move(e["x"], e["y"])
            elif t == "drag":   # pressed here, let go there: selects text, moves a slider or an object
                self.secrets.flush()
                await self.person_acts()
                await page.mouse.move(e["x"], e["y"])
                await page.mouse.down()
                try:
                    await page.mouse.move(e["x2"], e["y2"], steps=12)
                finally:
                    await page.mouse.up()
            elif t == "scroll":
                await page.mouse.move(e["x"], e["y"])
                await page.mouse.wheel(e.get("dx") or 0, e.get("dy") or 0)
            elif t == "text":
                self.secrets.text(e["text"])
                await self.remember_field()
                await page.keyboard.type(e["text"])
                await self.remember_field()   # code boxes jump to the next one while you type
            elif t == "key":
                self.secrets.key(e["key"])
                if e["key"] == "Enter":
                    await self.person_acts()
                await page.keyboard.press(e["key"])
            elif t in ("back", "forward", "reload") and self.gate.dirty:   # the same as opening that address
                n = 2 if t == "back" else 1
                if t == "forward" or len(self.trail) < n:
                    raise Refused("there is no page to go to")
                self.where, url = self.trail[-n]
                await self.leave()
                ctx = await self.context(self.where)
                self.page = ctx.pages[-1] if ctx.pages else await ctx.new_page()
                await self.quietly(self.page.goto(url, wait_until="commit", timeout=20000))
            elif t in ("back", "forward", "reload"):
                await self.quietly(getattr(page, {"back": "go_back", "forward": "go_forward", "reload": "reload"}[t])(wait_until="commit", timeout=20000))
        return await self.state()

    @staticmethod
    async def quietly(job) -> None:
        try:
            await job
        except Exception:  # noqa: BLE001  (the person sees the page's own error)
            pass

    async def do_frame(self, c):
        """The live picture, for the person only (nothing is hidden in it)."""
        if not self.page:
            return {**await self.state(), "image": ""}
        raw = await self.page.screenshot(type="jpeg", quality=50, scale="css", timeout=8000)
        return {**await self.state(), "image": base64.b64encode(raw).decode()}

    async def handle(self, c: dict) -> dict:
        fn = getattr(self, "do_" + str(c.get("op") or ""), None)
        if not fn:
            return {"error": "unknown action"}
        try:
            if self.gate.person and c["op"] not in ("frame", "control", "input", "snap"):
                raise Refused("the person has control now")
            return await fn(c)
        except Refused as e:
            return {"error": self.secrets.scrub(str(e))}
        except Exception as e:  # noqa: BLE001
            if c.get("op") == "input":   # Playwright repeats what was typed in its messages
                return {"error": "that didn't work on this page"}
            if GONE.search(str(e)):   # a page, or the whole browser? That is known a moment later; a new profile fails only without a browser
                for _ in range(10):
                    if "new_context" in str(e) or not self.browser.is_connected():
                        self.quit()   # the other side asks Docker why
                        break
                    await asyncio.sleep(0.1)
            return {"error": f"{type(e).__name__}: {clean(self.secrets.scrub(str(e).splitlines()[0] if str(e) else ''), 300)}"}


async def main(hello: dict) -> None:
    from playwright.async_api import async_playwright

    def emit(o: dict) -> None:
        sys.stdout.write("YSS:" + json.dumps(o) + "\n")
        sys.stdout.flush()
    d = Driver(hello, emit)
    loop = asyncio.get_running_loop()
    async with async_playwright() as p:
        d.browser = await p.chromium.launch(headless=True, proxy={
            "server": "http://" + hello["proxy"], "username": "yss", "password": hello["secret"], "bypass": "<-loopback>"},
            args=ARGS + (["--renderer-process-limit=1"] if hello.get("lean") else []))
        Driver.version = str(d.browser.version)

        def ended(_=None) -> None:   # Chromium itself is gone: so is this container, and the other side finds out why
            print("the browser program ended by itself", file=sys.stderr, flush=True)
            os._exit(1)
        d.browser.on("disconnected", ended)
        emit({"event": "ready"})

        async def one(c: dict) -> None:
            emit({"id": c.get("id_"), **await d.run(c)})
        jobs = set()
        while True:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                break
            try:
                c = json.loads(line)
            except ValueError:
                continue
            j = asyncio.ensure_future(one(c))
            jobs.add(j)
            j.add_done_callback(jobs.discard)
        os._exit(0)   # not browser.close(): a page's last requests would go past on_route. The container ends with this


# The first line on stdin is {"code": this file, "hello": {...}}; livebrowser.BOOT runs `code` and calls start().
def start(hello: dict) -> None:
    asyncio.run(main(hello))
