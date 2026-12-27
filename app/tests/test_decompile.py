"""Looking inside programs with Ghidra (decompile.py): installed only from fixed sources after a yes, locked down, never
running the program, and what the model gets to read. No Docker and no internet: stand-ins for both. After changing the
version, the image or YssLook.java, install it once in real Docker and look into a real program."""
import hashlib
import io
import json
import struct
import sys
import tarfile
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import browserkit  # noqa: E402
import decompile  # noqa: E402
import livebrowser  # noqa: E402
import sandbox  # noqa: E402
import schedule  # noqa: E402
import tools  # noqa: E402

INFO = {"format": "Portable Executable (PE)", "language": "x86:LE:64:default", "compiler": "visualstudio:unknown", "base": "0x140000000",
        "functions": 3, "strings": 2, "imports": 1, "libraries": ["KERNEL32.DLL"], "exports": ["entry"], "timed_out": False,
        "blocks": [{"name": ".text", "at": "0x140001000", "size": 4096, "mode": "r-x"}]}
FUNCTIONS = [{"name": "main", "at": "0x140001000", "size": 300, "uses": 1, "thunk": False},
             {"name": "FUN_140001200", "at": "0x140001200", "size": 90, "uses": 2, "thunk": False},
             {"name": "KERNEL32.DLL::CreateFileW", "at": "0x140001300", "size": 6, "uses": 1, "thunk": True}]


def jsonl(items):
    return "".join(json.dumps(x) + "\n" for x in items)


def done(code=0, out=b"", err=b""):
    return types.SimpleNamespace(returncode=code, stdout=out, stderr=err)


VM = b"Docker Desktop | 6.18.58.1-microsoft-standard-WSL2"


def sent_back(path, files):
    """A tar as it comes out of the VM: {name: bytes}, or a ready TarInfo."""
    with tarfile.open(path, "w") as t:
        for name, data in files:
            i = name if isinstance(name, tarfile.TarInfo) else tarfile.TarInfo(name)
            i.size = len(data)
            t.addfile(i, io.BytesIO(data))


class Case(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name).resolve()
        self.data = self.d / "data"
        self.data.mkdir()


