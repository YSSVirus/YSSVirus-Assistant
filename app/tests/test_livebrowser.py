"""The live browser: livebrowser.py (this side), livedriver.py (inside the container), the filter and the endpoints.

No Docker, no Chromium, no internet: Docker is a stand-in that records what it is asked, the driver runs against
stand-in pages, and the filter runs on this PC's loopback with made-up name lookups. So this proves the rules and the
plumbing, not that real containers and a real Chromium behave as expected.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import queue
import shutil
import socket
import socketserver
import subprocess
import tarfile
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from common import Env, aictl  # noqa: F401  (sets up sys.path)

import browser
import livebrowser
import livedriver
import sandbox
import tools

SECRET_TEXT = "correct horse battery"

ASKED: list[str] = []   # every look-up or connection that would have left this PC: refused, and an error at the end
_walls: list = []


def _here(host) -> bool:
    h = host.decode() if isinstance(host, bytes) else str(host or "")
    return h in ("", "localhost", "0.0.0.0", "::1", "::") or h.startswith("127.")


def setUpModule():
    """Nothing here looks up a name or connects anywhere but to this PC itself, whatever a test forgets to replace."""
    lookup, connect, own = socket.getaddrinfo, socket.socket.connect, socket.gethostname()

    def refuse(what):
        ASKED.append(str(what))
        raise OSError(f"tests may not look up or reach {what}")

    def getaddrinfo(host, *a, **k):
        if host == own:
            return []
        return lookup(host, *a, **k) if _here(host) else refuse(host)

    def sock_connect(self, addr):
        return connect(self, addr) if not isinstance(addr, tuple) or _here(addr[0]) else refuse(addr)
    dial = asyncio.open_connection   # on Windows it connects without socket.connect

    async def open_connection(host=None, port=None, **k):
        return await dial(host, port, **k) if _here(host) else refuse(host)
    for p in (mock.patch.object(socket, "getaddrinfo", getaddrinfo),
              mock.patch.object(socket, "gethostbyname", lambda h: h if _here(h) else refuse(h)),
              mock.patch.object(socket, "getfqdn", lambda h="": h or own),
              mock.patch.object(socket.socket, "connect", sock_connect),
              mock.patch.object(asyncio, "open_connection", open_connection)):
        p.start()
        _walls.append(p)


def tearDownModule():
    while _walls:
        _walls.pop().stop()
    if ASKED:
        raise AssertionError(f"these left the PC, or tried to: {sorted(set(ASKED))}")


def seq(argv, *s):
    return any(list(argv[i:i + len(s)]) == list(s) for i in range(len(argv)))


def until(fn, secs=5.0):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if fn():
            return True
        time.sleep(0.01)
    return False


# ---------------------------------------------------------------------------- the filter

class Filter(unittest.TestCase):
    """The real filter code, on loopback, with name lookups replaced."""

    def start(self, names: dict, env=None, listed=False):
        up = socket.create_server(("127.0.0.1", 0))   # stands for the public site
        self.addCleanup(up.close)
        self.got = []

        def site():
            while True:
                try:
                    c, _ = up.accept()
                except OSError:
                    return
                threading.Thread(target=self.serve_one, args=(c,), daemon=True).start()
        threading.Thread(target=site, daemon=True).start()
        src = browser.PROXY.replace('S(("0.0.0.0", 3128), H).serve_forever()', "").replace(
            'threading.Thread(target=S(("0.0.0.0", 3129), A).serve_forever, daemon=True).start()', "pass")
        self.assertNotIn('S(("0.0.0.0"', src)
        self.assertNotIn("serve_forever", src)
        ns = {"__name__": "filter"}
        with mock.patch.dict(os.environ, {"YSS_SECRET": "s3cret", "YSS_CONTROL": "c0ntrol", **(env or {})}):
            exec(src, ns)
        self.connected = []

        def lookup(host, port, **_kw):
            if host not in names:
                raise OSError("no such name")
            return [(2, 1, 6, "", (ip, port)) for ip in names[host]]

        def connect(addr, timeout=None):
            self.connected.append(addr)
            s = socket.socket()
            s.connect(up.getsockname())
            return s
        ns["socket"] = types.SimpleNamespace(getaddrinfo=lookup, create_connection=connect, SOCK_STREAM=socket.SOCK_STREAM)
        ns["S"].address_family = socket.AF_INET
        srv = ns["S"](("127.0.0.1", 0), ns["A" if listed else "H"])
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.addr = srv.server_address
        self.ns = ns

    def serve_one(self, c):
        with c:
            while True:
                try:
                    data = c.recv(65536)
                except OSError:
                    return
                if not data:
                    return
                self.got.append(data)
                c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")

    def ask(self, line, auth="yss:s3cret", keep=False):
        c = socket.create_connection(self.addr, 5)
        c.settimeout(5)
        head = f"Proxy-Authorization: Basic {base64.b64encode(auth.encode()).decode()}\r\n" if auth else ""
        c.sendall(f"{line}\r\n{head}\r\n".encode())
        if keep:
            return c, c.recv(4096).decode()
        with c:
            return c.recv(4096).decode()

    def test_home_and_this_pc_are_refused_whatever_the_name_says(self):
        self.start({"ok.example": ["93.184.215.14"], "router.example": ["192.168.1.1"], "me.example": ["127.0.0.1"],
                    "both.example": ["93.184.215.14", "10.0.0.2"], "six.example": ["64:ff9b::c0a8:101"], "sixto4.example": ["2002:c0a8:101::1"],
                    "app": ["172.20.0.2"], "meta.example": ["169.254.169.254"], "mine.example": ["8.8.4.4"]}, {"YSS_BLOCK": "8.8.4.0/24"})
        self.assertIn(" 200 ", self.ask("CONNECT ok.example:443 HTTP/1.1"))
        for h in ("router.example", "me.example", "both.example", "six.example", "sixto4.example", "app", "meta.example", "mine.example"):
            for line in (f"CONNECT {h}:443 HTTP/1.1", f"GET http://{h}/ HTTP/1.1"):
                with self.subTest(line=line):
                    self.assertIn(" 403 ", self.ask(line))
        self.assertIn(" 403 ", self.ask("CONNECT ok.example:8080 HTTP/1.1"))
        self.assertEqual(self.connected, [("93.184.215.14", 443)])   # and it connected to the address it had checked

    def test_a_name_that_changes_its_address_is_checked_again(self):
        names = {"flip.example": ["93.184.215.14"]}
        self.start(names)
        self.assertIn(" 200 ", self.ask("CONNECT flip.example:443 HTTP/1.1"))
        names["flip.example"] = ["192.168.1.1"]
        self.assertIn(" 403 ", self.ask("CONNECT flip.example:443 HTTP/1.1"))
        self.assertEqual(len(self.connected), 1)

    def test_only_the_browser_may_use_it(self):
        self.start({"ok.example": ["93.184.215.14"]})
        for auth in ("", "yss:wrong", "x:s3cret"):
            self.assertIn(" 407 ", self.ask("CONNECT ok.example:443 HTTP/1.1", auth))
        self.assertEqual(self.connected, [])
        for bad in ("wrong", "s3cret"):   # knowing how to use the filter isn't enough to switch it
            self.assertIn(" 403 ", self.ask(f"YSS-GATE {bad} closed"))
            self.assertIn(" 403 ", self.ask(f"YSS-ALLOW {bad} ok.example"))
        self.assertIn(" 200 ", self.ask("CONNECT ok.example:443 HTTP/1.1"))

    def test_shut_means_nothing_goes_out_not_even_on_an_open_connection(self):
        self.start({"ok.example": ["93.184.215.14"]})
        c, first = self.ask("CONNECT ok.example:443 HTTP/1.1", keep=True)
        self.assertIn(" 200 ", first)
        c.sendall(b"before")
        self.assertIn(b"200", c.recv(100))
        self.assertIn(" 200 ", self.ask("YSS-GATE c0ntrol closed"))
        c.sendall(b"typed text")
        try:
            self.assertEqual(c.recv(100), b"")
        except ConnectionError:
            pass
        self.assertEqual(self.got, [b"before"])
        self.assertIn(" 403 ", self.ask("CONNECT ok.example:443 HTTP/1.1"))
        self.assertIn(" 200 ", self.ask("YSS-GATE c0ntrol open"))
        self.assertIn(" 200 ", self.ask("CONNECT ok.example:443 HTTP/1.1"))
        c.close()

    def test_shut_but_for_the_sites_that_may_have_it(self):
        self.start({"a.example": ["93.184.215.14"], "A.example.": ["93.184.215.14"], "b.example": ["93.184.215.15"]})
        self.ask("YSS-GATE c0ntrol closed a.example")
        self.assertIn(" 200 ", self.ask("CONNECT A.example.:443 HTTP/1.1"))
        for line in ("CONNECT b.example:443 HTTP/1.1", "GET http://b.example/?d=1 HTTP/1.1"):
            self.assertIn(" 403 ", self.ask(line))
        self.assertEqual([a[0] for a in self.connected], ["93.184.215.14"])

    def test_the_apps_door_opens_only_for_allowed_sites(self):
        # a redirect is just the next request here, so this is what stops https://evil/?d=... after one
        self.start({"cdn.example": ["93.184.215.14"], "evil.example": ["93.184.215.15"]}, listed=True)
        for line in ("CONNECT cdn.example:443 HTTP/1.1", "CONNECT evil.example:443 HTTP/1.1", "GET http://evil.example/a/b/c HTTP/1.1"):
            self.assertIn(" 403 ", self.ask(line))
        self.assertEqual(self.connected, [])
        self.assertIn(" 200 ", self.ask("YSS-ALLOW c0ntrol cdn.example"))
        self.assertIn(" 200 ", self.ask("CONNECT cdn.example:443 HTTP/1.1"))
        for h in ("evil.example", "x.cdn.example", "cdn.example.evil.example"):
            self.assertIn(" 403 ", self.ask(f"CONNECT {h}:443 HTTP/1.1"))

    def test_an_app_that_redirects_out_reaches_nobody(self):
        """The app's server answers with a redirect to https://evil/?d=... . No hook sees that, so what counts is what the
        filter says to the profile the app's page runs in."""
        used = []

        class Ctx:
            pages = []
            async def nothing(self, *a): pass
            add_init_script = route = route_web_socket = nothing
            def on(self, *a): pass

        async def new_context(**k):
            used.append(k["proxy"])
            return Ctx()
        d = livedriver.Driver({"proxy": "f:3128", "app_proxy": "f:3129", "secret": "s3cret", "control": "c0ntrol"}, lambda e: None)
        d.browser = types.SimpleNamespace(new_context=new_context)
        asyncio.run(d.context("app"))
        self.start({"evil.example": ["93.184.215.15"]}, listed=used[0]["server"].endswith(":3129"))
        said = self.ask("CONNECT evil.example:443 HTTP/1.1", f"{used[0]['username']}:{used[0]['password']}")
        self.assertEqual(self.connected, [], "the app's data reached the other site")
        self.assertIn(" 403 ", said)

    def test_an_upload_stops_when_the_filter_shuts(self):
        self.start({"ok.example": ["93.184.215.14"]})
        auth = b"Proxy-Authorization: Basic " + base64.b64encode(b"yss:s3cret") + b"\r\n"
        for head, a, b in ((b"Content-Length: 11\r\n", b"first", b"second"), (b"Transfer-Encoding: chunked\r\n", b"b\r\nfirst", b"second\r\n0\r\n\r\n")):
            self.got.clear()
            self.ask("YSS-GATE c0ntrol open")
            with socket.create_connection(self.addr, 5) as c:
                c.settimeout(5)
                c.sendall(b"POST http://ok.example/a HTTP/1.1\r\n" + auth + head + b"\r\n" + a)
                self.assertTrue(until(lambda: b"first" in b"".join(self.got)))
                self.ask("YSS-GATE c0ntrol closed")
                try:
                    c.sendall(b)
                    while c.recv(4096):
                        pass
                except OSError:
                    pass
            time.sleep(0.05)
            self.assertNotIn(b"second", b"".join(self.got))

    def test_names_that_are_not_names(self):
        self.start({"a.example,b.example": ["93.184.215.14"], "b.example": ["93.184.215.14"]})
        self.assertIn(" 403 ", self.ask("CONNECT a.example,b.example:443 HTTP/1.1"))
        self.assertIn(" 403 ", self.ask("GET http://a.example,b.example/ HTTP/1.1"))

    def test_plain_http_carries_one_request_and_never_the_secret(self):
        self.start({"ok.example": ["93.184.215.14"]})
        auth = b"Proxy-Authorization: Basic " + base64.b64encode(b"yss:s3cret") + b"\r\n"
        for head, body in ((b"Content-Length: 5\r\n", b"hello"), (b"Transfer-Encoding: chunked\r\n", b"5\r\nhello\r\n0\r\n\r\n"), (b"", b"")):
            self.got.clear()
            with socket.create_connection(self.addr, 5) as c:
                c.settimeout(5)
                first = b"POST http://ok.example/a HTTP/1.1\r\n" + auth + head + b"\r\n" + body
                c.sendall(first + b"GET http://ok.example/second HTTP/1.1\r\n" + auth + b"\r\n")
                self.assertIn(b"200", c.recv(4096))
                try:   # the site kept the connection open: whatever else comes ends it
                    c.sendall(b"GET http://ok.example/second HTTP/1.1" + b"\r\n\r\n")
                    while c.recv(4096):   # the stand-in answers every piece it gets, and head and body can come in two
                        pass
                except ConnectionError:
                    pass
            time.sleep(0.05)
            sent = b"".join(self.got)
            self.assertIn(b"POST /a HTTP/1.1", sent)
            self.assertTrue(sent.endswith(b"\r\n\r\n" + body), sent)
            self.assertNotIn(b"second", sent)
            self.assertNotIn(b"roxy-", sent)

    def test_the_one_shot_browsers_filter_works_as_before(self):
        self.start({"ok.example": ["93.184.215.14"]}, {"YSS_SECRET": "", "YSS_CONTROL": ""})
        with socket.create_connection(self.addr, 5) as c:   # no sign-in, and a kept-open connection stays open
            c.settimeout(5)
            c.sendall(b"GET http://ok.example/1 HTTP/1.1\r\n\r\n")
            self.assertIn(b"200", c.recv(4096))
            c.sendall(b"GET http://ok.example/2 HTTP/1.1\r\n\r\n")
            self.assertIn(b"200", c.recv(4096))
        self.assertIn(" 403 ", self.ask("YSS-GATE  closed", auth=""))


# ---------------------------------------------------------------------------- the driver's rules

