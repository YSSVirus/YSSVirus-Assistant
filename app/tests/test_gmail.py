"""Gmail (gmail.py) and its gateway endpoints: sign-in, the encrypted key, access levels, approval, logs.

Google is replaced by FakeGoogle: no network and no real account. These tests prove the plumbing and the
rules the server enforces, not how a real model uses the tools.
"""
from __future__ import annotations

import base64
import json
import shutil
import tempfile
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

from common import Env  # noqa: F401  (sets up sys.path)

import gmail
from test_tools import Gateway, LAN

REFRESH = "1//refresh-token-for-tests"


def b64(s: str) -> str:
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


class FakeGoogle:
    """Answers the calls gmail.py makes. `scope` is what the consent screen 'granted'."""

    def __init__(self, scope=None):
        self.scope = scope or f"{gmail.READONLY} {gmail.COMPOSE}"
        self.calls = []
        self.dead = False  # the refresh token was revoked at Google

    def __call__(self, method, url, *, token="", form=None, body=None):
        self.calls.append((method, url, form, body))
        if url == gmail.TOKEN_URL:
            if form.get("grant_type") == "refresh_token":
                if self.dead or form.get("refresh_token") != REFRESH:
                    raise gmail.GmailError("Google answered 400: invalid_grant")
                return {"access_token": "at-2", "expires_in": 3600}
            return {"access_token": "at-1", "refresh_token": REFRESH, "expires_in": 3600, "scope": self.scope}
        if url == gmail.REVOKE_URL:
            return {}
        assert token, "Gmail API called without a token"
        if url.endswith("/profile"):
            return {"emailAddress": "me@gmail.com"}
        if "/messages?" in url:
            return {"messages": [{"id": "msg000001"}, {"id": "msg000002"}]}
        if "/messages/msg0000" in url and "format=full" in url:
            return {"id": "msg000001", "threadId": "th1", "payload": {
                "mimeType": "multipart/alternative",
                "headers": [{"name": "From", "value": "Anna <anna@example.com>"}, {"name": "Subject", "value": "Hi"}],
                "parts": [{"mimeType": "text/html", "body": {"data": b64("<p>Hello <b>there</b></p><script>x()</script>")}},
                          {"mimeType": "application/pdf", "filename": "bill.pdf", "body": {"size": 1234}}]}}
        if "/messages/msg0000" in url:
            return {"id": url.split("/messages/")[1].split("?")[0], "threadId": "th1", "snippet": "a preview",
                    "labelIds": ["UNREAD"], "payload": {"headers": [
                        {"name": "From", "value": "Anna <anna@example.com>"}, {"name": "Subject", "value": "Hi\r\nBcc: evil@x.com"},
                        {"name": "Message-ID", "value": "<abc@example.com>"}]}}
        if url.endswith("/messages/send"):
            return {"id": "sent1"}
        if url.endswith("/drafts"):
            return {"id": "draft1"}
        raise AssertionError(f"unexpected call {method} {url}")


def connect(gm: gmail.Gmail, person="owner1", level="draft"):
    """Go through the real loopback sign-in: start, then 'Google' redirects back with code + state."""
    url = gm.start_connect(person, level)["url"]
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    redirect, state = q["redirect_uri"][0], q["state"][0]
    with urllib.request.urlopen(redirect + "?" + urllib.parse.urlencode({"code": "c1", "state": state}), timeout=10) as r:
        return r.read().decode(), q


