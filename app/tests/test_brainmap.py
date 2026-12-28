"""The network view's connections (brainmap.py)."""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import brainmap as B  # noqa: E402


def call(name, path=None, status="ok"):
    return {"name": name, "arguments": json.dumps({"path": path} if path else {}), "status": status}


def chat(i, said, calls=(), model="m1", recall=(), **more):
    return {"id": f"c{i:016x}", "title": f"Chat {i}", "created": 1000 * i, "updated": 1000 * i + 5, "messages": [
        {"role": "user", "content": said},
        {"role": "assistant", "content": "ok", "model": model, "recall": [{"kind": "chat", "source": r} for r in recall], "rounds": [{"calls": list(calls)}]}], **more}


class Network(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def put(self, *chats):
        for c in chats:
            (self.dir / f"{c['id']}.json").write_text(json.dumps(c), encoding="utf-8")

    def links(self, g):
        return {tuple(sorted((g["nodes"][a]["id"], g["nodes"][b]["id"]))) for a, b, _ in g["links"]}

    def test_what_chats_share(self):
        self.put(chat(1, "Fix the rock collision", [call("read_file", "C:\\Work\\game\\world.js"), call("working_notes")]),
                 chat(2, "More about collision please", [call("edit_file", "c:/work/game/World.js"), call("read_file", "C:/x/secret.txt", "denied")], recall=["c0000000000000001", "gone"]),
                 chat(3, "Dinner ideas"), chat(4, "Holiday plans"), chat(5, "Tax return"), chat(6, "Birthday song"))
        g = B.network(self.dir, ["C:\\Work\\game"])
        ids = {n["id"] for n in g["nodes"]}
        links = self.links(g)
        self.assertIn("topic:collision", ids)
        self.assertNotIn("topic:dinner", ids)      # in one chat only
        self.assertNotIn("tool:working_notes", ids)
        self.assertFalse([i for i in ids if "secret" in i])   # it was refused, so the chat never saw it
        self.assertEqual(len([i for i in ids if i.startswith("file:")]), 1)   # one file, however it was written
        self.assertIn("project:c:/work/game", ids)
        self.assertIn(("chat:c0000000000000001", "chat:c0000000000000002"), links)
        self.assertEqual(g["chats"], 6)
        for a, b, w in g["links"]:
            self.assertTrue(0 <= a < len(g["nodes"]) and 0 <= b < len(g["nodes"]) and a != b and w > 0)

    def test_steps_of_a_chain_count(self):
        c = chat(1, "Build it")
        c["messages"][1]["steps"] = [{"model": "m2", "rounds": [{"calls": [call("web_search")]}]}]
        self.put(c)
        self.assertTrue({"ai:m1", "ai:m2", "tool:web_search"} <= {n["id"] for n in B.network(self.dir)["nodes"]})

    def test_odd_files_are_left_out(self):
        self.put(chat(1, "hello there"))
        for i, bad in enumerate(("{", "[]", "null", '{"id": "x", "messages": [1, null, {"role": "assistant", "rounds": [null, {"calls": null}]}]}', '{"messages": 5}')):
            (self.dir / f"bad{i}.json").write_text(bad, encoding="utf-8")
        self.assertEqual([n["n"] for n in B.network(self.dir)["nodes"] if n["k"] == "chat"], ["Chat 1"])

    def test_a_changed_chat_is_read_again_and_a_deleted_one_goes(self):
        self.put(chat(1, "one"), chat(2, "two"))
        B.network(self.dir)
        c = chat(1, "one", model="new")
        p = self.dir / f"{c['id']}.json"
        p.write_text(json.dumps(c), encoding="utf-8")
        import os
        os.utime(p, (time.time() + 5, time.time() + 5))
        (self.dir / f"c{2:016x}.json").unlink()
        g = B.network(self.dir)
        self.assertIn("ai:new", {n["id"] for n in g["nodes"]})
        self.assertEqual(g["chats"], 1)
        self.assertFalse([k for k in B._seen if k.endswith(f"c{2:016x}.json") and str(self.dir) in k])

    def test_it_stays_quick_and_small(self):
        self.put(*(chat(i, " ".join(f"word{(i * k) % 97}x" for k in range(40)), [call("read_file", f"C:/p{i % 9}/f{i % 300}.js")]) for i in range(1, 600)))
        t = time.time()
        g = B.network(self.dir)
        self.assertLess(time.time() - t, 15)
        self.assertLessEqual(len([n for n in g["nodes"] if n["k"] == "chat"]), B.MAX_CHATS)
        self.assertLess(len(g["nodes"]), 1200)


if __name__ == "__main__":
    unittest.main()
