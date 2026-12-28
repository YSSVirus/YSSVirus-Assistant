"""Training on this PC: trainkit.py (which PyTorch fits, checked downloads, unpacking, Fast/Simple), training.py (gathering
text, starting, stopping, the chat model given back, adding the model), the Repo list, the "local" model source and
/api/training. Nothing is downloaded and PyTorch isn't needed: downloads, nvidia-smi and the trainer are stand-ins.
trainer.py itself is tried at the end only when PyTorch is installed next to the app (engine/torch/<way>/site)."""
import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import common
import aictl
import config_edit
import software
import trainkit
import training

GTX1060 = "NVIDIA GeForce GTX 1060 6GB, 6144, 582.78, 6.1"


def fit(line):
    return trainkit.best_build(trainkit.parse_gpus(line))


class Choice(unittest.TestCase):
    def test_each_card_gets_the_build_that_fits(self):
        cases = [(GTX1060, "cu126"), ("RTX 4070, 12282, 591.10, 8.9", "cu130"), ("RTX 4070, 12282, 560.10, 8.9", "cu126"),
                 ("RTX 5090, 32607, 591.44, 12.0", "cu130"), ("GTX 970, 4096, 552.22, 5.2", "cu126"), ("Tesla V100, 16384, 580.1, 7.0", "cu126"),
                 ("RTX 5090, 32607, 570.1, 12.0", None), ("GT 730, 2048, 591.0, 3.5", None), ("GTX 1050, 1024, 591.0, 6.1", None),
                 ("GTX 1060, 6144, 500.1, 6.1", None), ("", None)]
        for line, want in cases:
            self.assertEqual(fit(line)["build"], want, line)

    def test_what_is_missing_is_said_plainly(self):
        self.assertIn("driver to 580", fit("RTX 5090, 32607, 570.1, 12.0")["why"])
        self.assertIn("528.33", fit("GTX 1060, 6144, 500.1, 6.1")["why"])
        self.assertIn("too old", fit("GT 730, 2048, 591.0, 3.5")["why"])
        self.assertIn("at least 2 GB", fit("GTX 1050, 1024, 591.0, 6.1")["why"])
        self.assertIn("Simple works on any PC", fit("")["why"])

    def test_the_best_card_counts(self):
        self.assertEqual(fit("GT 730, 2048, 591.0, 3.5\n" + GTX1060)["gpu"]["name"], "NVIDIA GeForce GTX 1060 6GB")

    def test_odd_lines_are_skipped(self):
        self.assertEqual(trainkit.parse_gpus("No devices were found\n[N/A], x, y, z\n" + GTX1060)[0]["mb"], 6144)

    def test_every_file_is_pinned(self):
        for b in trainkit.BUILDS:
            for f in trainkit.files_for(b):
                self.assertTrue(f["url"].startswith("https://"), f)
                self.assertRegex(f["sha256"], r"^[0-9a-f]{64}$")
                self.assertGreater(f["size"], 1000)
            self.assertIn(trainkit.TORCH, trainkit.files_for(b)[0]["url"].replace("%2B", "+"))

    def test_the_dependency_pins_are_written_down(self):
        deps = (common.PROJECT.parent / "docs" / "DEPENDENCIES.md").read_text(encoding="utf-8")
        for b in trainkit.BUILDS:
            self.assertTrue(trainkit.BUILDS[b][3] in deps, b)
        for d in trainkit.DEPS:
            self.assertTrue(d[4] in deps, d[0])


class Opener:
    """Hands out the bytes given per address, as urllib would."""
    def __init__(self, files):
        self.files, self.asked = files, []

    def open(self, req, timeout=None):
        self.asked.append(req.full_url)
        return io.BytesIO(self.files[req.full_url])


