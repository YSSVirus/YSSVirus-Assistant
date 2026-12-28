"""v83: the template library, and the base templates the profiles use."""
import json
import re
import tempfile
import tomllib
import unittest
from pathlib import Path

from common import Env, PROJECT, aictl

import config_edit
import promptlib
import prompts_ready


class Ready(unittest.TestCase):
    def test_every_one_is_complete(self):
        ts = promptlib.ready()
        self.assertEqual(len({t["id"] for t in ts}), len(ts))
        self.assertEqual(len({t["title"] for t in ts}), len(ts))
        for t in ts:
            with self.subTest(t["id"]):
                self.assertTrue(t["what"] and t["cat"] and len(t["title"]) <= promptlib.MAX_TITLE and len(t["what"]) <= promptlib.MAX_WHAT)
                self.assertEqual(t["text"], t["text"].strip())
                blanks = re.findall(r"\{\{([^{}]*)\}\}", t["text"])
                self.assertEqual("".join(re.findall(r"[{}]", re.sub(r"\{\{[^{}]*\}\}", "", t["text"]))), "", "a brace left over")
                if t["kind"] == "role":
                    self.assertFalse(blanks)
                    self.assertLess(len(t["text"]), 2500, "read at the start of every chat")
                elif t["id"] != "save-template":
                    self.assertTrue(blanks)
        self.assertGreater(sum(t["kind"] == "task" for t in ts), 60)

    def test_what_profiles_use(self):
        for name in promptlib.BASE_IDS:
            self.assertEqual(promptlib.resolve(f"@{name}"), promptlib.READY[name]["text"])
            self.assertEqual(promptlib.short(promptlib.READY[name]["text"]), f"@{name}")
        for old, name in prompts_ready.OLD.items():
            self.assertEqual(promptlib.resolve(old), promptlib.READY[name]["text"])
        for own in ("be nice", "", "@nobody", "@fix-error", None, "You are a helpful, concise assistant. And funny."):
            self.assertEqual(promptlib.resolve(own), own)
            self.assertEqual(promptlib.short(own), own)

    def test_the_shipped_settings(self):
        raw = tomllib.loads((PROJECT / "config.toml").read_text(encoding="utf-8"))["profiles"]
        self.assertTrue(all(p["system"][1:] in promptlib.BASE_IDS for p in raw.values()), raw)
        cfg = aictl.load_config(PROJECT / "config.toml")
        self.assertIn("A syntax check is not a test", cfg["profiles"]["code"]["system"])


