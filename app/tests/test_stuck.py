"""Loop detection across rounds (stuckCheck in web/js/runaway.js), run with Node when it is installed.

The cases live in stuck_cases.mjs so the same cases can also be run in a browser."""
import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASES = HERE / "stuck_cases.mjs"
RUNAWAY = HERE.parent / "web" / "js" / "runaway.js"


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class StuckCheck(unittest.TestCase):
    def test_cases(self):
        code = (f"import {{ runCases }} from '{CASES.as_uri()}'; import * as R from '{RUNAWAY.as_uri()}';"
                "const f = runCases(R); if (f.length) { console.error(f.join('\\n')); process.exit(1); }")
        r = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)


class Wiring(unittest.TestCase):
    """Without Node: check the pieces are connected the way the cases assume."""

    def test_chat_uses_stuck_check(self):
        chat = (HERE.parent / "web" / "js" / "chat.js").read_text(encoding="utf-8")
        self.assertIn("const MAX_STEPS = 1000;", chat)
        self.assertIn("stuckCheck(m.rounds, stuckFrom)", chat)
        self.assertIn("stuckNotice(stuck)", chat)
        run = RUNAWAY.read_text(encoding="utf-8")
        for name in ("export function stuckCheck", "export function stuckMessage", "export function stuckNotice"):
            self.assertIn(name, run)


if __name__ == "__main__":
    unittest.main()
