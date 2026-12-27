"""Answers that run on the AI PC (runner.py + /api/runs): the device that asked can go away.

No real browser here: a fake spawn records the command line, and the test plays the runner page itself
(claim, job, beats, done) over HTTP, exactly as web/js/chat.js runJob() does.
"""
from __future__ import annotations

import json
import time
import unittest
from urllib.parse import urlsplit

from common import Env  # noqa: F401  (puts the project on sys.path)

import runner  # noqa: E402

LAN = {"Host": "192.168.1.50:8080"}  # what a phone or other PC sends


class FakeProc:
    def __init__(self, argv):
        self.argv, self.pid, self.code = argv, 4242, None

    def poll(self):
        return self.code

    def wait(self, timeout=None):
        return self.code


class Runs(unittest.TestCase):
    def setUp(self):
        self.t = [1000.0]
        self.spawned, self.killed = [], []

        def spawn(argv):
            p = FakeProc(argv)
            self.spawned.append(p)
            return p
        self.runs = runner.Runs(base_url=lambda: "http://127.0.0.1:8080", browser=lambda: "edge.exe",
                                kill=self.killed.append, spawn=spawn, now=lambda: self.t[0])

    def code_of(self, i=-1):
        return urlsplit(self.spawned[i].argv[-1]).fragment.split("=", 1)[1]

    def test_claim_once_then_token_works_until_the_end(self):
        r = self.runs.start("Ann", False, "c1234567", "m1")
        argv = self.spawned[0].argv
        self.assertIn("--headless=new", argv)
        self.assertTrue(argv[-1].startswith(f"http://127.0.0.1:8080/?runner={r['id']}#claim="))
        self.assertNotIn("token", json.dumps(r))  # the device that asked never sees the runner's secrets
        with self.assertRaises(runner.RunError):
            self.runs.claim(r["id"], "wrong")
        tok = self.runs.claim(r["id"], self.code_of())
        with self.assertRaises(runner.RunError):  # the code works once
            self.runs.claim(r["id"], self.code_of())
        run = self.runs.by_token(tok)
        self.assertEqual((run["person"], run["local"], run["state"]), ("Ann", False, "running"))
        self.runs.finish(run, "done")
        self.assertIsNone(self.runs.by_token(tok))  # ended: the token is dead
        self.assertEqual(self.runs.get(r["id"], "ann")["state"], "done")

    def test_one_run_per_chat_and_only_the_owner_sees_it(self):
        r = self.runs.start("Ann", True, "c1234567", "m1")
        with self.assertRaises(runner.RunError) as e:
            self.runs.start("Ann", True, "c1234567", "m2")
        self.assertEqual(e.exception.status, 409)
        with self.assertRaises(runner.RunError):
            self.runs.get(r["id"], "Bob")
        self.assertEqual(self.runs.list_for("Bob"), [])
        self.assertEqual(len(self.runs.list_for("ANN", "c1234567")), 1)

    def test_questions_and_answers_through_beats(self):
        r = self.runs.start("Ann", False, "c1234567", "m1")
        run = self.runs.by_token(self.runs.claim(r["id"], self.code_of()))
        out = self.runs.beat(run, {"m": {"content": "hi"}}, {"id": "a1", "kind": "approve"})
        self.assertEqual(out, {"stop": False, "answer": None, "steer": []})
        self.assertEqual(run["state"], "waiting")
        with self.assertRaises(runner.RunError):
            self.runs.answer(run, "old", "once", local=False)  # a stale card
        self.runs.answer(run, "a1", "tool", local=False)  # "forever" from a phone counts as once
        self.assertEqual(self.runs.beat(run)["answer"], {"id": "a1", "value": "once"})
        self.runs.beat(run, ask=False)
        self.assertEqual((run["state"], run["ask"]), ("running", None))

    def test_a_chains_question_and_a_permission_take_only_their_own_answers(self):
        r = self.runs.start("Ann", False, "c1234567", "m1")
        run = self.runs.by_token(self.runs.claim(r["id"], self.code_of()))
        self.runs.beat(run, ask={"id": "a1", "kind": "approve"})
        for v in runner.CHOICES:
            with self.assertRaises(runner.RunError):
                self.runs.answer(run, "a1", v, local=True)
        self.assertIsNone(self.runs.beat(run)["answer"])
        self.runs.beat(run, ask={"id": "a2", "kind": "choice", "title": "Go on?", "options": [{"value": "go", "label": "Go on"}]})
        for v in ("once", "tool", "deny"):
            with self.assertRaises(runner.RunError):
                self.runs.answer(run, "a2", v, local=True)
        self.runs.answer(run, "a2", "go", local=False)
        self.assertEqual(self.runs.beat(run)["answer"], {"id": "a2", "value": "go"})

    def test_watchdog_closes_quiet_and_stopped_runners(self):
        r = self.runs.start("Ann", False, "c1234567", "m1")
        self.t[0] += runner.START_TIMEOUT + 1
        self.runs.check()
        self.assertEqual(self.runs.get(r["id"], "Ann")["state"], "lost")
        r2 = self.runs.start("Ann", False, "c7654321", "m1")
        run = self.runs.by_token(self.runs.claim(r2["id"], self.code_of()))
        self.runs.stop(run)
        self.assertTrue(self.runs.beat(run)["stop"])
        self.t[0] += runner.STOP_GRACE + 1
        self.runs.check()
        self.assertEqual(run["state"], "stopped")
        r3 = self.runs.start("Ann", False, "c1111111", "m1")
        run3 = self.runs.by_token(self.runs.claim(r3["id"], self.code_of()))
        self.t[0] += runner.BEAT_TIMEOUT + 1
        self.runs.check()
        self.assertEqual(run3["state"], "lost")
        self.t[0] += runner.KEEP_DONE + 1
        self.assertEqual(self.runs.list_for("Ann"), [])  # long-finished runs are forgotten

    def test_steer_notes_reach_the_runner_until_it_has_them(self):
        """v56: a note for the running answer waits on the server until the runner says it has it (a lost beat reply
        never loses a note), carries this PC's time, and changes nothing about what the run may do."""
        r = self.runs.start("Ann", False, "c1234567", "m1")
        run = self.runs.by_token(self.runs.claim(r["id"], self.code_of()))
        self.t[0] = 2000.5
        note = self.runs.steer(run, "  Wrong way: do X instead.  ", local=False)
        self.assertEqual((note["n"], note["text"], note["at"]), (1, "Wrong way: do X instead.", 2000500))
        self.runs.steer(run, "Also add Y.", local=False)
        self.assertEqual([n["text"] for n in self.runs.beat(run)["steer"]], ["Wrong way: do X instead.", "Also add Y."])
        # the reply got lost: the runner still says 0, so it gets both again; then it says 1, then 2
        self.assertEqual(len(self.runs.beat(run, steer_seen=0)["steer"]), 2)
        self.assertEqual([n["n"] for n in self.runs.beat(run, steer_seen=1)["steer"]], [2])
        self.assertEqual(self.runs.beat(run, steer_seen=2)["steer"], [])
        self.assertEqual(self.runs.beat(run, steer_seen="junk")["steer"][0]["n"], 1)  # bad input: from the start, no error
        v = self.runs.view(run)
        self.assertEqual(([n["text"] for n in v["steer"]], v["steer_seen"]), (["Wrong way: do X instead.", "Also add Y."], 2))
        self.assertEqual((run["local"], run["state"]), (False, "running"))  # a note never widens anything
        for bad, status in (("", 400), ("   ", 400), ("x" * (runner.STEER_MAX + 1), 413)):
            with self.assertRaises(runner.RunError) as e:
                self.runs.steer(run, bad, local=True)
            self.assertEqual(e.exception.status, status)
        self.runs.stop(run)
        with self.assertRaises(runner.RunError) as e:  # stopping: too late for notes
            self.runs.steer(run, "late", local=False)
        self.assertEqual(e.exception.status, 409)

    def test_steer_note_limit(self):
        r = self.runs.start("Ann", False, "c1234567", "m1")
        run = self.runs.by_token(self.runs.claim(r["id"], self.code_of()))
        for i in range(runner.STEER_COUNT):
            self.runs.steer(run, f"note {i}", local=False)
        with self.assertRaises(runner.RunError) as e:
            self.runs.steer(run, "one too many", local=False)
        self.assertEqual(e.exception.status, 429)

    def test_no_browser_is_a_clear_error(self):
        self.runs.browser = lambda: None
        with self.assertRaises(runner.RunError) as e:
            self.runs.start("Ann", False, "c1234567", "m1")
        self.assertEqual(e.exception.code, "no_browser")