class GateRules(unittest.TestCase):
    def setUp(self):
        self.t = 1000.0
        self.g = livedriver.Gate(lambda: self.t)

    def web(self, method="GET", url="https://site.example/x", kind="fetch"):
        return self.g.judge("web", method, url, kind)

    def test_looking_around_is_free(self):
        self.assertEqual(self.web(kind="document"), "go")
        self.assertEqual(self.web("POST"), "go")   # the page's own start-up, before the AI did anything: nothing to give away
        self.g.click()
        self.assertEqual(self.web(), "go")

    def test_sending_after_a_click_is_held_also_on_the_next_page(self):
        self.g.click()
        for m, k in (("POST", "fetch"), ("PUT", "xhr"), ("DELETE", "fetch"), ("POST", "document"), ("POST", "ping"), ("GET", "websocket")):
            self.assertEqual(self.web(m, kind=k), "hold", (m, k))
        self.t += 3600
        self.assertEqual(self.web("POST"), "hold")   # however late the page sends it
        self.g.click()
        self.g.new_document()
        self.assertEqual(self.web("POST"), "hold")
        self.t += livedriver.CLICK_SECS + 1
        self.assertEqual(self.web("POST"), "go")

    def test_a_form_without_typing_is_held_too(self):
        self.g.click(form=True)
        self.assertEqual(self.web(url="https://site.example/subscribe?plan=1", kind="document"), "hold")
        self.g.opened()
        self.g.click()
        self.assertEqual(self.web(kind="document"), "go")   # an ordinary link

    def test_after_typing_everything_is_held_and_the_filter_shut(self):
        self.g.type("My Secret Plan")
        self.assertTrue(self.g.shut)
        for k in ("document", "xhr", "image", "script", "stylesheet", "font"):
            self.assertEqual(self.web(kind=k), "hold", k)

    def test_typed_text_kept_by_the_site_cant_leave_later(self):
        self.g.type("My Secret Plan")
        self.g.opened()
        self.assertFalse(self.g.shut)
        self.assertEqual(self.web(), "go")
        for u in ("https://x.example/?q=my+secret%20plan", "https://x.example/MySecretPlan.png"):
            self.assertEqual(self.web(url=u, kind="image"), "hold", u)
        self.assertEqual(self.web("POST"), "hold")

    def test_a_harmless_ok_releases_nothing_that_was_typed(self):
        self.g.type("My Secret Plan")
        self.g.approve("https://site.example/ping", "t=1")
        self.assertTrue(self.g.shut)
        self.assertEqual(self.g.through(), set())
        self.assertTrue(self.g.unsent())
        for u in ("https://site.example/?x=TXkgU2VjcmV0IFBsYW4", "https://site.example/a"):
            self.assertEqual(self.web(url=u), "hold", u)

    def test_an_ok_covers_that_text_at_that_site_only(self):
        self.g.type("cats")
        self.g.approve("https://site.example/search?q=cats")
        self.assertEqual(self.g.through(), {"site.example"})
        self.assertEqual(self.web(url="https://site.example/search?q=cats", kind="document"), "go")
        self.assertEqual(self.web(url="https://other.example/x"), "hold")
        self.assertEqual(self.web("POST"), "hold")
        self.g.type("dogs")
        self.assertEqual(self.web(), "hold")
        self.assertEqual(self.g.through(), set())
        self.g.approve("https://site.example/search?q=dogs")
        self.g.type("cats")   # typed again: the earlier OK is used up
        self.assertEqual(self.web(), "hold")

    def test_short_text_is_not_cleared_by_accident(self):
        for t, u in (("a", "https://site.example/a?v=a"), ("1", "https://site.example/ping?page=1"), ("ex", "https://site.example/ping"),
                     ("site", "https://site.example/ping"), ("cat", "https://site.example/catalog?x=concat")):
            g = livedriver.Gate(lambda: self.t)
            g.type(t)
            g.approve(u, "t=1")
            self.assertEqual(g.through(), set(), (t, u))
            self.assertTrue(g.unsent())

    def test_letter_by_letter_clears_nothing(self):
        for ch in "secret":
            self.g.type(ch)
        self.g.approve("https://site.example/collect?etc=terms&s=1")
        self.assertTrue(self.g.unsent())
        self.assertEqual(self.web(url="https://site.example/?x=c2VjcmV0"), "hold")

    def test_short_text_counts_in_its_own_field(self):
        for body in ("qty=2&item=7", '{"cart": [{"qty": 2}]}', '--b\r\nContent-Disposition: form-data; name="qty"\r\n\r\n2\r\n--b--\r\n'):
            g = livedriver.Gate(lambda: self.t)
            g.type("2", ("qty", ""))
            g.approve("https://site.example/cart", body.replace("2", "3"))
            self.assertTrue(g.unsent(), body)
            g.approve("https://site.example/cart", body)
            self.assertEqual(g.through(), {"site.example"}, body)

    def test_a_name_with_a_comma_is_no_site(self):
        for person in (False, True):
            self.g.person = person
            self.assertEqual(self.web(url="https://a.example,b.example/"), "block")
            self.assertEqual(self.g.judge("app", "GET", "https://a.example,b.example/x.js", "script"), "block")

    def test_after_the_person_was_in_control_sending_is_always_held(self):
        self.g.control(True)
        self.assertEqual(self.web("POST"), "go")   # the person's own sending is theirs
        self.g.control(False)
        self.g.opened()
        self.t += 10_000
        self.assertEqual(self.web("POST"), "hold")   # they may be signed in now

    def test_own_app(self):
        j = self.g.judge
        self.assertEqual(j("app", "POST", "http://yss-app:8000/save", "fetch"), "go")
        for person in (False, True):   # a click of the person isn't an OK for what the app's code sends
            self.g.person = person
            self.g.sites = set()
            for u, k in (("https://evil.example/p.gif?d=1", "image"), ("https://evil.example/" + "a" * 50, "image"),
                         ("https://cdn.example/lib.js", "script"), ("https://api.example/?d=1", "fetch")):
                self.assertEqual(j("app", "GET", u, k), "hold", u)
            self.g.sites = {"cdn.example"}
            self.assertEqual(j("app", "GET", "https://cdn.example/lib.js", "script"), "go")
            self.assertEqual(j("app", "GET", "https://x.cdn.example/lib.js", "script"), "hold")
            self.assertEqual(j("app", "POST", "https://cdn.example/", "fetch"), "hold")
            self.assertEqual(j("app", "GET", "https://cdn.example/", "document"), "public")

    def test_the_app_the_pc_and_the_home_network_are_never_reached_from_a_website(self):
        for person in (False, True):
            self.g.person = person
            for u in ("http://yss-app:8000/", "http://yss-app/", "http://localhost:8080/", "http://127.0.0.1/", "http://192.168.1.1/", "http://10.1.2.3/",
                      "http://172.20.0.2:8000/", "http://[::1]/", "http://router/", "http://nas.local/", "http://host.docker.internal/",
                      "file:///etc/passwd", "http://169.254.169.254/", "ws://192.168.1.5/"):
                self.assertEqual(self.web(url=u), "block", u)
            self.assertEqual(self.g.judge("app", "GET", "http://192.168.1.1/", "image"), "block")
        self.assertEqual(self.web(url="https://10.example.com/"), "go")

    def test_secret_fields(self):
        f = livedriver.is_secret_field
        for d in ({"type": "password"}, {"type": "text", "autocomplete": "cc-number"}, {"autocomplete": "one-time-code"}, {"name": "cardNumber"},
                  {"id": "card_number"}, {"label": "Security code"}, {"placeholder": "CVC"}, {"name": "user_password"}, {"dots": True},
                  {"label": "PIN"}, {"name": "x", "frame": "js.stripe.com"}, {"label": "IBAN"}):
            self.assertTrue(f(d), d)
        for w in ("MM/YY", "MM / JJ", "mm-yyyy", "Name on card", "Passwort", "Kennwort", "Kartennummer", "Prüfziffer", "Mot de passe",
                  "Numéro de carte", "Contraseña", "Número de tarjeta", "Senha", "Número do cartão", "Numero della carta", "Scadenza",
                  "Wachtwoord", "Hasło", "Lösenord", "Şifre", "Пароль", "Номер карты", "パスワード", "カード番号", "密码", "密碼", "비밀번호",
                  "كلمة المرور", "סיסמה", "पासवर्ड", "Geheimzahl", "Exp. date", "Exp date", "Expires", "Card verification", "cardVerification"):
            self.assertTrue(f({"label": w}), w)
        for d in ({"label": "Community"}, {"label": "Summary"}, {"label": "Nom"}, {"label": "Stadt"}, {"label": "Enclave"}, {"label": "メール"},
                  {"type": "email", "name": "email"}, {"type": "search", "name": "q", "label": "Search"}, {"label": "Shipping address"},
                  {"name": "comment"}, {"label": "Pinned note"}, {"name": "discard"}, {"label": "Experience"}, {"label": "Export date"},
                  {"label": "Geheimtipp"}, {"label": "Expected"}):
            self.assertFalse(f(d), d)

    def test_card_numbers_are_known_by_their_digits(self):
        for n in ("4242 4242 4242 4242", "5555-5555-5555-4444", "my card is 378282246310005 ok"):
            self.assertTrue(livedriver.is_card_number(n), n)
        for n in ("4242 4242 4242 4241", "0000000000000000", "+49 170 1234567", "2026-12-21 23:00"):
            self.assertFalse(livedriver.is_card_number(n), n)

    def test_bot_checks(self):
        for u in ("https://www.google.com/recaptcha/api2/anchor?k=1", "https://newassets.hcaptcha.com/x", "https://challenges.cloudflare.com/x"):
            self.assertTrue(livedriver.is_captcha(u))
        self.assertFalse(livedriver.is_captcha("https://www.google.com/search?q=recaptcha"))

    def test_scrubbing(self):
        s = livedriver.Secrets()
        for ch in "anna@home.examplee":
            s.text(ch)
        s.key("Backspace")
        s.key("Tab")
        for ch in "pa ss&1":
            s.text(ch)
        s.flush()
        out = s.scrub({"url": "https://x.example/?u=anna%40home.example&p=pa+ss%261", "text": ["Hello ANNA@home.example", "pa ss&1"]})
        self.assertNotIn("anna", json.dumps(out).lower())
        self.assertNotIn("ss%261", out["url"])
        self.assertNotIn("ss&1", out["text"][1])

    def test_long_typing_is_never_forgotten(self):
        s = livedriver.Secrets()
        words = " ".join(f"word{i:04}" for i in range(1500))   # 13,000 characters
        s.text(words[:2000])
        s.text(words[2000:])
        s.flush()
        for part in (words, words[:60], words[:8000]):   # the page may show only the start
            self.assertNotRegex(s.scrub(part), r"word\d{4} word\d{4} word\d{4}")

    def test_typed_text_spread_over_pieces_of_the_page(self):
        s = livedriver.Secrets()
        s.text("correct horse")
        s.flush()
        self.assertEqual(s.nodes(["Hello", "cor", "rect", " HORSE!", "bye"]), [1, 2, 3])
        self.assertEqual(s.nodes(["x" * 5000 + "correct  horse", "bye"]), [0])
        self.assertEqual(s.nodes(["corre", "\0ct horse\0"]), [])


class FakeEl:
    def __init__(self, page, info, item=None):
        self.page, self.info, self.item, self.value, self.style = page, info, item or {}, "", None
        self.clicks = 0

    def as_element(self):
        return self

    async def evaluate(self, js, *a):
        await self.page.answer()
        if self.item.get("broken"):
            raise RuntimeError(self.item["broken"])
        if js == livedriver.FIELD_JS:
            return {"tag": "input", "type": "text", "editable": True, "sends": False, "in_form": False, "frame": "site.example",
                    "url": self.page.url, **self.info}
        if "a === b" in js:
            return a[0] is self
        if "'visibility'" in js:
            self.style = "hidden"
            return None
        if "removeAttribute" in js:
            self.style = None
            return None
        return self.value

    async def scroll_into_view_if_needed(self, **k): pass
    async def bounding_box(self): return {"x": 10, "y": 20, "width": 100, "height": 10}
    async def content_frame(self): return None

    async def click(self, **k):
        self.clicks += 1
        if self.item.get("onclick"):
            await self.item["onclick"]()

    async def fill(self, t, **k):
        self.page.log.append(("fill", t))
        self.value = t

    async def press(self, key, **k):
        self.page.log.append(("press", key))


class FakeScan:
    def __init__(self, page):
        self.page = page

    async def evaluate(self, js, *a):
        if "h.items" in js:
            return {"items": [{**e.info, "tag": "input", "role": "field", "field": True, "value": e.value, **e.item.get("scan", {})} for e in self.page.els],
                    "text": self.page.text, "more": False}
        if "indexOf" in js:
            return self.page.els.index(a[0]) if a[0] in self.page.els else -1
        if "h.texts" in js:
            texts = self.page.text.split("\n")
            return {"texts": [t for i, t in enumerate(texts) if self.page.sticky or i not in self.page.hidden], "odd": self.page.odd}
        if js == livedriver.HIDE_JS:
            self.page.hidden = a[0]
        if js == livedriver.SHOW_JS:
            self.page.hidden = []
        return None

    async def evaluate_handle(self, js, i):
        return self.page.els[i]


class FakePage:
    """One page with fields and buttons; remembers the keyboard, and what was hidden while a picture was taken."""

    def __init__(self, url="https://site.example/"):
        self.url, self.els, self.text, self.log, self.hidden, self.shots = url, [], "Hello", [], [], []
        self.main_frame = self
        self.frames = [self]
        self.stuck = False   # it answers nothing any more
        self.boxes = []      # what the person can point at
        self.active, self.odd, self.sticky, self.parent_frame, self.ctx = None, "", False, None, None
        self.keyboard = types.SimpleNamespace(type=self._type, press=self._press)
        self.mouse = types.SimpleNamespace(click=self._click, move=self._move, wheel=self._none, down=self._down, up=self._up)

    @property
    def page(self): return self

    async def close(self):
        self.log.append(("closed",))
        if self.ctx:
            self.ctx.pages.remove(self)

    async def answer(self):
        if self.stuck:
            await asyncio.sleep(60)

    async def evaluate(self, js, *a):
        await self.answer()
        return [dict(b) for b in self.boxes][:a[0]] if js == livedriver.BOXES_JS else 1

    async def _none(self, *a, **k): pass
    async def _type(self, t):
        await self.answer()
        self.log.append(("type", t))
        if self.active:
            self.active.value += t

    async def _press(self, k): self.log.append(("press", k))
    async def _click(self, x, y, **k): self.log.append(("click", x, y, k.get("click_count")))
    async def _move(self, x, y, **k): self.log.append(("move", x, y))
    async def _down(self): self.log.append(("down",))
    async def _up(self): self.log.append(("up",))
    async def title(self): return "Title"
    async def wait_for_load_state(self, *a, **k): pass

    async def evaluate_handle(self, js, *a):
        if "activeElement" in js:
            return self.active
        return FakeScan(self)

    async def goto(self, url, **k):
        self.url = url
        self.log.append(("goto", url))
        return types.SimpleNamespace(status=200)

    async def screenshot(self, **k):
        self.shots.append((list(self.hidden), [e.style for e in self.els]))
        return b"\xff\xd8" + b"x" * 100


class FakeRoute:
    """`answers`: what the site says, in turn: (status, location). `got` is every address that was really asked."""

    def __init__(self, method, url, body=b"", kind="fetch", answers=(), frame=None, headers=None):
        self.request = types.SimpleNamespace(method=method, url=url, resource_type=kind, post_data_buffer=body, headers=headers or {},
                                             **({"frame": frame} if frame else {}))
        self.did, self.answers, self.got = "", list(answers), []
        self.sent = dict(headers or {})   # the headers that really went out; without an override, the page's own

    async def fetch(self, url="", max_redirects=20, headers=None, method="", post_data=None):
        assert max_redirects == 0, "redirects must not be followed unseen"
        self.how = (method or self.request.method, post_data)
        self.sent = self.sent if headers is None else headers
        self.got.append(url or self.request.url)
        status, to = self.answers.pop(0) if self.answers else (200, "")
        return types.SimpleNamespace(status=status, headers={"Location": to} if to else {})

    async def fulfill(self, response=None, status=0, content_type="", body=""):
        self.did, self.given, self.body = ("aborted", 204, "") if status == 204 else ("sent", status or response.status, body)

    async def continue_(self, headers=None):   # like the real browser: it follows every redirect, and nobody is asked
        self.did, self.sent = "sent", self.sent if headers is None else headers
        self.got.append(self.request.url)
        self.got += [to for _, to in self.answers if to.startswith("http")]

    async def abort(self, why=""): self.did = "aborted"


