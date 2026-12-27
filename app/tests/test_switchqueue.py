"""v62: a model change that waits its turn (switchqueue.py, POST /api/profile with "wait", DELETE /api/profile).

The unit tests use a fake clock and a fake gateway; the gateway tests use the stand-in engine. No model is loaded.
"""
from __future__ import annotations

import json
import threading
import time
import types
import unittest
from unittest import mock

from common import Env, aictl

import switchqueue  # noqa: E402


class FakeGw:
    def __init__(self):
        self.busy, self.switching, self.exiting = 0, None, False
        self.lab_run = self.lab_gen = None
        self.runs = types.SimpleNamespace(runs={})
        self.last_active = 0

    def switch_busy(self):
        return bool(self.switching and not self.switching["done"])

    def claim_switch(self, name, force=False):
        if self.switch_busy() or self.busy and not force:
            return None
        self.switching = {"profile": name, "since": 0, "error": None, "done": False}
        return self.switching

    def run(self, rid, state="running"):
        self.runs.runs[rid] = {"id": rid, "state": state, "stop": False}
        return self.runs.runs[rid]


class Queue(unittest.TestCase):
    def setUp(self):
        self.t = [1000.0]
        self.gw = FakeGw()
        self.q = switchqueue.SwitchQueue(self.gw, now=lambda: self.t[0])
        self.q._ensure = lambda: None  # the tests step by hand
        self.did = []

    def add(self, name="max", key="ann|1", person="ann", **kw):
        return self.q.add("profile", lambda it: self.did.append(it["profile"]), key=key, person=person, profile=name, **kw)

    def test_applies_at_once_when_nothing_uses_the_model(self):
        self.add()
        self.assertIsNotNone(self.q.step())
        self.assertEqual(self.did, ["max"])
        self.assertIsNone(self.q.view("ann|1", "ann"))
        self.assertTrue(self.gw.switching["done"])

    def test_waits_for_a_request_and_says_why(self):
        self.gw.busy = 1
        self.add()
        self.assertIsNone(self.q.step())
        v = self.q.view("ann|1", "ann")
        self.assertEqual((v["state"], v["profile"], v["since"], v["mine"]), ("waiting", "max", 1000.0, True))
        self.assertIn("answer", v["why"])
        self.gw.busy = 0
        self.assertIsNotNone(self.q.step())

    def test_waits_between_the_steps_of_someone_elses_answer(self):
        """busy is 0 while an answer's action runs: the page that asked for actions still counts."""
        self.q.began("bob|2")
        self.q.ended("bob|2", more=True)
        self.t[0] += 120
        self.add()
        self.assertIsNone(self.q.step())
        self.assertIn("actions", self.q.view("ann|1", "ann")["why"])
        self.q.began("bob|2")  # its next step
        self.q.ended("bob|2")  # ... which was the last one
        self.assertIsNone(self.q.step(), "condensing sends one request right after another: a short quiet time first")
        self.t[0] += switchqueue.QUIET + 0.1
        self.assertIsNotNone(self.q.step())

    # ---- pages with beats, holds

    def blocked(self, key="ann|1", person="ann", name="max"):
        """Is this caller's switch held up? Leaves nothing behind when it is."""
        self.add(name, key=key, person=person)
        did = self.q.step()
        if did is None:
            self.q.cancel(key, person)
        else:
            self.q.beat(key, False)  # and it doesn't use the model it got
        return did is None

    def test_a_live_answer_blocks_for_as_long_as_its_page_beats(self):
        """An approval left open, or a long action: far past ten minutes."""
        self.q.beat("bob|2", True)
        self.q.ended("bob|2", more=True)
        for _ in range(30):
            self.t[0] += 60  # a background tab's slowest timer
            self.q.beat("bob|2", True)
            self.assertTrue(self.blocked())
        self.q.beat("bob|2", False)
        self.assertFalse(self.blocked())

    def test_a_write_cut_off_at_length_keeps_its_place(self):
        """finish "length" isn't "tool_calls": only the beat says that the answer goes on."""
        self.q.beat("bob|2", True)
        self.q.ended("bob|2", more=False)
        self.t[0] += 60
        self.assertTrue(self.blocked())

    def test_a_page_whose_beats_stop_blocks_three_minutes_more(self):
        self.q.beat("bob|2", True)
        self.t[0] += switchqueue.BEAT_MAX
        self.assertTrue(self.blocked())
        self.t[0] += 1
        self.assertFalse(self.blocked())

    def test_saving_another_chat_doesnt_end_a_beating_answer(self):
        self.q.beat("bob|2", True)
        self.q.answer_over("bob|2")
        self.assertTrue(self.blocked())

    def test_two_tabs_of_one_person_are_two_callers(self):
        self.q.beat("bob|page:A", True)
        self.q.began("bob|page:B")
        self.q.ended("bob|page:B")
        self.q.beat("bob|page:B", False)
        self.t[0] += 10
        self.assertTrue(self.blocked("bob|page:B", "bob"), "tab A still answers")

    def test_the_model_is_kept_until_the_first_request_and_for_the_whole_chain(self):
        self.q.beat("ann|1", True)
        self.add(own=True)
        self.assertIsNotNone(self.q.step())
        self.assertTrue(self.blocked("bob|2", "bob"), "before its first request")
        self.q.began("ann|1")
        self.q.ended("ann|1")
        self.t[0] += 100
        self.assertTrue(self.blocked("bob|2", "bob"), "between its steps")
        self.q.beat("ann|1", False)  # finished, or Stop
        self.t[0] += switchqueue.QUIET
        self.assertFalse(self.blocked("bob|2", "bob"))

    def test_a_hold_never_lasts_for_ever(self):
        self.add()  # someone who switched and then sends nothing
        self.assertIsNotNone(self.q.step())
        self.t[0] += switchqueue.HOLD
        self.assertTrue(self.blocked("bob|2", "bob"))
        self.t[0] += 1
        self.assertFalse(self.blocked("bob|2", "bob"))

    def test_a_hold_doesnt_stand_in_its_own_way(self):
        self.add("max")
        self.q.step()
        self.add("code")
        self.assertEqual(self.q.step()["profile"], "code")

    def test_a_hold_taken_just_before_the_claim_wins(self):
        """A step that needs no reload got its go while the queue was about to load something else."""
        claim = self.gw.claim_switch
        self.gw.claim_switch = lambda name, force: (self.q.hold("bob|2"), claim(name))[1]
        self.add()
        self.assertIsNone(self.q.step())
        self.assertEqual((self.did, self.gw.switching), ([], None))

    def test_cancelling_lets_go_of_the_hold(self):
        self.q.hold("ann|1")
        self.gw.busy = 1
        self.add()
        self.q.cancel("ann|1", "ann")
        self.gw.busy = 0
        self.assertFalse(self.blocked("bob|2", "bob"))

    def test_a_step_whose_page_is_gone_never_applies(self):
        self.gw.busy = 1
        self.q.beat("ann|1", True)
        it = self.add(own=True)
        self.t[0] += switchqueue.BEAT_MAX + 1
        self.gw.busy = 0
        self.assertIsNone(self.q.step())
        self.assertEqual((self.did, self.q.view("ann|1", "ann", it["id"])["state"]), ([], "cancelled"))
        self.gw.busy = 1  # Stop does it at once
        self.q.beat("ann|1", True)
        self.add(own=True)
        self.q.beat("ann|1", False)
        self.gw.busy = 0
        self.assertIsNone(self.q.step())
        self.assertEqual((self.did, self.q.items), ([], []))

    def test_stop_while_the_step_loads_keeps_the_model_for_nobody(self):
        """The load can't be stopped; the page's answer is over before it is done."""
        self.q.beat("ann|1", True)

        def load(it):
            self.did.append(it["profile"])
            self.add("chat", own=True, lasts=True)
            self.q.beat("ann|1", False)
        self.q.add("profile", load, key="ann|1", person="ann", profile="max", own=True)
        self.assertEqual(self.q.step()["profile"], "max")
        self.assertEqual(self.q.open, {})
        self.assertEqual(self.q.step()["profile"], "chat", "at once, not after three minutes")

    def test_a_put_back_that_comes_after_the_answers_end_waits_for_the_next_answer(self):
        self.q.beat("ann|1", True)
        self.q.beat("ann|1", False)
        self.gw.busy = 1
        self.add("chat", own=True, lasts=True)
        self.q.beat("ann|1", True)  # the page's next answer
        self.gw.busy = 0
        self.assertIsNone(self.q.step())
        self.q.beat("ann|1", False)
        self.assertEqual(self.q.step()["profile"], "chat")

    def test_putting_back_after_a_chain_survives_its_page(self):
        self.gw.busy = 1
        self.add("chat", own=True, lasts=True)
        self.t[0] += 3600
        self.gw.busy = 0
        self.assertIsNotNone(self.q.step())
        self.assertEqual((self.did, self.q.open), (["chat"], {}), "and nothing is held afterwards")

    def test_the_pages_next_step_keeps_the_waiting_put_back(self):
        """Ann's chain is over and its profile waits (Bob answers); Ann's page starts another chain."""
        self.q.beat("bob|2", True)
        self.q.beat("ann|1", True)
        self.add("chat", own=True, lasts=True, more={"left": "max"})
        self.q.beat("ann|1", False)
        self.q.beat("ann|1", True)
        self.q.next_step("ann|1")
        self.add("code", own=True)
        self.assertEqual([x["profile"] for x in self.q.items], ["chat", "code"])
        self.assertEqual(self.q.view("ann|1", "ann")["profile"], "code", "the step is what the page waits for")
        self.q.beat("bob|2", False)
        self.assertEqual(self.q.step()["profile"], "code")
        self.q.moved("ann|1", "max", "code")
        self.assertEqual(self.q.items[0]["left"], "code")
        self.assertIsNone(self.q.step(), "not under the second chain's answer")
        self.add("max", key="cid|3", person="cid")
        self.assertIsNone(self.q.step(), "and that answer still blocks others")
        self.t[0] += switchqueue.BEAT_MAX + 1  # the page is gone without a word
        self.assertEqual(self.q.step()["profile"], "chat")

    def test_a_persons_waiting_switch_is_no_pause_of_their_answer(self):
        """Ann's page answers and Ann picked another model for later: Bob's switch still waits for her answer."""
        self.q.beat("ann|1", True)
        self.add("max")
        self.add("code", key="bob|2", person="bob")
        self.assertIsNone(self.q.step())
        self.q.beat("ann|1", False)
        self.assertEqual(self.q.step()["profile"], "max")

    def test_an_admin_sees_who_is_in_the_way_and_can_apply_now(self):
        self.q.beat("ann|1", True)
        self.q.began("ann|1")
        self.gw.busy = 1
        it = self.add("code", key="bob|2", person="bob")
        self.assertIsNone(self.q.step())
        w = self.q.waiting()[0]
        self.assertEqual((w["id"], w["person"], w["by"], w["since"]), (it["id"], "bob", "ann", 1000.0))
        self.assertNotIn("by", self.q.view("bob|2", "bob"), "bob isn't told whose it is")
        self.assertIsNone(self.q.apply_now("s0"))
        self.assertEqual(self.q.apply_now(it["id"])["by"], "ann")
        self.assertIsNone(self.q.step(), "not without the confirmation")
        self.assertEqual(self.q.apply_now(it["id"], confirm=True), {})
        self.assertIsNotNone(self.q.step())
        self.assertEqual(self.did, ["code"])

    def test_made_up_page_ids_dont_pile_up(self):
        self.q.beat("bob|page:real", True)
        for i in range(100):
            self.t[0] += 1
            self.q.beat("bob|page:real", True)
            self.q.beat(f"ann|page:{i}", True)
        self.assertEqual(len(self.q.open), switchqueue.MAX_PAGES + 1)
        self.assertIn("bob|page:real", self.q.open)

    # ---- results by id

    def test_a_caller_sees_its_own_result_not_what_others_wait_for(self):
        def boom(it):
            raise RuntimeError("no such file")
        self.gw.run("r1")
        self.gw.run("r2")
        a = self.q.add("profile", boom, key="run:r1", person="ann", profile="max", run_id="r1", own=True)
        b = self.add("code", key="run:r2", run_id="r2", own=True)
        self.q.step()
        self.q.step()  # r2 waits for r1
        self.assertEqual(self.q.view("run:r1", "ann", a["id"])["error"], "no such file")
        self.assertEqual(self.q.view("run:r1", "ann")["state"], "error")
        self.assertEqual(self.q.view("run:r2", "ann")["id"], b["id"])
        self.assertEqual(self.q.view("run:r1", "ann", b["id"])["state"], "gone", "a run gets only its own")
        self.assertIsNone(self.q.view("bob|2", "bob"))
        c = self.add("max", key="run:r1", run_id="r1", own=True)
        self.gw.runs.runs["r2"]["state"] = "done"
        self.q.step()
        self.assertEqual(self.q.view("run:r1", "ann", c["id"])["state"], "done")
        self.assertIsNone(self.q.view("run:r1", "ann"))
        self.assertEqual(self.q.view("run:r1", "ann", a["id"])["state"], "error", "kept under its own id")

    def test_replaced_cancelled_and_unknown_ids(self):
        self.gw.busy = 1
        a, b = self.add("max"), self.add("code")
        self.q.cancel("ann|1", "ann", id=b["id"])
        self.assertEqual([self.q.view("ann|1", "ann", i)["state"] for i in (a["id"], b["id"], "s0")],
                         ["replaced", "cancelled", "gone"])

    def test_results_dont_pile_up(self):
        ids = [self.q.done_now("profile", key="a", person="a", profile="x") for _ in range(switchqueue.KEEP + 5)]
        self.assertEqual(len(self.q.results), switchqueue.KEEP)
        self.assertEqual(self.q.view("a", "a", ids[-1])["state"], "done")

    def test_a_plain_switch_drops_the_callers_waiting_one_and_clears_errors(self):
        self.gw.busy = 1
        a, b = self.add("max"), self.add("code", key="bob|2", person="bob")
        self.q.errors["ann|1"] = {}
        self.q.plain_switch("ann|1")
        self.q.loaded()
        self.assertEqual([x["id"] for x in self.q.items], [b["id"]])
        self.assertEqual(self.q.view("ann|1", "ann", a["id"])["state"], "replaced")
        self.assertEqual(self.q.errors, {})

    def test_the_lab_is_told_what_it_waits_for(self):
        self.assertIsNone(self.q.others())
        self.gw.run("r1")
        self.assertIn("on the PC", self.q.others())
        self.gw.runs.runs.clear()
        self.q.ended("bob|2", more=True)
        self.assertIn("actions", self.q.others())
        self.gw.busy = 1
        self.assertIn("being written", self.q.others())

    def test_a_page_without_beats_that_never_comes_back_stops_blocking(self):
        self.q.ended("bob|2", more=True)
        self.add()
        self.t[0] += switchqueue.OPEN_MAX - 1
        self.assertIsNone(self.q.step())
        self.t[0] += 2
        self.assertIsNotNone(self.q.step())

    def test_a_saved_finished_answer_stops_blocking(self):
        self.q.ended("bob|2", more=True)
        self.t[0] += 10
        self.q.answer_over("bob|2")
        self.add()
        self.assertIsNotNone(self.q.step())

    def test_the_callers_own_answer_never_blocks_it(self):
        self.gw.run("r1")
        self.add(key="run:r1", run_id="r1", own=True)
        self.q.ended("run:r1", more=True)  # just now: no quiet time for its own work either
        self.assertIsNotNone(self.q.step())
        self.t[0] += 5
        self.q.ended("ann|1", more=True)  # a page asking for its own next step
        self.add(key="ann|1", own=True)
        self.gw.runs.runs.clear()
        self.assertIsNotNone(self.q.step())

    def test_a_resource_change_waits_for_the_persons_own_answer_too(self):
        self.q.ended("ann|1", more=True)
        self.q.add("resources", lambda it: self.did.append("res"), key="ann|1", person="ann", own=False)
        self.t[0] += 60
        self.assertIsNone(self.q.step())
        self.q.answer_over("ann|1")
        self.assertIsNotNone(self.q.step())

    def test_waits_for_runs_on_the_pc_and_the_lab(self):
        r = self.gw.run("r1", "waiting")
        self.add()
        self.assertIsNone(self.q.step())
        self.assertIn("question", self.q.view("ann|1", "ann")["why"])
        r["state"] = "done"
        self.gw.lab_run = types.SimpleNamespace(state={"state": "running"})
        self.assertIsNone(self.q.step())
        self.assertIn("Lab", self.q.view("ann|1", "ann")["why"])
        self.gw.lab_run.state["state"] = "done"
        self.assertIsNotNone(self.q.step())

    def test_two_answers_that_both_wait_dont_block_each_other(self):
        self.gw.run("r1")
        self.gw.run("r2")
        self.add("max", key="run:r1", run_id="r1", own=True)
        self.add("code", key="run:r2", person="bob", run_id="r2", own=True)
        self.assertEqual(self.q.step()["profile"], "max")
        self.assertIsNone(self.q.step(), "r1 works on its model now")
        self.gw.runs.runs["r1"]["state"] = "done"
        self.assertEqual(self.q.step()["profile"], "code")

    def test_a_stopped_answers_switch_is_dropped(self):
        r = self.gw.run("r1")
        self.gw.busy = 1
        self.add(key="run:r1", run_id="r1", own=True)
        self.q.step()
        r["stop"] = True
        self.gw.busy = 0
        self.assertIsNone(self.q.step())
        self.assertEqual((self.did, self.q.items), ([], []))

    def test_newest_wins_and_cancel(self):
        self.gw.busy = 1
        self.add("max")
        self.add("code")
        self.assertEqual([x["profile"] for x in self.q.items], ["code"])
        it = self.q.items[0]["id"]
        self.assertFalse(self.q.cancel("bob|9", "bob", admin=True), "an admin too needs the id")
        with self.assertRaises(PermissionError):
            self.q.cancel("bob|9", "bob", id=it)
        with self.assertRaises(PermissionError):
            self.q.cancel("run:r7", "ann", id=it)
        self.assertTrue(self.q.cancel("bob|9", "bob", admin=True, id=it))
        self.assertEqual(self.q.items, [])
        self.assertFalse(self.q.cancel("ann|1", "ann"))

    def test_a_failed_change_is_an_error_until_the_next_try(self):
        def boom(it):
            raise RuntimeError("no such file")
        self.q.add("profile", boom, key="ann|1", person="ann", profile="max")
        self.q.step()
        v = self.q.view("ann|1", "ann")
        self.assertEqual((v["state"], v["error"], v["profile"]), ("error", "no such file", "max"))
        self.assertIsNone(self.q.view("bob|2", "bob"), "not someone else's problem")
        self.assertEqual(self.gw.switching["error"], "no such file")
        self.add("chat")
        self.q.step()
        self.assertIsNone(self.q.view("ann|1", "ann"))


