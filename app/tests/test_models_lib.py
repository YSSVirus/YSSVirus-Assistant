"""Models page: library fit, Hugging Face search/look, Ollama and link sources, what's on disk, removing.

A fake Hugging Face + Ollama registry + plain file server runs in this process; nothing touches the internet.
"""
import hashlib
import http.server
import json
import threading
import time
import urllib.parse
from pathlib import Path
from unittest import mock

from common import EMPTY, Env, aictl

LAN = {"Host": "192.168.1.50:8080"}  # what a phone or other PC sends

import config_edit
import models_lib
import models_safety
import websearch

MODEL = EMPTY + b"m" * 5000
PROJ = EMPTY + b"p" * 700
NOT_GGUF = b"<html>nope</html>" + b"x" * 100
sha = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731


class Fake(http.server.BaseHTTPRequestHandler):
    files: dict = {}     # path -> bytes
    json: dict = {}      # path -> object
    seen: list = []

    def do_HEAD(self):  # noqa: N802
        self.do_GET(head=True)

    def do_GET(self, head=False):  # noqa: N802
        u = urllib.parse.urlsplit(self.path)
        Fake.seen.append(self.path)
        if u.path in Fake.json:
            body = json.dumps(Fake.json[u.path]).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
        elif u.path in Fake.files:
            data = Fake.files[u.path]
            start = int((self.headers.get("Range") or "bytes=0-")[6:].split("-")[0] or 0)
            body = data[start:]
            self.send_response(206 if start else 200)
        else:
            body = b"{}"
            self.send_response(404)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def log_message(self, *a):
        pass


class Base(Env):
    def setUp(self):
        super().setUp()
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.servers.append(srv)
        self.base = f"http://127.0.0.1:{srv.server_address[1]}"
        digest = "sha256:" + sha(MODEL)
        Fake.seen = []
        Fake.json = {
            "/api/models": [{"id": "org/New-GGUF", "downloads": 10, "likes": 1, "lastModified": "2026-12-01T00:00:00Z"},
                            {"id": "not a repo"}],
            "/api/models/org/New-GGUF/tree/main": [
                {"type": "file", "path": "New-30B-A3B-Q4_K_M.gguf", "size": len(MODEL), "lfs": {"oid": sha(MODEL)}},
                {"type": "file", "path": "New-30B-A3B-Q8_0.gguf", "size": 9000},
                {"type": "file", "path": "mmproj-F16.gguf", "size": len(PROJ), "lfs": {"oid": sha(PROJ)}},
                {"type": "file", "path": "README.md", "size": 10}],
            "/v2/library/tiny/manifests/1b": {"layers": [
                {"mediaType": "application/vnd.ollama.image.model", "digest": digest, "size": len(MODEL)},
                {"mediaType": "application/vnd.ollama.image.projector", "digest": "sha256:" + sha(PROJ), "size": len(PROJ)},
                {"mediaType": "application/vnd.ollama.image.template", "digest": "sha256:" + "0" * 64, "size": 10}]},
            "/v2/library/liar/manifests/1b": {"layers": [
                {"mediaType": "application/vnd.ollama.image.model", "digest": "sha256:" + "1" * 64, "size": len(MODEL)}]},
        }
        Fake.files = {
            "/org/New-GGUF/resolve/main/New-30B-A3B-Q4_K_M.gguf": MODEL,
            "/org/New-GGUF/resolve/main/mmproj-F16.gguf": PROJ,
            f"/v2/library/tiny/blobs/{digest}": MODEL,
            f"/v2/library/tiny/blobs/sha256:{sha(PROJ)}": PROJ,
            "/v2/library/liar/blobs/sha256:" + "1" * 64: MODEL,
            "/files/good.gguf": MODEL,
            "/files/fake.gguf": NOT_GGUF,
        }
        for p in (mock.patch.object(aictl, "HF", self.base), mock.patch.object(aictl, "OLLAMA", self.base)):
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(models_safety, "defender", lambda path, timeout=0: (True, "Windows Defender found no threats"))
        p.start()
        self.addCleanup(p.stop)
        self.mach = {"ram_gb": 46.0, "vram_gb": 6.0, "disk_free_gb": 500.0}

    def add_model(self, name, values):
        config_edit.save(self.cfg_path, self.tmp / "data", "models", name, values, new=True)
        self.cfg = aictl.load_config(self.cfg_path)