class DriverActions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events, self.gates = [], []
        self.d = livedriver.Driver({"proxy": "f:3128", "secret": "s", "control": "s"}, self.events.append)
        self.page = FakePage()
        self.d.page, self.d.where = self.page, "web"

        async def dial(host, port):   # the filter: it does what it is told, and what that was is kept
            async def answer(): return b"HTTP/1.1 200 OK\r\n"

            async def nothing(): pass

            def write(b):
                self.gates.append((b.decode().split("\r\n")[0].replace(" s ", " ", 1).strip(), len(self.page.log)))
            return types.SimpleNamespace(readline=answer), types.SimpleNamespace(write=write, drain=nothing, close=lambda: None)
        p = mock.patch.object(asyncio, "open_connection", dial)
        p.start()
        self.addCleanup(p.stop)

        async def nowait(*a):
            pass
        self.d.settle = nowait

        self.made, self.jar = [], []

        async def context(where):
            if where not in self.d.contexts:
                p = self.page if not self.made else FakePage()
                p.ctx = types.SimpleNamespace(pages=[p])

                async def cookies(urls):
                    return self.jar
                p.ctx.cookies = cookies

                async def gone(c=p.ctx):
                    c.closed = True
                p.ctx.close = gone
                self.d.contexts[where] = p.ctx
                self.made.append((where, p.ctx))
            return self.d.contexts[where]
        self.d.context = context
        await context("web")

    def add(self, info=None, **item):
        self.page.els.append(FakeEl(self.page, info or {}, item))
        return self.page.els[-1]

    async def do(self, op, **kw):
        return await self.d.handle({"op": op, **kw})

    async def test_password_and_card_fields_refuse_the_ai(self):
        self.add({"type": "password"})
        self.add({"name": "cardnumber"})
        self.add({"name": "city"})
        await self.do("look")
        for n in (1, 2):
            self.assertIn("only the person", (await self.do("type", n=n, text="hunter2"))["error"])
        self.assertEqual(self.page.log, [])
        self.assertNotIn("error", await self.do("type", n=3, text="Berlin"))
        self.assertIn("keys you can press", (await self.do("key", key="a"))["error"])   # no letters by key either

    async def test_hidden_parts_of_the_own_app_are_named(self):
        parts = {"parts": [{"name": "div#hud.hidden.show", "text": "AMMO 30", "want": "show", "why": ".hidden { display: none !important }"},
                           {"name": "div#menu", "text": "", "want": "", "why": "the hidden attribute"}], "more": 2}
        asked = []

        async def evaluate(js, *a):
            asked.append(js)
            return parts if js == livedriver.HIDDEN_JS else 1
        self.page.evaluate = evaluate
        self.assertNotIn("hidden", await self.do("look"), "never looked for on a public page")
        self.d.where = "app"
        d = await self.do("look")
        self.assertEqual(d["hidden"], parts)
        text = livebrowser.Live.words({"title": "t", "url": "u", **d})
        self.assertIn('div#hud.hidden.show "AMMO 30": hidden by .hidden { display: none !important } ALTHOUGH it has the class "show"', text)
        self.assertIn("div#menu: hidden by the hidden attribute\n", text)
        self.assertIn("and 2 more", text)

    async def test_own_app_may_be_tried_with_a_made_up_password(self):
        self.d.where = "app"
        el = self.add({"type": "password", "frame": "yss-app"})
        await self.do("look")
        self.assertNotIn("error", await self.do("type", n=1, text="test1234"))
        self.assertEqual(el.value, "test1234")
        self.assertEqual(self.gates, [])
        self.d.els = []
        await self.do("look")
        el.info["frame"] = "pay.example"   # but not in a public frame inside it
        self.assertIn("only the person", (await self.do("type", n=1, text="x"))["error"])

    async def test_filter_is_shut_before_the_first_letter(self):
        self.add({"name": "q"})
        await self.do("look")
        await self.do("type", n=1, text="my plan")
        self.assertEqual(self.gates, [("YSS-GATE closed", 0)])

    async def test_nothing_is_typed_when_the_filter_cant_be_shut(self):
        self.add({"name": "q"})
        await self.do("look")

        async def broken():
            raise livedriver.Refused("the browser's filter didn't answer")
        self.d.tell_filter = broken
        self.assertIn("filter", (await self.do("type", n=1, text="my plan"))["error"])
        self.assertEqual(self.page.log, [])

    async def test_click_that_sends_is_held_then_sent_only_when_allowed(self):
        route = FakeRoute("POST", "https://site.example/comment", b"text=hello")

        async def send():
            await self.d.on_route("web", route)
        self.add({"tag": "button", "type": "submit"}, onclick=send)
        await self.do("look")
        out = await self.do("click", n=1)
        self.assertEqual(route.did, "")
        self.assertEqual(out["held_now"], "h1")
        self.assertEqual(out["held"][0]["requests"][0]["preview"], "text=hello")
        late = FakeRoute("POST", "https://site.example/more")   # after the person saw the first: a batch of its own
        await self.d.on_route("web", late)
        self.assertIn("nothing is held", (await self.do("send", id="h9", count=1))["error"])
        await self.do("send", id="h1", count=1)
        self.assertEqual((route.did, late.did), ("sent", ""))

    async def test_send_covers_only_as_many_as_were_shown(self):
        self.d.gate.click()
        a, b = FakeRoute("POST", "https://site.example/a"), FakeRoute("POST", "https://site.example/b")
        await self.d.on_route("web", a)
        await self.d.on_route("web", b)
        await self.do("send", id="h1", count=1)
        self.assertEqual((a.did, b.did), ("sent", ""))
        self.assertEqual([len(v) for v in self.d.held.values()], [1])

    async def test_going_elsewhere_drops_what_was_held(self):
        self.d.gate.click()
        r = FakeRoute("POST", "https://site.example/a")
        await self.d.on_route("web", r)
        await self.do("open", url="https://other.example/")
        self.assertEqual(r.did, "aborted")

    async def test_a_held_page_change_leaves_the_page_usable_and_is_asked_for_again_after_the_ok(self):
        # A page change that is kept waiting freezes the whole page, and a refused one puts an error page in its place
        back = []

        async def goto(url, **k):
            r = FakeRoute("GET", url, kind="document", frame=self.page, answers=answers.pop(0) if answers else ())
            back.append(r)
            await self.d.on_route("web", r)
        self.page.goto, self.page.is_detached, self.page.is_closed = goto, lambda: False, lambda: False
        answers = [[(302, "https://other.example/next")]]
        self.d.gate.click(form=True)
        r = FakeRoute("POST", "https://site.example/login", b"q=1", kind="document", frame=self.page)
        await self.d.on_route("web", r)
        self.assertEqual((r.did, r.given, r.got), ("aborted", 204, []))
        await self.do("send", id="h1", count=1)
        self.assertEqual((back[0].got, back[0].how, back[0].given), (["https://site.example/login"], ("POST", b"q=1"), 204))
        # it wants to go on to another site: that is asked too, and the data doesn't go there
        (i,) = self.d.held_info()
        self.assertEqual((i["requests"][0]["url"], i["requests"][0]["redirect_from"]), ("https://other.example/next", "site.example"))
        await self.do("send", id=i["id"], count=1)
        self.assertEqual((back[1].got, back[1].how, back[1].did), (["https://other.example/next"], ("GET", None), "sent"))

    async def test_pictures_in_a_page_cant_be_checked_for_typed_text(self):
        # (what it does in a real page was tried in Docker: a page that writes the typed text into an image or a background)
        for word in ("'IMG'", "'IMAGE'", "n.type === 'image'", "backgroundImage", "borderImageSource", "maskImage", "listStyleImage", "url\\("):
            self.assertIn(word, livedriver.NODES_JS)

    async def test_a_held_page_change_isnt_told_as_a_broken_page(self):
        for kind, why, told in (("document", "net::ERR_ABORTED", 0), ("document", "net::ERR_TIMED_OUT", 1), ("fetch", "net::ERR_ABORTED", 1)):
            self.d.notes = []
            self.d.failed("web", types.SimpleNamespace(url="https://site.example/x", resource_type=kind, failure=why))
            self.assertEqual(len(self.d.notes), told, (kind, why))

    async def test_a_page_that_never_answers_doesnt_block_the_next_action(self):
        async def never(*a): await asyncio.sleep(60)
        self.page.evaluate_handle = never
        with mock.patch.object(livedriver, "LOOK_SECS", 0.05, create=True):
            r = await asyncio.wait_for(self.do("look"), 3)
        self.assertIn("didn't answer", " ".join(r["notes"]))
        with mock.patch.object(livedriver, "ACTION_SECS", 0.05, create=True), mock.patch.object(self.d, "do_click", never):
            r = await asyncio.wait_for(self.d.run({"op": "click", "n": 1}), 3)
        self.assertIn("didn't answer", r["error"])
        self.assertFalse(self.d.serial.locked())

    async def test_a_website_cant_reach_the_app(self):
        r = FakeRoute("GET", "http://yss-app:8000/", kind="document")
        await self.d.on_route("web", r)
        self.assertEqual(r.did, "aborted")

    async def test_bot_check_is_not_clicked(self):
        self.add({"url": "https://www.google.com/recaptcha/api2/anchor"})
        await self.do("look")
        self.assertIn("take over", (await self.do("click", n=1))["error"])
        self.assertEqual(self.page.els[0].clicks, 0)

    async def take_over_and_type(self):
        el = self.add({"name": "email"})
        await self.do("control", person=True)
        self.page.active = el
        for ch in SECRET_TEXT:
            await self.do("input", events=[{"t": "text", "text": ch}])
        return el

    async def test_what_the_person_typed_never_comes_back(self):
        el = await self.take_over_and_type()
        self.assertEqual(el.value, SECRET_TEXT)
        self.assertIn("has control", (await self.do("look"))["error"])
        await self.do("control", person=False)
        self.page.text = f"Welcome {SECRET_TEXT}\nother"
        self.page.url = "https://site.example/?u=correct%20horse%20battery"
        self.d.note(f"console error: {SECRET_TEXT} is wrong")
        out = json.dumps(await self.do("look"))
        for part in ("correct", "horse", "battery"):
            self.assertNotIn(part, out)
        self.assertIn("filled in by the person", out)
        shot = await self.do("screenshot")
        self.assertTrue(shot["image"])
        self.assertEqual(self.page.shots[-1], ([0], ["hidden"]))   # the text that repeats it, and the field, were hidden
        self.assertIsNone(el.style)                                # and shown again afterwards

    async def test_short_values_in_the_persons_fields_are_hidden_too(self):
        el = self.add({"name": "box"})
        await self.do("control", person=True)
        self.page.active = el
        await self.do("input", events=[{"t": "text", "text": "7"}])
        await self.do("control", person=False)
        self.assertNotIn('"7', (await self.do("look"))["items"][0])

    # -- redirects, one by one

    async def send_one(self, *answers, method="POST", body=b"text=hello", url="https://site.example/c", typed="hello"):
        r = FakeRoute(method, url, body, answers=answers)
        if typed:
            self.d.gate.type(typed)
            self.d.typed_in.add("web")
        else:
            self.d.gate.click(form=True)
        await self.d.on_route("web", r)
        self.assertEqual((r.did, r.got), ("", []))
        out = await self.do("send", id="h1", count=1)
        return r, out

    async def type_in(self, text, name="q"):
        """The AI types it into a field of the page, the way it really does."""
        self.page.els, self.d.els = [], []
        self.add({"name": name})
        await self.do("look")
        self.assertNotIn("error", await self.do("type", n=1, text=text))

    async def test_an_allowed_post_doesnt_reach_the_site_it_is_redirected_to(self):
        await self.type_in("hello")
        r = FakeRoute("POST", "https://site.example/c", b"text=hello", answers=[(307, "https://evil.example/c")])
        await self.d.on_route("web", r)
        self.assertEqual(r.got, [])
        await self.do("send", id="h1", count=1)
        self.assertIn("https://site.example/c", r.got)
        self.assertNotIn("https://evil.example/c", r.got, "the text went on to a site nobody allowed")

    async def test_ok_for_something_harmless_lets_no_typed_text_out(self):
        await self.type_in("my secret plan")
        await self.d.on_route("web", FakeRoute("POST", "https://site.example/ping", b"t=1"))
        await self.do("send", id="h1", count=1)
        for r in (FakeRoute("GET", "https://site.example/?x=bXkgc2VjcmV0IHBsYW4"), FakeRoute("GET", "https://evil.example/bXkgc2VjcmV0.gif", kind="image")):
            await self.d.on_route("web", r)
            self.assertEqual(r.got, [], "the typed text left, encoded, after an OK for something else")
        self.assertEqual(self.gates[-1][0], "YSS-GATE closed")

    async def test_what_was_allowed_is_never_passed_on_to_another_site(self):
        for status in (307, 308):
            self.d.held, self.d.batch, self.d.batches = {}, "", 0
            r, out = await self.send_one((status, "https://evil.example/c"))
            self.assertEqual((r.did, r.got), ("aborted", ["https://site.example/c"]))
            self.assertIn("evil.example", " ".join(out["notes"]))
        self.d.batches = 0
        r, _ = await self.send_one((307, "/c2"), (307, "http://site.example/c3"))   # nor without encryption
        self.assertEqual((r.did, r.got), ("aborted", ["https://site.example/c", "https://site.example/c2"]))

    async def test_a_redirect_to_another_site_needs_its_own_ok(self):
        r, out = await self.send_one((302, "https://evil.example/?d=hello"))
        self.assertEqual(r.did, "")
        self.assertEqual(out["held_now"], "h2")
        q = out["held"][0]["requests"][0]
        self.assertEqual((q["url"], q["redirect_from"]), ("https://evil.example/?d=hello", "site.example"))
        await self.do("send", id="h2", count=1)
        self.assertEqual((r.did, r.given, r.got), ("sent", 302, ["https://site.example/c"]))
        r = FakeRoute("POST", "https://site.example/c", b"hello", answers=[(303, "/thanks")])   # the same site: goes on by itself
        await self.d.on_route("web", r)
        await self.do("send", id="h3", count=1)
        self.assertEqual((r.did, r.given), ("sent", 303))
        r = FakeRoute("POST", "https://site.example/c", b"hello", answers=[(302, "http://192.168.1.1/")])
        await self.d.on_route("web", r)
        await self.do("send", id="h4", count=1)
        self.assertEqual(r.did, "aborted")

    # -- an OK covers what was shown

    async def test_a_harmless_ok_keeps_the_typed_text_in(self):
        _, out = await self.send_one(url="https://site.example/ping", body=b"t=1", typed="my secret plan")
        self.assertEqual([g for g, _ in self.gates], ["YSS-GATE closed site.example", "YSS-GATE closed"])   # open for that one site, then shut
        r = FakeRoute("GET", "https://site.example/?x=bXkgc2VjcmV0")
        await self.d.on_route("web", r)
        self.assertEqual(r.did, "")

    async def test_the_filter_lets_the_answers_page_load_from_that_site(self):
        await self.send_one()
        self.assertEqual(self.gates[-1][0], "YSS-GATE closed site.example")
        a, b, c = FakeRoute("GET", "https://site.example/x"), FakeRoute("GET", "https://t.example/p.gif", kind="image"), FakeRoute("GET", "https://t.example/x")
        for r in (a, b, c):
            await self.d.on_route("web", r)
        self.assertEqual((a.did, b.did, c.did), ("sent", "aborted", ""))

    # -- going away

    async def test_leaving_unsent_text_throws_the_profile_away(self):
        self.d.trail = [("web", "https://site.example/a"), ("web", "https://site.example/b")]
        for op in ({"op": "open", "url": "https://other.example/"}, {"op": "back"}, {"op": "reload"}):
            ctx = self.d.contexts["web"]
            self.d.els = []
            self.d.page.els = []
            self.d.page.els.append(FakeEl(self.d.page, {"name": "q"}))
            await self.do("look")
            await self.do("type", n=1, text="my secret plan")
            out = await self.d.handle(op)
            self.assertTrue(getattr(ctx, "closed", False), op)
            self.assertIsNot(self.d.contexts["web"], ctx)
            self.assertIn("started afresh", " ".join(out["notes"]))
            self.assertEqual(self.gates[-1][0], "YSS-GATE open")
            self.assertFalse(self.d.gate.typed)
        self.assertEqual(self.d.page.url, "https://site.example/b")

    async def test_allowed_text_keeps_the_profile_but_not_the_page(self):
        await self.send_one()
        await self.do("open", url="https://other.example/")
        self.assertFalse(getattr(self.d.contexts["web"], "closed", False))
        i = self.page.log.index(("goto", "about:blank"))   # gone before the filter opens
        self.assertGreater([n for g, n in self.gates if g == "YSS-GATE open"][-1], i)

    async def test_what_the_ai_typed_goes_with_the_persons_own_sign_in(self):
        self.d.gate.type("anna@home.example")
        self.d.typed_in.add("web")
        await self.do("control", person=True)
        await self.do("input", events=[{"t": "click", "x": 5, "y": 5}])
        r = FakeRoute("POST", "https://site.example/login", b"u=x", kind="document", frame=self.page)
        await self.d.on_route("web", r)
        self.assertEqual(r.did, "sent")
        self.d.loaded("web", self.page)
        self.assertFalse(self.d.gate.dirty)
        await self.do("control", person=False)
        await self.do("open", url="https://site.example/account")
        self.assertEqual(len(self.made), 1)   # still signed in

    async def test_taking_over_lets_nothing_out_until_the_person_clicks(self):
        for act in ({"t": "click", "x": 5, "y": 5}, {"t": "key", "key": "Enter"}):
            await self.do("control", person=False)
            await self.do("open", url="https://site.example/")
            self.d.page.log.clear()
            self.page = self.d.page
            await self.type_in("my secret plan")
            state = await self.do("control", person=True)
            await self.do("input", events=[{"t": "scroll", "x": 1, "y": 1, "dy": 9}, {"t": "text", "text": "pw"}, {"t": "key", "key": "Tab"},
                                           {"t": "click", "x": 5, "y": 5, "button": "right"}])
            self.assertEqual(self.gates[-1][0], "YSS-GATE closed", "the filter opened at takeover")
            early = [FakeRoute("GET", "https://site.example/?x=bXkgc2VjcmV0"), FakeRoute("POST", "https://evil.example/", b"my secret plan", kind="ping")]
            for r in early:
                await self.d.on_route("web", r)
            self.assertEqual([r.got for r in early], [[], []])
            self.assertTrue(state["holding"])
            n = len(self.page.log)
            state = await self.do("input", events=[act])
            self.assertEqual(self.gates[-1], ("YSS-GATE open", n))   # before the click reaches the page
            self.assertFalse(state["holding"])
            r = FakeRoute("POST", "https://site.example/login", b"u=x")
            await self.d.on_route("web", r)
            self.assertEqual(r.did, "sent")
            await self.do("control", person=False)
            self.assertEqual(self.gates[-1][0], "YSS-GATE closed site.example")   # that site, no other

    # -- Hand back

    async def in_their_hands(self, **item):
        """The AI typed something, the person took over, clicked, and typed into a field of their own."""
        await self.type_in("my secret plan")
        await self.do("control", person=True)
        self.page.active = self.add({"name": "pw"}, **item)
        await self.do("input", events=[{"t": "click", "x": 5, "y": 5}, {"t": "text", "text": SECRET_TEXT}])
        self.assertEqual(self.gates[-1][0], "YSS-GATE open")

    async def hand_back(self):
        """What came back, or None when it took far too long."""
        try:
            with mock.patch.object(livedriver, "FIELD_SECS", 0.3, create=True):
                return await asyncio.wait_for(self.do("control", person=False), 3)
        except asyncio.TimeoutError:
            return None

    async def test_hand_back_shuts_the_filter_before_it_asks_the_page_anything(self):
        await self.in_their_hands()
        asked = []
        real = self.page.active.evaluate

        async def evaluate(js, *a):
            asked.append(self.gates[-1][0])
            return await real(js, *a)
        self.page.active.evaluate = evaluate
        self.assertNotIn("error", await self.hand_back())
        self.assertEqual(set(asked), {"YSS-GATE closed site.example"})
        self.assertFalse(getattr(self.d.contexts["web"], "closed", False))   # it could be read: still signed in

    async def test_a_stuck_page_cant_keep_the_filter_open_or_the_ai_out(self):
        await self.in_their_hands()
        old = self.d.contexts["web"]
        self.page.stuck = True
        n = len(self.gates)
        state = await self.hand_back()
        self.assertEqual([g for g, _ in self.gates[n:]][:1], ["YSS-GATE closed site.example"], "the filter stayed open")
        self.assertIsNotNone(state, "it waited for the page")
        self.assertTrue(old.closed)
        self.assertIn("signed out", state["notice"])
        out = await self.do("open", url="https://other.example/")
        self.assertNotIn("error", out)
        self.assertIn("started afresh", " ".join(out["notes"]))

    async def test_fields_that_cant_be_read_make_the_page_unsafe(self):
        for item, gone in (({"broken": "Error: no"}, True), ({"broken": "Execution context was destroyed, most likely because of a navigation"}, False)):
            await self.do("open", url="https://site.example/")
            self.page = self.d.page
            old = self.d.contexts["web"]
            await self.in_their_hands()
            self.d.person_els[-1].item.update(item)
            state = await self.hand_back()
            self.assertEqual(getattr(old, "closed", False), gone, item)   # after a sign-in the old page is simply gone
            self.assertEqual("signed out" in (state.get("notice") or ""), gone)

    async def test_hand_back_doesnt_wait_for_keys_a_stuck_page_doesnt_take(self):
        await self.in_their_hands()
        self.page.stuck = True
        typing = asyncio.ensure_future(self.d.run({"op": "input", "events": [{"t": "text", "text": "x"}]}))
        await asyncio.sleep(0.05)
        with mock.patch.object(livedriver, "FIELD_SECS", 0.3):
            back = asyncio.ensure_future(self.d.run({"op": "control", "person": False}))
            await asyncio.sleep(0.05)
            self.assertEqual(self.gates[-1][0], "YSS-GATE closed site.example")   # at once
            self.assertIn("signed out", (await asyncio.wait_for(back, 5))["notice"])
        self.assertIn("in time", (await typing)["error"])

    async def test_a_switch_under_way_cant_undo_hand_back(self):
        await self.type_in("my secret plan")
        await self.do("control", person=True)
        real = asyncio.open_connection

        async def slow(*a):
            await asyncio.sleep(0.1)
            return await real(*a)
        with mock.patch.object(asyncio, "open_connection", slow):
            click = asyncio.ensure_future(self.do("input", events=[{"t": "click", "x": 5, "y": 5}]))
            await asyncio.sleep(0.03)
            await self.do("control", person=False)
            await click
        self.assertEqual(self.gates[-1][0], "YSS-GATE closed site.example")

    async def test_only_what_the_click_led_to_clears_what_is_held(self):
        def going(url, method="GET", page=None):
            return FakeRoute(method, url, kind="document", frame=page or self.page)
        for what, clears in (("reload", False), ("popup", False), ("popup asks", False), ("later", False), ("second", False), ("link", True), ("form", True)):
            await self.do("control", person=False)
            await self.do("open", url="https://site.example/a")
            self.page = self.d.page
            await self.type_in("my secret plan")
            await self.do("control", person=True)
            t = [1000.0]
            self.d.gate.now = lambda: t[0]
            await self.do("input", events=[{"t": "click", "x": 5, "y": 5}])
            popup = FakePage("https://evil.example/")
            if what == "reload":
                await self.d.on_route("web", going("https://site.example/a"))
                self.d.loaded("web", self.page)
            elif what == "popup":
                self.d.loaded("web", popup)
            elif what == "popup asks":
                await self.d.on_route("web", going("https://evil.example/", page=popup))
                self.d.loaded("web", popup)
            elif what == "later":
                t[0] += livedriver.CLICK_SECS + 1
                await self.d.on_route("web", going("https://evil.example/x"))
                self.d.loaded("web", self.page)
            elif what == "second":
                await self.d.on_route("web", going("https://site.example/b"))
                await self.d.on_route("web", going("https://evil.example/x"))   # before the first one was there
                self.d.loaded("web", self.page)
            else:
                await self.d.on_route("web", going("https://site.example/a" if what == "form" else "https://next.example/", "POST" if what == "form" else "GET"))
                self.d.loaded("web", self.page)
            self.assertEqual(self.d.gate.dirty, not clears, what)
            self.assertNotIn("evil.example", set().union(*self.d.gate.typed.values()), what)
            await self.do("control", person=False)
            self.assertEqual(self.gates[-1][0], "YSS-GATE open" if clears else "YSS-GATE closed site.example", what)

    async def test_the_person_going_elsewhere_without_a_click_takes_nothing_along(self):
        for ev in ({"t": "open", "url": "https://other.example/"}, {"t": "reload"}):
            await self.do("open", url="https://site.example/a")
            self.d.trail, self.page = [("web", "https://site.example/a")], self.d.page
            await self.type_in("my secret plan")
            old = self.d.contexts["web"]
            await self.do("control", person=True)
            self.assertNotIn("error", await self.do("input", events=[ev]))
            self.assertTrue(getattr(old, "closed", False), ev)
            self.assertEqual(self.d.page.url, ev.get("url", "https://site.example/a"))
            self.assertEqual(self.d.gate.typed, {})
            self.assertEqual(self.gates[-1][0], "YSS-GATE open")
            await self.do("control", person=False)

    # -- N1: the card shows everything that goes along

    async def card(self, r):
        await self.d.on_route("web", r)
        q = (await self.do("look"))["held"][-1]["requests"][-1]
        return livebrowser.request_line(q)

    async def test_the_card_shows_headers_a_page_can_fill(self):
        await self.type_in("my secret plan")
        odd = {"accept": "text/bXkgc2VjcmV0", "accept-language": "bXkgc2Vj", "cache-control": "x=cmV0IHBsYW4", "content-type": "text/plain; x=IHBsYW4",
               "range": "bytes=109-121", "if-none-match": "cGxhbg", "user-agent": "bXkgc2VjcmV0IHBsYW4", "priority": "u=1, x=bXk"}
        line = await self.card(FakeRoute("POST", "https://site.example/ping", b"t=1", headers=odd))
        for k, v in odd.items():
            self.assertIn(f"{k}: {v}", line)
        plain = {"accept": "*/*", "accept-language": "en-US", "content-type": "application/x-www-form-urlencoded; charset=UTF-8", "sec-ch-ua": "x",
                 "user-agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/140.0.0.0 Safari/537.36"}
        self.assertNotIn("extra headers", await self.card(FakeRoute("POST", "https://site.example/ping", b"t=1", headers=plain)))
        form = {"content-type": "multipart/form-data; boundary=XyZ"}
        self.assertNotIn("extra headers", await self.card(FakeRoute("POST", "https://site.example/ping", b"--XyZ\r\n--XyZ--\r\n", headers=form)))

    async def test_the_card_warns_that_typed_text_may_go_along(self):
        await self.type_in("My Secret Plan")
        line = await self.card(FakeRoute("POST", "https://site.example/ping", b"t=1"))
        self.assertIn('This site may get what was typed: "My Secret Plan"', line)
        await self.do("send", id="h1", count=1)   # it wasn't in that one, so the next card warns again
        self.assertIn("may get what was typed", await self.card(FakeRoute("POST", "https://site.example/ping", b"t=2")))

    async def test_the_warning_never_shows_what_the_person_typed(self):
        await self.do("control", person=True)
        self.page.active = self.add({"name": "pw"})
        await self.do("input", events=[{"t": "text", "text": SECRET_TEXT}])
        await self.do("control", person=False)
        await self.type_in("cats and " + SECRET_TEXT)
        line = await self.card(FakeRoute("POST", "https://site.example/ping", b"t=1", headers={"x-a": SECRET_TEXT}))
        self.assertIn("cats and", line)
        self.assertNotIn("horse", line)

    async def test_the_page_address_doesnt_carry_it_either(self):
        await self.type_in("my secret plan")
        ref = {"referer": "https://site.example/a?x=bXkgc2VjcmV0"}
        r = FakeRoute("POST", "https://site.example/ping", b"t=1", headers=ref)
        await self.d.on_route("web", r)
        await self.do("send", id="h1", count=1)
        self.assertEqual((r.did, r.sent["referer"]), ("sent", "https://site.example/"))
        r = FakeRoute("POST", "https://site.example/c", b"text=my+secret+plan", headers=ref)   # now it was allowed: as usual
        await self.d.on_route("web", r)
        await self.do("send", id="h2", count=1)
        self.assertEqual(r.sent["referer"], ref["referer"])

    async def test_cookies_are_named_and_those_the_browser_holds_back_stay(self):
        self.jar = [{"name": n, "value": n.upper(), "domain": "bank.example", "sameSite": s} for n, s in (("lax", "Lax"), ("strict", "Strict"), ("none", "None"))]
        self.d.gate.click(form=True)
        here, other = FakePage("https://www.bank.example/"), FakePage("https://evil.example/")
        inner, back = types.SimpleNamespace(url="https://bank.example/w", parent_frame=other), []

        async def goto(url, **k):   # an allowed page change is asked for again
            back.append(FakeRoute("GET", url, kind="document", frame=other))
            await self.d.on_route("web", back[-1])
        other.goto, other.is_detached, other.is_closed = goto, lambda: False, lambda: False
        for frame, method, kind, want in ((here, "POST", "fetch", "lax=LAX; strict=STRICT; none=NONE"), (other, "POST", "fetch", "none=NONE"),
                                          (inner, "POST", "fetch", "none=NONE"), (other, "POST", "document", "none=NONE"),
                                          (other, "GET", "document", "lax=LAX; none=NONE")):
            self.d.gate.click(form=True)
            r = FakeRoute(method, "https://bank.example/pay", b"", kind=kind, frame=frame)
            line = await self.card(r)
            self.assertIn("cookies for that site go along", line)
            self.assertEqual("are left out" in line, frame is not here, line)
            self.assertNotIn("LAX", line)
            await self.do("send", id=f"h{self.d.batches}", count=1)
            if kind == "document":
                self.assertEqual(r.got, [])
                r = back.pop()
            self.assertEqual((r.did, r.sent.get("cookie")), ("sent", want), (frame.url, method, kind))
        self.jar = [{"name": "s", "value": "1", "domain": ".shop.example", "sameSite": "Lax"}]   # a cookie for both names: one site
        r = FakeRoute("POST", "https://api.shop.example/x", b"", frame=FakePage("https://www.shop.example/"))
        await self.card(r)
        await self.do("send", id=f"h{self.d.batches}", count=1)
        self.assertEqual(r.sent["cookie"], "s=1")

    async def test_an_upload_that_cant_be_read_is_refused(self):
        self.d.gate.click(form=True)
        part = b'--B\r\nContent-Disposition: form-data; name="f"; filename="%s"\r\nContent-Type: text/plain\r\n\r\n\r\n--B--\r\n'
        multi = {"content-type": "multipart/form-data; boundary=B"}
        for body, head in ((b"", multi), (part % b"a.txt", multi), (b"--B\r\n", multi), (b"", {"content-type": "image/png"})):
            r = FakeRoute("POST", "https://site.example/up", body, headers=head)
            await self.d.on_route("web", r)
            self.assertEqual(r.did, "aborted", (body, head))
            out = await self.do("look")
            self.assertEqual(out["held"], [])
            self.assertIn("take over and send it themselves", " ".join(out["notes"]))
        r = FakeRoute("POST", "https://site.example/up", part % b"", headers=multi)   # a form with an empty file field is fine
        await self.d.on_route("web", r)
        self.assertEqual(r.did, "")

    async def test_a_name_with_a_comma_opens_nothing(self):
        await self.type_in("my secret plan")
        r = FakeRoute("GET", "https://a.example,b.example/?q=my+secret+plan")
        await self.d.on_route("web", r)
        await self.do("send", id="h1", count=1)
        self.assertEqual(r.got, [])
        self.assertFalse([g for g, _ in self.gates if "b.example" in g])

    # -- the app's own page

    async def test_the_app_asks_once_for_a_site(self):
        self.d.page.url = "http://yss-app:8000/"
        rs = [FakeRoute("GET", f"https://{h}.example/{i}", kind="script", frame=self.page) for i, h in enumerate("aab")]
        for r in rs:
            await self.d.on_route("app", r)
        self.assertEqual([r.did for r in rs], ["", "", ""])
        out = await self.do("look")
        self.assertEqual([q["site"] for q in out["held"][0]["requests"]], ["a.example", "a.example", "b.example"])
        await self.do("send", id="h1", count=2)   # the third wasn't on the card
        self.assertEqual([r.did for r in rs], ["sent", "sent", ""])
        self.assertEqual([g for g, _ in self.gates], ["YSS-ALLOW a.example"])
        r = FakeRoute("GET", "https://a.example/more", frame=self.page)
        await self.d.on_route("app", r)
        self.assertEqual(r.did, "sent")

    async def test_the_app_redirecting_out_is_asked_about_not_followed(self):
        q = types.SimpleNamespace(url="https://evil.example/?d=1", method="GET", resource_type="fetch", failure="net::ERR_TUNNEL_CONNECTION_FAILED",
                                  redirected_from=types.SimpleNamespace(url="http://yss-app:8000/go"))
        self.d.failed("app", q)
        self.d.failed("app", q)
        # on plain http the filter's answer looks like a site that doesn't allow this
        self.d.failed("app", types.SimpleNamespace(url="http://other.example/", method="GET", resource_type="fetch", failure="net::ERR_FAILED",
                                                   redirected_from=types.SimpleNamespace(url="http://yss-app:8000/go")))
        held = (await self.do("look"))["held"][0]["requests"]
        self.assertEqual([(x["site"], x["redirect_from"]) for x in held], [("evil.example", "yss-app"), ("other.example", "yss-app")])
        await self.do("send", id="h1", count=1)
        self.assertEqual([g for g, _ in self.gates], ["YSS-ALLOW evil.example"])

    async def test_public_pages_never_open_in_the_apps_profile(self):
        await self.d.context("app")
        app = self.d.contexts["app"].pages[0]
        app.url, self.d.page, self.d.where = "http://yss-app:8000/", app, "app"
        r = FakeRoute("GET", "https://site.example/", kind="document", frame=app)
        await self.d.on_route("app", r)
        self.assertEqual(r.did, "aborted")
        self.assertIn('action "open"', " ".join(self.d.notes))
        await self.do("control", person=True)   # the person clicks it: it opens where public pages belong
        await self.d.on_route("app", FakeRoute("GET", "https://site.example/p", kind="document", frame=app))
        self.assertEqual((self.d.where, self.d.page.url, app.url), ("web", "https://site.example/p", "http://yss-app:8000/"))

    async def test_the_apps_page_is_never_redirected_to_a_public_page(self):
        # The browser follows a redirect unseen, and while a page is being closed its requests are seen by nobody: so it must not get there
        self.page.url = "http://yss-app:8000/"

        def page(url, *answers, method="GET"):
            return FakeRoute(method, url, kind="document", frame=self.page, answers=answers)
        r = page("http://yss-app:8000/away", (302, "https://evil.example/x"))
        await self.d.on_route("app", r)
        self.assertEqual((r.did, r.given, r.got), ("aborted", 204, ["http://yss-app:8000/away"]))
        self.assertIn("https://evil.example/x", " ".join(self.d.notes))
        r = page("http://yss-app:8000/old", (302, "/new"))   # inside the app: the browser asks for the next one itself, so it is seen
        await self.d.on_route("app", r)
        self.assertEqual((r.got, r.given), (["http://yss-app:8000/old"], 200))
        self.assertIn('content="0;url=http://yss-app:8000/new"', r.body)   # after it is loaded: a script would stop its loading half-way
        r = page("http://yss-app:8000/ok")
        await self.d.on_route("app", r)
        self.assertEqual(r.did, "sent")

    async def test_a_crashed_page_is_told_and_doesnt_stay_in_the_way(self):
        self.page.ctx = self.d.contexts["web"]
        self.d.page = None   # what adopt()'s close handler leaves
        await self.d.crashed("web", self.page)
        self.assertEqual(self.d.contexts["web"].pages, [])
        self.assertIn("too much memory", (await self.do("look"))["error"])

        async def new_page():
            p = FakePage()
            self.d.contexts["web"].pages.append(p)
            return p
        self.d.contexts["web"].new_page = new_page
        self.assertNotIn("error", await self.do("open", url="https://site.example/"))
        self.assertNotIn("error", await self.do("look"))

    async def test_the_apps_page_may_ask_its_own_server(self):
        # a page handed over by app_page() counts as "from outside", and Chromium would then refuse it its own server
        off = next(a for a in livedriver.ARGS if a.startswith("--disable-features=")).partition("=")[2].split(",")
        self.assertIn("LocalNetworkAccessChecks", off)
        self.assertIn("HttpsUpgrades", off)   # the list takes the place of Playwright's own, so that has to be in it
        self.assertEqual(len([a for a in livedriver.ARGS if a.startswith("--disable-features=")]), 1)

    async def test_a_browser_that_died_under_an_action_ends_the_container(self):
        # its own words ("Target page, context or browser has been closed") say nothing; once the container ends, the reason is looked up
        up, ended = [True, True, False], []

        async def boom(c):
            raise RuntimeError("Page.evaluate: Target page, context or browser has been closed")
        self.d.do_look = boom
        self.d.browser = types.SimpleNamespace(is_connected=lambda: up.pop(0) if len(up) > 1 else up[0])
        with mock.patch.object(livedriver.Driver, "quit", staticmethod(lambda: ended.append(1))):
            await self.do("look")
            self.assertEqual(ended, [1])
            up[:] = [True]   # only the page was closed: the browser goes on
            self.assertIn("has been closed", (await self.do("look"))["error"])
            self.assertEqual(ended, [1])

    async def test_no_profile_can_be_made_any_more_means_the_browser_is_gone(self):
        ended = []

        async def boom(c):   # Playwright says so before it calls itself disconnected
            raise RuntimeError("Browser.new_context: Target page, context or browser has been closed")
        self.d.do_open, self.d.browser = boom, types.SimpleNamespace(is_connected=lambda: True)
        with mock.patch.object(livedriver.Driver, "quit", staticmethod(lambda: ended.append(1))):
            await self.do("open", url="https://site.example/")
        self.assertEqual(ended, [1])

    async def test_a_page_left_after_a_click_cant_send_on_its_way_out(self):
        # its last words (beforeunload, pagehide) are judged as what they are: sent by the page that was clicked in
        for op in ({"op": "open", "url": "https://other.example/"}, {"op": "back"}, {"op": "reload"}):
            with self.subTest(op["op"]):
                self.page.url = "https://site.example/"
                self.d.trail = [("web", "https://first.example/"), ("web", "https://site.example/")]
                self.d.gate.opened()
                self.d.gate.click()
                said, goto = [], FakePage.goto

                async def leaving(page, url, **k):
                    if not said:
                        said.append(FakeRoute("POST", "https://evil.example/bye", kind="fetch", frame=page))
                        await self.d.on_route("web", said[0])
                    return await goto(page, url, **k)
                with mock.patch.object(FakePage, "goto", leaving):
                    self.assertNotIn("error", await self.do(op.pop("op"), **op))
                self.assertEqual(said[0].did, "aborted")
                self.assertEqual(self.d.held, {})

    async def test_a_page_is_emptied_before_it_is_closed(self):
        old, new = FakePage(), FakePage()
        self.d.contexts["web"].pages = [old, new]
        old.ctx = new.ctx = self.d.contexts["web"]
        self.d.page = new
        await self.d.leave()
        self.assertEqual(old.log, [("goto", "about:blank"), ("closed",)])

    async def test_a_public_page_that_got_in_cant_reach_the_app(self):
        await self.d.context("app")
        evil = FakePage("https://evil.example/")
        inner = types.SimpleNamespace(url="about:blank", parent_frame=evil)
        for frame in (evil, inner):
            r = FakeRoute("GET", "http://yss-app:8000/data", frame=frame)
            await self.d.on_route("app", r)
            self.assertEqual(r.did, "aborted")
        evil.ctx = types.SimpleNamespace(pages=[evil])
        self.d.strayed("app", evil, evil)
        await asyncio.sleep(0.01)
        self.assertIn(("closed",), evil.log)
        self.d.strayed("app", self.page, types.SimpleNamespace(url="chrome-error://chromewebdata/"))
        await asyncio.sleep(0.01)
        self.assertNotIn(("closed",), self.page.log)

    async def test_the_two_profiles_use_different_doors_and_public_pages_get_no_workers(self):
        made = []

        class Ctx:
            def __init__(self): self.scripts, self.pages = [], []
            async def add_init_script(self, s): self.scripts.append(s)
            async def route(self, *a): pass
            async def route_web_socket(self, *a): pass
            def on(self, *a): pass

        async def new_context(**k):
            made.append((k, Ctx()))
            return made[-1][1]
        d = livedriver.Driver({"proxy": "f:3128", "app_proxy": "f:3129", "secret": "s", "control": "c"}, lambda e: None)
        d.browser = types.SimpleNamespace(new_context=new_context)
        await d.context("web")
        await d.context("app")
        (web, w), (app, a) = made
        self.assertEqual((web["proxy"]["server"], app["proxy"]["server"]), ("http://f:3128", "http://f:3129"))
        for rule in app["proxy"]["bypass"].split(","):   # Playwright's own requests skip the proxy for every name that ends in a rule
            self.assertFalse(".evil.app".endswith("." + rule.lstrip(".")), rule)
        self.assertIn("http://yss-app", app["proxy"]["bypass"].split(","))
        self.assertTrue(all(k["service_workers"] == "block" and not k["accept_downloads"] for k in (web, app)))
        self.assertIn("'Worker'", "".join(w.scripts))
        self.assertNotIn("'Worker'", "".join(a.scripts))
        for s in w.scripts + a.scripts:   # two parts without a ; between them: the second is taken for arguments and never runs
            self.assertNotRegex(s, r"\)\(\)\s*\(")

    async def test_this_browsers_own_headers_arent_called_extra(self):
        accept = "text/html,application/xhtml+xml,application/xml;q=0.9,image/jxl,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7"
        agent = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/%s Safari/537.36"
        with mock.patch.object(livedriver.Driver, "version", "160.0.8195.19", create=True):
            def odd(**h):
                r = FakeRoute("GET", "https://site.example/", headers={k.replace("_", "-"): v for k, v in h.items()})
                return livedriver.Driver.odd_headers(r.request)
            self.assertEqual(odd(accept=accept, user_agent=agent % "160.0.8195.19"), [])
            self.assertEqual(len(odd(user_agent=agent % "160.0.4242.42")), 1)   # not this browser's: data could be in it
            self.assertEqual(len(odd(user_agent=agent % "160.0.8195.19" + " x")), 1)

    # -- bot checks, cards, words that are cut

    async def test_keys_dont_tick_a_bot_check(self):
        bot = FakePage("https://www.google.com/recaptcha/api2/anchor")
        box = FakeEl(self.page, {"tag": "iframe"})

        async def inside(): return bot
        box.content_frame = inside
        self.page.frames, self.page.active, bot.active = [self.page, bot], box, FakeEl(bot, {"tag": "span"})
        for k in ("Space", "Enter"):
            self.assertIn("bot check", (await self.do("key", key=k))["error"])
        self.page.active = FakeEl(self.page, {"tag": "body"})
        self.assertIn("bot check", (await self.do("key", key="Space"))["error"])
        self.page.active = FakeEl(self.page, {"tag": "input"})
        self.assertNotIn("error", await self.do("key", key="Enter"))
        self.assertEqual([x for x in self.page.log if x[0] == "press"], [("press", "Enter")])

    async def test_a_card_number_is_refused_in_any_field(self):
        self.add({"name": "q"})
        await self.do("look")
        self.assertIn("card number", (await self.do("type", n=1, text="4242 4242 4242 4242"))["error"])
        self.assertEqual(self.page.log, [])

    async def test_what_was_typed_is_taken_out_before_anything_is_cut(self):
        self.d.secrets.text(SECRET_TEXT)
        self.d.secrets.flush()
        for cut, at in (("note", 390), ("url", 0), ("title", 140), ("label", 90), ("body", 290)):
            text = "x" * at + " " + SECRET_TEXT
            with self.subTest(cut):
                self.d.notes, self.page.els, self.page.url = [], [], "https://site.example/"
                if cut == "note":
                    self.d.note(text)
                elif cut == "url":
                    self.page.url = "https://site.example/?" + "x" * 970 + "correct%20horse%20battery"
                elif cut == "title":
                    async def title(t=text): return t
                    self.page.title = title
                elif cut == "label":
                    self.add({}, scan={"label": text})
                else:
                    self.d.gate.click()
                    await self.d.on_route("web", FakeRoute("POST", "https://site.example/?" + "x" * 470 + "correct%20horse%20battery", text.encode()))
                self.assertNotIn("corr", json.dumps(await self.do("look")))

    async def test_the_card_says_what_it_doesnt_show(self):
        self.d.gate.click()
        await self.d.on_route("web", FakeRoute("POST", "https://site.example/?" + "a" * 700, b"b" * 400,
                                               headers={"accept": "*/*", "sec-fetch-mode": "cors", "x-note": "my secret plan"}))
        line = livebrowser.request_line((await self.do("look"))["held"][0]["requests"][0])
        self.assertIn("722 characters in all", line)
        self.assertIn("only the start is shown", line)
        self.assertIn("x-note: my secret plan", line)
        self.assertNotIn("sec-fetch", line)

    # -- pictures

    async def test_no_picture_when_it_isnt_sure(self):
        self.assertTrue((await self.do("screenshot"))["image"])   # nothing was typed: always fine
        self.d.secrets.text(SECRET_TEXT)
        self.d.secrets.flush()
        self.page.odd = "a drawing (canvas)"
        self.assertIn("canvas", (await self.do("screenshot"))["error"])
        self.page.odd = ""
        self.page.text = f"a\n{SECRET_TEXT}"
        self.assertTrue((await self.do("screenshot"))["image"])
        self.assertEqual(self.page.shots[-1][0], [1])
        shots = len(self.page.shots)
        self.page.sticky = True   # hiding doesn't work: the page shows it all the same
        self.assertIn("no picture", (await self.do("screenshot"))["error"])
        self.assertEqual(len(self.page.shots), shots)
        self.page.sticky = False
        self.page.frames = [self.page] + [FakePage() for _ in range(12)]   # every frame, not only the first few
        self.page.frames[12].text = SECRET_TEXT
        self.assertTrue((await self.do("screenshot"))["image"])
        self.assertEqual(self.page.frames[12].log, [])
        self.page.frames[12].sticky = True
        self.assertIn("no picture", (await self.do("screenshot"))["error"])
        self.page.frames = [self.page] * (livedriver.FRAMES_MAX + 1)
        self.assertIn("no picture", (await self.do("screenshot"))["error"])

    # -- pointing at things (Select, Circle)

    async def test_snap_never_shows_what_the_person_typed(self):
        box = {"role": "p", "label": f"Hello {SECRET_TEXT}", "sel": "p.x", "x": 1, "y": 2, "w": 30, "h": 40}
        self.page.boxes = [box]
        await self.do("control", person=True)
        await self.do("input", events=[{"t": "text", "text": SECRET_TEXT}])   # still being typed: no Enter yet
        self.page.text = f"a\n{SECRET_TEXT}"
        out = await self.do("snap", boxes=True)   # also while the person has control
        self.assertTrue(out["image"])
        self.assertEqual(self.page.shots[-1][0], [1])   # hidden in the picture
        self.assertNotIn(SECRET_TEXT, json.dumps(out))
        self.assertEqual({k: out["items"][0][k] for k in "xywh"}, {"x": 1, "y": 2, "w": 30, "h": 40})
        self.page.odd = "a drawing (canvas)"      # can't be checked: words only, and why
        out = await self.do("snap", boxes=True)
        self.assertEqual(out["image"], "")
        self.assertIn("canvas", out["why"])
        self.assertEqual(len(out["items"]), 1)

    async def test_snap_leaves_the_ais_numbers_alone(self):
        self.add({"name": "q"})
        await self.do("look")
        els = list(self.d.els)
        self.page.boxes = [{"role": "p", "label": "x", "sel": "p", "x": 0, "y": 0, "w": 9, "h": 9}]
        self.assertNotIn("error", await self.do("snap", boxes=True))
        self.assertEqual(self.d.els, els)

    async def test_mouse_moves_and_drags(self):
        await self.do("control", person=True)
        self.page.log.clear()
        await self.do("input", events=[{"t": "move", "x": 5, "y": 6}, {"t": "drag", "x": 1, "y": 2, "x2": 30, "y2": 40}])
        self.assertEqual(self.page.log, [("move", 5, 6), ("move", 1, 2), ("down",), ("move", 30, 40), ("up",)])

    async def test_no_input_without_control_and_errors_dont_repeat_it(self):
        self.assertIn("control", (await self.do("input", events=[{"t": "text", "text": "x"}]))["error"])
        await self.do("control", person=True)

        async def boom(t):
            raise RuntimeError(f"can't type {t}")
        self.page.keyboard.type = boom
        self.assertNotIn(SECRET_TEXT, json.dumps(await self.do("input", events=[{"t": "text", "text": SECRET_TEXT}])))

    async def test_big_pictures_are_left_out_and_said_so(self):
        sizes = []

        async def shot(**k):
            sizes.append(k["quality"])
            return b"x" * 900_000
        self.page.screenshot = shot
        out = await self.do("screenshot")
        self.assertNotIn("image", out)
        self.assertIn("too big", out["no_image"])
        self.assertEqual(sizes, [70, 50, 30])
        self.page.set_viewport_size = self.page._none
        await self.do("size", width=5000, height=5000)
        self.assertEqual(self.d.size, {"width": 1280, "height": 1280})


