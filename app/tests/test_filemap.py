"""Finding a place in a big file: the map (filemap.py), and search, read and edit in tools.py that use it."""
from __future__ import annotations

import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from common import Env  # noqa: F401  (sets up sys.path)

import filemap as fm
import tools

PY = '''import os

@cache
def first(a):
    x = a[0]
    return x


class Game:
    def __init__(self):
        self.cam = 0

    async def draw(self, ctx):
        ctx.rotate(self.cam)
        return ctx


if __name__ == "__main__":
    def main():
        pass
'''
JS = '''<div id="menu"></div>
<style>
.a { color: red }
</style>
<script>
// function notThis() {
const Game = {
  cam: { rot: 0 },
  speed: 1,
  a: 1,
  b: 2,
  c: 3,
  d: 4,
  e: 5,
  draw(ctx) {
    if (ctx) {
      ctx.rotate(this.cam.rot);
    } else {
      stop();
    }
  },
  load: async () => {
    const re = /[{]/;
  },
};
export const add = (a, b) => a + b;
function applyCam(x) { return x; }
async function *many() {
  yield "}";
}
</script>
'''


def names(ps):
    return [(p.name, p.first, p.last) for p in ps]


class Maps(unittest.TestCase):
    def test_python(self):
        self.assertEqual(names(fm.parts(PY, "a.py")), [("first", 3, 6), ("Game", 9, 15), ("__init__", 10, 11), ("draw", 13, 15), ("main", 19, 20)])

    def test_python_with_a_mistake_still_has_a_map(self):
        ps = fm.parts(PY.replace("x = a[0]", "x = a[0"), "a.pyw")
        self.assertEqual([n for n, *_ in names(ps)], ["first", "Game", "__init__", "draw", "main"])
        self.assertEqual(names(ps)[1][1:], (9, 15))

    def test_page_with_script(self):
        ps = {p.name: (p.first, p.last) for p in fm.parts(JS, "a.html")}
        self.assertEqual(ps["menu"], (1, 1))
        self.assertEqual(ps["Game"], (7, 25))
        self.assertEqual(ps["draw"], (15, 21))
        self.assertEqual(ps["load"], (22, 24))
        self.assertEqual(ps["add"], (26, 26))
        self.assertEqual(ps["applyCam"], (27, 27))
        self.assertEqual(ps["many"], (28, 30))
        self.assertNotIn("notThis", ps)
        self.assertNotIn("if", ps)

    def test_headings_and_other_files(self):
        self.assertEqual(names(fm.parts("# A\nx\n## B\n```\n# no\n```\n# C\n", "a.md")), [("A", 1, 6), ("B", 3, 6), ("C", 7, 8)])
        self.assertEqual(names(fm.parts("function Get-It {\n  1\n}\n", "a.ps1")), [("Get-It", 1, 3)])
        self.assertEqual(fm.parts("just words\n", "a.txt"), [])
        self.assertEqual(fm.parts("x" * 5_000_000, "a.js"), [])

    def test_find_and_around(self):
        ps = fm.parts(PY, "a.py")
        self.assertEqual([p.first for p in fm.find(ps, "Game.draw()")], [13])
        self.assertEqual([p.first for p in fm.find(ps, "def FIRST")], [3])
        self.assertEqual(fm.find(ps, "Other.draw"), [])
        self.assertEqual(fm.around(ps, 14).name, "draw")
        self.assertEqual(fm.around(ps, 12).name, "Game")
        self.assertIsNone(fm.around(ps, 1))

    def test_a_long_map_is_cut_to_what_matters(self):
        t = "".join(f"class C{i}:\n    def m{i}(self):\n        pass\n" for i in range(400))
        s = fm.show(fm.parts(t, "a.py"))
        self.assertLess(len(s), fm.MAP_CHARS + 200)
        self.assertIn("smaller parts not listed", s)
        self.assertNotIn("m1()", s)

    def test_odd_code_is_quick(self):
        t0 = time.monotonic()
        for ext in ("js", "c", "html", "css", "sh", "ps1", "md", "toml"):
            fm.parts(("a " * 900 + "\n") * 300 + "((((" * 400 + "\n" + "x(" * 900, f"a.{ext}")
        self.assertLess(time.monotonic() - t0, 5)


