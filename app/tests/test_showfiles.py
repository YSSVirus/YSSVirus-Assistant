"""Looking at the files an AI made: tickets, the sandbox rules, parts of a file, and who may see what."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from common import Env
import lab
import showfiles
import testruns

LAN = {"Host": "192.168.1.50:8080", "Origin": "http://192.168.1.50:8080"}


class Tickets(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.top = Path(t.name)
        self.d = self.top / "work"
        (self.d / "sub").mkdir(parents=True)
        (self.d / "a.stl").write_bytes(b"solid")
        (self.d / "sub" / "b.png").write_bytes(b"png")
        (self.top / "secret.txt").write_text("no")
        self.t = 1000.0
        self.s = showfiles.Shows(now=lambda: self.t)

    def ticket(self, *a, **kw):
        return self.s.give(self.d, *a, **kw).split("/")[3]

    def test_only_what_is_in_the_folder(self):
        t = self.ticket("a")
        self.assertEqual(self.s.find(t, "a.stl").name, "a.stl")
        self.assertEqual(self.s.find(t, "sub/b.png").name, "b.png")
        for bad in ("../secret.txt", "sub/../../secret.txt", "..\\secret.txt", str(self.top / "secret.txt"), "/a.stl", "a.stl:x", "", ".", "sub", "a.stl\0",
                    "sub//b.png", "no.txt", "a.stl/"):
            self.assertIsNone(self.s.find(t, bad), bad)
        self.assertIsNone(self.s.find("x" * 32, "a.stl"))

    def test_a_link_out_of_the_folder(self):
        try:
            os.symlink(self.top / "secret.txt", self.d / "link.txt")
        except OSError:
            self.skipTest("no right to make links")
        self.assertIsNone(self.s.find(self.ticket(), "link.txt"))
        self.assertNotIn("link.txt", [f["path"] for f in showfiles.listing(self.d)[0]])

    def test_the_same_ticket_again_and_it_ends(self):
        a = self.ticket("a")
        self.assertEqual(a, self.ticket("a"))
        self.assertNotEqual(a, self.ticket("b"))
        self.t += showfiles.LIFE - 1
        self.assertTrue(self.s.find(a, "a.stl"))   # used: starts over
        self.t += showfiles.LIFE - 1
        self.assertTrue(self.s.find(a, "a.stl"))
        self.t += showfiles.LIFE + 1
        self.assertIsNone(self.s.find(a, "a.stl"))
        self.assertNotEqual(a, self.ticket("a"))

    def test_only_these_files_and_no_longer_allowed(self):
        t = self.ticket(only=frozenset(["a.stl"]))
        self.assertTrue(self.s.find(t, "a.stl"))
        self.assertIsNone(self.s.find(t, "sub/b.png"), "a model file brings nothing else along")
        (self.d / "game.html").write_text("x")
        (self.d / "notes.txt").write_text("x")
        t = self.ticket(only=frozenset(["game.html"]))
        self.assertTrue(self.s.find(t, "sub/b.png"), "a page needs its pictures")
        self.assertIsNone(self.s.find(t, "notes.txt"))
        gone = mock.Mock(side_effect=ValueError)
        self.assertIsNone(self.s.find(self.ticket("z", ok=gone), "a.stl"))

    def test_the_oldest_goes_when_there_are_many(self):
        with mock.patch.object(showfiles, "MAX_TICKETS", 3):
            got = []
            for w in "abcd":
                self.t += 1
                got.append(self.ticket(w))
        self.assertEqual([self.s.has(x) for x in got], [False, True, True, True])


class Files(unittest.TestCase):
    def test_who_a_file_is_from_and_what_to_show(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            for n in ("given.csv", "game.html", "_picture.png", "x.py"):
                (d / n).write_text("x")
            os.utime(d / "given.csv", (1000, 1000))
            files, n = showfiles.listing(d, time.time() - 60)
            self.assertEqual({f["path"]: f.get("by") for f in files}, {"given.csv": "test", "game.html": None, "_picture.png": "check", "x.py": None})
            self.assertEqual(n, 4)
            b = showfiles.best(files)
            self.assertEqual((b["path"], b["shot"]), ("game.html", "_picture.png"))
            self.assertIsNone(showfiles.best([{"path": "x.py", "kind": "text", "size": 5}]))
            with mock.patch.object(showfiles, "MAX_LISTED", 2):
                files, n = showfiles.listing(d)
                self.assertEqual((len(files), n), (2, 4), "what isn't listed is still counted")

    def test_parts(self):
        for h, want in {None: None, "bytes=0-": (0, 9), "bytes=2-4": (2, 4), "bytes=-3": (7, 9), "bytes=5-99": (5, 9), "bytes=10-": False, "bytes=-": None,
                        "bytes=0-1,3-4": None, "bytes=4-2": False}.items():
            self.assertEqual(showfiles.span(h, 10), want, h)
        self.assertIs(showfiles.span("bytes=0-", 0), False)

    def test_the_helper_goes_after_the_doctype(self):
        self.assertTrue(showfiles.with_shim(b"<!-- x --><!DOCTYPE html><p>").startswith(b"<!-- x --><!DOCTYPE html><script>"))
        self.assertTrue(showfiles.with_shim(b"<p>").startswith(b"<script>"))

    def test_rules_never_take_text_from_the_address(self):
        for host, t in (("evil; script-src *", "a" * 32), ("ok:80", "x; y"), ("", "a" * 32)):
            self.assertEqual(showfiles.page_csp(host, t), "sandbox; default-src 'none'; frame-ancestors 'self'")
        c = showfiles.page_csp("127.0.0.1:8080", "a" * 32)
        self.assertNotIn("allow-same-origin", c)
        self.assertNotIn("connect-src 'self'", c)


class Steps(unittest.TestCase):
    def test_events_without_requests_and_a_half_line(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "events.jsonl").write_text("\n".join([json.dumps({"kind": "box", "t": 5}), json.dumps({"kind": "request", "body": "x" * 99}),
                                                       json.dumps({"kind": "response", "calls": [{}, {}], "reasoning": "hm"}), '{"kind": "to']), encoding="utf-8")
            self.assertEqual([(e["kind"], e.get("calls")) for e in testruns._events(d)], [("box", None), ("response", 2)])
            self.assertEqual(testruns._given_until(d), 5.0)
            self.assertEqual(testruns._events(d / "none"), [])

    def test_the_overview_and_one_answer(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            c = root / "cell"
            (c / "work").mkdir(parents=True)
            (c / "work" / "plate.stl").write_bytes(b"solid")
            lab.write_json(c / "result.json", {"passed": True})
            with mock.patch.object(testruns, "cell_dir", lambda *a: c):
                got = testruns.made(root, "r", {"cells": {"0/a/1": {}}})["0/a/1"]
                self.assertEqual((got["best"]["path"], got["files"], got["folder"]), ("plate.stl", 1, c / "work"))
                cell = testruns.get_cell(root, "r", "0/a/1", events=True)
                self.assertEqual((cell["count"], cell["files"][0]["kind"], cell["events"]), (1, "model", []))


class OverHttp(Env):
    auth = '"accounts"'

    def setUp(self):
        super().setUp()
        self.url = self.inproc_gateway()
        self.req(self.url + "/api/account", {"action": "setup", "username": "owner1", "password": "owner-password"})
        self.home = self.tmp / "home"
        (self.home / "out").mkdir(parents=True)
        (self.home / "out" / "game.html").write_text("<!doctype html><script>1</script>")
        (self.home / "clip.mp4").write_bytes(b"0123456789")
        (self.home / "notes.txt").write_text("private")

    def view(self, path, headers=None):
        return self.req(self.url + "/api/tools/view", {"path": str(path)}, headers=headers)

    def test_a_file_from_a_chat(self):
        self.assertEqual(self.view(self.home / "clip.mp4")[0], 403, "not shared")
        self.req(self.url + "/api/tools/access", {"add": str(self.home)})
        code, _, got = self.view(self.home / "clip.mp4")
        self.assertEqual((code, got["files"][0]["kind"]), (200, "video"))
        base = self.url + got["show"]
        code, h, b = self.req(base + "clip.mp4", headers={"Range": "bytes=2-4"}, raw=True)
        self.assertEqual((code, b, h["Content-Range"], h["Accept-Ranges"]), (206, b"234", "bytes 2-4/10", "bytes"))
        self.assertEqual(self.req(base + "clip.mp4", headers={"Range": "bytes=50-"}, raw=True)[0], 416)
        self.assertIn("attachment", self.req(base + "clip.mp4?download=1", raw=True)[1]["Content-Disposition"])
        self.assertEqual(self.req(base + "notes.txt")[0], 404, "only the file that was asked for")
        self.assertEqual(self.req(base + "clip.mp4", {})[0], 405)
        self.assertEqual(self.view(self.home)[0], 400, "never a whole shared folder")
        self.assertEqual(self.view(self.home / "gone.png")[0], 404)
        self.req(self.url + "/api/tools/access", {"remove": str(self.home)})
        self.assertEqual(self.req(base + "clip.mp4")[0], 404, "no longer shared: no longer shown")

    def test_a_page_runs_locked_in(self):
        self.req(self.url + "/api/tools/access", {"add": str(self.home)})
        got = self.view(self.home / "out")[2]
        code, h, b = self.req(self.url + got["show"] + "game.html", raw=True)
        csp = h["Content-Security-Policy"]
        self.assertEqual(code, 200)
        self.assertIn("sandbox allow-scripts allow-pointer-lock;", csp)
        self.assertIn("default-src 'none'", csp)
        self.assertNotIn("allow-same-origin", csp)
        self.assertIn(b"<!doctype html><script>", b)
        code, h, _ = self.req(self.url + got["show"] + "none.html", raw=True)
        self.assertEqual(code, 404)
        self.assertTrue(h["Content-Security-Policy"].startswith("sandbox"), "an error too")
        self.assertNotIn("sandbox", self.req(self.url + "/api/status")[1]["Content-Security-Policy"], "the app's own rules are back")

    def test_not_signed_in_gets_no_ticket(self):
        self.assertEqual(self.view(self.home / "out", LAN)[0], 401)
        self.assertEqual(self.req(self.url + "/api/show/" + "a" * 32 + "/x.html")[0], 404)


if __name__ == "__main__":
    unittest.main()