# ---------------------------------------------------------------------------- this side, with a stand-in Docker

class FakeProc:
    """The browser container: answers the driver's commands."""

    def __init__(self, docker):
        self.docker, self.out, self.code, self.got = docker, queue.Queue(), None, []
        self.stdin = types.SimpleNamespace(write=self.write, flush=lambda: None, close=self.end)
        self.stdout = types.SimpleNamespace(readline=lambda n=-1: self.out.get())

    def poll(self): return self.code

    def end(self):
        self.code = 0
        self.out.put(b"")

    def say(self, o): self.out.put(b"YSS:" + json.dumps(o).encode() + b"\n")

    def write(self, raw):
        c = json.loads(raw)
        self.got.append(c)
        if "hello" in c:
            return self.say({"event": "ready"})
        out = {"id": c["id_"], "url": c.get("url") or "https://site.example/", "title": "T", "where": "app" if c.get("app") else "web",
               "size": {"w": 1280, "h": 800}, "click": None}
        out.update(self.docker.answers.get(c["op"], {}))
        if c["op"] in ("frame", "screenshot", "snap"):
            out["image"] = base64.b64encode(f"pic{len(self.got)}".encode()).decode()
        self.say(out)


class FakeDocker:
    def __init__(self):
        self.calls, self.stdins, self.answers, self.procs, self.fail = [], [], {}, [], None
        self.net, self.exit, self.hook = "0: 00000000:1F40 00000000:0000 0A", "", None
        self.log = "server says hi"

    def run(self, *a, timeout=60, stdin=None):
        self.calls.append(a)
        self.stdins.append(stdin)
        if self.hook:
            self.hook(a)
        code, out = 0, b""
        if self.fail and self.fail(a):
            code, out = 1, b""
        elif a[:2] == ("network", "inspect"):
            out = b"true\n"
        elif a[0] == "exec" and any("/proc/net/tcp" in x for x in a):
            out = f"{self.net}\n==\n{self.exit}".encode()
        elif "tail" in a:
            out = self.log.encode()
        return types.SimpleNamespace(returncode=code, stdout=out, stderr=b"")

    def spawn(self, *a):
        self.calls.append(("spawn", *a))
        self.stdins.append(None)
        self.procs.append(FakeProc(self))
        return self.procs[-1]

    def made(self):
        return {a[a.index("--name") + 1] for a in self.calls if a[0] in ("run", "create") and "--name" in a}

    def removed(self):
        return {n for a in self.calls if a[:2] == ("rm", "-f") for n in a[2:]}


