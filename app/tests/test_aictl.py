"""Tests for aictl.py: config, engine capabilities and arguments, pull, engine/gateway lifecycle, CLI, remote mode.

Run from the project folder:  python -m unittest discover -s tests -v
All against the stand-in llama-server (no model, no GPU, no internet).
"""
import functools
import io
import json
import hashlib
import http.server
import os
import re
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from common import Env, aictl, HERE, free_port


class ConfigAndArgs(Env):
    def test_threads_that_write_the_state_lose_nothing(self):
        aictl.write_state({"engine": {"pid": 1}})
        failed = []

        def write(fn, key):
            try:
                for i in range(40):
                    fn(**{key: i})
            except Exception as e:  # noqa: BLE001
                failed.append(repr(e))
        jobs = [threading.Thread(target=write, args=(aictl.update_state, k)) for k in "abc"]
        jobs.append(threading.Thread(target=write, args=(aictl.update_engine, "n")))
        for j in jobs:
            j.start()
        for j in jobs:
            j.join()
        self.assertEqual(failed, [])
        self.assertEqual(aictl.read_state(), {"engine": {"pid": 1, "n": 39}, "a": 39, "b": 39, "c": 39})

    def test_legacy_engine_host_port_move_to_server(self):
        p = self.tmp / "old.toml"
        p.write_text('[engine]\nhost="0.0.0.0"\nport=9000\ndefault_profile="x"\n'
                     '[models.m]\nrepo="a/b"\nquant="q"\n[profiles.x]\nmodel="m"\n')
        cfg = aictl.load_config(p)
        self.assertEqual((cfg["server"]["host"], cfg["server"]["port"]), ("0.0.0.0", 9000))
        self.assertEqual(aictl.auth_mode(cfg), "accounts")  # new default: people sign in with accounts
        self.assertFalse(aictl.token_required(cfg))
        rest = '[engine]\ndefault_profile="x"\n[models.m]\nrepo="a/b"\nquant="q"\n[profiles.x]\nmodel="m"\n'
        p.write_text('[server]\nhost="0.0.0.0"\nauth="token"\n' + rest)
        self.assertTrue(aictl.token_required(aictl.load_config(p)))  # the old single password still works
        p.write_text('[server]\nhost="0.0.0.0"\nauth="off"\n' + rest)
        with self.assertRaises(aictl.AiError):  # no sign-in at all is only allowed on this computer
            aictl.check_server_auth(aictl.load_config(p))

    def test_bad_profile_model_rejected(self):
        bad = self.tmp / "bad.toml"
        bad.write_text('[engine]\ndefault_profile="x"\n[models]\n[profiles.x]\nmodel="nope"\n')
        with self.assertRaises(aictl.AiError):
            aictl.load_config(bad)

    def test_lora_scale_range_checked(self):
        bad = self.tmp / "bad.toml"
        bad.write_text('[engine]\ndefault_profile="x"\n[models.m]\nrepo="a/b"\nquant="q"\n'
                       '[profiles.x]\nmodel="m"\nloras=[{file="a.gguf", scale=2.0}]\n')
        with self.assertRaises(aictl.AiError):
            aictl.load_config(bad)

    def test_caps_both_dialects(self):
        new = aictl.parse_caps(open(HERE / "fake_llama_server.py").read().split('HELP_NEW = """')[1].split('"""')[0])
        self.assertTrue(new["lora_colon"])
        self.assertIn("--cpu-moe", new["flags"])
        self.assertNotIn("--no-mmap", new["flags"])
        with mock.patch.dict(os.environ, {"FAKE_DIALECT": "old"}):
            (self.tmp / ".run").mkdir(exist_ok=True)
            old = aictl.engine_caps(self.cfg)
        self.assertFalse(old["lora_colon"])
        self.assertIn("--no-mmap", old["flags"])

    def test_engine_args_new_dialect(self):
        caps = aictl.engine_caps(self.cfg)
        args = aictl.engine_args(self.cfg, self.cfg["profiles"]["tuned"], "docker", caps)
        self.assertEqual(args[args.index("-m") + 1], "/models/org__Small-GGUF/Small-Q4_K_M.gguf")
        self.assertEqual(args[args.index("--lora-scaled") + 1], "/adapters/style.gguf:0.5")
        self.assertIn("--no-webui", args)
        self.assertNotIn("--cpu-moe", args)
        big = aictl.engine_args(self.cfg, self.cfg["profiles"]["chat"], "native", caps)
        self.assertIn("--cpu-moe", big)
        self.assertTrue(big[big.index("--mmproj") + 1].endswith("mmproj-F16.gguf"))
        self.assertIn("--no-mmproj-offload", big)  # vision_on_gpu defaults to false
        self.assertEqual(big[big.index("--port") + 1], str(self.engine_port))

    def test_engine_args_old_dialect_pair(self):
        caps = {"flags": ["--lora-scaled", "--cpu-moe", "--mmproj"], "lora_colon": False}
        args = aictl.engine_args(self.cfg, self.cfg["profiles"]["tuned"], "native", caps)
        i = args.index("--lora-scaled")
        self.assertEqual(args[i + 2], "0.5")
        self.assertNotIn("--no-webui", args)

    def test_missing_flag_is_explained(self):
        with self.assertRaisesRegex(aictl.AiError, "--mmproj"):
            aictl.engine_args(self.cfg, self.cfg["profiles"]["chat"], "native", {"flags": ["--cpu-moe"]})

    def test_missing_model_tells_user_to_pull(self):
        (self.tmp / "models" / "org__Big-GGUF" / "Big-Q4_K_M.gguf").unlink()
        with self.assertRaisesRegex(aictl.AiError, "ai pull big"):
            aictl.engine_args(self.cfg, self.cfg["profiles"]["chat"], "native", aictl.engine_caps(self.cfg))


