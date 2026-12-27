"""v62: how much of the PC the model may use (resources.py, resourcectl.py, engine_plan in aictl.py).

Everything here is fake: nvidia-smi's answer, the graphics card, the clock, the engine (stand-in) and the model file (a
few made-up layers in real GGUF form). It proves the arithmetic and the plumbing, nothing about speed.
"""
from __future__ import annotations

import ctypes
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import types
import unittest
from pathlib import Path
from unittest import mock

import common
from common import Env

import config_edit  # noqa: E402
import resourcectl  # noqa: E402
import resources as R  # noqa: E402

aictl = common.aictl
MB = R.MB


def gguf(path: Path, tensors: dict, meta: dict, alignment: int = 32) -> None:
    """A GGUF file with these tensor sizes (the data itself is a hole in the file)."""
    s = lambda t: struct.pack("<Q", len(t)) + t.encode()
    out = b"GGUF" + struct.pack("<IQQ", 3, len(tensors), len(meta))
    for k, v in meta.items():
        out += s(k)
        if isinstance(v, str):
            out += struct.pack("<I", 8) + s(v)
        elif isinstance(v, list) and v and isinstance(v[0], str):
            out += struct.pack("<IIQ", 9, 8, len(v)) + b"".join(map(s, v))
        elif isinstance(v, list):
            out += struct.pack("<IIQ", 9, 7, len(v)) + bytes(v)
        else:
            out += struct.pack("<II", 4, v)
    off = 0
    for n, size in tensors.items():
        out += s(n) + struct.pack("<IQIQ", 1, size, 0, off)
        off += (size + alignment - 1) // alignment * alignment
    start = (len(out) + alignment - 1) // alignment * alignment
    with open(path, "wb") as f:
        f.write(out.ljust(start, b"\0"))
        f.truncate(start + off)


META = {"general.architecture": "moe", "moe.block_count": 4, "moe.attention.head_count": 8, "moe.attention.head_count_kv": 2,
        "moe.attention.key_length": 64, "moe.attention.recurrent_layers": [True, False, True, False],
        "tokenizer.ggml.tokens": ["a", "bb", "ccc"]}
# 4 layers with 1, 2, 3 and 4 KB of experts
MOE = {"token_embd.weight": 64, "output.weight": 320, **{f"blk.{i}.attn_q.weight": 96 for i in range(4)},
       **{f"blk.{i}.ffn_{x}_exps.weight": 512 * (i + 1) for i in range(4) for x in ("up", "down")}}


class ModelFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_expert_layers_and_the_rest(self):
        gguf(self.dir / "m.gguf", MOE, META)
        sh = R.shape(self.dir / "m.gguf")
        self.assertTrue(sh["moe"])
        self.assertEqual(sh["layers"], [1024, 2048, 3072, 4096])
        self.assertEqual(sh["rest"]["output.weight"], 320)
        self.assertEqual(sh["kv"], 2 * 2 * 64 * 2 * 2, "two of the four layers keep chat memory")

    def test_split_files_count_together(self):
        names = list(MOE)
        gguf(self.dir / "m-00001-of-00002.gguf", {n: MOE[n] for n in names[:7]}, META)
        gguf(self.dir / "m-00002-of-00002.gguf", {n: MOE[n] for n in names[7:]}, {})
        self.assertEqual(R.shape(self.dir / "m-00001-of-00002.gguf")["layers"], [1024, 2048, 3072, 4096])

    def test_a_dense_model_moves_whole_layers(self):
        gguf(self.dir / "d.gguf", {n: b for n, b in MOE.items() if "exps" not in n}, META)
        sh = R.shape(self.dir / "d.gguf")
        self.assertEqual((sh["moe"], sh["layers"]), (False, [96] * 4))

    def test_not_a_model_file(self):
        for data in (b"", b"GGUF", b"GGUF" + b"\xff" * 40, b"hello" * 100):
            (self.dir / "x.gguf").write_bytes(data)
            self.assertIsNone(R.shape(self.dir / "x.gguf"))
        self.assertIsNone(R.shape(self.dir / "missing.gguf"))


ARGS = ["-m", "m.gguf", "-c", "65536", "-ngl", "99", "--alias", "x", "--cpu-moe", "-t", "4", "-ot",
        "per_layer_token_embd=CPU,ffn_.*_exps=CPU", "--ctx-size", "4096", "--n-cpu-moe", "7", "-t", "9"]
SHAPE = {"moe": True, "layers": [100 * MB] * 10, "rest": {}, "kv": 0, "file": "m:1"}


