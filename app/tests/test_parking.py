"""v83: a tool that needs more memory than is free. First borrowed from the loaded model; only when that isn't enough the model is
unloaded, the tool runs, the model is loaded again with what it had read, and each step is in the activity log."""
import json
import os
import threading
import unittest
from unittest import mock

from common import Env, aictl, gateway

import resources
import sandbox


class Parked(Env):
    auth = '"off"'
    fake_env = {"FAKE_SLOTS": "1"}

    def setUp(self):
        super().setUp()
        self.free, self.lends = 0.4, []
        p = mock.patch.object(aictl, "ram_info", lambda: (46.0, self.free))
        q = mock.patch.object(aictl, "lend_memory", lambda need: self.lends.append(need))
        for x in (p, q):
            x.start()
            self.addCleanup(x.stop)
        self.base = self.inproc_gateway()
        self.quiet(lambda: aictl.ensure_engine(self.cfg, "chat", quiet=True))
        self.pid = aictl.read_state()["engine"]["pid"]

    def tearDown(self):
        sandbox.LENDER = None
        super().tearDown()

    def tool(self, name="run_sandboxed", during=lambda: None):
        def fn():
            sandbox.make_room(2.5)
            sandbox.make_room(2.5)   # Docker, then the sandbox: asked twice, done once
            during()
            return {"ok": True, "output": "42"}
        return self.gw.parking.run(name, {"name": "me"}, "127.0.0.1", fn)

    def log(self):
        f = self.gw.data_dir / "logs" / "activity.jsonl"
        return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []

    def test_too_little_memory_even_after_borrowing(self):
        seen = {}

        def during():
            seen.update(engine=aictl.read_state().get("engine"), state=self.gw.engine_state(), parked=aictl.read_state()["parked"],
                        files=sorted(f.name for f in self.gw.parking.dir.iterdir()), note=self.gw.switching["note"],
                        told=self.gw.status({"name": "owner", "role": "admin", "via": "open"})["engine"])
        r = self.tool(during=during)
        self.assertIsNone(seen["engine"], "the model is really gone while the tool runs")
        self.assertEqual(seen["state"], "loading", "everyone else waits for it, nobody is told it is stopped")
        self.assertEqual(seen["parked"]["profile"], "chat")
        self.assertTrue(seen["told"]["n_ctx"], "a page that asks now must not think the memory is small")
        self.assertEqual((seen["told"]["state"], seen["told"]["model"]), ("loading", "big"))
        self.assertEqual(seen["files"], ["slot-0.bin"], "the empty slot isn't saved")
        self.assertIn("run_sandboxed", seen["note"])
        eng = aictl.read_state()["engine"]
        self.assertNotEqual(eng["pid"], self.pid)
        self.assertEqual((self.gw.engine_state(), aictl.read_state()["profile"], aictl.read_state().get("parked")), ("ready", "chat", None))
        self.assertTrue(r["output"].startswith("42\n[Note from the app: only 0.4 GB"), r["output"])
        self.assertEqual((r["parked"]["kept"], r["parked"]["error"]), (42, ""))
        self.assertEqual(list(self.gw.parking.dir.iterdir()), [], "what was in the chat doesn't stay on the disk")
        said = [(x["action"], x["ok"], x["tool"]) for x in self.log() if x["kind"] == "model"]
        self.assertEqual(said, [("unloaded for a tool", True, "run_sandboxed"), ("loaded again after a tool", True, "run_sandboxed")])
        first, last = [x for x in self.log() if x["kind"] == "model"]
        self.assertEqual((first["read_saved"], last["read_put_back"], first["user"]), (42, 42, "me"))

    def test_only_when_there_is_no_other_way(self):
        self.free = 0.9   # enough for a sandbox
        r = self.tool()
        self.assertNotIn("parked", r)
        self.assertEqual(aictl.read_state()["engine"]["pid"], self.pid)
        self.assertEqual(self.lends, [2.5, 2.5], "borrowing is tried first")

        def lend(need):
            self.free = 9.0
        self.free = 0.3
        with mock.patch.object(aictl, "lend_memory", lend):
            self.assertNotIn("parked", self.tool())
        self.assertEqual(aictl.read_state()["engine"]["pid"], self.pid)

    def test_docker_has_to_start_too(self):
        self.free = 1.2
        r = self.gw.parking.run("run_sandboxed", None, "", lambda: sandbox.make_room(4.0, False) or {"ok": True, "output": ""})
        self.assertIn("parked", r)

    def test_never_under_someone_else(self):
        self.gw.gen_live = 1
        self.assertNotIn("parked", self.tool())
        self.gw.gen_live = 0
        self.gw.lab_run = mock.Mock(state={"state": "running"})
        self.assertNotIn("parked", self.tool())
        self.gw.lab_run = None
        self.assertEqual(aictl.read_state()["engine"]["pid"], self.pid)
        self.assertEqual({x["action"] for x in self.log() if x["kind"] == "model"}, {"not enough memory, model kept"})
        self.assertNotIn("parked", self.tool("read_file"))

    def test_a_tool_outside_an_answer_only_borrows(self):   # a schedule, the Lab, a kit being installed
        sandbox.make_room(2.5)
        self.assertEqual(aictl.read_state()["engine"]["pid"], self.pid)
        self.assertEqual(self.lends, [2.5])

    def test_the_tool_fails_and_the_model_still_comes_back(self):
        def boom():
            raise ValueError("x")
        with self.assertRaises(ValueError):
            self.tool(during=boom)
        self.assertEqual(self.gw.engine_state(), "ready")
        self.assertFalse(self.gw.parking.one.locked())

    def test_it_does_not_load_again(self):
        with mock.patch.object(aictl, "ensure_engine", side_effect=aictl.AiError("no room")), mock.patch("parking.time.sleep"):
            r = self.tool()
        self.assertIn("didn't load again: no room", r["output"])
        self.assertEqual(self.gw.engine_state(), "error")
        self.assertEqual(aictl.read_state()["parked"]["profile"], "chat", "the next start tries again")
        self.assertFalse(self.gw.parking.one.locked())

    def test_the_gateway_ended_in_between(self):
        aictl.stop_engine(self.cfg)
        aictl.update_state(parked={"profile": "chat", "tool": "cad", "at": 1})
        self.gw.parking.dir.mkdir(parents=True, exist_ok=True)
        (self.gw.parking.dir / "slot-0.bin").write_text("old chat")
        self.gw.parking.after_start()
        for _ in range(100):
            if self.gw.engine_state() == "ready":
                break
            threading.Event().wait(0.1)
        self.assertEqual(self.gw.engine_state(), "ready")
        self.assertEqual(list(self.gw.parking.dir.iterdir()), [])

    def test_saved_reading_is_out_of_reach_from_a_page(self):
        code, *_ = self.req(self.base + "/slots/0?action=save", {"filename": "x.bin"})
        self.assertEqual(code, 403)

    @unittest.skipUnless(os.name == "nt", "Windows")
    def test_borrowing_checks_that_it_is_the_engine(self):
        eng = aictl.read_state()["engine"]
        self.assertTrue(resources.lend(eng["pid"], eng["process"]))
        with self.assertRaises(resources.NotThatProcess):
            resources.lend(eng["pid"], {**eng["process"], "born": 1})


class Borrow(Env):
    @unittest.skipUnless(os.name == "nt", "Windows")
    def test_only_when_short_and_not_all_the_time(self):
        did = []
        aictl._lent["t"] = -1e9
        with mock.patch.object(aictl, "ram_info", lambda: (46.0, 1.0)), mock.patch.object(resources, "lend", lambda *a: did.append(a) or True), \
                mock.patch.object(aictl, "read_state", lambda: {"engine": {"runtime": "native", "pid": 5, "process": {}}}):
            self.assertFalse(aictl.lend_memory(0.8))
            self.assertTrue(self.quiet(lambda: aictl.lend_memory(2.5)))
            self.assertFalse(aictl.lend_memory(2.5))
        self.assertEqual(len(did), 1)


if __name__ == "__main__":
    unittest.main()