class RunsGateway(Env):
    """The HTTP side: who may start, watch and answer; the runner token's trust; the chat lock."""
    auth = '"accounts"'

    def setUp(self):
        super().setUp()
        self.url = self.inproc_gateway()
        self.req(self.url + "/api/account", {"action": "setup", "username": "owner1", "password": "owner-password"})
        self.spawned = []

        def spawn(argv):
            p = FakeProc(argv)
            self.spawned.append(p)
            return p
        self.gw.runs.spawn = spawn
        self.gw.runs.browser = lambda: "edge.exe"
        self.gw.runs.kill = lambda pid: None
        self.chat = {"id": "c1234567", "messages": [{"id": "u1", "role": "user", "content": "hi"},
                                                   {"id": "m1", "role": "assistant", "content": ""}], "updated": 1}

    def tearDown(self):
        self.gw.runs.shutdown()
        super().tearDown()

    def login(self, name, pw):
        st, hdrs, _ = self.req(self.url + "/api/login", {"username": name, "password": pw}, headers=LAN)
        self.assertEqual(st, 200)
        return {**LAN, "Cookie": hdrs["Set-Cookie"].split(";")[0]}

    def runner_token(self, run_id):
        code = urlsplit(self.spawned[-1].argv[-1]).fragment.split("=", 1)[1]
        st, _, out = self.req(f"{self.url}/api/runs/{run_id}/claim", {"code": code})
        self.assertEqual(st, 200, out)
        return {"Authorization": f"Bearer {out['token']}"}

    def test_phone_starts_a_run_and_the_runner_has_the_phones_trust(self):
        self.req(self.url + "/api/users", {"action": "update", "username": "owner1", "tools": "this_pc"})
        phone = self.login("owner1", "owner-password")
        self.assertTrue(self.req(self.url + "/api/status", headers=phone)[2]["runs"])
        self.assertEqual(self.req(self.url + "/api/chats/c1234567", self.chat, "PUT", headers=phone)[0], 200)
        st, _, run = self.req(self.url + "/api/runs", {"chat_id": "c1234567", "msg_id": "m1"}, headers=phone)
        self.assertEqual(st, 200, run)
        tok = self.runner_token(run["id"])
        # the runner acts as owner1, but with the phone's trust: tools are "this PC only", so not from it
        me = self.req(self.url + "/api/status", headers=tok)[2]["auth"]["user"]
        self.assertEqual((me["name"], me["via"]), ("owner1", "runner"))
        self.assertFalse(self.req(self.url + "/api/tools", headers=tok)[2]["allowed"])
        self.assertEqual(self.req(f"{self.url}/api/runs/{run['id']}/job", headers=tok)[2],
                         {"id": run["id"], "chat_id": "c1234567", "msg_id": "m1", "mode": "send"})
        # while it runs, only the runner may save the chat
        later = {**self.chat, "updated": 5}
        st, _, err = self.req(self.url + "/api/chats/c1234567", later, "PUT", headers=phone)
        self.assertEqual((st, err["error"]["code"]), (409, "running"))
        self.assertEqual(self.req(self.url + "/api/chats/c1234567", None, "DELETE", headers=phone)[0], 409)
        self.assertEqual(self.req(self.url + "/api/chats/c1234567", later, "PUT", headers=tok)[0], 200)
        # beats show up for the phone, questions go back and forth
        b = self.req(f"{self.url}/api/runs/{run['id']}/beat",
                     {"live": {"m": {"content": "Hel"}}, "ask": {"id": "a1", "kind": "approve"}}, headers=tok)[2]
        self.assertEqual(b, {"stop": False, "answer": None, "steer": []})
        seen = self.req(f"{self.url}/api/runs/{run['id']}", headers=phone)[2]
        self.assertEqual((seen["state"], seen["live"]["m"]["content"], seen["ask"]["id"]), ("waiting", "Hel", "a1"))
        self.req(f"{self.url}/api/runs/{run['id']}/answer", {"ask_id": "a1", "answer": "exact"}, headers=phone)
        b = self.req(f"{self.url}/api/runs/{run['id']}/beat", {}, headers=tok)[2]
        self.assertEqual(b["answer"], {"id": "a1", "value": "once"})  # saving for good needs this PC itself
        self.req(f"{self.url}/api/runs/{run['id']}/beat", {"ask": False}, headers=tok)
        self.assertEqual(self.req(f"{self.url}/api/runs/{run['id']}", headers=phone)[2]["state"], "running")
        # stop from the phone, the runner hears it, finishes; the token dies and the chat is free again
        self.req(f"{self.url}/api/runs/{run['id']}/stop", {}, headers=phone)
        self.assertTrue(self.req(f"{self.url}/api/runs/{run['id']}/beat", {}, headers=tok)[2]["stop"])
        self.assertEqual(self.req(f"{self.url}/api/runs/{run['id']}/done", {"state": "stopped"}, headers=tok)[0], 200)
        self.assertEqual(self.req(self.url + "/api/status", headers=tok)[0], 200)
        self.assertIsNone(self.req(self.url + "/api/status", headers=tok)[2]["auth"]["user"])  # signed out now
        self.assertEqual(self.req(f"{self.url}/api/runs/{run['id']}", headers=phone)[2]["state"], "stopped")
        self.assertEqual(self.req(self.url + "/api/chats/c1234567", {**self.chat, "updated": 9}, "PUT", headers=phone)[0], 200)
        acts = [e["action"] for e in self.req(self.url + "/api/logs/activity?kind=chats")[2]["entries"]]
        self.assertIn("answer on this PC: start", acts)
        self.assertIn("answer on this PC: stop", acts)

    def test_run_started_on_this_pc_keeps_this_pcs_trust(self):
        self.req(self.url + "/api/chats/c1234567", self.chat, "PUT")
        run = self.req(self.url + "/api/runs", {"chat_id": "c1234567", "msg_id": "m1"})[2]
        tok = self.runner_token(run["id"])
        self.assertTrue(self.req(self.url + "/api/tools", headers=tok)[2]["allowed"])

    def test_runner_token_only_for_its_own_run_and_only_from_loopback(self):
        self.req(self.url + "/api/chats/c1234567", self.chat, "PUT")
        run = self.req(self.url + "/api/runs", {"chat_id": "c1234567", "msg_id": "m1"})[2]
        tok = self.runner_token(run["id"])
        self.assertEqual(self.req(f"{self.url}/api/runs/rdeadbeefdeadbeef/job", headers=tok)[0], 403)
        # another person can't see or stop it
        self.req(self.url + "/api/users", {"action": "add", "username": "kid", "password": "kid-password", "role": "user"})
        kid = self.login("kid", "kid-password")
        self.assertEqual(self.req(f"{self.url}/api/runs/{run['id']}", headers=kid)[0], 404)
        self.assertEqual(self.req(f"{self.url}/api/runs/{run['id']}/stop", {}, headers=kid)[0], 404)
        self.assertEqual(self.req(self.url + "/api/runs", headers=kid)[2]["runs"], [])
        # signed out: nothing
        self.assertEqual(self.req(self.url + "/api/runs", headers=LAN)[0], 401)

    def test_steer_from_the_phone(self):
        """v56: the person who started a run steers it from the phone; the runner page picks the note up at a beat.
        Nobody else can, a signed-out device can't, and the note never gives the run more rights."""
        self.req(self.url + "/api/users", {"action": "update", "username": "owner1", "tools": "this_pc"})
        phone = self.login("owner1", "owner-password")
        self.assertEqual(self.req(self.url + "/api/chats/c1234567", self.chat, "PUT", headers=phone)[0], 200)
        run = self.req(self.url + "/api/runs", {"chat_id": "c1234567", "msg_id": "m1"}, headers=phone)[2]
        tok = self.runner_token(run["id"])
        steer = f"{self.url}/api/runs/{run['id']}/steer"
        before = time.time()
        st, _, out = self.req(steer, {"text": "Use the D: drive instead."}, headers=phone)
        self.assertEqual(st, 200, out)
        self.assertEqual(out["note"]["text"], "Use the D: drive instead.")
        self.assertGreaterEqual(out["note"]["at"], int(before * 1000) - 1000)  # this PC's clock, in ms
        self.assertEqual(out["run"]["steer"][0]["text"], "Use the D: drive instead.")
        b = self.req(f"{self.url}/api/runs/{run['id']}/beat", {"steer_seen": 0}, headers=tok)[2]
        self.assertEqual([n["text"] for n in b["steer"]], ["Use the D: drive instead."])
        b = self.req(f"{self.url}/api/runs/{run['id']}/beat", {"steer_seen": 1}, headers=tok)[2]
        self.assertEqual(b["steer"], [])
        self.assertEqual(self.req(f"{self.url}/api/runs/{run['id']}", headers=phone)[2]["steer_seen"], 1)
        # still the phone's trust: tools that are "this PC only" stay off for the runner
        self.assertFalse(self.req(self.url + "/api/tools", headers=tok)[2]["allowed"])
        # bad notes
        self.assertEqual(self.req(steer, {"text": ""}, headers=phone)[0], 400)
        self.assertEqual(self.req(steer, {"text": "x" * (runner.STEER_MAX + 1)}, headers=phone)[0], 413)
        # someone else, or nobody signed in: no
        self.req(self.url + "/api/users", {"action": "add", "username": "kid", "password": "kid-password", "role": "user"})
        kid = self.login("kid", "kid-password")
        self.assertEqual(self.req(steer, {"text": "hi"}, headers=kid)[0], 404)
        self.assertEqual(self.req(steer, {"text": "hi"}, headers=LAN)[0], 401)
        # the runner page itself can't send notes (only the person can)
        self.assertEqual(self.req(steer, {"text": "hi"}, headers=tok)[0], 404)
        # logged without the note's text
        acts = self.req(self.url + "/api/logs/activity?kind=chats")[2]["entries"]
        steered = [e for e in acts if e["action"] == "answer on this PC: steer"]
        self.assertEqual(len([e for e in steered if e.get("ok")]), 1)  # refused tries are logged too, as not ok
        self.assertNotIn("D: drive", json.dumps(steered))
        # after Stop: refused
        self.req(f"{self.url}/api/runs/{run['id']}/stop", {}, headers=phone)
        self.assertEqual(self.req(steer, {"text": "late"}, headers=phone)[0], 409)

    def test_status_has_this_pcs_clock(self):
        c = self.req(self.url + "/api/status")[2]["clock"]
        self.assertEqual(c["offset"], int(time.localtime().tm_gmtoff // 60))
        self.assertLess(abs(c["now"] - time.time() * 1000), 60000)

    def test_a_new_question_pings_the_phone_once(self):
        pings = []
        self.gw.notifier.needs_input = lambda user: pings.append(user) or {"sent": True}
        self.req(self.url + "/api/chats/c1234567", self.chat, "PUT")
        run = self.req(self.url + "/api/runs", {"chat_id": "c1234567", "msg_id": "m1"})[2]
        tok = self.runner_token(run["id"])
        beat = f"{self.url}/api/runs/{run['id']}/beat"
        self.req(beat, {"live": {"m": {}}}, headers=tok)
        self.req(beat, {"ask": {"id": "a1", "kind": "approve"}}, headers=tok)
        self.req(beat, {"ask": {"id": "a1", "kind": "approve"}}, headers=tok)  # the same question again: no new ping
        self.assertEqual(len(pings), 1)

    def test_unsaved_chat_and_bad_input(self):
        self.assertEqual(self.req(self.url + "/api/runs", {"chat_id": "c9999999", "msg_id": "m1"})[0], 404)
        self.assertEqual(self.req(self.url + "/api/runs", {"chat_id": "../x", "msg_id": "m1"})[0], 400)
        self.assertEqual(self.req(self.url + "/api/runs/rdeadbeefdeadbeef/claim", {"code": "x"})[0], 403)

    def test_no_browser_means_no_runs(self):
        self.gw.runs.browser = lambda: None
        self.assertFalse(self.req(self.url + "/api/status")[2]["runs"])


if __name__ == "__main__":
    unittest.main()
