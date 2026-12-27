"""Downloads on a connection that keeps dropping (the owner's new PC, 2026-12-15: "checksum mismatch" on every
model). Python's HTTP reader just stops when a connection ends early, with no error, so the download has to
notice it is short and carry on. A local stand-in server cuts the connection: this proves the plumbing only.
"""
from __future__ import annotations

import hashlib
import http.server
import threading
import unittest
from unittest import mock

from common import Env, aictl  # noqa: F401  (sets up sys.path)

DATA = aictl.GGUF_MAGIC + bytes(range(256)) * (12 << 10)  # ~3 MB
CUT = 700_000  # each reply sends at most this much, then hangs up


class Server:
    def __init__(self, data=DATA, cut=CUT, honour_range=True, extra=b""):
        self.hits = []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):  # noqa: N802
                rng = self.headers.get("Range")
                start = int(rng[6:].split("-")[0]) if rng and honour_range else 0
                outer.hits.append(start)
                body = data[start:] + extra
                self.send_response(206 if start else 200)
                if start:
                    self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body[:cut] if cut else body)
                self.close_connection = True

            def log_message(self, *a):
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/m.gguf"


class Drops(Env):
    def serve(self, **kw):
        s = Server(**kw)
        self.addCleanup(s.srv.shutdown)
        return s

    def setUp(self):
        super().setUp()
        p = mock.patch.object(aictl.time, "sleep", lambda s: None)
        p.start()
        self.addCleanup(p.stop)

    def test_cut_connections_are_picked_up_where_they_stopped(self):
        s = self.serve()
        dest = self.tmp / "m.gguf"
        seen = []
        aictl.download(s.url, dest, len(DATA), lambda p: seen.append(p) or True, magic=aictl.GGUF_MAGIC)
        self.assertEqual(dest.read_bytes(), DATA)
        self.assertGreater(len(s.hits), 3)
        self.assertEqual(s.hits[1], CUT)  # carried on from where the first reply ended, not from zero

    def test_without_a_known_size_the_reply_length_is_the_size(self):
        s = self.serve()
        dest = self.tmp / "m.gguf"
        aictl.download(s.url, dest, None, lambda p: True)
        self.assertEqual(dest.read_bytes(), DATA)

    def test_a_server_that_ignores_range_starts_over_cleanly(self):
        s = self.serve(cut=0, honour_range=False)
        dest = self.tmp / "m.gguf"
        dest.with_name("m.gguf.part").write_bytes(DATA[:1000])
        aictl.download(s.url, dest, len(DATA), lambda p: True, magic=aictl.GGUF_MAGIC)
        self.assertEqual(dest.read_bytes(), DATA)

    def test_a_dead_connection_gives_up_and_keeps_the_part(self):
        s = self.serve(data=DATA, cut=1)  # never gets further than... one byte, then nothing new
        dest = self.tmp / "m.gguf"
        dest.with_name("m.gguf.part").write_bytes(DATA[:10])
        with mock.patch.object(aictl, "DOWNLOAD_TRIES", 3):
            # each reply adds one byte, so it keeps going: stop it after a few rounds instead
            calls = []
            with self.assertRaisesRegex(aictl.AiError, "stopped"):
                aictl.download(s.url, dest, len(DATA), lambda p: calls.append(p) or len(calls) < 20,
                               magic=aictl.GGUF_MAGIC)
        self.assertGreater(dest.with_name("m.gguf.part").stat().st_size, 10)
        self.assertFalse(dest.exists())

    def test_no_progress_at_all_gives_up_with_the_part_kept(self):
        s = self.serve(cut=0)
        s.srv.shutdown()
        s.srv.server_close()  # nothing listens any more: connection refused every time
        dest = self.tmp / "m.gguf"
        dest.with_name("m.gguf.part").write_bytes(DATA[:10])
        with mock.patch.object(aictl, "DOWNLOAD_TRIES", 3), self.assertRaisesRegex(aictl.AiError, "3 times in a row"):
            aictl.download(s.url, dest, len(DATA), lambda p: True, magic=aictl.GGUF_MAGIC)
        self.assertEqual(dest.with_name("m.gguf.part").read_bytes(), DATA[:10])

    def test_more_bytes_than_promised_is_kept_aside(self):
        s = self.serve(cut=0, extra=b"junk")
        dest = self.tmp / "m.gguf"
        with self.assertRaisesRegex(aictl.AiError, "bigger than"):
            aictl.download(s.url, dest, len(DATA), lambda p: True, magic=aictl.GGUF_MAGIC)
        self.assertTrue(dest.with_name("m.gguf.bad").exists())
        self.assertFalse(dest.exists())

    def test_bad_files_are_never_overwritten(self):
        a = self.tmp / "x.gguf"
        for i in range(3):
            a.write_bytes(bytes([i]))
            aictl._keep_bad(a)
        self.assertEqual([(self.tmp / n).read_bytes() for n in ("x.gguf.bad", "x.gguf.bad2", "x.gguf.bad3")],
                         [b"\0", b"\1", b"\2"])


class PullAfterOldTruncation(Env):
    """What the new PC has now: each model's first file cut short and kept as .bad by the old version."""

    def test_pull_carries_on_from_a_short_bad_file_and_checks_it(self):
        s = Server(cut=0)
        self.addCleanup(s.srv.shutdown)
        d = self.tmp / "dl"
        d.mkdir()
        files = [{"name": "m.gguf", "url": s.url, "size": len(DATA), "sha256": hashlib.sha256(DATA).hexdigest()}]
        (d / "m.gguf.bad").write_bytes(DATA[:1_000_000])
        cfg = {"models": {"m": {"repo": "x/y", "quant": "Q"}}, "profiles": {}, "engine": {}}
        with mock.patch.object(aictl, "source_files", lambda m: files), \
                mock.patch.object(aictl, "model_dir", lambda c, m: d), \
                mock.patch("builtins.print"):
            aictl.cmd_pull(cfg, "m")
        self.assertEqual((d / "m.gguf").read_bytes(), DATA)
        self.assertFalse((d / "m.gguf.bad").exists())
        self.assertEqual(s.hits, [1_000_000])  # only the missing end was fetched

    def test_a_full_size_bad_file_is_not_reused(self):
        s = Server(cut=0)
        self.addCleanup(s.srv.shutdown)
        d = self.tmp / "dl"
        d.mkdir()
        files = [{"name": "m.gguf", "url": s.url, "size": len(DATA), "sha256": hashlib.sha256(DATA).hexdigest()}]
        (d / "m.gguf.bad").write_bytes(b"GGUF" + b"\0" * (len(DATA) - 4))  # complete but wrong: really bad
        cfg = {"models": {"m": {"repo": "x/y", "quant": "Q"}}, "profiles": {}, "engine": {}}
        with mock.patch.object(aictl, "source_files", lambda m: files), \
                mock.patch.object(aictl, "model_dir", lambda c, m: d), \
                mock.patch("builtins.print"):
            aictl.cmd_pull(cfg, "m")
        self.assertEqual((d / "m.gguf").read_bytes(), DATA)
        self.assertTrue((d / "m.gguf.bad").exists())  # left where it was
        self.assertEqual(s.hits, [0])


if __name__ == "__main__":
    unittest.main()
