"""Mending a model file from two damaged copies (the owner's new PC, 2026-12-15: every download had a few
single-bit flips, in different places each time; its memory flips bits). Where the copies agree a piece is kept;
where they differ the piece is fetched again and a version is kept only once two sources match. A local stand-in
server plays the model host: this proves the logic only, not the real host.
"""
from __future__ import annotations

import hashlib
import http.server
import threading
import unittest
from pathlib import Path
from unittest import mock

from common import Env, aictl  # noqa: F401  (sets up sys.path)

BLOCK = 256 << 10
DATA = aictl.GGUF_MAGIC + bytes((i * 7 + i // 251) % 256 for i in range(3 * (1 << 20)))  # 3 MB + 4: 13 pieces
WANT = hashlib.sha256(DATA).hexdigest()


def flipped(data: bytes, *at: int) -> bytes:
    b = bytearray(data)
    for i in at:
        b[i] ^= 0x10
    return bytes(b)


class Server:
    """Serves DATA. `mangle(start, body, n)` can change the n-th reply; `ranges=False` ignores Range."""

    def __init__(self, mangle=None, ranges=True, range_status=None):
        self.hits = []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):  # noqa: N802
                rng = self.headers.get("Range") if ranges else None
                start, end = 0, len(DATA) - 1
                if rng:
                    a, _, b = rng[6:].partition("-")
                    start, end = int(a), int(b) if b else len(DATA) - 1
                outer.hits.append((start, end) if rng else None)
                if rng and range_status:  # e.g. 429 or 503 for single pieces only
                    self.send_response(range_status)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    self.close_connection = True
                    return
                body = DATA[start:end + 1]
                if mangle:
                    body = mangle(start, body, len(outer.hits))
                self.send_response(206 if rng else 200)
                if rng:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(DATA)}")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                self.close_connection = True

            def log_message(self, *a):
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/m.gguf"


class Base(Env):
    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(aictl, "REPAIR_BLOCK", BLOCK), mock.patch.object(aictl.time, "sleep", lambda s: None),
                  mock.patch("builtins.print")):
            p.start()
            self.addCleanup(p.stop)
        self.d = self.tmp / "dl"
        self.d.mkdir()
        self.dest = self.d / "m.gguf"

    def serve(self, **kw):
        s = Server(**kw)
        self.addCleanup(s.srv.shutdown)
        return s

    def copies(self, *versions):
        names = ["m.gguf.bad"] + [f"m.gguf.bad{i}" for i in range(2, len(versions) + 1)]
        for n, v in zip(names, versions):
            (self.d / n).write_bytes(v)
        return aictl._full_copies(self.dest, len(DATA))

    def mend(self, s, copies, **kw):
        return aictl._repair_from_copies(s.url, self.dest, len(DATA), WANT, copies, **kw)


