"""The Lab's isolated box against real Docker. Skips without Docker or without the box image (never downloads it)."""
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from common import PROJECT  # noqa: F401  (puts the project on sys.path)
import boxtools
import sandbox


def ready() -> str:
    """'' when a real box can start here, else why not."""
    try:
        if not sandbox.status(fresh=True)["linux"]["ok"]:
            return "Docker isn't running"
        r = sandbox._exec(sandbox.DOCKER + ["image", "inspect", sandbox.SETTINGS["image"]], timeout=30)
        return "" if r is not None and r.returncode == 0 else f"no {sandbox.SETTINGS['image']} image here"
    except Exception as e:  # noqa: BLE001
        return f"Docker check failed: {e}"


WHY = ready()


class LostFolder(unittest.TestCase):
    """v84: Docker on Windows can't give a box's user a folder that is more than 16 deep: said at once, not found by the model."""

    def test_too_deep_is_said_before_any_work(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sandbox, "IS_WIN", True):
            work = Path(d).resolve()
            while len(work.parts) - 1 < boxtools.DEEPEST:
                work /= "d"
            boxtools.Box(work)
            with self.assertRaisesRegex(boxtools.BoxError, "17 folders deep"):
                boxtools.Box(work / "d")
            with mock.patch.object(sandbox, "IS_WIN", False):
                boxtools.Box(work / "e")

    def test_a_box_without_its_files_does_not_start(self):
        calls = []

        def docker(argv, timeout=30):
            calls.append(argv[1])
            return subprocess.CompletedProcess(argv, 2 if argv[1] == "exec" else 0, b"", b"")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sandbox, "make_room"), \
                mock.patch.object(sandbox, "status", return_value={"linux": {"ok": True}}), \
                mock.patch.object(sandbox, "DOCKER", ["docker"]), mock.patch.object(sandbox, "_exec", docker):
            box = boxtools.Box(Path(d) / "w")
            with self.assertRaisesRegex(boxtools.BoxDown, "can't reach its files"):
                box.start()
        self.assertEqual((calls.count("run"), calls[-1], box.started), (1, "rm", False), "and nothing is left behind")


class SecondVersion(unittest.TestCase):
    """v84: writing a whole file again is fine; a next part sent with write_file is still refused."""

    def test_new_version_or_next_part(self):
        start = "<?xml version='1.0'?>\n<svg xmlns='http://www.w3.org/2000/svg' width='800' height='600'>\n<title>House</title>\n"
        with tempfile.TemporaryDirectory() as d:
            t = boxtools.BoxTools(boxtools.Box(Path(d) / "w"))
            write = lambda text: t.run("write_file", {"path": "house.svg", "content": text})  # noqa: E731
            read = lambda: (Path(d) / "w" / "house.svg").read_text()  # noqa: E731
            self.assertEqual(write(start + "<rect/>" * 30)["status"], "ok")
            self.assertEqual(write(start + "<circle/>" * 30)["status"], "ok", "a better version of the whole file")
            self.assertIn("<circle/>", read())
            for part in ("<path/>" * 40 + "</svg>", start, "short", start.replace("svg", "sgv") * 3):
                r = write(part)
                self.assertEqual(r["status"], "error", part[:30])
                self.assertIn("append_file", r["output"])
            self.assertIn("<circle/>", read(), "nothing was wiped")


class Pictures(unittest.TestCase):
    """v84: models spent up to 20 minutes trying to look at a picture they can't look at; the box says so at once."""

    def test_a_picture_is_named_as_one_and_the_pc_path_stays_hidden(self):
        with tempfile.TemporaryDirectory() as d:
            work = Path(d) / "work"
            work.mkdir()
            (work / "house.PNG").write_bytes(b"\x89PNG\r\n\x1a\n\0\0")
            (work / "house.svg").write_text("<svg/>", encoding="utf-8")
            (work / "data.bin").write_bytes(b"\0\1\2" * 50)
            t = boxtools.BoxTools(boxtools.Box(work))
            read = lambda n: t.run("read_file", {"path": f"/work/{n}"})  # noqa: E731
            r = read("house.PNG")
            self.assertEqual(r["status"], "error")
            self.assertIn("/work/house.PNG is a picture", r["output"])
            self.assertIn("can't be looked at in this box", r["output"])
            self.assertEqual((read("house.svg")["status"], "<svg/>" in read("house.svg")["output"]), ("ok", True))
            r = read("data.bin")
            self.assertEqual(r["status"], "error")
            self.assertIn("/work/data.bin is a binary file", r["output"])
            self.assertNotIn(str(work), r["output"])


