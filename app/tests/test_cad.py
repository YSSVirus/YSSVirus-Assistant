"""CAD models: cad.py (the outside), the cad tool, its kit, and cadbox.py in the real box when it is installed here."""
import base64
import io
import json
import re
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import common  # noqa: F401  (puts the project on the path)
import browserkit
import cad
import labpack
import sandbox
import showfiles
import tools

INFO = {"size": [40, 30, 5], "low": [-20, -15, -2.5], "volume": 5607.301, "area": 3100, "solids": 1, "faces": 7, "edges": 15, "parts": [], "count": 1, "invalid": [],
        "flat": False, "centre": [0, 0, 0], "round": [{"d": 10, "deep": 5, "axis": "z", "at": [0, 0, 0], "inside": True, "from": -2.5, "to": 2.5}], "notes": [], "views": ["iso"]}


def tar(files: dict, extra=()) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as t:
        for name, data in files.items():
            i = tarfile.TarInfo(name)
            i.size = len(data)
            t.addfile(i, io.BytesIO(data))
        for i in extra:
            t.addfile(i)
    return out.getvalue()


def answer(**more) -> dict:
    return {"info.json": json.dumps({**INFO, **more}).encode(), "view.png": b"\x89PNG-made", "model.ply": b"ply", "out.step": b"STEP", "out.stl": b"STL"}