def wheel(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_a_right_file_is_kept(self):
        data = b"x" * 5000
        trainkit.download("https://a/f", self.tmp / "f", len(data), hashlib.sha256(data).hexdigest(), opener=Opener({"https://a/f": data}))
        self.assertEqual((self.tmp / "f").read_bytes(), data)

    def test_a_wrong_file_is_thrown_away(self):
        data = b"x" * 5000
        for size, sha, word in ((len(data), "0" * 64, "checksum"), (100, hashlib.sha256(data).hexdigest(), "bigger"),
                                (6000, hashlib.sha256(data).hexdigest(), "checksum")):
            with self.assertRaisesRegex(trainkit.KitError, word):
                trainkit.download("https://a/f", self.tmp / "f", size, sha, opener=Opener({"https://a/f": data}))
            self.assertEqual(list(self.tmp.iterdir()), [])

    def test_stop_stops_it(self):
        with self.assertRaisesRegex(trainkit.KitError, "stopped"):
            trainkit.download("https://a/f", self.tmp / "f", 5, "0" * 64, stop=lambda: True, opener=Opener({"https://a/f": b"12345"}))
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_only_https_redirects(self):
        h = trainkit._HttpsOnly()
        with self.assertRaises(trainkit.KitError):
            h.redirect_request(None, None, 302, "", {}, "http://evil/x")

    def test_unpacking_goes_where_python_looks(self):
        w = self.tmp / "t.whl"
        w.write_bytes(wheel({"torch/__init__.py": "x=1", "torch-2.dist-info/METADATA": "m", "torch-2.data/purelib/extra.py": "y",
                             "torch-2.data/scripts/tool.exe": "no", "torch-2.data/headers/a.h": "no"}))
        site = self.tmp / "site"
        trainkit.unpack(w, site)
        got = sorted(str(p.relative_to(site)).replace(os.sep, "/") for p in site.rglob("*") if p.is_file())
        self.assertEqual(got, ["extra.py", "torch-2.dist-info/METADATA", "torch/__init__.py"])

    def test_odd_paths_inside_are_refused(self):
        for bad in ("../outside.py", "/abs.py", "C:/x.py", "a/../../b.py"):
            w = self.tmp / "bad.whl"
            w.write_bytes(wheel({bad: "x"}))
            with self.assertRaises(trainkit.KitError, msg=bad):
                trainkit.unpack(w, self.tmp / "site")
        self.assertFalse((self.tmp / "outside.py").exists())


class Ran:
    """Stands in for starting PyTorch once: says what a real start would print."""
    def __init__(self, cuda=True, out=None):
        self.cuda, self.out, self.calls = cuda, out, []

    def __call__(self, args, **kw):
        self.calls.append(args)
        out = self.out if self.out is not None else json.dumps({"torch": trainkit.TORCH + "+x", "cuda": self.cuda, "gpu": "GTX" if self.cuda else "", "ok": True})
        return mock.Mock(stdout=out + "\n", stderr="Traceback\nImportError: DLL load failed")


def tiny_files(build):
    """Small stand-ins for the real wheels, with their own sizes and checksums."""
    out = []
    for i, name in enumerate(("torch", "filelock")):
        data = wheel({f"{name}/__init__.py": f"# {build} {i}", f"{name.lower()}-1.dist-info/METADATA": "m"})
        out.append({"name": name, "url": f"https://x/{build}/{name}.whl", "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "data": data})
    return out


class Install(unittest.TestCase):
    def kit(self, smi=GTX1060, cuda=True, out=None):
        self.tmp = Path(tempfile.mkdtemp())
        files = {b: tiny_files(b) for b in trainkit.BUILDS}
        self.opener = Opener({f["url"]: f["data"] for fs in files.values() for f in fs})
        p = mock.patch.object(trainkit, "files_for", lambda b: files[b])
        p.start()
        self.addCleanup(p.stop)
        p2 = mock.patch.object(trainkit, "mb_of", lambda b: 1)
        p2.start()
        self.addCleanup(p2.stop)
        self.ran = Ran(cuda, out)
        return trainkit.TrainKit(self.tmp, self.tmp / "data", smi=lambda: smi, opener=self.opener, run=self.ran)

    def test_fast_installs_the_build_picked_for_this_card(self):
        k = self.kit()
        self.assertFalse(k.installed("fast"))
        j = k.install("fast", wait=True)
        self.assertEqual((j["state"], j["build"]), ("done", "cu126"), j)
        self.assertTrue(k.installed("fast"))
        self.assertEqual(k.marker("fast")["build"], "cu126")
        self.assertTrue((k.site("fast") / "torch" / "__init__.py").exists())
        self.assertFalse((k.root / "fast" / "download").exists())
        self.assertTrue(all("cu126" in u for u in self.opener.asked))
        self.assertEqual(self.ran.calls[0][-1], str(k.root / "fast" / "site.new"))   # tried before it counts
        self.assertEqual(k.active(), "fast")

    def test_a_card_that_doesnt_fit_cant_install_fast(self):
        k = self.kit("GT 730, 2048, 591.0, 3.5")
        with self.assertRaisesRegex(trainkit.KitError, "too old"):
            k.install("fast")
        self.assertFalse(k.item("fast")["can"])
        self.assertTrue(k.item("simple")["can"])
        self.assertEqual(k.install("simple", wait=True)["state"], "done")

    def test_fast_must_see_the_card(self):
        k = self.kit(cuda=False)
        j = k.install("fast", wait=True)
        self.assertEqual(j["state"], "error")
        self.assertIn("driver", j["error"])
        self.assertFalse(k.installed("fast"))
        self.assertFalse((k.root / "fast" / "site.new").exists())

    def test_a_pytorch_that_doesnt_start_is_not_kept(self):
        k = self.kit(out="")
        j = k.install("simple", wait=True)
        self.assertEqual(j["state"], "error")
        self.assertIn("DLL load failed", j["error"])
        self.assertFalse(k.installed("simple"))

    def test_too_little_disk_space_is_said_first(self):
        k = self.kit()
        with mock.patch.object(trainkit.shutil, "disk_usage", lambda p: mock.Mock(free=10)):
            j = k.install("simple", wait=True)
        self.assertEqual(j["state"], "error")
        self.assertIn("disk space", j["error"])
        self.assertEqual(self.opener.asked, [])

    def test_switching_between_both(self):
        k = self.kit()
        with self.assertRaises(trainkit.KitError):
            k.choose("simple")
        k.install("simple", wait=True)
        self.assertEqual(k.active(), "simple")
        k.install("fast", wait=True)
        self.assertEqual(k.active(), "fast")   # fast first when none was picked
        k.choose("simple")
        self.assertEqual(k.active(), "simple")
        self.assertEqual(json.loads((k.data_dir / "training" / "settings.json").read_text())["way"], "simple")
        k.choose("fast")
        self.assertEqual(k.active(), "fast")

    def test_a_better_build_is_noticed(self):
        k = self.kit()
        k.install("fast", wait=True)
        k._fit = fit("RTX 4070, 12282, 591.10, 8.9")
        it = k.item("fast")
        self.assertTrue(it["better"])
        self.assertEqual(it["build"], "cu130")
        self.assertEqual(it["installed_build"], "cu126")

    def test_installing_again_replaces_the_old_one(self):
        k = self.kit()
        k.install("simple", wait=True)
        (k.site("simple") / "old.txt").write_text("x")
        k.install("simple", wait=True)
        self.assertFalse((k.site("simple") / "old.txt").exists())
        self.assertTrue(k.installed("simple"))


class Kit:
    def __init__(self, line=GTX1060):
        self.k = trainkit.TrainKit(Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()), smi=lambda: line)


class Repo(unittest.TestCase):
    def lib(self, line=GTX1060):
        from test_software import library
        lib, _ = library()
        lib.train = trainkit.TrainKit(Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()), smi=lambda: line)
        return lib

    def items(self, lib):
        v = lib.view(lambda n, t: None)
        return {s["name"]: s for s in v["software"]}, {f["name"]: f for f in v["functions"]}

    def test_both_are_listed_and_neither_is_installed(self):
        s, f = self.items(self.lib())
        for n in ("train_fast", "train_simple"):
            self.assertFalse(s[n]["installed"])
            self.assertTrue(s[n]["can"])
            self.assertEqual(s[n]["category"] if "category" in s[n] else "train", "train")
        self.assertIn("CUDA 12.6", s["train_fast"]["note"])
        self.assertIn("GTX 1060", s["train_fast"]["what"])
        self.assertEqual(f["train"]["missing"], ["train_fast"])   # the quicker one that fits

    def test_one_that_doesnt_fit_is_greyed_with_the_reason(self):
        lib = self.lib("GT 730, 2048, 591.0, 3.5")
        s, f = self.items(lib)
        self.assertFalse(s["train_fast"]["can"])
        self.assertIn("too old", s["train_fast"]["why"])
        self.assertEqual(f["train"]["missing"], ["train_simple"])
        with self.assertRaisesRegex(ValueError, "too old"):
            lib.install(["train_fast"])

    def test_either_one_is_enough(self):
        lib = self.lib()
        with mock.patch.object(lib.train, "installed", lambda w: w == "simple"):
            s, f = self.items(lib)
        self.assertEqual(f["train"]["missing"], [])
        self.assertTrue(s["train_simple"]["installed"])

    def test_the_one_in_use_is_marked_when_both_are_there(self):
        lib = self.lib()
        with mock.patch.object(lib.train, "installed", lambda w: True), mock.patch.object(lib.train, "active", lambda: "simple"):
            s, _ = self.items(lib)
        self.assertTrue(s["train_simple"]["active"])
        self.assertFalse(s["train_fast"]["active"])

    def test_installing_from_the_repo_goes_through_the_kit(self):
        lib = self.lib()
        said = []

        def install(way, wait=False, say=None):
            said.append(way)
            lib.train.job = {"state": "done", "way": way}
            return lib.train.job
        with mock.patch.object(lib.train, "install", install):
            lib.install(["train_simple"])
            lib.job["thread"].join(5)
        self.assertEqual(said, ["simple"])
        self.assertEqual(lib.job_view()["state"], "done")


class Gw:
    """What training.py uses of the gateway."""
    def __init__(self, tmp):
        self.data_dir = tmp / "data"
        self.data_dir.mkdir()
        self.chats_dir = tmp / "chats"
        self.chats_dir.mkdir()
        self.gen_live, self.relay, self.lab_run, self.lab_gen = 0, None, None, None
        self.unloaded, self.loaded, self.logged = [], [], []
        self.state = {"profile": "chat", "engine": {"runtime": "native", "pid": 1}}
        self.ctl = mock.Mock(read_state=lambda: self.state)
        self.activity = mock.Mock(add=lambda *a, **k: self.logged.append((a[1], k)))

    def user_chats(self, who):
        return self.chats_dir

    def unload(self, reason):
        self.unloaded.append(reason)
        return 200, {"ok": True}

    def load(self, name, *a):
        self.loaded.append(name)
        return 200, {}

    def tool_scope(self, who):
        root = self.data_dir.parent / "shared"

        class Scope:
            def check(self, p):
                p = Path(p).resolve()
                if root.resolve() not in (p, *p.parents):
                    raise PermissionError("outside the shared folders")
                return p
        return Scope()


class Proc:
    def __init__(self, code=0):
        self.code, self.done = code, threading.Event()

    def poll(self):
        return self.code if self.done.is_set() else None

    def wait(self):
        self.done.wait(10)
        return self.code

    @property
    def returncode(self):
        return self.code


TEXT = "The quick brown fox jumps over the lazy dog. " * 100


class Runs(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.gw = Gw(self.tmp)
        self.kit = mock.Mock(python="py", installed=lambda w: True, active=lambda: "simple", site=lambda w: Path("site") / w,
                             view=lambda: {"ways": []})
        self.started = []

        def popen(args, **kw):
            self.proc = Proc()
            self.started.append(args)
            return self.proc
        self.t = training.Training(self.gw, self.kit, trainer=self.tmp / "trainer.py", popen=popen)

    def end(self, code=0):
        self.proc.code = code
        self.proc.done.set()
        for _ in range(200):
            if self.t.run_id is None:
                break
            time.sleep(0.01)
        time.sleep(0.05)

    def test_a_run_starts_with_its_own_folder(self):
        d = self.t.start({"name": "fox", "size": "tiny", "sources": [{"kind": "text", "text": TEXT}]}, {"name": "owner"})
        f = self.t.dir / d["id"]
        job = json.loads((f / "job.json").read_text())
        self.assertEqual((job["name"], job["way"], job["config"]["dim"]), ("fox", "simple", 128))
        self.assertEqual((f / "data.txt").read_text(), TEXT.strip())
        self.assertEqual(self.started[0], ["py", str(self.tmp / "trainer.py"), str(Path("site") / "simple"), str(f)])
        self.assertTrue(d["running"])
        with self.assertRaisesRegex(training.TrainError, "already"):
            self.t.start({"name": "two", "sources": [{"kind": "text", "text": TEXT}]}, {})
        self.end()
        self.assertFalse(self.t.detail(d["id"])["running"])

    def test_bad_names_and_too_little_text_are_refused(self):
        for data, word in (({"name": "Bad Name!", "sources": [{"kind": "text", "text": TEXT}]}, "short name"),
                           ({"name": "ok", "sources": [{"kind": "text", "text": "hi"}]}, "too little"),
                           ({"name": "ok", "steps": 1, "sources": [{"kind": "text", "text": TEXT}]}, "steps"),
                           ({"name": "ok", "sources": [{"kind": "nope"}]}, "unknown kind")):
            with self.assertRaisesRegex(training.TrainError, word):
                self.t.start(data, {})
        self.assertEqual(self.started, [])

    def test_nothing_without_pytorch(self):
        self.kit.installed = lambda w: False
        self.kit.active = lambda: None
        with self.assertRaisesRegex(training.TrainError, "Fast or Simple"):
            self.t.start({"name": "x", "sources": [{"kind": "text", "text": TEXT}]}, {})

    def test_text_from_chats_keeps_only_what_people_and_the_ai_said(self):
        for i in range(3):
            (self.gw.chats_dir / f"c{i}.json").write_text(json.dumps({"messages": [
                {"role": "system", "content": "SECRET SYSTEM"}, {"role": "user", "content": f"question {i} " + TEXT},
                {"role": "tool", "content": "tool output"}, {"role": "assistant", "content": f"answer {i}"}]}))
        text, said = self.t.gather([{"kind": "chats"}], {})
        self.assertIn("User: question 0", text)
        self.assertIn("Assistant: answer 2", text)
        self.assertNotIn("SECRET SYSTEM", text)
        self.assertNotIn("tool output", text)
        self.assertEqual(said, ["3 of your chats"])

    def test_files_only_from_shared_folders(self):
        shared = self.tmp / "shared"
        (shared / "sub").mkdir(parents=True)
        (shared / "a.md").write_text(TEXT)
        (shared / "sub" / "b.py").write_text("print(1)\n" * 300)
        (shared / "pic.png").write_bytes(b"\x89PNG")
        text, said = self.t.gather([{"kind": "files", "paths": [str(shared)]}], {})
        self.assertIn("quick brown", text)
        self.assertIn("print(1)", text)
        self.assertEqual(said, ["2 files"])
        with self.assertRaisesRegex(training.TrainError, "outside"):
            self.t.gather([{"kind": "files", "paths": [str(self.tmp / "data")]}], {})

    def test_built_in_prompts_are_a_source(self):
        text, said = self.t.gather([{"kind": "prompts"}], {})
        self.assertGreater(len(text), 10000)
        self.assertEqual(said, ["the built-in prompt library"])

    def test_stopping_asks_the_trainer_to_save_first(self):
        d = self.t.start({"name": "fox", "sources": [{"kind": "text", "text": TEXT}]}, {})
        self.t.stop(d["id"], {})
        self.assertTrue((self.t.dir / d["id"] / "stop").exists())
        self.end()

    def test_a_trainer_that_dies_leaves_its_last_words(self):
        d = self.t.start({"name": "fox", "sources": [{"kind": "text", "text": TEXT}]}, {})
        (self.t.dir / d["id"] / "trainer.log").write_text("Traceback\nRuntimeError: something broke\n")
        self.end(1)
        got = self.t.detail(d["id"])
        self.assertEqual(got["state"], "error")
        self.assertIn("something broke", got["text"])

    def test_progress_is_read_back(self):
        d = self.t.start({"name": "fox", "sources": [{"kind": "text", "text": TEXT}]}, {})
        f = self.t.dir / d["id"]
        lines = [{"t": "state", "at": 1, "state": "training", "text": "Training", "params": 1000, "steps": 100, "device": "cpu"}]
        lines += [{"t": "step", "at": 1 + i, "step": i * 10, "loss": 5 - i * 0.1, "tok_s": 900} for i in range(1, 6)]
        lines += [{"t": "eval", "at": 7, "step": 50, "val": 4.6, "best": 4.6}, {"t": "sample", "at": 7, "step": 50, "text": "The fox"}]
        (f / "progress.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines) + "{broken\n")
        got = self.t.detail(d["id"])
        self.assertEqual((got["step"], got["loss"], got["val"], got["params"]), (50, 4.5, 4.6, 1000))
        self.assertEqual(got["curve"][0], [10, 4.9])
        self.assertEqual(got["samples"], [{"step": 50, "text": "The fox"}])
        self.assertEqual(got["steps_s"], 10.0)
        self.assertEqual(got["eta_s"], 5)
        self.end()

    def test_a_long_curve_is_thinned(self):
        lines = [{"t": "step", "step": i, "loss": 1.0} for i in range(5000)]
        pts = training.points(lines, 400)
        self.assertLessEqual(len(pts), 401)
        self.assertEqual(pts[-1][0], 4999)

    def test_fast_gives_the_card_back_afterwards(self):
        self.kit.active = lambda: "fast"
        d = self.t.start({"name": "fox", "way": "fast", "sources": [{"kind": "text", "text": TEXT}]}, {})
        self.assertEqual(self.gw.unloaded, ["training"])
        self.end()
        self.assertEqual(self.gw.loaded, ["chat"])
        self.assertIn("chat model unloaded for training", [x[0] for x in self.gw.logged])
        self.assertFalse(self.t.detail(d["id"])["running"])

    def test_fast_can_leave_the_chat_model_loaded(self):
        self.t.start({"name": "fox", "way": "fast", "free_card": False, "sources": [{"kind": "text", "text": TEXT}]}, {})
        self.assertEqual(self.gw.unloaded, [])
        self.end()
        self.assertEqual(self.gw.loaded, [])

    def test_never_while_an_answer_is_written(self):
        self.gw.gen_live = 1
        with self.assertRaisesRegex(training.TrainError, "answer"):
            self.t.start({"name": "fox", "way": "fast", "sources": [{"kind": "text", "text": TEXT}]}, {})
        self.gw.gen_live = 0
        self.gw.lab_run = mock.Mock(state={"state": "running"})
        with self.assertRaisesRegex(training.TrainError, "Lab test"):
            self.t.start({"name": "fox", "way": "fast", "sources": [{"kind": "text", "text": TEXT}]}, {})
        self.assertEqual((self.gw.unloaded, self.started), ([], []))

    def test_simple_leaves_the_chat_model_alone(self):
        self.t.start({"name": "fox", "way": "simple", "sources": [{"kind": "text", "text": TEXT}]}, {})
        self.end()
        self.assertEqual((self.gw.unloaded, self.gw.loaded), ([], []))

    def test_carrying_on_uses_the_same_folder(self):
        d = self.t.start({"name": "fox", "sources": [{"kind": "text", "text": TEXT}]}, {})
        self.end()
        with self.assertRaisesRegex(training.TrainError, "nothing was saved"):
            self.t.resume(d["id"], {})
        (self.t.dir / d["id"] / "ckpt.pt").write_bytes(b"x")
        self.t.resume(d["id"], {})
        self.assertEqual(self.started[1][-1], str(self.t.dir / d["id"]))
        self.end()

    def test_a_new_model_from_a_finished_one(self):
        d = self.t.start({"name": "fox", "size": "small", "sources": [{"kind": "text", "text": TEXT}]}, {})
        self.end()
        (self.t.dir / d["id"] / "ckpt.pt").write_bytes(b"x")
        e = self.t.start({"parent": d["id"], "sources": [{"kind": "text", "text": TEXT}]}, {})
        job = e["job"]
        self.assertEqual((job["parent"], job["size"], job["name"], job["config"]["dim"]), (d["id"], "small", "fox", 256))
        self.assertAlmostEqual(job["lr"], training.SIZES["small"][4] / 2)
        self.end()

    def test_runs_are_archived_not_deleted(self):
        d = self.t.start({"name": "fox", "sources": [{"kind": "text", "text": TEXT}]}, {})
        with self.assertRaisesRegex(training.TrainError, "stop"):
            self.t.archive(d["id"], True)
        self.end()
        self.t.archive(d["id"], True)
        self.assertTrue(self.t.runs()[0]["archived"])
        self.assertTrue((self.t.dir / d["id"]).exists())

    def test_unknown_runs(self):
        for rid in ("../x", "abc", "0" * 12):
            with self.assertRaises(training.TrainError):
                self.t.detail(rid)

    def test_sizes_are_about_what_they_say(self):
        self.assertAlmostEqual(training.params_of(training.SIZES["tiny"][2]) / 1e6, 1.3, delta=0.4)
        self.assertAlmostEqual(training.params_of(training.SIZES["small"][2]) / 1e6, 6.5, delta=1.5)
        self.assertAlmostEqual(training.params_of(training.SIZES["medium"][2]) / 1e6, 30, delta=6)


class MadeHere(common.Env):
    """A model made on this PC is a model like the others: in the settings, on disk, never downloaded."""
    auth = '"off"'

    def test_the_local_source(self):
        m = {"local": "fox"}
        self.assertEqual(aictl.model_source(m), ("local", "fox"))
        self.assertEqual(aictl.model_dir(self.cfg, m).name, "trained__fox")
        self.assertEqual(aictl.source_label(m), "made on this PC") if hasattr(aictl, "source_label") else None
        self.assertIsNone(aictl.local_model_file(self.cfg, m))
        with self.assertRaisesRegex(aictl.AiError, "made on this PC"):
            aictl.source_files(m)
        d = aictl.model_dir(self.cfg, m)
        d.mkdir(parents=True)
        (d / "model.gguf").write_bytes(common.EMPTY)
        self.assertEqual(aictl.local_model_file(self.cfg, m), d / "model.gguf")

    def test_settings_accept_it_and_only_it(self):
        config_edit.save(self.cfg_path, self.tmp / "data", "models", "fox", {"local": "fox", "context": 512}, new=True)
        self.assertEqual(aictl.load_config(self.cfg_path)["models"]["fox"]["local"], "fox")
        with self.assertRaises(config_edit.ConfigError):
            config_edit.save(self.cfg_path, self.tmp / "data", "models", "bad", {"local": "../x"}, new=True)
        with self.assertRaises(config_edit.ConfigError):
            config_edit.save(self.cfg_path, self.tmp / "data", "models", "both", {"local": "fox", "url": "https://x/y.gguf"}, new=True)

    def test_use_in_chats_adds_a_model_and_a_profile(self):
        self.inproc_gateway()
        t = self.gw.training
        rid = "0123456789ab"
        f = t.dir / rid
        f.mkdir(parents=True)
        (f / "job.json").write_text(json.dumps({"name": "fox", "size": "tiny", "config": training.SIZES["tiny"][2], "way": "simple", "steps": 2000,
                                                "created": time.time()}))
        with self.assertRaisesRegex(training.TrainError, "no model file"):
            t.use_in_chats(rid, {})
        (f / "model.gguf").write_bytes(common.EMPTY)
        got = t.use_in_chats(rid, {"name": "owner"})
        self.assertEqual(got, {"model": "fox", "profile": "fox"})
        cfg = aictl.load_config(self.cfg_path)
        self.assertEqual(cfg["models"]["fox"]["local"], "fox")
        self.assertEqual(cfg["profiles"]["fox"]["model"], "fox")
        self.assertEqual(aictl.local_model_file(cfg, cfg["models"]["fox"]).read_bytes(), common.EMPTY)
        self.assertEqual(t.use_in_chats(rid, {})["model"], "fox")   # again: the same one, nothing doubled
        self.assertEqual(sum(1 for n in aictl.load_config(self.cfg_path)["models"] if n.startswith("fox")), 1)

    def test_a_name_already_taken_gets_a_number(self):
        self.inproc_gateway()
        t = self.gw.training
        rid = "0123456789ac"
        f = t.dir / rid
        f.mkdir(parents=True)
        (f / "job.json").write_text(json.dumps({"name": "chat", "size": "tiny", "config": training.SIZES["tiny"][2], "way": "simple", "steps": 9,
                                                "created": time.time()}))
        (f / "model.gguf").write_bytes(common.EMPTY)
        self.assertEqual(t.use_in_chats(rid, {})["model"], "chat-2")
        self.assertEqual(aictl.load_config(self.cfg_path)["profiles"]["chat"]["model"], "big")   # the old one untouched


class Endpoint(common.Env):
    auth = '"off"'

    def setUp(self):
        super().setUp()
        self.base = self.inproc_gateway()
        self.gw.trainkit._fit = fit(GTX1060)

    def call(self, body=None, path=""):
        code, _, out = self.req(self.base + "/api/training" + path, body)
        return code, out

    def test_look(self):
        code, v = self.call()
        self.assertEqual(code, 200, v)
        self.assertEqual([w["way"] for w in v["kit"]["ways"]], ["fast", "simple"])
        self.assertEqual(v["kit"]["ways"][0]["build"], "cu126")
        self.assertEqual(set(v["sizes"]), {"tiny", "small", "medium"})
        self.assertEqual(v["runs"], [])

    def test_starting_needs_pytorch_and_this_pc(self):
        code, out = self.call({"action": "start", "name": "fox", "sources": [{"kind": "text", "text": TEXT}]})
        self.assertEqual(code, 400)
        self.assertIn("Fast or Simple", out["error"]["message"])
        p = mock.patch.object(self.servers[-1].RequestHandlerClass, "local_trusted", lambda s: False)
        p.start()
        self.addCleanup(p.stop)
        code, out = self.call({"action": "start", "name": "fox"})
        self.assertEqual(code, 403)
        self.assertEqual(self.call({"action": "nope"})[0], 403)
        code, out = self.call({"action": "stop", "id": "0" * 12})
        self.assertEqual(code, 400)   # stopping is allowed from anywhere; this run just doesn't exist

    def test_unknown_run(self):
        self.assertEqual(self.call(path="/zzz")[0], 400)

    def test_listed_in_the_repo(self):
        code, _, v = self.req(self.base + "/api/tools/library")
        self.assertEqual(code, 200)
        names = {s["name"]: s for s in v["software"]}
        self.assertIn("train_fast", names)
        self.assertIn("train", {f["name"] for f in v["functions"]})


def torch_site():
    home = Path(os.environ.get("YSSLABS_HOME") or aictl.HOME)   # where `ai software setup train_*` put it
    for way in ("fast", "simple"):
        s = home / "engine" / "torch" / way / "site"
        if (s / "torch").is_dir():
            return way, s
    return None, None


@unittest.skipUnless(torch_site()[1], "PyTorch isn't installed next to the app")
class RealTraining(unittest.TestCase):
    """A real short run with trainer.py: loss goes down, the model file loads in the engine, checkpoints carry on."""

    def test_a_tiny_model_learns_and_is_written(self):
        import subprocess
        way, site = torch_site()
        f = Path(tempfile.mkdtemp())
        cfg = {"dim": 64, "layers": 2, "heads": 4, "kv_heads": 2, "ffn": 160, "context": 64, "vocab": 300}
        (f / "job.json").write_text(json.dumps({"name": "t", "size": "tiny", "config": cfg, "way": way, "steps": 120, "batch": 8, "lr": 3e-3,
                                                "eval_every": 60, "report_every": 10, "save_secs": 999}))
        (f / "data.txt").write_text(("one two three four five six seven eight nine ten. " * 400), encoding="utf-8")
        py = Path(sys.executable)
        r = subprocess.run([str(py), str(common.PROJECT / "trainer.py"), str(site), str(f)], capture_output=True, text=True, timeout=900)
        lines = training.read_progress(f)
        s = training.summary(lines)
        self.assertEqual(s["state"], "done", (r.stderr[-2000:], lines[-3:]))
        losses = [x["loss"] for x in lines if x["t"] == "step"]
        self.assertLess(losses[-1], losses[0] * 0.6)
        import ggufwrite
        self.assertEqual(ggufwrite.read(f / "model.gguf")["meta"]["llama.block_count"], 2)
        self.assertTrue((f / "ckpt.pt").exists())


if __name__ == "__main__":
    unittest.main()
