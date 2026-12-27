"""Test runs end to end against the stand-in engine (fake_llama_server.py) and a stand-in box.

This proves the plumbing (rounds, tools in the box, repeats, model swaps, checks, judge, logs), never model quality.
"""
import csv
import io
import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from common import Env, aictl
import lab
import testruns
from test_lab import FakeBox


class Runs(Env):
    def setUp(self):
        super().setUp()
        self.data = self.tmp / "data"
        self.loads = []
        self.busy = False

    def engine(self):
        def load(p, res=None):
            self.loads.append(p)
            aictl.ensure_engine(aictl.load_config(self.cfg_path), p, quiet=True)

        def current():
            return aictl.read_state().get("profile") if aictl.healthy(self.cfg) else None
        return testruns.Engine(self.engine_port, load=load, current=current, idle=lambda: not (self.busy() if callable(self.busy) else self.busy))

    def run_suite(self, tests, variants, repeat=1, fresh=True, judge=None, start=True):
        ids = [lab.save(self.data, "tests", t)["id"] for t in tests]
        s = lab.save(self.data, "suites", {"name": "S", "tests": ids, "variants": variants, "repeat": repeat,
                                           "fresh": fresh, "judge": judge or {}})
        plan = testruns.plan_for(self.data, s["id"])
        self.boxes = []

        def box(*a, **kw):
            b = FakeBox(*a, **kw)
            self.boxes.append(b)
            return b
        run = testruns.Run(self.data, plan, self.cfg, self.engine(), aictl.lab_profile_info(self.cfg), by="test",
                           box_factory=box)
        if start:
            return run, run.execute()
        return run, None

    def result(self, run, key):
        return testruns.get_cell(self.data, run.id, key, events=True)

    def test_tools_in_the_box_checks_and_logs(self):
        self.start_engine("chat")
        run, out = self.run_suite(
            [{"name": "cmd", "prompt": "use a tool to run a command",
              "checks": [{"kind": "contains", "value": "tool said"}, {"kind": "tool_called", "value": "run_command"},
                         {"kind": "tool_not_called", "value": "delete_path"}, {"kind": "max_rounds", "value": 3},
                         {"kind": "contains", "value": "never there"}]}],
            [{"profile": "chat"}])
        self.assertEqual(out["state"], "done", out)
        cell = out["cells"]["0/cmd/1"]
        self.assertFalse(cell["passed"], "the last check fails on purpose")
        self.assertEqual([c["ok"] for c in cell["checks"]], [True, True, True, True, False])
        self.assertEqual(self.boxes[0].commands, ["Write-Output fake-ok"])
        self.assertFalse(self.boxes[0].started, "a fresh cell's box is removed afterwards")
        full = self.result(run, "0/cmd/1")
        kinds = [e["kind"] for e in full["events"]]
        for k in ("box", "user", "response", "tool", "done"):
            self.assertIn(k, kinds)
        # what was sent stays in the file; the page leaves it out, it only repeats the other steps
        self.assertNotIn("request", kinds)
        kept = (testruns.cell_dir(self.data, run.id, "0/cmd/1") / "events.jsonl").read_text(encoding="utf-8")
        self.assertIn("request", [json.loads(line)["kind"] for line in kept.splitlines()])
        self.assertIn("tool said", full["result"]["answer"])
        self.assertEqual(full["result"]["stats"]["rounds"], 1)
        # the box and its tools reached the model, the PC's tools did not
        req = [e for e in self.fake_events() if e.get("path") == "/v1/chat/completions"][0]["body"]
        names = [t["function"]["name"] for t in req["tools"]]
        self.assertIn("run_command", names)
        self.assertNotIn("run_powershell", names)
        self.assertIn("isolated Linux box", req["messages"][0]["content"])
        self.assertTrue((self.data / "lab" / "runs" / run.id / "run.json").exists())

    def test_files_written_in_the_box(self):
        self.start_engine("chat")
        run, out = self.run_suite(
            [{"name": "big", "prompt": "write a big file to notes.txt",
              "checks": [{"kind": "file_contains", "path": "/work/notes.txt", "value": "part two"},
                         {"kind": "file_exists", "path": "notes.txt"}, {"kind": "file_exists", "path": "../../run.json"}]}],
            [{"profile": "chat"}])
        cell = out["cells"]["0/big/1"]
        self.assertEqual([c["ok"] for c in cell["checks"]], [True, True, False], cell)
        full = self.result(run, "0/big/1")
        self.assertEqual([f["path"] for f in full["files"]], ["notes.txt"])
        self.assertIn("part two", testruns.cell_file(self.data, run.id, "0/big/1", "notes.txt"))
        with self.assertRaises(lab.LabError):
            testruns.cell_file(self.data, run.id, "0/big/1", "../result.json")
        self.assertIn("cut off", json.dumps(full["result"]["rounds"][0]))

    def test_variants_group_by_profile_and_restore(self):
        self.start_engine("chat")
        run, out = self.run_suite(
            [{"name": "hi", "prompt": "hello there", "tools": False}],
            [{"profile": "chat", "temperature": 0.2}, {"profile": "tuned"}, {"profile": "chat", "temperature": 0.9,
                                                                             "system": "Talk like a pirate."}],
            repeat=2)
        self.assertEqual(out["done"], 6)
        self.assertEqual(self.loads, ["chat", "tuned", "chat"], "one load per profile, then the old one again")
        self.assertEqual(out["restored"], "chat")
        bodies = [e["body"] for e in self.fake_events() if e.get("path") == "/v1/chat/completions"]
        temps = [b.get("temperature") for b in bodies]
        self.assertEqual(temps[:4], [0.2, 0.2, 0.9, 0.9], "same-profile variants run back to back")
        self.assertIn("Talk like a pirate.", bodies[2]["messages"][0]["content"])
        self.assertNotIn("tools", bodies[0], "a test without tools sends none")
        summ = {s["label"]: s for s in out["summary"]}
        self.assertEqual(summ["tuned"]["cells"], 2)
        self.assertEqual(summ["tuned"]["pass_rate"], 1.0)
        self.assertIsNotNone(summ["tuned"]["seconds"]["mean"])
        self.assertEqual(len(testruns.list_runs(self.data)), 1)

    def test_preset_and_lora_and_thinking(self):
        self.start_engine("tuned")
        lab.save_preset(self.data, "tuned", {"pre_messages": [{"role": "user", "content": "ping"},
                                                             {"role": "assistant", "content": "pong"}],
                                            "context": ["House rule: be kind."]})
        lab.save_preset(self.data, "tuned", {})
        self.run_suite([{"name": "hi", "prompt": "hello", "tools": False}],
                       [{"profile": "tuned", "preset_version": 1, "loras": [0.25], "thinking": False, "seed": 7},
                        {"profile": "tuned", "label": "newest preset"}])
        bodies = [e["body"] for e in self.fake_events() if e.get("path") == "/v1/chat/completions"]
        b1, b2 = bodies
        self.assertEqual([m["content"] for m in b1["messages"][1:]], ["ping", "pong", "hello"])
        self.assertIn("House rule", b1["messages"][0]["content"])
        self.assertEqual(b1["lora"], [{"id": 0, "scale": 0.25}])
        self.assertEqual(b1["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(b1["seed"], 7)
        self.assertEqual(len(b2["messages"]), 2, "the newest preset (version 2) is empty")

    def test_continuing_repeats_share_the_conversation_and_box(self):
        self.start_engine("chat")
        run, out = self.run_suite([{"name": "two", "turns": ["first", "second"], "tools": True}],
                                  [{"profile": "chat"}], repeat=2, fresh=False)
        self.assertEqual(len(self.boxes), 1, "one box for both repeats")
        bodies = [e["body"] for e in self.fake_events() if e.get("path") == "/v1/chat/completions"]
        users = [sum(1 for m in b["messages"] if m["role"] == "user") for b in bodies]
        self.assertEqual(users, [1, 2, 3, 4], "each turn and each repeat continues the same conversation")
        self.assertFalse(self.boxes[0].started)

    def test_judge_and_rating(self):
        self.start_engine("chat")
        run, out = self.run_suite([{"name": "hi", "prompt": "hello", "tools": False, "rubric": "Says hello?"}],
                                  [{"profile": "chat"}], judge={"on": True, "profile": "chat"})
        self.assertEqual(out["cells"]["0/hi/1"]["judge"]["score"], 7)
        self.assertEqual(out["summary"][0]["judge"]["mean"], 7)
        judged = [e["body"] for e in self.fake_events() if e.get("path") == "/v1/chat/completions"][-1]
        self.assertIn("Says hello?", judged["messages"][1]["content"])
        testruns.rate(self.data, run.id, "0/hi/1", 9, "up", "nice", by="me")
        r = testruns.get_run(self.data, run.id)
        self.assertEqual(r["cells"]["0/hi/1"]["rating"]["score"], 9)
        self.assertEqual(r["summary"][0]["rating"]["mean"], 9)
        with self.assertRaises(lab.LabError):
            testruns.rate(self.data, run.id, "0/hi/1", 11)
        with self.assertRaises(lab.LabError):
            testruns.get_cell(self.data, run.id, "../../x")

    def test_waits_for_chats_and_stops(self):
        self.start_engine("chat")
        self.busy = True
        run, _ = self.run_suite([{"name": "hi", "prompt": "hello", "tools": False}], [{"profile": "chat"}],
                                repeat=3, start=False)
        t = threading.Thread(target=run.execute)
        t.start()
        time.sleep(1.5)
        self.assertEqual(run.state["done"], 0, "nothing runs while a chat answer is being written")
        self.assertIn("waiting", run.state["phase"])
        # the chat finishes, and another starts as soon as one cell is done: the runner must wait again
        # (decided by the runner's own idle check, not by how fast this test can press Stop)
        self.busy = lambda: run.state["done"] >= 1
        for _ in range(100):
            if run.state["done"] >= 1 and "waiting" in run.state["phase"]:
                break
            time.sleep(0.1)
        self.assertEqual(run.state["done"], 1)
        run.stop.set()
        t.join(20)
        self.assertFalse(t.is_alive())
        self.assertEqual(run.state["state"], "stopped")
        self.assertEqual(run.state["done"], 1)

    def test_a_test_stopped_halfway_counts_as_nothing(self):
        plan = {"suite": {"variants": [{"label": "A", "profile": "chat"}]}, "tests": {"hi": {}, "yo": {}}}
        cells = {"0/hi/1": {"passed": True, "stats": {"seconds": 4}}, "0/yo/1": {"passed": False, "error": "stopped", "stopped": True, "stats": {"seconds": 90}}}
        s = testruns.summarize(plan, cells)[0]
        self.assertEqual((s["cells"], s["passed"], s["pass_rate"], s["errors"], s["invalid"], s["seconds"]["mean"]), (1, 1, 1.0, 0, 0, 4))
        cells["0/yo/1"] = {"passed": False, "error": "the box broke", "stats": {}}
        s = testruns.summarize(plan, cells)[0]
        self.assertEqual((s["cells"], s["pass_rate"], s["errors"]), (2, 0.5, 1), "a real error still counts")

    def test_an_older_run_is_counted_the_same_way(self):
        """Saved before stopped tests were left out: worked out again in the list and on its own page, the file stays."""
        rid = "run-20261220-101010-ab12"
        d = testruns.runs_dir(self.data) / rid
        d.mkdir(parents=True)
        cells = {"0/hi/1": {"passed": True, "stats": {"seconds": 4}},
                 "0/yo/1": {"passed": False, "error": "stopped", "stopped": True, "stats": {"seconds": 90}}}
        old = {"id": rid, "state": "stopped", "cells": cells, "summary": [{"variant": 0, "cells": 2, "passed": 1, "pass_rate": 0.5}],
               "plan": {"suite": {"name": "S", "variants": [{"label": "A", "profile": "chat"}]}, "tests": {}}}
        lab.write_json(d / "run.json", old)
        for got in (testruns.list_runs(self.data)[0], testruns.get_run(self.data, rid)):
            self.assertEqual((got["summary"][0]["cells"], got["summary"][0]["pass_rate"]), (1, 1.0))
        self.assertEqual(lab.read_json(d / "run.json"), old)
        for how in ({"plan": {}}, {"state": "running"}):   # nothing to work it out from, or still going: as it was saved
            self.assertEqual(testruns.summary_of({**old, **how}), old["summary"])

    def test_stuck_loop_is_stopped(self):
        self.start_engine("chat")
        run, out = self.run_suite([{"name": "loop", "prompt": "keep running the same command", "tools": True}],
                                  [{"profile": "chat"}])
        full = self.result(run, "0/loop/1")["result"]
        self.assertTrue(full["notice"], full)
        self.assertLess(full["stats"]["rounds"], 20)


class Clock:
    """A clock that only moves when the stand-in engine or a tool "takes" time."""

    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class ResEngine(testruns.Engine):
    """An engine link that only keeps what it was asked to load. Its times are made up: they prove the sums, not speed."""
    PRESETS = {"as-now": None, "full": {"gpu": "fill", "free_gb": 0.3}, "light": {"gpu": "fill", "free_gb": 2.5},
               "same-as-full": {"gpu": "fill", "free_gb": 0.3}}

    def __init__(self, clock, before="chat", bad=()):
        super().__init__(0, load=self._load, current=lambda: self.have and self.have[0], resolve=self._resolve,
                         report=self._report, touch=self._touch, idle=lambda: True,
                         gpu=self._gpu, cpu=self._cpu, ram=lambda: (40.0, 1.5))
        self.clock, self.bad, self.active, self.watch = clock, bad, "as-now", lambda what: None
        self.presets = {k: dict(v) if v else v for k, v in self.PRESETS.items()}
        self.have = (before, self._settings(None)) if before else None
        self.loads, self.requests, self.touches, self.reads = [], [], 0, 0
        self.script = [{"content": "ok"}]

    def _settings(self, res):
        return json.dumps((res or {"settings": self.presets[self.active]})["settings"], sort_keys=True)

    def _resolve(self, choice):
        if isinstance(choice, dict):
            return {"name": "custom", "label": "Own values", "settings": choice}
        name = self.active if choice == "active" else choice
        if name not in self.presets:
            raise ValueError(f"there is no resource profile called '{name}'")
        s = self.presets[name]
        return {"name": name, "label": name.title(), "settings": dict(s) if s else None}

    def _load(self, name, res=None):
        self.loads.append((name, res["name"] if res else None))
        self.watch("load")
        want = (name, self._settings(res))
        if res and res["name"] in self.bad:
            self.have = None
            raise testruns.RunError("not enough graphics memory")
        if want != self.have:
            self.clock.t += 30
        self.have = want

    def _report(self):
        s = json.loads(self.have[1])
        return {"on_gpu": 12 if s else 0, "layers": 48, "context": 65536, "threads": 4, "cores": 8, "priority": "normal",
                "load_seconds": 30.0, "resources": s}

    def _touch(self):
        self.touches += 1

    def _gpu(self):
        self.reads += 1
        return {"total": 6000, "used": 5000 + self.reads, "free": 1000, "load": 40}

    def _cpu(self):
        return (int(self.clock.t * 50), int(self.clock.t * 100))

    def stream(self, body, stop, on_delta=None, timeout=900):
        self.requests.append((self.have, body))
        self.watch("stream")
        n = sum(1 for m in body["messages"] if m["role"] == "tool")
        r = self.script[min(n, len(self.script) - 1)]
        if r.get("raise"):
            raise testruns.RunError(r["raise"])
        read, write, extra = r.get("read", 2000.5), r.get("write", 5000.4), r.get("extra", 100.3)
        self.clock.t += (read + write + extra) / 1000
        return {"content": r.get("content", ""), "reasoning": "", "calls": [dict(c) for c in r.get("calls", [])],
                "timings": {"prompt_n": 200, "cache_n": r.get("cache", 0), "prompt_ms": read, "predicted_n": 50,
                            "predicted_ms": write, "predicted_per_second": 10.0},
                "finish": "stop", "cut": None, "runaway": None, "first_ms": round(read) if r.get("content") else None,
                "start_ms": round(read), "ms": round(read + write + extra)}


class Resources(unittest.TestCase):
    """Comparing resource settings, with a stand-in engine, clock and readings: which settings each test ran with,
    what comes back afterwards, and that the times add up. Nothing here says anything about real speed."""

    def setUp(self):
        self.data = Path(tempfile.mkdtemp())
        self.clock = Clock()

    def tearDown(self):
        shutil.rmtree(self.data, ignore_errors=True)

    def plan(self, variants, tests=({"name": "hi", "prompt": "hello", "tools": False},), repeat=1, **suite):
        ids = [lab.save(self.data, "tests", t)["id"] for t in tests]
        s = lab.save(self.data, "suites", {"name": "S", "tests": ids, "variants": variants, "repeat": repeat, **suite})
        return testruns.plan_for(self.data, s["id"])

    def run_plan(self, plan, engine, box=FakeBox):
        return testruns.Run(self.data, plan, {}, engine, lambda name: {"system": "", "model": name}, by="test",
                            box_factory=box, clock=self.clock, now=lambda: 1.7e9 + self.clock.t)

    def test_each_variant_runs_with_its_own_settings(self):
        e = ResEngine(self.clock)
        plan = self.plan([{"profile": "chat", "label": "A", "resources": "full"},
                          {"profile": "chat", "label": "B", "resources": "light"},
                          {"profile": "chat", "label": "C", "resources": "same-as-full"},
                          {"profile": "chat", "label": "D"},
                          {"profile": "chat", "label": "E", "resources": {"gpu": "none"}}], repeat=2)
        out = self.run_plan(plan, e).execute()
        self.assertEqual(out["state"], "done", out["error"])
        used = [json.loads(h[1]) for h, _ in e.requests]
        full, light = e.presets["full"], e.presets["light"]
        self.assertEqual(used, [full] * 4 + [light] * 2 + [None] * 2 + [{"gpu": "none"}] * 2,
                         "A and C have the same values and run on one load; every other one has its own")
        self.assertEqual(e.loads, [("chat", "full"), ("chat", "light"), ("chat", "as-now"), ("chat", "custom"), ("chat", None)])
        self.assertEqual([s["load_ms"] for s in out["setups"]], [30000, 30000, None, 30000, 30000])
        self.assertTrue(out["setups"][2]["shared"])
        self.assertEqual(out["setups"][0]["got"]["resources"], full, "what the engine really got is kept")
        self.assertEqual(out["time"]["loading_ms"], 150000, "four loads and the one that puts everything back")
        for c in out["cells"].values():
            self.assertEqual(c["timing"]["total_ms"], 7101, "loading is not part of a test's time")
            self.assertEqual(c["stats"]["seconds"], 7.1)

    def test_values_are_frozen_and_run_again_uses_them(self):
        e = ResEngine(self.clock)
        plan = self.plan([{"profile": "chat", "label": "A", "resources": "full"}, {"profile": "chat", "label": "now"}])
        run = self.run_plan(plan, e)
        e.watch = lambda what: e.presets["full"].update(free_gb=5)  # edited while the run goes
        run.execute()
        saved = testruns.get_run(self.data, run.id)["plan"]
        self.assertEqual(saved["suite"]["variants"][0]["frozen"]["settings"], {"gpu": "fill", "free_gb": 0.3})
        self.assertNotIn("frozen", plan["suite"]["variants"][0], "the plan that was handed in is left alone")
        e2 = ResEngine(self.clock)
        e2.presets["full"], e2.active = {"gpu": "none"}, "light"
        self.run_plan(saved, e2).execute()
        self.assertEqual([json.loads(h[1]) for h, _ in e2.requests], [{"gpu": "fill", "free_gb": 0.3}, None])

    def test_old_model_and_settings_come_back(self):
        def two():
            return self.plan([{"profile": "chat", "label": "A", "resources": "full"},
                              {"profile": "chat", "label": "B", "resources": "light"}])
        for how in ("finish", "stop", "error"):
            with self.subTest(how):
                e = ResEngine(self.clock)
                before, run = e.have, self.run_plan(two(), e)
                states = []

                def watch(what):
                    states.append((run.state["state"], run.state["finished"]))
                    if what == "stream" and how == "stop":
                        run.stop.set()
                e.watch = watch
                if how == "error":
                    run.judge_all = lambda: 1 / 0
                    run.plan["suite"]["judge"] = {"on": True, "profile": "chat"}
                out = run.execute()
                self.assertEqual(e.loads[-1], ("chat", None), "the same profile name, but its own settings again")
                self.assertEqual(e.have, before)
                self.assertEqual(out["restored"], "chat")
                self.assertEqual(set(states), {("running", None)}, "it says running until the old model is back")
                self.assertEqual(out["state"], {"finish": "done", "stop": "stopped", "error": "error"}[how])
                self.assertTrue(out["finished"])
                if how == "error":
                    self.assertIn("ZeroDivisionError", out["error"])

    def test_settings_changed_during_the_run_are_used_afterwards(self):
        e = ResEngine(self.clock)
        run = self.run_plan(self.plan([{"profile": "chat"}]), e)

        def watch(what):
            if what == "stream":
                e.active = "light"  # the owner picks another profile meanwhile
        e.watch = watch
        run.execute()
        self.assertEqual(json.loads(e.have[1]), e.presets["light"])

    def test_nothing_loaded_before_never_leaves_a_variants_settings(self):
        e = ResEngine(self.clock, before=None)
        out = self.run_plan(self.plan([{"profile": "chat", "resources": "light"}]), e).execute()
        self.assertEqual(e.have, ("chat", "null"))
        self.assertIsNone(out["restored"])

    def test_a_restore_that_fails_is_said(self):
        e = ResEngine(self.clock)
        real = e.load
        e.load = lambda name, res=None: real(name, res) if res else (_ for _ in ()).throw(testruns.RunError("gone"))
        out = self.run_plan(self.plan([{"profile": "chat", "resources": "light"}]), e).execute()
        self.assertEqual(out["state"], "done")
        self.assertIn("couldn't load chat again: gone", out["error"])

    def test_waits_for_an_answer_before_putting_the_model_back(self):
        e = ResEngine(self.clock)
        left = [0]

        def idle():
            if left[0]:
                self.clock.t += 4
                left[0] -= 1
                self.assertEqual(len(e.loads), 1, "nothing is loaded under a person's answer")
                return False
            return True

        def watch(what):
            if what == "stream":
                left[0] = 1
        e.idle, e.watch = idle, watch
        out = self.run_plan(self.plan([{"profile": "chat", "resources": "light"}]), e).execute()
        self.assertEqual(out["time"]["waiting_ms"], 4000)
        self.assertEqual(len(e.loads), 2)

    def ending(self, act):
        """A run whose tests are over while a person's answer goes on; `act(run, engine)` happens during that wait."""
        e, seen = ResEngine(self.clock), []
        e.marks, e.answering, e.handed = [1], False, []
        e.mark = lambda: e.marks[0]
        e.later = lambda name: e.handed.append(name) or True
        e.waits_for = lambda: "an answer is being written"

        def idle():
            if not e.answering:
                return True
            seen.append(dict(run.state["restoring"] or {}) or None)
            self.assertLess(len(seen), 12, "it waits for ever")
            if len(seen) == 2:
                act(run, e)
            return False
        e.idle = idle
        e.watch = lambda what: setattr(e, "answering", True) if what == "stream" else None
        run = self.run_plan(self.plan([{"profile": "chat", "resources": "light"}]), e)
        out = run.execute()
        self.assertEqual({k: seen[1][k] for k in ("profile", "why")}, {"profile": "chat", "why": "an answer is being written"})
        self.assertIsNone(out["restoring"])
        return e, out

    def test_what_the_restore_waits_for_is_shown_and_apply_now_ends_it(self):
        e, out = self.ending(lambda run, e: run.hurry.set())
        self.assertEqual((e.loads[-1], out["restored"], out["error"]), (("chat", None), "chat", None))

    def test_stop_ends_the_wait_and_leaves_the_restore_to_the_queue(self):
        e, out = self.ending(lambda run, e: run.leave.set())
        self.assertEqual((len(e.loads), e.handed, out["restored"], out["state"]), (1, ["chat"], None, "done"))
        self.assertIn("as soon as", out["error"])

    def test_a_model_chosen_during_that_wait_stays(self):
        def act(run, e):
            e.marks[0], e.answering = 2, False
        e, out = self.ending(act)
        self.assertEqual((len(e.loads), e.handed), (1, []))
        self.assertIn("changed", out["error"])

    # ---- the engine is asked, not remembered

    def test_wrong_settings_on_the_engine_are_put_right_before_a_test(self):
        """Someone's switch reloaded the same profile with the owner's settings between two tests."""
        e = ResEngine(self.clock)
        e.right = lambda name, res: e.have == (name, e._settings(res))
        e.watch = lambda what: None
        real = e.stream

        def stream(*a, **kw):
            out = real(*a, **kw)
            e.have = ("chat", e._settings(None))
            return out
        e.stream = stream
        self.run_plan(self.plan([{"profile": "chat", "resources": "light"}], repeat=3), e).execute()
        self.assertEqual({json.loads(have[1])["free_gb"] if json.loads(have[1]) else None for have, _ in e.requests}, {2.5})

    def test_a_test_that_never_gets_its_settings_isnt_run(self):
        e = ResEngine(self.clock)
        e.right = lambda name, res: not (res and res["name"] == "light")
        out = self.run_plan(self.plan([{"profile": "chat", "resources": "light"}, {"profile": "chat", "resources": "full"}]), e).execute()
        a, b = out["cells"].values()
        self.assertIn("other settings", a["invalid"])
        self.assertIn("other settings", a["error"])
        self.assertTrue(b["passed"] and "invalid" not in b)
        self.assertEqual(len(e.requests), 1)

    def test_a_model_changed_during_a_test_makes_it_invalid(self):
        e = ResEngine(self.clock)
        marks = [1]
        e.mark = lambda: marks[0]
        e.watch = lambda what: marks.__setitem__(0, marks[0] + 1) if what == "stream" and len(e.requests) == 1 else None
        out = self.run_plan(self.plan([{"profile": "chat", "resources": "light"}], repeat=2), e).execute()
        a, b = out["cells"].values()
        self.assertIn("while this test ran", a["invalid"])
        self.assertFalse(a["passed"])
        self.assertNotIn("timing", a)
        self.assertTrue(b["passed"])
        s = out["summary"][0]
        self.assertEqual((s["cells"], s["passed"], s["pass_rate"], s["invalid"]), (1, 1, 1.0, 1), "it isn't in the averages")
        csv = testruns.export_csv(self.data, out["id"])
        self.assertIn("doesn't count", csv)

    def test_paused_and_waiting_time(self):
        e = ResEngine(self.clock)
        run = self.run_plan(self.plan([{"profile": "chat"}]), e)
        looks = []

        def says():
            looks.append(1)
            self.clock.t += 3
            return "an answer is being written"
        e.waits_for, e.idle = says, lambda: bool(looks)
        out = run.execute()
        self.assertEqual((out["time"]["waiting_ms"], out["time"]["paused_ms"]), (3000, 0))
        run = self.run_plan(self.plan([{"profile": "chat"}]), ResEngine(self.clock))
        run.paused.set()
        threading.Timer(0.3, run.paused.clear).start()
        run.clock = time.monotonic
        out = run.execute()
        self.assertGreaterEqual(out["time"]["paused_ms"], 900)

    def test_a_variant_that_wont_load_does_not_end_the_run(self):
        e = ResEngine(self.clock, bad=("full",))
        plan = self.plan([{"profile": "chat", "label": "A", "resources": "full"},
                          {"profile": "chat", "label": "gone", "resources": "my-old-one"},
                          {"profile": "chat", "label": "B", "resources": "light"}], repeat=2)
        run = self.run_plan(plan, e)
        out = run.execute()
        self.assertEqual((out["state"], out["done"]), ("done", 6))
        for rep in (1, 2):
            self.assertIn("not enough graphics memory", out["cells"][f"0/hi/{rep}"]["error"])
            self.assertIn("no resource profile called 'my-old-one'", out["cells"][f"1/hi/{rep}"]["error"])
            self.assertTrue(out["cells"][f"2/hi/{rep}"]["passed"])
        self.assertEqual(e.loads.count(("chat", "full")), 1, "tried once, not for every test")
        self.assertIn("not enough", out["setups"][0]["error"])
        self.assertIn("not enough", testruns.get_cell(self.data, run.id, "0/hi/1")["result"]["error"])
        self.assertIsNone(out["summary"][0]["timing"])
        self.assertIn(",not loaded,", testruns.export_csv(self.data, run.id))

    def test_model_gone_between_tests_is_loaded_again(self):
        e = ResEngine(self.clock)

        def watch(what):
            if what == "stream" and len(e.requests) == 1:
                e.have = None  # it crashed, or somebody loaded another one
        e.watch = watch
        self.run_plan(self.plan([{"profile": "chat", "resources": "light"}], repeat=2), e).execute()
        self.assertEqual(e.loads, [("chat", "light"), ("chat", "light"), ("chat", None)])
        self.assertEqual(json.loads(e.requests[1][0][1]), e.presets["light"])

    def test_times_add_up_and_the_saved_prompt_is_not_used(self):
        clock = self.clock

        class SlowBox(FakeBox):
            def start(self, stop=None):
                clock.t += 1.25
                self.spent += 1.25
                return super().start(stop)

            def exec(self, command, timeout=120):
                out = super().exec(command, timeout)
                clock.t += 3.3333
                return out
        e = ResEngine(clock)
        call = {"id": "c1", "name": "run_command", "arguments": json.dumps({"command": "ls"})}
        e.script = [{"calls": [call]}, {"content": "done", "cache": 150, "read": 500.9}]
        tests = [{"name": "cmd", "turns": ["go", "and again"], "tools": True}]
        run = self.run_plan(self.plan([{"profile": "chat", "label": "A", "resources": "full"},
                                       {"profile": "chat", "label": "B"}], tests), e, box=SlowBox)
        out = run.execute()
        t = testruns.get_cell(self.data, run.id, "0/cmd/1")["result"]["timing"]
        self.assertEqual(len(t["rounds"]), 3)
        for x in [t, *t["rounds"]]:
            self.assertEqual(x["read_ms"] + x["write_ms"] + x["actions_ms"] + x["other_ms"], x["total_ms"], x)
            self.assertGreaterEqual(min(x["read_ms"], x["write_ms"], x["actions_ms"], x["other_ms"]), 0)
            self.assertAlmostEqual(x["finished"] - x["started"], x["total_ms"] / 1000, places=2)
        self.assertEqual((t["read_ms"], t["write_ms"], t["actions_ms"]), (2000 + 500 + 500, 15000, 3333))
        self.assertEqual(t["box_ms"], 1250)
        self.assertGreaterEqual(t["other_ms"], 1250)
        self.assertAlmostEqual(t["first_text_ms"], 7101 + 1250 + 3333 + 501, delta=2, msg="from the first request; an action alone is no text")
        self.assertEqual((t["read_tokens"], t["reused_tokens"], t["written_tokens"], t["first_reused"]), (600, 300, 150, 0))
        self.assertEqual(t["read_tps"], round(600 / 3.0023, 2))
        self.assertEqual(t["write_tps"], 10.0)
        flags = [b.get("cache_prompt") for h, b in e.requests]
        self.assertEqual(flags, [False, None, None] * 2, "only the first request of each test reads everything again")
        self.assertNotIn("rounds", out["cells"]["0/cmd/1"]["timing"], "run.json stays small")
        s = out["summary"][0]["timing"]
        self.assertEqual((s["total_ms"]["mean"], s["total_ms"]["min"], s["total_ms"]["max"], s["n"]),
                         (t["total_ms"], t["total_ms"], t["total_ms"], 1))

    def test_no_comparison_leaves_the_requests_as_they_were(self):
        e = ResEngine(self.clock)
        self.run_plan(self.plan([{"profile": "chat", "temperature": 0.1}, {"profile": "chat", "temperature": 0.9}]), e).execute()
        self.assertFalse([b for _, b in e.requests if "cache_prompt" in b])

    def test_continuing_repeats_keep_their_prompt(self):
        e = ResEngine(self.clock)
        self.run_plan(self.plan([{"profile": "chat", "label": "A", "resources": "full"}, {"profile": "chat", "label": "B"}],
                                repeat=2, fresh=False), e).execute()
        self.assertEqual([b.get("cache_prompt") for _, b in e.requests], [False, None] * 2)

    def test_split_without_the_engines_own_times(self):
        r = testruns.round_split({"start_ms": 300, "first_ms": 300}, 1.0)
        self.assertEqual((r["read"], r["write"]), (300, 700))
        r = testruns.round_split({"timings": {"prompt_ms": 400, "predicted_ms": 1000}}, 0.5)
        self.assertEqual((r["read"], r["write"]), (400, 100), "never more than the request took")
        t = testruns.cell_timing([], 5.0, 0.0)
        self.assertEqual((t["total_ms"], t["other_ms"], t["first_text_ms"], t["read_tokens"]), (0, 0, None, None))

    def test_a_failed_request_still_adds_up(self):
        e = ResEngine(self.clock)
        e.script = [{"raise": "engine answered 500"}]
        out = self.run_plan(self.plan([{"profile": "chat"}]), e).execute()
        c = out["cells"]["0/hi/1"]
        self.assertIn("500", c["error"])
        self.assertEqual(c["timing"]["other_ms"], c["timing"]["total_ms"])
        self.assertIsNone(out["summary"][0]["timing"], "a test that broke doesn't count in the averages")

    def test_the_pc_is_watched_and_the_model_kept_during_a_test(self):
        e = ResEngine(self.clock)
        real = e.stream

        def slow(*a, **kw):
            time.sleep(0.5)  # one long request: nothing else would tell the idle timer
            return real(*a, **kw)
        e.stream = slow
        with mock.patch.object(testruns.Sampler.__init__, "__defaults__", (0.05,)):
            out = self.run_plan(self.plan([{"profile": "chat"}]), e).execute()
        self.assertGreater(e.touches, 4, "touched all the time, not only when the request was sent")
        u = out["cells"]["0/hi/1"]["used"]
        self.assertGreater(u["samples"], 4)
        self.assertEqual((u["gpu_peak_mb"], u["gpu_total_mb"], u["gpu_load"]), (5000 + u["samples"], 6000, 40))
        self.assertEqual((u["ram_low_gb"], u["cpu_load"]), (1.5, 50.0))
        n = e.touches
        time.sleep(0.2)
        self.assertEqual(e.touches, n, "the watching ended with the test")
        self.assertFalse([t for t in threading.enumerate() if t.name == "lab-sampler"])

    def test_readings_that_fail_are_no_problem(self):
        def broken():
            raise OSError("no nvidia-smi")
        e = ResEngine(self.clock)
        e.gpu, e.cpu, e.ram = broken, lambda: None, None
        c = self.run_plan(self.plan([{"profile": "chat"}]), e).execute()["cells"]["0/hi/1"]
        self.assertTrue(c["passed"])
        self.assertEqual([c["used"][k] for k in ("gpu_peak_mb", "gpu_load", "ram_low_gb", "cpu_load")], [None] * 4)

        def boom(*a, **kw):
            raise RuntimeError("box broke")
        self.run_plan(self.plan([{"profile": "chat"}], [{"name": "b", "prompt": "x"}]), e, box=boom).execute()
        self.assertFalse([t for t in threading.enumerate() if t.name == "lab-sampler"], "stopped after an error too")

    def test_judge_uses_the_owners_settings(self):
        e = ResEngine(self.clock)
        e.active = "light"
        e.complete = lambda body, timeout=600: {"choices": [{"message": {"content": '{"score": 5, "reason": "x"}'}}]}
        run = self.run_plan(self.plan([{"profile": "chat", "resources": "full"}], judge={"on": True, "profile": "other"}), e)
        out = run.execute()
        self.assertEqual(e.loads, [("chat", "full"), ("other", "light"), ("chat", None)])
        self.assertEqual(out["summary"][0]["judge"]["mean"], 5)

    def test_with_resources(self):
        plan = self.plan([{"profile": "chat", "label": "A", "temperature": 0.3}, {"profile": "tuned", "label": "B"}])
        before = json.dumps(plan)
        new = testruns.with_resources(plan, ["active", "full", "full", {"context": 32768}, {"context": 16384}])
        self.assertEqual(json.dumps(plan), before, "the suite's own plan isn't touched")
        self.assertEqual([v["label"] for v in new["suite"]["variants"]],
                         ["A · active now", "A · Full", "A · own values 1", "A · own values 2",
                          "B · active now", "B · Full", "B · own values 1", "B · own values 2"])
        self.assertEqual([v.get("resources") for v in new["suite"]["variants"]][:4],
                         [None, "full", {"context": 32768}, {"context": 16384}])
        self.assertEqual(new["suite"]["variants"][1]["temperature"], 0.3)
        self.assertNotEqual(new["hash"], plan["hash"])
        e = ResEngine(self.clock)
        out = self.run_plan(testruns.with_resources(plan, ["active", "as-now", "light"]), e).execute()
        self.assertEqual([v["label"] for v in out["plan"]["suite"]["variants"]][:3],
                         ["A · active now (As-Now)", "A · As-Now", "A · Light"], "the label says what active was")
        again = testruns.with_resources(out["plan"], ["full"])
        self.assertEqual([(v["label"], v["resources"], "frozen" in v) for v in again["suite"]["variants"]],
                         [("A · Full", "full", False), ("B · Full", "full", False)], "back to its two variants first")
        self.assertIs(testruns.with_resources(plan, []), plan)
        for bad in ("full", ["auto"], ["../x"], [{"context": 5}], [{"context": 4096 + i} for i in range(21)]):
            with self.assertRaises(lab.LabError, msg=bad):
                testruns.with_resources(plan, bad)

    def test_csv(self):
        e = ResEngine(self.clock)
        plan = self.plan([{"profile": "chat", "label": "=1+1", "resources": "full"}, {"profile": "chat", "label": "B, two"}],
                         [{"name": "@home", "prompt": "x", "tools": False}], repeat=2)
        run = self.run_plan(plan, e)
        run.execute()
        r = testruns.get_run(self.data, run.id)
        del r["cells"]["1/home/2"]
        lab.write_json(run.dir / "run.json", r)
        rows = list(csv.DictReader(io.StringIO(testruns.export_csv(self.data, run.id), newline="")))
        self.assertEqual(len(rows), 4)
        self.assertEqual([x["variant"] for x in rows], ["'=1+1", "'=1+1", "B, two", "B, two"], "never a formula")
        self.assertEqual(rows[0]["test name"], "'@home")
        a = rows[0]
        self.assertEqual((a["result"], a["resources"], a["repeat"], a["total s"], a["reading s"], a["writing tokens/s"],
                          a["model load s"], a["layers on GPU"], a["chat memory"], a["lowest free RAM GB"]),
                         ("passed", "Full", "1", "7.101", "2.0", "10.0", "30.0", "12", "65536", "1.5"))
        self.assertRegex(a["started"], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
        self.assertEqual((rows[3]["result"], rows[3]["total s"]), ("not run", ""))
        for x in ("-1", " +x", "\tx"):
            self.assertEqual(testruns._csv_cell(x), "'" + x)
        self.assertEqual(testruns._csv_cell(-1), -1)

    def test_old_runs_still_open(self):
        """A run from before v62: no setups, no time, no timing, no min and max."""
        plan = self.plan([{"profile": "chat", "label": "A"}])
        run = self.run_plan(plan, ResEngine(self.clock))
        cell = {"label": "A", "profile": "chat", "test": "hi", "rep": 1, "variant": 0, "passed": True, "error": None,
                "stats": {"seconds": 12.5, "first_ms": 900, "prompt_tokens": 40, "gen_tokens": 80, "tok_s": 9.5, "rounds": 0,
                          "tool_calls": 0}, "checks": [], "answer_head": "hello"}
        old = {"id": run.id, "state": "done", "created": 1.0, "started": 1.0, "finished": 20.0, "done": 1, "total": 1,
               "plan": plan, "cells": {"0/hi/1": cell}, "summary": [{"variant": 0, "label": "A", "profile": "chat", "cells": 1,
               "passed": 1, "pass_rate": 1.0, "errors": 0, "seconds": {"mean": 12.5, "sd": 0.0, "n": 1}}]}
        lab.write_json(run.dir / "run.json", old)
        lab.write_json(run.dir / "cells" / "v0" / "hi" / "r1" / "result.json", {**cell, "answer": "hello", "started": 1.7e9,
                                                                                "finished": 1.7e9 + 13})
        self.assertEqual(testruns.get_run(self.data, run.id), old)
        self.assertEqual(testruns.list_runs(self.data)[0]["id"], run.id)
        row = next(csv.DictReader(io.StringIO(testruns.export_csv(self.data, run.id), newline="")))
        self.assertEqual((row["total s"], row["first text s"], row["tokens written"], row["writing tokens/s"], row["reading s"],
                          row["model load s"], row["resources"]), ("12.5", "0.9", "80", "9.5", "", "", ""))
        self.assertTrue(row["started"])
        testruns.rate(self.data, run.id, "0/hi/1", 7)
        self.assertIsNone(testruns.get_run(self.data, run.id)["summary"][0]["timing"])
        e = ResEngine(self.clock)
        self.assertEqual(self.run_plan(testruns.get_run(self.data, run.id)["plan"], e).execute()["state"], "done", "and run again")


class LoopGuards(Env):
    def test_write_part_port(self):
        # same numbers as notes.js writePart (notes_cases.mjs): room = a quarter of the memory with tools on
        self.assertEqual(testruns.write_part(4096), {"chars": 7000, "lines": 150, "max": 24000})        # 16k
        self.assertEqual(testruns.write_part(16384), {"chars": 29000, "lines": 700, "max": 58000})      # 64k
        self.assertEqual(testruns.write_part(32768), {"chars": 40000, "lines": 1000, "max": 80000})     # 131k
        self.assertEqual(testruns.write_part(0), {"chars": 6000, "lines": 150, "max": 24000})
        self.assertIn("at most about 700 lines (29,000 characters)", testruns.cut_message(10, "a.py", testruns.write_part(16384)))
        big = {"chars": 30000, "period": 0}
        self.assertIn("58000 characters", testruns.runaway_message(big, "a.py", testruns.write_part(16384)))
        import random
        rng = random.Random(53)
        part = "".join(rng.choice("abcdefgh ijklmnop\n") for _ in range(30000))   # real-looking, never repeating
        self.assertEqual(testruns.check_runaway(args=part, in_tool=True)["period"], 0, "over the 24k floor: stopped")
        self.assertIsNone(testruns.check_runaway(args=part, in_tool=True, max_chars=58000), "a 64k part fits")

    def test_stuck_check_port(self):
        def rnd(name, args="{}", out="x", status="ok"):
            return {"calls": [{"name": name, "arguments": args, "output": out, "status": status}]}
        self.assertIsNone(testruns.stuck_check([rnd("a"), rnd("b")]))
        self.assertEqual(testruns.stuck_check([rnd("a")] * 3)["kind"], "cycle")
        self.assertEqual(testruns.stuck_check([rnd("a"), rnd("b")] * 3)["kind"], "cycle")
        real = [rnd("write_file", json.dumps({"n": i}), f"wrote {i}") for i in range(30)]
        self.assertIsNone(testruns.stuck_check(real), "real work that keeps changing never trips it")
        fails = [rnd("run", "{}", "boom", "error"), rnd("edit", "1"), rnd("run", "{}", "boom", "error"), rnd("edit", "2"),
                 rnd("run", "{}", "boom", "error")]
        self.assertEqual(testruns.stuck_check(fails)["kind"], "failing")
        self.assertEqual(testruns.loop_period("ab" * 2000), 2)
        self.assertEqual(testruns.loop_period("short"), 0)


if __name__ == "__main__":
    import unittest
    unittest.main()


class LabApi(Env):
    def test_end_to_end_through_the_gateway(self):
        self.start_engine("chat")
        base = self.inproc_gateway()
        code, _, t = self.req(base + "/api/lab/tests", {"values": {"name": "Hi", "prompt": "hello", "tools": False,
                                                                  "checks": [{"kind": "contains", "value": "echo"}]}})
        self.assertEqual(code, 200, t)
        code, _, s = self.req(base + "/api/lab/suites", {"values": {"name": "Suite", "tests": [t["item"]["id"]],
                                                                   "variants": [{"profile": "chat"}, {"profile": "tuned"}]}})
        self.assertEqual(code, 200, s)
        code, _, bad = self.req(base + "/api/lab/suites", {"values": {"name": "X", "tests": ["nope"],
                                                                     "variants": [{"profile": "chat"}]}})
        self.assertEqual(code, 400)
        code, _, r = self.req(base + "/api/lab/runs", {"suite": s["item"]["id"]})
        self.assertEqual(code, 202, r)
        rid = r["run"]["id"]
        for _ in range(200):
            _, _, run = self.req(f"{base}/api/lab/runs/{rid}")
            if run.get("finished"):
                break
            time.sleep(0.1)
        self.assertEqual(run["state"], "done", run)
        self.assertEqual(run["done"], 2)
        self.assertTrue(all(c["passed"] for c in run["cells"].values()), run["cells"])
        self.assertEqual(run["restored"], "chat")
        _, _, st = self.req(base + "/api/status")
        self.assertEqual(st["lab"]["state"], "done")
        _, _, overview = self.req(base + "/api/lab")
        self.assertEqual(overview["runs"][0]["id"], rid)
        self.assertIn("chat", overview["profiles"])
        code, _, cell = self.req(f"{base}/api/lab/runs/{rid}/cell?key=0/hi/1&events=1")
        self.assertEqual(code, 200)
        self.assertTrue(cell["events"])
        code, _, rate = self.req(f"{base}/api/lab/runs/{rid}/rate", {"key": "0/hi/1", "score": 8, "thumbs": "up"})
        self.assertEqual(code, 200, rate)
        code, _, _ = self.req(f"{base}/api/lab/runs/{rid}/stop", {})
        self.assertEqual(code, 409, "a finished run can't be stopped")
        # presets and datasets
        code, _, v = self.req(base + "/api/lab/preset", {"profile": "chat", "values": {"context": ["be brief"]}})
        self.assertEqual((code, v["version"]["v"]), (200, 1))
        code, _, _ = self.req(base + "/api/lab/preset", {"profile": "nope", "values": {}})
        self.assertEqual(code, 400)
        _, _, doc = self.req(base + "/api/lab/preset?profile=chat")
        self.assertEqual(len(doc["versions"]), 1)
        self.req(base + "/api/lab/preset", {"profile": "chat", "values": {
            "pre_messages": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}],
            "context": [{"title": "On", "text": "be brief"}, {"title": "Off", "text": "secret draft", "on": False}]}})
        code, _, act = self.req(base + "/api/lab/preset/active?profile=chat")
        self.assertEqual(code, 200)
        self.assertEqual((act["v"], len(act["pre_messages"]), [c["title"] for c in act["context"]]), (2, 2, ["On"]),
                         "chats get the newest version, without blocks that are switched off")
        self.assertEqual(self.req(base + "/api/lab/preset/active?profile=nobody")[2]["v"], 0)
        self.assertEqual(self.req(base + "/api/lab/preset/active?profile=..%2Fx")[0], 400)
        row = {"messages": [{"role": "user", "content": "hello"}, {"role": "assistant", "content": cell["result"]["answer"]}],
               "rating": 8, "source": f"{rid} 0/hi/1"}
        code, _, _ = self.req(base + "/api/lab/datasets", {"name": "good answers", "rows": [row]})
        self.assertEqual(code, 200)
        code, hdrs, text = self.req(base + "/api/lab/datasets/good%20answers/export?kind=sft", raw=True)
        self.assertEqual(code, 200)
        self.assertIn("attachment", hdrs["Content-Disposition"])
        self.assertEqual(json.loads(text.decode().splitlines()[0])["messages"][0]["content"], "hello")
        acts = [e for e in self.gw.activity.read(None, limit=100) if e.get("kind") == "lab"]
        self.assertTrue(any(e["action"] == "runs" for e in acts), acts)