class Fit(Base):
    def test_levels(self):
        f = models_lib.fit
        self.assertEqual(f(3, {"moe": False, "total_b": 4}, self.mach)["level"], "good")       # on the GPU
        self.assertEqual(f(18, {"moe": True, "active_b": 3}, self.mach)["level"], "good")      # MoE
        self.assertEqual(f(17, {"moe": False, "total_b": 27}, self.mach)["level"], "slow")     # dense 27B
        self.assertEqual(f(8, {"moe": False, "total_b": 12}, self.mach)["level"], "ok")
        self.assertEqual(f(51, {"moe": True}, self.mach)["level"], "tight")                    # Qwen4 Q6 on 46 GB
        self.assertEqual(f(63, {"moe": True}, self.mach)["level"], "too_big")
        self.assertEqual(f(600, {}, self.mach)["level"], "no_space")
        self.assertEqual(f(600, {}, self.mach, installed=True)["level"], "too_big")             # already on disk
        self.assertEqual(f(None, {}, self.mach)["level"], "unknown")

    def test_machine_reads_ram_graphics_memory_and_disk(self):
        with mock.patch.object(aictl, "ram_info", return_value=(40.0, 30.0)), \
                mock.patch.object(aictl, "gpu_name", return_value="NVIDIA GeForce GTX 1060 6GB, 6144 MiB"):
            m = models_lib.machine(aictl, self.cfg)
        self.assertEqual((m["ram_gb"], m["vram_gb"]), (42.9, 6.0))
        self.assertIn("1060", m["gpu"])
        self.assertGreater(m["disk_free_gb"], 0)
        with mock.patch.object(aictl, "gpu_name", side_effect=OSError("no nvidia-smi")):
            self.assertIsNone(models_lib.machine(aictl, self.cfg)["vram_gb"])

    def test_every_shell_file_is_tracked_by_git(self):
        """A file the app needs but git ignores is missing from every Setup.exe (web/js/models/ hit `models/`)."""
        import re as _re
        import shutil as _sh
        import subprocess as _sp
        if not _sh.which("git"):
            self.skipTest("no git")
        web = aictl.ROOT / "web"
        shell = _re.findall(r'"(js/[^"]+|[^"/]+\.(?:css|html|json))"', (web / "sw.js").read_text(encoding="utf-8"))
        paths = [str(web / p) for p in shell] + [str(aictl.ROOT / "models-catalog.json"), str(aictl.ROOT / "models_lib.py")]
        r = _sp.run(["git", "check-ignore", *paths], cwd=aictl.ROOT, capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "", "git ignores files the app needs")

    def test_guess_shape_and_catalog(self):
        g = models_lib.guess_shape("unsloth/Qwen4-35B-A3B-GGUF")
        self.assertEqual((g["moe"], g["total_b"], g["active_b"]), (True, 35.0, 3.0))
        self.assertFalse(models_lib.guess_shape("Qwen3.8-27B-GGUF")["moe"])
        cat = models_lib.load_catalog(aictl.ROOT)
        self.assertGreater(len(cat["models"]), 10)
        ids = [m["id"] for m in cat["models"]]
        self.assertEqual(len(ids), len(set(ids)))
        for m in cat["models"]:
            src = m["source"]
            self.assertTrue(bool(src.get("hf")) != bool(src.get("ollama")), m["id"])
            self.assertIn(models_lib.kind(m), models_lib.KINDS, m["id"])
            if models_lib.kind(m) != "text":   # shown, not installed here: a repo, and what runs it
                self.assertTrue(config_edit.REPO_RX.match(src["hf"]) and m.get("runs") and m.get("license"), m["id"])
                self.assertNotIn(m["id"], [x for ids in cat["picks"].values() for x in ids])
                with self.assertRaises(models_lib.ModelsError):
                    models_lib.catalog_entry(aictl.ROOT, m["id"])
            elif src.get("hf"):
                self.assertTrue(config_edit.REPO_RX.match(src["hf"]) and src.get("quant"), m["id"])
            else:
                self.assertTrue(config_edit.OLLAMA_RX.match(src["ollama"]), m["id"])
            self.assertGreater(m["size_gb"], 0)


