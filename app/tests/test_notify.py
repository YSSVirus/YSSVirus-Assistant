"""Phone notifications (notify.py): when to ping, what the ping says, settings per person, and the gateway API.
Nothing is sent over the network: the sender is swapped for one that records."""
from __future__ import annotations

import shutil
import tempfile
import time
import unittest
from pathlib import Path

from common import Env, aictl  # noqa: F401  (sets up sys.path)

import notify

LAN = {"Host": "192.168.1.50:8080"}


class Rules(unittest.TestCase):
    def s(self, **kw):
        return {**notify.DEFAULTS, "on": True, "topic": "yss-x", **kw}

    def test_when(self):
        sh = notify.Notifier.should
        self.assertFalse(sh(self.s(on=False), 99, True, False))
        self.assertFalse(sh(self.s(topic=""), 99, True, False))
        # away: long AND not on screen
        self.assertTrue(sh(self.s(), 31, True, False))
        self.assertFalse(sh(self.s(), 31, False, False))
        self.assertFalse(sh(self.s(), 10, True, False))
        # long: on screen or not
        self.assertTrue(sh(self.s(when="long"), 31, False, False))
        self.assertFalse(sh(self.s(when="long"), 29, False, False))
        # always
        self.assertTrue(sh(self.s(when="always"), 1, False, False))
        # errors can be left out
        self.assertFalse(sh(self.s(when="always", errors=False), 99, True, True))


class Store(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.sent = []
        self.n = notify.Notifier(self.dir, sender=lambda s, t, b, g: (self.sent.append((s["topic"], t, b)), (True, ""))[1])
        self.n._send_bg = lambda s, t, b, g: self.n.sender(s, t, b, g)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_turning_on_makes_a_random_topic_per_person(self):
        a = self.n.update("owner", {"on": True})
        b = self.n.update("sam", {"on": True})
        self.assertTrue(a["topic"].startswith("yss-") and len(a["topic"]) > 20)
        self.assertNotEqual(a["topic"], b["topic"])
        self.assertEqual(self.n.get("owner")["topic"], a["topic"])  # kept on disk
        c = self.n.update("owner", {"new_topic": True})
        self.assertNotEqual(c["topic"], a["topic"])
        self.assertEqual(c["subscribe_url"], "https://ntfy.sh/" + c["topic"])

    def test_bad_values_are_refused(self):
        with self.assertRaises(ValueError):
            self.n.update("owner", {"when": "sometimes"})
        with self.assertRaises(ValueError):
            self.n.update("owner", {"server": "ftp://x"})
        self.assertEqual(self.n.update("owner", {"server": "https://ntfy.example.org/"})["server"], "https://ntfy.example.org")

    def test_ping_says_only_ready_time_and_title(self):
        self.n.update("owner", {"on": True})
        self.assertTrue(self.n.answer_done("owner", {"seconds": 95, "hidden": True, "chat_title": "Netscope"})["sent"])
        topic, title, body = self.sent[-1]
        self.assertEqual(title, "Answer ready")
        # the time is this PC's clock (v56: the owner checks when things were done)
        self.assertRegex(body, r"^Done at \d\d:\d\d \(took 1 min 35 s\)\. Chat: Netscope$")
        # flood guard, then title left out
        self.assertFalse(self.n.answer_done("owner", {"seconds": 95, "hidden": True})["sent"])
        self.n.last.clear()
        self.n.update("owner", {"title": False})
        self.n.answer_done("owner", {"seconds": 40, "hidden": True, "chat_title": "Secret"})
        self.assertRegex(self.sent[-1][2], r"^Done at \d\d:\d\d \(took 40 s\)\.$")

    def test_took_text(self):
        self.assertEqual(notify.took_text(42), "42 s")
        self.assertEqual(notify.took_text(185), "3 min 5 s")
        self.assertEqual(notify.took_text(4320), "1 h 12 min")

    def test_stopped_or_watching_sends_nothing(self):
        self.n.update("owner", {"on": True})
        self.assertFalse(self.n.answer_done("owner", {"seconds": 300, "hidden": True, "stopped": True})["sent"])
        self.assertFalse(self.n.answer_done("owner", {"seconds": 300, "hidden": False})["sent"])
        self.assertEqual(self.sent, [])


class GatewayNotify(Env):
    auth = '"accounts"'

    def setUp(self):
        super().setUp()
        self.url = self.inproc_gateway()
        self.sent = []
        self.gw.notifier.sender = lambda s, t, b, g: (self.sent.append((s["topic"], t, b)), (True, ""))[1]
        self.gw.notifier._send_bg = lambda s, t, b, g: self.gw.notifier.sender(s, t, b, g)
        self.req(self.url + "/api/account", {"action": "setup", "username": "owner1", "password": "owner-password"})

    def tearDown(self):
        self.gw.exiting = True
        super().tearDown()

    def test_api(self):
        st, _, info = self.req(self.url + "/api/notify")
        self.assertEqual(st, 200)
        self.assertFalse(info["on"])
        st, _, info = self.req(self.url + "/api/notify", {"on": True, "when": "always"})
        self.assertEqual(st, 200)
        self.assertTrue(info["topic"] and info["qr_svg"].startswith("<svg"))
        self.assertEqual(self.req(self.url + "/api/notify", {"when": "nope"})[0], 400)
        self.assertTrue(self.req(self.url + "/api/notify/test", {})[2]["sent"])
        self.assertTrue(self.req(self.url + "/api/notify/done", {"seconds": 3})[2]["sent"])
        self.assertEqual([t for _, t, _ in self.sent], ["YSSVirus Assistant", "Answer ready"])
        # signed-out LAN devices get nothing
        self.assertEqual(self.req(self.url + "/api/notify", headers=LAN)[0], 401)


if __name__ == "__main__":
    unittest.main()