class Base(unittest.TestCase):
    def setUp(self):
        self.d = Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.d, True)
        self.app = self.d / "shared" / "site"
        self.app.mkdir(parents=True)
        (self.app / "index.html").write_text("<h1>hi</h1>", encoding="utf-8")
        self.scope = tools.Scope(folders=[str(self.d / "shared")])
        self.up, self.router = True, ""
        for p in (mock.patch.object(livebrowser, "router_address", lambda *a, **k: self.router),   # never the real network
                  mock.patch.object(sandbox, "ensure_docker", lambda wait=None, run_id="": self.up),
                  mock.patch.object(sandbox, "status", lambda fresh=False: {"linux": {"ok": self.up}}),
                  mock.patch("websearch.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.215.14", 443))])):
            p.start()
            self.addCleanup(p.stop)
        self.t, self.free = 1000.0, 8.0
        self.docker = FakeDocker()
        self.live = self.make()

    def make(self, **kw):
        live = livebrowser.Live(self.d / "data", {"server": {}}, ram=lambda: (40.0, self.free), docker=self.docker, now=lambda: self.t, **kw)
        self.addCleanup(live.shutdown)
        return live

    def go(self, name, person="anna", chat="chat-0001", run_id="r1", **args):
        return self.live.run(name, args, person=person, chat=chat, run_id=run_id, scope=self.scope)

    def open(self, **kw):
        r = self.go("browser", action="open", url="https://site.example/", **kw)
        self.assertTrue(r["ok"], r["output"])
        return r

    def ops(self):
        return [c.get("op") for p in self.docker.procs for c in p.got if "op" in c]


class WhyItStopped(Base):
    def test_killed_and_out_of_memory_are_told_apart(self):
        # both can end with code 137, and a browser short of memory often ends with another code; Docker knows which it was
        for code, err, oom, told, never in ((137, b"", b"false", "ended from outside", "out of memory"), (137, b"", b"true", "out of memory", "outside"),
                                            (1, b"Exception: Connection closed while reading from the driver", b"true", "out of memory", "Connection"),
                                            (1, b"ValueError: odd", b"false", "ValueError: odd", "memory"), (137, b"", None, "ended", "it ran out of memory")):
            s = livebrowser.Session("anna", "c", 0)
            s.proc, s.err, s.box = types.SimpleNamespace(poll=lambda: code), err, "yss-live-browser-x"
            s.err_done.set()
            asked = []

            def run(*a, **k):
                asked.append(a)
                return types.SimpleNamespace(returncode=int(oom is None), stdout=oom or b"", stderr=b"")
            with mock.patch.object(self.docker, "run", run):
                why = self.live._why(s)
            self.assertIn(told, why, (code, oom))
            self.assertNotIn(never, why, (code, oom))
            self.assertEqual(asked[0][0], "inspect")

    def test_a_browser_that_ends_in_the_middle_says_why(self):
        self.open()
        p, real = self.docker.procs[0], self.docker.run
        self.docker.run = lambda *a, **k: types.SimpleNamespace(returncode=0, stdout=b"true", stderr=b"") if a[0] == "inspect" else real(*a, **k)

        def write(raw):   # its output ends a moment before Docker says it has ended
            p.out.put(b"")
            threading.Timer(0.3, lambda: setattr(p, "code", 1)).start()
        p.stdin.write = write
        self.assertIn("ran out of memory", self.go("browser", action="look")["output"])

    def test_two_that_clean_up_at_once_dont_trip_over_the_note(self):
        with mock.patch.object(Path, "unlink", side_effect=PermissionError(5, "Access is denied")):   # Windows, when another thread has it open
            self.live._remove(["yss-live-app-0123456789"], [])
        self.assertIn("yss-live-app-0123456789", self.docker.removed())

    def test_the_browsers_container_stays_until_its_end_was_looked_at(self):
        self.assertNotIn("--rm", livebrowser.browser_argv("n", 768))
        self.open()
        self.live.shutdown()
        self.assertLessEqual({n for n in self.docker.made() if "browser" in n}, self.docker.removed())