class Sources(Base):
    def test_search_keeps_only_repo_ids(self):
        r = models_lib.hf_search(aictl, "new")
        self.assertEqual([x["repo"] for x in r], ["org/New-GGUF"])
        self.assertIn("filter=gguf", Fake.seen[-1])
        with self.assertRaises(models_lib.ModelsError):
            models_lib.hf_search(aictl, "  ")

    def test_kind_of(self):
        k = models_lib.kind_of
        self.assertEqual(k("https://huggingface.co/org/New-GGUF"), "hf")
        self.assertEqual(k("org/New-GGUF"), "hf")
        self.assertEqual(k("https://ollama.com/library/gemma4:12b"), "ollama")
        self.assertEqual(k("gemma4:12b"), "ollama")
        self.assertEqual(k("https://example.org/m.gguf"), "url")
        self.assertEqual(models_lib.ollama_name("https://ollama.com/library/gemma4:12b"), "gemma4:12b")
        self.assertEqual(models_lib.ollama_name("ollama:gemma4"), "gemma4")
        with self.assertRaises(models_lib.ModelsError):
            models_lib.ollama_name("rm -rf /")

    def test_look_hf_lists_quants_with_sizes_and_fit(self):
        f = models_lib.look(aictl, self.cfg, "https://huggingface.co/org/New-GGUF", self.mach)
        self.assertEqual(f["kind"], "hf")
        self.assertEqual(f["quant"], "New-30B-A3B-Q4_K_M")
        self.assertEqual([q["label"] for q in f["quants"]], ["Q4_K_M", "Q8_0"])
        self.assertEqual(f["mmproj"], ["mmproj-F16.gguf"])
        self.assertTrue(f["moe"])
        self.assertIn("level", f["quants"][0]["fit"])

    def test_ollama_pull_checks_sha256_and_keeps_bad_files(self):
        f = models_lib.look(aictl, self.cfg, "tiny:1b", self.mach)
        self.assertEqual((f["kind"], f["ollama"]), ("ollama", "tiny:1b"))
        self.add_model("tiny", models_lib.model_values(f, {"vision": True}))
        self.quiet(aictl.cmd_pull, self.cfg, "tiny")
        d = aictl.model_dir(self.cfg, self.cfg["models"]["tiny"])
        self.assertEqual(d.name, "ollama__tiny_1b")
        self.assertEqual((d / "model.gguf").read_bytes(), MODEL)
        self.assertEqual((d / "mmproj.gguf").read_bytes(), PROJ)
        self.assertEqual(aictl.local_model_file(self.cfg, self.cfg["models"]["tiny"], True), d / "mmproj.gguf")
        self.add_model("liar", {"ollama": "liar:1b"})
        with self.assertRaisesRegex(aictl.AiError, "don.t match"):
            self.quiet(aictl.cmd_pull, self.cfg, "liar")
        self.assertTrue((aictl.model_dir(self.cfg, self.cfg["models"]["liar"]) / "model.gguf.bad").exists())

    def test_links_must_be_public_https_gguf(self):
        with self.assertRaises(models_lib.ModelsError):
            models_lib.look(aictl, self.cfg, "http://example.org/m.gguf", self.mach)  # not https
        with self.assertRaises(config_edit.ConfigError):
            self.add_model("x", {"url": "https://example.org/m.bin"})
        self.add_model("home", {"url": "https://127.0.0.1/files/good.gguf"})
        with self.assertRaisesRegex(aictl.AiError, "home-network|this PC"):
            self.quiet(aictl.cmd_pull, self.cfg, "home")

    def test_link_download_needs_the_gguf_magic(self):
        good = {"url": self.base.replace("http://", "https://") + "/files/good.gguf"}
        self.add_model("good", good)
        self.add_model("fake", {"url": self.base.replace("http://", "https://") + "/files/fake.gguf"})
        # the fake server speaks plain http on 127.0.0.1: let these two through the public-address check
        plain = lambda m: [{"name": "model.gguf", "url": m["url"].replace("https://", "http://"), "size": None,  # noqa: E731
                            "sha256": None, "public_only": True}]
        with mock.patch.object(websearch, "public_only", lambda *a, **k: None), \
                mock.patch.object(aictl, "url_files", plain):
            self.quiet(aictl.cmd_pull, self.cfg, "good")
            with self.assertRaisesRegex(aictl.AiError, "isn't a GGUF"):
                self.quiet(aictl.cmd_pull, self.cfg, "fake")
        self.assertEqual(aictl.local_model_file(self.cfg, self.cfg["models"]["good"]).read_bytes(), MODEL)
        self.assertTrue((aictl.model_dir(self.cfg, self.cfg["models"]["fake"]) / "model.gguf.bad").exists())
        self.assertIsNone(aictl.local_model_file(self.cfg, self.cfg["models"]["fake"]))

    def test_gguf_check_is_only_for_models(self):
        url = self.base + "/files/fake.gguf"
        dest = self.tmp / "engine.zip"
        aictl.download(url, dest, None, lambda p: True)  # engine zips and the like: no magic asked for
        self.assertEqual(dest.read_bytes(), NOT_GGUF)
        part = self.tmp / "m.gguf.part"
        part.write_bytes(b"<htm")  # a resumed part that isn't a model: closed before it is renamed (Windows)
        with self.assertRaisesRegex(aictl.AiError, "isn't a GGUF"):
            aictl.download(url, self.tmp / "m.gguf", None, lambda p: True, magic=aictl.GGUF_MAGIC)
        self.assertTrue((self.tmp / "m.gguf.bad").exists())

    def test_one_source_per_model(self):
        with self.assertRaisesRegex(config_edit.ConfigError, "one place"):
            self.add_model("two", {"repo": "org/New-GGUF", "quant": "Q4_K_M", "ollama": "tiny:1b"})
        with self.assertRaisesRegex(config_edit.ConfigError, "needed: repo"):
            self.add_model("none", {"context": 4096})


