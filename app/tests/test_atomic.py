"""Saving a file while another part of the app is reading it (Windows refuses the swap for that moment)."""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import atomic  # noqa: E402


class Swap(unittest.TestCase):
    def test_waits_for_a_reader_and_gives_up_in_the_end(self):
        with tempfile.TemporaryDirectory() as d:
            old, new = Path(d) / "a.toml", Path(d) / "a.tmp"
            old.write_text("old")
            new.write_text("new")
            opened = threading.Event()

            def reader():
                with open(old):
                    opened.set()
                    time.sleep(0.3)
            t = threading.Thread(target=reader)
            t.start()
            opened.wait(5)
            atomic.replace(new, old)
            t.join()
            self.assertEqual(old.read_text(), "new")

        tries = []

        def refused():
            tries.append(1)
            raise PermissionError("in use")
        with self.assertRaises(PermissionError):
            atomic.patient(refused, 0.1)
        self.assertGreater(len(tries), 1)

    def test_other_errors_are_not_retried(self):
        with self.assertRaises(FileNotFoundError):
            atomic.replace("no-such-file", "nowhere")


if __name__ == "__main__":
    unittest.main()