class Gateway(Env):
    fake_env = {"FAKE_DELAY": "0.02"}

    def status(self, url):
        return self.req(url + "/api/status")[2]

    def until(self, fn, what, seconds=20):
        t0 = time.time()
        while time.time() - t0 < seconds:
            v = fn()
            if v:
                return v
            time.sleep(0.05)
        self.fail(what)

    def ask(self, url, text, **kw):
        return self.req(url + "/v1/chat/completions", {"stream": True, "messages": [{"role": "user", "content": text}], **kw},
                        raw=True)

    def ready(self, url, name):
        def ok():
            st = self.status(url)
            return st["engine"]["state"] == "ready" and st["engine"]["profile"] == name and st["switch"] is None
        self.until(ok, f"{name} never got ready")

    def test_waits_for_a_running_answer_which_finishes_whole(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        got = []
        th = threading.Thread(target=lambda: got.append(self.ask(url, "a long answer")))
        th.start()
        self.until(lambda: self.gw.busy, "the answer never started")
        code, _, out = self.req(url + "/api/profile", {"name": "tuned", "wait": True})
        self.assertEqual((code, out["waiting"]), (202, True))
        sw = self.until(lambda: (self.status(url)["switch"] or {}).get("why") and self.status(url)["switch"], "no reason given")
        self.assertEqual((sw["state"], sw["profile"], sw["error"]), ("waiting", "tuned", None))
        self.assertEqual(self.status(url)["engine"]["profile"], "chat")
        th.join(30)
        self.assertIn(b"word399", got[0][2], "the answer was cut off")
        self.assertIn(b"[DONE]", got[0][2])
        self.ready(url, "tuned")

    def test_an_answer_between_steps_blocks_others_also_a_plain_switch(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        tools = [{"type": "function", "function": {"name": "system_info", "parameters": {}}}]
        self.ask(url, "please use a tool", tools=tools)
        self.assertEqual(len(self.gw.queue.open), 1, "the reply asked for an action")
        self.gw.queue.open = {}
        self.gw.queue.beat("bob|page:x", True)  # as if someone else's page had
        self.req(url + "/api/profile", {"name": "tuned", "wait": True})
        time.sleep(0.8)
        self.assertEqual(self.status(url)["switch"]["state"], "waiting")
        code, _, out = self.req(url + "/api/profile", method="DELETE")
        self.assertEqual((code, out["cancelled"]), (200, True))
        self.assertIsNone(self.status(url)["switch"])
        # without "wait" (a page from before the update, a script) it reloads the engine just the same: it waits too
        since = self.req(url + "/api/status")[2]["engine"]["since"]
        for ask in (lambda: self.req(url + "/api/profile", {"name": "tuned"}),
                    lambda: self.req(url + "/api/server", {"action": "load", "profile": "tuned"})):
            code, _, out = ask()
            self.assertEqual((code, out.get("waiting")), (202, True))
            time.sleep(0.6)
            st = self.status(url)
            self.assertEqual((st["switch"]["state"], st["engine"]["since"]), ("waiting", since))
        self.gw.queue.beat("bob|page:x", False)
        self.ready(url, "tuned")

    def test_a_plain_switch_never_reloads_under_a_lab_variant(self):
        """The reviewer's case: same model, but the variant's own chat memory differs from what the owner has."""
        self.cfg_path.write_text(self.cfg_path.read_text() + '\n[profiles.code]\nmodel = "big"\nsystem = "code"\n')
        self.cfg = aictl.load_config(self.cfg_path)
        self.start_engine("chat")
        url = self.inproc_gateway()
        link = self.gw.lab_engine()
        self.gw.lab_run = types.SimpleNamespace(state={"state": "running", "id": "r"}, plan={"suite": {}},
                                                paused=threading.Event())
        link.load("chat", link.resolve({"context": 2048}))
        eng = aictl.read_state()["engine"]
        self.assertIn("2048", eng["args"])
        out = self.req(url + "/api/profile", {"name": "code"})[2]
        time.sleep(0.6)
        now = aictl.read_state()
        self.assertEqual((now["engine"]["since"], now["engine"]["args"], now["profile"]), (eng["since"], eng["args"], "chat"))
        self.assertTrue(out["waiting"])
        self.assertIn("Lab", self.status(url)["switch"]["why"])
        # only priority and cores differ: nothing would reload, but the test would go on with other ones
        link.load("chat", link.resolve({"priority": "below"}))
        soft = aictl.read_state()["engine"]["soft"]
        self.assertTrue(self.req(url + "/api/profile", {"name": "code"})[2].get("waiting"))
        self.assertEqual(aictl.read_state()["engine"]["soft"], soft)
        self.gw.lab_run = None
        self.ready(url, "code")

    def test_asked_first_it_says_whether_it_reloads_and_waits(self):
        self.cfg_path.write_text(self.cfg_path.read_text() + '\n[profiles.code]\nmodel = "big"\nsystem = "code"\n')
        self.cfg = aictl.load_config(self.cfg_path)
        self.start_engine("chat")
        url = self.inproc_gateway()
        ask = lambda name: self.req(url + "/api/profile", {"name": name, "check": True}, headers=self.PAGE)[2]
        self.assertEqual((ask("code")["reload"], ask("tuned")["reload"], ask("tuned")["why"]), (False, True, None))
        self.req(url + "/api/answering", {"on": True}, headers=self.PAGE)
        self.assertIsNone(ask("tuned")["why"], "their own answer: the page says that itself")
        self.gw.queue.beat("bob|page:x", True)
        self.assertIn("another page", ask("tuned")["why"])
        self.assertEqual((self.gw.queue.items, self.status(url)["engine"]["profile"]), ([], "chat"), "asking does nothing")
        self.assertEqual(self.req(url + "/api/profile", {"name": "nope", "check": True})[0], 400)

    def test_the_page_is_told_when_only_its_own_answer_is_left(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        self.req(url + "/api/answering", {"on": True}, headers=self.PAGE)
        self.gw.queue.beat("bob|page:x", True)
        self.req(url + "/api/profile", {"name": "tuned", "wait": True}, headers=self.PAGE)
        see = lambda: self.req(url + "/api/status", headers=self.PAGE)[2]["switch"]
        self.until(lambda: see()["why"], "no reason given")
        self.assertIsNone(see()["only"], "bob answers too: stopping its own would be for nothing")
        self.gw.queue.beat("bob|page:x", False)
        self.until(lambda: see()["only"] == "own", "never said")
        self.assertIn("your own answer", see()["why"])
        self.assertEqual(self.status(url)["engine"]["profile"], "chat", "the page stops it, not the server")
        self.req(url + "/api/answering", {"on": False}, headers=self.PAGE)
        self.ready(url, "tuned")

    def test_a_waiting_switch_is_still_shown_after_the_page_was_loaded_again(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        self.gw.queue.beat("bob|page:x", True)
        out = self.req(url + "/api/profile", {"name": "tuned", "wait": True}, headers=self.PAGE)[2]
        sw = self.req(url + "/api/status", headers=self.OTHER)[2]["switch"]  # the same person, a new page id
        self.assertEqual((sw["state"], sw["id"], sw["mine"]), ("waiting", out["id"], True))
        with mock.patch.object(self.gw, "identify", return_value={"name": "eve", "role": "user", "via": "password"}):
            self.assertIsNone(self.req(url + "/api/status", headers=self.OTHER)[2]["switch"], "not someone else's")
            self.assertFalse(self.req(url + "/api/profile", method="DELETE", headers=self.OTHER)[2]["cancelled"])
        self.assertTrue(self.req(url + "/api/profile", method="DELETE", headers=self.OTHER)[2]["cancelled"])
        self.gw.queue.beat("bob|page:x", False)
        time.sleep(0.6)
        self.assertEqual(self.status(url)["engine"]["profile"], "chat")

    def test_a_saved_finished_chat_ends_the_wait(self):
        url = self.inproc_gateway()
        self.gw.queue.ended(f"{'owner'}|127.0.0.1", more=True)
        chat = {"id": "c12345678", "version": 1, "updated": 1, "messages": [{"role": "assistant", "content": "x"}]}
        self.req(url + "/api/chats/c12345678", chat, method="PUT")
        self.assertEqual(len(self.gw.queue.open), 1, "saved halfway: still working")
        chat["messages"][0]["done"] = 5
        self.req(url + "/api/chats/c12345678", {**chat, "updated": 2}, method="PUT")
        self.assertEqual(self.gw.queue.open, {})

    PAGE = {"X-Page": "a" * 24}
    OTHER = {"X-Page": "b" * 24}

    def test_pages_are_told_apart_and_results_are_asked_by_id(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        self.assertEqual(self.req(url + "/api/answering", {"on": 1})[0], 400)
        self.assertEqual(self.req(url + "/api/answering", {"on": True}, headers=self.PAGE)[0], 200)
        out = self.req(url + "/api/profile", {"name": "tuned", "wait": True}, headers=self.OTHER)[2]
        time.sleep(0.7)
        see = lambda h: self.req(f"{url}/api/status?switch={out['id']}", headers=h)[2]["switch"]
        self.assertEqual(see(self.OTHER)["state"], "waiting")
        self.req(url + "/api/answering", {"on": False}, headers=self.PAGE)
        self.until(lambda: see(self.OTHER)["state"] == "done", "never applied")
        self.assertEqual(self.status(url)["engine"]["profile"], "tuned")
        self.assertEqual(len(self.gw.queue.open), 1, "kept for the page that asked")
        self.req(f"{url}/api/profile?id={out['id']}", method="DELETE", headers=self.OTHER)

    def test_a_bad_page_id_counts_as_none(self):
        url = self.inproc_gateway()
        self.req(url + "/api/answering", {"on": True}, headers={"X-Page": "short"})
        self.assertEqual(list(self.gw.queue.open), ["owner|127.0.0.1"])

    def test_a_plain_switch_clears_an_old_error(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        self.gw.queue.errors["owner|127.0.0.1"] = {"state": "error", "profile": "x", "why": "", "since": 1, "error": "x",
                                                   "kind": "profile", "id": "s1", "key": "owner|127.0.0.1", "person": "owner"}
        self.assertEqual(self.status(url)["switch"]["state"], "error")
        self.req(url + "/api/profile", {"name": "tuned"})
        self.ready(url, "tuned")

    def test_a_step_on_the_same_engine_needs_no_wait_and_leaves_the_active_profile(self):
        text = self.cfg_path.read_text() + '\n[profiles.code]\nmodel = "big"\nsystem = "code"\n'
        self.cfg_path.write_text(text)
        self.cfg = __import__("common").aictl.load_config(self.cfg_path)
        self.start_engine("chat")
        since = __import__("common").aictl.read_state()["engine"]["since"]
        url = self.inproc_gateway()
        self.gw.queue.beat("bob|page:x", True)
        code, _, out = self.req(url + "/api/profile", {"name": "code", "wait": True, "step": True})
        self.assertEqual((code, out["waiting"]), (202, False))
        st = self.req(f"{url}/api/status?switch={out['id']}")[2]
        self.assertEqual((st["switch"]["state"], st["engine"]["profile"]), ("done", "chat"), "bob's answer keeps its texts")
        out = self.req(url + "/api/profile", {"name": "code", "wait": True})[2]
        self.assertFalse(out["waiting"], "a person's own switch with nothing to reload: at once, as always")
        self.ready(url, "code")
        self.assertEqual(__import__("common").aictl.read_state()["engine"]["since"], since)

    def test_a_chain_puts_the_profile_back_when_nobody_else_answers(self):
        self.cfg_path.write_text(self.cfg_path.read_text() + '\n[profiles.code]\nmodel = "big"\nsystem = "code"\n')
        self.cfg = aictl.load_config(self.cfg_path)
        self.start_engine("code")
        url = self.inproc_gateway()
        self.gw.queue.beat("bob|page:x", True)
        body = {"name": "chat", "wait": True, "step": True, "restore": True}
        out = self.req(url + "/api/profile", body, headers=self.PAGE)[2]
        self.assertFalse(out["waiting"], "nothing to load, so nothing for the chain to wait for")
        time.sleep(0.6)
        self.assertEqual(self.status(url)["engine"]["profile"], "code", "bob still answers")
        self.gw.queue.beat("bob|page:x", False)
        self.ready(url, "chat")
        self.assertEqual(self.req(f"{url}/api/status?switch={out['id']}", headers=self.PAGE)[2]["switch"]["state"], "done")
        # someone chose another profile meanwhile: that stays
        self.gw.queue.beat("bob|page:x", True)
        self.req(url + "/api/profile", {**body, "name": "code"}, headers=self.PAGE)
        other = self.req(url + "/api/profile", {"name": "tuned"}, headers=self.OTHER)[2]
        self.req(url + "/api/profile", {"now": other["id"], "confirm": True})
        self.until(lambda: self.gw.queue.results.get(other["id"]), "never loaded")
        self.gw.queue.beat("bob|page:x", False)
        self.req(url + "/api/answering", {"on": False}, headers=self.OTHER)  # nor does the other one need it any more
        self.until(lambda: not self.gw.queue.items, "never ended")
        self.assertEqual(self.status(url)["engine"]["profile"], "tuned")

    def test_everyone_is_told_which_profile_is_still_going_back(self):
        """A message sent right after a chain is for the profile the chain started with, also from another page or run."""
        self.start_engine("tuned")
        url = self.inproc_gateway()
        told = lambda h=self.OTHER: self.req(url + "/api/status", headers=h)[2]["back_to"]
        self.assertIsNone(told())
        self.gw.queue.beat("bob|page:x", True)
        body = {"name": "chat", "wait": True, "restore": True}
        self.req(url + "/api/profile", body, headers=self.PAGE)
        self.assertEqual((told(), told(self.PAGE), self.gw.status({"name": "owner", "role": "admin"}, "run:B")["back_to"]),
                         ("chat", "chat", "chat"))
        # the next answer, on another key, takes it first: then there is nothing left to do
        self.gw.queue.beat("bob|page:x", False)
        self.req(url + "/api/answering", {"on": True}, headers=self.OTHER)
        self.req(url + "/api/profile", {"name": "chat", "wait": True, "step": True}, headers=self.OTHER)
        back = lambda e: (e["state"], e["profile"]) == ("ready", "chat")  # one look: two could see before and after
        self.until(lambda: back(self.status(url)["engine"]), "never back")
        self.assertIn(told(), ("chat", None))
        since = aictl.read_state()["engine"]["since"]
        self.req(url + "/api/answering", {"on": False}, headers=self.OTHER)
        self.until(lambda: not self.gw.queue.items, "never ended")
        self.assertIsNone(told())
        self.assertEqual(aictl.read_state()["engine"]["since"], since, "loaded once")
        # someone chose another one meanwhile: nothing goes back, so nobody is told so
        self.gw.queue.beat("bob|page:x", True)
        self.req(url + "/api/profile", {**body, "name": "tuned"}, headers=self.PAGE)
        aictl.update_state(profile="other")
        self.assertIsNone(told())

    def test_two_chains_in_a_row_put_back_the_first_starting_profile(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        ask = lambda name, **kw: self.req(url + "/api/profile", {"name": name, "wait": True, "step": True, **kw}, headers=self.PAGE)[2]
        beat = lambda on: self.req(url + "/api/answering", {"on": on}, headers=self.PAGE)
        done = lambda out: self.until(lambda: self.req(f"{url}/api/status?switch={out['id']}", headers=self.PAGE)[2]["switch"]["state"]
                                      == "done", "the step never came")
        beat(True)
        done(ask("tuned"))
        self.gw.queue.beat("bob|page:x", True)
        ask("chat", restore=True)
        beat(False)
        beat(True)                       # the next chain starts from what is loaded now
        done(ask("tuned"))
        self.gw.queue.beat("bob|page:x", False)
        time.sleep(0.6)
        self.assertEqual(self.status(url)["engine"]["profile"], "tuned", "not in the middle of the second chain")
        out = ask("tuned", restore=True)  # and would put back what it started with
        self.assertEqual(out["profile"], "chat")
        beat(False)
        self.ready(url, "chat")

    def test_apply_now_needs_a_confirmation_and_an_admin(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        self.gw.queue.beat("bob|page:x", True)
        out = self.req(url + "/api/profile", {"name": "tuned", "wait": True})[2]
        self.until(lambda: self.status(url)["switch_queue"][0]["by"] == "bob", "the name isn't shown")
        with mock.patch.object(self.gw, "identify", return_value={"name": "eve", "role": "user", "via": "password"}):
            self.assertEqual(self.req(url + "/api/profile", {"now": out["id"], "confirm": True})[0], 403)
            self.assertIsNone(self.status(url)["switch_queue"])
        code, _, err = self.req(url + "/api/profile", {"now": out["id"]})
        self.assertEqual((code, err["error"]["code"]), (409, "interrupts"))
        self.assertIn("bob", err["error"]["message"])
        self.assertEqual(self.req(url + "/api/profile", {"now": out["id"], "confirm": True})[0], 202)
        self.ready(url, "tuned")
        self.assertEqual(self.req(url + "/api/profile", {"now": out["id"]})[0], 404)

    def test_a_request_that_comes_during_the_queued_load_is_told_so(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        self.assertIsNotNone(self.gw.claim_switch("tuned"))
        code, _, out = self.ask(url, "hello")
        self.assertEqual((code, json.loads(out)["error"]["code"]), (503, "engine_loading"))
        self.gw.switching["done"] = True
        self.assertEqual(self.ask(url, "hello")[0], 200)

    def test_bad_requests(self):
        url = self.inproc_gateway()
        self.assertEqual(self.req(url + "/api/profile", {"name": "nope", "wait": True})[0], 400)
        self.assertEqual(self.req(url + "/api/profile", {"name": "tuned", "wait": True, "run_id": "r0"})[0], 404)
        self.gw.runs.runs["r1"] = {"id": "r1", "key": "bob", "state": "running", "stop": False, "token": ""}
        self.assertEqual(self.req(url + "/api/profile", {"name": "tuned", "wait": True, "run_id": "r1"})[0], 404,
                         "someone else's answer can't be named as yours")
        self.gw.runs.runs.clear()


if __name__ == "__main__":
    unittest.main()