class Disk(Base):
    def setUp(self):
        super().setUp()
        # a second quant in big's folder that shares big's vision file, an unused folder and a leftover part
        self.add_model("big-q8", {"repo": "org/Big-GGUF", "quant": "Q8_0", "mmproj": "F16"})
        (self.tmp / "models" / "org__Big-GGUF" / "Big-Q8_0.gguf").write_bytes(b"GGUF" + b"8" * 100)
        (self.tmp / "models" / "old__Gone-GGUF").mkdir()
        (self.tmp / "models" / "old__Gone-GGUF" / "Gone-Q4.gguf").write_bytes(b"GGUF" * 10)
        (self.tmp / "models" / "org__Small-GGUF" / "Other-Q2.gguf.part").write_bytes(b"GGUF")

    def test_installed_counts_shared_files_and_orphans(self):
        inst = models_lib.installed(aictl, self.cfg)
        rows = {r["name"]: r for r in inst["models"]}
        self.assertEqual(sorted(rows["big"]["files"]), ["Big-Q4_K_M.gguf", "mmproj-F16.gguf"])
        self.assertEqual(sorted(rows["big-q8"]["files"]), ["Big-Q8_0.gguf", "mmproj-F16.gguf"])
        self.assertTrue(rows["big"]["have"] and rows["big-q8"]["have"])
        self.assertEqual(rows["big"]["profiles"], ["chat"])
        orphans = {o["path"]: o for o in inst["orphans"]}
        self.assertEqual(set(orphans), {"old__Gone-GGUF", "org__Small-GGUF/Other-Q2.gguf.part"})
        self.assertTrue(orphans["old__Gone-GGUF"]["folder"])

    def test_remove_checks_name_profiles_and_loaded(self):
        data = self.tmp / "data"
        with self.assertRaisesRegex(models_lib.ModelsError, "type the model's name"):
            models_lib.remove_model(aictl, self.cfg, data, "big-q8", "big")
        with self.assertRaisesRegex(models_lib.ModelsError, "profiles use this model: chat"):
            models_lib.remove_model(aictl, self.cfg, data, "big", "big")
        aictl.write_state({"engine": {"pid": 1}, "profile": "tuned"})
        self.add_model("x", {"repo": "org/Small-GGUF", "quant": "Q9"})
        config_edit.save(self.cfg_path, data, "profiles", "tuned", {"model": "small"})
        with self.assertRaisesRegex(models_lib.ModelsError, "downloading"):
            models_lib.remove_model(aictl, self.cfg, data, "big-q8", "big-q8", downloading="big-q8")
        self.cfg = aictl.load_config(self.cfg_path)
        cfg2 = dict(self.cfg, profiles={**self.cfg["profiles"], "tuned": {"model": "big-q8"}})
        with self.assertRaisesRegex(models_lib.ModelsError, "loaded right now"):
            models_lib.remove_model(aictl, cfg2, data, "big-q8", "big-q8")
        self.assertTrue((self.tmp / "models" / "org__Big-GGUF" / "Big-Q8_0.gguf").exists())

    def test_remove_deletes_only_its_own_files_and_backs_up_config(self):
        r = models_lib.remove_model(aictl, self.cfg, self.tmp / "data", "big-q8", "big-q8")
        self.assertEqual(r["files"], ["Big-Q8_0.gguf"])  # the shared vision file stays for big
        self.assertEqual(r["freed"], 104)
        d = self.tmp / "models" / "org__Big-GGUF"
        self.assertEqual(sorted(p.name for p in d.iterdir()), ["Big-Q4_K_M.gguf", "mmproj-F16.gguf"])
        cfg = aictl.load_config(self.cfg_path)
        self.assertNotIn("big-q8", cfg["models"])
        self.assertIn("big-q8", (self.tmp / "data" / "config-backups" / r["backup"]).read_text())
        # the last model in a folder takes the folder with it
        config_edit.save(self.cfg_path, self.tmp / "data", "profiles", "tuned", {"model": "big"})
        cfg = aictl.load_config(self.cfg_path)
        r = models_lib.remove_model(aictl, cfg, self.tmp / "data", "small", "small")
        self.assertEqual(r["files"], ["Small-Q4_K_M.gguf"])
        self.assertTrue((self.tmp / "models" / "org__Small-GGUF" / "Other-Q2.gguf.part").exists())  # not small's

    def test_remove_refuses_files_outside_the_models_folder(self):
        outside = self.tmp / "elsewhere.gguf"
        outside.write_bytes(b"GGUF")
        with mock.patch.object(models_lib, "own_files", lambda ctl, cfg, m: [outside] if m.get("quant") == "Q8_0" else []):
            with self.assertRaisesRegex(models_lib.ModelsError, "isn't inside the models folder"):
                models_lib.remove_model(aictl, self.cfg, self.tmp / "data", "big-q8", "big-q8")
        self.assertTrue(outside.exists())
        self.assertIn("big-q8", aictl.load_config(self.cfg_path)["models"])

    def test_remove_orphan(self):
        with self.assertRaisesRegex(models_lib.ModelsError, "type its name"):
            models_lib.remove_orphan(aictl, self.cfg, "old__Gone-GGUF", "old")
        with self.assertRaisesRegex(models_lib.ModelsError, "isn't an unused file"):
            models_lib.remove_orphan(aictl, self.cfg, "org__Big-GGUF", "org__Big-GGUF")
        with self.assertRaisesRegex(models_lib.ModelsError, "pick something"):
            models_lib.remove_orphan(aictl, self.cfg, "../config.toml", "config.toml")
        r = models_lib.remove_orphan(aictl, self.cfg, "old__Gone-GGUF", "old__Gone-GGUF")
        self.assertEqual(r["freed"], 40)
        self.assertFalse((self.tmp / "models" / "old__Gone-GGUF").exists())