class Repair(Base):
    def test_flips_in_different_places_are_mended_fetching_only_those_pieces(self):
        a = flipped(DATA, 10, BLOCK * 5 + 3)          # pieces 0 and 5 wrong
        b = flipped(DATA, BLOCK * 2 + 9, BLOCK * 12 + 1)  # pieces 2 and 12 wrong
        s = self.serve()
        self.assertTrue(self.mend(s, self.copies(a, b)))
        self.assertEqual(self.dest.read_bytes(), DATA)
        self.assertEqual(sorted(h[0] for h in s.hits), [0, BLOCK * 2, BLOCK * 5, BLOCK * 12])
        self.assertEqual((self.d / "m.gguf.bad").read_bytes(), a)   # the copies are left as they were
        self.assertEqual((self.d / "m.gguf.bad2").read_bytes(), b)
        self.assertFalse((self.d / "m.gguf.mend").exists())

    def test_a_fetched_piece_that_matches_neither_copy_is_fetched_again(self):
        a, b = flipped(DATA, BLOCK + 1), flipped(DATA, BLOCK * 3 + 2)
        s = self.serve(mangle=lambda start, body, n: flipped(body, 5) if n == 1 else body)  # first fetch flipped too
        self.assertTrue(self.mend(s, self.copies(a, b)))
        self.assertEqual(self.dest.read_bytes(), DATA)
        self.assertEqual([h[0] for h in s.hits], [BLOCK, BLOCK, BLOCK * 3])  # piece 1 needed a second fetch

    def test_two_fresh_fetches_that_agree_win_even_when_both_copies_are_wrong_there(self):
        a, b = flipped(DATA, 100), flipped(DATA, 200)
        s = self.serve(mangle=lambda start, body, n: flipped(body, 7) if n == 1 else body)
        self.assertTrue(self.mend(s, self.copies(a, b)))
        self.assertEqual(self.dest.read_bytes(), DATA)

    def test_a_piece_that_never_comes_out_the_same_twice_gives_up_cleanly(self):
        a, b = flipped(DATA, 100), flipped(DATA, 200)
        s = self.serve(mangle=lambda start, body, n: flipped(body, 300 + n))
        self.assertFalse(self.mend(s, self.copies(a, b)))
        self.assertEqual(len(s.hits), aictl.REPAIR_FETCHES)
        self.assertFalse(self.dest.exists())
        self.assertFalse((self.d / "m.gguf.mend").exists())

    def test_copies_wrong_in_the_same_place_fail_the_checksum_and_are_never_used(self):
        same = flipped(DATA, BLOCK * 3 + 4)
        s = self.serve()
        self.assertFalse(self.mend(s, self.copies(same, same)))
        self.assertEqual(s.hits, [])          # nothing disputed, so nothing fetched
        self.assertFalse(self.dest.exists())  # the wrong result is never put in place
        self.assertTrue((self.d / "m.gguf.mended.bad").exists())

    def test_a_server_that_ignores_range_cannot_be_used_to_mend(self):
        s = self.serve(ranges=False)
        self.assertFalse(self.mend(s, self.copies(flipped(DATA, 11), flipped(DATA, 12))))
        self.assertFalse(self.dest.exists())

    def test_an_http_error_on_a_piece_gives_up_cleanly(self):
        s = self.serve(range_status=503)
        self.assertFalse(self.mend(s, self.copies(flipped(DATA, 11), flipped(DATA, 12))))
        self.assertFalse(self.dest.exists())
        self.assertFalse((self.d / "m.gguf.mend").exists())  # no half-built 30 GB file left behind

    def test_only_the_latest_failed_mend_is_kept(self):
        same = flipped(DATA, BLOCK * 3 + 4)
        s = self.serve()
        copies = self.copies(same, same)
        self.assertFalse(self.mend(s, copies))
        self.assertFalse(self.mend(s, copies))
        self.assertEqual(sorted(p.name for p in self.d.iterdir()), ["m.gguf.bad", "m.gguf.bad2", "m.gguf.mended.bad"])

    def test_one_copy_is_not_enough(self):
        s = self.serve()
        self.assertFalse(self.mend(s, self.copies(flipped(DATA, 11))))
        self.assertEqual(s.hits, [])

    def test_three_copies_settle_most_pieces_without_fetching(self):
        s = self.serve()
        self.assertTrue(self.mend(s, self.copies(flipped(DATA, 11), flipped(DATA, BLOCK * 2 + 1), flipped(DATA, BLOCK * 4))))
        self.assertEqual(s.hits, [])
        self.assertEqual(self.dest.read_bytes(), DATA)

    def test_only_complete_gguf_copies_count(self):
        (self.d / "m.gguf.bad").write_bytes(flipped(DATA, 11))
        (self.d / "m.gguf.bad2").write_bytes(DATA[:1000])                  # short: not a copy
        (self.d / "m.gguf.bad3").write_bytes(b"XXXX" + DATA[4:])          # not a GGUF start
        (self.d / "m.gguf.mended.bad").write_bytes(DATA)                  # not one of ours
        self.assertEqual([p.name for p in aictl._full_copies(self.dest, len(DATA))], ["m.gguf.bad"])

    def test_stopping_removes_the_half_built_file_and_keeps_the_copies(self):
        s = self.serve()
        copies = self.copies(flipped(DATA, 11), flipped(DATA, 12))
        with self.assertRaises(aictl.Stopped):  # a cancel is its own kind of error, not recognised by its text
            self.mend(s, copies, on_progress=lambda p: False)
        self.assertFalse((self.d / "m.gguf.mend").exists())
        self.assertEqual(len(aictl._full_copies(self.dest, len(DATA))), 2)


