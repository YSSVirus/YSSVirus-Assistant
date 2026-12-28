"""installer/install.ps1 end to end in test mode (YSS_INSTALL_TEST: a throwaway folder, no icons, no Apps &
features entry), with a small payload whose aictl.py only records what it was asked.

Checks the progress lines the Setup window reads, the restart-and-carry-on path (exit 3010, the resume file and
nothing that starts at sign-in, then -Resume finishing and cleaning up) and -Detect. The window itself
(setup-gui.ps1) is clicked through by hand: installer/README.md. Windows only.

Clean: none of Setup's files (nor aictl's setup code) use what antivirus programs flag in installers (hidden
PowerShell windows, -ExecutionPolicy Bypass, -EncodedCommand, -Verb RunAs, startup entries, scheduled tasks,
self-deleting cmd lines). That part runs everywhere.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "installer"
TEST_KEY = r"HKCU:\Software\YSSVirusAssistantTest"

STUB = r'''import json, os, sys
from pathlib import Path
here = Path(__file__).resolve().parent
log = here.parent.parent.parent / "calls.txt"
with open(log, "a", encoding="utf-8") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
if sys.argv[1:2] == ["where"]:
    home = json.loads((here / "install.json").read_text(encoding="utf-8"))["home"]
    Path(home, "config.toml").write_text("", encoding="utf-8")
    print("Data:", home)
'''


def powershell(*args, env=None, timeout=120):
    return subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "RemoteSigned", *args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=timeout)


@unittest.skipUnless(os.name == "nt", "Windows installer")
class InstallScript(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        self.addCleanup(powershell, "-Command", f"Remove-Item '{TEST_KEY}' -Recurse -ErrorAction SilentlyContinue")
        self.pkg = self.d / "pkg"
        self.pkg.mkdir()
        for f in ("install.ps1", "setup-gui.ps1"):
            shutil.copy(INSTALLER / f, self.pkg / f)
        # a payload: a real python.exe (with its DLLs, running the base install via PYTHONHOME) and a stub aictl
        base = Path(sys.base_prefix)
        with zipfile.ZipFile(self.pkg / "payload.zip", "w") as z:
            for f in base.glob("*.exe"):
                if f.name.lower() in ("python.exe", "pythonw.exe"):
                    z.write(f, f"python/{f.name}")
            for f in base.glob("*.dll"):
                z.write(f, f"python/{f.name}")
            z.writestr("app/aictl.py", STUB)
            z.writestr("version.txt", "test\n")
            for f in ("install.ps1", "setup-gui.ps1"):
                z.write(INSTALLER / f, f"setup/{f}")
        self.root = self.d / "root"
        self.env = dict(os.environ, YSS_INSTALL_ROOT=str(self.root), YSS_INSTALL_TEST="1", PYTHONHOME=str(base))
        self.env.pop("YSS_INSTALL_FAKE_RESTART", None)

    def install(self, *args, **env):
        return powershell("-File", str(self.pkg / "install.ps1"), *args, env=dict(self.env, **env))

    def calls(self):
        p = self.d / "root" / "calls.txt"
        return p.read_text(encoding="utf-8").splitlines() if p.exists() else []

    def steps(self, out):
        return [line.split(" ", 3)[1:3] for line in out.splitlines() if line.startswith("##step ")]

    def test_install_with_progress_lines(self):
        r = self.install("-Gui", "-DataMode", "Fresh", "-Docker", "No", "-WindowsSandbox", "No")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(["program", "ok"], self.steps(r.stdout))
        self.assertIn(["data", "ok"], self.steps(r.stdout))
        self.assertIn(["wsb", "skip"], self.steps(r.stdout))
        self.assertFalse([c for c in self.calls() if c.startswith("software")], "nothing extra unless it was chosen, and no question about it")
        self.assertTrue(r.stdout.rstrip().endswith("##done"), r.stdout[-300:])
        prog = self.root / "Programs" / "YSSLabs"
        self.assertEqual(json.loads((prog / "app" / "install.json").read_text())["home"], str(self.root / "YSSLabs"))
        self.assertTrue((prog / "setup" / "setup-gui.ps1").exists(), "Setup must stay in the program to carry on after a restart")
        self.assertIn("where", self.calls())
        self.assertFalse(any(c.startswith("shortcuts") for c in self.calls()), "no icons in test mode")

    def part(self, run, code=0):
        """install.ps1's own Select-Software and Invoke-Software, with a stand-in for `ai software setup`: (output, what was run)."""
        import re
        text = (INSTALLER / "install.ps1").read_text(encoding="utf-8-sig")
        fns = "\n".join([re.search(r"(?m)^\$EXTRAS = .*$", text).group(0)] + [re.search(rf"(?ms)^function {n}\(.*?^}}", text).group(0) for n in ("Select-Software", "Invoke-Software")])
        ran = self.d / "ran.txt"
        ran.unlink(missing_ok=True)
        fake = self.d / "ai.py"
        fake.write_text(f"import sys\nopen(r'{ran}', 'a').write(' '.join(sys.argv[1:]) + ';')\nprint('Downloading: 5 of 543 MB')\nsys.exit({code})\n", encoding="utf-8")
        ps = self.d / "g.ps1"
        ps.write_text(f"$ErrorActionPreference = 'Stop'; $isTest = $false; $py = '{sys.executable}'; $ai = '{fake}'\n"
                      f"function Step($i, $s, $t) {{ Write-Host \"##step $i $s $t\" }}\n{fns}\n$r = @({run})\nWrite-Host \"RETURNED $($r -join ',')\"\n", encoding="utf-8")
        r = powershell("-File", str(ps))
        return r.stdout + r.stderr, ran.read_text() if ran.exists() else ""

    def test_which_extra_tools(self):
        for names, want in (("cad, GHIDRA", "browser,cad,ghidra"), ("speak,listen", "listen,speak"), ("None", ""), ("", ""), ("media", "browser,media")):
            self.assertIn(f"RETURNED {want}\n", self.part(f"Select-Software '{names}'")[0].replace("\r", ""), names)
        out = self.part("Select-Software 'cad,rm'")[0]
        self.assertIn("no extra tool called rm", " ".join(out.split()))
        self.assertNotIn("RETURNED", out)

    def test_extra_tool_step(self):
        out, ran = self.part("Invoke-Software 'cad' 'ok'")
        self.assertEqual(ran, "software setup cad --yes;")
        self.assertIn("5 of 543 MB", out, "its progress is shown")
        self.assertIn(["cad", "ok"], self.steps(out))
        self.assertIn("RETURNED ok", out)
        out, ran = self.part("Invoke-Software 'ghidra' 'restart'")   # Docker comes first; the window finishes it after the restart
        self.assertEqual(ran, "")
        self.assertIn("RETURNED restart", out)
        out, ran = self.part("Invoke-Software 'cad' 'skip'")
        self.assertEqual((ran, ["cad", "skip"] in self.steps(out)), ("", True))
        for docker in ("skip", "restart"):   # voice needs no Docker
            self.assertEqual(self.part(f"Invoke-Software 'listen' '{docker}'")[1], "software setup listen --yes;")
        self.assertIn(["cad", "warn"], self.steps(self.part("Invoke-Software 'cad' 'warn'", code=1)[0]), "a failure never stops the install")

    def test_an_unknown_tool_changes_nothing(self):
        r = self.install("-Gui", "-DataMode", "Fresh", "-Docker", "No", "-WindowsSandbox", "No", "-Software", "cadd")
        self.assertEqual(r.returncode, 1)
        self.assertFalse((self.root / "Programs").exists(), "said before anything is installed")

    def test_what_is_here_already(self):
        data = self.root / "YSSLabs"
        app = self.root / "Programs" / "YSSLabs" / "app"
        app.mkdir(parents=True)
        (app / "install.json").write_text(json.dumps({"home": str(data)}), encoding="utf-8")
        (data / "data").mkdir(parents=True)
        (data / "config.toml").write_text("", encoding="utf-8")   # how Setup knows a data folder
        sys.path.insert(0, str(INSTALLER.parent))
        import voice
        v = voice.Voice.__new__(voice.Voice)   # only to ask it where its files are
        v.home, v.dir = data, data / "data/voice"
        for f in (data / "data/cad-kit.json", data / "engine/whisper/b1/Release/whisper-cli.exe", v.model_path(voice.DEFAULT_MODEL),
                  data / "engine/piper/1/piper/piper.exe"):
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("{}")
        r = self.install("-Detect")
        self.assertEqual(json.loads(r.stdout.strip().splitlines()[-1])["software"], ["cad", "listen"], "a voice program without its voice isn't ready")

    def test_restart_then_carry_on(self):
        r = self.install("-Gui", "-DataMode", "Fresh", "-WindowsSandbox", "Yes", YSS_INSTALL_FAKE_RESTART="1")
        self.assertEqual(r.returncode, 3010, r.stdout + r.stderr)
        self.assertIn("##restart to finish turning on Windows Sandbox", r.stdout)
        self.assertIn(["wsb", "wait"], self.steps(r.stdout))
        state = self.root / "YSSLabs" / ".run" / "setup-resume.json"
        self.assertEqual(json.loads(state.read_text())["todo"], {"wsb": True, "open": True})
        self.assertIn("open YSSLabs from its icon", r.stdout)
        self.assertEqual(json.loads(state.read_text())["root"], str(self.root))  # the app passes it on (-Root)
        self.assertTrue(json.loads(state.read_text())["test"])
        # after the restart: the installed copy's own install.ps1 finishes and cleans up
        installed = self.root / "Programs" / "YSSLabs" / "setup" / "install.ps1"
        r2 = powershell("-File", str(installed), "-Resume", "-Gui", env=self.env)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn(["wsb", "ok"], self.steps(r2.stdout))
        self.assertIn(["open", "skip"], self.steps(r2.stdout))  # test mode never opens the app
        self.assertTrue(r2.stdout.rstrip().endswith("##done"))
        self.assertFalse(state.exists())
        # nothing left: a second resume is a no-op
        r3 = powershell("-File", str(installed), "-Resume", env=self.env)
        self.assertEqual(r3.returncode, 0)
        self.assertIn("Nothing left to finish", r3.stdout)

    def test_resume_from_the_app_leaves_opening_to_it(self):
        r = self.install("-Gui", "-DataMode", "Fresh", "-WindowsSandbox", "Yes", YSS_INSTALL_FAKE_RESTART="1")
        self.assertEqual(r.returncode, 3010, r.stdout + r.stderr)
        installed = self.root / "Programs" / "YSSLabs" / "setup" / "install.ps1"
        r2 = powershell("-File", str(installed), "-Resume", "-Gui", "-NoOpen", env=self.env)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn(["open", "ok"], self.steps(r2.stdout))

    def test_a_new_install_drops_an_old_resume_file(self):
        state = self.root / "YSSLabs" / ".run" / "setup-resume.json"
        state.parent.mkdir(parents=True)
        state.write_text('{"todo": {"wsb": true}}', encoding="utf-8")
        r = self.install("-Gui", "-DataMode", "Fresh", "-Docker", "No", "-WindowsSandbox", "No")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(state.exists())

    def test_an_install_from_before_the_new_name_stays_where_it_is(self):
        prog, data = self.root / "Programs" / "YSSVirus Assistant", self.root / "YSSVirus Assistant"
        (prog / "app").mkdir(parents=True)
        (prog / "app" / "install.json").write_text(json.dumps({"home": str(data)}), encoding="utf-8")
        (data / "data").mkdir(parents=True)
        (data / "config.toml").write_text("# mine\n", encoding="utf-8")
        info = json.loads(self.install("-Detect").stdout.strip().splitlines()[-1])
        self.assertEqual((info["prog"], info["data"], info["update"]), (str(prog), str(data), True))
        r = self.install("-Gui", "-DataMode", "Keep", "-Docker", "No", "-WindowsSandbox", "No")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads((prog / "app" / "install.json").read_text())["home"], str(data))
        self.assertTrue((data / "config.toml").exists())
        self.assertFalse((self.root / "Programs" / "YSSLabs").exists(), "one program, not two")

    def test_data_left_by_an_uninstall_before_the_new_name_is_used_again(self):
        data = self.root / "YSSVirus Assistant"
        data.mkdir(parents=True)
        (data / "config.toml").write_text("# mine\n", encoding="utf-8")
        self.assertEqual(json.loads(self.install("-Detect").stdout.strip().splitlines()[-1])["data"], str(data))

    # ---------------------------------------------------------------- updates (v56)
    def prog(self):
        return self.root / "Programs" / "YSSLabs"

    def new_version(self, text):
        src, dst = self.pkg / "payload.zip", self.pkg / "payload2.zip"
        with zipfile.ZipFile(src) as a, zipfile.ZipFile(dst, "w") as b:
            for i in a.infolist():
                b.writestr(i, text if i.filename == "version.txt" else a.read(i))
        dst.replace(src)

    def first_install(self):
        r = self.install("-DataMode", "Fresh", "-Docker", "No", "-WindowsSandbox", "No", "-NoOpen")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_update_swaps_what_is_inside_when_the_folder_itself_is_held(self):
        # what the owner's Setup hit: the top folder refused to be renamed, everything inside it moved fine
        import ctypes
        from ctypes import wintypes
        self.first_install()
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                    wintypes.DWORD, wintypes.HANDLE]
        h = k32.CreateFileW(str(self.prog()), 0x80000000, 0x1 | 0x2, None, 3, 0x02000000, None)  # read, no delete share
        self.assertNotEqual(h, wintypes.HANDLE(-1).value)
        try:
            self.new_version("v2\n")
            r = self.install("-DataMode", "Fresh", "-Docker", "No", "-WindowsSandbox", "No", "-NoOpen", YSS_INSTALL_RETRY_S="1")
        finally:
            k32.CloseHandle(h)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("held open", r.stdout)
        self.assertEqual((self.prog() / "version.txt").read_text().strip(), "v2")
        self.assertTrue((self.prog() / "app" / "aictl.py").exists())
        self.assertFalse(Path(str(self.prog()) + ".new").exists())

    def test_update_names_what_holds_a_file_and_changes_nothing(self):
        self.first_install()
        self.new_version("v2\n")
        with open(self.prog() / "app" / "aictl.py", "rb"):  # Python opens files without delete sharing
            r = self.install("-DataMode", "Fresh", "-Docker", "No", "-WindowsSandbox", "No", "-NoOpen", YSS_INSTALL_RETRY_S="1")
        self.assertNotEqual(r.returncode, 0)
        out = r.stdout + r.stderr
        self.assertIn("still in use", out)
        self.assertIn(f"process {os.getpid()}", out)  # Restart Manager names this test's own Python
        self.assertIn("nothing was changed", " ".join(out.split()))   # PowerShell breaks long lines
        self.assertEqual((self.prog() / "version.txt").read_text().strip(), "test")
        self.assertTrue((self.prog() / "app" / "aictl.py").exists())
        self.assertTrue((self.prog() / "python").exists())
        self.assertFalse(Path(str(self.prog()) + ".new").exists())

    def run_state(self, **state):
        p = self.root / "YSSLabs" / ".run" / "state.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(state), encoding="utf-8")

    def test_update_stops_and_reloads_the_model_that_was_loaded(self):
        self.first_install()
        me = os.getpid()  # alive: stands in for the gateway and the engine
        self.run_state(profile="code", gateway={"pid": me}, engine={"pid": me, "args": ["-c", "65536"]})
        r = self.install("-Gui", "-DataMode", "Fresh", "-Docker", "No", "-WindowsSandbox", "No", "-NoOpen")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = self.calls()
        self.assertIn("stop", calls)
        self.assertIn("start api -p code", calls)
        self.assertLess(calls.index("stop"), calls.index("start api -p code"))
        self.assertIn(["restart", "ok"], self.steps(r.stdout))

    def test_update_starts_only_the_server_when_no_model_was_loaded(self):
        self.first_install()
        self.run_state(profile="code", gateway={"pid": os.getpid()}, engine=None)
        r = self.install("-DataMode", "Fresh", "-Docker", "No", "-WindowsSandbox", "No", "-NoOpen")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("start api --no-load", self.calls())

    def test_update_starts_nothing_that_was_not_running(self):
        self.first_install()
        self.run_state(profile="code", gateway={"pid": 999999}, engine=None)
        r = self.install("-DataMode", "Fresh", "-Docker", "No", "-WindowsSandbox", "No", "-NoOpen")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(any(c.startswith("start") for c in self.calls()))

    def test_setup_never_works_from_inside_the_program_folder(self):
        for f in ("install.ps1", "setup-gui.ps1"):
            self.assertIn("Set-Location -LiteralPath ([IO.Path]::GetTempPath())", (INSTALLER / f).read_text(encoding="utf-8-sig"))
        self.assertIn("-WorkingDirectory ([IO.Path]::GetTempPath())", (INSTALLER / "setup-gui.ps1").read_text(encoding="utf-8-sig"))

    def test_a_test_install_never_closes_the_real_runner_browsers(self):
        # runner browsers live in a temp profile, not under the install: only a real update may count them as its own
        # (2026-12-18: these very tests closed a live answer's runner)
        text = (INSTALLER / "install.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("(-not $isTest -and $_.CommandLine -match 'yss-runner-')", text)
        self.assertEqual(text.count("-match 'yss-runner-'"), 2)  # that one, and Wait-Answers filtering what it returns

    def test_missing_payload_says_so(self):
        (self.pkg / "payload.zip").unlink()
        r = self.install("-Gui", "-DataMode", "Fresh")
        self.assertEqual(r.returncode, 1)
        self.assertIn("##error payload.zip isn't next to install.ps1", r.stdout)

    def test_detect(self):
        r = self.install("-Detect")
        self.assertEqual(r.returncode, 0, r.stderr)
        info = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertIs(info["test"], True)
        self.assertIs(info["update"], False)
        self.assertIsNone(info["found"])  # test mode never picks up the real setup
        self.assertEqual(info["data"], str(self.root / "YSSLabs"))

    def test_scripts_parse(self):
        for f in ("install.ps1", "setup-gui.ps1", "uninstall.ps1", "build.ps1"):
            r = powershell("-Command", "$e = $null; [void][Management.Automation.Language.Parser]::ParseFile("
                           f"'{INSTALLER / f}', [ref]$null, [ref]$e); $e.Count")
            self.assertEqual(r.stdout.strip(), "0", f)

    def test_non_ascii_scripts_have_a_bom(self):
        # Windows PowerShell 5.1 reads a script without a BOM as the ANSI code page
        for f in INSTALLER.glob("*.ps1"):
            raw = f.read_bytes()
            if any(b > 127 for b in raw.removeprefix(b"\xef\xbb\xbf")):
                self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), f.name)


