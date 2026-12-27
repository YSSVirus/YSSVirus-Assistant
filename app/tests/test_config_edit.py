"""Settings → Models: editing models and profiles in config.toml from the app (config_edit.py + /api/config).

Unit tests run on a copy of the project's real config.toml, so "comments and layout are kept" is checked on the
actual file. Gateway tests use the stand-in engine (plumbing only, never model quality or speed).
"""
import json
import shutil
import tempfile
import threading
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from common import PROJECT, Env, aictl

import config_edit as ce

LAN = {"Host": "192.168.1.50:8080"}  # what a phone or other PC sends


class Unit(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "config.toml"
        shutil.copy2(PROJECT / "config.toml", self.path)
        self.data = self.tmp / "data"
        self.orig = self.path.read_text(encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cfg(self):
        return tomllib.loads(self.path.read_text(encoding="utf-8"))

    def comments(self, text):
        return [ln for ln in text.splitlines() if ln.lstrip().startswith("#")]

    # ------------------------------------------------------------------ profiles

    def test_edit_profile_keeps_everything_else_byte_for_byte(self):
        before = self.cfg()
        res = ce.save(self.path, self.data, "profiles", "code", {"temperature": 0.35, "system": "Line one\nline \"two\""})
        after = self.cfg()
        self.assertEqual(after["profiles"]["code"]["temperature"], 0.35)
        self.assertEqual(after["profiles"]["code"]["system"], "Line one\nline \"two\"")
        for k in before:
            if k != "profiles":
                self.assertEqual(after[k], before[k], k)
        for p in before["profiles"]:
            if p != "code":
                self.assertEqual(after["profiles"][p], before["profiles"][p], p)
        self.assertEqual(self.comments(self.path.read_text(encoding="utf-8")), self.comments(self.orig))
        # only the two changed lines differ
        diff = [(a, b) for a, b in zip(self.orig.splitlines(), self.path.read_text(encoding="utf-8").splitlines()) if a != b]
        self.assertEqual(len(diff), 2, diff)
        self.assertTrue((self.data / "config-backups" / res["backup"]).read_text(encoding="utf-8") == self.orig)

    def test_new_profile_and_duplicate_name_refused(self):
        ce.save(self.path, self.data, "profiles", "writer", {"model": "qwen4-35b", "description": "Stories", "temperature": 1.1,
                                                             "top_p": 0.95, "system": "You write.", "loras": []}, new=True)
        self.assertEqual(self.cfg()["profiles"]["writer"],
                         {"model": "qwen4-35b", "description": "Stories", "temperature": 1.1, "top_p": 0.95,
                          "system": "You write.", "loras": []})
        with self.assertRaisesRegex(ce.ConfigError, "already exists"):
            ce.save(self.path, self.data, "profiles", "writer", {"model": "qwen4-35b"}, new=True)
        with self.assertRaisesRegex(ce.ConfigError, "no profile called"):
            ce.save(self.path, self.data, "profiles", "ghost", {"temperature": 0.2})

    def test_bad_values_are_refused_and_nothing_changes(self):
        bad = [({"temperature": 3}, "between"), ({"temperature": "hot"}, "number"), ({"top_p": 0}, "between"),
               ({"model": "nope"}, "unknown model"), ({"system": "x" * 20001}, "too long"),
               ({"description": "two\nlines"}, "one line"), ({"loras": [{"file": "../evil.gguf"}]}, "plain file name"),
               ({"loras": [{"file": "a.gguf", "scale": 2}]}, "between 0 and 1"), ({"gpu_layers": 5}, "can't be set"),
               ({"model": None}, "needed"), ({"temperature": True}, "number")]
        for values, msg in bad:
            with self.subTest(values=values), self.assertRaisesRegex(ce.ConfigError, msg):
                ce.save(self.path, self.data, "profiles", "chat", values)
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.orig)
        self.assertFalse((self.data / "config-backups").exists())  # refused before any backup was needed
        for name in ("Bad Name", "", "-x", "a" * 41, "dot/slash", "x]y"):
            with self.subTest(name=name), self.assertRaisesRegex(ce.ConfigError, "names use"):
                ce.save(self.path, self.data, "profiles", name, {"model": "qwen4-35b"}, new=True)

    def test_none_removes_a_key(self):
        ce.save(self.path, self.data, "profiles", "fast", {"top_p": None})
        self.assertNotIn("top_p", self.cfg()["profiles"]["fast"])

    def test_rename_profile_moves_default_and_keeps_comments(self):
        ce.save(self.path, self.data, "profiles", "everyday", {"description": "Renamed"}, rename_from="chat")
        c = self.cfg()
        self.assertNotIn("chat", c["profiles"])
        self.assertEqual(c["profiles"]["everyday"]["description"], "Renamed")
        self.assertEqual(c["profiles"]["everyday"]["model"], "qwen4-35b")
        self.assertEqual(c["engine"]["default_profile"], "everyday")
        self.assertEqual(self.comments(self.path.read_text(encoding="utf-8")), self.comments(self.orig))

    def test_rename_model_updates_profiles_that_use_it(self):
        ce.save(self.path, self.data, "models", "tiny", {}, rename_from="qwen35-4b")
        c = self.cfg()
        self.assertNotIn("qwen35-4b", c["models"])
        self.assertEqual(c["profiles"]["fast"]["model"], "tiny")
        with self.assertRaisesRegex(ce.ConfigError, "already exists"):
            ce.save(self.path, self.data, "models", "tiny", {}, rename_from="gpt-oss-20b")

    # ------------------------------------------------------------------ models

    def test_edit_model_fields_including_lists(self):
        args = ["--lazy-mode", "on", "--n-cpu-moe", "36", "-fa", "on"]
        ce.save(self.path, self.data, "models", "qwen4-35b", {"context": 32768, "cpu_moe": False, "extra_args": args,
                                                              "note": "Tuned"})
        m = self.cfg()["models"]["qwen4-35b"]
        self.assertEqual((m["context"], m["cpu_moe"], m["extra_args"], m["note"]), (32768, False, args, "Tuned"))
        self.assertEqual(m["repo"], "unsloth/Qwen4-35B-A3B-GGUF")
        # the inline comment after the value stays
        line = next(ln for ln in self.path.read_text(encoding="utf-8").splitlines() if ln.startswith("context = 32768"))
        self.assertIn("# 64k tokens", line)
        for bad, msg in [({"context": 100}, "between"), ({"context": 1.5}, "whole number"), ({"repo": "noslash"}, "owner/name"),
                         ({"extra_args": "--flag"}, "list"), ({"extra_args": ["a\nb"]}, "one line"), ({"cpu_moe": "yes"}, "on or off")]:
            with self.subTest(bad=bad), self.assertRaisesRegex(ce.ConfigError, msg):
                ce.save(self.path, self.data, "models", "qwen4-35b", bad)

    def test_delete_rules(self):
        with self.assertRaisesRegex(ce.ConfigError, "profiles use this model: chat, code, security"):
            ce.delete(self.path, self.data, "models", "qwen4-35b")
        with self.assertRaisesRegex(ce.ConfigError, "default profile"):
            ce.delete(self.path, self.data, "profiles", "chat")
        ce.delete(self.path, self.data, "models", "gpt-oss-20b")  # used by no profile
        ce.delete(self.path, self.data, "profiles", "fast")
        c = self.cfg()
        self.assertNotIn("gpt-oss-20b", c["models"])
        self.assertNotIn("fast", c["profiles"])
        self.assertIn("qwen35-4b", c["models"])  # the model the deleted profile used stays
        # the comment block above [profiles.chat] belongs to it and survives deleting the model above it
        self.assertIn("# Profiles: a model + personality + settings.", self.path.read_text(encoding="utf-8"))
        self.assertEqual(len(ce.backups(self.data)), 2)

    def test_last_profile_cant_go(self):
        p = self.tmp / "one.toml"
        p.write_text('[engine]\ndefault_profile = "a"\n[models.m]\nrepo = "o/r"\nquant = "Q4"\n[profiles.a]\nmodel = "m"\n'
                     '[profiles.b]\nmodel = "m"\n', encoding="utf-8")
        ce.delete(p, self.data, "profiles", "b")
        with self.assertRaisesRegex(ce.ConfigError, "default profile"):
            ce.delete(p, self.data, "profiles", "a")

    def test_new_model_section_goes_at_the_end_and_parses(self):
        ce.save(self.path, self.data, "models", "mine", {"repo": "someone/Thing-GGUF", "quant": "Q5_K_M", "context": 8192},
                new=True)
        self.assertEqual(self.cfg()["models"]["mine"], {"repo": "someone/Thing-GGUF", "quant": "Q5_K_M", "context": 8192})
        with self.assertRaisesRegex(ce.ConfigError, "needed: repo"):
            ce.save(self.path, self.data, "models", "half", {"quant": "Q4"}, new=True)

    def test_multiline_value_written_by_hand_is_refused_not_mangled(self):
        text = self.orig.replace('system = "@fast"',
                                 'system = """You are a helpful,\nconcise assistant."""')
        self.path.write_text(text, encoding="utf-8")
        with self.assertRaisesRegex(ce.ConfigError, "by hand"):
            ce.save(self.path, self.data, "profiles", "fast", {"system": "short"})
        self.assertEqual(self.path.read_text(encoding="utf-8"), text)

    def test_broken_file_is_reported_and_left_alone(self):
        self.path.write_text("[profiles.chat\nmodel = 1", encoding="utf-8")
        with self.assertRaisesRegex(ce.ConfigError, "fix it by hand"):
            ce.save(self.path, self.data, "profiles", "chat", {"temperature": 0.1})
        self.assertEqual(self.path.read_text(encoding="utf-8"), "[profiles.chat\nmodel = 1")

    def test_undo_restores_and_can_itself_be_undone(self):
        with self.assertRaisesRegex(ce.ConfigError, "no earlier version"):
            ce.undo(self.path, self.data)
        ce.save(self.path, self.data, "profiles", "chat", {"temperature": 0.11})
        changed = self.path.read_text(encoding="utf-8")
        r = ce.undo(self.path, self.data)
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.orig)
        # undo backed up the changed file first: going back again restores the change
        ce.undo(self.path, self.data, r["backup"])
        self.assertEqual(self.path.read_text(encoding="utf-8"), changed)
        with self.assertRaisesRegex(ce.ConfigError, "unknown backup"):
            ce.undo(self.path, self.data, "../../etc/passwd")

    def test_crlf_file_stays_crlf(self):
        self.path.write_bytes(self.orig.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8"))
        ce.save(self.path, self.data, "profiles", "chat", {"temperature": 0.5})
        ce.save(self.path, self.data, "profiles", "newp", {"model": "qwen4-35b"}, new=True)
        raw = self.path.read_bytes()
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        self.assertEqual(self.cfg()["profiles"]["newp"]["model"], "qwen4-35b")

    def test_two_saves_at_once_both_land(self):
        errs = []

        def go(i):
            try:
                ce.save(self.path, self.data, "profiles", f"p{i}", {"model": "qwen4-35b", "temperature": i / 10}, new=True)
            except Exception as e:  # noqa: BLE001
                errs.append(e)
        ts = [threading.Thread(target=go, args=(i,)) for i in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(errs, [])
        self.assertEqual({f"p{i}" for i in range(8)} - set(self.cfg()["profiles"]), set())
        self.assertEqual(len(ce.backups(self.data)), 8)

    def test_default_profile(self):
        ce.set_default_profile(self.path, self.data, "code")
        self.assertEqual(self.cfg()["engine"]["default_profile"], "code")
        with self.assertRaisesRegex(ce.ConfigError, "no profile"):
            ce.set_default_profile(self.path, self.data, "ghost")

    def test_view_lists_fields(self):
        v = ce.view(self.path)
        self.assertIn("qwen4-35b", v["models"])
        self.assertEqual(v["default_profile"], "chat")
        self.assertIn("context", v["fields"]["models"])

    def test_toml_value_round_trips(self):
        for v in ["plain", "quote \" and \\ back", "new\nline\ttab", "ünïcødé ✓", " sep", 0, -3, 0.1, 1e-5,
                  True, False, ["a", "b"], [{"file": "x.gguf", "scale": 0.5}], []]:
            with self.subTest(v=v):
                self.assertEqual(tomllib.loads("k = " + ce.toml_value(v))["k"], v)

    # ------------------------------------------------------------------ Hugging Face links

    def test_parse_hf_link(self):
        self.assertEqual(ce.parse_hf_link("https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF"), {"repo": "unsloth/Qwen4-35B-A3B-GGUF"})
        self.assertEqual(ce.parse_hf_link("unsloth/Qwen4-35B-A3B-GGUF"), {"repo": "unsloth/Qwen4-35B-A3B-GGUF"})
        r = ce.parse_hf_link("https://huggingface.co/bartowski/Qwen_Qwen3.5-4B-GGUF/blob/main/Qwen_Qwen3.5-4B-Q4_K_M.gguf")
        self.assertEqual(r["quant"], "Qwen_Qwen3.5-4B-Q4_K_M")
        r = ce.parse_hf_link("https://huggingface.co/u/R-GGUF/resolve/main/UD-Q6_K/R-UD-Q6_K-00001-of-00003.gguf?download=true")
        self.assertEqual((r["repo"], r["quant"]), ("u/R-GGUF", "R-UD-Q6_K"))
        for bad, msg in [("https://evil.example/u/r", "huggingface.co"), ("https://huggingface.co/datasets/x/y", "model repository"),
                         ("onlyone", "owner/name"), ("", "paste"), ("ftp://huggingface.co/a/b", "huggingface.co"),
                         ("https://huggingface.co/u/R/blob/main/mmproj-F16.gguf", "vision")]:
            with self.subTest(bad=bad), self.assertRaisesRegex(ce.ConfigError, msg):
                ce.parse_hf_link(bad)

    def test_quants_in_tree_and_names(self):
        tree = [{"type": "file", "path": "R-Q4_K_M.gguf", "size": 4},
                {"type": "file", "path": "UD-Q6_K/R-UD-Q6_K-00001-of-00002.gguf", "size": 10},
                {"type": "file", "path": "UD-Q6_K/R-UD-Q6_K-00002-of-00002.gguf", "size": 10},
                {"type": "file", "path": "mmproj-F16.gguf", "size": 1}, {"type": "file", "path": "README.md", "size": 1},
                {"type": "file", "path": "R-imatrix.gguf", "size": 4},  # importance matrix: not a model
                {"type": "file", "path": "R.imatrix.gguf", "size": 4},
                {"type": "directory", "path": "UD-Q6_K"}]
        q = ce.quants_in_tree(tree)
        self.assertEqual([(g["quant"], g["files"], g["bytes"], g["label"]) for g in q],
                         [("R-Q4_K_M", 1, 4, "Q4_K_M"), ("R-UD-Q6_K", 2, 20, "UD-Q6_K")])
        self.assertEqual(ce.mmproj_in_tree(tree), ["mmproj-F16.gguf"])
        self.assertEqual(ce.suggest_name("unsloth/Qwen4-35B-A3B-GGUF", "UD-Q4_K_XL", {}), "qwen4-35b-a3b-udq4kxl")
        self.assertEqual(ce.suggest_name("u/Thing-GGUF", "Q4_K_M", {"thing-q4km": {}}), "thing-q4km-2")
        self.assertTrue(ce.NAME_RX.match(ce.suggest_name("u/!!!", "", {})))

    def test_flag_warnings(self):
        caps = {"flags": ["-c", "--ctx-size", "--n-cpu-moe", "-fa"]}
        self.assertEqual(ce.flag_warnings(["--n-cpu-moe", "36", "-fa", "on", "--made-up"], caps),
                         ["--made-up isn't a flag this engine build knows"])
        self.assertEqual(ce.flag_warnings(["--anything"], None), [])  # no engine to ask: no warnings


class Api(Env):
    """/api/config: admins on the PC itself only; every change is backed up and logged (without the long texts)."""
    auth = '"accounts"'

    def setUp(self):
        super().setUp()
        self.url = self.inproc_gateway()
        self.req(self.url + "/api/account", {"action": "setup", "username": "owner1", "password": "owner-password"})

    def login(self, name, pw):
        st, hdrs, _ = self.req(self.url + "/api/login", {"username": name, "password": pw}, headers=LAN)
        self.assertEqual(st, 200)
        return {**LAN, "Cookie": hdrs["Set-Cookie"].split(";")[0]}

    def post(self, body, headers=None):
        return self.req(self.url + "/api/config", body, headers=headers)

    def test_view(self):
        code, _, v = self.req(self.url + "/api/config")
        self.assertEqual(code, 200)
        self.assertTrue(v["can_edit"])
        self.assertEqual(set(v["profiles"]), {"chat", "tuned"})
        self.assertEqual(v["status"]["big"], {"downloaded": True, "used_by": ["chat"]})
        self.assertFalse(v["needs_reload"])

    def test_save_reloads_the_gateways_config_and_logs_without_text(self):
        code, _, r = self.post({"action": "save", "kind": "profiles", "name": "chat",
                                "values": {"system": "SECRET-LONG-PROMPT", "temperature": 0.25}})
        self.assertEqual(code, 200, r)
        self.assertTrue(r["backup"].startswith("config-"))
        self.assertEqual(self.gw.cfg["profiles"]["chat"]["temperature"], 0.25)  # picked up without a restart
        self.assertEqual(self.req(self.url + "/api/profiles")[2]["profiles"]["chat"]["system"], "SECRET-LONG-PROMPT")
        entries = self.req(self.url + "/api/logs/activity?kind=model")[2]["entries"]
        self.assertEqual((entries[0]["action"], entries[0]["details"]), ("save", {"kind": "profiles", "name": "chat"}))
        self.assertNotIn("SECRET-LONG-PROMPT", json.dumps(entries))

    def test_refused_off_this_pc_and_for_non_admins(self):
        self.req(self.url + "/api/users", {"action": "update", "username": "owner1", "tools": "all"})
        h = self.login("owner1", "owner-password")
        code, _, r = self.post({"action": "save", "kind": "profiles", "name": "chat", "values": {"temperature": 0.1}}, h)
        self.assertEqual((code, r["error"]["code"]), (403, "local_only"))
        self.assertFalse(self.req(self.url + "/api/config", headers=h)[2]["can_edit"])
        self.req(self.url + "/api/users", {"action": "add", "username": "kid", "password": "kid-password", "role": "user"})
        kid = self.login("kid", "kid-password")
        self.assertEqual(self.post({"action": "undo"}, kid)[2]["error"]["code"], "admin_only")
        self.assertEqual(self.req(self.url + "/api/config", headers=LAN)[0], 401)
        self.assertEqual(self.post({"action": "undo"}, {"Origin": "http://evil.example"})[0], 403)  # CSRF
        self.assertNotIn("temperature", aictl.load_config(self.cfg_path)["profiles"]["chat"])

    def test_bad_change_is_400_and_file_untouched(self):
        before = self.cfg_path.read_text()
        code, _, r = self.post({"action": "save", "kind": "profiles", "name": "chat", "values": {"temperature": 9}})
        self.assertEqual((code, r["error"]["code"]), (400, "config"))
        self.assertEqual(self.post({"action": "nope"})[0], 400)
        self.assertEqual(self.post({"action": "delete", "kind": "models", "name": "big"})[2]["error"]["code"], "config")
        self.assertEqual(self.cfg_path.read_text(), before)

    def test_launcher_rejection_is_undone(self):
        before = self.cfg_path.read_text()
        with mock.patch.object(aictl, "load_config", side_effect=aictl.AiError("launcher says no")):
            code, _, r = self.post({"action": "save", "kind": "profiles", "name": "chat", "values": {"temperature": 0.3}})
        self.assertEqual(code, 400)
        self.assertIn("undone", r["error"]["message"])
        self.assertEqual(self.cfg_path.read_text(), before)

    def test_reload_needed_after_model_change_and_loaded_profile_protected(self):
        self.start_engine("chat")
        self.assertFalse(self.req(self.url + "/api/config")[2]["needs_reload"])
        r = self.post({"action": "save", "kind": "models", "name": "big", "values": {"context": 8192}})[2]
        self.assertTrue(r["needs_reload"], r)
        code, _, r = self.post({"action": "delete", "kind": "profiles", "name": "chat"})
        self.assertEqual((code, r["error"]["code"]), (400, "in_use"))
        # switching to the same profile again restarts the engine with the new context
        self.assertEqual(self.req(self.url + "/api/profile", {"name": "chat"})[0], 202)
        # the restart writes the engine's state a moment after needs_reload clears: wait for both (it failed ~1 in 4)
        for _ in range(100):
            if not self.req(self.url + "/api/config")[2]["needs_reload"] and "engine" in aictl.read_state():
                break
            threading.Event().wait(0.1)
        self.assertFalse(self.req(self.url + "/api/config")[2]["needs_reload"])
        self.assertIn("8192", aictl.read_state()["engine"]["args"])

    def test_rename_loaded_profile_follows(self):
        self.start_engine("chat")
        r = self.post({"action": "save", "kind": "profiles", "name": "talk", "values": {}, "rename_from": "chat"})[2]
        self.assertEqual(r["loaded"], "talk")
        self.assertEqual(aictl.read_state()["profile"], "talk")
        self.assertEqual(aictl.load_config(self.cfg_path)["engine"]["default_profile"], "talk")

    def test_add_model_from_link_and_download(self):
        tree = [{"type": "file", "path": "Thing-Q4_K_M.gguf", "size": 4, "lfs": {"oid": "x"}},
                {"type": "file", "path": "Thing-Q8_0.gguf", "size": 8}]
        with mock.patch.object(aictl, "hf_tree", return_value=tree):
            look = self.post({"action": "hf_look", "link": "https://huggingface.co/someone/Thing-GGUF"})[2]
        self.assertEqual([q["label"] for q in look["quants"]], ["Q4_K_M", "Q8_0"])
        self.assertEqual(look["name"], "thing-q4km")
        with mock.patch.object(self.gw, "start_setup", return_value=(202, {"setup": {"state": "running"}})) as st:
            code, _, r = self.post({"action": "add_model", "link": "someone/Thing-GGUF", "quant": "Thing-Q8_0",
                                    "context": 16384, "download": True})
        self.assertEqual(code, 200, r)
        st.assert_called_once()
        self.assertEqual(st.call_args.args[:2], ("thing-q80", False))  # downloads, but doesn't switch to it
        m = aictl.load_config(self.cfg_path)["models"]["thing-q80"]
        self.assertEqual((m["repo"], m["quant"], m["context"], m["gpu_layers"]), ("someone/Thing-GGUF", "Thing-Q8_0", 16384, 99))
        self.assertIn("thing-q80", self.gw.cfg["models"])  # start_setup checks gw.cfg: must be fresh
        with mock.patch.object(aictl, "hf_tree", side_effect=aictl.AiError("Hugging Face said 404")):
            self.assertIn("404", self.post({"action": "hf_look", "link": "x/y"})[2]["error"])
        self.assertIn("pick which file", self.post({"action": "add_model", "link": "x/y"})[2]["error"]["message"])

    def test_undo_via_api(self):
        self.post({"action": "save", "kind": "profiles", "name": "chat", "values": {"temperature": 0.9}})
        r = self.post({"action": "undo"})[2]
        self.assertNotIn("temperature", r["profiles"]["chat"])
        self.assertNotIn("temperature", self.gw.cfg["profiles"]["chat"])


if __name__ == "__main__":
    unittest.main()
