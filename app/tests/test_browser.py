"""The isolated web browser (browser.py), how fetch_page picks plain reading or the browser, and the
Docker setup helpers (Docker's memory cap in .wslconfig).

No Docker, browser or internet here: the containers' command lines are checked, the filter's address
check runs on its own, and the page reads are replaced. So this proves the wiring and the walls as
written, not a real Chromium run.
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from common import aictl  # noqa: F401  (sets up sys.path)

import browser
import tools
import websearch


def has_run(argv, *seq):
    return any(argv[i:i + len(seq)] == list(seq) for i in range(len(argv)))


class Walls(unittest.TestCase):
    def test_browser_container_has_no_way_out_but_the_filter(self):
        argv = browser.browser_argv("yss-filter-x", "https://example.com/", 30)
        self.assertTrue(has_run(argv, "--network", browser.NETWORK))
        for seq in (("--cap-drop", "ALL"), ("--security-opt", "no-new-privileges"), ("--read-only",), ("--user", "pwuser"), ("--rm",)):
            self.assertTrue(has_run(argv, *seq), seq)
        self.assertNotIn("-v", argv)  # no folder from this PC
        self.assertNotIn("--privileged", argv)
        self.assertIn("YSS_PROXY=http://yss-filter-x:3128", argv)
        self.assertEqual(argv[-2:], ["python", "-"])  # the script comes on stdin, never as a mounted file

    def test_filter_container(self):
        argv = browser.proxy_argv("yss-filter-x")
        self.assertTrue(has_run(argv, "--network", "bridge"))
        self.assertTrue(has_run(argv, "--cap-drop", "ALL"))
        self.assertTrue(has_run(argv, "--read-only"))
        self.assertNotIn("-v", argv)

    def test_render_script_turns_off_udp_paths(self):
        for flag in ("--disable-quic", "disable_non_proxied_udp", "accept_downloads=False", "<-loopback>", "service_workers"):
            self.assertIn(flag, browser.RENDER)
        for cheat in ("stealth", "captcha", "webdriver"):
            self.assertNotIn(cheat, browser.RENDER.lower())

    def test_filter_refuses_home_addresses(self):
        ns = {}
        exec(browser.PROXY.split("class H(")[0], ns)  # just the address check, not the server
        cases = {"127.0.0.1": False, "192.168.1.1": False, "10.1.2.3": False, "169.254.169.254": False,
                 "100.64.0.1": False, "::1": False, "::ffff:192.168.1.1": False, "93.184.215.14": True}
        for ip, ok in cases.items():
            with self.subTest(ip=ip), mock.patch.object(ns["socket"], "getaddrinfo", return_value=[(2, 1, 6, "", (ip, 443))]):
                self.assertEqual(bool(ns["public_ip"]("x.example", 443)), ok)
        self.assertEqual(ns["PORTS"], {80, 443})


class ReadPage(unittest.TestCase):
    def setUp(self):
        self.mode = browser.SETTINGS["mode"]
        self.addCleanup(browser.SETTINGS.__setitem__, "mode", self.mode)
        browser.SETTINGS["mode"] = "auto"
        browser._cache.clear()

    def plain(self, text, thin=False):
        return {"title": "T", "url": "https://x.example/", "text": text, "cut": False, "thin": thin}

    def run_read(self, args, plain=None, rendered=None, available=True, plain_err=None):
        with mock.patch("websearch.read", side_effect=plain_err, return_value=plain) as rd, \
                mock.patch("browser.available", return_value=available), \
                mock.patch("browser.render", return_value=rendered) as rn, \
                mock.patch.object(browser.KIT, "installed", return_value=True), \
                mock.patch("websearch.public_only"):
            out = tools.read_page({"url": "https://x.example/", **args})
        return out, rd, rn

    def test_plain_page_needs_no_browser(self):
        out, _, rn = self.run_read({}, plain=self.plain("words " * 200))
        rn.assert_not_called()
        self.assertNotIn("isolated browser", out)

    def test_javascript_page_goes_to_the_browser(self):
        out, _, rn = self.run_read({}, plain=self.plain("Please enable JavaScript", thin=True),
                                   rendered={"title": "Real", "url": "https://x.example/", "text": "the real content", "status": 200, "blocked": False})
        rn.assert_called_once()
        self.assertIn("the real content", out)
        self.assertIn("opened in the isolated browser", out)

    def test_refused_plain_read_goes_to_the_browser(self):
        out, _, rn = self.run_read({}, plain_err=websearch.Blocked("x.example answered HTTP 403"),
                                   rendered={"title": "", "url": "https://x.example/", "text": "ok now", "status": 200, "blocked": False})
        self.assertIn("ok now", out)

    def test_bot_check_is_reported_not_bypassed(self):
        out, _, _ = self.run_read({"render": True}, rendered={"title": "Just a moment", "url": "https://x.example/",
                                                              "text": "Checking your browser", "status": 403, "blocked": True})
        self.assertIn("isn't bypassed", out)

    def test_without_docker_falls_back_to_plain_and_says_how(self):
        out, _, rn = self.run_read({}, plain=self.plain("Please enable JavaScript", thin=True), available=False)
        rn.assert_not_called()
        self.assertIn("ai docker setup", out)
        with self.assertRaises(tools.ToolError):
            self.run_read({}, plain_err=websearch.Blocked("HTTP 403"), available=False)

    def test_off_never_uses_the_browser(self):
        browser.SETTINGS["mode"] = "off"
        out, _, rn = self.run_read({"render": True}, plain=self.plain("Please enable JavaScript", thin=True), available=True)
        rn.assert_not_called()

    def test_thin_detection(self):
        page = (b"<html><body><noscript>You need to enable JavaScript to run this app.</noscript><div id=root></div></body></html>")
        with mock.patch("websearch._get", return_value=("https://x.example/", "text/html", "utf-8", page, False)):
            self.assertTrue(websearch.read("https://x.example/")["thin"])
        with mock.patch("websearch._get", side_effect=websearch.WebError("x.example answered HTTP 403")):
            with self.assertRaises(websearch.Blocked):
                websearch.read("https://x.example/")
        with mock.patch("websearch._get", side_effect=websearch.WebError("x.example answered HTTP 404")):
            with self.assertRaises(websearch.WebError) as e:
                websearch.read("https://x.example/")
            self.assertNotIsInstance(e.exception, websearch.Blocked)


class WslConfig(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        p = mock.patch("aictl.Path.home", return_value=self.d)
        p.start()
        self.addCleanup(p.stop)
        self.cfg = {"server": {}, "engine": {"runtime": "native"}}

    def test_creates_the_cap(self):
        msg = aictl.wslconfig_cap(self.cfg)
        self.assertIn("memory=4GB", msg)
        self.assertEqual((self.d / ".wslconfig").read_text(), "[wsl2]\nmemory=4GB\n")

    def test_never_changes_an_existing_limit(self):
        f = self.d / ".wslconfig"
        f.write_text("[wsl2]\nmemory=40GB\nprocessors=6\n")
        aictl.wslconfig_cap(self.cfg)
        self.assertEqual(f.read_text(), "[wsl2]\nmemory=40GB\nprocessors=6\n")
        self.assertEqual(list(self.d.glob(".wslconfig.before-*")), [])

    def test_adds_to_the_section_and_backs_up(self):
        f = self.d / ".wslconfig"
        f.write_text("[wsl2]\nprocessors=6\n\n[experimental]\nautoMemoryReclaim=gradual\n")
        aictl.wslconfig_cap(self.cfg, "3GB")
        text = f.read_text()
        self.assertIn("[wsl2]\nprocessors=6\nmemory=3GB\n", text)
        self.assertIn("[experimental]\nautoMemoryReclaim=gradual", text)
        self.assertEqual(len(list(self.d.glob(".wslconfig.before-yss-*"))), 1)

    def test_left_alone_when_the_engine_runs_in_docker_or_cap_is_empty(self):
        self.assertIn("left .wslconfig alone", aictl.wslconfig_cap({"server": {}, "engine": {"runtime": "docker"}}))
        self.assertIn("left .wslconfig alone", aictl.wslconfig_cap(self.cfg, ""))
        self.assertFalse((self.d / ".wslconfig").exists())


if __name__ == "__main__":
    unittest.main()