class Outside(unittest.TestCase):
    """Without Docker: `_talk` is a stand-in."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name).resolve()
        (self.dir / "shared").mkdir()
        self.data = self.dir / "data"
        self.said = []
        self.replies = [(answer(), 0, "")]

        def talk(args, name, job, file, timeout, run_id):
            self.said.append((args, job, file))
            return self.replies[min(len(self.said), len(self.replies)) - 1]
        for p in (mock.patch.object(cad, "_talk", talk), mock.patch.object(cad, "vm_mb", lambda: 3900),
                  mock.patch.object(sandbox, "ensure_docker", lambda **k: True),
                  mock.patch.object(sandbox, "_exec", lambda *a, **k: mock.Mock(returncode=0, stdout=b"", stderr=b""))):
            p.start()
            self.addCleanup(p.stop)
        self.scope = tools.Scope(folders=[str(self.dir / "shared")])

    def run_it(self, **args):
        return tools.run("cad", args, data_dir=self.data, scope=self.scope, pictures=True, person="ann")

    def test_a_script_gives_measures_a_picture_and_something_to_turn(self):
        r = self.run_it(code="result = 1")
        self.assertTrue(r["ok"], r["output"])
        self.assertIn("40 x 30 x 5 mm", r["output"])
        self.assertIn("10 across, 5 long along z at 0, 0, 0", r["output"])
        self.assertEqual(base64.b64decode(r["images"][0].split(",")[1]), b"\x89PNG-made")
        kept = cad.Kept(self.data)
        self.assertTrue((kept.folder(r["cad"]["id"], "ann") / "model.ply").is_file())
        self.assertIsNone(kept.folder(r["cad"]["id"], "bob"), "another person's model")
        self.assertIsNone(kept.folder("../../etc"))

    def test_saving_asks_backs_up_and_stays_in_the_shared_folder(self):
        self.assertFalse(tools.needs_approval("cad", {"code": "x"}))
        self.assertTrue(tools.needs_approval("cad", {"code": "x", "save": ["a.step"]}))
        self.assertEqual(tools.assess("cad", {"save": ["a.step"]})["risk"], "medium")
        to = self.dir / "shared" / "part.step"
        to.write_bytes(b"old")
        r = self.run_it(code="x", save=[str(to), str(self.dir / "shared" / "new" / "part.stl")])
        self.assertTrue(r["ok"], r["output"])
        self.assertEqual(to.read_bytes(), b"STEP")
        self.assertEqual((self.dir / "shared" / "new" / "part.stl").read_bytes(), b"STL")
        self.assertEqual([f.read_bytes() for f in (self.data / "tool-backups").iterdir()], [b"old"])
        self.assertEqual(self.said[0][1]["save"], ["step", "stl"])
        n = len(self.said)
        r = self.run_it(code="x", save=[str(self.dir / "outside.step")])
        self.assertFalse(r["ok"])
        self.assertIn("outside", r)
        self.assertEqual(len(self.said), n, "refused before any work")

    def test_a_file_outside_or_of_another_kind_is_refused(self):
        (self.dir / "secret.step").write_bytes(b"x")
        self.assertIn("outside", self.run_it(path=str(self.dir / "secret.step")))
        (self.dir / "shared" / "a.txt").write_bytes(b"x")
        self.assertIn("opens step", self.run_it(path=str(self.dir / "shared" / "a.txt"))["output"])
        self.assertIn("give it code", self.run_it()["output"])
        self.assertIn("views can be", self.run_it(code="x", views=["sideways"])["output"])
        self.assertIn("can save as", self.run_it(code="x", save=["a.exe"])["output"])

    def test_out_of_memory_is_tried_again_coarser_with_more_room(self):
        self.replies = [({}, 137, ""), (answer(notes=["the pictures: done coarser"]), 0, "")]
        r = self.run_it(code="x")
        self.assertTrue(r["ok"])
        self.assertIn("done coarser", r["output"])
        first, second = (next(a[a.index("--memory") + 1] for a in [x[0]]) for x in self.said)
        self.assertEqual((first, second), ("2048m", "3072m"))
        self.assertEqual([x[1]["light"] for x in self.said], [False, True])
        self.said.clear()
        self.replies = [({}, 137, "")]
        r = self.run_it(code="x")
        self.assertFalse(r["ok"])
        self.assertIn("Make it simpler", r["output"])
        self.assertEqual(len(self.said), 2)

    def test_a_small_docker_machine_gets_a_smaller_box(self):
        with mock.patch.object(cad, "vm_mb", lambda: 1900):
            self.run_it(code="x")
        self.assertIn("1200m", self.said[0][0])

    def test_the_box_is_locked(self):
        self.run_it(code="x")
        a = " ".join(self.said[0][0])
        for want in ("--network none", "--cap-drop ALL", "no-new-privileges", "--read-only", "--user 1000:1000", "--pull never", "--pids-limit"):
            self.assertIn(want, a)
        self.assertNotRegex(a, r"(^| )(-v|--volume|--mount|--privileged)( |$)")

    def test_what_is_not_expected_never_comes_back(self):
        link = tarfile.TarInfo("view.png")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        got = cad.take(tar({"info.json": b"{}", "../evil": b"x", "other.txt": b"x"}, [link]))
        self.assertEqual(got, {"info.json": b"{}"})
        self.assertEqual(cad.take(b"no tar at all"), {})

    def test_the_words_for_the_model(self):
        self.assertIn("NOT a valid shape: lid", cad.report({**INFO, "invalid": ["lid"]}))
        self.assertNotIn("5,607", cad.report({**INFO, "invalid": ["lid"]}))
        self.assertIn("they don't touch", cad.report({**INFO, "solids": 2}))
        self.assertIn("NOT closed", cad.report({"mesh": True, "size": [1, 1, 1], "low": [0, 0, 0], "triangles": 4, "open_edges": 3, "area": 1}))
        self.assertIn("a and b (304 mm3)", cad.report({**INFO, "overlaps": [["a", "b", 304.0]]}))

    def test_only_the_newest_are_kept_and_nothing_else_is_touched(self):
        k = cad.Kept(self.data)
        k.base.mkdir(parents=True)
        (k.base / "mine").mkdir()
        with mock.patch.object(cad, "KEEP", 3):
            ids = [k.add({"model.ply": b"x"}, "a") for _ in range(5)]
        self.assertTrue((k.base / "mine").is_dir())
        self.assertEqual(sum(bool(k.folder(i)) for i in ids), 3)
        self.assertTrue(k.folder(ids[-1]))

    def test_a_step_file_is_drawn_once(self):
        f = self.dir / "a.step"
        f.write_bytes(b"ISO")
        a, b = cad.drawn(f, self.data), cad.drawn(f, self.data)
        self.assertEqual((a, a.read_bytes(), len(self.said)), (b, b"ply", 1))
        self.assertEqual(showfiles.kind_of("x.STEP"), "cad")

    def test_stop(self):
        with mock.patch.object(cad, "_talk", side_effect=cad.CadError("stopped by the person")):
            self.assertIn("stopped by the person", self.run_it(code="x")["output"])


class Kit(unittest.TestCase):
    def test_packages_are_pinned_and_come_from_pypi(self):
        self.assertEqual(len({p[0] for p in cad.PACKAGES}), len(cad.PACKAGES))
        for name, version, by, path, size, sha in cad.PACKAGES:
            self.assertRegex(sha, r"^[0-9a-f]{64}$")
            self.assertTrue(path.endswith(".whl") and version in path and size > 1000 and by, name)
            self.assertRegex(path, r"^[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{60}/")
        self.assertIn(f"FROM {browserkit.IMAGE}", cad.DOCKERFILE)
        self.assertIn("--no-index", cad.DOCKERFILE)

    def test_a_kit_that_does_not_work_is_never_used(self):
        with tempfile.TemporaryDirectory() as d:
            calls = []

            def docker(*a, timeout=60, stdin=None):
                calls.append(a)
                out = b"amd64" if a[0] == "version" else b"Docker Desktop | linux" if a[0] == "info" else b""
                return mock.Mock(returncode=0, stdout=out, stderr=b"ImportError: libGL.so.1")
            web = mock.Mock(installed=lambda *a, **k: True)
            kit = cad.CadKit(web, Path(d), docker=docker)
            with mock.patch.object(browserkit, "fetch", lambda *a: b"wheel"), mock.patch.object(cad, "is_vm", lambda s: True), \
                    self.assertRaisesRegex(browserkit.KitError, "libGL"):
                kit._make(lambda s: None, None)
            self.assertFalse([a for a in calls if a[0] == "tag"])
            self.assertEqual(list(Path(d).glob("cad-setup-*")), [])


def there() -> bool:
    r = sandbox._exec(sandbox.DOCKER + ["image", "inspect", cad.IMAGE], timeout=15) if sandbox.DOCKER else None
    return r is not None and r.returncode == 0


@unittest.skipUnless(there(), "the CAD tools aren't installed here")
class RealBox(unittest.TestCase):
    """In the real box: numbers worked out by hand."""

    @classmethod
    def setUpClass(cls):
        cls.part = cad.make({"code": 'result = cq.Workplane().box(40, 30, 5).faces(">Z").workplane().hole(10)\nprint("hi")', "views": ["iso", "top"]},
                            None, ["a.step", "a.stl", "a.dxf"])

    def test_measures_pictures_and_files(self):
        made, files = self.part
        info = json.loads(files["info.json"])
        self.assertEqual(info["size"], [40, 30, 5])
        self.assertAlmostEqual(info["volume"], 40 * 30 * 5 - 3.14159265 * 25 * 5, 2)
        self.assertEqual([(h["d"], h["deep"], h["axis"], h["inside"]) for h in info["round"]], [(10, 5, "z", True)])
        self.assertEqual((info["printed"], info["notes"]), ("hi\n", []))
        self.assertTrue(files["view.png"].startswith(b"\x89PNG") and files["model.ply"].startswith(b"ply"))
        self.assertTrue(made["step"].startswith(b"ISO-10303-21") and len(made["stl"]) > 84 and b"SECTION" in made["dxf"])

    def test_a_saved_file_can_be_changed_and_cut_open(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.step"
            f.write_bytes(self.part[0]["step"])
            _, files = cad.make({"path": "x", "code": "result = part.union(cq.Workplane().box(10, 10, 20).translate((15, 0, 10)))", "section": "y", "views": ["front"]}, f, [])
            info = json.loads(files["info.json"])
            self.assertEqual((info["size"][2], info["solids"], info["section"]), (22.5, 1, "y=0"))
            g = Path(d) / "a.stl"
            g.write_bytes(self.part[0]["stl"])
            mesh = json.loads(cad.make({"views": ["iso"]}, g, [])[1]["info.json"])
            self.assertEqual((mesh["open_edges"], mesh["size"]), (0, [40, 30, 5]))

    def test_a_hollowed_part_is_saved_as_a_solid(self):
        made, _ = cad.make({"code": 'result = cq.Workplane().box(80, 50, 30).faces(">Z").shell(-2)', "views": []}, None, ["a.step"])
        self.assertIn(b"MANIFOLD_SOLID_BREP", made["step"])

    def test_mistakes_are_named_with_their_line(self):
        for code, want in (("x = 1\nresult = cq.Workplane().bxo(1, 1, 1)", "line 2"), ("x = 1", "left no shape"), ("result = (", "line 1")):
            with self.assertRaisesRegex(cad.CadError, want):
                cad.make({"code": code}, None, [])

    def test_the_script_reaches_nothing(self):
        code = ("import os, socket\ns = socket.socket(); s.settimeout(2)\ntry:\n    s.connect(('1.1.1.1', 443)); print('OUT')\nexcept OSError: print('no net')\n"
                "print([x for x in ('/work', '/host', '/mnt/c', '/run/docker.sock') if os.path.exists(x)])\n"
                "try:\n    open('/etc/x', 'w'); print('WROTE')\nexcept OSError: print('read only')\nresult = cq.Workplane().box(1, 1, 1)")
        said = json.loads(cad.make({"code": code, "views": []}, None, [])[1]["info.json"])["printed"]
        self.assertEqual(said, "no net\n[]\nread only\n")

    def test_too_much_memory_is_said_in_words(self):
        with mock.patch.object(cad, "MEMORY", 900), mock.patch.object(cad, "MORE", 950), self.assertRaisesRegex(cad.CadError, "Make it simpler"):
            cad.make({"code": "x = bytearray(2 * 10**9)\nresult = cq.Workplane().box(1, 1, 1)"}, None, [])


class Lab(unittest.TestCase):
    def test_only_a_test_in_the_cad_image_has_the_tool(self):
        import boxtools
        names = lambda **k: [d["function"]["name"] for d in boxtools.definitions(**k)]  # noqa: E731
        self.assertNotIn("cad", names())
        self.assertIn("cad", names(image="@cad"))
        self.assertIn("cad", names(image=cad.IMAGE))
        self.assertEqual(labpack.image("@cad")[0], cad.IMAGE)
        self.assertNotRegex(json.dumps(boxtools.definitions(image="@cad")), re.compile("asks the person|shared folders"))


if __name__ == "__main__":
    unittest.main()