class Pull(Env):
    def test_quant_and_mmproj_selection(self):
        tree = [{"type": "file", "path": p, "size": 1} for p in (
            "Model-Q4_K_M.gguf", "Model-UD-Q4_K_M.gguf", "mmproj-F16.gguf", "mmproj-BF16.gguf", "Model-Q8_0.gguf",
            "BF16/Model-BF16-00001-of-00002.gguf", "BF16/Model-BF16-00002-of-00002.gguf")]
        names = lambda fs: [f["path"] for f in fs]
        self.assertEqual(names(aictl.pick_files(tree, "UD-Q4_K_M")), ["Model-UD-Q4_K_M.gguf"])
        self.assertEqual(names(aictl.pick_files(tree, "Q4_K_M")), ["Model-Q4_K_M.gguf"])
        self.assertEqual(names(aictl.pick_files(tree, "BF16")),
                         ["BF16/Model-BF16-00001-of-00002.gguf", "BF16/Model-BF16-00002-of-00002.gguf"])
        self.assertEqual(names(aictl.pick_files(tree, "F16", mmproj=True)), ["mmproj-F16.gguf"])
        both = aictl.hf_files({"repo": "a/b", "quant": "Q8_0", "mmproj": "BF16"}, tree)
        self.assertEqual(names(both), ["Model-Q8_0.gguf", "mmproj-BF16.gguf"])

    def test_pull_downloads_resumes_and_verifies(self):
        data, proj = b"GGUF" + os.urandom(300_000), b"GGUF" + os.urandom(5_000)  # real models start with the GGUF magic
        site = self.tmp / "site" / "org" / "Big-GGUF" / "resolve" / "main"
        site.mkdir(parents=True)
        (site / "Big-Q5_K_M.gguf").write_bytes(data)
        (site / "mmproj-F16.gguf").write_bytes(proj)
        handler = functools.partial(RangeHandler, directory=str(self.tmp / "site"))
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.cfg["models"]["big"]["quant"] = "Q5_K_M"
        dest = self.tmp / "models" / "org__Big-GGUF"
        (dest / "mmproj-F16.gguf").unlink()
        (dest / "Big-Q5_K_M.gguf.part").write_bytes(data[:100_000])  # interrupted earlier
        tree = [{"type": "file", "path": "Big-Q5_K_M.gguf", "size": len(data),
                 "lfs": {"oid": hashlib.sha256(data).hexdigest()}},
                {"type": "file", "path": "mmproj-F16.gguf", "size": len(proj),
                 "lfs": {"oid": hashlib.sha256(proj).hexdigest()}}]
        try:
            with mock.patch.object(aictl, "HF", f"http://127.0.0.1:{srv.server_port}"), \
                 mock.patch.object(aictl, "http_json", return_value=tree):
                out = self.quiet(aictl.cmd_pull, self.cfg, "big")
        finally:
            srv.shutdown()
        self.assertIn("+ vision", out)
        self.assertEqual((dest / "Big-Q5_K_M.gguf").read_bytes(), data)
        self.assertEqual((dest / "mmproj-F16.gguf").read_bytes(), proj)
        self.assertIn("bytes=100000-", RangeHandler.ranges)


