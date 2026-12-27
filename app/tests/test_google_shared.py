"""Gmail and Google Calendar share one Google OAuth client. Google's revoke cancels the whole grant for that client
and account, so disconnecting one must not cut off the other: it only removes its own key here while the other is
still connected, and says so. Each sign-in also asks only for its own scopes, so neither token can reach the other's
data. Google is replaced by the stand-ins from test_gmail / test_gcal: no network, no real account."""
from __future__ import annotations

import urllib.parse

from common import Env  # noqa: F401  (sets up sys.path)

import gcal
import gmail
import test_gcal
import test_gmail


class SharedGoogle(Env):
    auth = '"accounts"'

    def setUp(self):
        super().setUp()
        self.url = self.inproc_gateway()
        self.req(self.url + "/api/account", {"action": "setup", "username": "owner1", "password": "owner-password"})
        self.cal_google = test_gcal.FakeGoogle()
        self._orig = gcal._request
        gcal._request = self.cal_google
        self.gm_google = test_gmail.FakeGoogle()
        self.gw.gmail.http = self.gm_google
        for c in (self.gw.calendar, self.gw.gmail):
            c.client_id, c.client_secret = "client-id.apps.googleusercontent.com", "client-secret"

    def tearDown(self):
        gcal._request = self._orig
        super().tearDown()

    def connect_both(self):
        cal = self.gw.calendar
        cal.start_signin("owner", "read")  # the owner's calendar settings are kept as "owner"
        sig = cal.signins["owner"]
        self.assertTrue(cal._finish("owner", sig, {"state": [sig["state"]], "code": ["c"]})[0])
        test_gmail.connect(self.gw.gmail, person="owner1", level="read")  # Gmail keeps them by account name
        self.assertTrue(self.req(self.url + "/api/calendar")[2]["connected"])
        self.assertTrue(self.req(self.url + "/api/gmail")[2]["connected"])

    def revokes(self):
        return ([c for c in self.cal_google.calls if c[1] == gcal.REVOKE_URL],
                [c for c in self.gm_google.calls if c[1] == gmail.REVOKE_URL])

    def tool_names(self):
        info = self.req(self.url + "/api/tools")[2]
        return [d["function"]["name"] for d in info["tools"] + info["memory_tools"]]

    def test_calendar_disconnect_keeps_gmail(self):
        self.connect_both()
        st, _, r = self.req(self.url + "/api/calendar", {"action": "disconnect"})
        self.assertEqual((st, r.get("revoke_skipped")), (200, "gmail"), r)
        self.assertEqual(self.revokes(), ([], []), "nothing revoked at Google while Gmail still uses the grant")
        self.assertFalse(self.gw.calendar._token_file("owner").exists(), "the calendar key is gone from this PC")
        self.assertFalse(self.req(self.url + "/api/calendar")[2]["connected"])
        self.assertNotIn("calendar_list_events", self.tool_names())
        self.assertTrue(self.req(self.url + "/api/gmail")[2]["connected"])
        # the last one out revokes at Google
        st, _, r = self.req(self.url + "/api/gmail", {"action": "disconnect"})
        self.assertEqual((st, "revoke_skipped" in r), (200, False), r)
        self.assertEqual(len(self.revokes()[1]), 1)

    def test_gmail_disconnect_keeps_calendar(self):
        self.connect_both()
        st, _, r = self.req(self.url + "/api/gmail", {"action": "disconnect"})
        self.assertEqual((st, r.get("revoke_skipped"), r["connected"]), (200, "calendar", False), r)
        self.assertEqual(self.revokes(), ([], []))
        self.assertTrue(self.req(self.url + "/api/calendar")[2]["connected"])
        self.assertIn("calendar_list_events", self.tool_names())
        st, _, r = self.req(self.url + "/api/calendar", {"action": "disconnect"})
        self.assertEqual((st, r["revoked_at_google"], "revoke_skipped" in r), (200, True, False), r)
        self.assertEqual(len(self.revokes()[0]), 1)

    def test_alone_each_still_revokes(self):
        test_gmail.connect(self.gw.gmail, person="owner1", level="read")
        r = self.req(self.url + "/api/gmail", {"action": "disconnect"})[2]
        self.assertNotIn("revoke_skipped", r)
        self.assertEqual(len(self.revokes()[1]), 1)

    def test_a_dead_gmail_key_is_dropped_without_a_revoke(self):
        test_gmail.connect(self.gw.gmail, person="owner1", level="read")
        self.gm_google.dead = True
        self.gw.gmail.tokens.clear()  # the short-lived access token ran out: the next call asks Google again
        with self.assertRaises(gmail.GmailError):
            self.gw.gmail._access("owner1")
        self.assertFalse(self.gw.gmail.connected("owner1"))
        self.assertEqual(self.revokes()[1], [], "the grant is already gone: nothing to revoke")

    def test_each_sign_in_asks_only_for_its_own_scopes(self):
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.gw.gmail.start_connect("owner1", "send")["url"]).query)
        self.assertTrue(set(q["scope"][0].split()) <= {gmail.READONLY, gmail.COMPOSE}, q["scope"])
        self.assertNotEqual(q.get("include_granted_scopes", ["false"])[0], "true")
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.gw.calendar.start_signin("owner", "full")).query)
        self.assertTrue(set(q["scope"][0].split()) <= {gcal.READ_SCOPE, gcal.EVENTS_SCOPE}, q["scope"])
        self.assertNotEqual(q.get("include_granted_scopes", ["false"])[0], "true")


if __name__ == "__main__":
    import unittest
    unittest.main()