class Looks(Case):
    def setUp(self):
        super().setUp()
        self.exe = self.d / "app.exe"
        self.exe.write_bytes(b"MZ made up")
        self.starts, self.asked, self.log, self.broken, self.docker, self.vm, self.volumes = [], [], "", False, [], VM, set()

        def docker(a, timeout=30):
            a = a[len(sandbox.DOCKER):]
            self.docker.append(a)
            if a[:2] == ["volume", "rm"]:
                self.volumes.discard(a[2])
            return done(1 if a[:2] == ["volume", "inspect"] and a[2] not in self.volumes else 0, out=self.vm if a[0] == "info" else b"")
        for name, new in (("ensure_docker", lambda **k: True), ("_exec", docker)):
            p = mock.patch.object(sandbox, name, new)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(decompile, "_start", self.ghidra)
        p.start()
        self.addCleanup(p.stop)

    def ghidra(self, name, volume, args, wants, program, sent, timeout, run_id):
        """What comes back from the VM. What goes in is packed for real."""
        self.starts.append(args)
        self.volumes.add(volume)
        went = io.BytesIO()
        decompile.pack(went, wants, program)
        went.seek(0)
        with tarfile.open(fileobj=went) as t:
            inside = {i.name: t.extractfile(i).read() for i in t if i.isreg()}
        self.assertEqual(inside["script/YssLook.java"], decompile.SCRIPT.read_bytes())
        if self.broken:
            sent_back(sent, [("out/log.txt", self.log.encode())])
            return ""
        files = [("out/log.txt", b"INFO  YSS-LOOK done")]
        if "-import" in args:
            self.assertEqual(inside["program.bin"], self.exe.read_bytes())
            strings = [{"at": "0x1", "text": "can't open \u00e9", "used_by": ["main"]}, {"at": "0x2", "text": "ok", "used_by": []}]
            files += [("out/info.json", json.dumps(INFO).encode()), ("out/functions.jsonl", jsonl(FUNCTIONS).encode()),
                      ("out/strings.jsonl", jsonl(strings).encode()),
                      ("out/imports.jsonl", jsonl([{"library": "KERNEL32.DLL", "name": "CreateFileW", "used_by": ["main"]}]).encode())]
        else:
            self.assertNotIn("program.bin", inside)
        asked = inside["out/request.txt"].decode().split("\n")[:-1]
        self.asked.append(asked)
        files.append(("out/code.jsonl", jsonl([{"want": w, "missing": True} if w == "nope" else
                                               {"want": w, "name": w, "at": "0x9", "size": 5, "calls": ["CreateFileW"], "called_by": [], "code": f"int {w}(void)\n{{\n}}\n"}
                                               for w in asked]).encode()))
        sent_back(sent, files)
        return ""

    def look(self, **a):
        r = tools.run("decompile", {"path": str(self.exe), **a}, data_dir=self.data)
        self.assertTrue(r["ok"], r["output"])
        return r["output"]

    def refused(self, **a):
        r = tools.run("decompile", {"path": str(self.exe), **a}, data_dir=self.data)
        self.assertFalse(r["ok"])
        return r["output"]

    def test_first_look_then_from_what_is_known(self):
        out = self.look()
        for x in ("app.exe: Portable Executable (PE)", "3 functions (1 with a real name)", "KERNEL32.DLL", "Largest functions: main (300 bytes)", "never started"):
            self.assertIn(x, out)
        self.assertNotIn("Note:", out)
        self.assertIn('"can\'t open \u00e9"  <- main', self.look(action="strings", text="OPEN"))
        self.assertIn("KERNEL32.DLL  CreateFileW  <- main", self.look(action="imports"))
        self.assertIn('action="strings"', out)
        self.assertIn("2 texts", self.look(strings=True), "as the real model asked for it")
        self.assertIn("No functions with", self.look(action="functions", text="zzz"))
        self.assertEqual(len(self.starts), 1, "the rest comes from what was kept")
        self.exe.write_bytes(b"MZ another version")
        self.look()
        self.assertEqual(len(self.starts), 2, "a changed file is another program")

    def test_code_is_read_once(self):
        out = self.look(names=["main", "nope", "main"])
        self.assertIn("int main(void)", out)
        self.assertIn("No function nope", out)
        self.assertEqual(self.asked, [["main", "nope"]])
        self.look(action="function", names="main")   # one name as plain text is fine too
        self.look(names=["main", "0x140001200"])
        self.assertEqual(self.asked[1:], [["0x140001200"]])
        self.assertIn("-readOnly", self.starts[1])
        self.assertNotIn("-import", self.starts[1])

    def test_the_copy_goes_and_the_original_stays(self):
        before = self.exe.read_bytes()
        self.look()
        self.assertEqual(self.exe.read_bytes(), before)
        kept = {p.name for p in (self.data / "decompile").rglob("*") if p.is_file()}
        self.assertEqual(kept, {"info.json", "functions.jsonl", "strings.jsonl", "imports.jsonl", "code.jsonl", "known.jsonl"})

    def test_only_in_a_virtual_machine(self):
        for said in (b"Ubuntu 24.04 | 6.8.0-40-generic", b""):
            self.vm = said
            self.assertIn("virtual machine", self.refused())
        self.assertEqual(self.starts, [])
        for said in ("Docker Desktop | 6.18.58.1-microsoft-standard-WSL2", "Docker Desktop | 6.12.0-linuxkit", "Alpine | 5.15-Microsoft"):
            self.assertTrue(decompile.is_vm(said))

    def test_when_docker_was_emptied_it_looks_again(self):
        """Also for the functions it already gave: what is kept here goes with it."""
        self.look(names=["main"])
        self.volumes.clear()
        self.look(names=["main", "other"])
        self.assertIn("-import", self.starts[1])
        self.assertEqual(self.asked[1], ["main", "other"])

    def test_what_comes_back_is_not_trusted(self):
        """Only the known names, only plain files, only up to their size; nothing is written anywhere else."""
        out, sent = self.d / "in" / "out", self.d / "sent.tar"
        out.mkdir(parents=True)
        link = tarfile.TarInfo("out/strings.jsonl")
        link.type, link.linkname = tarfile.SYMTYPE, str(self.exe)
        sent_back(sent, [("out/../../evil.txt", b"x"), ("/evil.txt", b"x"), ("info.json", b"{}"), ("out/evil.exe", b"MZ"), ("out/out/info.json", b"{}"),
                         (link, b""), ("out/known.jsonl", b"{}"), ("out/functions.jsonl", b"ok\n"), ("out/log.txt", b"the log")])
        self.assertEqual(decompile.take(sent, out), "the log")
        self.assertEqual([p.relative_to(self.d).as_posix() for p in (self.d / "in").rglob("*") if p.is_file()], ["in/out/functions.jsonl"])
        self.assertFalse((self.d / "evil.txt").exists())
        with mock.patch.dict(decompile.RESULTS, {"info.json": 0}):
            sent_back(sent, [("out/info.json", b"{}")])
            with self.assertRaisesRegex(decompile.LookError, "more results"):
                decompile.take(sent, out)
        sent_back(sent, [("out/info.json", b"{}"), ("out/strings.jsonl", b"s" * 5000)])
        sent.write_bytes(sent.read_bytes()[:3000])   # cut off: not a finished look
        decompile.take(sent, out)
        self.assertFalse((out / "info.json").exists())

    def test_what_is_asked_never_becomes_an_option(self):
        """Names go in a file. One with a line break would be two; one that looks like an option is just a name."""
        self.look(names=["-deleteProject"])
        self.assertNotIn("-deleteProject", self.starts[0])
        self.assertIn("names", self.refused(names=["a\nb"]))
        self.assertIn("at most", self.refused(names=[f"f{i}" for i in range(decompile.NAMES + 1)]))
        self.assertIn("names is needed", self.refused(action="function"))
        self.assertIn("action must be", self.refused(action="run"))

    def test_a_failure_says_why_and_is_tried_again(self):
        self.broken = True
        for log, says in (("ERROR The AutoImporter could not successfully load\nWARN No load spec found for import file", "doesn't know this kind of file"),
                          ("INFO x\nERROR Abort due to Headless analyzer error: disk", "Abort due to Headless"),
                          ("java.lang.OutOfMemoryError: heap", "too big"), ("", "no reason")):
            self.log = log
            self.assertIn(says, self.refused())
        self.broken = False
        self.look()

    def test_not_installed_downloads_nothing(self):
        calls = []
        with mock.patch.object(sandbox, "_exec", lambda a, timeout=30: calls.append(a) or done(1)):
            self.assertIn(decompile.NOT_INSTALLED, self.refused())
        self.assertFalse([a for a in calls if "pull" in a])
        self.assertEqual(self.starts, [])

    def test_only_files_that_may_be_read(self):
        shared = self.d / "shared"
        shared.mkdir()
        r = tools.run("decompile", {"path": str(self.exe)}, data_dir=self.data, scope=tools.Scope(folders=[str(shared)]))
        self.assertFalse(r["ok"])
        self.assertEqual(self.starts, [])
        self.assertIn("folder", self.refused(path=str(shared)))
        self.assertIn("no such file", self.refused(path=str(shared / "x.exe")))
        with mock.patch.object(decompile, "MAX_MB", 0):
            self.assertIn("too big", self.refused())

    def test_one_at_a_time(self):
        with decompile._one:
            self.assertIn("right now", self.refused())
        self.look()

    def test_long_lists_and_long_code_come_in_parts(self):
        many = [f"line {i}" for i in range(150)]
        first = decompile._page("texts", many, 0, 150, "")
        self.assertIn("150 texts, 1-60:", first)
        self.assertIn("start=60", first)
        last = decompile._page("texts", many, 120, 150, "")
        self.assertTrue(last.endswith("line 149"))
        code = "\n".join(f"x{i} = {i};" for i in range(4000))
        got, start = [], 0
        while True:
            part = decompile.code_text([{"name": "f", "at": "0x1", "size": 1, "calls": [], "called_by": [], "code": code}], start)
            self.assertLess(len(part), tools.OUT_CAP, "never cut in the middle by the general limit")
            got += [x for x in part.split("\n") if x.startswith("x")]
            if "[more:" not in part:
                break
            start = int(part.rsplit("start=", 1)[1].split(";")[0])
        self.assertEqual("\n".join(got), code)

    def test_notes_on_what_it_cant_show(self):
        out = self.data / "o"
        out.mkdir()
        info = {**INFO, "timed_out": True, "blocks": [{"name": "UPX0", "at": "0x1", "size": 1, "mode": "rwx"}]}
        text = decompile.info_text("a.exe", 1, info, out, True)
        for x in (".NET", "packed", "ran out of time"):
            self.assertIn(x, text)

    def test_net_programs_are_recognised(self):
        def pe(magic, clr):
            b = bytearray(1024)
            b[:2] = b"MZ"
            struct.pack_into("<I", b, 0x3C, 128)
            b[128:132] = b"PE\0\0"
            struct.pack_into("<H", b, 152, magic)
            struct.pack_into("<I", b, 152 + (112 if magic == 0x20B else 96) + 14 * 8, clr)
            return bytes(b)
        for data, want in ((pe(0x20B, 8192), True), (pe(0x10B, 8192), True), (pe(0x20B, 0), False), (b"MZ", False), (b"\x7fELF" + bytes(200), False)):
            self.exe.write_bytes(data)
            self.assertEqual(decompile.dotnet(self.exe), want)

    def test_only_its_own_oldest_results_make_room(self):
        base = self.data / "decompile"
        self.look()
        other = base / "my notes"
        other.mkdir()
        with mock.patch.object(decompile, "KEEP", 1):
            self.exe.write_bytes(b"MZ 2")
            first = next(d for d in base.iterdir() if d.name != "my notes")
            import os
            os.utime(first, (1, 1))
            self.look()
        self.assertFalse(first.exists())
        self.assertNotIn(decompile.VOLUME + first.name, self.volumes, "Ghidra's files on it in the VM go too")
        self.assertEqual(len(self.volumes), 1)
        self.assertTrue(other.exists())


