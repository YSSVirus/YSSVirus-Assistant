"""v65: a model that runs badly on a PC. Slow and stopped are told apart, the advice fits the machine, "Fit this PC"
really ends up with something that fits, a stopped engine is loaded again under the answer, and the report is clean.

Seen on the owner's slower PC (4 GB card): 64k of chat memory spilled over, 12 tokens/s of reading, stalled for hours.
Everything is fake here: the card, the clock, the process and the engine.
"""
from __future__ import annotations

import json
import types
import unittest
from unittest import mock

import test_resources as TR
from common import Env, aictl
from test_settle import Engine as SilentEngine, Settle

import pace
import resources as R

MODELS = {n: {} for n in pace.LADDER}
CARD4 = {"total": 4096, "free": 30}
FAST = {"read": 100, "write": 12}


def line(**d):
    return b"data: " + json.dumps({"choices": [{}], **d}).encode() + b"\n\n"


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


class Speeds(unittest.TestCase):
    def test_one_slow_first_read_is_no_reason_but_two_are(self):
        p = pace.Pace()
        slow = line(timings={"prompt_n": 900, "prompt_per_second": 12.0, "predicted_n": 100, "predicted_per_second": 9.0})
        p.heard(slow, end=True)
        self.assertEqual(p.speeds(), {"read": None, "write": 9.0})
        p.heard(slow, end=True)
        self.assertEqual(p.speeds()["read"], 12.0)
        p.heard(line(timings={"prompt_n": 20, "prompt_per_second": 1.0, "predicted_n": 3, "predicted_per_second": 1.0}), end=True)
        self.assertEqual(p.speeds(), {"read": 12.0, "write": 9.0}, "a few tokens say nothing")
        p.loaded("another model")
        self.assertEqual(p.speeds(), {"read": None, "write": None})

    def test_a_read_that_takes_hours_is_seen_while_it_goes_on(self):
        c = Clock()
        p = pace.Pace(c)
        p.heard(line(prompt_progress={"total": 34000, "cache": 0, "processed": 600, "time_ms": 50_000}))
        self.assertIsNone(p.speeds()["read"])
        c.t += 100
        p.heard(line(prompt_progress={"total": 34000, "cache": 0, "processed": 1800, "time_ms": 150_000}))
        self.assertEqual((p.speeds()["read"], p.live["left"]), (12.0, 32200))
        p.heard(b"data: {broken\n\n", end=True)


