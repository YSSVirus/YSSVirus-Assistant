"""Installing the isolated browser: pinned sources, checksums, asking first, and saying why it doesn't start.
No Docker and no internet here: a stand-in for both. (Run browserkit once in real Docker after changing a version.)"""
import hashlib
import io
import json
import re
import sys
import tarfile
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import browser  # noqa: E402
import browserkit  # noqa: E402
import livebrowser  # noqa: E402
import sandbox  # noqa: E402
import tools  # noqa: E402
import websearch  # noqa: E402
from test_livebrowser import Base, Endpoints, until  # noqa: E402

for name in ("Base", "Endpoints"):   # their own tests run in their own file
    globals()[f"_{name}"] = globals().pop(name)

FILES = {f"https://x.example/p/{n}-{arch or 'any'}.whl": f"{n} {arch}".encode() for n, arch in
         (("playwright", "amd64"), ("playwright", "arm64"), ("pyee", ""))}
PACKAGES = tuple((u.rsplit("/", 1)[1].split("-")[0], "1", "someone", "" if "any" in u else u.split("-")[1][:5],
                  "p/" + u.rsplit("/", 1)[1], len(b), hashlib.sha256(b).hexdigest()) for u, b in FILES.items())


class Docker:
    """`docker` for the kit: remembers what was asked; an image exists once it was tagged."""

    def __init__(self, arch="amd64"):
        self.calls, self.images, self.arch, self.fail, self.out, self.stdins = [], set(), arch, {}, b"YSS-OK ready", {}

    def __call__(self, *a, timeout=60, stdin=None):
        self.calls.append(a)
        what = a[0] if a[0] != "image" else f"image {a[1]}"
        self.stdins[what] = stdin
        code, out, err = 0, b"", b""
        if what in self.fail:
            code, err = 1, self.fail[what]
        elif what == "version":
            out = self.arch.encode()
        elif what == "image inspect":
            code = 0 if a[2] in self.images else 1
        elif what == "pull":
            self.images.add(a[1])
        elif what == "tag":
            self.images.add(a[2])
        elif what == "run":
            out = self.out
        return types.SimpleNamespace(returncode=code, stdout=out, stderr=err)

    def did(self):
        return [a[0] if a[0] != "image" else f"image {a[1]}" for a in self.calls]


