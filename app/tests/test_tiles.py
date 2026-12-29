"""The work overview (web/js/tiles.js, v92), run with Node when it is installed.

The cases live in tiles_cases.mjs. Without Node, Wiring checks that the board is really connected in chat.js, Settings
and the offline shell."""
import re
import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASES = HERE / "tiles_cases.mjs"
WEB = HERE.parent / "web"
TILES = WEB / "js" / "tiles.js"


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class TilesCases(unittest.TestCase):
    def test_cases(self):
        code = (f"import {{ runCases }} from '{CASES.as_uri()}'; import * as T from '{TILES.as_uri()}';"
                "const f = runCases(T); if (f.length) { console.error(f.join('\\n')); process.exit(1); }")
        r = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_view_module_loads(self):
        # tileview.js imports ui.js; neither may touch the page when it is only imported
        view = (WEB / "js" / "tileview.js").as_uri()
        r = subprocess.run(["node", "--input-type=module", "-e", f"import('{view}').then((m) => {{ if (typeof m.tileBoard !== 'function') process.exit(1); }})"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)


class Wiring(unittest.TestCase):
    def setUp(self):
        self.chat = (WEB / "js" / "chat.js").read_text(encoding="utf-8")
        self.tiles = TILES.read_text(encoding="utf-8")

    def test_rules_have_no_page(self):
        self.assertNotRegex(self.tiles, r"^\s*import ", "tiles.js must stay importable on its own")
        self.assertNotIn("document.", self.tiles)
        self.assertNotIn("localStorage", self.tiles)

    def test_board_in_every_view(self):
        # saved answers, the answer written here and one running on the AI PC
        self.assertEqual(self.chat.count("newBoard("), 4)  # definition + three views
        self.assertIn("board?.el, steps?.el,", self.chat)
        self.assertIn("live.board = newBoard(", self.chat)
        self.assertIn("V.board = newBoard(", self.chat)
        # the list of steps goes under the board, not above it
        self.assertIn("L.board.el.after(L.steps.el)", self.chat)
        self.assertIn("V.board.el.after(V.steps.el)", self.chat)
        self.assertIn('app.prefs?.tiles === "off"', self.chat)

    def test_setting_and_help(self):
        settings = (WEB / "js" / "settings.js").read_text(encoding="utf-8")
        helps = (WEB / "js" / "helptexts.js").read_text(encoding="utf-8")
        self.assertIn('"Work overview"', settings)
        self.assertIn('"work overview":', helps)

    def test_offline_shell(self):
        sw = (WEB / "sw.js").read_text(encoding="utf-8")
        self.assertIn('"js/tiles.js"', sw)
        self.assertIn('"js/tileview.js"', sw)
        self.assertTrue(re.search(r"yssvirus-shell-v\d+", sw))


if __name__ == "__main__":
    unittest.main()