class Lifecycle(Env):
    def test_engine_reused_then_reloaded_on_profile_change(self):
        self.start_engine("chat")
        pid1 = aictl.read_state()["engine"]["pid"]
        self.start_engine("chat")
        self.assertEqual(aictl.read_state()["engine"]["pid"], pid1)
        self.start_engine("tuned")
        st = aictl.read_state()
        self.assertNotEqual(st["engine"]["pid"], pid1)
        self.assertFalse(aictl.pid_alive(pid1))
        self.assertEqual(st["profile"], "tuned")

    def test_start_api_runs_gateway_and_stop_frees_everything(self):
        self.quiet(aictl.cmd_start, self.cfg, "api", None)
        st = aictl.read_state()
        self.assertTrue(aictl.gateway_up(self.cfg))
        code, _, status = self.req(aictl.gateway_url(self.cfg) + "/api/status")
        self.assertEqual(status["engine"]["state"], "ready")
        self.quiet(aictl.cmd_stop, self.cfg)
        self.assertFalse(aictl.pid_alive(st["engine"]["pid"]))
        self.assertFalse(aictl.pid_alive(st["gateway"]["pid"]))
        self.assertFalse(aictl.gateway_up(self.cfg))

    def test_stopping_waits_until_the_program_is_gone(self):
        alive = iter([True, True, True, False])
        with mock.patch.object(aictl, "IS_WIN", True), mock.patch.object(aictl.time, "sleep") as nap, \
                mock.patch.object(aictl, "pid_alive", side_effect=lambda pid: next(alive)), \
                mock.patch.object(aictl.subprocess, "run"):
            aictl.kill_pid(4242)
        self.assertEqual(nap.call_count, 2)

    def test_only_one_frontend_at_a_time(self):
        import subprocess
        import sys
        dummy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **aictl.detach_kwargs())
        aictl.update_state(frontend={"mode": "app", "pid": dummy.pid})
        with mock.patch("webbrowser.open") as wb:
            out = self.quiet(aictl.cmd_start, self.cfg, "web", None)
        dummy.wait(timeout=5)
        self.assertIn("Closing the running 'app' front-end", out)
        wb.assert_called_once_with(aictl.gateway_url(self.cfg))
        self.assertEqual(aictl.read_state()["frontend"]["mode"], "web")

    def test_cli_chat_through_gateway(self):
        inputs = iter(["/think", "hello", "/lora", "/profile tuned", "/lora 0 0.25", "/lora", "hi", "/exit"])
        with mock.patch("builtins.input", lambda *_: next(inputs)):
            out = self.quiet(aictl.cmd_start, self.cfg, "cli", None)
        self.assertIn("Thinking about it", out)
        self.assertIn("[big] echo: hello", out)
        self.assertIn("[small] echo: hi", out)
        self.assertIn("style.gguf  scale 0.25", out)
        self.assertNotIn("frontend", aictl.read_state())

    def test_bench_reads_timings(self):
        out = self.quiet(aictl.cmd_bench, self.cfg, "chat", 1)
        self.assertIn("write   9.5 tok/s", out)
        self.assertIn("good", out)

    def test_lan_server_without_token_refuses(self):
        self.cfg["server"]["host"] = "0.0.0.0"
        with self.assertRaisesRegex(aictl.AiError, "AI_TOKEN"):
            aictl.check_server_auth(self.cfg)


