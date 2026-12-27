"""The Model Lab's benchmark (labpack.py, labtests/): the list itself, adding it without touching the owner's changes, how
answers are scored, and the video tools. Whether each check passes a right answer and fails an untouched box is proven in
real Docker by bench_check.py; nothing here starts Docker or goes online."""
import base64
import hashlib
import shutil
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from common import Env

import boxtools
import browserkit
import lab
import labpack
import sandbox
import testruns
from test_browserkit import Docker


class TheList(unittest.TestCase):
    def test_every_test_is_usable(self):
        ts = labpack.tests()
        self.assertEqual({t["category"] for t in ts}, set(labpack.CATEGORIES))
        self.assertLessEqual(len(ts), lab.MAX_ITEMS)   # "Everything" is one suite
        compiled = 0
        for t in ts:
            with self.subTest(t["id"]):
                v = labpack._values(t)   # what the Lab itself accepts
                self.assertRegex(labpack.PREFIX + t["id"], r"^[a-z0-9][a-z0-9_-]{0,79}$")
                self.assertIn(t["level"], labpack.LEVELS)
                self.assertTrue(v["checks"] or v["rubric"], "nothing says whether it is right")
                self.assertTrue(v["turns"][0].strip())
                for c in v["checks"]:
                    self.assertIn(c["kind"], lab.CHECK_KINDS)
                    if "YSS_CHECK'" in str(c["value"]):
                        compile(c["value"].split("<<'YSS_CHECK'", 1)[1].rsplit("YSS_CHECK", 1)[0], t["id"], "exec")
                        compiled += 1
        self.assertGreater(compiled, 40)

    def test_every_size_has_something_from_every_category(self):
        for level in labpack.LEVELS:
            self.assertEqual({t["category"] for t in labpack.choose((), level)}, set(labpack.CATEGORIES), level)
        sizes = [len(labpack.choose((), n)) for n in labpack.LEVELS]
        self.assertEqual(sizes, sorted(set(sizes)))

    def test_public_questions_name_their_source_and_licence(self):
        for s in labpack.sources().values():
            for k in ("name", "by", "license", "url"):
                self.assertTrue(s.get(k), s)
        public = [t for t in labpack.tests() if t["notes"].startswith("From ")]
        self.assertTrue(public)
        self.assertTrue(all("licence" in t["notes"] for t in public))

    def test_a_missing_image_is_said_and_never_downloaded(self):
        calls = []

        def docker(argv, **k):
            calls.append(argv)
            return types.SimpleNamespace(returncode=1, stdout=b"", stderr=b"")
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        for name, words in (("@media", "Install the video tools"), ("@browser", "Settings")):
            box = boxtools.Box(d / name[1:], image=name)
            with mock.patch.object(sandbox, "status", lambda fresh=False: {"linux": {"ok": True}}), mock.patch.object(sandbox, "_exec", docker):
                with self.assertRaises(boxtools.BoxError) as e:
                    box.start()
            self.assertIn(words, str(e.exception))
        self.assertFalse([c for c in calls if "pull" in c or "run" in c], calls)


class Adding(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)

    def add(self, cats=("biology",), level=2, profiles=("chat",)):
        return labpack.add(self.d, list(cats), level, list(profiles), by="anna")

    def file(self, i):
        return lab._dir(self.d, "tests") / f"{i}.json"

    def test_again_adds_nothing_and_updates_the_same_suite(self):
        a = self.add()
        self.assertEqual((a["new"], a["kept"], a["tests"]), (len(labpack.choose(["biology"], 2)), 0, len(a["suite"]["tests"])))
        before = {f.name: f.read_bytes() for f in lab._dir(self.d, "tests").glob("*.json")}
        b = self.add(profiles=("chat", "code"))
        self.assertEqual((b["new"], b["suite"]["id"], len(lab.suites(self.d))), (0, a["suite"]["id"], 1))
        self.assertEqual([v["profile"] for v in b["suite"]["variants"]], ["chat", "code"])
        self.assertEqual(before, {f.name: f.read_bytes() for f in lab._dir(self.d, "tests").glob("*.json")})
        self.assertNotEqual(self.add(level=1)["suite"]["id"], a["suite"]["id"])
        self.assertEqual({c["id"]: c["added"] for c in labpack.view(self.d)["categories"]}["biology"], a["tests"])

    def test_what_the_owner_changed_stays(self):
        i = self.add()["suite"]["tests"][0]
        mine = {**lab.get(self.d, "tests", i), "turns": ["My own question"]}
        lab.save(self.d, "tests", mine, i)
        lab.archive(self.d, "tests", i)
        r = self.add()
        self.assertEqual(r["kept"], 1)
        self.assertEqual(lab.get(self.d, "tests", i)["turns"], ["My own question"])
        self.assertFalse(lab.read_json(self.file(i)).get("archived"))   # chosen again: it is back

    def test_one_that_wasnt_changed_gets_the_newer_text_and_the_old_one_is_kept(self):
        i = self.add()["suite"]["tests"][0]
        old = lab.read_json(self.file(i))
        old["turns"] = ["An older wording"]
        old["pack"]["sum"] = labpack._sum(old)
        lab.write_json(self.file(i), old)
        r = self.add()
        self.assertEqual((r["new"], r["kept"]), (0, 0))
        self.assertNotEqual(lab.read_json(self.file(i))["turns"], ["An older wording"])
        self.assertTrue(any("An older wording" in f.read_text("utf-8") for f in lab.root(self.d).rglob("*.json") if "history" in str(f)))

    def test_settings_of_the_suite_stay(self):
        s = self.add()["suite"]
        lab.save(self.d, "suites", {**s, "repeat": 3, "variants": [{"profile": "chat", "label": "warm", "temperature": 0.9}]}, s["id"])
        s = self.add(profiles=("chat", "code"))["suite"]
        self.assertEqual((s["repeat"], s["variants"][0]["label"], len(s["variants"])), (3, "warm", 2))

    def test_mistakes(self):
        for kw in ({"cats": ["cooking"]}, {"cats": [3]}, {"level": 0}, {"level": "2"}, {"level": 9},
                   {"profiles": []}, {"profiles": [5]}):
            with self.assertRaises(lab.LabError, msg=kw):
                self.add(**kw)
        self.assertEqual(list(lab._dir(self.d, "tests").glob("*.json")), [])