class SlowOrStopped(unittest.TestCase):
    def guard(self, work):
        c = Clock()
        g = pace.Guard(c, lambda pid: work(c.t))
        return c, g, g.add()

    def run_for(self, c, g, seconds):
        for _ in range(int(seconds / 15)):
            c.t += 15
            if why := g.look(1):
                return why, c.t - 1000
        return "", c.t - 1000

    def test_slow_is_left_alone(self):
        for work in (lambda t: (t, 0), lambda t: (5.0, int(t * 30))):  # it computes, or it reads the model from the disk
            c, g, _ = self.guard(work)
            self.assertEqual(self.run_for(c, g, 3000)[0], "")

    def test_an_engine_that_does_nothing_is_found(self):
        c, g, _ = self.guard(lambda t: (5.0, 100))
        why, after = self.run_for(c, g, 1200)
        self.assertEqual(why, "stopped")
        self.assertLess(after, 600)

    def test_news_from_one_answer_counts_for_all_and_nobody_waiting_is_fine(self):
        c, g, w = self.guard(lambda t: (5.0, 100))
        for _ in range(100):
            c.t += 15
            w.last = c.t
            self.assertEqual(g.look(1), "")
        g.drop(w)
        self.assertEqual(self.run_for(c, g, 5000)[0], "")

    def test_a_process_that_cant_be_read_only_counts_after_an_hour(self):
        c, g, _ = self.guard(lambda t: None)
        self.assertEqual(self.run_for(c, g, 3500)[0], "")
        self.assertEqual(self.run_for(c, g, 300)[0], "quiet")

    def test_this_very_process_can_be_read(self):
        import os
        a = pace.process_work(os.getpid())
        sum(i * i for i in range(3_000_000))
        b = pace.process_work(os.getpid())
        self.assertGreater(b[0], a[0])
        self.assertIsNone(pace.process_work(4_000_000_000 // 1000 * 4 + 1))


class Advice(unittest.TestCase):
    def advise(self, **kw):
        return pace.advise(**{"model": "qwen4-35b", "need": 24.7, "models": MODELS, "ram_gb": 55, "gpu": {"total": 6144, "free": 250},
                              "resources_name": "as-now", "speeds": FAST, **kw})

    def test_the_owners_two_pcs(self):
        self.assertIsNone(self.advise(ram_gb=42.9))
        self.assertIsNone(self.advise(ram_gb=42.9, model="qwen4-35b-q6", need=29.2))
        a = self.advise(gpu=CARD4)
        self.assertEqual((a["kind"], a["do"]), ("spilled", "fit"))
        self.assertIsNone(self.advise(gpu=CARD4, resources_name="fit"), "already fitted, and fast enough")

    def test_too_little_memory_and_too_slow(self):
        a = self.advise(ram_gb=17.1, gpu=None)
        self.assertEqual((a["kind"], a["model"]), ("too_big", "qwen35-4b"))
        self.assertEqual(self.advise(ram_gb=25.7, gpu=None)["model"], "gpt-oss-20b")
        self.assertEqual(self.advise(ram_gb=6, gpu=None)["do"], "other")
        slow = {"read": 12, "write": 2}
        self.assertEqual(self.advise(speeds=slow)["do"], "fit")
        self.assertIsNone(self.advise(speeds=slow, slow_ok=True), "chat memory in RAM was chosen: slow is expected")
        self.assertEqual(self.advise(gpu=CARD4, speeds=slow, slow_ok=True)["kind"], "spilled", "but spilling isn't")
        self.assertEqual(self.advise(speeds=slow, resources_name="fit")["model"], "gpt-oss-20b")
        self.assertEqual(self.advise(speeds=slow, gpu=None, model="qwen35-4b", need=2.7)["do"], "other")

    def test_the_log_shows_each_trouble_once(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "engine.log"
            log.write_text("0.01.2 E CUDA error: out of memory\n" + "".join(f"0.02.{i} E failed to open x\n0.03.{i} W common_fit_params: failed to fit\n"
                                                                          for i in range(50)), encoding="utf-8")
            self.assertEqual(pace.log_trouble(log), ["E CUDA error: out of memory", "E failed to open x (50 times)"])

    def test_the_report_names_nobody(self):
        t = pace.report([("Path", r"C:\Users\Somebody\x and C:/Users/Somebody/y"), ("Empty", None)],
                        ["error at 192.168.1.20 in /home/somebody/z", "127.0.0.1 failed"])
        self.assertNotIn("omebody", t)
        self.assertNotIn("192.168", t)
        self.assertIn("127.0.0.1", t)
        self.assertNotIn("Empty", t)


class FitThisPc(TR.Engine):
    def use_fit(self, url):
        self.res(url, do="use", name="fit")
        return self.settled(url)

    def card_that_holds(self, limit):
        """The card is full with more chat memory than `limit`, or (limit < 0) whatever is on it."""
        def smi():
            eng = aictl.read_state().get("engine")
            r = R.report({"engine": {**eng, "fit": None}}) if eng else None
            full = bool(r and r["gpu"] and (limit < 0 or (r["context"] or 0) > limit))
            free = 20 if full else 1000
            return f"4096, {4096 - free}, {free}, 5\n"
        self.enterContext(mock.patch.object(R, "smi", smi))
        self.enterContext(mock.patch.object(R, "guess_base", lambda *a: 100 * TR.MB))

    def setUp(self):
        super().setUp()
        text = self.cfg_path.read_text(encoding="utf-8")
        import re
        self.cfg_path.write_text(re.sub(r"(\[models\.big\][^\[]*?)context = \d+", r"\1context = 65536", text), encoding="utf-8")
        self.cfg = aictl.load_config(self.cfg_path)
        self.assertEqual(self.cfg["models"]["big"]["context"], 65536)

    def test_less_chat_memory_until_it_fits_and_straight_there_next_time(self):
        url = self.inproc_gateway()
        self.start_engine("chat")
        self.card_that_holds(16384)
        v = self.use_fit(url)
        self.assertEqual((v["active"], v["error"], v["engine"]["context"]), ("fit", None, 16384))
        self.assertIn("16k instead of 64k", v["engine"]["note"])
        starts, real = [], aictl.start_engine
        aictl.stop_engine(self.cfg)
        with mock.patch.object(aictl, "start_engine", lambda *a: starts.append(1) or real(*a)):
            aictl.ensure_engine(aictl.load_config(self.cfg_path), "chat", quiet=True)
            aictl.ensure_engine(aictl.load_config(self.cfg_path), "chat", quiet=True)
        self.assertEqual((len(starts), R.report(aictl.read_state())["context"]), (1, 16384), "loaded once, and not again")

    def test_a_card_that_is_far_too_small_isnt_used(self):
        url = self.inproc_gateway()
        self.start_engine("chat")
        self.card_that_holds(-1)
        v = self.use_fit(url)
        self.assertEqual((v["error"], v["engine"]["gpu"], v["engine"]["context"]), (None, False, 32768))

    def test_a_card_with_room_keeps_everything(self):
        url = self.inproc_gateway()
        self.start_engine("chat")
        self.card_that_holds(10**9)
        self.assertEqual(self.use_fit(url)["engine"]["context"], 65536)


class Button(Env):
    def test_a_lighter_model_for_every_ai_that_used_the_heavy_one(self):
        before = self.cfg["profiles"]["chat"]["model"]
        other = next(m for m in self.cfg["models"] if m != before)
        cfg = aictl.fit_by_default(aictl.repoint(self.cfg, before, other))
        self.assertEqual({p["model"] for p in cfg["profiles"].values() if not p.get("loras")}, {other})
        self.assertEqual((cfg["resources"]["active"], cfg["models"][other]["context"]), ("fit", pace.MIN_CONTEXT))
        self.assertIn(before, cfg["models"], "nothing is removed")

    def test_somebodys_own_choice_stays(self):
        import config_edit
        config_edit.save_resources(self.cfg_path, self.tmp / "data", {"active": "full"})
        self.assertEqual(aictl.fit_by_default(aictl.load_config(self.cfg_path))["resources"]["active"], "full")

    def test_status_and_report_work_with_an_engine(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        st = self.req(url + "/api/status")[2]
        self.assertIn("advice", st)
        code, _, out = self.req(url + "/api/server", {"action": "report"})
        self.assertEqual(code, 200)
        for word in ("Engine: ready", "Memory:", "Processor:", "Answers going on: none"):
            self.assertIn(word, out["text"])
        self.assertEqual(self.req(url + "/api/server", {"action": "adapt", "model": "nope"})[0], 400)


class LoadedAgain(Settle):
    """The engine stops in the middle: the page hears that it is loaded again, never a silent end."""
    test_after_a_stop_the_next_request_waits_for_the_engine_to_let_go = None
    test_a_stop_cancels_in_the_engine_even_while_it_sends_nothing = None

    def cut_with(self, restarts):
        c, read = self.open("first", chunks=400)
        self.arrival("first")
        self.gw.guard.restarts = [self.gw.guard.now()] * restarts
        did = []
        with mock.patch.object(self.gw.guard, "look", lambda pid: "stopped"), \
                mock.patch.object(aictl, "read_state", lambda: {"engine": {"pid": 1, "model": "big"}, "profile": "chat"}), \
                mock.patch.object(self.gw, "unload", lambda why: did.append(why) or self.engine_gone() or (200, {})), \
                mock.patch.object(self.gw, "start_switch", lambda p: did.append(p) or (202, {})):
            self.gw.guard_look()
        out = read()
        c.close()
        return did, out

    def setUp(self):
        super().setUp()
        self.socks, real = [], self.engine.srv.process_request
        self.engine.srv.process_request = lambda sock, addr: self.socks.append(sock) or real(sock, addr)

    def engine_gone(self):
        import socket
        for s in self.socks:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # a request that had ended already

    def test_loaded_again(self):
        did, out = self.cut_with(0)
        self.assertEqual(did, ["restart", "chat"])
        self.assertIn(b"engine_restarted", out)
        self.assertNotIn(b"[DONE]", out)

    def test_not_for_ever(self):
        did, out = self.cut_with(pace.MAX_RESTARTS)
        self.assertEqual(did, ["hung"])
        self.assertIn(b"engine_gave_up", out)


# only this file's own cases, not the ones of the classes they build on
for _c in (FitThisPc,):
    for _n in [n for n in dir(TR.Engine) if n.startswith("test_")]:
        setattr(_c, _n, None)
del Settle, SilentEngine, types

if __name__ == "__main__":
    unittest.main()