class ServerMode(Env):
    """`ai share on|off|qr`, `ai unload`, `ai shortcuts`, and start web/app loading the model in the background."""

    def test_share_on_off_keeps_comments_and_password(self):
        self.cfg_path.write_text(self.cfg_path.read_text().replace(
            'host = "127.0.0.1"', 'host = "127.0.0.1"   # who can reach the app'))
        self.cfg = aictl.load_config(self.cfg_path)
        self.quiet(aictl.cmd_start, self.cfg, "api", None)
        engine_pid = aictl.read_state()["engine"]["pid"]
        out = self.quiet(aictl.cmd_share, self.cfg, "on")
        self.assertIn("Made a password", out)
        self.assertIn("Sharing is on", out)
        self.assertIn('host = "0.0.0.0"   # who can reach the app', self.cfg_path.read_text())
        tok = aictl.dotenv()["AI_TOKEN"]
        on = aictl.load_config(self.cfg_path)
        self.assertTrue(aictl.gateway_up(on))
        self.assertEqual(aictl.read_state()["engine"]["pid"], engine_pid)  # only the gateway restarted
        self.assertEqual(self.req(aictl.gateway_url(on) + "/api/server")[0], 401)
        self.assertEqual(self.req(aictl.gateway_url(on) + "/api/server",
                                  headers={"Authorization": f"Bearer {tok}"})[0], 200)
        if aictl.lan_ips():
            self.assertIn("On your phone or another PC, open:", out)
            self.assertIn("\x1b[30;47m", out)  # the terminal QR code
            self.assertNotIn(tok, out.replace(f"#token={tok}", ""))  # the password only appears inside the QR
        self.assertIn("sharing:", self.quiet(aictl.cmd_status, on))
        self.assertIn("Already shared", self.quiet(aictl.cmd_share, on, "on"))
        out = self.quiet(aictl.cmd_share, on, "off")
        self.assertIn("only this PC", out)
        off = aictl.load_config(self.cfg_path)
        self.assertEqual(off["server"]["host"], "127.0.0.1")
        self.assertEqual(aictl.dotenv()["AI_TOKEN"], tok)
        self.assertTrue(aictl.gateway_up(off))
        with self.assertRaisesRegex(aictl.AiError, "sharing is off"):
            aictl.cmd_share(off, "qr")

    def test_existing_password_is_kept(self):
        (self.tmp / ".env").write_text("# mine\nAI_TOKEN=already-set-password-1234567890\n")
        out = self.quiet(aictl.cmd_share, self.cfg, "on")
        self.assertNotIn("Made a password", out)
        self.assertIn("ai start web", out)  # gateway wasn't running
        self.assertEqual((self.tmp / ".env").read_text(), "# mine\nAI_TOKEN=already-set-password-1234567890\n")

    def test_remote_client_refuses_share(self):
        self.cfg["client"]["server"] = "http://10.0.0.9:8080"
        with self.assertRaisesRegex(aictl.AiError, "another machine"):
            aictl.cmd_share(self.cfg, "on")

    def test_unload_then_start_web_loads_in_background(self):
        self.quiet(aictl.cmd_start, self.cfg, "api", None)
        url = aictl.gateway_url(self.cfg)
        out = self.quiet(aictl.cmd_unload, self.cfg)
        self.assertIn("unloaded", out)
        self.assertEqual(self.req(url + "/api/status")[2]["engine"]["unloaded"], "manual")
        with mock.patch("webbrowser.open") as wb:
            self.quiet(aictl.cmd_start, self.cfg, "web", None)
        wb.assert_called_once_with(url)
        end = time.time() + 10
        while time.time() < end and self.req(url + "/api/status")[2]["engine"]["state"] != "ready":
            time.sleep(0.05)
        self.assertEqual(self.req(url + "/api/status")[2]["engine"]["state"], "ready")
        self.quiet(aictl.cmd_stop, self.cfg)
        self.assertIn("unloaded", self.quiet(aictl.cmd_unload, self.cfg))  # no gateway: just stops the engine

    def test_a_settings_file_from_before_the_new_name(self):
        old = self.tmp / "old.toml"
        text = (aictl.ROOT / "config.toml").read_text(encoding="utf-8").replace('name = "YSSLabs"', 'name = "YSSVirus Assistant"')
        self.assertIn("YSSVirus Assistant", text)
        old.write_text(text, encoding="utf-8")
        self.assertEqual(aictl.load_config(old)["server"]["name"], "YSSLabs")
        self.assertEqual(old.read_text(encoding="utf-8"), text, "the file isn't changed")
        old.write_text(text.replace("YSSVirus Assistant", "Home AI"), encoding="utf-8")
        self.assertEqual(aictl.load_config(old)["server"]["name"], "Home AI", "a name of your own stays")

    @unittest.skipUnless(sys.platform == "win32", "Windows icons")
    def test_new_icons_replace_the_ones_with_the_old_name(self):
        ran = []
        done = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(aictl.subprocess, "run", side_effect=lambda a, **k: ran.append(a[-1]) or done):
            self.quiet(aictl.cmd_shortcuts, self.cfg)
            self.quiet(aictl.cmd_shortcuts, {**self.cfg, "server": {**self.cfg["server"], "name": aictl.OLD_NAME}})
        self.assertEqual(ran[0].count("Remove-Item"), 4)
        self.assertIn("-like '*aictl.py*'", ran[0], "only this app's own icons")
        self.assertNotIn("Remove-Item", ran[1])

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux .desktop shortcuts")
    def test_linux_shortcuts(self):
        home = self.tmp / "home"
        (home / "Desktop").mkdir(parents=True)
        with mock.patch.object(aictl.Path, "home", return_value=home):
            made = self.quiet(aictl.cmd_shortcuts, self.cfg)
        files = sorted(p.relative_to(home).as_posix() for p in home.rglob("*.desktop"))
        self.assertEqual(files, ["." + "local/share/applications/yssvirus-assistant-stop.desktop",
                                 "." + "local/share/applications/yssvirus-assistant.desktop",
                                 "Desktop/yssvirus-assistant-stop.desktop", "Desktop/yssvirus-assistant.desktop"])
        text = (home / "Desktop" / "yssvirus-assistant.desktop").read_text()
        self.assertIn("start app", text)
        self.assertIn("Created", made)

    def test_ico_wraps_png(self):
        png = (aictl.ROOT / "web" / "icons" / "icon-192.png").read_bytes()
        ico = aictl.ico_from_png(png, 192)
        self.assertEqual(ico[:6], b"\x00\x00\x01\x00\x01\x00")
        self.assertEqual(ico[22:], png)