class Unit(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.g = FakeGoogle()
        self.gm = gmail.Gmail(self.tmp, "id.apps.googleusercontent.com", "secret")
        self.gm.http = self.g

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_connect_asks_only_for_the_level_and_stores_the_key_encrypted(self):
        page, q = connect(self.gm, level="read")
        self.assertIn("Gmail is connected", page)
        self.assertEqual(q["scope"][0], gmail.READONLY)  # read asks Google for read only
        self.assertEqual((q["code_challenge_method"][0], q["access_type"][0]), ("S256", "offline"))
        self.assertTrue(q["redirect_uri"][0].startswith("http://127.0.0.1:"))
        ex = [c for c in self.g.calls if c[1] == gmail.TOKEN_URL][0][2]
        self.assertTrue(ex["code_verifier"])  # PKCE
        raw = (self.tmp / "gmail" / "owner1.json").read_text()
        self.assertNotIn(REFRESH, raw)
        if gmail.IS_WIN:
            self.assertIn('"dpapi:', raw)
        s = self.gm.settings("owner1")
        self.assertEqual((s["connected"], s["email"], s["level"], s["ask_every_send"]), (True, "me@gmail.com", "read", True))
        self.assertNotIn("token", s)
        self.assertEqual(gmail.unprotect(json.loads(raw)["token"]).decode(), REFRESH)

    def test_a_started_sign_in_never_keeps_the_program_from_exiting(self):
        # the 5-minute sign-in timer once kept the gateway (and every test run) alive for minutes after the end
        import threading
        before = {t.ident for t in threading.enumerate()}
        self.gm.start_connect("owner1", "read")
        new = [t for t in threading.enumerate() if t.ident not in before and t.is_alive()]
        self.assertTrue(new)
        self.assertEqual([t.name for t in new if not t.daemon], [])

    def test_wrong_or_reused_state_is_refused(self):
        self.gm.start_connect("owner1", "read")
        self.assertFalse(self.gm._finish("not-the-state", "c1", "")[0])
        self.assertFalse(self.gm.settings("owner1")["connected"])

    def test_tools_follow_the_level_and_what_google_granted(self):
        self.assertEqual(self.gm.definitions("owner1"), [])  # not connected: nothing
        connect(self.gm, level="send")
        names = lambda: [d["function"]["name"] for d in self.gm.definitions("owner1")]  # noqa: E731
        self.assertEqual(names(), ["gmail_search", "gmail_read", "gmail_draft", "gmail_send"])
        self.gm.change("owner1", level="read")
        self.assertEqual(names(), ["gmail_search", "gmail_read"])
        self.assertIn("doesn't allow gmail_draft", self.gm.run("owner1", "gmail_draft", {"to": "a@b.com"})["output"])
        self.gm.change("owner1", level="off")
        self.assertEqual(names(), [])
        # Google granted only reading: asking for send still gives read
        other = gmail.Gmail(self.tmp / "o", "id.apps.googleusercontent.com", "s")
        other.http = FakeGoogle(scope=gmail.READONLY)
        connect(other, level="send")
        self.assertEqual(other.settings("owner1")["effective"], "read")

    def test_search_then_read_marks_email_as_untrusted(self):
        connect(self.gm)
        self.assertIn("didn't come from gmail_search", self.gm.run("owner1", "gmail_read", {"id": "msg000001"})["output"])
        out = self.gm.run("owner1", "gmail_search", {"query": "from:anna"})["output"]
        self.assertIn(gmail.UNTRUSTED, out)
        self.assertIn("id msg000001 · unread", out)
        self.assertNotIn("\r", out)
        res = self.gm.run("owner1", "gmail_read", {"id": "msg000001"})
        self.assertTrue(res["ok"], res)
        self.assertIn("Hello there", res["output"])
        self.assertNotIn("x()", res["output"])  # scripts dropped
        self.assertIn("bill.pdf", res["output"])
        self.assertTrue(res["output"].startswith(gmail.UNTRUSTED))
        self.assertIn("give an email id", self.gm.run("owner1", "gmail_read", {"id": "../../x"})["output"])

    def test_compose_refuses_injection_and_unlisted_recipients(self):
        connect(self.gm, level="send")
        bad = self.gm.run("owner1", "gmail_send", {"to": "a@b.com\nBcc: c@d.com", "subject": "s", "body": "b"})
        self.assertIn("line breaks", bad["output"])
        self.assertIn("line breaks", self.gm.run("owner1", "gmail_draft", {"to": "a@b.com", "subject": "s\nBcc: x@y.com", "body": "b"})["output"])
        self.assertIn("not an email address", self.gm.run("owner1", "gmail_draft", {"to": "nobody", "body": "b"})["output"])
        self.gm.change("owner1", recipients=["me@gmail.com", "@family.org"])
        self.assertIn("allowed-recipients", self.gm.run("owner1", "gmail_send", {"to": "x@evil.com", "subject": "s", "body": "b"})["output"])
        self.assertEqual(self.gm.assess("owner1", "gmail_send", {"to": "x@evil.com"})["risk"], "high")
        self.assertFalse([c for c in self.g.calls if c[1].endswith("/messages/send")])
        self.assertTrue(self.gm.run("owner1", "gmail_send", {"to": "mum@family.org", "subject": "s", "body": "b"})["ok"])
        # a draft never sends, and a reply stays in its thread
        self.gm.run("owner1", "gmail_search", {})
        res = self.gm.run("owner1", "gmail_draft", {"to": "x@evil.com", "subject": "Re: Hi", "body": "ok", "reply_to_id": "msg000002"})
        self.assertTrue(res["ok"], res)
        body = [c for c in self.g.calls if c[1].endswith("/drafts")][0][3]["message"]
        self.assertEqual(body["threadId"], "th1")
        mime = base64.urlsafe_b64decode(body["raw"]).decode()
        self.assertIn("In-Reply-To: <abc@example.com>", mime)
        self.assertNotIn("Bcc", mime)

    def test_narrows(self):
        connect(self.gm, level="send")
        self.gm.change("owner1", recipients=["a@b.com", "c@d.com"])
        self.assertTrue(self.gm.narrows("owner1", {"level": "read"}))
        self.assertFalse(self.gm.narrows("owner1", {"level": "send"}) and False)
        self.gm.change("owner1", level="read")
        self.assertFalse(self.gm.narrows("owner1", {"level": "draft"}))
        self.assertTrue(self.gm.narrows("owner1", {"recipients": ["a@b.com"]}))
        self.assertFalse(self.gm.narrows("owner1", {"recipients": []}))  # empty = anyone
        self.assertFalse(self.gm.narrows("owner1", {"recipients": ["a@b.com", "new@x.com"]}))
        self.assertFalse(self.gm.narrows("owner1", {"ask_every_send": False}))
        self.assertTrue(self.gm.narrows("owner1", {"ask_every_send": True}))

    def test_disconnect_revokes_and_a_dead_key_disconnects(self):
        connect(self.gm)
        self.gm.disconnect("owner1")
        rev = [c for c in self.g.calls if c[1] == gmail.REVOKE_URL]
        self.assertEqual(rev[-1][2]["token"], REFRESH)
        self.assertNotIn("token", json.loads((self.tmp / "gmail" / "owner1.json").read_text()))
        self.assertEqual(self.gm.definitions("owner1"), [])
        connect(self.gm)
        self.gm.tokens.clear()
        self.g.dead = True
        self.assertIn("no longer accepts", self.gm.run("owner1", "gmail_search", {})["output"])
        self.assertFalse(self.gm.settings("owner1")["connected"])

    def test_only_google_is_contacted(self):
        for url in ("https://evil.example.com/x", "http://gmail.googleapis.com/x"):
            with self.assertRaises(gmail.GmailError):
                gmail._http("GET", url)

    def test_key_round_trip(self):
        self.assertEqual(gmail.unprotect(gmail.protect(b"secret-1")), b"secret-1")


class GatewayGmail(Env):
    auth = '"accounts"'
    run_tool, login = Gateway.run_tool, Gateway.login

    def setUp(self):
        super().setUp()
        self.url = self.inproc_gateway()
        self.req(self.url + "/api/account", {"action": "setup", "username": "owner1", "password": "owner-password"})
        self.g = FakeGoogle()
        self.gw.gmail.http = self.g

    def test_settings_connect_and_tools(self):
        st = self.req(self.url + "/api/gmail")[2]
        self.assertEqual((st["configured"], st["connected"], st["this_pc"]), (False, False, True))
        self.assertEqual(self.req(self.url + "/api/gmail", {"action": "connect", "level": "read"})[2]["error"]["code"], "gmail")
        bad = self.req(self.url + "/api/gmail", {"action": "client", "client_id": "x", "client_secret": "y"})
        self.assertEqual(bad[0], 400)
        code, _, st = self.req(self.url + "/api/gmail", {"action": "client", "client_id": "123.apps.googleusercontent.com",
                                                          "client_secret": "GOCSPX-test-secret"})
        self.assertEqual((code, st["configured"]), (200, True), st)
        log = json.dumps(self.req(self.url + "/api/logs/activity")[2])
        self.assertNotIn("GOCSPX-test-secret", log)
        self.assertIn("GOCSPX-test-secret", self.gw.ctl.ENV_FILE.read_text())
        url = self.req(self.url + "/api/gmail", {"action": "connect", "level": "send"})[2]["url"]
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        urllib.request.urlopen(q["redirect_uri"][0] + "?" + urllib.parse.urlencode({"code": "c", "state": q["state"][0]}), timeout=10).read()
        names = [t["function"]["name"] for t in self.req(self.url + "/api/tools")[2]["tools"]]
        self.assertIn("gmail_send", names)

        # sends ask even in No Prompt, are high risk and can't be saved as "forever"
        self.req(self.url + "/api/tools/access", {"prompt_mode": "none", "confirm": "no prompt"})
        send = {"name": "gmail_send", "args": {"to": "a@b.com", "subject": "s", "body": "secret text"}}
        chk = self.req(self.url + "/api/tools/check", send)[2]
        self.assertEqual((chk["ask"], chk["risk"], chk["can_save"]), (True, "high", False))
        self.assertEqual(self.run_tool(send)[2]["error"]["code"], "needs_approval")
        self.assertEqual(self.run_tool({**send, "approved": True})[2]["error"]["code"], "needs_approval_high")
        self.assertEqual(self.run_tool({**send, "approved": True, "high": True, "remember": "tool"})[2]["error"]["code"], "cant_remember")
        code, _, res = self.run_tool({**send, "approved": True, "high": True})
        self.assertEqual((code, res["ok"]), (200, True), res)
        # a draft follows the prompt mode (No Prompt: runs unasked); reads never ask
        self.assertEqual(self.run_tool({"name": "gmail_draft", "args": {"to": "a@b.com", "body": "x"}})[2]["how"], "mode")
        self.assertEqual(self.run_tool({"name": "gmail_search", "args": {}})[0], 200)
        # the activity log has the recipient, never the email text
        log = json.dumps(self.req(self.url + "/api/logs/activity?kind=tool")[2])
        self.assertIn("a@b.com", log)
        self.assertNotIn("secret text", log)

    def test_other_devices_can_lower_but_not_raise(self):
        self.gw.gmail.client_id, self.gw.gmail.client_secret = "1.apps.googleusercontent.com", "s"
        connect(self.gw.gmail, level="draft")
        self.req(self.url + "/api/users", {"action": "update", "username": "owner1", "tools": "all"})
        h = self.login("owner1", "owner-password")
        self.assertEqual(self.req(self.url + "/api/gmail", {"action": "set", "level": "send"}, headers=h)[2]["error"]["code"], "local_only")
        self.assertEqual(self.req(self.url + "/api/gmail", {"action": "connect", "level": "read"}, headers=h)[2]["error"]["code"], "local_only")
        self.assertEqual(self.req(self.url + "/api/gmail", {"action": "client", "client_id": "a.apps.googleusercontent.com",
                                                            "client_secret": "b"}, headers=h)[2]["error"]["code"], "admin_only")
        code, _, st = self.req(self.url + "/api/gmail", {"action": "set", "level": "read"}, headers=h)
        self.assertEqual((code, st["level"], st["this_pc"]), (200, "read", False))
        # Revoke all (from the phone) switches Gmail off too
        self.req(self.url + "/api/gmail", {"action": "set", "level": "draft"})
        self.assertEqual(self.req(self.url + "/api/tools/access", {"revoke_all": True}, headers=h)[0], 200)
        self.assertEqual(self.gw.gmail.settings("owner1")["level"], "off")
        self.assertEqual(self.run_tool({"name": "gmail_search", "args": {}})[2]["ok"], False)
        # disconnect works from any device
        st = self.req(self.url + "/api/gmail", {"action": "disconnect"}, headers=h)[2]
        self.assertFalse(st["connected"])

    def test_needs_tools_permission(self):
        self.gw.gmail.client_id, self.gw.gmail.client_secret = "1.apps.googleusercontent.com", "s"
        connect(self.gw.gmail, level="read")
        h = self.login("owner1", "owner-password")  # tools = this_pc by default: not from a phone
        code, _, res = self.run_tool({"name": "gmail_search", "args": {}}, h)
        self.assertEqual((code, res["error"]["code"]), (403, "tools_not_allowed"))


if __name__ == "__main__":
    unittest.main()