class Api(Base):
    auth = '"accounts"'

    def setUp(self):
        super().setUp()
        aictl.utf8_console()  # what `ai serve` does first: downloads print "→" from the gateway's thread
        self.url = self.inproc_gateway()
        self.req(self.url + "/api/account", {"action": "setup", "username": "owner1", "password": "owner-password"})

    def post(self, body, headers=None):
        return self.req(self.url + "/api/models", body, headers=headers)

    def login(self, name, pw):
        st, hdrs, _ = self.req(self.url + "/api/login", {"username": name, "password": pw}, headers=LAN)
        self.assertEqual(st, 200)
        return {**LAN, "Cookie": hdrs["Set-Cookie"].split(";")[0]}

    def test_install_download_and_remove_end_to_end(self):
        code, _, v = self.req(self.url + "/api/models")
        self.assertEqual(code, 200, v)
        self.assertTrue(v["can_edit"])
        self.assertTrue(v["library"] and all("fit" in e for e in v["library"]))
        code, _, r = self.post({"action": "look", "link": "org/New-GGUF"})
        self.assertEqual(code, 200, r)
        found = r["found"]
        # the page can't swap in another file: the server looks the link up again
        code, _, r = self.post({"action": "install", "found": found, "quant": "../../evil", "name": "new"})
        self.assertEqual((code, r["error"]["message"]), (400, "that file isn't in the repository"))
        code, _, r = self.post({"action": "install", "found": found, "quant": found["quant"], "name": "new",
                                "mmproj": "mmproj-F16.gguf", "profile": "newprof", "download": True})
        self.assertEqual(code, 200, r)
        self.assertEqual(self.gw.cfg["profiles"]["newprof"]["model"], "new")
        self.assertTrue(self.gw.cfg["models"]["new"]["cpu_moe"])  # A3B in the name
        for _ in range(100):
            if (self.gw.setup_job or {}).get("state") != "running":
                break
            time.sleep(0.1)
        self.assertEqual(self.gw.setup_job["state"], "done", self.gw.setup_job)
        row = next(x for x in self.req(self.url + "/api/models")[2]["models"] if x["name"] == "new")
        self.assertTrue(row["have"])
        self.assertEqual(row["bytes"], len(MODEL) + len(PROJ))
        self.assertIn(row["check"]["level"], ("ok", "note"))  # looked at before anything loaded it
        self.assertIn("defender", [c["what"] for c in row["check"]["checks"]])
        code, _, r = self.post({"action": "remove", "name": "new", "confirm": "new"})
        self.assertEqual((code, r["error"]["message"][:28]), (400, "profiles use this model: new"))
        self.req(self.url + "/api/config", {"action": "delete", "kind": "profiles", "name": "newprof"})
        code, _, r = self.post({"action": "remove", "name": "new", "confirm": "new"})
        self.assertEqual(code, 200, r)
        self.assertEqual(r["freed"], len(MODEL) + len(PROJ))
        self.assertFalse((self.tmp / "models" / "org__New-GGUF").exists())
        entries = self.req(self.url + "/api/logs/activity?kind=model")[2]["entries"]
        rm = next(e for e in entries if e["action"] == "remove")
        self.assertEqual(rm["details"], {"name": "new", "freed_gb": 0.0})
        self.assertNotIn("confirm", json.dumps(entries))

    def test_ollama_install_queues_behind_a_running_download(self):
        with self.gw.setup_lock:
            self.gw.setup_job = {"state": "running", "model": "big", "cancel": False}
        code, _, r = self.post({"action": "look", "link": "https://ollama.com/library/tiny:1b"})
        self.assertEqual(code, 200, r)
        self.assertTrue(r["found"]["vision"])
        code, _, r = self.post({"action": "install", "found": r["found"], "name": "tiny", "vision": True})
        self.assertEqual(code, 200, r)
        self.assertTrue(r["queued"])
        self.assertEqual(r["queue"], ["tiny"])
        self.assertEqual(self.gw.cfg["models"]["tiny"], {"ollama": "tiny:1b", "mmproj": "projector", "context": 8192,
                                                         "gpu_layers": 99})
        code, _, r = self.post({"action": "cancel"})
        self.assertEqual((code, r["queue"]), (200, []))

    def test_only_admins_and_changes_only_on_this_pc(self):
        self.req(self.url + "/api/users", {"action": "add", "username": "kim", "password": "kim-password-1", "role": "user"})
        kim = self.login("kim", "kim-password-1")
        self.assertEqual(self.req(self.url + "/api/models", headers=kim)[0], 403)
        owner = self.login("owner1", "owner-password")
        code, _, v = self.req(self.url + "/api/models", headers=owner)
        self.assertEqual(code, 200)
        self.assertFalse(v["can_edit"])
        self.assertEqual(self.post({"action": "search", "q": "new"}, owner)[0], 200)  # reading only
        for body in ({"action": "remove", "name": "small", "confirm": "small"},
                     {"action": "install", "found": {"kind": "hf", "repo": "org/New-GGUF"}},
                     {"action": "remove_orphan", "path": "x", "confirm": "x"}, {"action": "download", "name": "small"},
                     {"action": "check", "name": "small"}, {"action": "check_cancel"}, {"action": "use", "id": "qwen4-35b-a3b"},
                     {"action": "accept", "name": "small", "confirm": "small"}, {"action": "auto", "mode": "switch"}):
            code, _, r = self.post(body, owner)
            self.assertEqual((code, r["error"]["code"]), (403, "local_only"), body)
        self.assertTrue((self.tmp / "models" / "org__Small-GGUF" / "Small-Q4_K_M.gguf").exists())