@unittest.skipIf(WHY, WHY)
class RealBox(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "work").mkdir()
        (self.tmp / "work" / "given.txt").write_text("from the test", encoding="utf-8")
        (self.tmp / "outside.txt").write_text("host secret", encoding="utf-8")
        self.box = boxtools.Box(self.tmp / "work")
        self.box.start()

    def tearDown(self):
        self.box.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def sh(self, cmd):
        return self.box.exec(cmd, timeout=30)

    def test_locked_down(self):
        out, code = self.sh("id -u")
        self.assertEqual((out.strip(), code), ("1000", 0), "unprivileged user")
        out, code = self.sh("python3 -c \"import socket; socket.create_connection(('1.1.1.1', 53), 3)\" 2>&1; echo rc=$?")
        self.assertNotIn("rc=0", out, "no network")
        out, _ = self.sh("touch /etc/x 2>&1; echo rc=$?")
        self.assertNotIn("rc=0", out, "read-only root")
        out, code = self.sh("cat /work/given.txt")
        self.assertEqual((out, code), ("from the test", 0))
        out, code = self.sh("echo made > /work/made.txt && ls -A /work")
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted(out.split()), ["given.txt", "made.txt"], "only its own folder is mounted")
        self.assertEqual((self.tmp / "work" / "made.txt").read_text().strip(), "made")
        out, _ = self.sh("ls /work/.. ; cat /work/../outside.txt 2>&1; echo rc=$?")
        self.assertNotIn("host secret", out, "nothing beside the work folder")

    def test_tools_and_removal(self):
        t = boxtools.BoxTools(self.box)
        r = t.run("run_command", {"command": "echo hi > a.txt && cat a.txt"})
        self.assertEqual(r["status"], "ok", r)
        self.assertIn("hi", r["output"])
        self.assertIn("(1 lines)\nhi", t.run("read_file", {"path": "/work/a.txt"})["output"])
        name = self.box.name
        self.box.close()
        r = sandbox._exec(sandbox.DOCKER + ["ps", "-a", "-q", "--filter", f"name={name}"], timeout=30)
        self.assertEqual(sandbox._decode(r.stdout).strip(), "", "container removed")


@unittest.skipIf(WHY, WHY)
class Lighter(unittest.TestCase):
    """v81: nothing runs until it is needed, and nothing in a box can flood this PC."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.told = []
        self.box = boxtools.Box(Path(d.name) / "w", told=lambda **what: self.told.append(what))
        self.addCleanup(self.box.close)

    def sh(self, cmd):
        return self.box.exec(cmd, timeout=60)

    def test_nothing_starts_until_a_command_needs_it(self):
        t = boxtools.BoxTools(self.box)
        self.assertEqual(t.run("write_file", {"path": "a.txt", "content": "hello"})["status"], "ok")
        self.assertIn("/work/a.txt", t.run("search_files", {"path": ".", "text": "hello"})["output"])
        self.assertEqual((self.box.started, self.told), (False, []), "files need no container")
        self.assertEqual(self.sh("cat a.txt")[0].strip(), "hello")
        first = self.sh("nohup sleep 300 >/dev/null 2>&1 & hostname")[0].strip()
        self.box.renew()
        out, _ = self.sh("hostname; cat /proc/[0-9]*/cmdline | tr '\\0' ' '; cat a.txt")
        self.assertNotIn(first, out, "a new one")
        self.assertNotIn("sleep 300", out, "without what the old one left running")
        self.assertIn("hello", out, "with the same files")
        self.assertEqual([x["network"] for x in self.told], [False, False])

    def test_a_command_that_floods_is_stopped(self):
        out, _ = self.sh("yes")
        self.assertIn("printed more than", out)
        self.assertLess(len(out), 500_000)
        with mock.patch.object(boxtools, "DISK_MAX", 40 * 1024 ** 2):
            self.box.renew()   # the limit for one file is given when it starts
            self.sh("head -c 200000000 /dev/zero > big")
            self.assertLessEqual((self.box.work / "big").stat().st_size, 40 * 1024 ** 2, "one big file")
            (self.box.work / "big").unlink()
            out, _ = self.sh("i=0; while true; do head -c 5000000 /dev/zero > f$i; i=$((i+1)); sleep 0.05; done")
        self.assertIn("/work holds more than", out, "many small ones")
        self.assertLess(boxtools.folder_size(self.box.work), 500 * 1024 ** 2)
        self.assertEqual(self.sh("echo again")[0].strip(), "again", "and the next command works")


class Hello(BaseHTTPRequestHandler):
    seen: list = []

    def do_GET(self):
        self.seen.append(self.client_address)
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass


@unittest.skipIf(WHY, WHY)
class Internet(unittest.TestCase):
    """What a box with internet can reach, tried from inside a real one."""

    ASK = """import socket, sys, urllib.request
