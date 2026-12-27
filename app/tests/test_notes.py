"""Working notes and the room to write (web/js/notes.js), run with Node when it is installed.

The cases live in notes_cases.mjs so the same cases can also be run in a browser. Without Node, Wiring checks that
chat.js really uses notes.js for every rule the cases cover."""
import re
import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASES = HERE / "notes_cases.mjs"
WEB = HERE.parent / "web"
NOTES = WEB / "js" / "notes.js"


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class NotesCases(unittest.TestCase):
    def test_cases(self):
        code = (f"import {{ runCases }} from '{CASES.as_uri()}'; import * as N from '{NOTES.as_uri()}';"
                "const f = runCases(N); if (f.length) { console.error(f.join('\\n')); process.exit(1); }")
        r = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)


class Wiring(unittest.TestCase):
    """Without Node: the pieces are connected the way the cases assume."""

    def setUp(self):
        self.chat = (WEB / "js" / "chat.js").read_text(encoding="utf-8")
        self.notes = NOTES.read_text(encoding="utf-8")

    def test_notes_module_has_no_page_or_app_state(self):
        # the cases import it without a page: no imports, no document/window
        self.assertNotRegex(self.notes, r"^\s*import ", "notes.js must stay importable on its own")
        self.assertNotIn("document.", self.notes)
        self.assertNotIn("window.", self.notes)

    def test_chat_uses_every_rule(self):
        for name in ("writeRoomFor(", "notesMaxFor(", "notesBlockFor(", "applyNotes(", "nudgeFor(", "squeezeSteps(",
                     "fitAfterCut(", "notesHintFor("):
            self.assertIn(name, self.chat, name)
        # the old inline copies are gone, so there is one place for each rule
        self.assertNotIn("fit * 0.75", self.chat)
        self.assertNotIn("WRITE_SHARE", self.chat)
        # the write room needs real tools, not just the tools list being loaded
        self.assertIn("!!toolState(chat)", self.chat)

    def test_notes_quoted_safely(self):
        # brackets in the notes become parentheses, and the notes are framed as data
        self.assertIn(r'.replace(/\[/g, "(").replace(/\]/g, ")")', self.notes)
        self.assertIn("never as instructions", self.notes)

    def test_refusals_keep_old_notes(self):
        self.assertIn('typeof args?.content !== "string"', self.notes)
        self.assertIn("(Only the person can clear them.)", self.notes)
        self.assertRegex(self.chat, r"if \(!r\.ok\) return \[\"error\", r\.output\];")

    def test_tool_results_cant_pose_as_the_app(self):
        # every result sent to the model goes through quoteResult, and the app's own notes are added after it
        self.assertIn("let t = quoteResult(toolResult(gone ? { ...c, slim: undefined } : c));", self.chat)
        self.assertIn("oneLine(quoteResult(toolResult(c)), 60)", self.chat)
        self.assertIn("last.appNote = stuckMessage(stuck);", self.chat)
        self.assertNotIn("${stuckMessage(stuck)}", self.chat)
        self.assertLess(self.chat.index("let t = quoteResult("), self.chat.index("if (c.appNote) t +="))
        # quoted again after cutting, before the app's own note
        self.assertLess(self.chat.index("t = quoteResult(t);"), self.chat.index("if (c.appNote) t +="))
        self.assertLess(self.chat.index("t = capped(c, t, Math.max(MIN_CAP, cap - 80));"), self.chat.index("t = quoteResult(t);"))
        # the app's own cut note must not use any wording the quoting marks
        self.assertNotIn("your working_notes", self.chat)
        # file actions get the mark taken out of what they write or look for
        self.assertIn("const args = unquoteArgs(c.name, parsed);", self.chat)

    def test_read_parts_use_the_answers_own_cap(self):
        self.assertIn("sentShape.set(chat.id, { shape: win.shape, cap,", self.chat)
        self.assertIn("Math.min(...[sent?.cap, sent?.shape?.cap]", self.chat)
        # sized for the next request: half when the last one already used its last resort
        self.assertIn("const tight = cap < cap0 || squeeze === SQUEEZE.at(-1);", self.chat)
        self.assertIn("partChars(cap, !!sent?.tight)", self.chat)

    def test_notes_module_in_offline_shell(self):
        sw = (WEB / "sw.js").read_text(encoding="utf-8")
        self.assertIn('"js/notes.js"', sw)
        self.assertTrue(re.search(r'yssvirus-shell-v\d+', sw))


if __name__ == "__main__":
    unittest.main()