class RemoteClient(Env):
    token = "s3cret-token-for-tests"

    def test_remote_client_starts_nothing_locally(self):
        # a "remote" server: an in-process gateway with its own engine
        self.start_engine("chat")
        url = self.inproc_gateway()
        engine_before = aictl.read_state()["engine"]
        aictl.update_state(engine=None)  # the "other computer's" engine isn't this computer's to stop
        self.write_config(client=url, gw_port=free_port())
        cfg = aictl.load_config(self.cfg_path)
        self.assertTrue(aictl.is_remote(cfg))
        with mock.patch("webbrowser.open") as wb:
            self.quiet(aictl.cmd_start, cfg, "web", None)
        # the app opens from this computer's gateway, which relays to the other one
        local = aictl.local_url(cfg)
        wb.assert_called_once_with(local)
        self.assertNotEqual(local, url)
        st = self.req(local + "/api/status")[2]
        self.assertEqual(st["relay"]["url"], url)
        self.assertEqual(st["engine"]["state"], "ready")
        out = self.quiet(aictl.cmd_stop, cfg)
        self.assertIn("keeps running", out)
        self.assertFalse(aictl.gateway_up(cfg))
        self.assertTrue(aictl.healthy(cfg))  # the other computer's engine is untouched
        aictl.update_state(engine=engine_before)


