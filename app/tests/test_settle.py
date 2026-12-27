"""v57: after a request to the model is cancelled (Stop, a note that cuts in, a retry), the next one waits until the
engine has let go of it.

Seen on a slow PC (4 GB Quadro M2000): the next request arrived ~85 ms before llama-server had released the cancelled
one, so it went to an empty slot and read the whole 34k-token chat again (12 tokens/s), and the two copies didn't fit:
the engine crashed. llama-server notices a closed connection only between steps, and sends nothing while it reads a
prompt, so the gateway also has to notice a browser that went away by itself.

A stand-in engine here behaves like that: silent while "reading", and busy for a while after its client goes.
"""
from __future__ import annotations

import socket
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from common import Env

READ_S = 1.0       # silent "prompt reading"
NOTICE_S = 0.6     # how long the engine stays busy after its client went


class Engine:
    def __init__(self, port: int):
        self.busy = 0
        self.arrivals: list[dict] = []
        self.lock = threading.Lock()
        eng = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path == "/slots":
                    with eng.lock:
                        n = eng.busy
                    out = json.dumps([{"id": i, "is_processing": n > i} for i in range(4)]).encode()
                elif self.path == "/health":
                    out = b'{"status":"ok"}'
                else:
                    out = b"{}"
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                with eng.lock:
                    eng.arrivals.append({"tag": body.get("tag"), "busy": eng.busy, "at": time.time()})
                    eng.busy += 1
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                try:
                    time.sleep(READ_S)
                    for i in range(int(body.get("chunks", 40))):
                        self.wfile.write(f'data: {{"i": {i}}}\n\n'.encode())
                        self.wfile.flush()
                        time.sleep(0.05)
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                except OSError:
                    time.sleep(NOTICE_S)  # llama-server lets go of a cancelled task only at its next step
                finally:
                    with eng.lock:
                        eng.busy -= 1

        self.srv = ThreadingHTTPServer(("127.0.0.1", port), H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class Settle(Env):
    def setUp(self):
        super().setUp()
        self.engine = Engine(self.engine_port)
        self.addCleanup(self.engine.close)
        self.url = self.inproc_gateway()
        self.port = int(self.url.rsplit(":", 1)[1])

    def open(self, tag, chunks=40):
        """A streaming request on a plain socket (closing it is the browser's Stop); returns (socket, read-all)."""
        body = json.dumps({"tag": tag, "stream": True, "chunks": chunks}).encode()
        s = socket.create_connection(("127.0.0.1", self.port), timeout=30)
        s.sendall(b"POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
                  b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)

        def read_all():
            out = b""
            while chunk := s.recv(65536):
                out += chunk
            return out
        return s, read_all

    def arrival(self, tag):
        for _ in range(200):
            for a in self.engine.arrivals:
                if a["tag"] == tag:
                    return a
            time.sleep(0.02)
        self.fail(f"{tag} never reached the engine")

    def test_after_a_stop_the_next_request_waits_for_the_engine_to_let_go(self):
        c, _ = self.open("first")
        self.arrival("first")
        time.sleep(0.2)  # the engine is still "reading": it sends nothing
        c.close()   # Stop in the browser
        t0 = time.time()
        c2, r2 = self.open("second", chunks=3)
        second = self.arrival("second")
        self.assertEqual(second["busy"], 0, "the new request reached the engine while the stopped one still held a slot")
        self.assertIn(b"[DONE]", r2())
        c2.close()
        self.assertLess(second["at"] - t0, 5, "it waits only until the engine lets go")

    def test_a_stop_cancels_in_the_engine_even_while_it_sends_nothing(self):
        c, _ = self.open("first")
        self.arrival("first")
        c.close()
        # the gateway closes upstream within its half-second check, so the engine's first write fails
        for _ in range(100):
            if self.engine.busy == 0:
                break
            time.sleep(0.05)
        self.assertEqual(self.engine.busy, 0)
        self.assertGreater(self.gw.cancelled_at, 0)

    def test_two_people_at_once_are_not_held_up(self):
        a, ra = self.open("alice", chunks=10)
        self.arrival("alice")
        t0 = time.time()
        b, rb = self.open("bob", chunks=3)
        bob = self.arrival("bob")
        self.assertEqual(bob["busy"], 1, "no cancel: the second request goes straight through")
        self.assertLess(bob["at"] - t0, 0.5)
        self.assertIn(b"[DONE]", rb())
        self.assertIn(b"[DONE]", ra())
        a.close(); b.close()

    def test_settle_gives_up_without_slots(self):
        self.gw.cancelled_at = time.time()
        self.engine.close()  # no engine at all
        self.assertLess(self.gw.settle(), 5.0)  # a refused connection takes ~2 s on Windows


if __name__ == "__main__":
    unittest.main()