gate = socket.gethostbyname(socket.gethostname()).rsplit(".", 1)[0] + ".1"
direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for u in sys.argv[1:]:
    u = u.replace("GATE", gate)
    for how, o in (("filter", urllib.request.build_opener()), ("direct", direct)):
        try: print(how, u, "OPEN", o.open(u, timeout=5).status)
        except Exception as e: print(how, u, "shut", str(e)[:80])
"""

    def ask(self, sites, *urls):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        b = self.box = boxtools.Box(Path(d.name) / "w", network=True, sites=sites)
        self.addCleanup(b.close)
        (b.work / "ask.py").write_text(self.ASK, encoding="utf-8")
        return b.exec("python3 ask.py " + " ".join(urls), 120)[0]

    def test_public_sites_but_never_the_home_network(self):
        home = ThreadingHTTPServer(("0.0.0.0", 0), Hello)   # something on this PC, and so on the home network
        threading.Thread(target=home.serve_forever, daemon=True).start()
        self.addCleanup(home.server_close)
        self.addCleanup(home.shutdown)
        port, lan = home.server_address[1], socket.gethostbyname(socket.gethostname())
        urllib.request.urlopen(f"http://{lan}:{port}/", timeout=5).close()
        self.assertEqual(len(Hello.seen), 1, "it can be reached from here")
        out = self.ask([], "https://pypi.org/simple/six/", "http://169.254.169.254/",
                       *(f"http://{x}:{port}/" for x in ("127.0.0.1", lan, "host.docker.internal", "gateway.docker.internal", "GATE")),
                       *(f"http://{x}:80/" for x in (lan, "host.docker.internal")))
        self.assertNotIn("OPEN", "\n".join(x for x in out.splitlines() if "pypi.org" not in x), out)
        self.assertEqual(len(Hello.seen), 1, "nothing arrived on this PC")
        self.assertIn("direct https://pypi.org/simple/six/ shut", out, "the web only through the filter")
        name = self.box.name
        self.box.close()
        left = sandbox._decode(sandbox._exec(sandbox.DOCKER + ["ps", "-a", "--format", "{{.Names}}"], timeout=30).stdout)
        self.assertNotIn(name, left, "the box and its filter are gone")
        with self.assertRaises(boxtools.BoxDown):
            self.box.exec("true")
        if "filter https://pypi.org/simple/six/ OPEN 200" not in out:
            self.skipTest(f"no internet here: {out[:200]}")

    def test_only_the_listed_sites(self):
        out = self.ask(["pypi.org"], "https://pypi.org/simple/six/", "https://www.python.org/", "https://files.pythonhosted.org/")
        self.assertIn("filter https://www.python.org/ shut", out)
        self.assertIn("filter https://files.pythonhosted.org/ shut", out)
        if "filter https://pypi.org/simple/six/ OPEN 200" not in out:
            self.skipTest(f"no internet here: {out[:200]}")


if __name__ == "__main__":
    unittest.main()