class Outline(unittest.TestCase):
    """What goes to the page after an action on a file (tools.outline, v74): where its parts are now."""

    def setUp(self):
        self.d = Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.d, True)
        self.f = self.d / "a.py"
        self.f.write_text("".join(f"def f{i}():\n    return {i}\n\n\n" for i in range(4)), encoding="utf-8")
        self.scope = tools.Scope(folders=[str(self.d)])

    def test_the_map_after_a_read_or_a_change(self):
        for name in ("read_file", "write_file", "edit_file", "append_file"):
            o = tools.outline(name, {"path": str(self.f)}, self.scope)
            self.assertEqual(o["path"], str(self.f), name)
            self.assertIn("5-6 f1()", o["map"])
        self.assertIsNone(tools.outline("list_dir", {"path": str(self.f)}, self.scope))

    def test_a_file_that_is_gone(self):
        self.assertIsNone(tools.outline("delete_path", {"path": str(self.f)}, self.scope))   # still there: nothing happened
        self.f.unlink()
        self.assertEqual(tools.outline("delete_path", {"path": str(self.f)}, self.scope), {"path": str(self.f), "gone": True})
        self.assertEqual(tools.outline("move_path", {"source": str(self.f), "destination": "x"}, self.scope), {"path": str(self.f), "gone": True})
        self.assertIsNone(tools.outline("read_file", {"path": str(self.f)}, self.scope))

    def test_nothing_from_outside_and_never_an_error(self):
        other = tools.Scope(folders=[str(self.d / "other")])
        self.assertIsNone(tools.outline("read_file", {"path": str(self.f)}, other))
        self.f.write_text("x = 1\n", encoding="utf-8")
        for args in ({"path": str(self.f)}, {}, {"path": 5}, {"path": ""}, None, {"path": str(self.d)}, {"path": "\0"}):
            self.assertIsNone(tools.outline("read_file", args, self.scope), args)


