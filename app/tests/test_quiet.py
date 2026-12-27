"""No console window ever appears for a program the app starts (Windows)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import aictl  # noqa: E402
import sandbox  # noqa: E402

# asks the child: do I have a console window that can be seen?
SEEN = ("import ctypes as c; w = c.windll.kernel32.GetConsoleWindow(); "
        "print(int(bool(w and c.windll.user32.IsWindowVisible(w))))")


@unittest.skipUnless(os.name == "nt", "Windows only")
class Quiet(unittest.TestCase):
    def ask(self, parent: str, flags: int) -> str:
        """Start a program the way the server is started, and let it start another one."""
        code = f"import sys; sys.path.insert(0, {str(ROOT)!r}); import subprocess\n{parent}\n" \
               f"print(subprocess.run([{sys.executable!r}, '-c', {SEEN!r}], capture_output=True, text=True).stdout.strip())"
        return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, creationflags=flags).stdout.strip()

    def test_the_servers_helpers_have_no_window(self):
        self.assertEqual(self.ask("", aictl.detach_kwargs()["creationflags"]), "0")

    def test_nor_without_any_console(self):
        self.assertEqual(self.ask("import aictl", subprocess.DETACHED_PROCESS), "0")

    def test_a_window_that_was_asked_for_stays(self):
        got = []

        def start(self, *a, **kw):
            got.append(kw["creationflags"])
        real = subprocess.Popen.__init__
        self.assertTrue(subprocess.Popen.yss_quiet)
        i = real.__code__.co_freevars.index("start")
        cell = real.__closure__[i]
        was, cell.cell_contents = cell.cell_contents, start
        try:
            subprocess.Popen(["x"], creationflags=subprocess.CREATE_NEW_CONSOLE)
        finally:
            cell.cell_contents = was
        self.assertEqual(got, [subprocess.CREATE_NEW_CONSOLE])

    def test_alive_and_ended(self):
        p = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
        self.assertTrue(aictl.pid_alive(p.pid))
        p.communicate(b"\n")
        self.assertFalse(aictl.pid_alive(p.pid))   # also while we still hold it
        self.assertFalse(aictl.pid_alive(None))
        self.assertTrue(aictl.pid_alive(4))        # Windows itself: there, but not ours

    def test_processor_name(self):
        self.assertTrue(aictl.cpu_name().strip())


class QuietDocker(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        (self.d / "Docker").mkdir()
        self.store, self.wsl = self.d / "Docker" / "settings-store.json", self.d / ".wslconfig"

    def quiet(self, systems=("docker-desktop",)):
        return sandbox.quiet_docker(self.d, self.d, list(systems))

    def test_only_that_is_changed_once_with_a_backup(self):
        self.store.write_text('{"AutoStart": false, "LicenseTermsVersion": 2}')
        self.wsl.write_text("[wsl2]\nmemory=4GB\n")
        self.assertEqual(self.quiet(), ["dashboard", "wsl window"])
        self.assertEqual(json.loads(self.store.read_text()), {"AutoStart": False, "LicenseTermsVersion": 2, "OpenUIOnStartupDisabled": True})
        self.assertEqual(self.wsl.read_text(), "[wsl2]\nguiApplications=false\nmemory=4GB\n")
        self.assertEqual(len(list(self.d.rglob("*.before-yss-*"))), 2)
        self.assertEqual(self.quiet(), [])

    def test_what_the_person_chose_stays(self):
        self.store.write_text('{"LicenseTermsVersion": 2, "OpenUIOnStartupDisabled": false}')
        self.wsl.write_text("[wsl2]\nguiApplications = true\n")
        self.assertEqual(self.quiet(), [])

    def test_other_linux_systems_keep_their_windows(self):
        self.assertEqual(self.quiet(["docker-desktop", "Ubuntu"]), [])
        self.assertEqual(self.quiet([]), [])
        self.assertFalse(self.wsl.exists())

    def test_first_start_and_broken_files_are_left_alone(self):
        for text in ("{}", "not json", "[1]"):
            self.store.write_text(text)
            self.quiet(["Ubuntu"])
            self.assertEqual(self.store.read_text(), text)

    def test_other_sections_stay(self):
        self.wsl.write_text("[experimental]\nsparseVhd=true\n")
        self.quiet()
        self.assertEqual(self.wsl.read_text(), "[experimental]\nsparseVhd=true\n\n[wsl2]\nguiApplications=false\n")


if __name__ == "__main__":
    unittest.main()
