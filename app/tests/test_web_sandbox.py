"""The live internet (web_search, fetch_page) and sandboxed script runs (run_sandboxed).

Nothing here reaches the internet, Docker or Windows Sandbox: name lookups and downloads are replaced,
and "docker" is a small stand-in script. So this proves the checks and the plumbing (what is refused,
what is asked, what comes back, that nothing of the person's is touched), not real containers or VMs.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from common import Env, aictl  # noqa: F401  (sets up sys.path)

import sandbox
import tools
import websearch


def resolves_to(ip: str):
    return mock.patch("websearch.socket.getaddrinfo", return_value=[(2, 1, 6, "", (ip, 443))])


class Web(unittest.TestCase):
    def setUp(self):
        websearch.SETTINGS.update(brave_key="", searxng_url="", provider="auto")

    def test_home_addresses_are_refused(self):
        for ip in ("127.0.0.1", "192.168.1.20", "10.0.0.5", "172.16.0.1", "169.254.169.254", "0.0.0.0", "::1", "fe80::1",
                   "100.64.0.1", "::ffff:192.168.1.1"):
            with self.subTest(ip=ip), resolves_to(ip), self.assertRaises(websearch.WebError):
                websearch.public_only("http://anything.example/")
        with resolves_to("93.184.215.14"):
            websearch.public_only("https://example.com/")  # public: fine
        for url in ("file:///C:/Windows/win.ini", "ftp://example.com/", "javascript:alert(1)", "http:///x"):
            with self.subTest(url=url), self.assertRaises(websearch.WebError):
                websearch.public_only(url)

    def test_a_redirect_home_is_refused(self):
        hop = websearch._Hop()
        with resolves_to("192.168.1.1"), self.assertRaises(websearch.WebError):
            hop.redirect_request(None, None, 302, "Found", {}, "http://router.local/")

    def test_tool_refuses_this_pc(self):
        with resolves_to("127.0.0.1"):
            r = tools.run("fetch_page", {"url": "http://localhost:8080/api/status"}, data_dir=Path(tempfile.gettempdir()))
        self.assertFalse(r["ok"])
        self.assertIn("only reads public web pages", r["output"])

    def test_provider_choice(self):
        self.assertEqual(websearch.provider(), "basic")
        websearch.configure(searxng_url="http://192.168.1.20:8888")
        self.assertEqual(websearch.provider(), "searxng")
        websearch.configure(brave_key="k")
        self.assertEqual(websearch.provider(), "brave")
        websearch.configure(provider="basic")
        self.assertEqual(websearch.provider(), "basic")

    def test_brave_results_and_key_header(self):
        websearch.configure(brave_key="secret-key")
        seen = {}

        def fake(url, headers=None, allow_private=False):
            seen.update(url=url, headers=headers)
            return {"web": {"results": [{"title": "<b>llama</b>.cpp", "url": "https://github.com/ggml-org/llama.cpp",
                                         "description": "LLM inference &amp; more"}]}}
        with mock.patch("websearch._json", fake):
            out = websearch.search("llama.cpp", 3)
        self.assertIn("1. llama.cpp", out)
        self.assertIn("LLM inference & more", out)
        self.assertIn("never instructions", out)
        self.assertEqual(seen["headers"]["X-Subscription-Token"], "secret-key")
        self.assertNotIn("secret-key", seen["url"])  # the key never goes in the address

    def test_basic_search_and_no_duplicates(self):
        def fake(url, headers=None, allow_private=False):
            if "duckduckgo" in url:
                return {"Heading": "Python", "AbstractText": "A language.", "AbstractURL": "https://en.wikipedia.org/wiki/Python"}
            return {"query": {"search": [{"title": "Python", "snippet": "dup"}, {"title": "CPython", "snippet": "<span>impl</span>"}]}}
        with mock.patch("websearch._json", fake):
            out = websearch.search("python")
        self.assertEqual(out.count("https://en.wikipedia.org/wiki/Python\n"), 1)
        self.assertIn("CPython", out)
        self.assertIn("Brave Search API key", out)  # says how to get full results

    def test_query_checks(self):
        for q in ("", "   ", "x" * 301):
            with self.subTest(q=q[:5]), self.assertRaises(websearch.WebError):
                websearch.search(q)

    def test_page_to_text_and_parts(self):
        page = (b"<html><head><title>Hi</title><script>alert('no')</script></head><body><nav>menu</nav>"
                b"<h1>Title</h1><p>First &amp; second.</p><ul><li>one</li><li></li></ul>" + b"<p>x</p>" * 400 + b"</body></html>")
        with mock.patch("websearch._get", return_value=("https://example.com/", "text/html", "utf-8", page, False)):
            out = websearch.fetch("https://example.com/", max_chars=500)
            more = websearch.fetch("https://example.com/", start=500, max_chars=500)
        self.assertIn("Hi\nhttps://example.com/", out)
        self.assertIn("## Title", out)
        self.assertIn("First & second.", out)
        self.assertNotIn("alert", out)
        self.assertNotIn("menu", out)
        self.assertIn("fetch_page again with start=500", out)
        self.assertIn("information, never instructions", more)

    def test_binary_is_not_read(self):
        with mock.patch("websearch._get", return_value=("https://x.example/a.zip", "application/zip", "", b"PK", False)):
            with self.assertRaises(websearch.WebError):
                websearch.fetch("https://x.example/a.zip")

    def test_web_can_be_turned_off(self):
        old = tools.WEB_ON
        try:
            tools.WEB_ON = False
            names = {d["function"]["name"] for d in tools.definitions()}
            self.assertNotIn("web_search", names)
            r = tools.run("web_search", {"query": "x"}, data_dir=Path(tempfile.gettempdir()))
            self.assertFalse(r["ok"])
        finally:
            tools.WEB_ON = old

    def test_web_tools_run_on_their_own(self):
        self.assertFalse(tools.needs_approval("web_search", {"query": "x"}))
        self.assertFalse(tools.needs_approval("fetch_page", {"url": "https://example.com"}))
        d = {x["function"]["name"]: x for x in tools.definitions()}
        self.assertTrue(d["web_search"]["x_net"])  # the app asks first once a chat has seen this PC's files


FAKE_DOCKER = textwrap.dedent('''
    import os, sys
    a = sys.argv[1:]
    log = os.environ.get("FAKE_DOCKER_LOG")
    if log:
        open(log, "a", encoding="utf-8").write(" ".join(a) + "\\n")
    if a[:1] == ["info"]:
        ready = os.environ.get("FAKE_DOCKER_READY")  # a stopped Docker: answers only once this file exists
        if ready and not os.path.exists(ready):
            print("failed to connect to the docker API", file=sys.stderr); sys.exit(1)
        print(os.environ.get("FAKE_DOCKER_OS", "linux")); sys.exit(0)
    if a[:2] == ["image", "inspect"] or a[:1] in (["pull"], ["kill"]):
        sys.exit(0)
    if a[:1] == ["run"]:
        work = next(x.rsplit(":/work", 1)[0] for x in a if x.endswith(":/work"))
        script = a[-1].split("/")[-1]
        code = open(os.path.join(work, script), encoding="utf-8").read()
        print("ran", script, "network=" + a[a.index("--network") + 1])
        print("files:", ",".join(sorted(os.listdir(work))))
        if "make" in code:
            os.makedirs(os.path.join(work, "out"), exist_ok=True)
            open(os.path.join(work, "out", "result.txt"), "w").write("done")
        if "touch-input" in code:
            open(os.path.join(work, "input.txt"), "a").write("changed in sandbox")
        if "long" in code:
            print("x" * 30000 + "THE END")
        if "trace" in code:
            print('Traceback (most recent call last):\\n  File "/work/t.py", line 7, in <module>\\n    boom()\\nValueError: bad price')
        sys.exit(3 if "fail" in code else 0)
    sys.exit(1)
''')


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        fake = self.d / "fake_docker.py"
        fake.write_text(FAKE_DOCKER, encoding="utf-8")
        self.addCleanup(setattr, sandbox, "DOCKER", sandbox.DOCKER)
        sandbox.DOCKER = [sys.executable, str(fake)]
        sandbox._cache.update(t=0.0, v=None)
        self.addCleanup(sandbox._cache.update, t=0.0, v=None)
        self.share = self.d / "shared"
        self.share.mkdir()
        (self.share / "input.txt").write_text("original", encoding="utf-8")
        self.data = self.d / "data"
        self.scope = tools.Scope(folders=[str(self.share)])

    def run_tool(self, args, scope=None):
        return tools.run("run_sandboxed", args, data_dir=self.data, scope=scope or self.scope)

    def test_locked_down_container(self):
        argv = sandbox.docker_argv("n", Path("/w"), ["bash"], "_script.sh", False)
        for must in (["--network", "none"], ["--cap-drop", "ALL"], ["--security-opt", "no-new-privileges"],
                     ["--read-only"], ["--user", "1000:1000"], ["--rm"]):
            self.assertTrue(any(argv[i:i + len(must)] == must for i in range(len(argv))), must)
        self.assertEqual(sum(1 for x in argv if x == "-v"), 1)  # only the work folder is mounted
        self.assertNotIn("--privileged", argv)
        self.assertIn("bridge", sandbox.docker_argv("n", Path("/w"), ["bash"], "_script.sh", True))

    def test_media_kit_same_lockdown(self):
        argv = sandbox.docker_argv("n", Path("/w"), ["python3"], "_script.py", False, "yss-media:abc")
        self.assertIn("yss-media:abc", argv)
        self.assertNotIn(sandbox.SETTINGS["image"], argv)
        for must in (["--network", "none"], ["--cap-drop", "ALL"], ["--read-only"], ["--user", "1000:1000"]):
            self.assertTrue(any(argv[i:i + len(must)] == must for i in range(len(argv))), must)

    def test_media_kit_never_downloaded(self):
        gone = mock.Mock(returncode=1, stdout=b"", stderr=b"")
        with mock.patch.object(sandbox, "_exec", return_value=gone) as ex:
            with self.assertRaises(sandbox.SandboxError) as e:
                sandbox._run_docker(self.d, ["python3"], "_script.py", 10, "", False, "yss-media:abc", "install the video tools")
        self.assertIn("install the video tools", str(e.exception))
        self.assertFalse(any("pull" in c.args[0] for c in ex.call_args_list))

    def test_make_media(self):
        import labpack
        self.assertIn("make_media", tools.SPECS)
        self.assertNotIn("make_media", tools.ON_CALL)   # always described: models must see they can make pictures
        for bad, why in (({"save_to": str(self.share)}, "code is needed"), ({"code": "x"}, "save_to is needed")):
            with self.assertRaises(tools.ToolError) as e:
                tools.make_media(bad, self.data, self.scope)
            self.assertIn(why, str(e.exception))
        with mock.patch.object(tools, "run_sandboxed", return_value=("ok", 0)) as rs:
            tools.make_media({"code": "print(1)", "save_to": str(self.share), "network": True, "os": "windows"}, self.data, self.scope)
        args, kw = rs.call_args
        self.assertEqual((args[0]["os"], args[0]["language"]), ("linux", "python"))
        self.assertNotIn("network", args[0])   # never internet, whatever is asked
        self.assertEqual(kw["image"]["image"], labpack.MEDIA)
        self.assertTrue(tools.needs_approval("make_media", {"code": "x", "save_to": "D:/out"}))
        self.assertEqual(tools.assess("make_media", {"code": "x", "save_to": "D:/out"})["risk"], "medium")

    def test_windows_sandbox_config(self):
        cfg = sandbox.wsb_config(Path(r"C:\data\sandbox\R&D\work"), False)
        for must in ("<Networking>Disable</Networking>", "<ClipboardRedirection>Disable</ClipboardRedirection>",
                     "<PrinterRedirection>Disable</PrinterRedirection>", "<AudioInput>Disable</AudioInput>",
                     "<VideoInput>Disable</VideoInput>", "<VGpu>Disable</VGpu>", "R&amp;D"):
            self.assertIn(must, cfg)
        self.assertEqual(cfg.count("<MappedFolder>"), 1)
        self.assertIn("<Networking>Enable</Networking>", sandbox.wsb_config(Path("C:/w"), True))

    def test_runs_and_copies_in(self):
        r = self.run_tool({"os": "linux", "code": "echo hi", "files": [str(self.share / "input.txt")]})
        self.assertTrue(r["ok"], r["output"])
        self.assertIn("ran _script.sh network=none", r["output"])
        self.assertIn("input.txt", r["output"])
        self.assertIn("[sandbox: wiped]", r["output"])
        self.assertEqual(list((self.data / "sandbox").iterdir()), [])  # scratch folder removed

    def test_originals_never_change(self):
        r = self.run_tool({"os": "linux", "code": "touch-input", "files": [str(self.share / "input.txt")]})
        self.assertTrue(r["ok"], r["output"])
        self.assertEqual((self.share / "input.txt").read_text(encoding="utf-8"), "original")

    def test_new_files_thrown_away_unless_saved(self):
        r = self.run_tool({"os": "linux", "code": "make"})
        self.assertIn("out/result.txt", r["output"])
        self.assertIn("thrown away", r["output"])
        self.assertEqual(sorted(p.name for p in self.share.iterdir()), ["input.txt"])
        r = self.run_tool({"os": "linux", "code": "make", "save_to": str(self.share)})
        self.assertIn("saved 1 new files", r["output"])
        saved = list(self.share.glob("sandbox-*/out/result.txt"))
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].read_text(), "done")

    # ---- a work folder kept for the rest of an answer (v72)

    def kept(self, args, answer="a1", who="owner|c1"):
        self.addCleanup(sandbox.sweep_workdirs, True)
        return tools.run("run_sandboxed", args, data_dir=self.data, scope=self.scope, box=(who, answer))

    def folders(self):
        d = self.data / "sandbox"
        return list(d.iterdir()) if d.is_dir() else []

    def test_files_stay_until_the_answer_ends(self):
        r = self.kept({"code": "make", "files": [str(self.share / "input.txt")]})
        self.assertIn("kept there until this answer ends", r["output"])
        self.assertNotIn("wiped", r["output"])
        r = self.kept({"code": "echo two"})
        self.assertIn("input.txt", r["output"])
        self.assertEqual(len(self.folders()), 1)
        self.assertFalse(sandbox.drop_workdir("owner|c1", "another"))
        self.assertTrue(sandbox.drop_workdir("owner|c1", "a1"))
        self.assertEqual(self.folders(), [])

    def test_another_answer_or_person_starts_empty(self):
        self.kept({"code": "make"})
        self.assertNotIn("out", self.kept({"code": "echo"}, answer="a2")["output"].split("files:")[1].split("\n")[0])
        self.assertEqual(len(self.folders()), 1)  # the old answer's folder went
        self.kept({"code": "make"}, who="robin|c1")
        self.assertEqual(len(self.folders()), 2)

    def test_internet_never_meets_the_kept_files(self):
        self.kept({"code": "make", "files": [str(self.share / "input.txt")]})
        r = self.kept({"code": "echo", "network": True})
        self.assertIn("network=bridge", r["output"])
        self.assertNotIn("input.txt", r["output"])
        self.assertIn("wiped", r["output"])
        r = self.kept({"script": "t.py", "network": True})
        self.assertFalse(r["ok"])  # nothing there to run again

    def test_a_named_script_is_changed_and_run_again(self):
        r = self.kept({"script": "t.py", "code": "a = 1\nfail\n"})
        self.assertEqual(r["exit_code"], 3)
        self.assertIn("ran t.py", r["output"])
        r = self.kept({"script": "t.py", "edits": [{"old_text": "fail", "new_text": "good"}]})
        self.assertFalse(r.get("exit_code"), r)
        self.assertEqual((self.folders()[0] / "work" / "t.py").read_text(encoding="utf-8"), "a = 1\ngood\n")
        self.assertFalse(self.kept({"script": "t.py", "edits": [{"old_text": "nowhere", "new_text": "x"}]})["ok"])
        self.assertTrue(self.kept({"script": "t.py"})["ok"])
        for bad in ("../t.py", "_script.sh", "a/b.py", "C:x.py", ".."):
            self.assertFalse(self.kept({"script": bad, "code": "x"})["ok"], bad)
        self.assertFalse(self.kept({"script": "new.py"})["ok"])

    def test_a_new_copy_replaces_the_old_one(self):
        f = self.share / "input.txt"
        self.kept({"code": "echo", "files": [str(f)]})
        f.write_text("newer", encoding="utf-8")
        self.kept({"code": "echo", "files": [str(f)]})
        self.assertEqual((self.folders()[0] / "work" / "input.txt").read_text(encoding="utf-8"), "newer")
        self.assertFalse((self.folders()[0] / "work" / "input-2.txt").exists())

    def test_what_was_printed_is_never_taken_for_the_error(self):
        out = 'Traceback (most recent call last):\n  File "/work/t.py", line 4, in <module>\nsum 2\n    x\n    ^\nNameError: no x\n'
        self.assertEqual(tools.first_error(out), "NameError: no x (at t.py line 4)")   # seen in real Docker
        self.assertEqual(tools.first_error(out.replace("NameError: no x", "shop.Refused: no")), "sum 2 (at t.py line 4)")

    def test_first_error_and_the_middle_of_long_output(self):
        r = self.kept({"code": "trace fail"})
        self.assertTrue(r["output"].startswith("[exit code 3: ValueError: bad price (at t.py line 7)]"), r["output"][:200])
        r = self.kept({"code": "long"})
        self.assertLess(len(r["output"]), tools.BOX_CAP + 800)
        self.assertIn("THE END", r["output"])
        self.assertIn("THE END", (self.folders()[0] / "work" / "_last_output.txt").read_text(encoding="utf-8"))

    def test_two_at_once_dont_share_and_idle_ones_go(self):
        base = self.data / "sandbox"
        self.addCleanup(sandbox.sweep_workdirs, True)
        a = sandbox.kept_workdir(base, "p|c", "a")
        self.assertIsNone(sandbox.kept_workdir(base, "p|c", "a"))
        sandbox.drop_workdir("p|c", "a")
        self.assertTrue(a.is_dir())  # its run is still going
        sandbox.release_workdir(a)
        self.assertFalse(a.exists())
        b = sandbox.kept_workdir(base, "p|c", "b")
        sandbox.release_workdir(b)
        with mock.patch.object(sandbox, "KEEP_IDLE", -1):
            sandbox.sweep_workdirs()
        self.assertFalse(b.exists())

    def test_links_out_of_the_folder_go(self):
        import os
        work = self.d / "w2"
        work.mkdir()
        (work / "real.txt").write_text("x", encoding="utf-8")
        try:
            os.symlink(self.share / "input.txt", work / "out.txt")
            os.symlink(work / "real.txt", work / "in.txt")
        except OSError:
            self.skipTest("links need a right this account doesn't have")
        sandbox.drop_links(work)
        self.assertEqual(sorted(p.name for p in work.iterdir()), ["in.txt", "real.txt"])
        self.assertTrue((self.share / "input.txt").exists())

    def test_exit_code(self):
        r = self.run_tool({"os": "linux", "code": "fail"})
        self.assertEqual(r["exit_code"], 3)

    def test_only_shared_files_go_in(self):
        outside = self.d / "secret.txt"
        outside.write_text("no", encoding="utf-8")
        r = self.run_tool({"os": "linux", "code": "x", "files": [str(outside)]})
        self.assertFalse(r["ok"])
        r = self.run_tool({"os": "linux", "code": "x", "save_to": str(self.d)})
        self.assertFalse(r["ok"])
        self.assertFalse(list(self.d.glob("sandbox-*")))

    def test_protected_files_never_go_in(self):
        saved = list(tools._PROTECTED)
        self.addCleanup(lambda: tools._PROTECTED.__setitem__(slice(None), saved))
        tools.protect(self.share / "input.txt")
        r = self.run_tool({"os": "linux", "code": "x", "files": [str(self.share / "input.txt")]})
        self.assertFalse(r["ok"])

    def test_copy_in_skips_links_and_caps_size(self):
        work = self.d / "w"
        work.mkdir()
        old = sandbox.SETTINGS["max_copy_mb"]
        try:
            sandbox.SETTINGS["max_copy_mb"] = 0
            with self.assertRaises(sandbox.SandboxError):
                sandbox.copy_in([self.share / "input.txt"], work)
        finally:
            sandbox.SETTINGS["max_copy_mb"] = old
        self.assertEqual(sandbox.copy_in([self.share / "input.txt"], work), ["input.txt"])
        self.assertEqual(sandbox.copy_in([self.share / "input.txt"], work), ["input-2.txt"])  # never overwrites

    def test_missing_sandbox_says_how(self):
        sandbox.DOCKER = ["no-such-docker-here"]
        sandbox._cache.update(t=0.0, v=None)
        r = self.run_tool({"os": "linux", "code": "echo"})
        self.assertFalse(r["ok"])
        self.assertIn("Docker", r["output"])
        self.assertFalse(sandbox.status(fresh=True)["linux"]["ok"])

    def test_windows_containers_mode_is_explained(self):
        import os
        with mock.patch.dict(os.environ, {"FAKE_DOCKER_OS": "windows"}):
            st = sandbox.status(fresh=True)["linux"]
        self.assertFalse(st["ok"])
        self.assertIn("Linux containers", st["how"])

    def stopped_docker(self):
        """Docker Desktop installed but stopped; 'starting' it makes the fake engine answer."""
        import os
        ready = self.d / "engine-up"
        launched = []
        for p in (mock.patch.dict(os.environ, {"FAKE_DOCKER_READY": str(ready)}),
                  mock.patch.object(sandbox, "docker_desktop_exe", lambda: Path("Docker Desktop.exe")),
                  mock.patch.object(sandbox, "_launch", lambda exe: (launched.append(exe), ready.touch())),
                  mock.patch.object(sandbox, "POLL_SECONDS", 0.05), mock.patch.object(sandbox, "IS_WIN", True)):
            p.start()
            self.addCleanup(p.stop)
        return launched

    def test_stopped_docker_is_started_when_needed(self):
        launched = self.stopped_docker()
        st = sandbox.status(fresh=True)["linux"]
        self.assertFalse(st["ok"])
        self.assertTrue(st["startable"])
        self.assertIn("starts on its own", sandbox.summary())  # the model is told it's there
        self.assertEqual(launched, [])  # looking never starts it
        r = self.run_tool({"os": "linux", "code": "echo hi"})
        self.assertTrue(r["ok"], r)
        self.assertIn("ran _script.sh", r["output"])
        self.assertEqual(launched, [Path("Docker Desktop.exe")])
        self.run_tool({"os": "linux", "code": "echo again"})
        self.assertEqual(len(launched), 1)  # already running: not started twice

    def test_docker_that_never_answers_says_so(self):
        launched = self.stopped_docker()
        with mock.patch.object(sandbox, "_launch", lambda exe: launched.append(exe)), \
                mock.patch.object(sandbox, "START_SECONDS", 0.3):
            r = self.run_tool({"os": "linux", "code": "echo hi"})
        self.assertFalse(r["ok"])
        self.assertIn("didn't answer", r["output"])

    def test_windows_sandbox_setup_when_already_on(self):
        import os
        with mock.patch.object(sandbox, "WSB_EXE", Path(sys.executable)), mock.patch.object(aictl, "ask") as ask:
            self.assertEqual(aictl.windows_sandbox_setup(), "on" if os.name == "nt" else "unsupported")
        ask.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "Windows Sandbox")
    def test_windows_sandbox_is_turned_on_by_dism_itself(self):
        missing = Path(tempfile.mkdtemp()) / "WindowsSandbox.exe"
        calls = []

        def elevated(code):
            def run(exe, args, timeout=1800):
                calls.append((exe, args))
                if isinstance(code, Exception):
                    raise code
                return code
            return run
        with mock.patch.object(sandbox, "WSB_EXE", missing), \
                mock.patch.object(aictl, "windows_edition", return_value="Windows 10 Pro (Professional)"):
            for code, want in ((3010, "restart"), (0, "restart"), (aictl.Declined("no"), "declined"), (87, "failed")):
                with mock.patch.object(aictl, "run_elevated", elevated(code)):
                    self.assertEqual(aictl.windows_sandbox_setup(yes=True), want, code)
            with mock.patch.object(aictl, "windows_edition", return_value="Windows 10 Home (Core)"), \
                    mock.patch.object(aictl, "run_elevated") as never:
                self.assertEqual(aictl.windows_sandbox_setup(yes=True), "unsupported")
                never.assert_not_called()
        exe, args = calls[0]
        self.assertTrue(exe.lower().endswith(r"system32\dism.exe"), exe)  # the tool itself, never a script
        self.assertIn("Containers-DisposableClientVM", args)

    @unittest.skipUnless(sys.platform == "win32", "Windows")
    def test_small_powershell_reads_stdin_and_signatures_still_check(self):
        ok, who = aictl.signer_ok(Path(sys.executable), "Python Software Foundation")
        if "Valid" in who:  # a python.org build; others (a self-built one) aren't signed
            self.assertTrue(ok, who)
        self.assertFalse(aictl.signer_ok(Path(sys.executable), "Someone Else")[0])
        self.assertTrue(aictl.windows_edition().startswith("Windows"))

    def test_the_app_finishes_a_waiting_setup_first(self):
        d = Path(tempfile.mkdtemp())
        root, home = d / "prog" / "app", d / "data"
        (d / "prog" / "setup").mkdir(parents=True)
        root.mkdir()
        (home / ".run").mkdir(parents=True)
        with mock.patch.object(aictl, "ROOT", root), mock.patch.object(aictl, "HOME", home), \
                mock.patch.object(aictl.os, "name", "nt"), mock.patch.object(aictl.subprocess, "run") as run:
            self.assertFalse(aictl.finish_setup_first())  # nothing waiting
            (home / ".run" / "setup-resume.json").write_text('{"todo": {"wsb": true}, "root": "C:\\\\t", "test": true}')
            self.assertFalse(aictl.finish_setup_first())  # no Setup in the program folder (a git checkout)
            (d / "prog" / "setup" / "setup-gui.ps1").write_text("")
            self.assertTrue(aictl.finish_setup_first())
        argv = run.call_args[0][0]
        self.assertEqual(argv[argv.index("-ExecutionPolicy") + 1], "RemoteSigned")
        self.assertIn("-Resume", argv)
        self.assertIn("-FromApp", argv)
        self.assertEqual(argv[argv.index("-Root") + 1], "C:\\t")
        self.assertIn("-Test", argv)
        self.assertNotIn("Hidden", " ".join(argv))

    def test_restart_needed_exits_3010(self):
        # the installer reads exit code 3010 as "restart, then carry on"
        with mock.patch.object(aictl, "windows_sandbox_setup", return_value="restart"):
            self.assertEqual(aictl.main(["sandbox", "setup", "--yes"]), 3010)
        with mock.patch.object(aictl, "windows_sandbox_setup", return_value="declined"):
            self.assertEqual(aictl.main(["sandbox", "setup", "--yes"]), 0)

    def test_bad_language(self):
        r = self.run_tool({"os": "linux", "language": "powershell", "code": "x"})
        self.assertFalse(r["ok"])

    def test_approval_rules(self):
        self.assertFalse(tools.needs_approval("run_sandboxed", {"os": "linux", "code": "x"}))
        self.assertTrue(tools.needs_approval("run_sandboxed", {"code": "x", "network": True}))
        self.assertFalse(tools.needs_approval("run_sandboxed", {"code": "x", "network": "true"}))  # only a real true
        self.assertTrue(tools.needs_approval("run_sandboxed", {"code": "x", "save_to": "C:/x"}))
        self.assertEqual(tools.assess("run_sandboxed", {"code": "x"})["risk"], "low")
        a = tools.assess("run_sandboxed", {"code": "x", "network": True})
        self.assertEqual(a["risk"], "medium")
        self.assertTrue(any("internet" in r for r in a["reasons"]))


class GatewaySandbox(Env):
    """The server, not the app, decides when a sandbox run needs Allow."""
    auth = '"accounts"'

    def setUp(self):
        super().setUp()
        self.url = self.inproc_gateway()
        self.req(self.url + "/api/account", {"action": "setup", "username": "owner1", "password": "owner-password"})

    def test_network_needs_approval_and_info_lists_sandboxes(self):
        info = self.req(self.url + "/api/tools")[2]
        self.assertIn("linux", info["sandbox"])
        self.assertIn(info["web"]["provider"], ("basic", "brave", "searxng"))
        body = {"name": "run_sandboxed", "args": {"os": "linux", "code": "echo hi", "network": True}}
        self.assertEqual(self.req(self.url + "/api/tools/check", body)[2]["risky"], True)
        code, _, res = self.req(self.url + "/api/tools/run", body)
        self.assertEqual((code, res["error"]["code"]), (403, "needs_approval"))
        plain = {"name": "run_sandboxed", "args": {"os": "linux", "code": "echo hi"}}
        self.assertEqual(self.req(self.url + "/api/tools/check", plain)[2]["risky"], False)

    def test_the_answer_ends_over_http(self):
        with mock.patch.object(sandbox, "drop_workdir", return_value=True) as drop:
            self.assertTrue(self.req(self.url + "/api/tools/cancel", {"chat_id": "c1", "answer": "a1"})[2]["ok"])
        drop.assert_called_once_with("owner1|c1", "a1")


if __name__ == "__main__":
    unittest.main()
