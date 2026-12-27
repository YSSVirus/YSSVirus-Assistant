"""v83: was what the AI changed really tried? The Lab's copy (checked.py) against the cases the page runs too, and open to-dos that
stay in the notes when all of them are written anew (labmemory.py; the page's side is in notes_cases.mjs)."""
import json
import unittest
from pathlib import Path

from common import PROJECT  # noqa: F401  (puts the project on the path)

import checked
import labmemory

CASES = json.loads((Path(__file__).parent / "checked_cases.json").read_text(encoding="utf-8"))


class Tried(unittest.TestCase):
    def test_shared_cases(self):
        self.assertGreater(len(CASES), 20)
        for c in CASES:
            with self.subTest(c["name"]):
                left = checked.untried(c["rounds"])
                self.assertEqual(((left or {}).get("files"), (left or {"why": ""})["why"]), (c["files"], c["why"]))
                self.assertEqual(checked.check_note(left, ["run_app", "browser", "run_sandboxed"]), c["note_full"])
                self.assertEqual(checked.check_note(left, ["run_command", "read_file"]), c["note_box"])


OLD = """## Findings
- main.js uses $('hud').classList.add('show') but CSS has no .show rule for #hud, need to add #hud.show
- the menu works
## To do
- write the README
- [x] load the sounds
- check the pause screen"""


class Todos(unittest.TestCase):
    def rewrite(self, new, limit=9000, **kw):
        return labmemory.apply_notes(OLD, {"mode": "replace", "content": new, **kw}, limit)

    def test_open_ones_stay(self):
        r = self.rewrite("## Goal\n- finish the game\n## To do\n- check the pause screen with sound")
        self.assertIn("no .show rule for #hud", r["text"])
        self.assertIn("- write the README", r["text"])
        self.assertEqual(r["text"].count("pause screen"), 1, "still mentioned: not added again")
        self.assertNotIn("load the sounds", r["text"])
        self.assertNotIn("menu works", r["text"])
        self.assertIn("left out 2 open to-dos", r["output"])
        self.assertEqual(labmemory.split_notes(r["text"])[-1]["title"], "To do")

    def test_taken_out_on_purpose(self):
        r = labmemory.apply_notes(OLD, {"mode": "remove", "section": "To do", "line": "write the README"}, 9000)
        self.assertNotIn("README", r["text"])
        r = self.rewrite("- something else entirely", section="To do")
        self.assertNotIn("README", r["text"], "one section written anew is a choice")

    def test_never_over_the_limit(self):
        new = "x" * 200
        r = self.rewrite(new, limit=240)
        self.assertTrue(r["ok"])
        self.assertLessEqual(len(r["text"]), 240)


if __name__ == "__main__":
    unittest.main()