class Command(unittest.TestCase):
    def s(self, **kw):
        return {**R.DEFAULTS, **kw}

    def test_as_now_is_the_very_same_command(self):
        self.assertIs(R.merge(ARGS, None), ARGS)
        self.assertIs(R.request(ARGS, None, SHAPE), ARGS)

    def test_nothing_set_changes_nothing(self):
        self.assertEqual(R.merge(ARGS, self.s()), ARGS)

    def test_every_flag_is_there_once_also_when_extra_args_name_it(self):
        out = R.merge(ARGS, self.s(gpu="layers", layers=4, context=32768, threads=1), SHAPE)
        for flags, value in ((("-c", "--ctx-size"), "32768"), (("-ngl",), "99"), (("--n-cpu-moe", "-ncmoe"), "6"), (("-t",), "1")):
            self.assertEqual([out[i + 1] for i, a in enumerate(out) if a in flags], [value], flags)
        self.assertNotIn("--cpu-moe", out)
        self.assertEqual(out[out.index("-ot") + 1], "per_layer_token_embd=CPU", "the expert part would undo the choice")
        self.assertEqual(out[:2], ["-m", "m.gguf"])

    def test_only_what_is_set_is_replaced(self):
        out = R.merge(ARGS, self.s(threads=1))
        self.assertIn("--cpu-moe", out)
        self.assertEqual([a for a in out if a == "-ngl"], ["-ngl"])

    def test_no_gpu_all_layers_and_dense(self):
        self.assertEqual(R.merge(["-ngl", "99", "--cpu-moe"], self.s(gpu="none")), ["-ngl", "0"])
        self.assertEqual(R.merge(["-ngl", "99", "--cpu-moe"], self.s(gpu="layers", layers=50), SHAPE), ["-ngl", "99"])
        dense = {**SHAPE, "moe": False}
        self.assertEqual(R.merge(["-ngl", "99"], self.s(gpu="layers", layers=3), dense), ["-ngl", "3"])
        with self.assertRaises(R.ResourceError):
            R.merge(["-ngl", "99"], self.s(gpu="layers", layers=3), None)
        with self.assertRaises(R.ResourceError):
            R.merge(["-ngl", "99"], self.s(gpu="layers", layers=3), SHAPE, has=lambda f: False)

    def test_never_more_threads_than_cores(self):
        with mock.patch.object(R, "cpu_count", return_value=8):
            self.assertEqual(R.threads_for(self.s(cores=2), ["-t", "4"]), 2)
            self.assertEqual(R.threads_for(self.s(cores=6), ["-t", "4"]), 0, "4 threads fit on 6: the command stays")
            self.assertEqual(R.threads_for(self.s(cores=2), []), 2, "the engine's own default is one per real core")
            self.assertEqual(R.threads_for(self.s(cores=2, threads=6), []), 2)

    def test_a_fill_is_compared_by_its_wish(self):
        a = R.request(ARGS, self.s(gpu="fill", free_gb=1.0), SHAPE)
        self.assertEqual(a[-2:], ["fill", "1024"])
        self.assertNotEqual(a, R.request(ARGS, self.s(gpu="fill", free_gb=0.5), SHAPE))
        self.assertEqual(R.request(ARGS, self.s(gpu="fill"), None), ARGS, "a file that can't be read: as the model is set up")


class Card:
    """A graphics card: `need` MB besides the layers, `other` MB used by the desktop. Too much spills silently."""

    def __init__(self, need, other=500, total=6000, refuse=()):
        self.need, self.other, self.total, self.refuse = need, other, total, refuse
        self.on, self.loads = None, []

    def load(self, args):
        self.on = 10 - int(R.value_of(args, ("--n-cpu-moe",)) or 0)
        self.loads.append(self.on)
        if self.on in self.refuse:
            raise RuntimeError("out of memory")

    def stop(self):
        self.on = None

    def free(self):
        used = 0 if self.on is None else self.need + 100 * self.on
        return max(20, self.total - self.other - used)