class PullMends(Base):
    def pull(self, s):
        files = [{"name": "m.gguf", "url": s.url, "size": len(DATA), "sha256": WANT}]
        cfg = {"models": {"m": {"repo": "x/y", "quant": "Q"}}, "profiles": {}, "engine": {}}
        with mock.patch.object(aictl, "source_files", lambda m: files), \
                mock.patch.object(aictl, "model_dir", lambda c, m: self.d):
            aictl.cmd_pull(cfg, "m")

    def test_pull_mends_from_the_two_copies_already_there_without_a_full_download(self):
        self.copies(flipped(DATA, 10), flipped(DATA, BLOCK * 7))
        s = self.serve()
        self.pull(s)
        self.assertEqual(self.dest.read_bytes(), DATA)
        self.assertNotIn(None, s.hits)  # no whole-file download, only pieces
        self.assertEqual(len(s.hits), 2)

    def test_a_second_damaged_download_is_mended_straight_away(self):
        self.copies(flipped(DATA, 10))
        # whole-file downloads come out damaged (elsewhere); single pieces arrive right
        s = self.serve(mangle=lambda start, body, n: flipped(body, BLOCK * 9) if len(body) == len(DATA) else body)
        self.pull(s)
        self.assertEqual(self.dest.read_bytes(), DATA)
        self.assertEqual(s.hits[0], None)
        self.assertEqual(len(s.hits), 3)  # one full download, then pieces 0 and 9

    def test_an_http_error_while_mending_falls_back_to_a_normal_download(self):
        self.copies(flipped(DATA, 10), flipped(DATA, BLOCK * 7))
        s = self.serve(range_status=429)
        self.pull(s)
        self.assertEqual(self.dest.read_bytes(), DATA)
        self.assertIn(None, s.hits)  # the whole file was downloaded after the mend gave up
        self.assertFalse((self.d / "m.gguf.mend").exists())

    def test_a_mend_left_by_a_crash_is_removed_before_the_next_pull(self):
        (self.d / "m.gguf.mend").write_bytes(b"GGUF" + b"\0" * 1000)
        s = self.serve()
        self.pull(s)
        self.assertEqual(self.dest.read_bytes(), DATA)
        self.assertFalse((self.d / "m.gguf.mend").exists())

    def lockfile(self):
        return aictl.RUN / f"pull-{hashlib.sha256(str(self.d.resolve()).lower().encode()).hexdigest()[:16]}.lock"

    def test_a_second_pull_of_the_same_model_is_refused_and_touches_nothing(self):
        aictl.RUN.mkdir(parents=True, exist_ok=True)
        self.lockfile().write_text(str(__import__("os").getpid()))  # a live download holds it
        (self.d / "m.gguf.mend").write_bytes(b"GGUF" + bytes(100))  # that download's mend in progress
        s = self.serve()
        with self.assertRaisesRegex(aictl.AiError, "already being downloaded"):
            self.pull(s)
        self.assertTrue((self.d / "m.gguf.mend").exists())
        self.assertEqual(s.hits, [])

    def test_an_empty_lock_of_a_download_just_starting_counts_as_taken(self):
        aictl.RUN.mkdir(parents=True, exist_ok=True)
        self.lockfile().write_text("")  # created, pid not written yet
        s = self.serve()
        with self.assertRaisesRegex(aictl.AiError, "already being downloaded"):
            self.pull(s)
        self.assertTrue(self.lockfile().exists())  # not taken from the other download
        self.assertEqual(s.hits, [])

    def test_an_empty_lock_older_than_the_grace_time_is_left_over_and_taken(self):
        aictl.RUN.mkdir(parents=True, exist_ok=True)
        self.lockfile().write_text("")
        old = __import__("time").time() - aictl.LOCK_GRACE - 5
        __import__("os").utime(self.lockfile(), (old, old))
        self.pull(self.serve())
        self.assertEqual(self.dest.read_bytes(), DATA)
        self.assertFalse(self.lockfile().exists())

    def test_an_empty_lock_dated_in_the_future_is_not_young_forever(self):
        # the clock moved back after a crash: the lock's age counts by its distance from now
        aictl.RUN.mkdir(parents=True, exist_ok=True)
        self.lockfile().write_text("")
        future = __import__("time").time() + aictl.LOCK_GRACE + 3600
        __import__("os").utime(self.lockfile(), (future, future))
        self.pull(self.serve())
        self.assertEqual(self.dest.read_bytes(), DATA)

    def test_a_lock_that_cant_be_read_counts_as_just_starting_only_for_the_grace_time(self):
        aictl.RUN.mkdir(parents=True, exist_ok=True)
        self.lockfile().write_text("1234")
        real = Path.read_text
        unreadable = lambda p, *a, **k: (_ for _ in ()).throw(PermissionError("locked")) if p.suffix == ".lock" else real(p, *a, **k)
        with mock.patch.object(Path, "read_text", unreadable):
            with self.assertRaisesRegex(aictl.AiError, "already being downloaded"):
                self.pull(self.serve())  # young: maybe still being written
            old = __import__("time").time() - aictl.LOCK_GRACE - 5
            __import__("os").utime(self.lockfile(), (old, old))
            self.pull(self.serve())  # old and still unreadable: left over, taken
        self.assertEqual(self.dest.read_bytes(), DATA)

    def test_a_lock_left_by_a_crashed_download_is_taken_over_and_removed_after(self):
        aictl.RUN.mkdir(parents=True, exist_ok=True)
        self.lockfile().write_text("0")
        with mock.patch.object(aictl, "pid_alive", lambda pid: False):
            self.pull(self.serve())
        self.assertEqual(self.dest.read_bytes(), DATA)
        self.assertFalse(self.lockfile().exists())

    def test_when_mending_fails_the_message_names_memory_and_nothing_wrong_is_kept(self):
        self.copies(flipped(DATA, 10))
        s = self.serve(mangle=lambda start, body, n: flipped(body, 20 + n))  # every reply different
        with self.assertRaisesRegex(aictl.AiError, "(?s)don.t match.*memory"):
            self.pull(s)
        self.assertFalse(self.dest.exists())


if __name__ == "__main__":
    unittest.main()
