"""Generating Lab tests (testgen.py): templates, parsing a model's reply, the job, and the gateway endpoints."""
import json
import random
import shutil
import tempfile
import time
import types
import unittest
from pathlib import Path

from common import Env, PROJECT  # noqa: F401  (puts the project on sys.path)
import lab
import testgen


class StubEngine:
    """Answers like a model that writes `n` tests per request, numbered across calls."""

    def __init__(self, profile="chat", replies=None):
        self.profile, self.loads, self.bodies, self.replies, self.n = profile, [], [], replies, 0

    def current(self):
        return self.profile

    def load(self, name):
        self.loads.append(name)
        self.profile = name

    def complete(self, body):
        self.bodies.append(body)
        if self.replies is not None:
            text = self.replies.pop(0) if self.replies else "no idea"
        else:
            import re
            n = int(re.search(r"Write (\d+) test", body["messages"][-1]["content"]).group(1))
            tests = []
            for _ in range(n):
                self.n += 1
                tests.append({"name": f"T{self.n}", "prompt": f"task number {self.n}",
                              "checks": [{"kind": "contains", "value": str(self.n)}]})
            text = json.dumps({"tests": tests})
        return {"choices": [{"message": {"content": text}}]}


class Templates(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_starter_set_once_then_the_owners_list(self):
        ts = lab.templates(self.d)
        self.assertEqual(len(ts), len(lab.STARTER_TEMPLATES))
        lab.archive(self.d, "templates", ts[0]["id"])
        mine = lab.save(self.d, "templates", {"name": "Mine", "instructions": "Ask about birds", "weight": 5})
        ids = [t["id"] for t in lab.templates(self.d)]
        self.assertNotIn(ts[0]["id"], ids, "an archived starter template doesn't come back")
        self.assertIn(mine["id"], ids)
        self.assertTrue((self.d / "lab" / "templates" / f"{ts[0]['id']}.json").exists(), "archived, not deleted")
        with self.assertRaises(lab.LabError):
            lab.save(self.d, "templates", {"name": "No instructions"})

    def test_random_picks_by_weight_and_skips_weight_zero(self):
        pool = [{"name": "a", "weight": 0}, {"name": "b", "weight": 1}, {"name": "c", "weight": 9}]
        rng = random.Random(1)
        picks = [testgen.pick_template(pool, rng)["name"] for _ in range(300)]
        self.assertNotIn("a", picks)
        self.assertGreater(picks.count("c"), picks.count("b") * 3)
        self.assertEqual(testgen.pick_template([], rng)["name"], "Anything")


class Parse(unittest.TestCase):
    def test_broken_items_and_checks_are_dropped(self):
        text = "Sure!\n" + json.dumps({"tests": [
            {"name": "ok", "prompt": "Add 2 and 2", "checks": [{"kind": "contains", "value": 4},
                                                                {"kind": "file_exists", "path": "x.txt"},
                                                                {"kind": "regex", "value": "("},
                                                                {"kind": "nope", "value": "x"}]},
            {"name": "no prompt"}, "junk"]}) + "\nHope that helps."
        got = testgen.parse(text, tools=False, network=False, rubric="be right", source={"mode": "random"})
        self.assertEqual(len(got), 1)
        t = got[0]
        self.assertEqual(t["turns"], ["Add 2 and 2"])
        self.assertEqual(t["checks"], [{"kind": "contains", "value": "4", "case": False}],
                         "file check dropped without a box; bad regex and unknown kind dropped")
        self.assertEqual(t["rubric"], "be right")
        self.assertFalse(t["tools"])
        boxed = testgen.parse(text, tools=True, network=False, rubric="", source={})
        self.assertIn({"kind": "file_exists", "path": "x.txt"}, boxed[0]["checks"])
        self.assertEqual(testgen.parse("I can't do that", False, False, "", {}), [])

    def test_requests_are_checked(self):
        d = Path(tempfile.mkdtemp())
        try:
            for bad in ({"mode": "x", "profile": "chat"}, {"mode": "random"}, {"mode": "random", "profile": "c", "count": 0},
                        {"mode": "random", "profile": "c", "count": 51}, {"mode": "prompt", "profile": "c", "prompt": " "},
                        {"mode": "template", "profile": "c", "template": "missing"}):
                with self.assertRaises(lab.LabError, msg=bad):
                    testgen.clean_request(bad, d)
            r = testgen.clean_request({"mode": "prompt", "profile": "c", "prompt": "birds", "network": True}, d)
            self.assertEqual((r["tools"], r["network"]), (False, False), "no internet without a box")
        finally:
            shutil.rmtree(d, ignore_errors=True)


class Jobs(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_random_just_a_number_in_batches(self):
        eng = StubEngine()
        job = testgen.Job(self.d, {"mode": "random", "count": 7, "profile": "chat"}, eng, rng=random.Random(3))
        job.execute()
        st = job.snapshot()
        self.assertEqual((st["state"], st["done"], len(st["drafts"]), st["error"]), ("done", 7, 7, None))
        self.assertEqual(len(eng.bodies), 2, "5 + 2")
        self.assertTrue(all(d["source"]["mode"] == "random" and d["source"]["template_name"] for d in st["drafts"]))
        self.assertEqual(eng.loads, [], "the right model was already loaded")

    def test_template_mode_uses_its_box_and_avoids_existing_tests(self):
        lab.save(self.d, "tests", {"name": "old", "prompt": "task number 1"})
        tpl = lab.save(self.d, "templates", {"name": "Box work", "instructions": "File chores", "tools": True})
        eng = StubEngine()
        job = testgen.Job(self.d, {"mode": "template", "template": tpl["id"], "count": 3, "profile": "chat"}, eng)
        job.execute()
        drafts = job.snapshot()["drafts"]
        self.assertEqual(len(drafts), 3)
        self.assertNotIn("task number 1", [d["turns"][0] for d in drafts], "a duplicate of an existing test is dropped")
        self.assertTrue(all(d["tools"] and not d["box"]["network"] for d in drafts))
        msg = eng.bodies[0]["messages"][-1]["content"]
        self.assertIn("File chores", msg)
        self.assertIn("isolated Linux box", msg)
        self.assertIn("task number 1", msg, "existing tests are listed so the model avoids them")

    def test_prompt_mode_loads_the_writer_and_puts_the_old_model_back(self):
        eng = StubEngine(profile="big")
        job = testgen.Job(self.d, {"mode": "prompt", "prompt": "Questions about the moon", "count": 2,
                                   "profile": "chat"}, eng)
        job.execute()
        self.assertEqual(eng.loads, ["chat", "big"])
        self.assertEqual(job.snapshot()["restored"], "big")
        self.assertIn("Questions about the moon", eng.bodies[0]["messages"][-1]["content"])

    def test_a_model_that_gives_nothing_usable_stops(self):
        eng = StubEngine(replies=["nope"] * 50)
        job = testgen.Job(self.d, {"mode": "random", "count": 3, "profile": "chat"}, eng)
        job.execute()
        st = job.snapshot()
        self.assertEqual(st["state"], "done")
        self.assertIn("only gave 0", st["error"])
        self.assertLessEqual(len(eng.bodies), 7)

    def test_stop(self):
        eng = StubEngine()
        job = testgen.Job(self.d, {"mode": "random", "count": 20, "profile": "chat"}, eng)
        job.stop.set()
        job.execute()
        self.assertEqual(job.snapshot()["state"], "stopped")


class GenerateApi(Env):
    def test_generate_through_the_gateway(self):
        self.start_engine("chat")
        base = self.inproc_gateway()
        _, _, ov = self.req(base + "/api/lab")
        self.assertEqual(len(ov["templates"]), len(lab.STARTER_TEMPLATES))
        code, _, t = self.req(base + "/api/lab/templates", {"values": {"name": "Birds", "instructions": "Ask about birds"}})
        self.assertEqual(code, 200, t)
        code, _, _ = self.req(base + "/api/lab/generate", {"mode": "random", "count": 3, "profile": "nope"})
        self.assertEqual(code, 400)
        code, _, r = self.req(base + "/api/lab/generate", {"mode": "template", "template": t["item"]["id"], "count": 3,
                                                           "profile": "chat"})
        self.assertEqual(code, 202, r)
        for _ in range(100):
            _, _, g = self.req(base + "/api/lab/generate")
            if g["gen"]["finished"]:
                break
            time.sleep(0.1)
        g = g["gen"]
        self.assertEqual((g["state"], len(g["drafts"])), ("done", 3), g)
        self.assertEqual(g["drafts"][0]["checks"], [{"kind": "contains", "value": "echo", "case": False}],
                         "the box check and the unknown kind are dropped (template has no box)")
        self.gw.lab_run = types.SimpleNamespace(state={"state": "running"})  # a test run going: no generating
        code, _, busy = self.req(base + "/api/lab/generate", {"mode": "random", "count": 1, "profile": "chat"})
        self.assertEqual(code, 409, busy)
        self.gw.lab_run = None
        acts = [e for e in self.gw.activity.read(None, limit=100) if e.get("kind") == "lab"]
        self.assertTrue(any(e["action"] == "generate" and e["details"].get("mode") == "template" for e in acts), acts)


if __name__ == "__main__":
    unittest.main()