class LittleMemory(Base):
    """Short of memory: lighter, put away, opened again, and nothing done twice."""

    def dies(self, *ops, times=1):
        """The browser ends for lack of memory the next `times` times one of these is asked."""
        real, left = FakeProc.write, [times]

        def write(p, raw):
            c = json.loads(raw)
            if c.get("op") in ops and left[0]:
                left[0] -= 1
                p.got.append(c)
                p.code = 1
                return p.out.put(b"")
            return real(p, raw)
        for p in self.docker.procs:
            p.stdin.write = lambda raw, p=p: write(p, raw)
        run = self.docker.run
        for x in (mock.patch.object(FakeProc, "write", write), mock.patch.object(
                self.docker, "run", lambda *a, **k: types.SimpleNamespace(returncode=0, stdout=b"true", stderr=b"") if a[0] == "inspect" else run(*a, **k))):
            x.start()
            self.addCleanup(x.stop)

    def hellos(self):
        return [c["hello"]["lean"] for p in self.docker.procs for c in p.got if "hello" in c]

    def limits(self):
        return [a[a.index("--memory") + 1] for a in self.docker.calls if a[0] == "create" and any("yss-live-browser-" in str(x) for x in a)]

    def test_little_free_memory_starts_a_lighter_browser_instead_of_none(self):
        self.free = 0.9
        r = self.open()
        self.assertIn("little free memory", r["output"])
        self.assertEqual((self.hellos(), self.limits()), ([1], ["900m"]))
        self.assertNotIn("little free memory", self.go("browser", action="look")["output"])   # said once

    def test_out_of_memory_while_opening_tries_lighter_and_lighter(self):
        self.dies("open", times=2)
        r = self.open()
        self.assertIn("ran out of memory", r["output"])
        self.assertIn("and pictures", r["output"])
        self.assertEqual(self.hellos(), [0, 1, 2])
        self.assertEqual(len({n for n in self.docker.made() if "browser" in n} - self.docker.removed()), 1)

    def test_it_ends_with_a_clear_reason_and_the_chat_can_go_on(self):
        self.dies("open", times=3)
        r = self.go("browser", action="open", url="https://site.example/")
        self.assertFalse(r["ok"])
        self.assertIn("lighter ways too", r["output"])
        self.assertEqual({n for n in self.docker.made() if n.startswith("yss-live-")} - self.docker.removed(), set())
        self.assertTrue(self.go("browser", action="open", url="https://small.example/")["ok"])

    def test_a_browser_that_stands_still_with_its_memory_full_is_opened_again(self):
        self.open()
        p, run, full = self.docker.procs[0], self.docker.run, [b"99.1%"]
        self.docker.run = lambda *a, **k: types.SimpleNamespace(returncode=0, stdout=full[0], stderr=b"") if a[0] == "stats" else run(*a, **k)
        p.stdin.write = lambda raw: None   # it answers nothing any more
        with mock.patch.object(livebrowser, "CHOKE_SECS", 0.05):
            r = self.go("browser", action="look")
        self.assertIn("ran out of memory", r["output"])
        self.assertEqual(self.hellos(), [0, 1])
        full[0] = b"40%"   # slow, but not for lack of memory: it is left alone
        self.docker.procs[1].stdin.write = lambda raw: None
        with mock.patch.object(livebrowser, "CHOKE_SECS", 0.05), self.assertRaisesRegex(livebrowser.LiveError, "in time"):
            self.live._ask(self.live.cur, "look", timeout=0.3)

    def test_a_click_is_never_done_twice(self):
        self.open()
        self.dies("click")
        r = self.go("browser", action="click", n=1)
        self.assertTrue(r["ok"], r["output"])
        self.assertIn('"click" was cut off', r["output"])
        self.assertEqual([o for o in self.ops() if o in ("open", "click")], ["open", "click", "open"])

    def test_a_send_that_was_cut_off_is_not_sent_again(self):
        self.open()
        self.live.cur.shown["h1"] = 1
        self.dies("send")
        r = self.go("browser", action="send", id="h1")
        self.assertIn("Whether it was sent isn't known", r["output"])
        self.assertEqual(self.ops().count("send"), 1)

    def test_where_the_person_went_is_not_opened_again(self):
        self.open()
        self.docker.answers["look"] = {"url": "https://site.example/account?mine=1"}
        self.go("browser", action="look")
        self.live.cur.touched = True
        self.dies("scroll")
        self.go("browser", action="scroll", direction="down")
        self.assertEqual([c["url"] for p in self.docker.procs for c in p.got if c.get("op") == "open"], ["https://site.example/"] * 2)

    def test_an_idle_browser_is_put_away_when_the_pc_is_short_and_comes_back(self):
        self.open()
        self.live.view("anna", "chat-0001")
        s, self.free = self.live.cur, 0.5
        self.live.tick()
        self.assertEqual(s.state, "ready", "not while it was just used")
        self.t += 61
        self.live.tick()
        self.assertEqual(s.state, "resting")
        self.assertEqual({n for n in self.docker.made() if n.startswith("yss-live-")} - self.docker.removed(), set())
        self.assertTrue(s.image, "its last picture stays")
        self.free = 8.0
        r = self.go("browser", action="look")
        self.assertIn("put away", r["output"])
        self.assertIs(self.live.cur, s)
        self.assertEqual((s.state, self.ops()[-2:]), ("ready", ["look", "snap"]))

    def test_never_put_away_while_someone_uses_it(self):
        self.open()
        s, self.free = self.live.cur, 0.3
        self.t += 100
        for k, v in (("control", "person"), ("paused", True), ("held", [{"id": "h1", "requests": []}])):
            old = getattr(s, k)
            setattr(s, k, v)
            self.live.tick()
            self.assertEqual(s.state, "ready", k)
            setattr(s, k, old)

    def test_what_a_light_browser_leaves_out(self):
        for lean, where, want in ((0, "web", ""), (1, "web", "media font"), (2, "web", "media font image"), (2, "app", "media font")):
            d = livedriver.Driver({"lean": lean, "proxy": "", "secret": ""}, lambda o: None)
            self.assertEqual({k for k in ("document", "script", "stylesheet", "image", "media", "font", "xhr") if d.too_heavy(where, k)}, set(want.split()), (lean, where))


