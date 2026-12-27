"""Tests for gateway.py: static app, streaming proxy + cancel, status, profile switching, auth, chat history.

Run from the project folder:  python -m unittest discover -s tests -v
All against the stand-in llama-server (no model, no GPU, no internet).
"""
import http.client
import json
import os
import socket
import threading
import time
import unittest
from unittest import mock

from common import Env, aictl, gateway, free_port


class Static(Env):
    def test_app_files_headers_and_traversal(self):
        url = self.inproc_gateway()
        code, h, body = self.req(url + "/", raw=True)
        self.assertEqual(code, 200)
        self.assertIn(b"<!DOCTYPE html>", body)
        self.assertIn("default-src 'self'", h["Content-Security-Policy"])
        self.assertEqual(h["X-Content-Type-Options"], "nosniff")
        self.assertEqual(h["Cache-Control"], "no-cache")
        code, h, _ = self.req(url + "/vendor/marked.esm.js", raw=True)
        self.assertEqual((code, h["Content-Type"].split(";")[0]), (200, "text/javascript"))
        self.assertIn("immutable", h["Cache-Control"])
        code, h, _ = self.req(url + "/vendor/fonts/inter-latin-wght-normal.woff2", raw=True)
        self.assertEqual(h["Content-Type"], "font/woff2")
        for bad in ("/../aictl.py", "/%2e%2e/aictl.py", "/..%2Fgateway.py", "/nope.js"):
            self.assertEqual(self.req(url + bad, raw=True)[0], 404, bad)
        self.assertIn(b"<!DOCTYPE html>", self.req(url + "/chat/abc", raw=True)[2])  # app route
        etag = self.req(url + "/", raw=True)[1]["ETag"]
        self.assertEqual(self.req(url + "/", headers={"If-None-Match": etag}, raw=True)[0], 304)