class Fill(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.memo = Path(self.tmp.name) / "fit.json"
        self.said = []

    def fill(self, card, free_gb=1000 / 1024, shape=SHAPE, args=("-c", "65536", "-ngl", "99", "--cpu-moe")):
        s = {**R.DEFAULTS, "gpu": "fill", "free_gb": free_gb}
        return R.fill(list(args), s, shape, load=card.load, stop=card.stop, free_mb=card.free, memo=self.memo,
                      say=self.said.append, sleep=lambda x: None)

    def test_first_guess_too_high_steps_down_until_enough_is_free(self):
        card = Card(need=4000)   # the guess is 700: it starts with all ten
        fit = self.fill(card)
        self.assertEqual((fit["on_gpu"], card.on), (5, 5))
        self.assertGreaterEqual(card.free(), 1000)
        self.assertEqual(card.loads[0], 10)
        self.assertNotIn("short", fit)
        self.assertIn("finding what fits", self.said[0])

    def test_first_guess_too_low_goes_up(self):
        card = Card(need=100, total=2300)
        fit = self.fill(card)
        self.assertEqual(card.loads, [1, 6], "7 would fit to the last MB; a little room is kept")
        self.assertEqual((fit["on_gpu"], fit["free_mb"]), (6, 1100))

    def test_the_second_time_it_knows(self):
        self.fill(Card(need=4000))
        card = Card(need=4000)
        self.assertEqual((self.fill(card)["on_gpu"], card.loads), (5, [5]))
        card = Card(need=4000, other=700)  # another program uses more now: fewer, at the first try
        self.assertEqual((self.fill(card)["on_gpu"], card.loads), (3, [3]))
        card = Card(need=2000)             # another chat memory needs its own measurement
        self.fill(card, args=("-c", "8192", "-ngl", "99"))
        self.assertGreater(len(json.loads(self.memo.read_text())), 1)

    def test_a_load_that_fails_counts_as_too_many(self):
        card = Card(need=100, refuse=(8, 9, 10))
        fit = self.fill(card)
        self.assertEqual((fit["on_gpu"], card.on), (7, 7))

    def test_not_even_without_layers_says_so_and_offers_a_smaller_chat_memory(self):
        shape = {**SHAPE, "kv": MB // 64}   # 64k = 1024 MB
        fit = self.fill(Card(need=5000), shape=shape)
        self.assertEqual((fit["on_gpu"], fit["short"], fit["free_mb"]), (0, 500, 500))
        self.assertEqual(fit["suggest_context"], 28672)
        self.assertIsNone(self.fill(Card(need=5400), shape=shape)["suggest_context"], "no chat memory is small enough")

    def test_it_always_ends_and_ends_loaded(self):
        for need in range(0, 6000, 250):
            for refuse in ((), (3, 4), (1, 2, 3, 4, 5, 6, 7, 8, 9, 10)):
                self.memo.unlink(missing_ok=True)
                card = Card(need=need, refuse=refuse)
                fit = self.fill(card)
                self.assertEqual(card.on, fit["on_gpu"])
                self.assertLessEqual(len(card.loads), R.MAX_LOADS + 1)
                self.assertTrue(card.free() >= 1000 or fit["on_gpu"] == 0, (need, refuse, card.loads))

    def test_a_model_that_never_loads_raises(self):
        with self.assertRaisesRegex(RuntimeError, "out of memory"):
            self.fill(Card(need=100, refuse=range(11)))

    def test_a_count_that_worked_once_and_then_fails_doesnt_go_on_for_ever(self):
        def run(ok):
            """ok(n, how many loads so far) -> does this load work?"""
            card = Card(need=100, total=2300)  # first guess 1, then 6
            real = card.load

            def load(args):
                if len(card.loads) > 30:
                    raise R.GaveUp("it goes on for ever")
                real(args)
                if not ok(card.on, len(card.loads)):
                    card.stop()
                    raise RuntimeError("out of memory")
            card.load = load
            return card, lambda: self.fill(card)
        card, go = run(lambda n, k: k == 1 or n == 0)  # one layer worked, later nothing but none does
        self.assertEqual((go()["on_gpu"], card.on), (0, 0))
        self.assertEqual(card.loads, [1, 6, 5, 4, 3, 2, 1, 0])
        self.memo.unlink()
        card, go = run(lambda n, k: k == 1)            # later not even that: raised, so the old settings come back
        with self.assertRaisesRegex(RuntimeError, "out of memory"):
            go()
        self.assertLessEqual(len(card.loads), R.LAST_LOAD)

    def test_the_card_not_answering_after_a_good_load_keeps_the_load(self):
        card = Card(need=100)
        free, card.free = card.free, lambda: free() if card.on is None else None
        fit = self.fill(card)
        self.assertEqual((len(card.loads), card.on, fit["on_gpu"], fit["free_mb"]), (1, fit["on_gpu"], card.loads[0], None))
        self.assertIn("not checked", fit["note"])

    def test_stopping_it_isnt_a_reason_to_try_again(self):
        card = Card(need=100)

        def load(args):
            card.loads.append(1)
            raise R.GaveUp("stopped")
        card.load = load
        with self.assertRaises(R.GaveUp):
            self.fill(card)
        self.assertEqual(len(card.loads), 1)

    def test_no_answer_from_the_card(self):
        card = Card(need=1)
        card.free = lambda: None
        with self.assertRaises(R.ResourceError):
            self.fill(card)


class Values(unittest.TestCase):
    def test_refused(self):
        for k, v in (("gpu", "max"), ("priority", "realtime"), ("layers", -1), ("layers", 1.5), ("layers", True), ("free_gb", 7),
                     ("free_gb", "1"), ("context", 100), ("context", -1), ("threads", 9999), ("cores", -1), ("idle", -2),
                     ("idle", 2000), ("idle", None), ("nope", 1), ("free_gb", float("nan"))):
            with self.assertRaises(R.ResourceError, msg=(k, v)):
                R.clean_value(k, v)
        for k, v in R.DEFAULTS.items():
            self.assertEqual(R.clean_value(k, v), v)

    def test_a_value_broken_by_hand_counts_as_not_set(self):
        s = R.settings({"light": {"free_gb": "lots", "priority": "high"}}, "light")
        self.assertEqual((s["free_gb"], s["priority"]), (2.5, "high"))
        self.assertEqual(R.active({"active": "gone"}), "as-now")
        self.assertEqual(R.auto_settings({"away": "gone", "away_minutes": 0})["away_minutes"], 10)

    def test_ready_made(self):
        with mock.patch.object(R, "cpu_count", return_value=8):
            self.assertEqual([(R.builtin(n)["free_gb"], R.builtin(n)["cores"], R.builtin(n)["priority"]) for n in ("full", "balanced", "light")],
                             [(0.3, 0, "normal"), (1.0, 6, "below"), (2.5, 4, "low")])

    def test_large_context_in_normal_memory(self):
        s, sh = R.builtin("huge"), {"moe": True, "layers": [100] * 4, "rest": {}, "kv": 10, "trained": 0, "file": "m"}
        self.assertEqual((s["context"], s["memory"]), (R.HUGE, "ram"))
        out = R.merge(["-c", "4096", "-kvo", "-ngl", "99"], s, sh, 2)
        self.assertEqual((R.value_of(out, R.CTX_FLAGS), out.count("--no-kv-offload"), "-kvo" in out), (str(R.HUGE), 1, False))
        self.assertEqual(R.value_of(R.merge(["-c", "4096"], s, {**sh, "trained": 32768}, 2), R.CTX_FLAGS), "32768", "not more than it was made for")
        self.assertIn("32768", R.request(["-c", "4096"], s, {**sh, "trained": 32768}))
        with self.assertRaisesRegex(R.ResourceError, "update it"):
            R.merge(["-c", "4096"], s, sh, 2, has=lambda f: f != "--no-kv-offload")
        self.assertEqual(R.guess_base(sh, out, R.LARGE), R.FIRST_GUESS_MB * R.MB, "takes no graphics memory")
        self.assertGreater(R.guess_base(sh, ["-c", "1"], R.LARGE), R.guess_base(sh, out, R.LARGE))
        dense = {**sh, "moe": False}
        self.assertEqual(R._moved(dense, 1000, R._kv(dense, out)), dense["layers"])
        small = R.merge(["-c", "4096", "-ctk", "f16"], R.builtin("large"), sh, 2)
        self.assertEqual((small.count("q8_0"), "-ctk" in small, R.report({"engine": {"args": small}})["memory"]), (2, False, "small"))
        self.assertLess(R.guess_base({**sh, "kv": 22528}, small, R.LARGE), R.guess_base({**sh, "kv": 22528}, ["-c", "1"], R.LARGE) * 0.65)
        self.assertNotIn("--no-kv-offload", R.merge(["-c", "4096"], R.builtin("full"), sh, 2))
        self.assertEqual(R.merge(["-c", "4096"], {k: v for k, v in R.builtin("full").items() if k != "memory"}, sh, 2),
                         R.merge(["-c", "4096"], R.builtin("full"), sh, 2), "a Lab run frozen before this setting existed")
        self.assertEqual([R.report({"engine": {"args": a}})["memory"] for a in (out, ["-c", "1"])], ["ram", "card"])

    def test_changes(self):
        sec, name = R.changed({}, {"do": "new", "label": "My Game!", "values": {"gpu": "none", "idle": -1}, "use": True})
        self.assertEqual((name, sec), ("my-game", {"my-game": {"label": "My Game!", "gpu": "none"}, "active": "my-game"}))
        self.assertEqual(R.changed(sec, {"do": "new", "label": "Auto mode", "values": {}})[1], "auto-mode")
        self.assertEqual(R.changed(sec, {"do": "new", "label": "games", "values": {}})[1], "games-2", "not a key of [resources]")
        sec, _ = R.changed(sec, {"do": "save", "name": "light", "values": {"free_gb": 3, "cores": None}})
        self.assertEqual(sec["light"], {"free_gb": 3.0})
        sec, _ = R.changed(sec, {"do": "save", "name": "light", "values": {"free_gb": 2.5}})
        self.assertNotIn("light", sec, "back to the default: nothing to keep")
        sec, _ = R.changed(sec, {"do": "rename", "name": "my-game", "label": "Gaming"})
        self.assertEqual(R.label(sec, "my-game"), "Gaming")
        for bad in ({"do": "use", "name": "nope"}, {"do": "delete", "name": "my-game"}, {"do": "delete", "name": "full"},
                    {"do": "rename", "name": "my-game", "label": "full"}, {"do": "new", "label": " ", "values": {}},
                    {"do": "save", "name": "full", "values": {"label": "x"}}, {"do": "auto", "away": "nope"},
                    {"do": "auto", "games": "yes"}, {"do": "nope"}, {"do": "nope", "name": "full"}, {}):
            with self.assertRaises(R.ResourceError, msg=bad):
                R.changed(sec, bad)
        sec, _ = R.changed(sec, {"do": "auto", "away": "my-game"})
        sec, _ = R.changed(sec, {"do": "use", "name": "as-now"})
        with self.assertRaisesRegex(R.ResourceError, "Auto uses"):
            R.changed(sec, {"do": "delete", "name": "my-game"})

    def test_auto_pick(self):
        self.assertEqual(R.auto_pick({}, 599, False)[0], "light")
        self.assertEqual(R.auto_pick({}, 600, False)[0], "full")
        self.assertEqual(R.auto_pick({}, 9999, True)[0], "light", "a game with a controller sends no key presses")
        self.assertEqual(R.auto_pick({"games": False}, 9999, True)[0], "full")
        self.assertEqual(R.auto_pick({}, None, False)[0], "light")

    def test_which_cores(self):
        self.assertEqual(R.core_mask(0, 8), 0xFF)
        self.assertEqual(R.core_mask(4, 8), 0b10101010)
        self.assertEqual(R.core_mask(6, 8), 0b11111010)
        self.assertEqual(bin(R.core_mask(7, 8)).count("1"), 7)

    def test_reading_nvidia_smi(self):
        with mock.patch.object(R, "smi", return_value="6144, 5780, 250, 12\n"):
            self.assertEqual(R.gpu(), {"total": 6144, "used": 5780, "free": 250, "load": 12})
        for bad in ("", None, "[N/A], x"):
            with mock.patch.object(R, "smi", return_value=bad):
                self.assertIsNone(R.gpu())

    @unittest.skipUnless(R.IS_WIN, "Windows calls")
    def test_priority_and_cores_of_a_real_process(self):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            k = ctypes.WinDLL("kernel32")
            k.OpenProcess.restype = ctypes.c_void_p
            own = ctypes.c_void_p(k.OpenProcess(0x0600, False, p.pid))
            half = R.core_mask(max(1, R.cpu_count() - 1))
            self.assertTrue(k.SetPriorityClass(own, 0x4000) and k.SetProcessAffinityMask(own, ctypes.c_size_t(half)))
            k.CloseHandle(own)
            eng = {"runtime": "native", "pid": p.pid, "process": R.process_info(p.pid)}  # started below normal
            self.assertEqual(R.soften(eng, None), {}, "As now touches nothing")
            eng.update(R.soften(eng, {**R.DEFAULTS, "priority": "low", "cores": 1}))
            h = ctypes.c_void_p(k.OpenProcess(0x0400, False, p.pid))
            mask, system = ctypes.c_size_t(), ctypes.c_size_t()

            def now():
                k.GetProcessAffinityMask(h, ctypes.byref(mask), ctypes.byref(system))
                return k.GetPriorityClass(h), mask.value
            self.assertEqual(now(), (0x40, R.core_mask(1)))
            # something else changed it since: "again" sets it once more, without it nothing is done twice
            self.assertTrue(R.put_back(p.pid, eng["process"]) is None and now() == (0x4000, half))
            self.assertEqual((R.soften(eng, {**R.DEFAULTS, "priority": "low", "cores": 1}), now()), ({}, (0x4000, half)))
            R.soften(eng, {**R.DEFAULTS, "priority": "low", "cores": 1}, again=True)
            self.assertEqual(now(), (0x40, R.core_mask(1)))
            # the number belongs to another program, or to the same one started at another time, or nobody knows
            for who in ({**eng["process"], "path": "C:\\other.exe"}, {**eng["process"], "born": 1}, None, {}):
                for s in (None, {**R.DEFAULTS, "priority": "high"}):
                    out = R.soften({**eng, "process": who}, s)
                    self.assertIn("left alone", out["soft_error"])
                    self.assertNotIn("soft", out)
                    self.assertEqual(now(), (0x40, R.core_mask(1)), who)
            eng.update(R.soften(eng, None))
            self.assertEqual(now(), (0x4000, half), "back to As now: what it was started with, not Normal and all")
            k.CloseHandle(h)
        finally:
            p.kill()
            p.wait()
        self.assertEqual(R.soften(eng, {**R.DEFAULTS, "priority": "low"}), {}, "not running: nothing to do")
        self.assertIn("directly", R.soften({"runtime": "docker"}, {**R.DEFAULTS, "priority": "low"})["soft_error"])
        self.assertTrue(R.cpu_times()[1] > 0 and R.input_idle() >= 0 and R.full_screen() in (True, False))


class Saved(unittest.TestCase):
    TEXT = '# mine\r\n[engine]\r\nthreads = 4  # keep\r\n\r\n[models.a]\r\nrepo = "x/y"\r\nquant = "q"\r\n'

    def test_only_resources_change_and_a_backup_is_made(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.toml"
            p.write_bytes(self.TEXT.encode())
            sec = {}
            for data in ({"do": "use", "name": "light"}, {"do": "new", "label": "Ä game", "values": {"gpu": "none"}},
                         {"do": "save", "name": "light", "values": {"free_gb": 3.5}}, {"do": "auto", "games": False}, {"do": "reset", "name": "light"}, {"do": "use", "name": "auto"}):
                sec, _ = R.changed(sec, data)
                config_edit.save_resources(p, Path(d), sec)
                self.assertEqual(tomllib.loads(p.read_text(encoding="utf-8"))["resources"], sec)
            text = p.read_bytes().decode()
            self.assertTrue(text.startswith(self.TEXT), "everything else is untouched, comments too")
            self.assertNotIn("\n", text.replace("\r\n", ""))
            self.assertEqual(len(list((Path(d) / "config-backups").glob("*.toml"))), 6)


class Engine(Env):
    """With the stand-in engine and a made-up graphics card that follows what the engine was started with."""

    def setUp(self):
        super().setUp()
        self.model = aictl.local_model_file(self.cfg, self.cfg["models"]["big"])
        gguf(self.model, MOE, META)
        self.card = types.SimpleNamespace(total=6000, other=500, need=3000, layer=300)
        for name, fn in (("smi", self.smi), ("input_idle", lambda: self.idle), ("full_screen", lambda: False)):
            p = mock.patch.object(R, name, fn)
            p.start()
            self.addCleanup(p.stop)
        settled = mock.patch.object(R, "_settled", lambda free, sleep: free())
        settled.start()
        self.addCleanup(settled.stop)
        # the made-up layers are 1-4 KB in the file but 300 MB each on the card: sizes as the card sees them
        shape = R.shape(self.model)
        shape["layers"] = [self.card.layer * MB] * 4
        self.idle = 0.0

    def smi(self):
        eng = aictl.read_state().get("engine")
        used = 0
        if eng:
            r = R.report({"engine": {**eng, "fit": None}})
            used = self.card.need + self.card.layer * (r["on_gpu"] or 0)
        free = max(20, self.card.total - self.card.other - used)
        return f"{self.card.total}, {self.card.total - free}, {free}, 5\n"

    def res(self, url, **data):
        return self.req(url + "/api/server", {"action": "resources", **data})

    def until(self, fn, what, seconds=20):
        t0 = time.time()
        while time.time() - t0 < seconds:
            if v := fn():
                return v
            time.sleep(0.05)
        self.fail(what)

    def settled(self, url):
        self.until(lambda: not self.gw.queue.items and not self.gw.switch_busy(), "never applied")
        return self.res(url)[2]

    def start_engine(self, prof="chat"):
        self.cfg = aictl.load_config(self.cfg_path)
        super().start_engine(prof)

    def eng(self):
        return aictl.read_state()["engine"]

    def test_as_now_gives_todays_command_to_the_letter(self):
        caps = aictl.engine_caps(self.cfg)
        self.assertNotIn("resources", self.cfg)
        for name, prof in self.cfg["profiles"].items():
            today = aictl.engine_args(self.cfg, prof, "native", caps)
            plan = aictl.engine_plan(self.cfg, prof)
            self.assertEqual((plan["args"], plan["request"]), (today, today), name)
            self.start_engine(name)
            self.assertEqual(self.eng()["args"], today)
        self.assertNotIn("soft", self.eng())
        # an engine started by the version before this one is recognised: an update doesn't reload it
        eng = {k: self.eng()[k] for k in ("runtime", "pid", "args", "model", "since")}
        aictl.update_state(engine=eng)
        self.start_engine(name)
        self.assertEqual(self.eng()["since"], eng["since"])

    def test_fill_loads_checks_and_is_not_repeated(self):
        url = self.inproc_gateway()
        self.start_engine("chat")
        code, _, out = self.res(url, do="use", name="balanced")
        self.assertEqual((code, out["waiting"]), (202, True))
        v = self.settled(url)
        self.assertIsNone(v["error"])
        # 5500 free, 1024 to keep, 3000 needed: 1476 left, so 4 layers of 300
        self.assertEqual((v["engine"]["on_gpu"], v["engine"]["layers"], v["name"]), (4, 4, "balanced"))
        self.assertGreaterEqual(v["engine"]["free_mb"], 1024)
        since = self.eng()["since"]
        self.card.other = 2000
        self.start_engine("chat")
        self.assertEqual(self.eng()["since"], since, "less memory free later is no reason to reload")
        self.res(url, do="use", name="light")
        self.assertEqual(self.settled(url)["engine"]["on_gpu"], 0)
        self.assertEqual(self.req(url + "/api/status")[2]["resources"]["label"], "Light")

    def test_fill_keeps_the_model_when_the_card_stops_answering(self):
        self.start_engine("chat")
        url = self.inproc_gateway()

        def settled(free, sleep):
            if aictl.read_state().get("engine"):
                raise R.ResourceError("nvidia-smi gave no answer")
            return free()
        with mock.patch.object(R, "_settled", settled):
            self.res(url, do="use", name="balanced")
            v = self.settled(url)
        self.assertIsNone(v["error"])
        self.assertEqual((v["active"], v["engine"]["free_mb"]), ("balanced", None))
        self.assertIn("not checked", v["engine"]["note"])
        cfg = aictl.load_config(self.cfg_path)
        self.assertEqual(self.eng()["request"], aictl.engine_plan(cfg, cfg["profiles"]["chat"])["request"])
        self.assertTrue(aictl.engine_same(cfg, "chat"), "the next message doesn't load it again")

    def test_priority_change_needs_no_reload_and_no_wait(self):
        url = self.inproc_gateway()
        self.start_engine("chat")
        since = self.eng()["since"]
        self.gw.queue.beat("bob|page:x", True)
        with mock.patch.object(R, "set_process") as sp, mock.patch.object(R, "put_back") as back:
            code, _, out = self.res(url, do="new", label="Quiet", values={"priority": "low", "idle": 7}, use=True)
            self.assertEqual((code, out["waiting"]), (200, False))
            sp.assert_called_once_with(self.eng()["pid"], "low", 0, self.eng()["process"])
            self.assertEqual(self.req(url + "/api/status")[2]["engine"]["idle_minutes"], 7)
            self.res(url, do="use", name="as-now")
            back.assert_called_once_with(self.eng()["pid"], self.eng()["process"])
        self.assertEqual(self.eng()["since"], since)
        self.assertEqual(self.req(url + "/api/status")[2]["engine"]["idle_minutes"], self.gw.idle_minutes)

    def test_priority_is_set_at_the_start_and_again_when_ready(self):
        url = self.inproc_gateway()
        self.res(url, do="new", label="Quiet", values={"priority": "below"}, use=True)
        ready, seen = [], []
        real = aictl.wait_healthy

        def healthy(*a, **kw):
            real(*a, **kw)
            ready.append(1)
        with mock.patch.object(aictl, "wait_healthy", healthy), \
                mock.patch.object(R, "set_process", lambda pid, *a: seen.append((pid, a[0], bool(ready)))):
            self.start_engine("chat")
        self.assertEqual(seen, [(self.eng()["pid"], "below", False), (self.eng()["pid"], "below", True)])
        self.assertEqual(self.eng()["process"]["path"].lower(), R.process_info(self.eng()["pid"])["path"].lower())

    def test_a_reload_waits_for_an_answer_and_can_be_cancelled(self):
        url = self.inproc_gateway()
        self.start_engine("chat")
        self.gw.queue.beat("bob|page:x", True)
        before = self.cfg_path.read_text()
        self.res(url, do="save", name="light", values={"context": 2048, "gpu": "model"})
        with mock.patch.object(R, "set_process") as sp, mock.patch.object(R, "put_back") as back:
            self.res(url, do="use", name="light")
            self.assertEqual(sp.call_args.args[1], "low", "priority needn't wait")
            time.sleep(0.5)
            v = self.res(url)[2]
            self.assertEqual((v["waiting"]["name"], v["waiting"]["state"], v["active"]), ("light", "waiting", "as-now"))
            self.assertIn("another page", v["waiting"]["why"])
            self.assertTrue(self.res(url, do="cancel")[2]["cancelled"])
            back.assert_called_once()
        self.assertNotIn("active", self.cfg_path.read_text())
        self.res(url, do="use", name="light")
        self.res(url, do="save", name="light", values={"context": 3072})  # changed again while it waits: both count
        self.gw.queue.beat("bob|page:x", False)
        v = self.settled(url)
        self.assertEqual((v["active"], v["engine"]["context"]), ("light", 3072))
        self.assertTrue(self.cfg_path.read_text().startswith(before.rstrip()))

    def test_settings_that_dont_load_go_back_and_say_why(self):
        url = self.inproc_gateway()
        self.start_engine("chat")
        args = self.eng()["args"]
        real = aictl.wait_healthy

        def fails(cfg, *a, **kw):
            if "2048" in self.eng()["args"]:
                raise aictl.AiError("out of memory")
            return real(cfg, *a, **kw)
        with mock.patch.object(aictl, "wait_healthy", fails):
            self.res(url, do="new", label="Small", values={"context": 2048}, use=True)
            v = self.settled(url)
        self.assertIn("out of memory", v["error"]["message"])
        self.assertIn("Back to As now", v["error"]["message"])
        self.assertEqual((v["active"], self.eng()["args"]), ("as-now", args))
        self.assertEqual(self.gw.engine_state(), "ready")
        self.res(url, do="use", name="as-now")
        self.assertIsNone(self.res(url)[2]["error"])

    def test_nothing_loaded_just_saves(self):
        url = self.inproc_gateway()
        self.assertEqual(self.res(url, do="use", name="full")[0], 200)
        self.assertIsNone(self.res(url)[2]["engine"])
        self.start_engine("chat")
        self.assertEqual(self.eng()["fit"]["on_gpu"], 4)

    def test_no_graphics_card_to_ask(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        with mock.patch.object(R, "smi", return_value=""):
            self.res(url, do="use", name="full")
            v = self.settled(url)
        self.assertIn("couldn't be worked out", v["engine"]["note"])
        self.assertEqual(self.eng()["args"], aictl.engine_args(self.cfg, self.cfg["profiles"]["chat"], "native", aictl.engine_caps(self.cfg)))

    def test_only_admins(self):
        url = self.inproc_gateway()
        with mock.patch.object(self.gw, "identify", return_value={"name": "eve", "role": "user", "via": "password"}):
            self.assertEqual(self.res(url, do="use", name="light")[0], 403)
            self.assertEqual(self.res(url)[0], 403)
        self.assertEqual(self.res(url, do="save", name="light", values={"cores": 9999})[0], 400)
        self.assertNotIn("[resources", self.cfg_path.read_text())

    def test_what_is_logged(self):
        url = self.inproc_gateway()
        self.res(url)
        self.res(url, do="use", name="light")
        seen = lambda: [e for e in self.gw.activity.read({"name": "owner", "role": "admin"}) if e.get("action") == "resources"]
        self.until(seen, "the change isn't logged")  # written just after the reply
        self.assertEqual(len(seen()), 1, "looking isn't logged")

    def seen(self, action):
        return [e for e in self.gw.activity.read({"name": "owner", "role": "admin"}) if e.get("action") == action]

    def test_a_change_while_a_model_loads_waits_for_it(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        go, real = threading.Event(), aictl.start_engine

        def slow(cfg, args):  # the old engine is gone, the next one not there yet
            go.wait(20)
            return real(cfg, args)
        with mock.patch.object(aictl, "start_engine", slow):
            self.gw.start_switch("tuned")
            self.until(lambda: not aictl.read_state().get("engine"), "never stopped")
            code, _, out = self.res(url, do="new", label="Small", values={"context": 2048}, use=True)
            self.assertEqual((code, out["waiting"]), (202, True))
            self.assertEqual(self.res(url)[2]["active"], "as-now", "not called active before it is loaded")
            go.set()
            v = self.settled(url)
        self.assertEqual((v["active"], v["engine"]["context"], aictl.read_state()["profile"]), ("small", 2048, "tuned"))

    def test_unloading_during_a_change_brings_no_model_back(self):
        url = self.inproc_gateway()
        self.start_engine("chat")

        def unloaded(cfg, *a, **kw):
            aictl.stop_engine(cfg)   # `ai stop`, or the app is shut down
            raise aictl.AiError("exited")
        with mock.patch.object(aictl, "wait_healthy", unloaded):
            self.res(url, do="new", label="Small", values={"context": 2048}, use=True)
            v = self.settled(url)
        self.assertIsNone(aictl.read_state().get("engine"))
        self.assertEqual((v["active"], v["error"], v["engine"]), ("small", None, None))
        # between two tries of finding what fits
        self.res(url, do="use", name="as-now")
        self.start_engine("chat")
        self.card.need, starts = 5000, []

        def settled(free, sleep):
            if starts and aictl.read_state().get("engine") is None:
                aictl.stop_engine(self.cfg)
            return free()
        start = aictl.start_engine
        with mock.patch.object(R, "_settled", settled), \
                mock.patch.object(aictl, "start_engine", lambda *a: starts.append(1) or start(*a)):
            self.res(url, do="use", name="balanced")
            self.settled(url)
        self.assertEqual((len(starts), aictl.read_state().get("engine")), (1, None))

    def test_failures_and_going_back_are_logged(self):
        url = self.inproc_gateway()
        self.start_engine("chat")
        real = aictl.wait_healthy

        def fails(cfg, *a, **kw):
            if "2048" in self.eng()["args"]:
                raise aictl.AiError("out of memory")
            return real(cfg, *a, **kw)
        with mock.patch.object(aictl, "wait_healthy", fails):
            self.res(url, do="new", label="Small", values={"context": 2048}, use=True)
            self.settled(url)
        bad, back = self.seen("resources failed"), self.seen("resources back")
        self.assertEqual([(e["ok"], e["resources"], e["error"], e["user"]) for e in bad], [(False, "Small", "out of memory", "owner")])
        self.assertEqual([(e["ok"], e["resources"]) for e in back], [(True, "As now")])

    def test_a_new_gateway_takes_a_lab_variants_settings_off_the_engine(self):
        """The gateway ended in the middle of a Lab run; the engine runs on with the variant's settings."""
        def new_gateway():
            for srv in self.servers:
                srv.shutdown()
                srv.server_close()
            self.servers.clear()
            return self.inproc_gateway()
        self.start_engine("chat")
        self.inproc_gateway()
        link = self.gw.lab_engine()
        link.load("chat", link.resolve({"context": 2048}))
        url = new_gateway()
        self.gw.queue.beat("bob|page:x", True)
        self.gw.res.tick = lambda: None
        threading.Thread(target=self.gw.res.watch, daemon=True).start()
        w = self.until(lambda: self.res(url)[2]["waiting"], "nothing queued")
        self.assertEqual(w["label"], "As now")
        self.assertIn("2048", self.eng()["args"], "not under an answer")
        self.gw.queue.beat("bob|page:x", False)
        self.settled(url)
        self.assertNotIn("2048", self.eng()["args"])
        self.assertEqual(len(self.seen("resources reload")), 1)
        # the right engine: only priority and cores are set once more
        self.res(url, do="new", label="Quiet", values={"priority": "below"}, use=True)
        since = self.eng()["since"]
        self.gw.exiting = True
        new_gateway()
        with mock.patch.object(R, "set_process") as sp:
            self.gw.res.at_start()
        sp.assert_called_once_with(self.eng()["pid"], "below", 0, self.eng()["process"])
        self.assertEqual((self.eng()["since"], self.gw.queue.items), (since, []))

    # ---- Auto

    def auto(self, url):
        self.res(url, do="save", name="light", values={"gpu": "model", "cores": 0, "context": 2048})
        self.res(url, do="save", name="full", values={"gpu": "model"})
        self.res(url, do="auto", away="full", using="light", away_minutes=10)
        self.t = [time.time()]
        self.gw.res.now = lambda: self.t[0]

    def test_auto_follows_the_person_and_leaves_ten_minutes(self):
        url = self.inproc_gateway()
        self.auto(url)
        self.start_engine("chat")
        self.idle = 5000.0
        self.res(url, do="use", name="auto")
        v = self.settled(url)
        self.assertEqual((v["active"], v["name"], v["why"]), ("auto", "full", "you're away"))
        with mock.patch.object(R, "set_process") as sp:
            self.idle = 1.0
            self.gw.res.tick()
            self.assertEqual(sp.call_args.args[1], "low", "priority at once")
        w = self.res(url)[2]["waiting"]
        self.assertEqual((w["name"], self.gw.queue.items), ("light", []))
        self.assertIn("minutes", w["why"])
        self.t[0] = time.time() + resourcectl.RELOAD_GAP + 1
        self.gw.res.tick()
        v = self.settled(url)
        self.assertEqual((v["name"], v["engine"]["context"], v["waiting"]), ("light", 2048, None))
        self.assertEqual([(e["user"], e["resources"], e["why"]) for e in self.seen("resources reload")],
                         [("(auto)", "Light", "you're using the PC")])
        self.assertEqual(aictl.load_config(self.cfg_path)["resources"]["active"], "auto")

    def test_auto_waits_for_a_gap_and_changes_its_mind(self):
        url = self.inproc_gateway()
        self.auto(url)
        self.start_engine("chat")
        self.idle = 5000.0
        self.res(url, do="use", name="auto")
        self.settled(url)
        self.t[0] += 5000
        self.gw.queue.beat("bob|page:x", True)
        self.idle = 1.0
        self.gw.res.tick()
        self.gw.res.tick()
        self.assertEqual([x["res"]["name"] for x in self.gw.queue.items], ["light"])
        self.idle = 5000.0
        self.gw.res.tick()
        self.assertEqual(self.gw.queue.items, [])
        self.assertIsNone(self.res(url)[2]["waiting"])

    def test_auto_leaves_the_lab_alone_and_changes_are_saved_for_later(self):
        url = self.inproc_gateway()
        self.auto(url)
        self.start_engine("chat")
        since = self.eng()["since"]
        self.gw.lab_run = types.SimpleNamespace(state={"state": "running"}, plan={"suite": {}}, paused=types.SimpleNamespace(is_set=lambda: False))
        with mock.patch.object(R, "set_process") as sp:
            out = self.res(url, do="use", name="auto")[2]
            self.assertTrue(out["after_lab"])
            self.t[0] += 5000
            self.gw.res.tick()
            sp.assert_not_called()
        self.assertEqual((self.eng()["since"], self.gw.queue.items), (since, []))
        self.gw.lab_run = None

    def test_auto_with_nothing_loaded_picks_without_loading(self):
        url = self.inproc_gateway()
        self.auto(url)
        self.res(url, do="use", name="auto")
        self.idle = 5000.0
        self.gw.res.tick()
        self.assertEqual(aictl.read_state()["resources_auto"], "full")
        self.assertIsNone(aictl.read_state().get("engine"))

    # ---- the Lab's side

    def test_a_lab_variants_frozen_settings_and_back(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        link = self.gw.lab_engine()
        args = self.eng()["args"]
        small = link.resolve({"context": 2048})
        self.assertEqual((small["name"], small["settings"]["context"]), ("custom", 2048))
        with self.assertRaises(R.ResourceError):
            link.resolve("nope")
        link.load("chat", small)
        self.assertEqual((link.report()["context"], link.report()["resources"]["name"]), (2048, "custom"))
        # the engine is asked what it was really started with
        self.assertEqual([link.right("chat", x) for x in (small, link.resolve("as-now"), link.resolve({"context": 3072}))],
                         [True, False, False])
        mark = link.mark()
        self.assertEqual(link.mark(), mark)
        self.start_engine("chat")  # `ai start` from the command line in the middle of a test
        self.assertNotEqual(link.mark(), mark)
        self.assertFalse(link.right("chat", small))
        link.load("chat", small)
        link.load("chat", link.resolve("as-now"))
        self.assertEqual(self.eng()["args"], args)
        link.load("chat", small)
        link.load("chat")  # back to what the owner has
        self.assertEqual((self.eng()["args"], link.report()["resources"]["name"]), (args, "as-now"))
        self.assertNotIn("[resources", self.cfg_path.read_text())
        self.assertEqual(self.req(url + "/api/status")[2]["resources"]["name"], "as-now")

    def test_the_end_of_a_lab_run_waits_with_a_way_out(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        ev = threading.Event
        run = types.SimpleNamespace(id="run-20261222-000000-abcd", state={"state": "running", "restoring": None}, hurry=ev(),
                                    leave=ev(), stop=ev(), paused=ev(), boxes=[], plan={"suite": {}})
        self.gw.lab_run = run
        post = lambda what, **kw: self.req(f"{url}/api/lab/runs/{run.id}/{what}", kw)
        self.assertEqual(post("now")[0], 409)
        run.state["restoring"] = {"profile": "chat", "why": "an answer is going on another page", "since": 1}
        self.assertEqual(self.req(url + "/api/status")[2]["lab"]["restoring"]["profile"], "chat")
        self.gw.queue.beat("bob|page:x", True)
        code, _, out = post("now")
        self.assertEqual((code, out["error"]["code"], run.hurry.is_set()), (409, "interrupts", False))
        self.assertIn("bob", out["error"]["message"])
        self.assertEqual((post("now", confirm=True)[0], run.hurry.is_set()), (200, True))
        self.assertEqual((post("stop")[0], run.leave.is_set(), run.stop.is_set()), (200, True, False))
        # what is left for the queue: shown to the person who started the run, applied when bob is done
        link = self.gw.lab_engine("owner")
        link.load("chat", link.resolve({"context": 2048}))
        self.assertTrue(link.later("chat"))
        self.gw.lab_run = None
        time.sleep(0.6)
        sw = self.req(url + "/api/status")[2]["switch"]
        self.assertEqual((sw["state"], sw["mine"], self.eng()["resources"]["name"]), ("waiting", True, "custom"))
        self.gw.queue.beat("bob|page:x", False)
        self.settled(url)
        self.assertEqual((self.eng()["resources"]["name"], "2048" in self.eng()["args"]), ("as-now", False))

    def test_a_cancelled_or_outdated_put_back_of_the_lab(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        link = self.gw.lab_engine("owner")
        self.assertFalse(self.gw.res.view()["other"])
        link.load("chat", link.resolve({"context": 2048}))
        self.gw.queue.beat("bob|page:x", True)
        link.later("chat")
        self.assertTrue(self.gw.queue.cancel("owner|lab", "owner"))
        self.assertTrue(self.gw.res.view()["other"], "said, not silently kept")
        # someone chose another profile that needed no loading: the put-back leaves it alone
        since = self.eng()["since"]
        link.later("chat")
        self.gw.ctl.update_state(profile="other-one")
        self.gw.queue.beat("bob|page:x", False)
        self.settled(url)
        self.assertEqual((self.gw.ctl.read_state()["profile"], self.eng()["since"]), ("other-one", since))

    def test_command_line(self):
        run = lambda *a: self.quiet(aictl.cmd_resources, aictl.load_config(self.cfg_path), *a)
        run("save", "light", ["free_gb=3", "cores=default"])
        run("auto", "away=full", ["games=off"])
        run("use", "auto", [])
        self.assertEqual(aictl.load_config(self.cfg_path)["resources"],
                         {"light": {"free_gb": 3.0}, "away": "full", "games": False, "active": "auto"})
        for bad in (("save", "light", ["free=3"]), ("save", "light", ["cores=x"]), ("use", "nope", [])):
            with self.assertRaises(aictl.AiError):
                run(*bad)
        run("show", None, [])


if __name__ == "__main__":
    unittest.main()