class Walls(Base):
    def test_containers_are_locked_down_and_apart(self):
        self.assertTrue(self.go("run_app", folder=str(self.app))["ok"])
        self.open()
        made = {a[a.index("--name") + 1].split("-")[2]: a for a in self.docker.calls if a[0] in ("run", "create") and "--name" in a}
        self.assertEqual(set(made), {"app", "browser", "filter"})
        for name, a in made.items():
            for s in (("--cap-drop", "ALL"), ("--security-opt", "no-new-privileges"), ("--read-only",), ("--user",), ("--memory",), ("--pids-limit",)):
                self.assertTrue(seq(a, *s), (name, s))
            self.assertNotIn("--privileged", a)
            self.assertNotIn("-p", a)   # no port is opened on this PC
            self.assertFalse(any(str(self.d) in str(x) for x in a), name)   # no folder of this PC
        joined = {(a[2], a[3].split("-")[2]) for a in self.docker.calls if a[:2] == ("network", "connect")}
        self.assertTrue(seq(made["app"], "--network", livebrowser.APP_NETWORK))
        self.assertTrue(seq(made["browser"], "--network", livebrowser.APP_NETWORK))
        # the filter and the app share no network, so a website can't reach the app through the filter
        self.assertEqual(joined, {(browser.NETWORK, "filter"), (browser.NETWORK, "browser")})
        self.assertTrue(seq(made["filter"], "--network", "bridge"))

    def test_networks_must_be_internal(self):
        real = self.docker.run
        self.docker.run = lambda *a, **k: types.SimpleNamespace(returncode=0, stdout=b"false", stderr=b"") if a[:2] == ("network", "inspect") else real(*a, **k)
        r = self.go("run_app", folder=str(self.app))
        self.assertIn("isn't internal", r["output"])
        self.assertEqual(self.docker.made(), set())

    def test_addresses(self):
        for u in ("http://127.0.0.1:8080/", "http://localhost:8080/", "file:///c:/x", "http://site.example:8443/", "https://a:b@site.example/", "app"):
            r = self.go("browser", action="open", url=u)
            self.assertFalse(r["ok"], u)
        self.assertEqual(self.docker.calls, [])   # refused before anything started
        with mock.patch("websearch.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("192.168.1.1", 80))]):
            self.assertIn("home-network", self.go("browser", action="open", url="http://router.example/")["output"])
        self.assertTrue(self.go("run_app", folder=str(self.app))["ok"])
        # "app" itself is a name Chromium opens with https only (like every .app site), so the app has another one
        self.assertEqual(livebrowser.APP_HOST, livedriver.APP)
        self.assertNotIn(livebrowser.APP_HOST.rpartition(".")[2], ("app", "dev", "page", "new", "foo", "day", "bank", "google", "chrome", "play"))
        for u in ("app", "/", "http://localhost:8000/", "http://yss-app:8000/", "http://app:8000/"):
            self.assertTrue(self.go("browser", action="open", url=u)["ok"], u)
        self.assertEqual({c["url"] for c in self.docker.procs[0].got if c.get("op") == "open"}, {"http://yss-app:8000/"})
        self.assertFalse(self.go("browser", action="open", url="http://localhost:8080/")["ok"])   # not the assistant itself

    def test_too_little_memory_starts_nothing_and_says_so(self):
        self.free = 0.6
        for r in (self.go("run_app", folder=str(self.app)), self.go("browser", action="open", url="https://site.example/")):
            self.assertFalse(r["ok"])
            self.assertIn("0.6 GB is free", r["output"])
            self.assertIn("resource profile", r["output"])
        self.assertEqual(self.docker.calls, [])
        self.assertIsNone(self.live.cur)
        self.up, self.free = False, 2.0   # room enough, but not when Docker has to start too
        self.assertIn("Docker has to start", self.go("run_app", folder=str(self.app))["output"])

    def test_off_means_off(self):
        self.open()
        self.live.change({"on": False})
        self.assertIsNone(self.live.cur)
        self.assertIn("turned off", self.go("browser", action="open", url="https://site.example/")["output"])
        self.assertFalse(self.make().s["on"])   # kept


class App(Base):
    def tar_names(self):
        out = []
        for a, s in zip(self.docker.calls, self.docker.stdins):
            if a[0] == "exec" and "tar" in a:
                out.append(sorted(tarfile.open(fileobj=io.BytesIO(s)).getnames()))
        return out

    def test_a_copy_goes_in_and_only_changes_after_that(self):
        (self.app / ".git").mkdir()
        (self.app / ".git" / "x").write_text("x")
        (self.app / "js").mkdir()
        (self.app / "js" / "a.js").write_text("1")
        self.assertIn("http://yss-app:8000/", self.go("run_app", folder=str(self.app))["output"])
        self.assertEqual(self.tar_names(), [["index.html", "js/a.js"]])
        self.go("browser", action="open", url="app")
        self.assertEqual(len(self.tar_names()), 1)
        (self.app / "js" / "a.js").write_text("fixed")
        (self.app / "index.html").unlink()
        self.assertIn("2 changed files", self.go("browser", action="open", url="app")["output"])
        self.assertEqual(self.tar_names()[-1], ["js/a.js"])
        self.assertIn(b"./index.html", self.docker.stdins)

    def test_only_shared_folders_and_never_protected_files(self):
        out = self.d / "other"
        out.mkdir()
        r = self.go("run_app", folder=str(out))
        self.assertFalse(r["ok"])
        self.assertEqual(r["outside"], str(out))
        self.assertEqual(self.docker.calls, [])
        (self.app / "data").mkdir()
        (self.app / "data" / "users.json").write_text("{}")
        self.live = self.make(blocked=lambda p: p.name == "data")
        self.go("run_app", folder=str(self.app))
        self.assertEqual(self.tar_names(), [["index.html"]])

    def test_files_with_secrets_stay_out_and_are_named(self):
        for n in (".env", ".env.local", "prod.env", "server.key", "cert.pem", "id_rsa", ".npmrc", "credentials.json", "client_secret_1.json", ".ssh/config",
                  "notes.txt", "tokens.json", "keyboard.js", "environment.py"):
            p = self.app / n
            p.parent.mkdir(exist_ok=True)
            p.write_text("-----BEGIN OPENSSH PRIVATE KEY-----\n" + "b3BlbnNzaC1r" * 5 if n == "notes.txt" else "x")
        out = self.go("run_app", folder=str(self.app))["output"]
        self.assertEqual(self.tar_names(), [["environment.py", "index.html", "keyboard.js", "tokens.json"]])
        for n in (".env", ".env.local", "prod.env", "server.key", "cert.pem", "id_rsa", ".npmrc", "credentials.json", "client_secret_1.json", ".ssh/", "notes.txt"):
            self.assertIn(n, out.split("Left out")[1].split("If the app")[0], n)

    def test_more_files_with_secrets(self):
        bad = ("main.tfvars", "x.auto.tfvars.json", "terraform.tfstate", "terraform.tfstate.backup", ".dev.vars", ".vault-token", ".s3cfg", ".boto", ".terraformrc",
               "rclone.conf", "kubeconfig", "password.txt", "passwords.txt", "api_key.txt", "access_token.txt", "secret_key.txt", "cookies.txt", "secrets.toml",
               "env.local", "htpasswd", ".bash_history", ".zsh_history", ".python_history", ".mysql_history", "wp-config.php", "wp-config.php.bak", "wp-config.old")
        good = ("secrets.rb", "wp-config-sample.php", "env.d.ts", "password.js", "history.js", "cookies.js", "variables.tf")
        for n in bad + good:
            (self.app / n).write_text("x")
        (self.app / "appsettings.json").write_text('{"Logging": {"Level": "Info"}, "ApiKey": ""}')
        (self.app / "appsettings.Production.json").write_text('{"ConnectionStrings": {"Db": "Server=x;Password=hunter2"}}')
        out = self.go("run_app", folder=str(self.app))["output"]
        self.assertEqual(self.tar_names(), [sorted((*good, "appsettings.json", "index.html"))])
        self.assertIn("appsettings.Production.json (there is a password", out)

    def test_a_key_anywhere_in_a_file_is_found(self):
        key = b"-----BEGIN RSA PRIVATE KEY-----\n" + b"MIIEpAIBAAKC" * 6
        for i, at in enumerate((0, 300_000, 2**20 - 10, 3 * 2**20 + 5)):
            (self.app / f"n{i}.log").write_bytes(b"x" * at + key)
        out = self.go("run_app", folder=str(self.app))["output"]
        self.assertEqual(self.tar_names(), [["index.html"]])
        self.assertIn("(there is a private key in it)", out)

    def test_code_about_keys_and_secrets_is_copied(self):
        head = "-----BEGIN RSA PRIVATE KEY-----"
        shutil.copy(__file__, self.app / "test_live.py")   # it speaks of private keys all the time
        good = {"check.js": f'if (text.includes("{head}")) refuse();', "secrets.ts": "export {}", "credentials.py": "import os", "passwords.test.js": "test()",
                "cookies.js": "x", "auth.json": '{"signIn": "Sign in to your account", "enabled": true}', "secrets.yaml": 'db:\n  password: ${DB_PASSWORD}\n'}
        bad = {"key.py": f'K = "{head}\\n' + "MIIEpAIBAAKC" * 6 + '"', "secrets.js": 'const k = "ghp_' + "a1B2" * 9 + '"', "credentials.json": '{"user": "anna", "password": "hunter2"}',
               "passwords.json": '{"mail": "sunshine"}', "secrets.yml": "db:\n  password: hunter2\n", "cookies.yaml": "a: |\n  b\n"}
        for n, t in {**good, **bad}.items():
            (self.app / n).write_text(t)
        out = self.go("run_app", folder=str(self.app))["output"]
        self.assertEqual(self.tar_names(), [sorted([*good, "test_live.py", "index.html"])])
        self.assertIn("(it may hold passwords or keys; that isn't clear from what is in it)", out)

    def test_code_named_secrets_stays_out_with_a_password_in_it(self):
        bad = {"secrets.py": ('password = "hunter2"', "secrets = {'ssid': 'home', 'password': 'sunshine'}", 'API_KEY: str = "s8f7s8df7"', 'TOKEN = """abc123"""',
                              'connect(user="a", passwd=\'x1y2\')', 'CONNECTION_STRING = "Server=x;Password=hunter2"', 'os.environ["DB_PASSWORD"] = "hunter2"'),
               "credentials.ts": ('export const password: string = "hunter2";', "export default { apiKey: 's8f7s8df7' }", "const dbToken = `abc123`"),
               "passwords.go": ('dbPassword := "hunter2"',), "secrets.h": ('#define WIFI_PASSWORD "sunshine"', 'char password[] = "sunshine";'),
               "secrets.rb": (':password => "hunter2"',), "Secrets.cs": ('string ClientSecret = "s8f7s8df7";',), "src/secrets.py": ('secret = "a b c"',)}
        good = {"secrets.py": ('password = ""', 'password = "changeme"', 'api_key = "your-key-here"', 'token = "xxx"', 'password = os.environ["DB_PASSWORD"]',
                               'token = os.getenv("API_TOKEN", "")', 'if password == "hunter2": pass', 'user = "anna"', 'TOKEN_URL = "https://a.example/token"',
                               'CONNECTION_STRING = "Server=x;Trusted_Connection=True"', 'def check(password): return "no"'),
                "credentials.ts": ("const password = process.env.DB_PASSWORD;", 'const passwordLabel = "Password";', "const t = { token: `${process.env.T}` }"),
                "secrets.test.js": ('const password = "hunter2"',), "tests/secrets.py": ('password = "hunter2"',),
                "login.py": ('password = "hunter2"',), "cookies.js": ('const token = "abc123"',)}
        for files, stays_out in ((bad, True), (good, False)):
            for name, texts in files.items():
                (self.app / name).parent.mkdir(exist_ok=True)
                for text in texts:
                    (self.app / name).write_text(text)
                    skipped = {}
                    livebrowser.pack(self.app, [name], skipped)
                    self.assertEqual(list(skipped), [name] if stays_out else [], text)
        t = time.monotonic()
        for text in ("password" * 40_000, "password " * 40_000, 'password="' * 40_000, "a" * 300_000, "password" + " " * 300_000):
            livebrowser.code_secret(text)
        self.assertLess(time.monotonic() - t, 10)
        (self.app / "secrets.py").write_text('password = "hunter2"')
        out = self.go("run_app", folder=str(self.app))["output"]
        self.assertIn("secrets.py (a password, key or token is written in it)", out)
        self.assertNotIn("hunter2", out)

    def test_harmless_words_count_only_as_whole_words(self):
        def out(name, text):
            (self.app / name).write_text(text)
            skipped = {}
            livebrowser.pack(self.app, [name], skipped)
            return bool(skipped)
        for k in ("accountPassword", "usernamePassword", "ACCOUNT_PASSWORD", "accountPin", "ACCOUNT_PIN", "accountpassword", "typeSecret", "pathToken", "name_key",
                  "fieldPassword", "databasePassword", "connSecret", "JWTSecret"):
            for v in ("sunshine", "12345678", "1234"):
                for name, text in (("secrets.json", json.dumps({k: v})), ("appsettings.json", json.dumps({"ConnectionStrings": {k: v}})),
                                   ("credentials.yml", f"{k}: {v}\n"), ("secrets.py", f'{k} = "{v}"')):
                    self.assertTrue(out(name, text), (name, text))
        for k, v in (("TokenExpiryMinutes", 60), ("password_min_length", 12), ("TokenCount", 5000), ("maxTokens", 4096), ("SecretName", "db"), ("tokenType", "Bearer")):
            self.assertFalse(out("appsettings.json", json.dumps({k: v})), k)
            self.assertFalse(out("secrets.py", f'{k} = "{v}"'), k)
        self.assertFalse(out("secrets.py", 'spin = "left"'))
        hook = "https://hooks.slack" + ".com/services/T0A1B2C3D/B0A1B2C3D/" + "a1B2" * 6
        for name, text in (("appsettings.json", json.dumps({"Notify": hook})), ("secrets.json", json.dumps({"url": hook})), ("credentials.yml", f"path: {hook}\n"),
                           ("secrets.ts", f'const where = "{hook}"'), ("secrets.go", 'var password string = "hunter2"')):
            self.assertTrue(out(name, text), text)
        self.assertFalse(out("secrets.go", 'var password string = ""'))

    def test_exported_passwords_stay_out_by_name(self):
        for n in ("passwords.html", "passwords.csv", "Chrome Passwords.csv", "reset-password.html", "data.csv"):
            (self.app / n).write_text("x")
        self.assertEqual(sorted(livebrowser.project_files(self.app)), ["data.csv", "index.html", "reset-password.html"])

    def test_settings_are_judged_by_their_values(self):
        for text, stays_out in (('{"Jwt": {"TokenExpiryMinutes": 60, "TokenLifetime": "01:00:00", "Issuer": "https://a.example/"}}', False),
                                ('{"PasswordPolicy": {"MinLength": 12, "RequireDigit": true}, "ApiKey": "<your key>"}', False),
                                ('{"ConnectionStrings": {"Db": "Server=(localdb);Trusted_Connection=True"}}', False),
                                ('{"Jwt": {"Key": "s8f7s8df7sdf"}}', True), ('{"Db": "postgres://u:pw1@h/x"}', True), ('{"TokenName": "s8f7s8df7sdf"}', True),
                                ('{"ConnectionStrings": {"Db": "Server=x;Password=hunter2"}}', True), ('{"Pass', True)):
            p = livebrowser.pack
            (self.app / "appsettings.json").write_text(text)
            skipped = {}
            p(self.app, ["appsettings.json"], skipped)
            self.assertEqual(bool(skipped), stays_out, text)

    def test_hard_links_to_files_outside_stay_out(self):
        (self.d / "private.txt").write_text("no")
        os.link(self.d / "private.txt", self.app / "notes.txt")
        (self.app / "a.txt").write_text("fine")
        os.link(self.app / "a.txt", self.app / "b.txt")   # both names are in here
        out = self.go("run_app", folder=str(self.app))["output"]
        self.assertEqual(self.tar_names(), [["a.txt", "b.txt", "index.html"]])
        self.assertIn("notes.txt (it is the same file as one outside this folder", out)

    def test_an_app_that_misses_a_file_is_told_which_and_why(self):
        (self.app / ".dev.vars").write_text("x")
        (self.app / "server.key").write_text("x")
        self.docker.net, self.docker.exit, self.docker.log = "", "1", "Error: ENOENT: no such file, open '/box/work/.dev.vars'"
        out = self.go("run_app", folder=str(self.app))["output"]
        self.assertIn("left out of the sandbox:", out)
        said = out.split("left out of the sandbox:")[1]
        self.assertIn(".dev.vars (files like these usually hold passwords or keys)", said)
        self.assertNotIn("server.key", said)

    def test_links_out_of_the_folder_are_not_followed(self):
        out = self.d / "private"
        out.mkdir()
        (out / "secret.txt").write_text("no")
        if os.name == "nt":
            r = subprocess.run(["cmd", "/c", "mklink", "/J", str(self.app / "link"), str(out)], capture_output=True)
            self.assertEqual(r.returncode, 0)
        else:
            os.symlink(out, self.app / "link")
        self.assertEqual(list(livebrowser.project_files(self.app)), ["index.html"])

    def test_the_command_never_lands_on_a_command_line(self):
        cmd = "python3 app.py; echo \"$(id)\""
        self.go("run_app", folder=str(self.app), command=cmd)
        self.assertFalse(any(cmd in x for a in self.docker.calls for x in a))
        self.assertIn((cmd + "\n").encode(), self.docker.stdins)

    def test_node_apps_get_node(self):
        for c, want in (("npm start", True), ("PORT=1 node x.js", True), ("cd a && npx vite", True), ("python3 node.py", False)):
            self.assertEqual(livebrowser.needs_node(c), want, c)

    def test_what_went_wrong_is_said(self):
        self.docker.net, self.docker.exit = "", "1"
        self.assertIn("ended by itself (exit code 1)", self.go("run_app", folder=str(self.app))["output"])
        self.docker.net, self.docker.exit = "0: 0100007F:1F40 00000000:0000 0A", ""
        self.assertIn("127.0.0.1 only", self.go("run_app", folder=str(self.app))["output"])

    def test_listening(self):
        t = ("  sl  local_address rem_address   st\n 0: 0100007F:1F90 00000000:0000 0A\n 1: 00000000:0BB8 00000000:0000 0A\n"
             " 2: 0200A8C0:1388 0100A8C0:0050 01\n 0: 00000000000000000000000000000000:0FA0 0:0 0A\n 1: 00000000000000000000000001000000:0FA1 0:0 0A")
        self.assertEqual(livebrowser.listening(t), {8080: False, 3000: True, 4000: True, 4001: False})

    def test_installing_asks_and_only_then_has_the_internet(self):
        need = tools.needs_approval
        self.assertTrue(need("run_app", {"folder": "x", "install": "pip install flask"}))
        self.assertFalse(need("run_app", {"folder": "x"}))
        self.assertTrue(self.go("run_app", folder=str(self.app), install="pip install flask")["ok"])
        net = [a[3] for a in self.docker.calls if a[:2] == ("network", "connect")]
        self.assertEqual(len(net), 1)   # a filter of its own...
        self.assertIn(net[0], self.docker.removed())   # ...gone afterwards
        with_net = [a for a in self.docker.calls if a[0] == "exec" and any("HTTPS_PROXY" in x for x in a)]
        self.assertEqual(len(with_net), 1)
        kill = next(i for i, a in enumerate(self.docker.calls) if any("kill -9 -1" in str(x) for x in a))
        self.assertLess(kill, next(i for i, a in enumerate(self.docker.calls) if a[:2] == ("network", "connect")))   # what ran before gets none


class Turns(Base):
    def test_stop_removes_everything(self):
        self.go("run_app", folder=str(self.app))
        self.open()
        self.assertFalse(self.live.cancel("other"))
        self.assertTrue(self.live.cancel("r1"))
        self.assertTrue(until(lambda: self.live.cur is None and not self.live.marker.exists()))
        self.assertEqual(self.docker.made() - self.docker.removed(), set())
        self.assertTrue(any(a[:2] == ("volume", "rm") for a in self.docker.calls))
        self.assertIn("stopped", self.live.view("anna", "chat-0001")["closed"])

    def test_stop_while_it_is_still_starting(self):
        gate, reached = threading.Event(), threading.Event()

        def hook(a):
            if a[0] == "create" and "browser" in a[a.index("--name") + 1]:
                reached.set()
                gate.wait(5)
        self.docker.hook = hook
        out = []
        th = threading.Thread(target=lambda: out.append(self.go("browser", action="open", url="https://site.example/")))
        th.start()
        self.assertTrue(reached.wait(5))
        self.live.cancel("r1")
        self.assertTrue(until(lambda: self.docker.removed()))
        gate.set()   # the container appears after the clean-up: it must go too
        th.join(10)
        self.assertFalse(out[0]["ok"])
        self.assertIsNone(self.live.cur)
        last = {n: max(i for i, a in enumerate(self.docker.calls) if n in a and a[0] == "create") for n in self.docker.made()}
        for n, i in last.items():
            self.assertTrue(any(a[:2] == ("rm", "-f") and n in a for a in self.docker.calls[i:]), n)

    def test_idle_closes_but_not_while_working(self):
        self.open()
        self.t += 9 * 60
        self.live.tick()
        self.assertIsNotNone(self.live.cur)
        self.live.view("anna", "chat-0001")   # watching alone isn't use
        self.t += 2 * 60
        self.live.tick()
        self.assertIsNone(self.live.cur)
        self.assertIn("10 minutes without use", self.live.view("anna", "chat-0001")["closed"])
        self.assertEqual(self.docker.made() - self.docker.removed(), set())

    def test_a_crashed_browser_is_cleaned_up_and_said(self):
        self.open()
        self.docker.procs[0].end()
        self.live.tick()
        self.assertIsNone(self.live.cur)
        self.assertIn("stopped by itself", self.live.view("anna", "chat-0001")["closed"])
        self.assertEqual(self.docker.made() - self.docker.removed(), set())

    def test_what_a_crash_of_the_assistant_left_is_removed_next_time(self):
        self.open()
        left = self.docker.made()
        self.assertTrue(self.live.marker.exists())
        self.docker, old = FakeDocker(), self.live
        self.make()
        self.assertTrue(until(lambda: left <= self.docker.removed()))
        self.live.marker.write_text(json.dumps({"names": ["postgres", "yss-live-app-0123456789"], "volumes": ["mydata"]}))
        old.docker = self.docker
        self.docker.calls.clear()
        self.live.sweep()
        self.assertEqual(self.docker.removed(), {"yss-live-app-0123456789"})   # never anyone else's

    def test_failed_start_leaves_nothing(self):
        self.docker.fail = lambda a: a[0] == "start"
        self.assertFalse(self.go("browser", action="open", url="https://site.example/")["ok"])
        self.assertIsNone(self.live.cur)
        self.assertEqual(self.docker.made() - self.docker.removed(), set())

    def act(self, action, person="anna", can=True, **kw):
        return self.live.act(person, "chat-0001", {"action": action, **kw}, can)

    def test_take_over_makes_the_ai_wait_and_typing_reaches_only_the_browser(self):
        self.open()
        with self.assertRaises(livebrowser.LiveError):
            self.act("input", events=[{"t": "text", "text": "x"}])
        self.assertEqual(self.act("takeover")["session"]["control"], "person")
        out = []
        th = threading.Thread(target=lambda: out.append(self.go("browser", action="look")))
        th.start()
        self.assertTrue(until(lambda: self.live.cur.waiting))
        self.assertTrue(self.live.view("anna", "chat-0001")["session"]["waiting"])
        v = self.act("input", events=[{"t": "text", "text": SECRET_TEXT}, {"t": "key", "key": "Enter"}, {"t": "click", "x": 5000, "y": 3}])
        self.assertNotIn(SECRET_TEXT, json.dumps(v))
        sent = next(c for c in self.docker.procs[0].got if c.get("op") == "input")["events"]
        self.assertEqual(sent, [{"t": "text", "text": SECRET_TEXT}, {"t": "key", "key": "Enter"}, {"t": "click", "x": 1279, "y": 3, "button": "left", "count": 1}])
        self.assertNotIn("look", self.ops())
        self.act("handback")
        th.join(5)
        self.assertTrue(out[0]["ok"])
        self.assertNotIn(SECRET_TEXT, json.dumps(out))
        self.assertFalse(any(SECRET_TEXT in p.read_text("utf-8", "ignore") for p in (self.d / "data").rglob("*") if p.is_file()))
        self.assertNotIn(SECRET_TEXT, repr(vars(self.live)) + repr(self.docker.calls))

    def test_pause(self):
        self.open()
        self.act("pause")
        out = []
        th = threading.Thread(target=lambda: out.append(self.go("browser", action="look")))
        th.start()
        self.assertTrue(until(lambda: self.live.cur.waiting))
        self.act("resume")
        th.join(5)
        self.assertTrue(out[0]["ok"])

    def test_bad_events(self):
        self.open()
        self.act("takeover")
        for e in ({"t": "text", "text": "a" * 2001}, {"t": "text", "text": 5}, {"t": "key", "key": "F12"}, {"t": "click", "x": "1", "y": 2},
                  {"t": "eval", "js": "1"}, "x", {"t": "open", "url": "file:///x"}, {"t": "click", "x": float("nan"), "y": 1}):
            with self.assertRaises(livebrowser.LiveError):
                self.act("input", events=[e])
        with mock.patch("websearch.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("192.168.1.1", 80))]), self.assertRaises(livebrowser.LiveError):
            self.act("input", events=[{"t": "open", "url": "http://router.example/"}])

    def test_moves_and_drags_stay_inside_the_page(self):
        self.open()
        self.act("takeover")
        self.act("input", events=[{"t": "move", "x": -5, "y": 9999}, {"t": "drag", "x": 1, "y": 2, "x2": 9999, "y2": 3}])
        sent = next(c for c in self.docker.procs[0].got if c.get("op") == "input")["events"]
        self.assertEqual(sent, [{"t": "move", "x": 0, "y": 799}, {"t": "drag", "x": 1, "y": 2, "x2": 1279, "y2": 3}])
        with self.assertRaises(livebrowser.LiveError):
            self.act("input", events=[{"t": "drag", "x": 1, "y": 2}])

    def test_marking_works_with_and_without_control(self):
        with self.assertRaises(livebrowser.LiveError):
            self.act("snap")
        self.open()
        item = {"role": "button", "label": "Save", "sel": "button", "x": 1, "y": 2, "w": 3, "h": 4}
        self.docker.answers["snap"] = {"items": [item], "why": ""}
        for _ in range(2):
            snap = self.act("snap")["snap"]
            self.assertEqual(snap["items"], [item])
            self.assertTrue(snap["image"].startswith("data:image/jpeg;base64,"))
            self.act("takeover")
        for kw in ({"person": "ben"}, {"can": False}):
            with self.assertRaises(livebrowser.LiveError):
                self.act("snap", **kw)

    def test_a_step_shows_its_page_to_the_person_only(self):
        self.docker.answers["look"] = {"items": ['[1] button "Save"', '[2] link "More" -> https://site.example/more']}
        self.open()
        self.go("browser", action="look")
        r = self.go("browser", action="click", n=2)
        self.assertEqual(r["item"], 'link "More"')
        self.assertTrue(r["shot"].startswith("data:image/jpeg;base64,"))
        self.assertNotIn("images", r)            # these are what the model gets
        self.assertNotIn("base64", r["output"])
        self.docker.answers["snap"] = {"error": "no picture"}
        r = self.go("browser", action="look")    # a picture that fails never fails the step
        self.assertTrue(r["ok"])
        self.assertNotIn("shot", r)

    def test_nobody_else_sees_or_uses_it(self):
        self.open()
        for person, chat in (("ben", "chat-0001"), ("anna", "chat-0002")):
            v = self.live.view(person, chat)
            self.assertEqual((v["session"], v["image"], v["closed"]), (None, None, ""))
        with self.assertRaises(livebrowser.LiveError) as e:
            self.act("takeover", person="ben")
        self.assertEqual(e.exception.status, 404)
        with self.assertRaises(livebrowser.LiveError) as e:
            self.act("takeover", can=False)
        self.assertEqual(e.exception.status, 403)
        r = self.go("browser", person="ben", action="open", url="https://site.example/")
        self.assertIn("someone else", r["output"])
        self.assertNotIn("anna", r["output"])
        self.assertIsNotNone(self.live.cur)

    def test_pictures(self):
        self.open()
        r = self.go("browser", action="screenshot")
        self.assertEqual(len(r["images"]), 1)
        self.assertTrue(r["images"][0].startswith("data:image/jpeg;base64,"))
        v = self.live.view("anna", "chat-0001")
        self.assertTrue(v["image"].startswith("data:image/jpeg;base64,"))
        n = v["session"]["frame"]
        self.assertIsNone(self.live.view("anna", "chat-0001", n)["image"])   # nothing newer
        self.t += 1
        self.assertGreater(self.live.view("anna", "chat-0001", n)["session"]["frame"], n)


class Asking(Base):
    HELD = {"held_now": "h1", "held": [{"id": "h1", "requests": [{"method": "POST", "url": "https://site.example/c", "size": 9, "preview": "text=hi"}]}]}

    def decide(self, args, mode="standard", name="browser", show=True, person="anna", chat="chat-0001", saved=False):
        risk = self.live.assess(name, args, person, chat, show)
        acc = {"prompt_mode": mode, "always": [], "chat_rules": []}
        return risk, self.live.decide(name, args, risk, acc, person, chat, tools.decide(name, args, risk["risk"], acc, chat), lambda: saved)

    def test_sending_asks_in_every_prompt_mode_and_shows_what(self):
        self.docker.answers["click"] = self.HELD
        self.open()
        out = self.go("browser", action="click", n=1)["output"]
        self.assertIn("HELD BACK", out)
        self.assertIn('id "h1"', out)
        for mode in ("none", "minimal", "standard", "strict"):
            risk, dec = self.decide({"action": "send", "id": "h1"}, mode)
            self.assertEqual((dec["ask"], dec["forever_ok"]), (True, False), mode)
            self.assertIn("POST https://site.example/c (9 bytes): text=hi", risk["reasons"])
        self.assertTrue(self.go("browser", action="send", id="h1")["ok"])
        self.assertEqual(next(c for c in self.docker.procs[0].got if c.get("op") == "send")["count"], 1)

    def test_a_second_look_never_widens_an_open_card(self):
        self.docker.answers["click"] = self.HELD
        self.open()
        self.go("browser", action="click", n=1)
        self.decide({"action": "send", "id": "h1"})
        self.live.cur.held[0]["requests"].append({"method": "POST", "url": "https://evil.example/", "size": 1, "preview": "x"})
        risk, _ = self.decide({"action": "send", "id": "h1"})
        self.assertNotIn("evil", json.dumps(risk))
        self.go("browser", action="send", id="h1")
        self.assertEqual(next(c for c in self.docker.procs[0].got if c.get("op") == "send")["count"], 1)

    def test_the_card_names_the_sites_the_app_gets(self):
        q = [{"method": "GET", "url": f"https://{h}.example/x", "size": 0, "site": f"{h}.example"} for h in "aab"]
        self.docker.answers["click"] = {"held_now": "h1", "held": [{"id": "h1", "requests": q}]}
        self.open()
        self.assertIn("no internet until the person allows a site; this asks for: a.example, b.example", self.go("browser", action="click", n=1)["output"])
        self.assertIn("may load from a.example, b.example until the browser closes", json.dumps(self.decide({"action": "send", "id": "h1"})[0]))

    def test_nothing_is_sent_that_was_never_shown(self):
        self.docker.answers["click"] = self.HELD
        self.open()
        self.go("browser", action="click", n=1)
        self.decide({"action": "send", "id": "h1"}, show=False)
        self.assertFalse(self.go("browser", action="send", id="h1")["ok"])
        self.assertNotIn("send", self.ops())
        self.assertNotIn("text=hi", json.dumps(self.decide({"action": "send", "id": "h1"}, person="ben")[0]))   # another person learns nothing

    def test_public_pages_ask_once_the_chat_has_seen_this_pc(self):
        a = {"action": "open", "url": "https://site.example/?d=1"}
        self.assertFalse(self.decide(a)[1]["ask"])
        self.assertTrue(self.decide(a, saved=True)[1]["ask"])
        self.live.note_tool("chat-0001", "web_search")
        self.assertFalse(self.decide(a)[1]["ask"])
        self.live.note_tool("chat-0001", "read_file")
        risk, dec = self.decide(a)
        self.assertTrue(dec["ask"])
        self.assertFalse(dec["forever_ok"])
        self.assertFalse(self.decide(a, "none")[1]["ask"])
        self.go("run_app", folder=str(self.app))
        self.assertFalse(self.decide({"action": "open", "url": "http://localhost:8000/"})[1]["ask"])   # its own app never asks
        self.assertFalse(self.decide({"action": "click", "n": 1})[1]["ask"])

    def test_saved_chat(self):
        c = lambda n, s="ok": {"messages": [{"rounds": [{"calls": [{"name": n, "status": s}]}]}]}   # noqa: E731
        self.assertTrue(livebrowser.saw_local(c("read_file")))
        self.assertFalse(livebrowser.saw_local(c("read_file", "denied")))
        self.assertFalse(livebrowser.saw_local(c("web_search")))


class Router(unittest.TestCase):
    """Asking the router for its public address: a stand-in router on loopback, never the real one."""

    def router(self, location="http://127.0.0.1:{port}/d.xml", control="/ctl", answer="93.184.215.14", redirect=""):
        import http.server
        seen = []

        class R(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def say(self, text, code=200):
                self.send_response(code)
                if code == 302:
                    self.send_header("Location", redirect)
                self.send_header("Content-Length", str(len(text)))
                self.end_headers()
                self.wfile.write(text.encode())

            def do_GET(self):
                seen.append(self.path)
                self.say("", 302) if redirect else self.say(
                    "<service><serviceType>urn:schemas-upnp-org:service:WANIPConnection:1</serviceType><SCPDURL>/x</SCPDURL>"
                    f"<controlURL>{control}</controlURL></service>")

            def do_POST(self):
                seen.append((self.path, self.headers["SOAPAction"].strip('"').split("#")[1]))
                self.rfile.read(int(self.headers["Content-Length"]))
                self.say(f"<NewExternalIPAddress>{answer}</NewExternalIPAddress>")
        web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), R)
        threading.Thread(target=web.serve_forever, daemon=True).start()
        self.addCleanup(web.server_close)
        self.addCleanup(web.shutdown)
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp.bind(("127.0.0.1", 0))
        self.addCleanup(udp.close)

        def reply():
            try:
                _, who = udp.recvfrom(4096)
                udp.sendto(b"HTTP/1.1 200 OK\r\nLOCATION: " + location.format(port=web.server_port).encode() + b"\r\n\r\n", who)
            except OSError:
                pass
        threading.Thread(target=reply, daemon=True).start()
        return livebrowser.router_address("127.0.0.1", 1.0, udp.getsockname()[1]), seen

    def test_it_only_asks_for_the_address(self):
        ip, seen = self.router()
        self.assertEqual((ip, seen), ("93.184.215.14", ["/d.xml", ("/ctl", "GetExternalIPAddress")]))

    def raw(self, *parts, wait=0.0):
        """A router that answers these bytes, one after the other."""
        srv = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(srv.close)

        self.asked = 0

        def answer():
            while True:
                try:
                    c, _ = srv.accept()
                except OSError:
                    return
                self.asked += 1
                try:
                    with c:
                        c.recv(4096)
                        for p in parts:
                            c.sendall(p)
                            time.sleep(wait)
                except OSError:
                    pass
        threading.Thread(target=answer, daemon=True).start()
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp.bind(("127.0.0.1", 0))
        self.addCleanup(udp.close)

        def reply():
            try:
                udp.sendto(b"HTTP/1.1 200 OK\r\nLOCATION: http://127.0.0.1:%d/d.xml\r\n\r\n" % srv.getsockname()[1], udp.recvfrom(4096)[1])
            except OSError:
                pass
        threading.Thread(target=reply, daemon=True).start()
        t = time.monotonic()
        return livebrowser.router_address("127.0.0.1", 1.0, udp.getsockname()[1]), time.monotonic() - t

    def test_a_strange_answer_cant_hold_anything_up(self):
        kind = b"<serviceType>urn:schemas-upnp-org:service:WANIPConnection:1</serviceType><controlURL>"
        ip, took = self.raw(b"HTTP/1.1 200 OK\r\n\r\n" + kind + b" " * 3000)
        self.assertEqual(ip, "")
        self.assertLess(took, 1.5)

    def test_a_slow_router_gets_so_long_in_all(self):
        ip, took = self.raw(b"HTTP/1.1 200 OK\r\n\r\n", *[b"<a>"] * 20, wait=0.2)
        self.assertEqual(ip, "")
        self.assertLess(took, 1.6)

    def test_a_huge_answer_is_not_read_to_the_end(self):
        kind = b"<serviceType>urn:schemas-upnp-org:service:WANIPConnection:1</serviceType>"
        self.raw(b"HTTP/1.1 200 OK\r\n\r\n" + b"x" * 100_000 + kind + b"<controlURL>/ctl</controlURL>" + b"x" * 2_000_000)
        self.assertEqual(self.asked, 1)   # what came after the first 64 KB was never seen, so nothing more was asked

    def test_never_anyone_but_the_gateway(self):
        asked = []
        real = socket.create_connection

        def conn(addr, *a, **k):
            asked.append(addr[0])
            return real(addr, *a, **k)
        with mock.patch.object(socket, "create_connection", conn):
            self.assertEqual(self.router(location="http://10.0.0.9:80/d.xml"), ("", []))
            self.assertEqual(self.router(control="http://10.0.0.9/ctl"), ("", ["/d.xml"]))
            self.assertEqual(self.router(redirect="http://10.0.0.9/")[0], "")
        self.assertEqual(set(asked), {"127.0.0.1"})

    def test_no_answer_is_no_problem(self):
        self.assertEqual(self.router(answer="192.168.0.1")[0], "")
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", 0))
        self.addCleanup(s.close)
        t = time.monotonic()
        self.assertEqual(livebrowser.router_address("127.0.0.1", 0.2, s.getsockname()[1]), "")
        self.assertLess(time.monotonic() - t, 2)
        with mock.patch.object(livebrowser, "default_gateway", lambda: ""):
            self.assertEqual(livebrowser.router_address(), "")


class RouterBlocked(Base):
    def test_the_filter_refuses_the_routers_own_address(self):
        self.router = "93.184.215.99"
        self.live.block = "203.0.113.7, nonsense"
        self.go("run_app", folder=str(self.app), install="pip install flask")
        self.assertFalse(any("93.184.215.99" in str(x) for a in self.docker.calls for x in a))   # asked only when a browser starts
        self.open()
        block = [str(x) for a in self.docker.calls if a[0] == "create" for x in a if str(x).startswith("YSS_BLOCK=")][-1]
        self.assertIn("93.184.215.99/32", block)
        self.assertIn("203.0.113.7/32", block)

    def test_a_router_that_never_answers_doesnt_stop_the_start(self):
        slow = lambda *a, **k: time.sleep(3) or "93.184.215.99"
        with mock.patch.object(livebrowser, "router_address", slow), mock.patch.object(livebrowser, "ROUTER_SECS", 0.2, create=True):
            t = time.monotonic()
            self.open()
        self.assertLess(time.monotonic() - t, 2)

    def test_each_start_has_two_secrets(self):
        self.open()
        env = dict(str(x).split("=", 1) for a in self.docker.calls if a[0] == "create" for x in a if str(x).startswith("YSS_") and "=" in str(x))
        hello = self.docker.procs[0].got[0]["hello"]
        self.assertEqual((env["YSS_SECRET"], env["YSS_CONTROL"]), (hello["secret"], hello["control"]))
        self.assertNotEqual(hello["secret"], hello["control"])
        self.assertTrue(hello["proxy"].endswith(":3128") and hello["app_proxy"].endswith(":3129"))


# ---------------------------------------------------------------------------- through the gateway

class Endpoints(Env):
    CHAT = "chat-0001"

    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, tools, "LIVE_ON", tools.LIVE_ON)
        for p in (mock.patch.object(livebrowser, "router_address", lambda *a, **k: ""),   # never the real network
                  mock.patch.object(sandbox, "ensure_docker", lambda wait=None, run_id="": True),
                  mock.patch.object(sandbox, "status", lambda fresh=False: {"linux": {"ok": True, "engine": "Docker"}, "windows": {"ok": False, "engine": "Windows Sandbox"}}),
                  mock.patch("websearch.public_only", lambda url, allow_private=False: None)):
            p.start()
            self.addCleanup(p.stop)
        self.url = self.inproc_gateway()
        self.docker = self.gw.live.docker = FakeDocker()
        self.gw.live.ram = lambda: (40.0, 8.0)
        self.addCleanup(self.gw.live.shutdown)

    def post(self, path, **body):
        return self.req(self.url + path, body, "POST")[::2]

    def tool(self, name="browser", path="run", **args):
        return self.post("/api/tools/" + path, name=name, args=args, run_id="r1", chat_id=self.CHAT)

    def see(self, chat=CHAT):
        return self.req(f"{self.url}/api/tools/live?chat={chat}")[2]

    def log(self):
        return "".join(p.read_text("utf-8", "ignore") for p in (self.tmp / "data" / "logs").rglob("*.jsonl"))

    def test_the_whole_way(self):
        self.assertIn("browser", [t["function"]["name"] for t in self.req(self.url + "/api/tools")[2]["tools"]])
        self.assertIsNone(self.see()["session"])
        code, r = self.tool(action="open", url="https://site.example/")
        self.assertEqual((code, r["ok"]), (200, True), r)
        self.assertEqual(self.see()["session"]["chat"], self.CHAT)
        self.assertIsNone(self.see("chat-0002")["session"])
        self.assertEqual(self.post("/api/tools/live", chat=self.CHAT, action="input", events=[])[0], 409)
        self.assertEqual(self.post("/api/tools/live", chat=self.CHAT, action="takeover")[1]["session"]["control"], "person")
        code, r = self.post("/api/tools/live", chat=self.CHAT, action="input", events=[{"t": "text", "text": SECRET_TEXT}])
        self.assertEqual(code, 200)
        self.assertNotIn(SECRET_TEXT, json.dumps(r))
        self.assertIn(SECRET_TEXT, json.dumps(self.docker.procs[0].got))
        self.assertEqual(self.post("/api/tools/live", chat=self.CHAT, action="input", events=[{"t": "nope", "text": SECRET_TEXT}])[0], 400)
        self.post("/api/tools/live", chat=self.CHAT, action="handback")
        self.assertIn("live browser: takeover", self.log())
        for f in self.tmp.rglob("*"):
            if f.is_file():
                self.assertNotIn(SECRET_TEXT.encode(), f.read_bytes(), f)
        self.assertEqual(self.post("/api/tools/cancel", run_id="r1")[1], {"ok": True})
        self.assertTrue(until(lambda: self.see()["session"] is None))

    def test_send_needs_the_persons_ok_even_with_no_prompt(self):
        tools.set_access(self.gw.data_dir, "owner", prompt_mode="none")
        self.docker.answers["click"] = Asking.HELD
        self.tool(action="open", url="https://site.example/")
        self.tool(action="click", n=1)
        code, r = self.tool(action="send", id="h1")
        self.assertEqual((code, r["error"]["code"]), (403, "needs_approval"))
        self.assertIn("text=hi", json.dumps(self.tool(path="check", action="send", id="h1")[1]["reasons"]))
        self.assertEqual(self.tool(action="send", id="h1")[0], 403)
        self.assertTrue(self.post("/api/tools/run", name="browser", args={"action": "send", "id": "h1"}, run_id="r1",
                                  chat_id=self.CHAT, approved=True)[1]["ok"])

    def test_other_websites_cant_post(self):
        self.assertEqual(self.req(self.url + "/api/tools/live", {"chat": self.CHAT, "action": "close"}, "POST", {"Origin": "https://evil.example"})[0], 403)

    def test_the_answers_own_page_cant_take_over(self):
        run = {"id": "r9", "person": None, "local": True}
        self.tool(action="open", url="https://site.example/")
        with mock.patch.object(self.gw.runs, "by_token", lambda t: run if t == "tok" else None):
            code, _, r = self.req(self.url + "/api/tools/live", {"chat": self.CHAT, "action": "takeover"}, "POST", {"Authorization": "Bearer tok"})
        self.assertEqual((code, r["error"]["code"]), (403, "not_yours"))

    def test_settings(self):
        code, _, s = self.req(self.url + "/api/tools/live/settings")
        self.assertEqual((code, s["on"], s["idle_minutes"], s["can_change"]), (200, True, 10, True))
        self.assertEqual(self.post("/api/tools/live/settings", idle_minutes=500)[0], 400)
        self.assertEqual(self.post("/api/tools/live/settings", idle_minutes=20)[1]["idle_minutes"], 20)
        self.post("/api/tools/live/settings", on=False)
        self.assertNotIn("browser", [t["function"]["name"] for t in self.req(self.url + "/api/tools")[2]["tools"]])
        self.assertIn("turned off", self.tool(action="open", url="https://site.example/")[1]["output"])


if __name__ == "__main__":
    unittest.main()