# What antivirus programs read as malware in an installer. Setup's own files must never contain these.
FLAGGED = {
    "hidden window": r"(?i)-w(indowstyle)?\s+hidden",
    "execution policy bypass": r"(?i)executionpolicy\s+bypass|-ep\s+bypass",
    "encoded command": r"(?i)-enc(odedcommand)?\b",
    "run as administrator via Start-Process": r"(?i)-verb\s+runas",
    "startup entry": r"(?i)currentversion\\run|\brunonce\b|\\startup\\",
    "scheduled task": r"(?i)schtasks|register-scheduledtask|new-scheduledtask",
    "self-deleting cmd": r"(?i)rmdir\s+/s|timeout\s+/t",
}
SHIPPED = ["install.ps1", "setup-gui.ps1", "uninstall.ps1", "install.cmd", "setup.iss", "build.ps1"]


class CleanInstaller(unittest.TestCase):
    def test_setup_files_avoid_what_antivirus_flags(self):
        import re
        for f in SHIPPED:
            text = (INSTALLER / f).read_text(encoding="utf-8-sig")
            for what, rx in FLAGGED.items():
                for m in re.finditer(rx, text):
                    line = text[:m.start()].count("\n") + 1
                    self.fail(f"installer/{f}:{line} has a {what}: {m.group(0)!r}")

    def test_aictl_setup_code_avoids_it_too(self):
        import re
        src = (ROOT / "aictl.py").read_text(encoding="utf-8")
        for what in ("hidden window", "encoded command", "run as administrator via Start-Process", "startup entry",
                     "scheduled task"):
            code = "\n".join(line for line in src.splitlines() if not line.lstrip().startswith("#"))
            # docstrings may name what is avoided ("never -EncodedCommand"); calls may not
            hits = [m.group(0) for m in re.finditer(FLAGGED[what], code)
                    if not re.search(r"(?i)(never|no|not)\W+\S*$", code[max(0, m.start() - 12):m.start()])]
            self.assertEqual(hits, [], what)

    def test_the_tools_and_sandbox_avoid_it_too(self):
        import re
        for f in ("tools.py", "sandbox.py", "aictl.py"):
            code = "\n".join(line for line in (ROOT / f).read_text(encoding="utf-8").splitlines()
                             if not line.lstrip().startswith("#"))
            for what in ("hidden window", "execution policy bypass", "encoded command"):
                hits = [m.group(0) for m in re.finditer(FLAGGED[what], code)
                        if not re.search(r"(?i)(never|no|not)\W+\S*$", code[max(0, m.start() - 12):m.start()])]
                self.assertEqual(hits, [], f"{f}: {what}")

    def test_inno_script_runs_the_window_without_admin(self):
        iss = (INSTALLER / "setup.iss").read_text(encoding="utf-8")
        self.assertIn("PrivilegesRequired=lowest", iss)
        self.assertIn("Uninstallable=no", iss)
        self.assertIn("-ExecutionPolicy RemoteSigned", iss)
        self.assertNotIn("[Registry]", iss)
        self.assertNotIn("[Run]", iss)
        # SW_HIDE would also hide the Setup window itself (Windows applies it to the first window)
        self.assertNotIn("SW_HIDE", iss)
        self.assertIn("SW_SHOWMINNOACTIVE", iss)


if __name__ == "__main__":
    unittest.main()
