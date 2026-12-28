"""Requests within one answer stay exact continuations of each other (web/js/chat.js), and append_file's seam.

The request cases (request_cases.mjs) need the page (chat.js reads the DOM and the app context), so they run in a
browser; here Wiring checks that chat.js is built the way those cases assume. Seam tests the append_file line break.
On Qwen4 llama.cpp can only step back to a saved checkpoint, so any change near the end of the previous request
made it re-read ~11k tokens every round (2026-12-18)."""
import re
import tempfile
import unittest
from pathlib import Path

import common  # noqa: F401  (puts the project folder on sys.path)
import tools

HERE = Path(__file__).resolve().parent
CHAT = HERE.parent / "web" / "js" / "chat.js"


class Wiring(unittest.TestCase):
    def setUp(self):
        self.chat = CHAT.read_text(encoding="utf-8")

    def test_newest_round_is_stubbed_too(self):
        self.assertIn("arguments: sentArgs(c) }", self.chat)
        self.assertNotIn("sentArgs(c, full)", self.chat)

    def test_notes_stay_with_their_round(self):
        self.assertIn("c.notesSent == null", self.chat)
        self.assertIn("t += c.notesSent", self.chat)
        self.assertIn("m.askNotes", self.chat)

    def test_packing_is_kept_on_the_answer(self):
        self.assertIn("let pk = m ? packRounds(m, cap0, room, keep)", self.chat)
        self.assertIn("m.pack = p;", self.chat)
        # a new answer starts without the old packing and notes, on this device and in a run on the PC
        self.assertEqual(len(re.findall(r"recall: undefined, project: undefined, words: undefined, \.\.\.PACK_RESET", self.chat)), 2)

    def test_cases_file_covers_prefix(self):
        cases = (HERE / "request_cases.mjs").read_text(encoding="utf-8")
        self.assertIn("is an exact prefix of request", cases)

    def test_clock_text_for_the_model_is_fixed_per_answer(self):
        # v56: the date/hour the model reads is the answer's start, so the hour turning never changes the request
        self.assertIn("const asOf = new Date(m?.started || Date.now());", self.chat)
        self.assertIn("memoryHint(st, asOf)", self.chat)
        tools_js = (CHAT.parent / "tools.js").read_text(encoding="utf-8")
        self.assertIn("export function calendarHint(st, now = new Date())", tools_js)
        self.assertNotIn("const now = new Date();", tools_js.split("export function calendarHint")[1].split("\n}\n")[0])


class Steering(unittest.TestCase):
    """v56: a note sent while an answer works goes in at a safe point and the answer carries on (steer_cases.mjs runs
    the real loop in a browser; these check the wiring it relies on)."""

    def setUp(self):
        self.chat = CHAT.read_text(encoding="utf-8")
        self.main = (CHAT.parent / "main.js").read_text(encoding="utf-8")

    def test_never_cuts_an_action_or_unread_prompt(self):
        cut = self.chat.split("function maybeCut(L) {")[1].split("\n}\n")[0]
        for guard in ("L.inCalls", "L.tool", "L.steerCut", "!L.tFirst"):
            self.assertIn(guard, cut)

    def test_note_goes_after_the_newest_round_as_its_own_turn(self):
        self.assertIn('out.push({ role: "user", content: s.sent || steerText(s) })', self.chat)
        self.assertIn("note.sent = steerText(note);", self.chat)  # frozen once sent
        # the notes for the model go on the newest result even when a note follows it; the question note on the question
        self.assertIn('x.role === "tool" && x.tool_call_id === lastCall.id', self.chat)
        self.assertIn("const qi = notes ? qBase : -1;", self.chat)

    def test_runner_picks_notes_up_and_acknowledges(self):
        self.assertIn("steer_seen: runnerSt.steerSeen", self.chat)
        self.assertIn("steerLocal(s.text, s.at, s.n)", self.chat)
        self.assertIn("runSteer(W.run.id, text)", self.chat)

    def test_enter_steers_and_the_stop_button_stops(self):
        self.assertIn('submit({ button: e.submitter?.id === "send" })', self.main)
        self.assertIn('if (!button && $("#input").value.trim() && canSteer()) { steerNow(); return; }', self.main)
        html = (CHAT.parent.parent / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="steer-btn"', html)

    def test_times_are_stored(self):
        self.assertIn("started: Date.now(), done: undefined", self.chat)
        self.assertIn("m.done = Date.now();", self.chat)
        self.assertIn("c.at = Date.now();", self.chat)
        self.assertIn("at: stepAt", self.chat)
        self.assertIn("setClockZone(st.clock?.offset)", self.main)

    def test_cases_file_covers_it(self):
        cases = (HERE / "steer_cases.mjs").read_text(encoding="utf-8")
        for what in ("while it thinks", "while it writes an action", "while an action runs", "while the engine still reads",
                     "Stop still stops", "the runner page", "the phone watching", "time zone", "is an exact prefix"):
            self.assertIn(what, cases)


class Seam(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.backups = self.dir / "backups"
        self.p = self.dir / "big.txt"

    def append(self, text):
        return tools.write_file(str(self.p), text, self.backups, append=True)

    def test_line_break_added_when_missing(self):
        self.p.write_bytes(b"line one\nline two")
        out = self.append("line three\n")
        self.assertEqual(self.p.read_bytes(), b"line one\nline two\nline three\n")
        self.assertIn("one was added", out)

    def test_nothing_added_when_it_ends_with_one(self):
        self.p.write_bytes(b"line one\n")
        out = self.append("line two\n")
        self.assertEqual(self.p.read_bytes(), b"line one\nline two\n")
        self.assertNotIn("was added", out)

    def test_nothing_added_when_text_starts_with_one(self):
        self.p.write_bytes(b"line one")
        self.append("\nline two")
        self.assertEqual(self.p.read_bytes(), b"line one\nline two")

    def test_empty_file(self):
        self.p.write_bytes(b"")
        self.append("first\n")
        self.assertEqual(self.p.read_bytes(), b"first\n")

    def test_one_line_file_carries_on(self):
        # text added to a single line (17,000 x's, then more) is not split
        self.p.write_bytes(b"xxxx")
        out = self.append("ab\n")
        self.assertEqual(self.p.read_bytes(), b"xxxxab\n")
        self.assertNotIn("was added", out)

    def test_crlf_file(self):
        self.p.write_bytes(b"a\r\nb")
        self.append("c\r\n")
        self.assertEqual(self.p.read_bytes(), b"a\r\nb\r\nc\r\n")


if __name__ == "__main__":
    unittest.main()
