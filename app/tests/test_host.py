"""Settings → Server → "Set up this PC to run the AI": the hardware report, the background download with
progress and Stop, and switching this PC to run the AI when it's done.

Downloads are replaced by stand-ins here (no network): this proves the plumbing, not real downloads.
"""
from __future__ import annotations

import time
from unittest import mock

from common import EMPTY, Env, aictl  # noqa: F401  (sets up sys.path)

LAN = {"Host": "192.168.1.50:8080"}


def wait_for(fn, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError("timed out")


class HostSetup(Env):
    auth = '"accounts"'

    def setUp(self):
        super().setUp()
        import models_safety
        p = mock.patch.object(models_safety, "defender", lambda path, timeout=0: (True, "Windows Defender found no threats"))
        p.start()   # the real one takes seconds a file
        self.addCleanup(p.stop)
        self.url = self.inproc_gateway()
        self.req(self.url + "/api/account", {"action": "setup", "username": "owner1", "password": "owner-password"})

    def act(self, body, headers=None):
        return self.req(self.url + "/api/server", body, headers=headers)

    def setup_state(self):
        return self.req(self.url + "/api/server")[2].get("setup") or {}

    def test_report_says_what_is_missing(self):
        import shutil
        self.assertTrue(self.req(self.url + "/api/server")[2]["host_ready"])  # the test setup has model files
        shutil.rmtree(self.tmp / "models")
        info = self.req(self.url + "/api/server")[2]
        self.assertFalse(info["host_ready"])  # no model file yet
        code, _, rep = self.act({"action": "host"})
        self.assertEqual(code, 200)
        self.assertEqual(rep["default_model"], "big")
        self.assertEqual({m["name"]: m["have"] for m in rep["models"]}, {"big": False, "small": False})
        self.assertEqual(rep["models"][0]["profiles"], ["chat"])
        self.assertIn("disk_free_gb", rep)
        self.assertEqual(self.act({"action": "setup", "model": "nope"})[0], 400)

    def test_download_with_progress_then_this_pc_runs_it(self):
        import shutil
        shutil.rmtree(self.tmp / "models")
        seen = []

        def fake_pull(cfg, name, on_progress=None):
            for done in (0, 50, 100):
                seen.append(on_progress({"phase": "download", "file": "Big-Q4_K_M.gguf", "done": done, "total": 100, "rate": 9.5}))
                time.sleep(0.05)
            d = aictl.model_dir(cfg, cfg["models"][name])
            d.mkdir(parents=True, exist_ok=True)
            (d / "Big-Q4_K_M.gguf").write_bytes(EMPTY)
            (d / "mmproj-F16.gguf").write_bytes(EMPTY)

        with mock.patch.object(aictl, "cmd_pull", side_effect=fake_pull), \
                mock.patch.object(self.gw, "start_switch", return_value=(202, {})) as switch:
            code, _, res = self.act({"action": "setup", "model": "big"})
            self.assertEqual((code, res["setup"]["state"]), (202, "running"))
            self.assertEqual(self.act({"action": "setup", "model": "big"})[0], 409)  # one at a time
            job = wait_for(lambda: self.setup_state().get("state") == "done" and self.setup_state())
            wait_for(lambda: any(e["action"] == "setup done" for e in self.req(self.url + "/api/logs/activity?kind=model")[2]["entries"]))
            job = self.setup_state()  # "done" is said first; which model runs is settled a moment later
        self.assertEqual(seen, [True, True, True])
        self.assertEqual((job["model"], job["profile"]), ("big", "chat"))
        switch.assert_called_once_with("chat")  # the model loads on this PC
        self.assertTrue(self.req(self.url + "/api/server")[2]["host_ready"])
        logged = self.req(self.url + "/api/logs/activity?kind=model")[2]["entries"]
        self.assertEqual([e["action"] for e in logged][:2], ["setup done", "setup"])

    def test_a_damaged_download_ends_setup_and_isnt_loaded(self):
        def fake_pull(cfg, name, on_progress=None):
            d = aictl.model_dir(cfg, cfg["models"][name])
            (d / "Big-Q4_K_M.gguf").write_bytes(b"GGUF")
        with mock.patch.object(aictl, "cmd_pull", side_effect=fake_pull), mock.patch.object(self.gw, "start_switch") as switch:
            self.act({"action": "setup", "model": "big"})
            job = wait_for(lambda: self.setup_state().get("state") == "error" and self.setup_state())
        self.assertIn("won't be loaded", job["error"])
        switch.assert_not_called()
        self.assertTrue((aictl.model_dir(self.cfg, self.cfg["models"]["big"]) / "Big-Q4_K_M.gguf").exists(), "the file stays for the person to decide")

    def test_stop_keeps_going_until_asked_and_reports_stopped(self):
        def slow_pull(cfg, name, on_progress=None):
            done = 0
            while on_progress({"phase": "download", "file": "x.gguf", "done": done, "total": 10**9, "rate": 1}):
                done += 1
                time.sleep(0.02)
            raise aictl.Stopped("stopped (the part already downloaded is kept; starting again resumes)")

        with mock.patch.object(aictl, "cmd_pull", side_effect=slow_pull):
            self.act({"action": "setup", "model": "small"})
            wait_for(lambda: self.setup_state().get("done", 0) > 2)
            self.assertEqual(self.act({"action": "setup_cancel"})[0], 200)
            job = wait_for(lambda: self.setup_state().get("state") in ("stopped", "error") and self.setup_state())
        self.assertEqual(job["state"], "stopped")
        self.assertNotIn("cancel", job)

    def test_engine_is_fetched_first_when_missing(self):
        order = []
        with mock.patch.object(aictl, "has_engine", return_value=False), \
                mock.patch.object(aictl, "cmd_engine_install", side_effect=lambda cfg, on_progress=None: order.append("engine") or cfg), \
                mock.patch.object(aictl, "cmd_pull", side_effect=lambda cfg, name, on_progress=None: order.append("model")):
            self.act({"action": "setup", "model": "small", "use": False})
            wait_for(lambda: self.setup_state().get("state") == "done")
        self.assertEqual(order, ["engine", "model"])

    def test_finished_setup_names_a_missing_visual_cpp_runtime(self):
        # the app shows the Microsoft link where setup finishes (a fresh Windows can't start the engine without it)
        for missing in (["vcruntime140.dll"], []):
            with mock.patch.object(aictl, "missing_vc_runtime", return_value=missing), \
                    mock.patch.object(aictl, "cmd_pull", side_effect=lambda cfg, name, on_progress=None: None):
                self.act({"action": "setup", "model": "small", "use": False})
                job = wait_for(lambda: self.setup_state().get("state") == "done" and self.setup_state())
            self.assertEqual(job["vc_runtime_missing"], missing)
            self.assertEqual(job["vc_runtime_url"], aictl.VCREDIST_URL)
            if missing:  # checked again on every status: once it's installed, the hint goes
                with mock.patch.object(aictl, "missing_vc_runtime", return_value=[]):
                    self.assertEqual(self.setup_state()["vc_runtime_missing"], [])

    def test_only_on_this_pc_and_only_admins(self):
        self.req(self.url + "/api/users", {"action": "update", "username": "owner1", "tools": "all"})
        st, hdrs, _ = self.req(self.url + "/api/login", {"username": "owner1", "password": "owner-password"}, headers=LAN)
        h = {**LAN, "Cookie": hdrs["Set-Cookie"].split(";")[0]}
        for act in ("host", "setup", "setup_cancel"):
            self.assertEqual(self.act({"action": act, "model": "big"}, h)[2]["error"]["code"], "local_only")
        self.req(self.url + "/api/users", {"action": "add", "username": "kim", "password": "kim-password", "role": "user"})
        st, hdrs, _ = self.req(self.url + "/api/login", {"username": "kim", "password": "kim-password"}, headers=LAN)
        kim = {**LAN, "Cookie": hdrs["Set-Cookie"].split(";")[0]}
        self.assertEqual(self.act({"action": "host"}, kim)[2]["error"]["code"], "admin_only")


class DownloadProgress(Env):
    def test_download_reports_progress_and_stops_keeping_the_part(self):
        import http.server
        import threading
        data = b"x" * (3 << 20)

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                start = int((self.headers.get("Range") or "bytes=0-")[6:].split("-")[0] or 0)
                self.send_response(206 if start else 200)
                self.send_header("Content-Length", str(len(data) - start))
                self.end_headers()
                self.wfile.write(data[start:])

            def log_message(self, *a):
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        url = f"http://127.0.0.1:{srv.server_address[1]}/f.gguf"
        dest = self.tmp / "f.gguf"
        with self.assertRaises(aictl.AiError):
            aictl.download(url, dest, len(data), on_progress=lambda p: p["done"] < (1 << 20))
        part = dest.with_suffix(".gguf.part")
        self.assertTrue(part.exists())
        self.assertFalse(dest.exists())
        seen = []
        aictl.download(url, dest, len(data), on_progress=lambda p: seen.append(p) or True)  # resumes
        self.assertEqual(dest.read_bytes(), data)
        self.assertGreater(seen[0]["done"], 1 << 20)  # started from what was kept
        self.assertEqual(seen[-1]["done"], len(data))