class Locked(unittest.TestCase):
    def test_the_container(self):
        a = decompile.argv("n", "yss-look-x", "-import", "/var/tmp/program.bin")
        for x in ("--rm", "--read-only", "--init"):
            self.assertIn(x, a)
        for k, v in (("--network", "none"), ("--cap-drop", "ALL"), ("--security-opt", "no-new-privileges"), ("--user", "1000:1000"), ("--pull", "never"),
                     ("-v", "yss-look-x:/var/tmp")):
            self.assertEqual(a[a.index(k) + 1], v)
        self.assertEqual(sum(x in ("-v", "--volume", "--mount") for x in a), 1, "a volume in the VM; no folder of this PC")
        self.assertEqual(a[a.index(decompile.IMAGE) + 1:][:4], ["bash", "-c", decompile.INSIDE, "look"])

    def test_java_can_write_its_settings(self):
        """Java takes the home folder from the system's list of users, which is read-only here (found in the real one)."""
        self.assertIn("JAVA_TOOL_OPTIONS=-Duser.home=/tmp", decompile.LOCKED)

    def test_the_script_overrides_nothing_of_ghidras(self):
        """`find(String)` is final in Ghidra's own class: the script then doesn't compile, and only the real one says so."""
        self.assertNotRegex(decompile.SCRIPT.read_text(encoding="utf-8"), r"\bfind\(String")

    def test_how_the_tool_stands_in_the_app(self):
        self.assertIn("decompile", tools.ON_CALL)
        self.assertFalse(tools.needs_approval("decompile", {}))
        self.assertIn("decompile", schedule.NEVER)
        self.assertIn("decompile", tools.GROUPS["Sandbox"])
        self.assertTrue(decompile.SCRIPT.is_file())