class Install(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d, self.docker, self.got, self.files = Path(d.name), Docker(), [], dict(FILES)
        for p in (mock.patch.object(browserkit, "PACKAGES", PACKAGES), mock.patch.object(browserkit, "PYPI", "https://x.example/")):
            p.start()
            self.addCleanup(p.stop)
        self.kit = browserkit.Kit(self.d, docker=self.docker, opener=self.open)

    def open(self, url, timeout=0):
        self.got.append(url)
        b = self.files[url]
        if isinstance(b, Exception):
            raise b
        return io.BytesIO(b)

    def refused(self, words):
        with self.assertRaises(browserkit.KitError) as e:
            self.kit.install()
        self.assertRegex(str(e.exception), words)
        self.assertNotIn(browserkit.IMAGE, self.docker.images)
        self.assertFalse(self.kit.installed(fresh=True))
        self.assertFalse(self.kit.busy)
        self.assertEqual(self.kit.error, str(e.exception))

    def test_installs_only_checked_files_without_a_network(self):
        steps = []
        self.assertFalse(self.kit.installed())
        self.kit.install(say=steps.append)
        self.assertTrue(self.kit.installed())
        self.assertEqual([u.rsplit("/", 1)[1] for u in self.got], ["playwright-amd64.whl", "pyee-any.whl"])
        self.assertIn(("pull", browserkit.BASE_REF), self.docker.calls)
        build = next(a for a in self.docker.calls if a[0] == "build")
        self.assertEqual(build[build.index("--network") + 1], "none")
        with tarfile.open(fileobj=io.BytesIO(self.docker.stdins["build"])) as t:
            self.assertEqual(sorted(t.getnames()), ["Dockerfile", "wheels/playwright-amd64.whl", "wheels/pyee-any.whl"])
            self.assertEqual(t.extractfile("wheels/pyee-any.whl").read(), b"pyee ")
            self.assertTrue(t.extractfile("Dockerfile").read().startswith(f"FROM {browserkit.BASE_REF}\n".encode()))
        run = next(a for a in self.docker.calls if a[0] == "run")
        self.assertEqual(run[run.index("--network") + 1], "none")
        self.assertLess(self.docker.did().index("run"), self.docker.did().index("tag"))
        self.assertTrue(any("pypi.org and checking it" in s for s in steps) and any("Microsoft" in s for s in steps), steps)
        n = len(self.got)
        self.kit.install()   # already there: nothing again
        self.assertEqual(len(self.got), n)

    def test_the_right_files_for_an_arm_pc(self):
        self.docker.arch = "arm64"
        self.kit.install()
        self.assertEqual(self.got[0].rsplit("/", 1)[1], "playwright-arm64.whl")

    def test_an_unknown_processor_is_said(self):
        self.docker.arch = "riscv64"
        self.refused("isn't available for this processor")

    def test_a_changed_file_is_thrown_away(self):
        for bad in (b"pyfe ", b"pyee and more", b"pye", b""):
            with self.subTest(bad):
                self.files["https://x.example/p/pyee-any.whl"] = bad
                self.refused("doesn't match its expected checksum")
        self.assertFalse({"pull", "build", "tag"} & set(self.docker.did()))   # nothing was even started

    def test_never_reads_more_than_expected(self):
        class Endless(io.RawIOBase):
            n = 0

            def read(self, k=-1):
                Endless.n += 1
                return b"x" * 1000
        with self.assertRaises(browserkit.KitError):
            browserkit.fetch("https://x.example/a.whl", 5, "0" * 64, lambda u, timeout: Endless())
        self.assertEqual(Endless.n, 1)

    def test_no_internet(self):
        self.files["https://x.example/p/playwright-amd64.whl"] = OSError("no route")
        self.refused("couldn't download playwright-amd64.whl from x.example: no route")

    def test_docker_errors_are_passed_on(self):
        for what in ("version", "pull", "build", "run", "tag"):
            with self.subTest(what):
                self.docker.images.clear()
                self.docker.fail = {what: b"step 1\nno space left on device\n"}
                self.refused("no space left on device$")

    def test_a_browser_that_doesnt_answer_isnt_used(self):
        self.docker.out = b""
        self.refused("didn't answer")

    def test_the_half_made_image_is_removed_and_only_that(self):
        self.docker.fail = {"run": b"boom"}
        self.refused("boom")
        gone = [a[2] for a in self.docker.calls if a[:2] == ("image", "rm")]
        self.assertEqual(len(gone), 1)
        self.assertRegex(gone[0], r"^yss-browser:new-[0-9a-f]{8}$")

    def test_stop(self):
        with self.assertRaises(browserkit.KitError):
            self.kit.install(stop=lambda: True)
        self.assertEqual(self.got, [])

    def test_known_while_docker_is_off(self):
        self.assertFalse(self.kit.installed(docker_up=False))
        self.kit.install()
        again = browserkit.Kit(self.d, docker=self.docker)
        self.assertTrue(again.installed(docker_up=False))
        self.docker.images.clear()   # someone removed the image
        self.assertFalse(again.installed())
        self.assertFalse(again.installed(docker_up=False))

    def test_in_the_background_with_its_progress(self):
        self.kit.start()
        self.assertTrue(until(lambda: not self.kit.busy))
        self.assertTrue(self.kit.view()["installed"])
        self.docker.images.clear()
        self.kit._seen = None
        self.kit.start(lambda: False)
        self.assertTrue(until(lambda: not self.kit.busy))
        self.assertIn("Docker isn't running", self.kit.view()["error"])


class CheckJs(unittest.TestCase):
    BAD = b"[stdin]:3\n  retur n;\n        ^\n\nSyntaxError: Unexpected identifier 'n'\n    at x\n"

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.docker = Docker()
        self.kit = browserkit.NodeKit(Path(d.name), docker=self.docker)

    def test_never_without_node_installed_and_never_a_download(self):
        self.assertIsNone(self.kit.check_js("x", ".js"))
        self.assertEqual(self.docker.calls, [])
        self.kit._remember(True)
        self.assertEqual(self.kit.check_js("const a = 1;", ".js"), "")
        a = self.docker.calls[-1]
        for flag in ("never", "none", "ALL", "--read-only", browserkit.NODE_IMAGE):
            self.assertIn(flag, a)
        self.assertNotIn("-v", a)
        self.assertEqual(self.docker.stdins["run"], b"const a = 1;")

    def test_a_mistake_and_a_stopped_docker(self):
        self.kit._remember(True)
        self.docker.fail["run"] = self.BAD
        self.assertEqual(self.kit.check_js("a", ".js"), (3, "Unexpected identifier 'n'"))
        self.assertEqual(len(self.docker.calls), 2)   # wrong as a script and as a module
        with mock.patch.object(tools, "JS_CHECK", self.kit.check_js):
            text = "function a() {\n  b();\n  retur n;\n}\n"
            self.assertIn("SYNTAX ERROR now at line 3: Unexpected identifier 'n' (retur n;)", tools.syntax_note(Path("a.js"), text))
            self.assertEqual(tools.syntax_note(Path("a.js"), text[:text.index("}")], False), "")   # still being written
        self.docker.fail["run"] = b"error during connect: is the docker daemon running?"
        self.assertIsNone(self.kit.check_js("a", ".js"))
        n = len(self.docker.calls)
        self.assertIsNone(self.kit.check_js("a", ".js"))   # not asked again right away
        self.assertEqual(len(self.docker.calls), n)


class Node(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.docker = Docker()
        self.docker.out = b"YSS-OK v22.12.0\n"
        self.kit = browserkit.NodeKit(Path(d.name), docker=self.docker)

    def test_only_the_image_with_that_checksum(self):
        self.assertRegex(browserkit.NODE_IMAGE, r"^node@sha256:[0-9a-f]{64}$")
        self.assertFalse(self.kit.installed())
        self.kit.install()
        self.assertTrue(self.kit.installed())
        self.assertEqual([a for a in self.docker.calls if a[0] == "pull"], [("pull", browserkit.NODE_IMAGE)])
        self.assertIn(browserkit.NODE_IMAGE, next(a for a in self.docker.calls if a[0] == "run"))
        self.assertTrue(self.kit.installed(docker_up=False))
        self.assertIn(browserkit.NODE_DIGEST[7:], json.dumps(self.kit.view()))

    def test_what_goes_wrong_is_said(self):
        self.docker.fail = {"pull": b"digest mismatch"}
        with self.assertRaisesRegex(browserkit.KitError, "couldn't download Node.js: digest mismatch"):
            self.kit.install()
        self.docker.fail, self.docker.out = {}, b"v18"
        with self.assertRaisesRegex(browserkit.KitError, "didn't answer"):
            self.kit.install()
        self.assertFalse(self.kit.busy)

    def test_the_question(self):
        q = " ".join(self.kit.question())
        for w in ("Node.js", "Docker Hub", "80 MB", "SHA-256", "inside Docker"):
            self.assertIn(w, q)


class Pinned(unittest.TestCase):
    def test_every_source_is_fixed(self):
        self.assertRegex(browserkit.BASE_REF, r"^mcr\.microsoft\.com/playwright/python@sha256:[0-9a-f]{64}$")
        self.assertTrue(browserkit.PYPI.startswith("https://files.pythonhosted.org/"))
        for n, v, _by, arch, path, size, sha in browserkit.PACKAGES:
            self.assertRegex(sha, r"^[0-9a-f]{64}$")
            self.assertTrue(path.endswith(".whl") and f"{n}-{v}-" in path and size > 1000, path)
            self.assertNotIn("://", path)
            self.assertIn(arch, ("", "amd64", "arm64"))
        for arch in ("amd64", "arm64"):
            self.assertEqual([p[0] for p in browserkit.packages(arch)], ["playwright", "greenlet", "pyee", "typing_extensions"])
        self.assertEqual(re.search(r":v([\d.]+)-", browserkit.BASE)[1], browserkit.PACKAGES[0][1])   # Chromium fits the package

    def test_the_question_names_what_and_where(self):
        q = " ".join(browserkit.Kit().question())
        for w in ("Microsoft", "mcr.microsoft.com", "pypi.org", "playwright 1.66.0", "54 MB", "SHA-256", "inside Docker"):
            self.assertIn(w, q)


class Why(unittest.TestCase):
    def test_reasons(self):
        w = browserkit.why_stopped
        self.assertIn("lacks the playwright package", w(1, "Traceback\nModuleNotFoundError: No module named 'playwright'\n"))
        self.assertIn("ran out of memory", w(137, ""))
        self.assertEqual(w(1, "a\nError: no usable sandbox\n\n"), "Error: no usable sandbox")
        self.assertNotIn("memory", w(1, ""))
        self.assertIn("didn't answer in time", w(None, ""))


class LiveStart(_Base):   # noqa: F821
    def missing(self, a):
        return a[:2] == ("image", "inspect") and a[2] == browserkit.IMAGE

    def test_not_installed_is_said_and_nothing_is_downloaded(self):
        self.docker.fail = self.missing
        self.assertTrue(self.live.needs_install("browser", {"action": "open", "url": "https://a.example"}, "ann", "c1"))
        r = self.live.run("browser", {"action": "open", "url": "https://a.example"}, person="ann", chat="c1", run_id="r1", scope=self.scope)
        self.assertFalse(r["ok"])
        self.assertIn(browserkit.NOT_INSTALLED, r["output"])
        self.assertFalse(any(a[0] == "pull" for a in self.docker.calls))

    def test_after_a_yes_it_is_installed_and_goes_on(self):
        self.docker.fail = self.missing
        did = []

        def install(say, stop):
            did.append(self.live.cur.install)
            say("Downloading something")
            did.append(self.live.cur.step)
        with mock.patch.object(self.live.kit, "install", install):
            r = self.live.run("browser", {"action": "open", "url": "https://a.example"}, person="ann", chat="c1", run_id="r1",
                              scope=self.scope, install="browser")
        self.assertTrue(r["ok"], r)
        self.assertEqual(did, ["browser", "Downloading something"])

    def test_node_is_asked_for_and_never_downloaded_on_its_own(self):
        self.docker.fail = lambda a: a[:2] == ("image", "inspect") and a[2] == browserkit.NODE_IMAGE
        a = {"folder": str(self.app), "command": "npm start"}
        self.assertEqual(self.live.needs_install("run_app", a, "ann", "c1"), "node")
        self.assertEqual(self.live.needs_install("run_app", {**a, "command": "python app.py"}, "ann", "c1"), "")
        self.assertEqual(self.live.needs_install("run_app", {**a, "command": "", "install": "npm ci"}, "ann", "c1"), "node")
        self.assertEqual(self.live.needs_install("run_app", {"action": "stop", "command": "npm start"}, "ann", "c1"), "")
        go = lambda **k: self.live.run("run_app", a, person="ann", chat="c1", run_id="r1", scope=self.scope, **k)
        for k in ({}, {"install": "browser"}):   # a yes to one is no yes to the other
            r = go(**k)
            self.assertIn(browserkit.NODE_NOT_INSTALLED, r["output"])
            self.assertFalse(any(c[0] == "pull" for c in self.docker.calls))
        with mock.patch.object(self.live.node, "install") as install:
            r = go(install="node")
        self.assertEqual(install.call_count, 1)
        self.assertTrue(any(browserkit.NODE_IMAGE in c for c in self.docker.calls if c[0] == "run"), r)

    def test_only_what_needs_it_asks(self):
        self.docker.fail = self.missing
        ask = lambda name, **a: self.live.needs_install(name, a, "ann", "c1")
        self.assertFalse(ask("run_app", folder="x"))
        self.assertFalse(ask("browser", action="click", n=1))
        self.assertFalse(ask("fetch_page", url="https://a.example"))
        self.assertTrue(ask("fetch_page", url="https://a.example", render=True))
        with mock.patch.dict(browser.SETTINGS, mode="off"):
            self.assertFalse(ask("fetch_page", url="https://a.example", render=True))
        self.live.s["on"] = False
        self.assertFalse(ask("browser", action="open"))
        self.live.s["on"], self.up = True, False   # no Docker at all: that comes first
        self.assertFalse(ask("browser", action="open"))

    def test_the_browsers_own_words_when_it_ends(self):
        real = self.docker.spawn

        def spawn(*a):
            p = real(*a)
            p.stderr, p.poll = io.BytesIO(b"Traceback\nError: something odd\n"), lambda: 1
            p.stdout = io.BytesIO(b"")
            return p
        self.docker.spawn = spawn
        r = self.live.run("browser", {"action": "open", "url": "https://a.example"}, person="ann", chat="c1", run_id="r1", scope=self.scope)
        self.assertIn("didn't start: Error: something odd", r["output"])
        self.assertNotIn("memory", r["output"])


class Reading(unittest.TestCase):
    def test_a_page_that_needs_the_browser_says_how_to_get_it(self):
        with mock.patch.object(browser, "available", lambda: True), mock.patch.object(browser.KIT, "installed", lambda *a, **k: False), \
                mock.patch.object(sandbox, "status", lambda fresh=False: {"linux": {"ok": True}}), \
                mock.patch.object(websearch, "read", side_effect=websearch.Blocked("403")), self.assertRaises(tools.ToolError) as e:
            tools.read_page({"url": "https://a.example"})
        self.assertIn("render=true", str(e.exception))


class Asking(_Endpoints):   # noqa: F821
    """Through the gateway: the card, whatever the prompt mode, and only an admin's yes installs."""

    def setUp(self):
        super().setUp()
        self.docker.fail = lambda a: a[:2] == ("image", "inspect") and a[2] == browserkit.IMAGE
        self.installs = []
        self.why = ""

        def install(say=lambda t: None, stop=lambda: False):
            self.installs.append(1)
            if self.why:
                raise browserkit.KitError(self.why)
            self.docker.fail = None
            self.gw.live.kit._seen = None
        p = mock.patch.object(self.gw.live.kit, "install", install)
        p.start()
        self.addCleanup(p.stop)

    def test_asks_first_even_with_no_prompt(self):
        tools.set_access(self.gw.data_dir, "owner", prompt_mode="none")
        a = {"action": "open", "url": "https://site.example/"}
        c = self.tool(path="check", **a)[1]
        self.assertEqual((c["ask"], c["install"], c["can_save"]), (True, "browser", False))
        self.assertIn("pypi.org", " ".join(c["reasons"]))
        code, r = self.tool(**a)
        self.assertEqual((code, r["error"]["code"], self.installs), (403, "needs_approval", []))
        code, r = self.post("/api/tools/run", name="browser", args=a, run_id="r1", chat_id=self.CHAT, approved=True)
        self.assertEqual((code, r["ok"], self.installs), (200, True, [1]), r)
        self.assertIn("browser_install", self.log())
        self.assertNotIn("install", self.tool(path="check", **a)[1])   # never again

    def test_reading_a_page_too(self):
        with mock.patch.object(tools, "read_page", lambda args, run_id="": "the page"):
            self.assertEqual(self.tool("fetch_page", "check", url="https://a.example", render=True)[1]["install"], "browser")
            self.why = "pyee doesn't match its expected checksum"
            send = lambda: self.post("/api/tools/run", name="fetch_page", args={"url": "https://a.example", "render": True},
                                     run_id="r1", chat_id=self.CHAT, approved=True)[1]
            r = send()
            self.assertFalse(r["ok"])
            self.assertIn("wasn't installed: pyee doesn't match", r["output"])
            self.why = ""
            self.assertIn("the page", send()["output"])

    def test_someone_who_isnt_an_admin_cant_install(self):
        kid = {"name": "kid", "role": "user"}
        with mock.patch.object(self.gw, "identify", lambda *a, **k: kid), mock.patch.object(self.gw, "tools_allowed", lambda *a, **k: (True, "")):
            a = {"action": "open", "url": "https://site.example/"}
            self.assertNotIn("install", self.tool(path="check", **a)[1])
            r = self.post("/api/tools/run", name="browser", args=a, run_id="r1", chat_id=self.CHAT, approved=True)[1]
            self.assertIn("An admin can install it", r["output"])
            for what in ("browser", "node"):
                self.assertEqual(self.post("/api/tools/live/settings", install=what)[0], 403)
        self.assertEqual(self.installs, [])

    def test_from_settings(self):
        s = self.req(self.url + "/api/tools/live/settings")[2]
        self.assertEqual((s["kit"]["installed"], s["can_install"]), (False, True))
        self.assertEqual(len(s["kit"]["parts"]), 5)
        self.assertEqual(self.post("/api/tools/live/settings", install="something else")[0], 400)
        self.assertEqual(self.post("/api/tools/live/settings", install="browser")[0], 200)
        self.assertTrue(until(lambda: self.req(self.url + "/api/tools/live/settings")[2]["kit"]["installed"]))
        self.assertEqual(self.installs, [1])


# the tests that came along with the two borrowed bases stay in test_livebrowser.py
for cls in (LiveStart, Asking):
    for n in dir(cls):
        if n.startswith("test_") and n not in vars(cls):
            setattr(cls, n, None)

if __name__ == "__main__":
    unittest.main()