class Scores(unittest.TestCase):
    def test_reading_a_number(self):
        for text, want, ok in (("Answer: 42", 42, True), ("Answer: **1,234.5**", 1234.5, True), ("Answer: -7", -7, True), ("Answer: 7", -7, False),
                               ("Answer: \u22127 degrees", -7, True), ("Answer: $\\boxed{12}$", 12, True), ("first 9, then 10", 10, True),
                               ("Answer: 3\nWait.\nAnswer: 4", 4, True), ("Answer: 3\nWait.\nAnswer: 4", 3, False), ("no idea", 1, False), ("", 0, False)):
            self.assertEqual(testruns.says_number(text, want, 0.001)[0], ok, text)

    def test_reading_a_letter(self):
        for text, want, ok in (("Answer: B", "B", True), ("Answer: (c) because", "C", True), ("**Answer: D.**", "D", True), ("Answer: $\\boxed{A}$", "A", True),
                               ("A is wrong.\nAnswer: B", "A", False), ("Because of this\n\nB", "B", True), ("I think it is all of them", "A", False),
                               ("Answer: Apples", "A", False)):
            self.assertEqual(testruns.says_choice(text, want)[0], ok, text)

    def check(self, out, code=1, **c):
        box = types.SimpleNamespace(started=True, exec=lambda *a: (out, code))
        return testruns.run_checks([{"kind": "script", "value": "x", **c}], {}, box, Path("."))[0]

    def test_points_from_a_check(self):
        c = self.check("missing: the legend\nSCORE 3/4\n")
        self.assertEqual((c["ok"], c["score"]), (False, 0.75))
        self.assertIn("the legend", c["detail"])
        self.assertEqual(testruns.score_of([c, {"ok": True}]), 0.875)
        for odd in ("SCORE 5/4", "SCORE 0/0", "SCORE 4/4\nand then it broke", "SCORE 1/2 x"):   # never more than all, never half a line
            self.assertNotIn("score", self.check(odd), odd)
        self.assertIsNone(testruns.score_of([]))
        self.assertFalse(testruns.run_checks([{"kind": "script", "value": "x"}], {}, None, Path("."))[0]["ok"])

    def test_every_category_counts_the_same(self):
        plan = {"suite": {"variants": [{"label": "a", "profile": "p"}]}, "tests": {"x": {"category": "maths"}, "y": {"category": "maths"}, "z": {"category": "games"}, "own": {}}}
        cells = {"0/x/1": {"passed": True, "score": 1.0}, "0/y/1": {"passed": False, "score": 0.0}, "0/z/1": {"passed": False, "score": 0.25},
                 "0/z/2": {"invalid": True, "score": 1.0}, "0/x/2": {"stopped": True}, "0/own/1": {"passed": True, "score": 1.0}, "1/z/1": {"passed": True, "score": 1.0}}
        s = testruns.summarize(plan, cells)[0]
        self.assertEqual(s["categories"], {"maths": {"cells": 2, "passed": 1, "score": 0.5}, "games": {"cells": 1, "passed": 0, "score": 0.25}})
        self.assertEqual(s["score"], 0.375)
        self.assertNotIn("score", testruns.summarize({**plan, "tests": {"own": {}}}, {"0/own/1": {"passed": True}})[0])   # an ordinary suite looks as before

    def test_pictures_only_from_its_own_folder(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        work = d / "cell" / "work"
        work.mkdir(parents=True)
        (work / "a.svg").write_text("<svg/>")
        (work / "page.html").write_text("<script>")
        (d / "cell" / "secret.png").write_bytes(b"x")
        with mock.patch.object(testruns, "cell_dir", lambda *a: d / "cell"):
            got = testruns.cell_picture(d, "r", "0/x/1", "a.svg")
            self.assertEqual((got["type"], base64.b64decode(got["data"])), ("image/svg+xml", b"<svg/>"))
            for bad in ("page.html", "../secret.png", str(d / "cell" / "secret.png"), "none.png", "", "."):
                with self.assertRaises(lab.LabError, msg=bad):
                    testruns.cell_picture(d, "r", "0/x/1", bad)


class VideoTools(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.docker, self.got = Docker(), []
        self.docker.out = b"YSS-OK media"
        self.body = {"p/ff-amd64.whl": b"ffmpeg", "p/np-arm64.whl": b"numpy"}
        packages = tuple((n, "1", "someone", a, p, len(self.body[p]), hashlib.sha256(self.body[p]).hexdigest())
                         for n, a, p in (("ff", "amd64", "p/ff-amd64.whl"), ("np", "arm64", "p/np-arm64.whl")))
        for p in (mock.patch.object(labpack, "MEDIA_PACKAGES", packages), mock.patch.object(browserkit, "PYPI", "https://x.example/")):
            p.start()
            self.addCleanup(p.stop)
        self.browser = types.SimpleNamespace(installed=lambda *a, **k: True, parts=lambda arch="amd64": [], install=lambda **k: None)
        self.kit = labpack.MediaKit(self.browser, Path(d.name), docker=self.docker, opener=self.open)

    def open(self, url, timeout=0):
        import io
        self.got.append(url)
        r = io.BytesIO(self.body[url.removeprefix("https://x.example/")])
        r.headers = {}
        return r

    def test_only_checked_files_put_together_without_a_network(self):
        self.kit.install()
        self.assertEqual(self.got, ["https://x.example/p/ff-amd64.whl"])   # only this processor's
        for what in ("build", "run"):
            a = next(c for c in self.docker.calls if c[0] == what)
            self.assertEqual(a[a.index("--network") + 1], "none")
        self.assertIn(labpack.MEDIA, self.docker.images)
        self.assertTrue(self.kit.installed(fresh=True))

    def test_a_changed_file_or_tools_that_dont_work_arent_used(self):
        good, self.body["p/ff-amd64.whl"] = self.body["p/ff-amd64.whl"], b"ffmpeX"
        with self.assertRaises(browserkit.KitError):
            self.kit.install()
        self.assertNotIn("build", self.docker.did())
        self.body["p/ff-amd64.whl"], self.docker.out = good, b"ffmpeg failed"
        with self.assertRaises(browserkit.KitError):
            self.kit.install()
        self.assertNotIn(labpack.MEDIA, self.docker.images)

    def test_the_real_list_is_fixed(self):
        self.assertIn("--no-index", labpack.MEDIA_DOCKERFILE)
        self.assertTrue(labpack.MEDIA_DOCKERFILE.startswith(f"FROM {browserkit.IMAGE}\n"))


class Endpoint(Env):
    def test_through_the_gateway(self):
        base = self.inproc_gateway()
        with mock.patch.object(sandbox, "status", lambda fresh=False: {"linux": {"ok": False, "engine": "Docker"}, "windows": {"ok": False}}), \
                mock.patch.object(self.gw.live, "docker", types.SimpleNamespace(run=lambda *a, **k: types.SimpleNamespace(returncode=1, stdout=b"", stderr=b""))):
            code, _, d = self.req(base + "/api/lab/bench")
            self.assertEqual((code, d["total"], len(d["categories"])), (200, len(labpack.tests()), len(labpack.CATEGORIES)))
            self.assertEqual(set(d["kits"]), {"browser", "media", "cad"})
            for body in ({"level": 1, "profiles": ["nope"]}, {"level": 7, "profiles": ["chat"]}, {"level": 1, "profiles": []}):
                self.assertEqual(self.req(base + "/api/lab/bench", body)[0], 400, body)
            code, _, r = self.req(base + "/api/lab/bench", {"level": 1, "categories": ["biology"], "profiles": ["chat"]})
        self.assertEqual((code, r["new"]), (200, len(labpack.choose(["biology"], 1))))
        self.assertIn("bench", "".join(p.read_text("utf-8", "ignore") for p in (self.tmp / "data" / "logs").rglob("*.jsonl")))


if __name__ == "__main__":
    unittest.main()
