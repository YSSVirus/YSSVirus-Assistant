"""Is a model file safe to load, who made it, and which one suits this PC (models_safety.py, "Pick for me", Auto)."""
import json
import struct
import time
import unittest
from pathlib import Path
from unittest import mock

from common import PROJECT, aictl
from test_models_lib import EMPTY, MODEL, Api

import models_lib
import models_safety as S

CAT = models_lib.load_catalog(PROJECT)


def text(s: str) -> bytes:
    b = s.encode()
    return struct.pack("<Q", len(b)) + b


def gguf(values=(), tensors=(), body=b"") -> bytes:
    """A small GGUF file: values = (key, text), tensors = (name, dims, type, offset)."""
    out = b"GGUF" + struct.pack("<IQQ", 3, len(tensors), len(values))
    for k, v in values:
        out += text(k) + struct.pack("<I", 8) + text(v)
    for name, dims, kind, off in tensors:
        out += text(name) + struct.pack("<I", len(dims)) + b"".join(struct.pack("<Q", d) for d in dims) + struct.pack("<IQ", kind, off)
    return out + body


class Files(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def look(self, data: bytes) -> dict:
        p = Path(self.dir.name) / "m.gguf"
        p.write_bytes(data)
        return S.inspect(p)

    def test_a_good_file(self):
        got = self.look(gguf([("general.architecture", "llama"), ("tokenizer.chat_template", "{{ messages }}")],
                             [("a", (4, 2), 0, 0)], b"\0" * 400))
        self.assertEqual((got["arch"], got["templates"]), ("llama", ["{{ messages }}"]))
        self.assertEqual(self.look(EMPTY)["templates"], [])

    def test_broken_or_made_up_files_are_refused(self):
        good = gguf([("general.architecture", "llama")], [("a", (4, 2), 0, 0)], b"\0" * 400)
        for name, data in {
            "another kind of file": b"MZ" + bytes(500), "nothing in it": b"", "cut off in the head": good[:40],
            "a text longer than the file": b"GGUF" + struct.pack("<IQQ", 3, 0, 1) + struct.pack("<Q", 1 << 62) + b"x" * 50,
            "more tensors than could be": b"GGUF" + struct.pack("<IQQ", 3, 1 << 60, 0) + bytes(100),
            "more values than could be": b"GGUF" + struct.pack("<IQQ", 3, 0, 1 << 60) + bytes(100),
            "a tensor beyond the end": gguf([], [("a", (4, 2), 0, 1 << 40)], b"\0" * 100),
            "sizes that overflow": gguf([], [("a", (1 << 40, 1 << 40), 0, 0)], b"\0" * 100),
            "too many dimensions": gguf([], [("a", (1,) * 60, 0, 0)], b"\0" * 100),
        }.items():
            with self.subTest(name), self.assertRaises(S.Broken):
                self.look(data)

    def test_no_cut_makes_it_crash(self):
        good = gguf([("general.architecture", "llama"), ("x", "y")], [("a", (4, 2), 0, 0)], b"\0" * 64)
        for n in range(len(good)):
            try:
                self.look(good[:n])
            except S.Broken:
                pass

    def test_templates(self):
        self.assertEqual(S.template_problems(["{% for m in messages %}{{ m['content'] }}{% endfor %}"]), [])
        self.assertTrue(S.template_problems(["{{ ''.__class__.__mro__[1].__subclasses__() }}"]))


class Words(unittest.TestCase):
    def test_what_hugging_face_found(self):
        self.assertTrue(S.scan_result({"scan": {"scansDone": True, "filesWithIssues": []}}, ["m.gguf"])[0] in (True, None))
        self.assertIsNone(S.scan_result(None, ["m.gguf"])[0])

    def test_who_made_it(self):
        o = S.origin(CAT, "unsloth/Qwen3.6-35B-A3B-GGUF")
        self.assertEqual((o["vendor"], o["by"], o["trust"], o["changed"]), ("Qwen", "Unsloth", "known", False))
        o = S.origin(CAT, "google/gemma-4-26B-A4B-it-qat-q4_0-gguf")
        self.assertEqual((o["vendor"], o["trust"]), ("Google", "official"))
        o = S.origin(CAT, "somebody/Qwen4-35B-abliterated-GGUF")
        self.assertEqual((o["trust"], o["changed"]), ("other", True))
        self.assertNotIn("own file", S.who_words(o))

    def test_a_name_alone_never_makes_it_official(self):
        for repo in ("g00gle/gemma-4-GGUF", "google-official/gemma-4-GGUF", "x/google-gemma"):
            self.assertNotEqual(S.origin(CAT, repo)["trust"], "official", repo)


class Pick(unittest.TestCase):
    def test_the_catalog_is_whole(self):
        ids = {m["id"] for m in CAT["models"]}
        self.assertEqual(len(ids), len(CAT["models"]))
        for goal in models_lib.GOALS:
            self.assertTrue(CAT["picks"][goal])
            self.assertLessEqual(set(CAT["picks"][goal]), ids)
        self.assertLessEqual({"Google", "Meta", "Qwen", "Mistral", "OpenAI"}, {m["maker"] for m in CAT["models"]})

    def test_it_always_fits(self):
        for ram, vram in ((8, 0), (16, 0), (16, 6), (32, 8), (46, 6), (64, 24), (128, 0)):
            mach = {"ram_gb": ram, "vram_gb": vram, "disk_free_gb": 500}
            for goal in models_lib.GOALS:
                e = models_lib.pick(CAT, mach, goal)
                if e:
                    self.assertIn(e["fit"]["level"], ("good", "ok"), (ram, vram, goal))
                    self.assertTrue(models_lib.suits(e, mach))
                    if goal == "pictures":
                        self.assertTrue(e["vision"])
        self.assertIsNone(models_lib.pick(CAT, {"ram_gb": 2, "vram_gb": 0, "disk_free_gb": 500}, "everyday"))

    def test_lighter_and_skip(self):
        mach = {"ram_gb": 46, "vram_gb": 6, "disk_free_gb": 500}
        first = models_lib.pick(CAT, mach)
        self.assertLess(models_lib.pick(CAT, mach, lighter_than=12)["size_gb"], 12)
        row = {"name": "mine", "source": "hf", "ref": first["source"]["hf"], "quant": first["source"]["quant"], "have": True, "loaded": True}
        self.assertEqual(models_lib.pick(CAT, mach, rows=[row])["listed_as"], "mine")
        self.assertNotEqual(models_lib.pick(CAT, mach, rows=[row], skip=("mine",))["id"], first["id"])


class Server(Api):
    # only this file's own cases; the ones of Api run in test_models_lib.py
    test_install_download_and_remove_end_to_end = test_ollama_install_queues_behind_a_running_download = None
    test_only_admins_and_changes_only_on_this_pc = None

    def wait(self, job):
        for _ in range(100):
            if (getattr(self.gw, job) or {}).get("state") != "running":
                return getattr(self.gw, job)
            time.sleep(0.05)
        self.fail("still running")

    def row(self, name):
        return next(m for m in self.req(self.url + "/api/models")[2]["models"] if m["name"] == name)

    def file(self) -> Path:
        return aictl.local_model_file(self.gw.cfg, self.gw.cfg["models"]["small"])

    def check(self):
        code, _, r = self.post({"action": "check", "name": "small"})
        self.assertEqual(code, 200, r)
        return self.wait("model_check")

    def test_check_refuse_and_accept(self):
        self.file().write_bytes(MODEL)
        with mock.patch.object(S, "defender", lambda p, timeout=0: (False, "Windows Defender found a threat")):
            self.assertEqual(self.check()["state"], "done")
        self.assertEqual(self.row("small")["check"]["level"], "bad")
        self.assertIn("found a threat", S.refusal(self.gw.data_dir, "small", [self.file()]))
        with self.assertRaises(aictl.AiError):
            aictl.ensure_engine(self.gw.cfg, next(p for p, v in self.gw.cfg["profiles"].items() if v["model"] == "small"))
        code, _, r = self.post({"action": "accept", "name": "small", "confirm": "smal"})
        self.assertEqual(code, 400, r)
        self.assertEqual(self.post({"action": "accept", "name": "small", "confirm": "small"})[0], 200)
        self.assertEqual(S.refusal(self.gw.data_dir, "small", [self.file()]), "")
        # another file under the same name: what was found and accepted no longer counts
        self.file().write_bytes(MODEL + b"more")
        self.assertIsNone(self.row("small")["check"])

    def test_a_clean_file_loads_and_a_check_never_deletes(self):
        self.file().write_bytes(MODEL)
        self.check()
        self.assertIn(self.row("small")["check"]["level"], ("ok", "note"))
        self.assertEqual(S.refusal(self.gw.data_dir, "small", [self.file()]), "")
        self.assertEqual(self.file().read_bytes(), MODEL)

    def test_auto_mode_is_kept_and_checked(self):
        self.assertEqual(self.gw.auto_mode(), "offer")
        self.assertEqual(self.post({"action": "auto", "mode": "always"})[0], 400)
        self.assertEqual(self.post({"action": "auto", "mode": "switch"})[0], 200)
        self.assertEqual(json.loads((Path(self.gw.data_dir) / "model-auto.json").read_text())["mode"], "switch")
        self.assertEqual(self.req(self.url + "/api/models")[2]["auto"]["mode"], "switch")

    def test_auto_switches_only_when_told_to_and_only_to_what_is_here(self):
        asked = []
        advice = {"now": "small", "do": "library", "kind": "slow", "pick": {"have": True, "listed_as": "small"}}
        with mock.patch.object(self.gw, "advice", lambda: advice), mock.patch.object(self.gw, "switch_busy", lambda: False), \
                mock.patch.object(self.gw, "queue_switch", lambda *a, **k: asked.append(a)):
            self.gw.auto_look()
            self.assertEqual(asked, [])           # "offer": only a message
            self.gw.set_auto("switch")
            advice["pick"]["have"] = False
            self.gw.auto_look()
            self.assertEqual(asked, [])           # it would have to download: never by itself
            advice["pick"]["have"] = True
            self.gw.auto_look()
            self.gw.auto_look()
            self.assertEqual(len(asked), 1)       # once, not over and over
        with mock.patch.object(self.gw, "advice", lambda: advice), mock.patch.object(self.gw, "switch_busy", lambda: True), \
                mock.patch.object(self.gw, "queue_switch", lambda *a, **k: self.fail("somebody was using it")):
            self.gw.set_auto("switch")
            self.gw.auto_look()

    def test_use_takes_only_what_is_in_the_library(self):
        code, _, r = self.post({"action": "use", "id": "../../evil"})
        self.assertEqual(code, 400, r)


if __name__ == "__main__":
    unittest.main()
