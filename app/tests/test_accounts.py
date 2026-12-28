"""Tests for accounts (auth.py) and how the gateway uses them (server.auth = "accounts").

Run from the project folder:  python -m unittest discover -s tests -v
"Another device" is simulated by sending a Host header that isn't a localhost name: the gateway
only treats a request as coming from this PC itself when it is loopback AND addressed to localhost.
"""
import base64
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from common import Env, aictl, gateway  # noqa: F401  (sets up sys.path)

import auth

LAN = {"Host": "192.168.1.50:8080"}  # what a phone or other PC sends


class Primitives(unittest.TestCase):
    def test_rfc6238_vectors_and_replay(self):
        s = base64.b32encode(b"12345678901234567890").decode()
        for t, want in ((59, "94287082"), (1111111109, "07081804"), (1234567890, "89005924"),
                        (2000000000, "69279037"), (20000000000, "65353130")):
            self.assertEqual(auth.totp(s, t // 30), want[-6:], t)
        self.assertEqual(auth.totp_match(s, "287 082", now=59), 1)
        self.assertEqual(auth.totp_match(s, "287082", now=59 + 30), 1)  # one step of clock drift
        self.assertIsNone(auth.totp_match(s, "287082", now=59 + 90))
        self.assertIsNone(auth.totp_match(s, "287082", now=59, last_step=1))  # used once already
        self.assertIsNone(auth.totp_match(s, "abc", now=59))

    def test_password_hash(self):
        h = auth.hash_password("correct horse")
        self.assertTrue(h.startswith("scrypt$"))
        self.assertNotIn("correct", h)
        self.assertTrue(auth.check_password("correct horse", h))
        self.assertFalse(auth.check_password("correct hors", h))
        self.assertFalse(auth.check_password("x", "garbage"))

    def test_store(self):
        a = auth.Accounts(Path(tempfile.mkdtemp()))
        with self.assertRaises(auth.AuthError):
            a.add_user("owner", "short", "admin")
        with self.assertRaises(auth.AuthError):
            a.add_user("bad name!", "password123")
        a.add_user("owner", "password123", "admin", "this_pc", owner=True)
        with self.assertRaises(auth.AuthError):
            a.add_user("OWNER", "password123")  # names are case-insensitive
        with self.assertRaises(auth.AuthError):
            a.update_user("owner", role="user")  # keep at least one admin
        with self.assertRaises(auth.AuthError):
            a.check_login("owner", "wrong-password")
        with self.assertRaises(auth.AuthError):
            a.check_login("nobody", "password123")
        # two-step: code from the app, then each recovery code works once
        m = a.mfa_begin("owner")
        self.assertTrue(m["uri"].startswith("otpauth://totp/"))
        with self.assertRaises(auth.AuthError):
            a.mfa_confirm("owner", "000000")
        codes = a.mfa_confirm("owner", auth.totp(m["secret"], int(time.time() // 30)))
        self.assertEqual(len(codes), 8)
        t = a.check_login("owner", "password123")["ticket"]
        self.assertTrue(a.check_code(t, codes[0])["user"]["mfa"])
        t = a.check_login("owner", "password123")["ticket"]
        with self.assertRaises(auth.AuthError):
            a.check_code(t, codes[0])
        raw = (a.dir / "users.json").read_text()
        self.assertNotIn(codes[1], raw)  # only hashes are stored
        # tokens and sessions: only hashes stored, revocable
        tok = a.new_token("owner", "phone")
        sid = a.new_session("owner", "test")
        raw = (a.dir / "users.json").read_text() + (a.dir / "sessions.json").read_text()
        self.assertNotIn(tok, raw)
        self.assertNotIn(sid, raw)
        self.assertEqual(a.token_user(tok)["name"], "owner")
        a.revoke_token("owner", a.list_tokens("owner")[0]["id"])
        self.assertIsNone(a.token_user(tok))
        a.update_user("owner", password="new-password-1")  # a new password signs out everywhere
        self.assertIsNone(a.session_user(sid))


class Gateway(Env):
    auth = '"accounts"'
    require_token = '"auto"'

    def setup_owner(self, url):
        code, h, out = self.req(url + "/api/account", {"action": "setup", "username": "owner",
                                                       "password": "owner-password"})
        self.assertEqual(code, 200, out)
        return h["Set-Cookie"].split(";")[0]

    def login(self, url, user, pw, code=None, headers=LAN):
        st, h, out = self.req(url + "/api/login", {"username": user, "password": pw}, headers=headers)
        if out and out.get("mfa"):
            st, h, out = self.req(url + "/api/login", {"ticket": out["ticket"], "code": code}, headers=headers)
        return st, (h.get("Set-Cookie") or "").split(";")[0], out

    def test_first_run_this_pc_and_other_devices(self):
        url = self.inproc_gateway()
        # first run on this PC: the app offers to make the owner's account
        st = self.req(url + "/api/status")[2]["auth"]
        self.assertEqual((st["required"], st["ok"], st["setup"], st["mode"]), (True, False, True, "accounts"))
        self.assertEqual(self.req(url + "/api/profiles")[0], 401)
        # another device can't make it
        self.assertEqual(self.req(url + "/api/account", {"action": "setup", "username": "x",
                                                         "password": "password123"}, headers=LAN)[0], 401)
        self.setup_owner(url)
        self.assertEqual(self.req(url + "/api/account", {"action": "setup", "username": "y",
                                                         "password": "password123"})[0], 403)
        # this PC is now trusted as the owner without typing ("Trust this PC")
        st = self.req(url + "/api/status")[2]["auth"]
        self.assertEqual((st["ok"], st["user"]["name"], st["user"]["via"]), (True, "owner", "this_pc"))
        self.assertEqual(self.req(url + "/api/profiles")[0], 200)
        # another device must sign in, for /api and for the engine
        self.assertFalse(self.req(url + "/api/status", headers=LAN)[2]["auth"]["ok"])
        self.assertEqual(self.req(url + "/api/profiles", headers=LAN)[0], 401)
        self.assertEqual(self.req(url + "/v1/models", headers=LAN)[0], 401)
        code, cookie, _ = self.login(url, "owner", "owner-password")
        self.assertEqual(code, 200)
        signed = {**LAN, "Cookie": cookie}
        self.assertEqual(self.req(url + "/api/profiles", headers=signed)[0], 200)
        # sign out ends that session on the server, not just in the browser
        self.req(url + "/api/logout", {}, headers=signed)
        self.assertEqual(self.req(url + "/api/profiles", headers=signed)[0], 401)
        # a web page that points its own name at 127.0.0.1 (DNS rebinding) isn't "this PC"
        self.assertEqual(self.req(url + "/api/profiles", headers={"Host": "evil.example:8080"})[0], 401)

    def test_trust_this_pc_off(self):
        self.write_config()
        self.cfg_path.write_text(self.cfg_path.read_text().replace('auth = "accounts"',
                                                                   'auth = "accounts"\ntrust_this_pc = false'))
        url = self.inproc_gateway(aictl.load_config(self.cfg_path))
        self.setup_owner(url)  # first run still works on this PC
        self.assertEqual(self.req(url + "/api/profiles")[0], 401)  # but afterwards it signs in like others

    def test_two_step_code_and_rate_limit(self):
        url = self.inproc_gateway()
        self.setup_owner(url)
        m = self.req(url + "/api/account", {"action": "mfa_begin"})[2]
        self.assertIn("<svg", m["qr_svg"])
        code = auth.totp(m["secret"], int(time.time() // 30))
        out = self.req(url + "/api/account", {"action": "mfa_confirm", "code": code})[2]
        self.assertEqual(len(out["recovery"]), 8)
        # password alone isn't enough now
        st, h, out = self.req(url + "/api/login", {"username": "owner", "password": "owner-password"}, headers=LAN)
        self.assertEqual((st, out["mfa"]), (200, True))
        self.assertNotIn("Set-Cookie", h)
        with mock.patch("gateway.time.sleep"):
            self.assertEqual(self.req(url + "/api/login", {"ticket": out["ticket"], "code": "000000"},
                                      headers=LAN)[0], 401)
        fresh = self.req(url + "/api/account", {"action": "recovery", "password": "owner-password"})[2]["recovery"]
        st, cookie, _ = self.login(url, "owner", "owner-password", code=fresh[0])  # a recovery code instead
        self.assertEqual(st, 200)
        self.assertEqual(self.req(url + "/api/profiles", headers={**LAN, "Cookie": cookie})[0], 200)
        with mock.patch("gateway.time.sleep"):
            codes = [self.req(url + "/api/login", {"username": "owner", "password": "nope"}, headers=LAN)[0]
                     for _ in range(11)]
        self.assertEqual(codes[-1], 429)

    def test_users_permissions_and_own_chats(self):
        url = self.inproc_gateway()
        self.setup_owner(url)
        self.assertEqual(self.req(url + "/api/users", {"action": "add", "username": "kid",
                                                       "password": "kid-password"})[0], 200)
        users = self.req(url + "/api/users")[2]["users"]
        self.assertEqual([(u["name"], u["role"], u["tools"]) for u in users],
                         [("owner", "admin", "this_pc"), ("kid", "user", "none")])
        _, cookie, _ = self.login(url, "kid", "kid-password")
        kid = {**LAN, "Cookie": cookie}
        # a plain user can chat but not manage people or the server
        self.assertEqual(self.req(url + "/api/users", headers=kid)[0], 403)
        self.assertEqual(self.req(url + "/api/server", {"action": "unload"}, headers=kid)[0], 403)
        # each person has their own chats; the owner keeps the original folder
        chat = {"id": "kidchat-01", "title": "kid's", "messages": [{"role": "user", "content": "hello"}], "updated": 1}
        self.assertEqual(self.req(url + "/api/chats/kidchat-01", chat, method="PUT", headers=kid)[0], 200)
        self.assertEqual([c["id"] for c in self.req(url + "/api/chats", headers=kid)[2]], ["kidchat-01"])
        self.assertEqual(self.req(url + "/api/chats")[2], [])
        self.assertEqual(self.req(url + "/api/chats/kidchat-01")[0], 404)
        # the network view: each person sees only their own chats, and nobody without signing in
        self.assertEqual([n["chat"] for n in self.req(url + "/api/network", headers=kid)[2]["nodes"] if n["k"] == "chat"], ["kidchat-01"])
        self.assertEqual([n for n in self.req(url + "/api/network")[2]["nodes"] if n["k"] == "chat"], [])
        self.assertEqual(self.req(url + "/api/network", headers=LAN)[0], 401)
        self.assertTrue((self.tmp / "data" / "chats" / "users" / "kid" / "kidchat-01.json").exists())
        # disabling signs them out at once
        self.req(url + "/api/users", {"action": "update", "username": "kid", "disabled": True})
        self.assertEqual(self.req(url + "/api/chats", headers=kid)[0], 401)

    def test_sign_in_link_for_another_device(self):
        url = self.inproc_gateway()
        self.setup_owner(url)
        self.assertEqual(self.req(url + "/api/server", {"action": "link"})[2]["error"]["code"], "not_shared")
        with mock.patch.object(aictl, "is_sharing", return_value=True), \
                mock.patch.object(aictl, "share_urls", return_value=["http://192.168.1.10:8080"]):
            out = self.req(url + "/api/server", {"action": "link", "label": "Phone"})[2]
        self.assertTrue(out["link"].startswith("http://192.168.1.10:8080/#token=yss_"))  # fragment, not query
        tok = out["link"].split("#token=")[1]
        self.assertEqual(self.req(url + "/api/profiles", headers={**LAN, "Authorization": f"Bearer {tok}"})[0], 200)
        code, h, _ = self.req(url + "/api/login", {"token": tok}, headers=LAN)  # the app turns it into a session
        self.assertEqual(code, 200)
        acct = self.req(url + "/api/account")[2]
        self.assertEqual([t["label"] for t in acct["tokens"]], ["Phone"])
        self.assertNotIn("hash", acct["tokens"][0])
        self.req(url + "/api/account", {"action": "token_revoke", "id": acct["tokens"][0]["id"]})
        self.assertEqual(self.req(url + "/api/profiles", headers={**LAN, "Authorization": f"Bearer {tok}"})[0], 401)


class LegacyPassword(Env):
    """Upgrading: other PCs and phones set up with the old AI_TOKEN keep working as the owner."""
    auth = '"accounts"'
    token = "old-shared-password-123"

    def test_old_token_still_signs_in(self):
        url = self.inproc_gateway()
        bearer = {**LAN, "Authorization": f"Bearer {self.token}"}
        self.assertEqual(self.req(url + "/api/profiles", headers=bearer)[0], 200)
        self.assertEqual(self.req(url + "/api/login", {"token": self.token}, headers=LAN)[0], 200)
        with mock.patch("gateway.time.sleep"):
            self.assertEqual(self.req(url + "/api/login", {"token": "wrong"}, headers=LAN)[0], 401)


if __name__ == "__main__":
    unittest.main()


class CommandLine(Env):
    auth = '"accounts"'

    def test_user_commands_and_share_link(self):
        with mock.patch("getpass.getpass", return_value="first-password"):
            out = self.quiet(aictl.cmd_user, self.cfg, "add", "owner", None, None)
        self.assertIn("owner of this PC", out)
        with mock.patch("getpass.getpass", side_effect=["kid-password", "kid-password"]):
            self.quiet(aictl.cmd_user, self.cfg, "add", "kid", None, None)
        out = self.quiet(aictl.cmd_user, self.cfg, "list", None, None, None)
        self.assertIn("admin, tools: this_pc", out)
        self.assertIn("user, tools: none", out)
        with self.assertRaises(aictl.AiError):  # the last admin can't be demoted
            aictl.cmd_user(self.cfg, "set", "owner", "user", None)
        with mock.patch("getpass.getpass", side_effect=["a", "b"]), self.assertRaises(aictl.AiError):
            aictl.cmd_user(self.cfg, "passwd", "kid", None, None)
        # a sign-in link from the command line is a personal token for the owner, not a shared password
        with mock.patch.object(aictl, "is_sharing", return_value=True), \
                mock.patch.object(aictl, "share_urls", return_value=["http://192.168.1.10:8080"]):
            link = self.quiet(aictl.cmd_share, self.cfg, "link").strip()
        self.assertTrue(link.startswith("http://192.168.1.10:8080/#token=yss_"))
        self.assertEqual(aictl.accounts(self.cfg).token_user(link.split("#token=")[1])["name"], "owner")


class KeepAlive(Env):
    auth = '"accounts"'

    def test_unread_body_does_not_poison_the_next_request(self):
        """Signing out (or any request refused before its body is read) on a kept-alive connection:
        the next request must not be read as '{}GET /'."""
        import http.client
        url = self.inproc_gateway()
        conn = http.client.HTTPConnection("127.0.0.1", int(url.rsplit(":", 1)[1]), timeout=10)
        for path in ("/api/logout", "/api/users"):  # answered without reading the body / refused (401)
            conn.request("POST", path, b'{"x": 1}', {"Content-Type": "application/json", **LAN})
            conn.getresponse().read()
            conn.request("GET", "/", headers=LAN)  # http.client reconnects if the server closed it
            r = conn.getresponse()
            r.read()
            self.assertEqual(r.status, 200)
        conn.close()


class PasswordInsteadOfTokens(Env):
    """Other PCs and the phone app sign in with a username and password and keep the token they get."""
    auth = '"accounts"'

    def test_want_token_mfa_and_remote_sign_in(self):
        url = self.inproc_gateway()
        self.req(url + "/api/account", {"action": "setup", "username": "YSSVirus", "password": "owner-password"})
        st, _, out = self.req(url + "/api/login", {"username": "YSSVirus", "password": "owner-password",
                                                   "want_token": True, "label": "Phone"}, headers=LAN)
        self.assertEqual(st, 200)
        self.assertTrue(out["token"].startswith("yss_"))
        self.assertEqual(self.req(url + "/api/profiles", headers={**LAN, "Authorization": f"Bearer {out['token']}"})[0], 200)
        self.assertNotIn("token", self.req(url + "/api/login", {"username": "YSSVirus", "password": "owner-password"},
                                           headers=LAN)[2])  # only when asked for
        # the helper another PC uses, with two-step sign-in on
        m = self.req(url + "/api/account", {"action": "mfa_begin"})[2]
        self.req(url + "/api/account", {"action": "mfa_confirm", "code": auth.totp(m["secret"], int(time.time() // 30))})
        res = aictl.sign_in_remote(url, "YSSVirus", "owner-password", label="Laptop")
        self.assertTrue(res["mfa"])
        step = int(time.time() // 30) + 1  # the confirm above used the current step; codes can't be reused
        with mock.patch("auth.time.time", return_value=step * 30.0):
            res = aictl.sign_in_remote(url, ticket=res["ticket"], code=auth.totp(m["secret"], step), label="Laptop")
        self.assertTrue(res["token"].startswith("yss_"))
        labels = [t["label"] for t in self.req(url + "/api/account")[2]["tokens"]]
        self.assertIn("Laptop", labels)
        with mock.patch("gateway.time.sleep"), self.assertRaises(aictl.AiError):
            aictl.sign_in_remote(url, "YSSVirus", "wrong-password")

    def test_default_owner_from_env(self):
        with mock.patch.dict("os.environ", {"AI_ADMIN_USER": "YSSVirus", "AI_ADMIN_PASSWORD": "from-env-pass1"}):
            url = self.inproc_gateway()
        users = self.req(url + "/api/users")[2]["users"]
        self.assertEqual([(u["name"], u["role"], u["owner"]) for u in users], [("YSSVirus", "admin", True)])
        self.assertEqual(self.req(url + "/api/login", {"username": "YSSVirus", "password": "from-env-pass1"}, headers=LAN)[0], 200)
        # never overwrites: a second start with other values changes nothing
        with mock.patch.dict("os.environ", {"AI_ADMIN_USER": "other", "AI_ADMIN_PASSWORD": "other-pass-1"}):
            url2 = self.inproc_gateway()
        self.assertEqual([u["name"] for u in self.req(url2 + "/api/users")[2]["users"]], ["YSSVirus"])


class FirstRunStart(Env):
    """A brand-new install has no owner account: `ai start app/web` must still open the window,
    where the owner's account is made, instead of stopping at "the server wants a password"."""
    auth = '"accounts"'

    def test_start_web_opens_before_any_account_exists(self):
        with mock.patch("webbrowser.open") as wb:
            out = self.quiet(aictl.cmd_start, self.cfg, "web", None)
        wb.assert_called_once_with(aictl.gateway_url(self.cfg))
        self.assertIn("make the owner's account", out)

    def test_other_errors_still_stop_start(self):
        err = aictl.AiError("server said 500 for /api/server")
        real = aictl.api
        def boom(cfg, path, *a, **kw):
            if path == "/api/server":
                raise err
            return real(cfg, path, *a, **kw)
        with mock.patch.object(aictl, "api", boom), mock.patch("webbrowser.open") as wb:
            with self.assertRaises(aictl.AiError):
                self.quiet(aictl.cmd_start, self.cfg, "web", None)
        wb.assert_not_called()
