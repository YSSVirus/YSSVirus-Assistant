"""The activity log and the conversation log (logs.py) and their gateway endpoints.

The engine here is the stand-in fake_llama_server.py (where one is needed at all): it proves the plumbing only.
"""
from __future__ import annotations

import gzip
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from common import Env, aictl  # noqa: F401  (sets up sys.path)

import logs

LAN = {"Host": "192.168.1.50:8080"}
SECRET_PW = "owner-password"


def chat(cid="chat-0001", title="Plans", msgs=()):
    return {"id": cid, "version": 1, "title": title, "updated": 1, "messages": list(msgs)}


class ActivityLogUnit(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.log = logs.ActivityLog(self.d)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_secrets_never_reach_the_file(self):
        self.log.add("access", "password", {"name": "sam", "role": "user"}, "127.0.0.1",
                     details={"username": "sam", "password": "hunter2", "new_password": "x", "code": "123456",
                              "token": "yss_abc", "recovery_codes": ["a"]})
        text = self.log.file.read_text(encoding="utf-8")
        for s in ("hunter2", "123456", "yss_abc", "recovery"):
            self.assertNotIn(s, text)
        self.assertIn('"username": "sam"', text)

    def test_filters_and_rotation_keep_everything(self):
        with mock.patch.object(logs, "ROTATE_BYTES", 400):
            for i in range(30):
                self.log.add("model" if i % 2 else "tool", f"a{i}", {"name": "sam" if i % 3 else "kim"}, "")
        self.assertTrue(list(self.log.dir.glob("activity-*.jsonl.gz")))  # older part gzipped, not deleted
        everyone = self.log.read(None, limit=1000)
        self.assertEqual(len(everyone), 30)
        self.assertEqual(everyone[0]["action"], "a29")  # newest first, across the rotated files
        self.assertTrue(all(e["kind"] == "tool" for e in self.log.read(None, kind="tool", limit=1000)))
        self.assertTrue(all(e["user"] == "kim" for e in self.log.read({"name": "kim", "role": "user"}, limit=1000)))
        self.assertEqual(len(self.log.read({"name": "kim", "role": "admin"}, limit=1000)), 30)

    def test_old_tools_log_still_shows(self):
        (self.d / "tools.log").write_text(json.dumps({"t": 1, "user": "owner", "tool": "list_dir", "ok": True}) + "\n")
        e = self.log.read(None, kind="tool")[0]
        self.assertEqual((e["kind"], e["action"], e["tool"]), ("tool", "list_dir", "list_dir"))


class ChatLogUnit(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.log = logs.ChatLog(self.d)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_each_message_once_with_thinking_and_actions(self):
        msgs = [{"id": "m1", "role": "user", "content": "hi", "attachments": [{"name": "a.png", "kind": "image", "dataUrl": "data:xxx"}]},
                {"id": "m2", "role": "assistant", "content": "", "created": 1}]  # still streaming: skipped
        self.assertEqual(self.log.record(chat(msgs=msgs), "sam"), 1)
        msgs[1].update(content="Done.", reasoning="think hard", think_ms=900, model="qwen4",
                       rounds=[{"content": "Let me look.", "reasoning": "list first",
                                "calls": [{"name": "list_dir", "arguments": '{"path": "C:/x"}', "status": "ok"}]}])
        self.assertEqual(self.log.record(chat(msgs=msgs), "sam"), 1)
        self.assertEqual(self.log.record(chat(msgs=msgs), "sam"), 0)  # saved again unchanged: nothing new
        msgs[1]["content"] = "Done, again."  # regenerated / edited: logged again, marked
        self.assertEqual(self.log.record(chat(msgs=msgs), "sam"), 1)
        es = list(self.log.entries())
        self.assertEqual([(e["m"], e.get("ed")) for e in es], [("m1", None), ("m2", None), ("m2", 1)])
        self.assertEqual(es[0]["at"], ["a.png"])
        self.assertNotIn("data:xxx", json.dumps(es))  # images are named, never stored
        self.assertEqual(es[1]["th"], "list first\n---\nthink hard")
        self.assertEqual(es[1]["x"], "Let me look.\n\nDone.")
        self.assertEqual(es[1]["tl"][0][0], "list_dir")
        self.assertEqual(es[0]["ti"], "Plans")
        f = self.log.files()[0]
        self.assertTrue(f.name.endswith(".jsonl.gz"))
        with gzip.open(f, "rt", encoding="utf-8") as g:  # several gzip members read as one file
            self.assertEqual(len(g.read().splitlines()), 3)
        self.assertEqual(list(self.log.entries(user="kim")), [])

    def test_steps_of_a_chain_and_the_improved_text(self):
        private = "SALARIES OF EVERYONE"
        steps = [{"id": "s1", "name": "Plan", "profile": "max", "kind": "work", "state": "done", "started": 1000, "ms": 2500, "content": "THE PLAN",
                  "reasoning": "think", "notes": ["shortened"],
                  "rounds": [{"content": "", "calls": [{"name": "read_file", "arguments": '{"path": "C:/pay.txt"}', "status": "ok", "output": private}]}]},
                 {"id": "s2", "name": "Code", "profile": "code", "instead": "max", "state": "failed", "started": 4000, "ms": 10, "why": "it wrote nothing", "content": ""},
                 {"id": "s3", "name": "Security", "profile": "security", "state": "skipped", "content": ""}]
        msgs = [{"id": "m1", "role": "user", "content": "fix login pls", "improved": {"text": "Please fix the login.", "assumed": ["web"]},
                 "attachments": [{"name": "pay.txt", "kind": "text", "text": private}]},
                {"id": "m2", "role": "assistant", "content": "", "stopped": True, "steps": steps}]  # stopped: no answer, but steps ran
        self.assertEqual(self.log.record(chat(msgs=msgs), "sam"), 2)
        user, ai = self.log.entries()
        self.assertEqual((user["x"], user["im"]), ("fix login pls", "Please fix the login."))
        self.assertEqual([(s["n"], s["p"], s["s"], s.get("at"), s.get("took")) for s in ai["st"]],
                         [("Plan", "max", "done", 1000, 2500), ("Code", "code", "failed", 4000, 10), ("Security", "security", "skipped", None, None)])
        plan = ai["st"][0]
        self.assertEqual((plan["x"], plan["th"], plan["tl"]), ("THE PLAN", "think", [["read_file", '{"path": "C:/pay.txt"}', "ok"]]))
        self.assertEqual((ai["st"][1]["p2"], ai["st"][1]["why"]), ("max", "it wrote nothing"))
        self.assertNotIn(private, json.dumps([user, ai]))  # what a step read stays out, as in a normal answer
        self.assertEqual(self.log.record(chat(msgs=msgs), "sam"), 0)
        waiting = [{"id": "m3", "role": "assistant", "content": "", "steps": [{"name": "Plan", "profile": "max", "state": "waiting"}]}]
        self.assertEqual(self.log.record(chat(msgs=waiting), "sam"), 0)  # nothing has run yet


class GatewayLogs(Env):
    auth = '"accounts"'

    def setUp(self):
        super().setUp()
        self.url = self.inproc_gateway()
        self.req(self.url + "/api/account", {"action": "setup", "username": "owner1", "password": SECRET_PW})

    def login(self, name, pw, ok=True):
        st, hdrs, _ = self.req(self.url + "/api/login", {"username": name, "password": pw}, headers=LAN)
        self.assertEqual(st == 200, ok)
        return {**LAN, "Cookie": hdrs["Set-Cookie"].split(";")[0]} if ok else None

    def activity(self, kind=None, headers=None):
        return self.req(self.url + "/api/logs/activity" + (f"?kind={kind}" if kind else ""), headers=headers)[2]["entries"]

    def test_sign_ins_access_models_and_adapters_are_logged_without_secrets(self):
        self.login("owner1", "wrong-password", ok=False)
        h = self.login("owner1", SECRET_PW)
        self.req(self.url + "/api/logout", {}, headers=h)
        self.req(self.url + "/api/users", {"action": "add", "username": "kim", "password": "kim-password", "role": "user"})
        self.req(self.url + "/api/server", {"action": "idle", "minutes": 15})
        self.req(self.url + "/api/lora", [{"id": 0, "scale": 0.5}])  # no engine running: refused, still logged
        signin = self.activity("signin")
        self.assertEqual([(e["action"], e["ok"], e["user"]) for e in signin],
                         [("sign out", True, "owner1"), ("sign in", True, "owner1"), ("sign in", False, "owner1")])
        people = self.activity("access")[0]
        self.assertEqual((people["action"], people["details"]["username"]), ("add", "kim"))
        model = self.activity("model")[0]
        self.assertEqual((model["action"], model["details"]["minutes"]), ("idle", 15))
        adapter = self.activity("adapter")[0]
        self.assertEqual((adapter["ok"], adapter["details"]["adapters"][0]["scale"]), (False, 0.5))
        raw = (self.gw.data_dir / "logs" / "activity.jsonl").read_text(encoding="utf-8")
        for s in (SECRET_PW, "wrong-password", "kim-password"):
            self.assertNotIn(s, raw)
        # someone who isn't an admin sees only their own entries
        kim = self.login("kim", "kim-password")
        self.assertTrue(all(e["user"] == "kim" for e in self.activity(headers=kim)))
        self.assertEqual(self.req(self.url + "/api/logs/settings", {"chat_log": False}, headers=kim)[0], 403)

    def test_saved_chats_go_to_the_conversation_log(self):
        msgs = [{"id": "m1", "role": "user", "content": "plan a trip"},
                {"id": "m2", "role": "assistant", "content": "Go north.", "reasoning": "weather is better"}]
        self.assertEqual(self.req(self.url + "/api/chats/chat-0001", chat(msgs=msgs), method="PUT")[0], 200)
        self.req(self.url + "/api/chats/chat-0001", method="DELETE")
        code, hdrs, body = self.req(self.url + "/api/logs/chats", raw=True)
        self.assertEqual(code, 200)
        lines = [json.loads(x) for x in body.decode().splitlines()]
        self.assertEqual([e["x"] for e in lines], ["plan a trip", "Go north."])  # still there after the delete
        self.assertEqual(lines[1]["th"], "weather is better")
        self.assertEqual(self.activity("chats")[0]["action"], "delete")
        info = self.req(self.url + "/api/logs")[2]
        self.assertTrue(info["chat_log"])
        self.assertGreater(info["chat_log_bytes"], 0)
        # switched off: kept in config.toml, nothing more is logged
        self.assertFalse(self.req(self.url + "/api/logs/settings", {"chat_log": False})[2]["chat_log"])
        self.assertIs(aictl.load_config(self.cfg_path)["server"]["chat_log"], False)
        self.req(self.url + "/api/chats/chat-0002", chat("chat-0002", msgs=msgs), method="PUT")
        self.assertEqual(self.req(self.url + "/api/logs/chats")[0], 404)

    def test_command_line(self):
        self.login("owner1", SECRET_PW)
        self.req(self.url + "/api/chats/chat-0001", chat(msgs=[{"id": "m1", "role": "user", "content": "hello log"}]), method="PUT")
        self.assertIn("signin: sign in", self.quiet(aictl.cmd_log, self.cfg))
        self.assertIn("hello log", self.quiet(aictl.cmd_log, self.cfg, None, True))
        with self.assertRaises(aictl.AiError):
            aictl.cmd_log(self.cfg, "nonsense")


if __name__ == "__main__":
    unittest.main()
