"""Model Lab storage (lab.py) and the box's file tools (boxtools.py), without Docker or a model."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from common import PROJECT  # noqa: F401  (puts the project on sys.path)
import boxtools
import lab


class Presets(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_versions_are_never_lost(self):
        v1 = lab.save_preset(self.d, "chat", {"pre_messages": [{"role": "user", "content": "hi"},
                                                              {"role": "assistant", "content": "hello"}]}, by="me")
        self.assertEqual(v1["v"], 1)
        same = lab.save_preset(self.d, "chat", {"pre_messages": v1["pre_messages"]})
        self.assertEqual(same["v"], 1, "saving the same thing again makes no new version")
        v2 = lab.save_preset(self.d, "chat", {"context": ["Always answer in French."]})
        self.assertEqual(v2["v"], 2)
        v3 = lab.restore_preset(self.d, "chat", 1)
        self.assertEqual(v3["v"], 3)
        self.assertEqual(v3["pre_messages"], v1["pre_messages"])
        doc = lab.preset_doc(self.d, "chat")
        self.assertEqual([v["v"] for v in doc["versions"]], [1, 2, 3])
        self.assertEqual(lab.preset(self.d, "chat", 2)["context"][0]["text"], "Always answer in French.")
        self.assertEqual(lab.preset(self.d, "other"), {"v": 0, "pre_messages": [], "context": [], "notes": ""})

    def test_bad_input_is_refused(self):
        for bad in ({"pre_messages": [{"role": "system", "content": "x"}]}, {"pre_messages": "x"},
                    {"context": [5]}):
            with self.assertRaises(lab.LabError):
                lab.save_preset(self.d, "chat", bad)
        with self.assertRaises(lab.LabError):
            lab.preset_file(self.d, "../etc")

    def test_apply_preset(self):
        p = lab.clean_preset({"pre_messages": [{"role": "user", "content": "Q"}, {"role": "assistant", "content": "A"}],
                              "context": [{"title": "Facts", "text": "The sky is green."},
                                          {"text": "off block", "on": False}]})
        msgs = lab.apply_preset(p, "Be brief.", [{"role": "user", "content": "now"}])
        self.assertEqual(msgs[0]["role"], "system")
        self.assertIn("Be brief.", msgs[0]["content"])
        self.assertIn("## Facts\nThe sky is green.", msgs[0]["content"])
        self.assertNotIn("off block", msgs[0]["content"])
        self.assertEqual([m["content"] for m in msgs[1:]], ["Q", "A", "now"])
        self.assertEqual(lab.apply_preset(None, "", [{"role": "user", "content": "x"}]), [{"role": "user", "content": "x"}])


class TestsAndSuites(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_save_edit_archive(self):
        t = lab.save(self.d, "tests", {"name": "Hello world", "prompt": "say hi",
                                       "checks": [{"kind": "contains", "value": "hi"}],
                                       "box": {"files": [{"path": "data/in.txt", "content": "1 2 3"}]}})
        self.assertEqual(t["id"], "hello-world")
        self.assertEqual(t["turns"], ["say hi"])
        self.assertFalse(t["box"]["network"], "the internet is off unless a test turns it on")
        t2 = lab.save(self.d, "tests", {"name": "Hello world", "prompt": "say hi"})
        self.assertEqual(t2["id"], "hello-world-2")
        lab.save(self.d, "tests", {"name": "Hello world", "prompt": "say hello"}, i="hello-world")
        self.assertEqual(lab.get(self.d, "tests", "hello-world")["turns"], ["say hello"])
        self.assertTrue((self.d / "lab" / "tests" / "history" / "hello-world.1.json").exists(), "old version kept")
        s = lab.save(self.d, "suites", {"name": "S", "tests": ["hello-world"],
                                        "variants": [{"profile": "chat", "temperature": 0.2},
                                                     {"profile": "chat", "temperature": 0.8}], "repeat": 3})
        self.assertEqual([v["label"] for v in s["variants"]], ["chat temperature=0.2", "chat temperature=0.8"])
        lab.archive(self.d, "tests", "hello-world-2")
        self.assertEqual([t["id"] for t in lab.tests(self.d)], ["hello-world"])
        self.assertTrue((self.d / "lab" / "tests" / "hello-world-2.json").exists(), "archived, not deleted")

    def test_refusals(self):
        bad_tests = [{"name": "x"}, {"prompt": "x", "checks": [{"kind": "nope"}]},
                     {"prompt": "x", "checks": [{"kind": "regex", "value": "("}]},
                     {"prompt": "x", "box": {"files": [{"path": "../up.txt", "content": ""}]}},
                     {"prompt": "x", "checks": [{"kind": "file_exists"}]}]
        for b in bad_tests:
            with self.assertRaises(lab.LabError, msg=b):
                lab.save(self.d, "tests", b)
        lab.save(self.d, "tests", {"name": "t", "prompt": "x"})
        for b in ({"tests": ["nope"], "variants": [{"profile": "chat"}]}, {"tests": ["t"], "variants": []},
                  {"tests": ["t"], "variants": [{"profile": "chat"}, {"profile": "chat"}]}):
            with self.assertRaises(lab.LabError, msg=b):
                lab.save(self.d, "suites", b)


class VariantResources(unittest.TestCase):
    def test_a_variant_may_carry_a_choice(self):
        v = lab.clean_variant({"profile": "chat", "label": "x"})
        self.assertEqual(v, {"label": "x", "profile": "chat"}, "suites without it stay exactly as they are")
        for same in (None, "", "active"):
            self.assertNotIn("resources", lab.clean_variant({"profile": "chat", "resources": same}))
        self.assertEqual(lab.clean_variant({"profile": "chat", "resources": "my-own"})["resources"], "my-own")
        own = lab.clean_variant({"profile": "chat", "resources": {"gpu": "layers", "layers": 12, "context": 32768}})
        self.assertEqual(own["resources"], {"gpu": "layers", "layers": 12, "context": 32768})
        self.assertEqual([lab.clean_variant({"profile": "chat", "resources": r})["label"] for r in ("as-now", "light", {})],
                         ["chat As now", "chat Light", "chat own values"])

    def test_bad_choices_are_refused_in_words(self):
        for bad, word in (("auto", "Auto"), ("Not A Name", "name"), (5, "object"), ({"context": 5}, "chat memory"),
                          ({"speed": 1}, "no setting"), ({"gpu": "all"}, "gpu")):
            with self.assertRaises(lab.LabError) as e:
                lab.clean_variant({"profile": "chat", "resources": bad}, 1)
            self.assertIn("variant 2", str(e.exception))
            self.assertIn(word, str(e.exception))


class Datasets(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_rows_edit_remove_export(self):
        r = lab.add_rows(self.d, "style", [
            {"messages": [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"}], "rating": 5},
            {"messages": [{"role": "user", "content": "q2"}, {"role": "assistant", "content": "good"}],
             "rejected": "bad", "rating": -1}])
        lab.add_rows(self.d, "style", [{**r[0], "messages": [{"role": "user", "content": "q1"},
                                                              {"role": "assistant", "content": "a1 better"}]}])
        rows = lab.dataset(self.d, "style")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["messages"][-1]["content"], "a1 better")
        sft = [json.loads(x) for x in lab.export(self.d, "style", "sft", min_rating=1).splitlines()]
        self.assertEqual(len(sft), 1)
        dpo = [json.loads(x) for x in lab.export(self.d, "style", "dpo").splitlines()]
        self.assertEqual(dpo[0]["chosen"][0]["content"], "good")
        self.assertEqual(dpo[0]["rejected"][0]["content"], "bad")
        lab.remove_row(self.d, "style", r[1]["id"])
        self.assertEqual(len(lab.dataset(self.d, "style")), 1)
        self.assertEqual(lab.datasets(self.d)[0]["rows"], 1)
        with self.assertRaises(lab.LabError):
            lab.add_rows(self.d, "style", [{"messages": [{"role": "user", "content": "no answer"}]}])
        with self.assertRaises(lab.LabError):
            lab.dataset_file(self.d, "../x")


class FakeBox:
    def __init__(self, work, network=False, image="", memory="", cpus=None, sites=()):
        self.work, self.network, self.image, self.name, self.started = Path(work), network, image or "img", "fake", False
        self.sites, self.spent, self.stop, self.told = list(sites), 0.0, None, lambda **what: None
        self.work.mkdir(parents=True, exist_ok=True)
        self.commands = []

    def start(self, stop=None):
        self.started = True
        self.told(name=self.name)
        return ""

    def close(self):
        self.started = False

    def renew(self):
        self.started = False

    def kill(self):
        self.close()

    def exec(self, command, timeout=120):
        if not self.started:
            self.start()
        self.commands.append(command)
        return "fake-ok", 0


class BoxFileTools(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.box = FakeBox(self.d / "work")
        self.t = boxtools.BoxTools(self.box)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_reading_by_name_and_several_edits(self):
        body = "".join(f"def f{i}():\n    return {i}\n\n" for i in range(900))
        self.t.run("write_file", {"path": "big.py", "content": body})
        r = self.t.run("read_file", {"path": "big.py"})["output"]
        self.assertIn("Map of the file", r)
        self.assertTrue(r.startswith("/work/big.py ("), r[:80])
        r = self.t.run("read_file", {"path": "big.py", "parts": [{"name": "f7"}, {"path": "/work/big.py", "start_line": 1, "max_lines": 2}]})["output"]
        self.assertIn("return 7", r)
        self.assertNotIn(str(self.t.root), r)
        for bad in ("../x.py", "/etc/passwd", "C:/Windows/win.ini"):
            self.assertEqual(self.t.run("read_file", {"path": "big.py", "parts": [{"path": bad}]})["status"], "error")
        r = self.t.run("edit_file", {"path": "big.py", "edits": [{"old_text": "return 7\n", "new_text": "return 70\n"},
                                                                {"old_text": "return 8\n", "new_text": "return 80\n"}]})
        self.assertIn("2 changes. No syntax errors.", r["output"])
        self.assertIn("/work/big.py", self.t.run("edit_file", {"path": "big.py", "old_text": "nowhere", "new_text": ""})["output"])

    def test_files_stay_in_work(self):
        ok = self.t.run("write_file", {"path": "/work/a/b.txt", "content": "x", "repeat": 3})
        self.assertEqual(ok["status"], "ok", ok)
        self.assertEqual((self.d / "work" / "a" / "b.txt").read_text(), "xxx")
        self.assertEqual(self.t.run("append_file", {"path": "a/b.txt", "content": "y"})["status"], "ok")
        self.assertIn("(1 lines)", self.t.run("read_file", {"path": "a/b.txt"})["output"])
        again = self.t.run("write_file", {"path": "a/b.txt", "content": "z"})
        self.assertEqual(again["status"], "error", "a second plain write_file in one answer is refused")
        self.assertIn("append_file", again["output"])
        self.assertEqual(self.t.run("write_file", {"path": "a/b.txt", "content": "z", "replace": True})["status"], "ok")
        for p in ("/etc/passwd", "../outside.txt", "/work/../x", "C:/Windows/win.ini", "a/../../x"):
            r = self.t.run("write_file", {"path": p, "content": "no"})
            self.assertEqual(r["status"], "error", p)
        self.assertFalse((self.d / "outside.txt").exists())
        self.assertIn("a/", self.t.run("list_dir", {})["output"])
        self.assertIn("b.txt", self.t.run("list_dir", {"path": "/work/a"})["output"])
        self.assertEqual(self.t.run("edit_file", {"path": "a/b.txt", "old_text": "z", "new_text": "Z"})["status"], "ok")
        self.assertEqual(self.t.run("delete_path", {"path": "/work"})["status"], "error")
        self.assertEqual(self.t.run("delete_path", {"path": "a"})["status"], "ok")
        self.assertEqual(self.t.run("nope", {})["status"], "error")
        self.assertEqual(self.t.run("web_search", {"query": "x"})["status"], "error", "no internet in the box")

    def test_commands_go_to_the_box(self):
        r = self.t.run("run_command", {"command": "ls -la"})
        self.assertEqual(self.box.commands, ["ls -la"])
        self.assertIn("fake-ok", r["output"])
        self.assertEqual(r["exit_code"], 0)

    def test_definitions(self):
        names = [d["function"]["name"] for d in boxtools.definitions(False)]
        self.assertIn("run_command", names)
        self.assertNotIn("web_search", names)
        self.assertNotIn("run_powershell", names)
        self.assertIn("web_search", [d["function"]["name"] for d in boxtools.definitions(True)])
        for d in boxtools.definitions(True):
            self.assertNotIn("must approve", d["function"]["description"])

    def test_docker_argv_is_locked_down(self):
        b = boxtools.Box(self.d / "w2")
        a = b.argv()
        for flag in ("--cap-drop", "ALL", "no-new-privileges", "--read-only", "--pids-limit"):
            self.assertIn(flag, a)
        self.assertEqual(a[a.index("--network") + 1], "none")
        self.assertEqual(sum(1 for x in a if x == "-v"), 1, "only the work folder is mounted")
        self.assertEqual((a[-1], a[a.index("--memory") + 1]), (str(boxtools.LIFE), "1g"), "it ends by itself, and is small unless the test says so")
        a = boxtools.Box(self.d / "w3", network=True, sites=["example.com"]).argv()
        self.assertEqual(a[a.index("--network") + 1], "yss-lab", "a network without a way out")
        self.assertNotIn("bridge", a, "the box itself never gets a way to the home network")
        self.assertTrue(any(x.startswith("HTTPS_PROXY=http://yss-lab-") for x in a))


if __name__ == "__main__":
    unittest.main()