class Places(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.data = self.d / "data"
        self.f = self.d / "game.py"
        body = PY + "".join(f"\n\ndef part{i}(x):\n    value = x * {i}\n    return value\n" for i in range(300))
        self.f.write_bytes(body.replace("\n", "\r\n").encode())  # a Windows file

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def run_tool(self, tool, **args):
        args.setdefault("path", str(self.f))
        return tools.run(tool, args, data_dir=self.data)

    def test_search_says_where(self):
        o = self.run_tool("search_files", text="CTX.rotate")["output"]
        self.assertIn("14 in draw(): ctx.rotate(self.cam)", o)
        o = self.run_tool("search_files", texts=["x * 7\n", "part12("])["output"]
        self.assertIn("part12()", o)
        o = self.run_tool("search_files", path=str(self.d), pattern="*.py", text="ctx.rotate", context=1)["output"]
        self.assertIn("1 match in 1 file", o)
        self.assertIn("13- ", o)
        self.assertEqual(self.run_tool("search_files", text="nowhere")["output"], f"No match in {self.f}.")

    def test_many_matches_are_counted_not_poured_out(self):
        o = self.run_tool("search_files", text="return value")["output"]
        self.assertIn("300 matches", o)
        self.assertIn("...and 260 more in this file, at lines", o)
        self.assertLess(len(o), tools.OUT_CAP)

    def test_several_lines_of_text(self):
        self.assertIn("13 in draw()", self.run_tool("search_files", text="draw(self, ctx):\n        ctx.rotate")["output"])

    def test_patterns(self):
        self.assertIn("14 in draw()", self.run_tool("search_files", text=r"rotate\(.*cam", regex=True)["output"])
        self.assertIn("valid regular expression", self.run_tool("search_files", text="(", regex=True)["output"])

    def test_a_pattern_that_never_ends_is_stopped(self):
        (self.d / "a.txt").write_text("a" * 60 + "!\n")
        old, tools.REGEX_SECS = tools.REGEX_SECS, 1
        try:
            t0 = time.monotonic()
            r = self.run_tool("search_files", path=str(self.d / "a.txt"), text="(a+)+$", regex=True)
        finally:
            tools.REGEX_SECS = old
        self.assertFalse(r["ok"])
        self.assertIn("takes too long", r["output"])
        self.assertLess(time.monotonic() - t0, 6)

    def test_searching_stays_inside_the_shared_folders(self):
        shared = self.d / "shared"
        shared.mkdir()
        scope = tools.Scope(folders=[shared])
        for tool, args in (("search_files", {"text": "draw"}), ("read_file", {"name": "draw"})):
            r = tools.run(tool, {"path": str(self.f), **args}, data_dir=self.data, scope=scope)
            self.assertFalse(r["ok"])
            self.assertNotIn("rotate", r["output"])
        (shared / "a.py").write_text("x = 1\n")
        r = tools.run("read_file", {"path": str(shared / "a.py"), "parts": [{"start_line": 1}, {"path": str(self.f), "name": "draw"}]},
                      data_dir=self.data, scope=scope)
        self.assertFalse(r["ok"])
        self.assertIn("outside", r)

    def test_a_big_file_starts_with_its_map(self):
        o = self.run_tool("read_file", max_chars=9000)["output"]
        self.assertIn("More: start_line=", o.split("\n")[0])
        self.assertIn("9-15 class Game", o)
        self.assertIn("[End of the map. The file's lines:]\nimport os\n", o)
        self.assertLess(len(o), 9000)
        self.assertNotIn("Map of the file", self.run_tool("read_file", start_line=5, max_chars=9000)["output"])
        self.assertNotIn("Map of the file", self.run_tool("read_file", max_chars=100000)["output"])  # it fits: all of it

    def test_by_name(self):
        o = self.run_tool("read_file", name="Game.draw", max_chars=9000)["output"]
        self.assertIn("showing 13-15) = draw()\n    async def draw(self, ctx):\n", o)
        self.assertNotIn("More:", o)
        self.assertIn("Close: draw", self.run_tool("read_file", name="drow")["output"])

    def test_several_places_share_one_size(self):
        o = self.run_tool("read_file", parts=[{"name": "draw"}, {"start_line": 1, "max_lines": 2}, {"name": "gone"}], max_chars=5000)["output"]
        self.assertIn("= draw()", o)
        self.assertIn("showing 1-2", o)
        self.assertIn("no part called 'gone'", o)
        o = self.run_tool("read_file", parts=[{"start_line": 1}] * 9, max_chars=3000)["output"]
        self.assertLess(len(o), 4500)
        self.assertIn("No room left", o)

    def test_the_map_follows_the_file(self):
        self.run_tool("read_file", name="draw")
        self.f.write_text("def fresh():\n    pass\n")
        self.assertIn("= fresh()", self.run_tool("read_file", name="fresh")["output"])

    def test_an_edit_shows_its_result(self):
        r = self.run_tool("edit_file", old_text="        ctx.rotate(self.cam)\n", new_text="        ctx.rotate(-self.cam)\n        ctx.go()\n")
        self.assertTrue(r["ok"], r)
        self.assertIn("No syntax errors.", r["output"])
        self.assertIn("Lines 12-18 are now:", r["output"])
        self.assertIn("        ctx.rotate(-self.cam)\n        ctx.go()\n        return ctx", r["output"])
        self.assertNotIn(b"\n\n", self.f.read_bytes().replace(b"\r\n", b"~"))  # still a Windows file throughout

    def test_several_edits_all_or_none(self):
        before = self.f.read_bytes()
        two = [{"old_text": "return x\n", "new_text": "return x + 1\n"}, {"old_text": "not there at all", "new_text": "y"}]
        r = self.run_tool("edit_file", edits=two)
        self.assertFalse(r["ok"])
        self.assertIn("change 2 of 2", r["output"])
        self.assertEqual(self.f.read_bytes(), before)
        self.assertFalse((self.data / "tool-backups").exists())
        r = self.run_tool("edit_file", edits=[{"old_text": "        return ctx\n", "new_text": "        return ctx, 1\n"},
                                              {"old_text": "    x = a[0]\n", "new_text": "    # one\n    # two\n    x = a[0]\n"}])
        self.assertTrue(r["ok"], r)
        self.assertIn("2 changes.", r["output"])
        self.assertIn("Lines 15-20 are now:", r["output"])  # moved by the change above it
        self.assertEqual(len(list((self.data / "tool-backups").iterdir())), 1)

    def test_text_that_almost_matches_is_shown(self):
        r = self.run_tool("edit_file", old_text="ctx.rotate(self.cam)\nreturn ctx", new_text="x")
        self.assertIn("other spaces at the start or end, are at lines 14-15", r["output"])
        r = self.run_tool("edit_file", old_text="        ctx.rotate(this.cam)\n", new_text="x")
        self.assertIn("closest place is lines 14-14", r["output"])
        self.assertIn("        ctx.rotate(self.cam)", r["output"])
        r = self.run_tool("edit_file", old_text="    return value\n", new_text="x")
        self.assertIn("appears 300 times", r["output"])

    def test_words_in_the_wrong_field_are_still_found(self):
        # both were sent by the real model (v71): a list as text, and the expression as pattern
        p = self.d / "w.py"
        p.write_text("def one():\n    pass\n\n\ndef two():\n    pass\n", encoding="utf-8")
        out = self.run_tool("search_files", path=str(p), text='["def one", "def two"]')["output"]
        self.assertIn("2 matches", out)
        out = self.run_tool("search_files", path=str(p), pattern="def (one|two)", regex=True)["output"]
        self.assertIn("2 matches", out)
        p.write_text('x = ["a", "b"]\n', encoding="utf-8")
        self.assertIn("1 match", self.run_tool("search_files", path=str(p), text='["a", ')["output"])   # not a list: as it is

    def test_syntax_check_says_the_line_and_never_nags_about_unfinished_files(self):
        r = self.run_tool("edit_file", old_text="    x = a[0]\n", new_text="    x = = a[0]\n")
        self.assertTrue(r["ok"])  # only told, never undone
        self.assertIn("SYNTAX ERROR now at line 5", r["output"])
        p = str(self.d / "new.py")
        self.assertNotIn("SYNTAX", self.run_tool("write_file", path=p, content="def a():\n    x = [1,\n")["output"])
        self.assertIn("No syntax errors.", self.run_tool("append_file", path=p, content="         2]\n")["output"])
        self.assertIn("SYNTAX ERROR now at line 1", self.run_tool("write_file", path=p, content="x = = 1\ny = 2\n")["output"])
        self.assertIn("No syntax errors.", self.run_tool("write_file", path=str(self.d / "a.json"), content='{"a": 1}')["output"])


if __name__ == "__main__":
    unittest.main()
