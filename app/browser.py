"""Render web pages in a real browser that can't touch this PC. Standard library only (on this side).

Many sites only show their content after JavaScript runs, or refuse plain programs. For those, the page
is opened in headless Chromium (Microsoft's Playwright image plus its Python package, both pinned: browserkit.py;
installed only after the person said yes) inside Docker:

  browser container  --(internal Docker network: no route anywhere else)-->  filter container  --> internet

  - The browser container sits only on an *internal* Docker network, so it has no way out except the
    filter. Even a browser exploit inside it can't reach this PC, the home network or the internet directly.
  - The filter (a tiny proxy, also in a container) connects only to public internet addresses on ports
    80/443, checked on the address it actually connects to. Home-network, link-local and this-PC addresses
    are refused, so a page can't use the browser against the router, the NAS or the assistant itself.
  - Both containers: no Linux capabilities, no new privileges, read-only system, unprivileged user, memory
    and process caps, no folders from this PC, removed after every page. Downloads are off; QUIC and WebRTC
    (which could slip past the filter over UDP) are off.

It renders pages; it does not get around bot checks. No CAPTCHA solving, no faking a person, no stealth:
the browser says it is headless Chromium. A site that blocks automated browsers stays blocked, and the
tool says so.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import threading
import time
import uuid

import browserkit
import sandbox

IMAGE = browserkit.IMAGE
NETWORK = "yss-browse"
SETTINGS = {"mode": "auto", "memory": "1536m"}  # mode: auto (plain first, browser when needed), always, off
BLOCK_STATUS = (401, 403, 429, 503)
BLOCK_HINTS = ("captcha", "verify you are human", "verify you are a human", "checking your browser", "just a moment",
               "are you a robot", "unusual traffic", "access denied", "attention required", "bot detection")

# The filter: an HTTP/HTTPS proxy that only connects to public addresses on 80/443 (runs in its own container).
# The live browser (livebrowser.py) also sets, all optional: YSS_SECRET (only who knows it may use this filter),
# YSS_BLOCK (more networks to refuse: this PC's own public addresses), YSS_LIFE (seconds until it ends by itself),
# YSS_CONTROL (a second secret, only for the filter's own switches; it never goes along with a web request):
#   "YSS-GATE <control> closed"          stops every byte going out until "... open"; "closed a.example,b.example"
#                                        lets only those sites through
# YSS_ONLY (comma list): nothing but these sites and what is under them, for a Lab test's box (boxtools.py).
#   "YSS-ALLOW <control> a.example"      port 3129 (the page of the app being tried out) reaches only sites named this
#                                        way, none at the start, also after a redirect. Port 3128 reaches any public site.
# With a secret, a plain-http connection carries one request only: the next one could be for another site.
PROXY = r'''
import base64, hmac, ipaddress, os, select, socket, socketserver, sys, threading
PORTS = {80, 443}
SECRET = os.environ.get("YSS_SECRET", "")
CONTROL = os.environ.get("YSS_CONTROL", "")
BLOCK = [ipaddress.ip_network(n, False) for n in os.environ.get("YSS_BLOCK", "").split(",") if n]
GATE = {"only": None}  # None = open, else the only sites that may be reached now
ALLOWED = set()        # sites the app's page may reach
ONLY = [s.strip().lower() for s in os.environ.get("YSS_ONLY", "").split(",") if s.strip()]
def odd(host):
    return not host or not set(host.lower()) <= set("abcdefghijklmnopqrstuvwxyz0123456789-_.:[]")
def norm(host):
    return host.strip().strip("[]").lower().rstrip(".")
def passes(host):
    only = GATE["only"]
    return only is None or norm(host) in only
def same(a, b):
    return hmac.compare_digest(a.encode("latin-1", "replace"), b.encode("latin-1", "replace"))
def public_ip(host, port):
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    ips = [i[4][0].split("%")[0] for i in infos]
    for ip in ips:
        a = ipaddress.ip_address(ip)
        if (not a.is_global or a.is_multicast or a.is_loopback or a.is_link_local or a.is_private
                or getattr(a, "ipv4_mapped", None) or getattr(a, "sixtofour", None) or getattr(a, "teredo", None)
                or a in ipaddress.ip_network("64:ff9b::/96")  # IPv4 addresses written as IPv6
                or any(a in n for n in BLOCK)):
            return None
    return ips[0] if ips else None
def sites(text):
    return {norm(x) for x in text.split(",") if x.strip() and not odd(x.strip())}
class H(socketserver.StreamRequestHandler):
    listed = False
    def one_body(self, up, headers, host):
        """The body of this one request, and not a byte more."""
        size, chunked = 0, False
        for h in headers:
            k, _, v = h.partition(b":")
            if k.strip().lower() == b"content-length":
                size = int(v)
            elif k.strip().lower() == b"transfer-encoding" and b"chunked" in v.lower():
                chunked = True
        def move(n):
            while n > 0:
                data = self.rfile.read1(min(n, 65536))
                if not data:
                    raise OSError("cut off")
                if not passes(host):   # shut while this was on its way: the rest stays here
                    raise OSError("held")
                up.sendall(data)
                n -= len(data)
        if not chunked:
            return move(size)
        while True:
            line = self.rfile.readline(1024)
            up.sendall(line)
            n = int(line.split(b";")[0], 16)
            if n:
                move(n + 2)
                continue
            while True:   # what may follow the last piece
                line = self.rfile.readline(8192)
                up.sendall(line)
                if line in (b"\r\n", b"\n", b""):
                    return
    def deny(self, why):
        self.wfile.write(("HTTP/1.1 403 Forbidden\r\nContent-Type: text/plain\r\nConnection: close\r\n\r\n" + why).encode())
    def handle(self):
        line = self.rfile.readline(8192).decode("latin-1")
        try:
            method, target, _ = line.split(" ", 2)
        except ValueError:
            return
        headers = []
        while True:
            h = self.rfile.readline(8192)
            if h in (b"\r\n", b"\n", b""):
                break
            headers.append(h)
        if SECRET:
            if method in ("YSS-GATE", "YSS-ALLOW"):
                if not CONTROL or not same(target, CONTROL):
                    return self.deny("no")
                word, _, rest = _.strip().partition(" ")
                if method == "YSS-ALLOW":
                    ALLOWED.update(sites(word))
                else:
                    GATE["only"] = None if word == "open" else sites(rest)
                self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                return
            want = "Basic " + base64.b64encode(("yss:" + SECRET).encode()).decode()
            got = [h.split(b":", 1)[1].strip().decode("latin-1") for h in headers
                   if h.lower().startswith(b"proxy-authorization:")]
            if not got or not same(got[0], want):
                self.wfile.write(b'HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: Basic realm="yss"\r\n'
                                 b"Content-Length: 0\r\nConnection: close\r\n\r\n")
                return
        if method == "CONNECT":
            host, _, port = target.rpartition(":")
            host = host.strip("[]")
        else:
            if not target.startswith("http://"):
                return self.deny("only proxied web requests")
            rest = target[7:]
            hostport, _, path = rest.partition("/")
            host, _, port = hostport.rpartition(":") if ":" in hostport else (hostport, "", "80")
        try:
            port = int(port or 80)
        except ValueError:
            return self.deny("bad port")
        if port not in PORTS:
            return self.deny("only web ports 80 and 443")
        if odd(host):
            return self.deny("not a site's name")
        if not passes(host):
            return self.deny("held")
        if ONLY and not any(norm(host) == s or norm(host).endswith("." + s) for s in ONLY):
            return self.deny("only these sites can be reached here: " + ", ".join(ONLY))
        if self.listed and norm(host) not in ALLOWED:
            return self.deny("the person hasn't allowed " + host + " for this app")
        try:
            ip = public_ip(host, port)
        except OSError:
            return self.deny("can't find " + host)
        if not ip:
            return self.deny(host + " is a home-network or local address")
        try:
            up = socket.create_connection((ip, port), timeout=20)
        except OSError:
            return self.deny("can't reach " + host)
        if method == "CONNECT":
            self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        else:
            up.sendall(f"{method} /{path} HTTP/1.1\r\n".encode("latin-1") + b"".join(
                h for h in headers if not h.lower().startswith((b"proxy-", b"connection:"))) + b"Connection: close\r\n\r\n")
        a, b = self.connection, up
        a.settimeout(None)
        once = bool(SECRET) and method != "CONNECT"
        try:
            if once:
                self.one_body(up, headers, host)
            while True:
                r, _, _ = select.select([a, b], [], [], 60)
                if not r:
                    break
                for s in r:
                    data = s.recv(65536)
                    if not data or (s is a and (once or not passes(host))):
                        return
                    (b if s is a else a).sendall(data)
        except (OSError, ValueError):
            pass
        finally:
            up.close()
class A(H):
    listed = True
class S(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True
if os.environ.get("YSS_LIFE"):
    t = threading.Timer(float(os.environ["YSS_LIFE"]), os._exit, (0,))
    t.daemon = True
    t.start()
if CONTROL:
    threading.Thread(target=S(("0.0.0.0", 3129), A).serve_forever, daemon=True).start()
S(("0.0.0.0", 3128), H).serve_forever()
'''

# Runs inside the browser container (the Playwright image); reads its settings from the environment.
RENDER = r'''
import json, os
from playwright.sync_api import sync_playwright
url, proxy, t = os.environ["YSS_URL"], os.environ["YSS_PROXY"], int(os.environ.get("YSS_TIMEOUT", "30"))
out = {}
try:
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, proxy={"server": proxy, "bypass": "<-loopback>"},
                              args=["--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                                    "--disable-dev-shm-usage", "--no-first-run"])
        ctx = b.new_context(accept_downloads=False, viewport={"width": 1280, "height": 900}, locale="en-US",
                            service_workers="block")
        page = ctx.new_page()
        if os.environ.get("YSS_LEAN"):   # it ran out of memory with everything on; only the text is wanted
            page.route("**/*", lambda x: x.abort() if x.request.resource_type in ("image", "media", "font") else x.continue_())
        r = page.goto(url, wait_until="domcontentloaded", timeout=t * 1000)
        try:
            page.wait_for_load_state("networkidle", timeout=min(10000, t * 500))
        except Exception:
            pass
        text = page.evaluate("() => document.body ? document.body.innerText : ''")
        out = {"status": r.status if r else 0, "url": page.url, "title": page.title(), "text": text}
        b.close()
except Exception as e:
    out = {"error": type(e).__name__ + ": " + str(e)[:300]}
print("YSSJSON:" + json.dumps(out))
'''

_cache: dict[str, tuple[float, dict]] = {}  # url -> (time, page): reading on (start=...) doesn't render again
_lock = threading.Lock()
_running: dict[str, list[str]] = {}  # run id -> container names (Stop removes them)


class BrowserError(Exception):
    pass


def available() -> bool:
    st = sandbox.status()["linux"]
    return SETTINGS["mode"] != "off" and (st["ok"] or bool(st.get("startable")))


def _d(*args, timeout=60, stdin: bytes | None = None):
    kw = {"creationflags": 0x08000000} if os.name == "nt" else {}
    try:
        return subprocess.run(sandbox.DOCKER + list(args), input=stdin, capture_output=True, timeout=timeout,
                              stdin=None if stdin is not None else subprocess.DEVNULL, **kw)
    except (FileNotFoundError, PermissionError):
        raise BrowserError("Docker isn't installed") from None
    except subprocess.TimeoutExpired:
        return None


def ensure_network(name: str = "") -> None:
    name = name or NETWORK
    r = _d("network", "inspect", "--format", "{{.Internal}}", name, timeout=30)
    if r is not None and r.returncode == 0:
        if (r.stdout or b"").strip().lower() != b"true":
            raise BrowserError(f"the Docker network {name} exists but isn't internal; remove it (docker network rm {name})")
        return
    r = _d("network", "create", "--internal", name, timeout=60)
    if r is None or r.returncode:
        raise BrowserError("couldn't create the browser's private Docker network")


KIT = browserkit.Kit(docker=lambda *a, **k: _d(*a, **k))   # the gateway gives it the data folder


def wants(args: dict) -> bool:
    """Whether this fetch_page call asks for the browser itself (not only when plain reading isn't enough)."""
    return SETTINGS["mode"] != "off" and (args.get("render") is True or SETTINGS["mode"] == "always")


def ensure_images(pull_timeout: int = 900) -> list[str]:
    """The filter's image is downloaded if missing; the browser itself is only installed after a yes, never here."""
    if not KIT.installed():
        raise BrowserError(browserkit.NOT_INSTALLED)
    img = sandbox.SETTINGS["image"]
    r = _d("image", "inspect", img, timeout=30)
    if r is not None and r.returncode == 0:
        return []
    p = _d("pull", img, timeout=pull_timeout)
    if p is None or p.returncode:
        raise BrowserError(f"couldn't download {img}")
    return [img]


def proxy_argv(name: str, extra: tuple = ()) -> list[str]:
    code = base64.b64encode(PROXY.encode()).decode()
    return ["create", "--name", name, "--network", "bridge", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--read-only", "--user", "65534:65534", "--memory", "256m", "--pids-limit", "128",
            "-e", f"YSS_CODE={code}", *extra, sandbox.SETTINGS["image"],
            "python", "-c", "import base64,os;exec(base64.b64decode(os.environ['YSS_CODE']))"]


def browser_argv(proxy_name: str, url: str, timeout: int, lean: bool = False) -> list[str]:
    mem = SETTINGS["memory"]
    return ["run", "--rm", "-i", "--network", NETWORK, "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--read-only", "--tmpfs", "/tmp:rw,size=512m", "--shm-size", "512m", "--memory", mem, "--memory-swap", mem,
            "--pids-limit", "512", "--user", "pwuser", "-e", "HOME=/tmp",
            "-e", f"YSS_URL={url}", "-e", f"YSS_PROXY=http://{proxy_name}:3128", "-e", f"YSS_TIMEOUT={timeout}",
            *(["-e", "YSS_LEAN=1"] if lean else []), IMAGE, "python", "-"]


def render(url: str, timeout: int = 30, run_id: str = "") -> dict:
    """{title, url, text, status, blocked} from a real browser in Docker. Raises BrowserError."""
    with _lock:
        hit = _cache.get(url)
        if hit and time.monotonic() - hit[0] < 300:
            return hit[1]
    if not sandbox.ensure_docker(run_id=run_id):
        raise BrowserError("the browser needs Docker, and it isn't running (ai docker setup, or open Docker Desktop)")
    ensure_network()
    ensure_images()
    proxy = f"yss-filter-{uuid.uuid4().hex[:10]}"
    if run_id:
        _running[run_id] = [proxy]
    try:
        r = _d(*proxy_argv(proxy), timeout=60)
        if r is None or r.returncode:
            raise BrowserError("couldn't start the browser's filter")
        if (_d("network", "connect", NETWORK, proxy, timeout=30) or r).returncode:
            raise BrowserError("couldn't connect the filter to the browser's network")
        if (_d("start", proxy, timeout=60) or r).returncode:
            raise BrowserError("couldn't start the browser's filter")
        time.sleep(0.5)
        for lean in (False, True):
            res = _d(*browser_argv(proxy, url, timeout, lean), timeout=timeout + 60, stdin=RENDER.encode())
            if res is None or not (res.returncode == 137 or b"crashed" in (res.stdout or b"")[-600:] and b'"error"' in (res.stdout or b"")):
                break
            if run_id and run_id not in _running:   # stopped by the person, not by memory
                break
    finally:
        _d("rm", "-f", proxy, timeout=30)
        _running.pop(run_id, None)
    if res is None:
        raise BrowserError(f"the page didn't finish in {timeout} s")
    line = next((x for x in reversed((res.stdout or b"").decode("utf-8", "replace").splitlines()) if x.startswith("YSSJSON:")), "")
    if not line:
        raise BrowserError("the browser didn't work: " + browserkit.why_stopped(
            res.returncode, (res.stderr or b"").decode("utf-8", "replace")))
    out = json.loads(line[8:])
    if out.get("error"):
        msg = out["error"]
        if "ERR_TUNNEL_CONNECTION_FAILED" in msg or "ERR_PROXY" in msg:
            msg = "the filter refused it (home-network/local address, or a port other than 80/443) or the site is unreachable"
        raise BrowserError(msg)
    low = (out.get("text") or "")[:5000].lower()
    out["blocked"] = (out.get("status") in BLOCK_STATUS and len(low) < 3000) or (
        len(low) < 1500 and any(h in low for h in BLOCK_HINTS))
    out["cut"] = False
    with _lock:
        _cache[url] = (time.monotonic(), out)
        if len(_cache) > 50:
            _cache.pop(next(iter(_cache)))
    return out


def cancel(run_id: str) -> bool:
    names = _running.pop(run_id, None)
    for n in names or []:
        _d("rm", "-f", n, timeout=30)
    return bool(names)