class Own(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def save(self, **kw):
        return promptlib.change(self.d, "me", {"action": "save", "kind": "task", "title": "Mine", "text": "Do {{What}}", **kw})

    def test_save_change_star_delete(self):
        r = self.save(**{"from": "fix-error"})
        tid = r["id"]
        t = r["templates"][0]
        self.assertEqual((t["id"], t["mine"], t["cat"], t["from"]), (tid, True, "My templates", "fix-error"))
        r = self.save(id=tid, title="Better", text="a\r\nb")
        self.assertEqual([(t["title"], t["text"]) for t in r["templates"] if t.get("mine")], [("Better", "a\nb")])
        for i in (tid, "code"):
            promptlib.change(self.d, "me", {"action": "star", "id": i, "on": True})
        self.assertEqual({t["id"] for t in promptlib.listing(self.d, "me")["templates"] if t["star"]}, {tid, "code"})
        self.assertFalse(any(t["star"] or t.get("mine") for t in promptlib.listing(self.d, "you")["templates"]))
        r = promptlib.change(self.d, "me", {"action": "delete", "id": tid})
        self.assertFalse(any(t.get("mine") for t in r["templates"]))
        kept = json.loads((self.d / "templates" / "me.json").read_text(encoding="utf-8"))["removed"]
        self.assertEqual(kept[0]["title"], "Better")

    def test_refused(self):
        for bad in ({"title": " "}, {"text": ""}, {"kind": "x"}, {"text": "x" * 20001}, {"title": 5}, {"id": "code"}, {"id": 7}, {"title": "\ud800"}):
            with self.subTest(bad), self.assertRaises(promptlib.TemplateError):
                self.save(**bad)
        for bad in ({"action": "delete", "id": "code"}, {"action": "star", "id": "nope", "on": True}, {"action": "?"}):
            with self.subTest(bad), self.assertRaises(promptlib.TemplateError):
                promptlib.change(self.d, "me", bad)

    def test_a_broken_file_is_never_written_over(self):
        f = self.d / "templates" / "me.json"
        f.parent.mkdir()
        f.write_text("{oops", encoding="utf-8")
        r = promptlib.listing(self.d, "me")
        self.assertIn("can't be read", r["error"])
        self.assertGreater(len(r["templates"]), 80)
        with self.assertRaises(promptlib.TemplateError):
            self.save()
        self.assertEqual(f.read_text(encoding="utf-8"), "{oops")


class Over(Env):
    auth = '"off"'

    def test_the_endpoint_and_the_editor(self):
        self.base = self.inproc_gateway()
        code, _, r = self.req(self.base + "/api/templates")
        self.assertEqual(code, 200)
        self.assertEqual(r["base"], ["general", "code", "security", "fast"])
        self.assertEqual(self.req(self.base + "/api/templates", {"action": "save", "kind": "role", "title": "Pirate", "text": "Arr."})[0], 200)
        self.assertEqual(self.req(self.base + "/api/templates", {"action": "delete", "id": "code"})[0], 400)
        text = self.cfg_path.read_text(encoding="utf-8").replace("be nice", "@code")
        self.cfg_path.write_text(text, encoding="utf-8")
        self.assertIn("senior software engineer", self.gw.config_view(True)["profiles"]["chat"]["system"])
        self.assertEqual(self.cfg_path.read_text(encoding="utf-8"), text, "looking changes nothing")
        config_edit.save(self.cfg_path, self.gw.data_dir, "profiles", "chat", {"system": promptlib.READY["code"]["text"], "temperature": 0.3})
        self.assertIn('"@code"', self.cfg_path.read_text(encoding="utf-8"))


class Folders(unittest.TestCase):
    def setUp(self):
        import tempfile
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)

    def do(self, action, **more):
        return promptlib.change(self.dir, "me", {"action": action, **more})

    def test_make_fill_rename_and_delete(self):
        mine = self.do("save", kind="task", title="A", text="x")["id"]
        r = self.do("folder_new", name="  Work   stuff ")
        self.assertEqual(r["folders"], ["Work stuff"])                         # an empty one stays
        self.do("move", id=mine, folder="work STUFF")
        r = self.do("move", id="code", folder="Work stuff")
        at = {t["id"]: t for t in r["templates"]}
        self.assertEqual((at[mine]["folder"], at["code"]["folder"], at["code"]["cat"], at["general"]["folder"]), ("Work stuff", "Work stuff", "Base", ""))
        r = self.do("folder_rename", name="Work stuff", to="work Stuff")          # only other capitals
        r = self.do("folder_rename", name="work stuff", to="Job")
        self.assertEqual(r["folders"], ["Job"])
        self.assertEqual({t["id"] for t in r["templates"] if t["folder"] == "Job"}, {mine, "code"})
        r = self.do("folder_delete", name="Job")
        self.assertEqual(r["folders"], [])
        self.assertIn(mine, {t["id"] for t in r["templates"]})                    # what was in it stays
        self.assertFalse([t for t in r["templates"] if t["folder"]])

    def test_what_is_refused(self):
        self.do("folder_new", name="Work")
        for a, more in (("folder_new", {"name": "WORK"}), ("folder_new", {"name": "My templates"}), ("folder_new", {"name": " "}), ("folder_new", {"name": "x" * 41}), ("folder_new", {"name": 5}),
                        ("folder_rename", {"name": "Nope", "to": "a"}), ("folder_rename", {"name": "Work", "to": ""}), ("folder_delete", {"name": "Nope"}),
                        ("move", {"id": "code", "folder": "Nope"}), ("move", {"id": "nope", "folder": "Work"}), ("move", {"folder": "Work"})):
            with self.assertRaises(promptlib.TemplateError, msg=(a, more)):
                self.do(a, **more)
        self.assertEqual(promptlib.listing(self.dir, "me")["folders"], ["Work"])

    def test_a_file_from_before_and_a_strange_one(self):
        p = self.dir / "templates" / "me.json"
        p.parent.mkdir()
        p.write_text(json.dumps({"own": [{"id": "my-1", "kind": "task", "cat": "My templates", "title": "A", "text": "x"}], "stars": [], "folders": [3, "", "Ok"], "filed": {"code": 7, "gone": "Ok", "general": "Ok"}}), encoding="utf-8")
        r = promptlib.listing(self.dir, "me")
        self.assertEqual(r["folders"], ["Ok"])
        self.assertEqual({t["id"]: t["folder"] for t in r["templates"] if t["folder"]}, {"general": "Ok"})


if __name__ == "__main__":
    unittest.main()