class RangeHandler(http.server.SimpleHTTPRequestHandler):
    """Static file server that honours a single `Range: bytes=N-` header."""
    ranges: list = []

    def log_message(self, *_):
        pass

    def do_GET(self):
        rng = self.headers.get("Range")
        RangeHandler.ranges.append(rng)
        if not rng:
            return super().do_GET()
        start = int(rng.split("=")[1].rstrip("-"))
        body = Path(self.translate_path(self.path)).read_bytes()[start:]
        self.send_response(206)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Installer(Env):
    """`ai setup` (the installer), `ai connect`, `ai engine` and `ai share link`."""
    token = "s3cret-token-for-tests"

    def test_parse_server_link(self):
        p = aictl.parse_server_link
        self.assertEqual(p("http://192.168.1.20:8080/#token=abc%2Fd"), ("http://192.168.1.20:8080", "abc/d"))
        self.assertEqual(p(" 192.168.1.20 "), ("http://192.168.1.20:8080", ""))
        self.assertEqual(p("pc.lan:9000/some/path"), ("http://pc.lan:9000", ""))
        self.assertEqual(p("local"), ("local", ""))
        with self.assertRaises(aictl.AiError):
            p("ftp://x")

    def test_connect_checks_password_then_saves_it(self):
        self.start_engine("chat")
        url = self.inproc_gateway(aictl.load_config(self.cfg_path) | {"server": {**self.cfg["server"], "require_token": True}})
        with mock.patch.dict(os.environ, {"AI_TOKEN": ""}):
            with self.assertRaises(aictl.AiError) as e:
                self.quiet(aictl.cmd_connect, self.cfg, f"{url}/#token=wrong")
            self.assertIn("password", str(e.exception))
            self.assertFalse(aictl.is_remote(aictl.load_config(self.cfg_path)))
            self.quiet(aictl.cmd_connect, self.cfg, f"{url}/#token={self.token}")
            cfg = aictl.load_config(self.cfg_path)
            self.assertEqual(aictl.gateway_url(cfg), url)
            self.assertEqual(aictl.remote_token(cfg), self.token)  # remembered in data/servers.json
            self.assertNotIn("AI_TOKEN", aictl.dotenv())  # this PC's own password is separate
            self.assertEqual(aictl.server_choices(cfg), {"current": url, "servers": [
                {"url": url, "name": "127.0.0.1"}]})
            self.quiet(aictl.cmd_connect, cfg, "local")
            self.assertFalse(aictl.is_remote(aictl.load_config(self.cfg_path)))
        with self.assertRaises(aictl.AiError):
            aictl.cmd_connect(self.cfg, f"http://127.0.0.1:{free_port()}")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux .desktop shortcuts")
    def test_setup_client_without_questions(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        home = self.tmp / "home"
        (home / "Desktop").mkdir(parents=True)
        with mock.patch.object(aictl.Path, "home", return_value=home), \
                mock.patch("builtins.input", side_effect=AssertionError("asked a question")):
            out = self.quiet(aictl.cmd_setup, self.cfg, "client", f"{url}/#token={self.token}", start=False)
        self.assertIn("Connected", out)
        self.assertTrue(aictl.is_remote(aictl.load_config(self.cfg_path)))
        self.assertEqual(sorted(p.name for p in (home / "Desktop").iterdir()),
                         ["yssvirus-assistant-stop.desktop", "yssvirus-assistant.desktop"])
        self.assertIn("--gui start app", (home / "Desktop" / "yssvirus-assistant.desktop").read_text())

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux .desktop shortcuts")
    def test_setup_server_without_questions(self):
        home = self.tmp / "home"
        (home / "Desktop").mkdir(parents=True)
        with mock.patch.object(aictl.Path, "home", return_value=home), \
                mock.patch("builtins.input", side_effect=AssertionError("asked a question")):
            out = self.quiet(aictl.cmd_setup, self.cfg, "server", share=True, pull=False, start=False)
        self.assertIn("AI runs on", out)
        cfg = aictl.load_config(self.cfg_path)
        self.assertTrue(aictl.is_sharing(cfg))
        self.assertEqual(len(list((home / "Desktop").iterdir())), 2)
        if aictl.lan_ips():
            link = self.quiet(aictl.cmd_share, cfg, "link").strip()
            self.assertEqual(aictl.parse_server_link(link)[1], self.token)

    def test_engine_install_from_newest_release_with_the_files(self):
        import zipfile
        rel = self.tmp / "rel"
        rel.mkdir()
        with zipfile.ZipFile(rel / "llama-b9999-bin-ubuntu-x64.zip", "w") as z:
            z.writestr("build/bin/llama-server", "#!/bin/sh\n")
        port = free_port()
        handler = functools.partial(RangeHandler, directory=str(rel))
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.servers.append(srv)
        base = f"http://127.0.0.1:{port}"
        (rel / "repos" / "ggml-org" / "llama.cpp").mkdir(parents=True)
        # the newest release lacks the files (like llama.cpp's v1.1.1); the one after it has them
        (rel / "repos" / "ggml-org" / "llama.cpp" / "releases").write_text(json.dumps([
            {"tag_name": "v1.1.1", "assets": [{"name": "llama-v1.1.1-source.zip", "browser_download_url": base + "/nope"}]},
            {"tag_name": "b9999", "assets": [
                {"name": "llama-b9999-bin-win-cuda-12.4-x64.zip", "browser_download_url": base + "/nope", "size": 1},
                {"name": "llama-b9999-bin-ubuntu-x64.zip", "size": (rel / "llama-b9999-bin-ubuntu-x64.zip").stat().st_size,
                 "digest": "sha256:" + aictl.sha256(rel / "llama-b9999-bin-ubuntu-x64.zip"),
                 "browser_download_url": base + "/llama-b9999-bin-ubuntu-x64.zip"}]}]))
        with mock.patch.object(aictl, "GITHUB_API", base), mock.patch.object(aictl, "HOME", self.tmp), \
                mock.patch.object(aictl, "IS_WIN", False), mock.patch.object(aictl.sys, "platform", "linux"), \
                mock.patch.object(aictl.platform, "machine", return_value="x86_64"):
            cfg = self.quiet_ret(aictl.cmd_engine_install, self.cfg)
        binary = Path(cfg["engine"]["server_binary"])
        self.assertEqual(binary, self.tmp / "engine" / "b9999" / "build" / "bin" / "llama-server")
        self.assertTrue(os.access(binary, os.X_OK))
        self.assertEqual((cfg["engine"]["runtime"], cfg["engine"]["backend"]), ("native", "cpu"))
        self.assertFalse(list((self.tmp / "engine" / "b9999").glob("*.zip")))

    def engine_release_server(self, releases_for, pinned=None):
        """Serve one llama-b9999 zip plus GitHub-like release answers; returns (base url, zip sha)."""
        import zipfile
        rel = self.tmp / "rel"
        rel.mkdir()
        z = rel / "llama-b9999-bin-ubuntu-x64.zip"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("build/bin/llama-server", "#!/bin/sh\n")
        port = free_port()
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), functools.partial(RangeHandler, directory=str(rel)))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.servers.append(srv)
        base = f"http://127.0.0.1:{port}"
        asset = {"name": z.name, "size": z.stat().st_size, "browser_download_url": f"{base}/{z.name}"}
        sha = aictl.sha256(z)
        api = f"{aictl.GITHUB_API}/repos/{aictl.LLAMA_REPO}/releases"
        answers = {api + "?per_page=30": releases_for(asset, sha)}
        if pinned is not None:
            answers[api + "/tags/" + aictl.ENGINE_PIN] = pinned(asset)

        def fake_json(url, *a, **k):
            if url in answers:
                return answers[url]
            raise aictl.urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        return fake_json

    def install_engine_with(self, fake_json):
        with mock.patch.object(aictl, "http_json", side_effect=fake_json), mock.patch.object(aictl, "HOME", self.tmp), \
                mock.patch.object(aictl, "IS_WIN", False), mock.patch.object(aictl.sys, "platform", "linux"), \
                mock.patch.object(aictl.platform, "machine", return_value="x86_64"):
            return self.quiet_ret(aictl.cmd_engine_install, self.cfg)

    def test_engine_install_takes_numbered_builds_github_marks_prerelease(self):
        # llama.cpp publishes every numbered build as a "prerelease" (b13132 …); other prereleases stay skipped
        fake = self.engine_release_server(lambda a, sha: [
            {"tag_name": "v2.0-rc1", "prerelease": True, "assets": [{**a, "browser_download_url": "http://127.0.0.1:9/nope"}]},
            {"tag_name": "b9999", "prerelease": True, "assets": [{**a, "digest": "sha256:" + sha}]}])
        cfg = self.install_engine_with(fake)
        self.assertEqual(Path(cfg["engine"]["server_binary"]), self.tmp / "engine" / "b9999" / "build" / "bin" / "llama-server")
        self.assertEqual(cfg["engine"]["runtime"], "native")

    def test_engine_install_tries_the_tested_build_first(self):
        fake = self.engine_release_server(
            lambda a, sha: [{"tag_name": "b1", "prerelease": True, "assets": [{**a, "browser_download_url": "http://127.0.0.1:9/nope"}]}],
            pinned=lambda a: {"tag_name": "b9999", "prerelease": True,
                              "assets": [{**a, "digest": "sha256:" + aictl.sha256(self.tmp / "rel" / a["name"])}]})
        cfg = self.install_engine_with(fake)
        self.assertIn("b9999", cfg["engine"]["server_binary"])

    def test_engine_install_refuses_a_file_it_cant_check(self):
        # no pin and no published digest: nothing is downloaded, extracted or switched
        fake = self.engine_release_server(lambda a, sha: [{"tag_name": "b9999", "prerelease": True, "assets": [a]}])
        with self.assertRaises(aictl.AiError) as e:
            self.install_engine_with(fake)
        self.assertIn("no published checksum", str(e.exception))
        self.assertFalse(list((self.tmp / "engine" / "b9999").glob("*")))
        self.assertEqual(aictl.load_config(self.cfg_path)["engine"]["runtime"], self.cfg["engine"]["runtime"])

    def test_engine_install_refuses_a_file_that_doesnt_match_its_checksum(self):
        fake = self.engine_release_server(lambda a, sha: [
            {"tag_name": "b9999", "prerelease": True, "assets": [{**a, "digest": "sha256:" + "0" * 64}]}])
        with self.assertRaises(aictl.AiError) as e:
            self.install_engine_with(fake)
        self.assertIn("checksum", str(e.exception))
        self.assertTrue(list((self.tmp / "engine" / "b9999").glob("*.bad")))
        self.assertFalse((self.tmp / "engine" / "b9999" / "build").exists())
        self.assertEqual(aictl.load_config(self.cfg_path)["engine"]["runtime"], self.cfg["engine"]["runtime"])

    def test_the_tested_build_has_pinned_checksums(self):
        names = {n for (tag, n) in aictl.ENGINE_SHA256 if tag == aictl.ENGINE_PIN}
        with mock.patch.object(aictl, "IS_WIN", True):
            for pat in aictl.engine_asset_patterns("cuda"):
                self.assertTrue(any(re.match(pat, n) for n in names), pat)
        self.assertTrue(all(re.fullmatch(r"[0-9a-f]{64}", v) for v in aictl.ENGINE_SHA256.values()))

    def test_docker_on_windows_is_not_a_ready_engine(self):
        cfg = {**self.cfg, "engine": {**self.cfg["engine"], "runtime": "docker"}}
        with mock.patch.object(aictl.shutil, "which", return_value="docker"):
            with mock.patch.object(aictl, "IS_WIN", True):
                self.assertFalse(aictl.has_engine(cfg))  # setup downloads the ready-made engine instead
            with mock.patch.object(aictl, "IS_WIN", False):
                self.assertTrue(aictl.has_engine(cfg))

    def test_docker_engine_on_windows_is_never_built_during_a_load(self):
        cfg = {**self.cfg, "engine": {**self.cfg["engine"], "runtime": "docker"}}
        no_image = subprocess.CompletedProcess([], 1, stdout="", stderr="")
        with mock.patch.object(aictl.shutil, "which", return_value="docker"), mock.patch.object(aictl, "IS_WIN", True), \
                mock.patch.object(aictl.subprocess, "run", return_value=no_image) as run:
            with self.assertRaises(aictl.AiError) as e:
                aictl.engine_caps(cfg)
        self.assertIn("Set up this PC", str(e.exception))
        self.assertFalse(any("build" in c.args[0] for c in run.call_args_list))

    def test_missing_visual_cpp_runtime_is_explained(self):
        sysroot = self.tmp / "win"
        (sysroot / "System32").mkdir(parents=True)
        (sysroot / "System32" / "msvcp140.dll").write_bytes(b"")
        with mock.patch.object(aictl, "IS_WIN", True), mock.patch.dict(aictl.os.environ, {"SystemRoot": str(sysroot)}):
            self.assertEqual(aictl.missing_vc_runtime(), ["vcruntime140.dll", "vcruntime140_1.dll"])
            with self.assertRaises(aictl.AiError) as e:
                aictl.check_vc_runtime()
            self.assertIn(aictl.VCREDIST_URL, str(e.exception))
            for d in aictl.VCREDIST_DLLS:
                (sysroot / "System32" / d).write_bytes(b"")
            aictl.check_vc_runtime()
        with mock.patch.object(aictl, "IS_WIN", False):
            self.assertEqual(aictl.missing_vc_runtime(), [])

    def test_unsafe_archive_refused(self):
        import zipfile
        bad = self.tmp / "bad.zip"
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("../escape.txt", "x")
        with self.assertRaises(aictl.AiError):
            aictl.safe_extract(bad, self.tmp / "out")
        self.assertFalse((self.tmp / "escape.txt").exists())

    def test_gui_errors_are_shown(self):
        with mock.patch.object(aictl, "report_gui_error") as shown, mock.patch.object(aictl, "CONFIG", self.cfg_path):
            with mock.patch("sys.stderr", io.StringIO()):
                self.assertEqual(aictl.main(["--gui", "connect", f"http://127.0.0.1:{free_port()}"]), 1)
        shown.assert_called_once()
        self.assertIn("can't reach", shown.call_args[0][0])

    def quiet_ret(self, fn, *a):
        box = []
        self.quiet(lambda: box.append(fn(*a)))
        return box[0]