class Engine(Env):
    fake_env = {"FAKE_DELAY": "0.02"}

    def test_status_stopped_then_ready_with_props(self):
        url = self.inproc_gateway()
        st = self.req(url + "/api/status")[2]
        self.assertEqual(st["engine"]["state"], "stopped")
        self.assertEqual(self.req(url + "/v1/models")[2]["error"]["code"], "engine_stopped")
        self.start_engine("chat")
        st = self.req(url + "/api/status")[2]
        self.assertEqual(st["engine"]["state"], "ready")
        self.assertEqual((st["engine"]["n_ctx"], st["engine"]["vision"], st["engine"]["model"]), (4096, True, "big"))
        self.assertTrue(st["storage"]["server"])
        self.assertGreater(st["system"]["ram_total"], 0)

    def test_stream_passes_through_and_cancel_reaches_engine(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        port = int(url.rsplit(":", 1)[1])
        body = json.dumps({"messages": [{"role": "user", "content": "long please"}], "stream": True})
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        t0 = time.time()
        conn.request("POST", "/v1/chat/completions", body, {"Content-Type": "application/json"})
        sock = conn.sock
        resp = conn.getresponse()
        self.assertEqual(resp.getheader("Content-Type"), "text/event-stream")
        first = resp.readline()
        self.assertTrue(first.startswith(b"data:"))
        self.assertLess(time.time() - t0, 2.0)  # 400 words × 20 ms = 8 s if it were buffered
        sock.shutdown(socket.SHUT_RDWR)  # the browser's Stop button
        sock.close()
        for _ in range(50):
            if any(e.get("cancelled") for e in self.fake_events()):
                break
            time.sleep(0.1)
        self.assertTrue(any(e.get("cancelled") for e in self.fake_events()), "engine never saw the cancel")

    def test_full_stream_includes_timings(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        code, _, raw = self.req(url + "/v1/chat/completions",
                                {"messages": [{"role": "user", "content": "markdown"}], "stream": True}, raw=True)
        self.assertEqual(code, 200)
        text = raw.decode()
        self.assertIn('"timings"', text)
        self.assertIn("[DONE]", text)
        self.assertIn("reasoning_content", text)

    def test_lora_endpoint_forwards(self):
        self.start_engine("tuned")
        url = self.inproc_gateway()
        out = self.req(url + "/api/lora", [{"id": 0, "scale": 0.3}])[2]
        self.assertEqual(out[0]["scale"], 0.3)
        self.assertEqual(self.req(url + "/lora-adapters")[2][0]["scale"], 0.3)


class Switching(Env):
    fake_env = {"FAKE_LOAD_SECONDS": "1.5"}

    def test_profile_switch_loading_busy_then_ready(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        code, _, out = self.req(url + "/api/profile", {"name": "tuned"})
        self.assertEqual(code, 202)
        self.assertEqual(self.req(url + "/api/profile", {"name": "chat"})[0], 409)
        st = self.req(url + "/api/status")[2]["engine"]
        self.assertEqual((st["state"], st["profile"]), ("loading", "tuned"))
        for _ in range(100):
            st = self.req(url + "/api/status")[2]["engine"]
            if st["state"] == "ready":
                break
            time.sleep(0.1)
        self.assertEqual((st["state"], st["profile"], st["model"]), ("ready", "tuned", "small"))
        self.assertEqual(self.req(url + "/api/profile", {"name": "nope"})[0], 400)

    def test_profiles_listing(self):
        url = self.inproc_gateway()
        out = self.req(url + "/api/profiles")[2]
        self.assertEqual(out["default"], "chat")
        self.assertEqual(out["profiles"]["tuned"]["loras"][0]["file"], "style.gguf")
        self.assertTrue(out["models"]["big"]["vision"])
        self.assertTrue(out["models"]["small"]["downloaded"])


class Auth(Env):
    require_token = "true"
    token = "correct-horse-battery-staple"

    def test_token_cookie_and_rate_limit(self):
        url = self.inproc_gateway()
        st = self.req(url + "/api/status")[2]
        self.assertEqual((st["auth"]["required"], st["auth"]["ok"]), (True, False))
        self.assertNotIn("engine", st)
        self.assertEqual(self.req(url + "/", raw=True)[0], 200)  # the login screen still loads
        self.assertEqual(self.req(url + "/api/profiles")[0], 401)
        self.assertEqual(self.req(url + "/v1/models")[0], 401)
        ok = {"Authorization": f"Bearer {self.token}"}
        self.assertEqual(self.req(url + "/api/profiles", headers=ok)[0], 200)
        self.assertEqual(self.req(url + "/api/profiles", headers={"Authorization": "Bearer nope"})[0], 401)
        code, h, _ = self.req(url + "/api/login", {"token": self.token})
        self.assertEqual(code, 200)
        cookie = h["Set-Cookie"].split(";")[0]
        self.assertIn("HttpOnly", h["Set-Cookie"])
        self.assertEqual(self.req(url + "/api/profiles", headers={"Cookie": cookie})[0], 200)
        self.assertTrue(self.req(url + "/api/status", headers={"Cookie": cookie})[2]["auth"]["ok"])
        forged = cookie.split(".")[0] + ".deadbeef"
        self.assertEqual(self.req(url + "/api/profiles", headers={"Cookie": forged})[0], 401)
        with mock.patch("gateway.time.sleep"):
            codes = [self.req(url + "/api/login", {"token": "wrong"})[0] for _ in range(11)]
        self.assertEqual(codes[:10], [401] * 10)
        self.assertEqual(codes[10], 429)

    def test_refuses_to_start_without_token(self):
        with mock.patch.dict(os.environ, {"AI_TOKEN": ""}):
            with self.assertRaisesRegex(aictl.AiError, "AI_TOKEN"):
                aictl.check_server_auth(self.cfg)


class History(Env):
    max_upload_mb = 1

    def chat(self, cid, updated, text="hello there", title="Greeting"):
        return {"id": cid, "title": title, "created": 1, "updated": updated, "profile": "chat",
                "messages": [{"id": "m1", "role": "user", "content": text}]}

    def test_crud_search_conflict_import_export(self):
        url = self.inproc_gateway()
        a, b = "chat-aaaa1111", "chat-bbbb2222"
        self.assertEqual(self.req(url + f"/api/chats/{a}", self.chat(a, 10), "PUT")[0], 200)
        self.req(url + f"/api/chats/{b}", self.chat(b, 20, "about IDOR testing", "Security"), "PUT")
        lst = self.req(url + "/api/chats")[2]
        self.assertEqual([c["id"] for c in lst], [b, a])
        self.assertEqual(lst[0]["count"], 1)
        self.assertEqual([c["id"] for c in self.req(url + "/api/chats?q=idor")[2]], [b])
        # an older copy doesn't overwrite a newer one
        stored = self.req(url + f"/api/chats/{a}", self.chat(a, 5, "stale"), "PUT")[2]
        self.assertEqual(stored["updated"], 10)
        self.assertEqual(self.req(url + f"/api/chats/{a}")[2]["messages"][0]["content"], "hello there")
        self.assertEqual(self.req(url + "/api/chats/BAD!id", self.chat("x", 1), "PUT")[0], 400)
        self.assertEqual(self.req(url + f"/api/chats/{a}", {**self.chat(a, 30), "id": b}, "PUT")[0], 400)
        code, h, allc = self.req(url + "/api/chats/export")
        self.assertIn("attachment", h["Content-Disposition"])
        self.assertEqual(len(allc), 2)
        self.assertEqual(self.req(url + f"/api/chats/{a}", method="DELETE")[0], 200)
        self.assertEqual(self.req(url + f"/api/chats/{a}")[0], 404)
        out = self.req(url + "/api/chats/import", [self.chat(a, 40), self.chat(b, 1), {"id": "!!"}])[2]
        self.assertEqual(out, {"imported": 1, "skipped": 2})
        self.assertFalse(list((self.tmp / "data" / "chats").glob("*.tmp")))
        big = "x" * (2 * 2**20)
        self.assertEqual(self.req(url + f"/api/chats/{a}", self.chat(a, 50, big), "PUT")[0], 413)


class HistoryOff(Env):
    history = "false"

    def test_history_off(self):
        url = self.inproc_gateway()
        self.assertFalse(self.req(url + "/api/status")[2]["storage"]["server"])
        self.assertEqual(self.req(url + "/api/chats")[2]["error"]["code"], "history_off")


def wait_for(fn, timeout=10.0):
    """Poll fn until truthy. A refused/reset connection counts as "not yet" (the gateway may be re-listening)."""
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = fn()
        except OSError:
            v = None
        if v:
            return v
        time.sleep(0.05)
    return fn()


class ModelMemory(Env):
    """Free memory / load model, from the app (`/api/server`) and the idle timer."""

    def test_unload_then_load(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        pid = aictl.read_state()["engine"]["pid"]
        self.assertEqual(self.req(url + "/api/server", {"action": "unload"})[0], 200)
        st = self.req(url + "/api/status")[2]["engine"]
        self.assertEqual((st["state"], st["unloaded"]), ("stopped", "manual"))
        self.assertFalse(aictl.pid_alive(pid))
        err = self.req(url + "/v1/models")[2]["error"]
        self.assertEqual(err["code"], "engine_stopped")
        self.assertIn("unloaded", err["message"])
        self.assertEqual(self.req(url + "/api/server", {"action": "load"})[0], 202)
        st = wait_for(lambda: (s := self.req(url + "/api/status")[2]["engine"])["state"] == "ready" and s)
        self.assertEqual((st["profile"], st["unloaded"]), ("chat", None))
        self.assertEqual(self.req(url + "/api/server", {"action": "nope"})[0], 400)

    def test_idle_unload_and_setting_is_saved(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        code, _, out = self.req(url + "/api/server", {"action": "idle", "minutes": 0.01})
        self.assertEqual((code, out["idle_minutes"]), (200, 0.01))
        self.assertIn("idle_unload_minutes = 0.01", self.cfg_path.read_text())
        self.assertEqual(self.req(url + "/api/server", {"action": "idle", "minutes": -1})[0], 400)
        threading.Thread(target=self.gw.idle_watch, daemon=True).start()
        self.addCleanup(setattr, self.gw, "exiting", True)
        st = wait_for(lambda: (s := self.req(url + "/api/status")[2]["engine"])["state"] == "stopped" and s)
        self.assertEqual(st["unloaded"], "idle")

    def test_busy_stream_is_not_unloaded(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        self.gw.touch(+1)  # a reply is streaming
        self.gw.idle_minutes = 0.002
        threading.Thread(target=self.gw.idle_watch, daemon=True).start()
        self.addCleanup(setattr, self.gw, "exiting", True)
        time.sleep(1)
        self.assertEqual(self.req(url + "/api/status")[2]["engine"]["state"], "ready")
        self.gw.touch(-1)
        self.assertTrue(wait_for(lambda: self.req(url + "/api/status")[2]["engine"]["state"] == "stopped"))


class RequestChecks(Env):
    """Other websites can't drive the app (CSRF) and can't reach it by a rebound DNS name."""

    def test_origin_and_host(self):
        url = self.inproc_gateway()
        port = url.rsplit(":", 1)[1]
        bad = self.req(url + "/api/server", {"action": "idle", "minutes": 5}, headers={"Origin": "http://evil.example"})
        self.assertEqual((bad[0], bad[2]["error"]["code"]), (403, "bad_origin"))
        bad = self.req(url + "/v1/chat/completions", {"messages": []}, headers={"Origin": "null"})
        self.assertEqual(bad[0], 403)
        ok = self.req(url + "/api/server", {"action": "idle", "minutes": 5},
                      headers={"Origin": f"http://127.0.0.1:{port}"})
        self.assertEqual(ok[0], 200)
        self.assertEqual(self.req(url + "/api/status", headers={"Origin": "http://evil.example"})[0], 200)  # reads ok
        bad = self.req(url + "/api/status", headers={"Host": f"evil.example:{port}"})
        self.assertEqual((bad[0], bad[2]["error"]["code"]), (403, "bad_host"))
        self.assertEqual(self.req(url + "/api/status", headers={"Host": f"localhost:{port}"})[0], 200)
        self.assertEqual(self.req(url + "/", headers={"Host": "evil.example"}, raw=True)[0], 200)  # static is public


class Sharing(Env):
    """Settings → Server → Share on my network: rewrites config, makes a password, re-listens, keeps you signed in."""

    def serve(self):
        srv, gw = gateway.make_server(aictl, self.cfg)
        self.gw = gw
        t = threading.Thread(target=self.quiet, args=(gateway.serve_loop, gw, srv), daemon=True)
        t.start()
        self.addCleanup(lambda: (setattr(gw, "exiting", True), gw.server and gw.server.shutdown()))
        return f"http://127.0.0.1:{self.gw_port}", t

    def test_share_on_off_and_shutdown(self):
        self.start_engine("chat")
        engine_pid = aictl.read_state()["engine"]["pid"]
        url, thread = self.serve()
        info = self.req(url + "/api/server")[2]
        self.assertEqual((info["sharing"], info["local"]), (False, True))
        self.assertNotIn("qr_svg", info)

        code, h, _ = self.req(url + "/api/server", {"action": "share", "on": True})
        self.assertEqual(code, 200)
        cookie = h["Set-Cookie"].split(";")[0]
        self.assertTrue(cookie.startswith("ai_session="))
        tok = aictl.dotenv()["AI_TOKEN"]
        self.assertGreaterEqual(len(tok), 40)
        if os.name == "posix":
            self.assertEqual(oct((self.tmp / ".env").stat().st_mode & 0o777), "0o600")
        self.assertIn('host = "0.0.0.0"', self.cfg_path.read_text())
        # the gateway re-listens on all addresses; the password is now required
        self.assertTrue(wait_for(lambda: self.gw.server and self.gw.server.server_address[0] == "0.0.0.0"))
        self.assertTrue(wait_for(lambda: self.req(url + "/api/status")[0] == 200))
        self.assertEqual(self.req(url + "/api/server")[0], 401)
        info = self.req(url + "/api/server", headers={"Cookie": cookie})[2]
        self.assertTrue(info["sharing"])
        if info["urls"]:
            self.assertIn("<svg", info["qr_svg"])
            self.assertEqual(info["link"], f"{info['urls'][0]}/#token={tok}")  # for the installer on another PC
            lan = info["urls"][0]
            self.assertEqual(self.req(lan + "/api/status")[0], 200)  # reachable on the LAN address
            remote = self.req(lan + "/api/server", headers={"Cookie": cookie})[2]
            self.assertNotIn("link", remote)  # only this PC gets the password as text
        self.assertEqual(aictl.read_state()["engine"]["pid"], engine_pid)  # the model stayed loaded

        code, _, _ = self.req(url + "/api/server", {"action": "share", "on": False},
                              headers={"Cookie": cookie})
        self.assertEqual(code, 200)
        self.assertIn('host = "127.0.0.1"', self.cfg_path.read_text())
        self.assertEqual(aictl.dotenv()["AI_TOKEN"], tok)  # the password is kept for next time
        self.assertTrue(wait_for(lambda: self.gw.server.server_address[0] == "127.0.0.1"))
        self.assertTrue(wait_for(lambda: self.req(url + "/api/status")[0] == 200))
        self.assertEqual(self.req(url + "/api/server")[0], 200)  # this PC only: no password needed again

        self.assertEqual(self.req(url + "/api/server", {"action": "shutdown"})[0], 200)
        thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertFalse(aictl.pid_alive(engine_pid))

    def test_share_refused_for_remote_and_other_devices(self):
        url = self.inproc_gateway()
        self.cfg["client"]["server"] = "http://10.0.0.9:8080"
        self.assertEqual(self.req(url + "/api/server", {"action": "share", "on": True})[0], 400)
        self.cfg["client"]["server"] = "local"
        with mock.patch.object(aictl, "is_loopback", return_value=False):
            for act in ("share", "shutdown", "shortcuts"):
                self.assertEqual(self.req(url + "/api/server", {"action": act, "on": True})[0], 403, act)


class Relay(Env):
    """Settings → Server → "AI runs on": this PC's gateway relays to the PC that runs the AI."""
    token = "s3cret-relay-token"
    fake_env = {"FAKE_DELAY": "0.02"}

    def setUp(self):
        super().setUp()
        self.start_engine("chat")
        # "the other PC": a gateway with its own engine and a password
        self.remote = self.inproc_gateway({**self.cfg, "server": {**self.cfg["server"], "require_token": True}})
        self.remote_gw = self.gw
        with mock.patch.dict(os.environ, {"AI_TOKEN": ""}):
            cfg = aictl.connect(self.cfg, f"{self.remote}/#token={self.token}", name="Desktop PC")
        aictl.set_config_value(cfg["_path"], "server", "port", free_port())
        self.local_cfg = aictl.load_config(cfg["_path"])
        os.environ["AI_TOKEN"] = ""  # this PC has no password of its own
        self.local = self.inproc_gateway(self.local_cfg)

    def test_status_chat_and_history_go_to_the_other_pc(self):
        st = self.req(self.local + "/api/status")[2]
        self.assertEqual(st["relay"], {"url": self.remote, "name": "Desktop PC"})
        self.assertEqual(st["engine"]["state"], "ready")
        code, _, raw = self.req(self.local + "/v1/chat/completions",
                                {"messages": [{"role": "user", "content": "hi"}], "stream": True}, raw=True)
        self.assertEqual(code, 200)
        self.assertIn("[DONE]", raw.decode())
        # two pages here share one sign-in there: the page id keeps them apart (switchqueue)
        for page in ("a" * 24, "b" * 24):
            self.assertEqual(self.req(self.local + "/api/answering", {"on": True}, headers={"X-Page": page})[0], 200)
        self.assertEqual(sorted(k.split("|")[1] for k in self.remote_gw.queue.open), ["page:" + "a" * 24, "page:" + "b" * 24])
        chat = {"id": "relaychat01", "version": 1, "title": "t", "messages": []}
        self.assertEqual(self.req(self.local + "/api/chats/relaychat01", chat, method="PUT")[0], 200)
        self.assertTrue(self.remote_gw.chat_path("relaychat01").exists())  # saved on the other PC
        # the dropdown: this PC chooses, sees no password, and gets that PC's settings (not its sharing)
        info = self.req(self.local + "/api/server")[2]
        self.assertEqual(info["choices"], {"current": self.remote,
                                           "servers": [{"url": self.remote, "name": "Desktop PC"}]})
        self.assertFalse(info["local"])
        self.assertNotIn("link", info)
        self.assertNotIn(self.token, json.dumps(info))

    def test_stop_cancels_on_the_other_pc(self):
        port = int(self.local.rsplit(":", 1)[1])
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        t0 = time.time()
        conn.request("POST", "/v1/chat/completions",
                     json.dumps({"messages": [{"role": "user", "content": "long please"}], "stream": True}),
                     {"Content-Type": "application/json"})
        sock = conn.sock
        resp = conn.getresponse()
        self.assertTrue(resp.readline().startswith(b"data:"))
        self.assertLess(time.time() - t0, 2.0)  # streamed, not buffered
        sock.shutdown(socket.SHUT_RDWR)
        sock.close()
        self.assertTrue(wait_for(lambda: any(e.get("cancelled") for e in self.fake_events())),
                        "the other PC's engine never saw the cancel")

    def test_switch_back_and_forth_from_the_dropdown(self):
        url = self.local
        code, _, out = self.req(url + "/api/server", {"action": "use", "server": "local"})
        self.assertEqual((code, out["current"]), (200, "local"))
        self.assertNotIn("relay", self.req(url + "/api/status")[2])
        # back again: the saved password is reused, nothing typed
        code, _, out = self.req(url + "/api/server", {"action": "use", "server": self.remote})
        self.assertEqual((code, out["current"]), (200, self.remote))
        self.assertIn("relay", self.req(url + "/api/status")[2])
        # a new PC with a wrong password is refused and changes nothing
        code, _, out = self.req(url + "/api/server", {"action": "use", "server": f"http://127.0.0.1:{free_port()}"})
        self.assertEqual(code, 400)
        self.assertIn("can't reach", out["error"]["message"])
        self.assertEqual(aictl.load_config(self.local_cfg["_path"])["client"]["server"], self.remote)
        # the one in use can't be forgotten; another one can
        self.assertEqual(self.req(url + "/api/server", {"action": "forget", "server": self.remote})[0], 400)
        self.req(url + "/api/server", {"action": "use", "server": "local"})
        code, _, out = self.req(url + "/api/server", {"action": "forget", "server": self.remote})
        self.assertEqual((code, out["servers"]), (200, []))
        # other devices can't choose
        with mock.patch.object(aictl, "is_loopback", return_value=False):
            self.assertEqual(self.req(url + "/api/server", {"action": "use", "server": "local"})[0], 403)

    def test_other_pc_offline_and_password_changed(self):
        aictl.write_servers(self.local_cfg, [{"url": self.remote, "name": "Desktop PC", "token": "old"}])
        st = self.req(self.local + "/api/status")[2]
        self.assertEqual((st["auth"]["required"], st["auth"]["ok"]), (True, False))  # the app asks for the password
        self.assertEqual(self.req(self.local + "/api/login", {"token": "wrong"})[0], 401)
        self.assertEqual(self.req(self.local + "/api/login", {"token": self.token})[0], 200)
        self.assertTrue(self.req(self.local + "/api/status")[2]["auth"]["ok"])
        self.assertEqual(aictl.remote_token(self.local_cfg), self.token)
        # the other PC goes away: a clear error, and this PC's gateway still counts as running
        srv = self.servers.pop(0)
        srv.shutdown()
        srv.server_close()
        code, _, out = self.req(self.local + "/api/status")
        self.assertEqual((code, out["error"]["code"]), (502, "relay_offline"))
        self.assertIn("Desktop PC", out["error"]["message"])
        self.assertTrue(aictl.gateway_up(self.local_cfg))
        self.assertIn("can't reach", self.req(self.local + "/api/server")[2]["error"])

    def test_find_pcs_on_the_network(self):
        remote_port = int(self.remote.rsplit(":", 1)[1])
        local_port = int(self.local.rsplit(":", 1)[1])
        real = aictl.discover
        # pretend this PC is 127.0.0.5: the search covers 127.0.0.0/24, where both test gateways listen
        with mock.patch.object(aictl, "lan_ips", return_value=["127.0.0.5"]), \
                mock.patch.object(aictl, "discover", lambda cfg: real(cfg, ports=[remote_port, local_port], timeout=0.5)):
            code, _, out = self.req(self.local + "/api/server", {"action": "scan"})
        self.assertEqual(code, 200)
        # the PC that runs the AI is found, with its name; this PC's relaying gateway isn't listed
        self.assertEqual(out["found"], [{"url": self.remote, "name": aictl.platform.node(), "password": True}])
        self.assertEqual(out["current"], self.remote)
        self.assertNotIn(self.token, json.dumps(out))
        with mock.patch.object(aictl, "is_loopback", return_value=False):
            self.assertEqual(self.req(self.local + "/api/server", {"action": "scan"})[0], 403)
        # a web server that isn't the assistant is ignored
        self.assertIsNone(aictl.probe_server(f"http://127.0.0.1:{free_port()}", 0.3))


class Disconnects(unittest.TestCase):
    def test_a_client_hanging_up_is_one_quiet_line(self):
        import contextlib
        import io
        from http.server import BaseHTTPRequestHandler
        srv = gateway.Server(("127.0.0.1", 0), BaseHTTPRequestHandler)
        self.addCleanup(srv.server_close)
        for err, quiet in ((ConnectionResetError(10054, "forcibly closed"), True), (BrokenPipeError(), True),
                           (ConnectionAbortedError(), True), (ValueError("a real bug"), False)):
            out, errs = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errs):
                try:
                    raise err
                except Exception:
                    srv.handle_error(None, ("127.0.0.1", 5000))
            if quiet:
                self.assertEqual(out.getvalue(), f"127.0.0.1 disconnected ({type(err).__name__})\n")
                self.assertNotIn("Traceback", errs.getvalue())
            else:
                self.assertIn("Traceback", errs.getvalue())
                self.assertIn("a real bug", errs.getvalue())
