"""The installed app keeps the program and this PC's data apart (install.json), starts from the shipped
settings, and can import an existing setup without moving or overwriting anything.

The Setup.exe itself (installer/build.ps1, IExpress) is checked by building and test-installing it by
hand (installer/README.md), not here.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from common import aictl  # noqa: F401  (sets up sys.path)


class Home(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        self.prog = self.d / "Programs" / "app"
        self.prog.mkdir(parents=True)
        self.data = self.d / "data-home"

    def test_where_the_data_lives(self):
        env = {k: v for k, v in os.environ.items() if k != "AI_HOME"}
        with mock.patch.object(aictl, "ROOT", self.prog), mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(aictl._home(), self.prog)  # a plain folder keeps everything in itself
            (self.prog / "install.json").write_text(json.dumps({"home": str(self.data)}), encoding="utf-8")
            self.assertEqual(aictl._home(), self.data)  # installed: apart from the program
            os.environ["AI_HOME"] = str(self.d / "other")
            self.assertEqual(aictl._home(), self.d / "other")
            del os.environ["AI_HOME"]
            (self.prog / "install.json").write_bytes(b"\xef\xbb\xbf{}")  # broken marker: fall back, don't crash
            self.assertEqual(aictl._home(), self.prog)

    def test_first_start_copies_the_shipped_settings_once(self):
        (self.prog / "config.toml").write_text("[server]\nport = 8080\n", encoding="utf-8")
        cfg = self.data / "config.toml"
        with mock.patch.multiple(aictl, ROOT=self.prog, HOME=self.data, CONFIG=cfg):
            aictl.seed_home()
            self.assertIn("port = 8080", cfg.read_text())
            cfg.write_text("[server]\nport = 9000\n", encoding="utf-8")
            aictl.seed_home()
            self.assertIn("port = 9000", cfg.read_text())  # never overwritten
            self.assertEqual(aictl.dir_of({"engine": {"models_dir": "models"}}, "models_dir"), self.data / "models")


class Import(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        self.old = self.d / "old-folder"
        (self.old / "data" / "chats").mkdir(parents=True)
        (self.old / "config.toml").write_text(
            '[server]\nport = 8080\ndata_dir = "data"\n\n[engine]\nmodels_dir = "models"\nadapters_dir = "adapters"\n'
            'server_binary = "engine/b1/llama-server.exe"\ndefault_profile = "chat"\n\n'
            '[models.m]\nrepo = "o/M-GGUF"\nquant = "Q4"\n\n[profiles.chat]\nmodel = "m"\n', encoding="utf-8")
        (self.old / "data" / "chats" / "c1.json").write_text('{"id": "c1"}')
        (self.old / "data" / "users.json").write_text('{"users": []}')
        (self.old / ".env").write_text("AI_TOKEN=x\n")
        self.home = self.d / "home"
        self.patch = mock.patch.multiple(aictl, HOME=self.home, CONFIG=self.home / "config.toml",
                                         ENV_FILE=self.home / ".env")
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_copies_settings_and_chats_and_points_at_the_models(self):
        cfg = aictl.cmd_import({}, str(self.old))
        self.assertEqual(Path(cfg["engine"]["models_dir"]), self.old / "models")  # used where they are
        self.assertEqual(Path(cfg["engine"]["server_binary"]), self.old / "engine/b1/llama-server.exe")
        self.assertEqual((self.home / "data" / "chats" / "c1.json").read_text(), '{"id": "c1"}')
        self.assertTrue((self.home / ".env").exists())
        self.assertTrue((self.old / "data" / "chats" / "c1.json").exists())  # copied, not moved
        self.assertIn("port = 8080", (self.home / "config.toml").read_text())

    def test_a_second_import_keeps_what_is_already_here(self):
        aictl.cmd_import({}, str(self.old))
        (self.home / "data" / "chats" / "c1.json").write_text('{"id": "c1", "newer": true}')
        aictl.cmd_import({}, str(self.old))
        self.assertIn("newer", (self.home / "data" / "chats" / "c1.json").read_text())
        self.assertTrue(list(self.home.glob("config.toml.before-import-*")))  # the settings it replaced are kept
        with open(self.home / "config.toml", "rb") as f:
            self.assertTrue(Path(tomllib.load(f)["engine"]["models_dir"]).is_absolute())

    def test_refuses_a_folder_that_isnt_a_setup(self):
        with self.assertRaises(aictl.AiError):
            aictl.cmd_import({}, str(self.d))


if __name__ == "__main__":
    unittest.main()