class Kit(Case):
    def setUp(self):
        super().setUp()
        self.calls, self.fail, self.there, self.probe, self.vm = [], (), False, b"YSS-OK ghidra\n", VM
        self.zip = b"zip" * 1000
        for k, v in (("SIZE", len(self.zip)), ("SHA", hashlib.sha256(self.zip).hexdigest())):
            p = mock.patch.object(decompile, k, v)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(decompile.shutil, "disk_usage", side_effect=lambda p: types.SimpleNamespace(free=2**40 if Path(p).is_dir() else 0))
        p.start()
        self.addCleanup(p.stop)
        self.sent = self.zip

    def docker(self, *a, timeout=0, stdin=None):
        self.calls.append(a)
        if a[0] == "info":
            return done(out=self.vm)
        if a[0] == "version":
            return done(out=b"amd64")
        if a[:2] == ("image", "inspect"):
            return done(0 if self.there else 1)
        if a[0] == "build":
            self.assertIn("none", a)
            self.assertEqual(sorted(p.name for p in Path(a[-1]).iterdir()), ["Dockerfile", decompile.ZIP], "nothing else of this PC goes in")
        if a[0] == "tag":
            self.there = True
        return done(1 if a[0] in self.fail else 0, out=self.probe if a[0] == "run" else b"", err=b"docker said no")

    def kit(self):
        return decompile.GhidraKit(self.data, docker=self.docker, opener=lambda url, timeout=0: self.opened(url))

    def opened(self, url):
        self.assertEqual(url, decompile.URL)
        return io.BytesIO(self.sent)

    def left(self):
        return [p.name for p in self.data.iterdir() if p.name.startswith("ghidra-setup")]

    def test_installs_checked_files(self):
        k = self.kit()
        k.install()
        self.assertTrue(k.installed())
        self.assertIn(("pull", decompile.JAVA), self.calls)
        run = next(a for a in self.calls if a[0] == "run")
        self.assertIn("none", run)
        self.assertNotIn("-v", run)
        self.assertEqual(self.left(), [])

    def test_a_wrong_download_isnt_used(self):
        for bad in (self.zip[:-1] + b"x", self.zip[:-5], self.zip + b"more"):
            self.sent, self.calls = bad, []
            with self.assertRaisesRegex(browserkit.KitError, "expected checksum"):
                self.kit().install()
            self.assertFalse([a for a in self.calls if a[0] in ("build", "pull", "tag")])
            self.assertEqual(self.left(), [])

    def test_one_that_doesnt_work_isnt_used(self):
        self.probe = b"ERROR Failed to find a supported JDK."
        with self.assertRaisesRegex(browserkit.KitError, "supported JDK"):
            self.kit().install()
        self.assertFalse(self.there)
        self.assertEqual([a[2].split(":")[1][:3] for a in self.calls if a[:2] == ("image", "rm")], ["new"])
        self.assertEqual(self.left(), [])

    def test_no_room_or_another_processor(self):
        with mock.patch.object(decompile.shutil, "disk_usage", return_value=types.SimpleNamespace(free=2**30)):
            with self.assertRaisesRegex(browserkit.KitError, "5 GB"):
                self.kit().install()

    def test_downloads_nothing_without_a_virtual_machine(self):
        self.vm = b"Ubuntu 24.04 | 6.8.0-40-generic"
        with self.assertRaisesRegex(browserkit.KitError, "virtual machine"):
            self.kit().install()
        self.assertFalse([a for a in self.calls if a[0] in ("pull", "build", "run")])

    def test_the_command_the_installer_uses(self):
        import common
        import browser
        said = []
        cfg = {"_path": str(self.d / "config.toml"), "server": {"data_dir": str(self.data)}}
        with mock.patch.object(common.aictl, "apply_web_sandbox"), mock.patch.object(common.aictl, "start_docker", return_value=True), \
                mock.patch.object(browser, "_d", self.docker), mock.patch("builtins.print", lambda *a, **k: said.append(" ".join(map(str, a)))), \
                mock.patch.object(decompile.GhidraKit, "_download", lambda k, dest, step, stop: dest.write_bytes(b"zip")):
            with mock.patch.object(common.aictl, "ask", return_value=False) as ask:
                common.aictl.cmd_ghidra(cfg, "setup")
                self.assertIn("checksum", ask.call_args[0][0])
            self.assertFalse(self.there, "a no downloads nothing")
            self.data.rmdir()   # a new PC: the app never ran
            common.aictl.cmd_ghidra(cfg, "setup", True)
            self.assertTrue(self.there)
            self.assertIn("Ghidra is installed.", said)
            common.aictl.cmd_ghidra(cfg, "setup", True)
            self.assertIn("already", said[-1])
        with mock.patch.object(common.aictl, "apply_web_sandbox"), mock.patch.object(common.aictl, "start_docker", return_value=False):
            with self.assertRaisesRegex(common.aictl.AiError, "need Docker"):
                common.aictl.cmd_ghidra(cfg, "setup", True)

    def test_every_source_is_fixed(self):
        self.assertRegex(decompile.JAVA, r"@sha256:[0-9a-f]{64}$")
        self.assertTrue(decompile.URL.startswith("https://github.com/NationalSecurityAgency/ghidra/releases/download/"))
        text = " ".join(decompile.GhidraKit(self.data).question())
        for x in ("github.com", "Docker Hub", "checksum"):
            self.assertIn(x, text)
        self.assertNotIn("latest", decompile.DOCKERFILE)

    def test_the_app_asks_before_it_is_installed(self):
        live = livebrowser.Live(self.data)
        with mock.patch.object(sandbox, "status", return_value={"linux": {"ok": True}}):
            with mock.patch.object(live.ghidra, "installed", return_value=False):
                self.assertEqual(live.needs_install("decompile", {"path": "x"}, "ann", "c1"), "ghidra")
            with mock.patch.object(live.ghidra, "installed", return_value=True):
                self.assertEqual(live.needs_install("decompile", {"path": "x"}, "ann", "c1"), "")
        with mock.patch.object(sandbox, "ensure_docker", lambda **k: True), \
                mock.patch.object(live.ghidra, "install") as mine, mock.patch.object(live.kit, "install") as other:
            self.assertEqual(live.install("r", "ghidra"), "")
        self.assertEqual((mine.call_count, other.call_count), (1, 0), "a yes to one never installs the other")


if __name__ == "__main__":
    unittest.main()
