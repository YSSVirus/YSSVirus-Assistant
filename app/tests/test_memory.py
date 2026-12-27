"""Long-term memory: the index (memory.py), forgetting one item / a batch / everything, and the gateway's
memory API and tools. Runs without a model: the store directly, and the gateway in this process."""
from __future__ import annotations

import io
import json
import shutil
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from common import Env, aictl  # noqa: F401  (sets up sys.path)

import memory
import tools

LAN = {"Host": "192.168.1.50:8080"}
NOW_MS = time.time() * 1000


def chat(cid, *pairs, title="A chat", created=NOW_MS):
    msgs = []
    for i, (q, a) in enumerate(pairs):
        msgs += [{"id": f"u{i}", "role": "user", "content": q, "created": created},
                 {"id": f"a{i}", "role": "assistant", "content": a, "reasoning": "secret thinking"}]
    return {"id": cid, "title": title, "created": created, "updated": created, "messages": msgs}


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.m = memory.Memory(self.tmp / "memory")
        self.m.index_chat("ann", chat("chat-docker-1", ("why won't the docker sandbox start", "Docker Desktop was stopped."),
                                      ("make a network scanner in python", "Here is a scanner using sockets."), title="Sandbox"))
        self.m.index_chat("ann", chat("chat-garden-1", ("when should I plant tomatoes", "After the last frost."), title="Garden"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_chats_are_indexed_per_question_without_thinking(self):
        s = self.m.stats("ann")
        self.assertEqual(s["by_kind"]["chat"], 3)
        self.assertEqual(self.m.search("ann", {"query": "secret thinking"})["total"], 0)
        hit = self.m.search("ann", {"query": "docker"})["items"][0]
        self.assertEqual((hit["kind"], hit["source"], hit["title"]), ("chat", "chat-docker-1", "Sandbox"))
        self.assertIn("\x02", hit["snippet"])  # the hit is marked for highlighting
        self.assertNotIn("\x02", memory.plain(hit["snippet"]))
        # saving the same chat again changes nothing; an edited answer replaces only that item
        self.assertEqual(self.m.index_chat("ann", chat("chat-garden-1", ("when should I plant tomatoes", "After the last frost."), title="Garden")), 0)
        self.assertEqual(self.m.index_chat("ann", chat("chat-garden-1", ("when should I plant tomatoes", "In May."), title="Garden")), 1)
        self.assertEqual(self.m.stats("ann")["items"], 3)

    def test_search_text_is_never_query_syntax(self):
        for q in ['"', 'docker"', "sand*", "NEAR(docker sandbox)", "docker OR garden", "a -b", "^x", "(((", "x:y", "' ; DROP TABLE items; --"]:
            res = self.m.search("ann", {"query": q})  # no exception, whatever is typed
            self.assertIsInstance(res["total"], int, q)
        self.assertEqual(self.m.search("ann", {"query": "docker OR garden"})["total"], 0)  # OR is just a word here
        self.assertEqual(self.m.forget("ann", f={"query": "((("}, dry_run=True)["count"], 0)

    def test_people_are_kept_apart(self):
        self.assertEqual(self.m.search("bob", {"query": "docker"})["total"], 0)
        self.assertEqual(self.m.recall("bob", "the docker sandbox"), [])
        self.assertNotEqual(self.m.path("ann"), self.m.path("bob"))
        self.assertEqual(memory.safe_name("../../etc/x"), ".._.._etc_x")
        self.assertEqual(self.m.path("../../etc/x").parent, self.m.root)

    def test_forget_single_batch_everything_with_dry_run(self):
        one = self.m.search("ann", {"query": "scanner"})["items"][0]["id"]
        self.assertEqual(self.m.forget("ann", ids=[one], dry_run=True), {"count": 1, "chats": ["chat-docker-1"], "kinds": {"chat": 1}})
        self.assertEqual(self.m.stats("ann")["items"], 3)  # dry run changed nothing
        self.assertEqual(self.m.forget("ann", ids=[one])["count"], 1)
        self.assertEqual(self.m.search("ann", {"query": "scanner"})["total"], 0)
        # the same chat saved again: the forgotten question doesn't come back, the rest is still there
        self.m.index_chat("ann", chat("chat-docker-1", ("why won't the docker sandbox start", "Docker Desktop was stopped."),
                                      ("make a network scanner in python", "Here is a scanner using sockets."), title="Sandbox"))
        self.assertEqual(self.m.search("ann", {"query": "scanner"})["total"], 0)
        self.assertEqual(self.m.search("ann", {"query": "docker"})["total"], 1)
        # a batch by filter
        self.assertEqual(self.m.forget("ann", f={"kind": "chat", "query": "tomatoes"})["count"], 1)
        # an empty filter never means everything
        self.assertEqual(self.m.forget("ann", f={})["count"], 0)
        self.assertEqual(self.m.stats("ann")["items"], 1)
        # everything, and nothing from before comes back on the next save
        self.assertEqual(self.m.forget("ann", everything=True)["count"], 1)
        self.m.index_chat("ann", chat("chat-garden-1", ("when should I plant tomatoes", "After the last frost."), title="Garden"))
        self.assertEqual(self.m.stats("ann")["items"], 0)
        # ...but something new is learned
        self.m.index_chat("ann", chat("chat-new-0001", ("how big is the moon", "About 3,474 km across."), created=time.time() * 1000 + 5000))
        self.assertEqual(self.m.stats("ann")["items"], 1)
        # and unforget lets the old things be learned again
        self.assertGreater(self.m.unforget("ann"), 0)
        self.m.index_chat("ann", chat("chat-garden-1", ("when should I plant tomatoes", "After the last frost."), title="Garden"))
        self.assertEqual(self.m.stats("ann")["items"], 2)

    def test_forgotten_survives_a_rebuild(self):
        self.m.forget("ann", f={"query": "tomatoes"})
        self.m.forget_chat("ann", "chat-docker-1")
        self.m.clear_index("ann")
        for c in (chat("chat-docker-1", ("why won't the docker sandbox start", "x")), chat("chat-garden-1", ("when should I plant tomatoes", "y"))):
            self.m.index_chat("ann", c)
        self.assertEqual(self.m.stats("ann")["items"], 0)

    def test_recall_is_tiny_and_only_for_strong_matches(self):
        for i in range(30):
            self.m.index_chat("ann", chat(f"chat-pad-{i:04d}", (f"docker sandbox question {i} " + "lorem ipsum " * 80, "answer " * 200)))
        got = self.m.recall("ann", "my docker sandbox won't start again")
        self.assertLessEqual(len(got), 2)
        self.assertTrue(got)
        self.assertTrue(all(len(g["text"]) <= 161 for g in got), [len(g["text"]) for g in got])  # 160 + the …
        self.assertEqual(self.m.recall("ann", "what is the capital of peru docker"), [])  # one weak word isn't enough
        self.assertEqual(self.m.recall("ann", "hi there, thanks!"), [])  # nothing but small words
        self.assertEqual(self.m.recall("ann", "docker sandbox start", exclude_chat="chat-docker-1")[0]["source"] != "chat-docker-1", True)
        self.m.put("ann", recall=False)
        self.assertEqual(self.m.recall("ann", "my docker sandbox won't start again"), [])
        self.assertEqual(memory.Memory(self.tmp / "memory", {"recall_snippets": 0}).recall("ann", "docker sandbox"), [])

    def test_files_and_activity(self):
        share = self.tmp / "share"
        (share / "sub").mkdir(parents=True)
        (share / "notes.md").write_text("Router: reset the TP-Link by holding the button.\n" * 5, encoding="utf-8")
        (share / "sub" / "big.txt").write_text("x" * (3 * 2**20))  # over max_file_mb
        (share / "blob.txt").write_bytes(b"\x00\x01binary")
        (share / "photo.jpg").write_bytes(b"\xff\xd8")
        r = self.m.scan_files("ann", [str(share)])
        self.assertEqual((r["indexed"], r["files"]), (1, 2))  # notes.md; blob.txt is tracked but adds nothing
        self.assertEqual(self.m.search("ann", {"query": "tp-link", "kind": "file"})["total"], 1)
        self.assertEqual(self.m.scan_files("ann", [str(share)])["indexed"], 0)  # unchanged files aren't read again
        # forgetting a file forgets it whole, also after it's edited
        self.m.forget("ann", f={"query": "tp-link"})
        (share / "notes.md").write_text("Router: TP-Link admin page is 192.168.0.1\n", encoding="utf-8")
        self.m.scan_files("ann", [str(share)])
        self.assertEqual(self.m.search("ann", {"query": "tp-link"})["total"], 0)
        # a file that's no longer shared drops out
        self.m.unforget("ann")
        self.m.scan_files("ann", [str(share)])
        self.assertEqual(self.m.search("ann", {"query": "tp-link"})["total"], 1)
        self.assertEqual(self.m.scan_files("ann", [])["removed"], 2)
        self.assertEqual(self.m.search("ann", {"query": "tp-link"})["total"], 0)
        # activity: one item per day
        t = time.time()
        n = self.m.index_activity("ann", [{"t": t, "kind": "tool", "tool": "web_search", "args": {"query": "gpu prices"}, "ok": True},
                                          {"t": t + 1, "kind": "model", "action": "load", "details": {"profile": "max"}, "ok": True}])
        self.assertEqual(n, 1)
        hit = self.m.search("ann", {"query": "gpu prices", "kind": "activity"})["items"]
        self.assertEqual(len(hit), 1)
        self.assertTrue(hit[0]["title"].startswith("Activity on "))

    def test_older_than_filter(self):
        old = (time.time() - 40 * 86400) * 1000
        self.m.index_chat("ann", chat("chat-old-0001", ("an old question about printers", "old answer"), created=old))
        self.assertEqual(self.m.search("ann", {"older_days": 30})["total"], 1)
        self.assertEqual(self.m.forget("ann", f={"older_days": 30})["count"], 1)
        self.assertEqual(self.m.stats("ann")["items"], 3)

    def test_trash_chats_moves_and_keeps(self):
        base, dest = self.tmp / "chats", self.tmp / "trash"
        base.mkdir()
        (base / "chat-aaaa-1111.json").write_text("{}")
        (base / "chat-bbbb-2222.json").write_text("{}")
        moved = memory.trash_chats(base, dest, ["chat-aaaa-1111", "../../evil", "chat-none-0000"])
        self.assertEqual([p.name for p in moved], ["chat-aaaa-1111.json"])
        self.assertTrue((dest / "chat-aaaa-1111.json").exists())
        self.assertTrue((base / "chat-bbbb-2222.json").exists())


class OfflineShell(unittest.TestCase):
    def test_every_script_is_in_the_offline_cache(self):
        """A script missing from sw.js breaks the app offline (its import fails), e.g. a new memory.js."""
        web = Path(__file__).resolve().parents[1] / "web"
        sw = (web / "sw.js").read_text(encoding="utf-8")
        missing = [p.name for p in (web / "js").glob("*.js") if f'"js/{p.name}"' not in sw]
        self.assertEqual(missing, [])


class MemoryApi(Env):
    """The gateway: each person's own memory, forgetting with "also delete the chats", the memory tools."""
    auth = '"accounts"'

    def setUp(self):
        super().setUp()
        self.url = self.inproc_gateway()
        self.gw.mem_settle = 0
        threading.Thread(target=self.gw.memory_worker, daemon=True).start()
        self.req(self.url + "/api/account", {"action": "setup", "username": "owner1", "password": "owner-password"})

    def tearDown(self):
        self.gw.exiting = True
        super().tearDown()

    def login(self, name, pw):
        st, hdrs, _ = self.req(self.url + "/api/login", {"username": name, "password": pw}, headers=LAN)
        self.assertEqual(st, 200)
        return {**LAN, "Cookie": hdrs["Set-Cookie"].split(";")[0]}

    def put_chat(self, c, headers=None):
        self.assertEqual(self.req(self.url + f"/api/chats/{c['id']}", c, method="PUT", headers=headers)[0], 200)

    def wait_items(self, n, headers=None, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            info = self.req(self.url + "/api/memory", headers=headers)[2]
            if info.get("items") == n:
                return info
            time.sleep(0.1)
        self.fail(f"memory never reached {n} items: {info}")

    def test_saved_chats_are_learned_and_deleted_chats_forgotten(self):
        self.put_chat(chat("chat-docker-1", ("why won't the docker sandbox start", "It was stopped."), title="Sandbox"))
        self.put_chat(chat("chat-garden-1", ("when should I plant tomatoes", "After the frost."), title="Garden"))
        self.wait_items(2)
        res = self.req(self.url + "/api/memory/search", {"filter": {"query": "docker"}})[2]
        self.assertEqual(res["total"], 1)
        rec = self.req(self.url + "/api/memory/recall", {"text": "the docker sandbox broke", "chat": "chat-other-1"})[2]["items"]
        self.assertEqual(rec[0]["source"], "chat-docker-1")
        self.assertEqual(self.req(self.url + "/api/memory/recall", {"text": "the docker sandbox broke", "chat": "chat-docker-1"})[2]["items"], [])
        self.assertEqual(self.req(self.url + "/api/chats/chat-garden-1", method="DELETE")[0], 200)
        self.wait_items(1)

    def test_forget_with_and_without_deleting_chats(self):
        self.put_chat(chat("chat-docker-1", ("why won't the docker sandbox start", "It was stopped."), ("docker logs?", "Use docker logs."), title="Sandbox"))
        self.put_chat(chat("chat-garden-1", ("when should I plant tomatoes", "After the frost."), title="Garden"))
        self.put_chat(chat("chat-moon-001", ("how big is the moon", "3,474 km"), title="Moon"))
        self.wait_items(4)
        # nothing chosen: refused
        self.assertEqual(self.req(self.url + "/api/memory/forget", {})[0], 400)
        # dry run: count, chats, and the box ticked the way it was last time (first time: not ticked)
        pre = self.req(self.url + "/api/memory/forget", {"filter": {"query": "docker"}, "dry_run": True})[2]
        self.assertEqual((pre["count"], pre["chats"], pre["delete_chats"]), (2, ["chat-docker-1"], False))
        # forget, keeping the chat
        res = self.req(self.url + "/api/memory/forget", {"filter": {"query": "docker"}})[2]
        self.assertEqual((res["count"], res["chats_deleted"]), (2, 0))
        self.assertEqual(self.req(self.url + "/api/chats/chat-docker-1")[0], 200)
        # forget one item and delete its chat: it goes to the chat trash, restorable
        item = self.req(self.url + "/api/memory/search", {"filter": {"query": "tomatoes"}})[2]["items"][0]
        res = self.req(self.url + "/api/memory/forget", {"ids": [item["id"]], "delete_chats": True})[2]
        self.assertEqual((res["count"], res["chats_deleted"]), (1, 1))
        self.assertEqual(self.req(self.url + "/api/chats/chat-garden-1")[0], 404)
        self.assertEqual(len(list((self.gw.data_dir / "chat-trash").rglob("chat-garden-1.json"))), 1)
        # the choice is remembered for the next time
        pre = self.req(self.url + "/api/memory/forget", {"all": True, "dry_run": True})[2]
        self.assertEqual((pre["count"], pre["delete_chats"]), (1, True))
        # everything
        res = self.req(self.url + "/api/memory/forget", {"all": True, "delete_chats": False})[2]
        self.assertEqual((res["count"], res["stats"]["items"]), (1, 0))
        self.assertEqual(self.req(self.url + "/api/chats/chat-moon-001")[0], 200)
        acts = self.req(self.url + "/api/logs/activity?kind=memory")[2]["entries"]
        self.assertEqual([a["action"] for a in acts], ["forget all", "forget", "forget"])
        self.assertNotIn("tomatoes", json.dumps(acts[1]))  # by id: no content in the log

    def test_each_person_sees_only_their_own(self):
        self.req(self.url + "/api/users", {"action": "add", "username": "kid", "password": "kid-password", "role": "user"})
        kid = self.login("kid", "kid-password")
        self.put_chat(chat("chat-owner-01", ("the owner's docker question", "answer")))
        self.put_chat(chat("chat-kid-0001", ("the kid's docker homework", "answer")), headers=kid)
        self.wait_items(1)
        self.wait_items(1, headers=kid)
        self.assertEqual(self.req(self.url + "/api/memory/search", {"filter": {"query": "homework"}})[2]["total"], 0)
        self.assertEqual(self.req(self.url + "/api/memory/search", {"filter": {"query": "homework"}}, headers=kid)[2]["total"], 1)
        self.req(self.url + "/api/memory/forget", {"all": True}, headers=kid)
        self.assertEqual(self.req(self.url + "/api/memory")[2]["items"], 1)  # the owner's is untouched
        self.assertEqual(self.req(self.url + "/api/memory", headers=LAN)[0], 401)  # signed out: nothing

    def test_memory_tools_work_without_system_tools_and_forget_needs_allow(self):
        self.put_chat(chat("chat-docker-1", ("why won't the docker sandbox start", "It was stopped."), title="Sandbox"))
        self.wait_items(1)
        h = self.login("owner1", "owner-password")  # on a phone: no system tools for this account
        info = self.req(self.url + "/api/tools", headers=h)[2]
        self.assertFalse(info["allowed"])
        self.assertEqual([t["function"]["name"] for t in info["memory_tools"]], ["search_memory", "forget_memory"])
        res = self.req(self.url + "/api/tools/run", {"name": "search_memory", "args": {"query": "docker"}}, headers=h)[2]
        self.assertTrue(res["ok"], res)
        self.assertIn('chat "Sandbox"', res["output"])
        self.assertNotIn("\x02", res["output"])
        item = int(res["output"].split("#")[1].split(" ")[0])
        code, _, res = self.req(self.url + "/api/tools/run", {"name": "forget_memory", "args": {"ids": [item]}}, headers=h)
        self.assertEqual((code, res["error"]["code"]), (403, "needs_approval"))
        chk = self.req(self.url + "/api/tools/check", {"name": "forget_memory", "args": {"ids": [item]}}, headers=h)[2]
        self.assertTrue(chk["risky"])
        res = self.req(self.url + "/api/tools/run", {"name": "forget_memory", "args": {"ids": [item]}, "approved": True}, headers=h)[2]
        self.assertIn("Forgot 1", res["output"])
        self.assertEqual(self.req(self.url + "/api/chats/chat-docker-1")[0], 200)  # the AI never deletes chats
        self.assertEqual(tools.run("search_memory", {"query": "x"}, data_dir=self.gw.data_dir)["ok"], False)

    def test_settings_and_rebuild(self):
        self.put_chat(chat("chat-docker-1", ("why won't the docker sandbox start", "It was stopped.")))
        self.wait_items(1)
        info = self.req(self.url + "/api/memory/settings", {"recall": False, "sources": ["chat", "nonsense"]})[2]
        self.assertEqual((info["recall"], info["sources"]), (False, ["chat"]))
        self.assertEqual(self.req(self.url + "/api/memory/recall", {"text": "docker sandbox start"})[2]["items"], [])
        self.req(self.url + "/api/memory/settings", {"on": False})
        self.put_chat(chat("chat-garden-1", ("when should I plant tomatoes", "After the frost.")))
        time.sleep(0.5)
        self.assertEqual(self.req(self.url + "/api/memory")[2]["items"], 1)  # off: nothing new learned
        self.req(self.url + "/api/memory/settings", {"on": True})
        self.assertEqual(self.req(self.url + "/api/memory/rebuild", {})[0], 202)
        self.wait_items(2)

    def test_memory_switched_off_for_the_pc(self):
        self.gw.memory = None
        tools.MEMORY_ON = False
        self.assertEqual(self.req(self.url + "/api/memory")[2], {"on_here": False})
        self.assertEqual(self.req(self.url + "/api/memory/search", {"filter": {"query": "x"}})[0], 404)
        self.assertEqual(self.req(self.url + "/api/tools")[2]["memory_tools"], [])
        self.assertNotIn("search_memory", [t["function"]["name"] for t in tools.definitions()])


class CommandLine(Env):
    """ai memory status / search / forget / clear / rebuild."""

    def ai(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = aictl.main(["memory", *args])
        return code, buf.getvalue()

    def test_cli(self):
        data = Path(self.cfg["server"]["data_dir"])
        if not data.is_absolute():
            data = self.tmp / "data"
        (data / "chats").mkdir(parents=True, exist_ok=True)
        for c in (chat("chat-docker-1", ("why won't the docker sandbox start", "stopped")), chat("chat-garden-1", ("tomatoes when", "May"))):
            (data / "chats" / f"{c['id']}.json").write_text(json.dumps(c), encoding="utf-8")
        with unittest.mock.patch.object(aictl, "load_config", lambda *a, **k: self.cfg):
            self.assertIn("2 chat(s)", self.ai("rebuild")[1])
            out = self.ai("search", "docker")[1]
            self.assertIn("1 match", out)
            item = out.split("#")[1].split()[0]
            self.assertIn("This forgets 1 item", self.ai("forget", item, "--yes")[1])
            self.assertIn("0 match", self.ai("search", "docker")[1])
            out = self.ai("clear", "--yes", "--delete-chats")[1]
            self.assertIn("Forgot 1 item(s) and moved 1 chat(s)", out)
            self.assertFalse((data / "chats" / "chat-garden-1.json").exists())
            self.assertTrue(list((data / "chat-trash").rglob("chat-garden-1.json")))
            self.assertIn("0 items", self.ai("status")[1])
            self.assertEqual(self.ai("forget")[0], 1)  # nothing said: refused


if __name__ == "__main__":
    unittest.main()
