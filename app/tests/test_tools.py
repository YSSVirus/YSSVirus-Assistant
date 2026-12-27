"""System tools (tools.py) and their gateway endpoints: permissions, approval, audit log, running on the AI PC.

The engine here is the stand-in fake_llama_server.py: it proves the plumbing, not what a real model does.
"""
from __future__ import annotations

import base64
import json
import re
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from common import Env, aictl, free_port  # noqa: F401  (sets up sys.path)

import tools

LAN = {"Host": "192.168.1.50:8080"}  # what a phone or other PC sends
SHELL_OK = "Write-Output hello-tools" if tools.IS_WIN else "echo hello-tools"


class Tools(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.data = self.d / "data"

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def run_tool(self, name, **args):
        return tools.run(name, args, data_dir=self.data, run_id="t1")

    def test_files_round_trip_with_backups(self):
        f = self.d / "sub" / "note.txt"
        self.assertTrue(self.run_tool("write_file", path=str(f), content="hello\nworld\n")["ok"])
        self.assertEqual(f.read_text(), "hello\nworld\n")
        res = self.run_tool("edit_file", path=str(f), old_text="world", new_text="there")
        self.assertTrue(res["ok"], res)
        self.assertEqual(f.read_text(), "hello\nthere\n")
        backups = list((self.data / "tool-backups").iterdir())
        self.assertEqual([b.read_text() for b in backups], ["hello\nworld\n"])  # the old version is kept
        self.assertIn("hello\nthere", self.run_tool("read_file", path=str(f))["output"])
        self.assertIn("note.txt", self.run_tool("list_dir", path=str(f.parent))["output"])
        self.assertIn(str(f), self.run_tool("search_files", path=str(self.d), text="THERE")["output"])
        self.assertNotIn(str(f), self.run_tool("search_files", path=str(self.d), text="nowhere")["output"])
        # overwriting backs up too
        self.run_tool("write_file", path=str(f), content="new")
        self.assertEqual(len(list((self.data / "tool-backups").iterdir())), 2)

    def test_the_apps_note_is_never_written(self):
        # 2026-12-24: the model copied the note that stands in for long text, and it became the file
        note = ("[15210 characters, 421 lines: done, not repeated here to save room; read_file shows the file. "
                "It ended with a line break. Here are its last 20 lines, word for word:]\n}\n")
        f = self.d / "enemies.js"
        self.assertTrue(self.run_tool("write_file", path=str(f), content="let a = 1;\n")["ok"])
        for name, args in (("write_file", {"content": note}), ("append_file", {"content": "let b;\n" + note}),
                           ("edit_file", {"old_text": "let a = 1;", "new_text": note}),
                           ("edit_file", {"edits": [{"old_text": "let a = 1;", "new_text": note}]})):
            res = self.run_tool(name, path=str(f), **args)
            self.assertFalse(res["ok"], name)
            self.assertIn("nothing changed", res["output"])
            self.assertEqual(f.read_text(), "let a = 1;\n", name)
        self.assertFalse((self.data / "tool-backups").exists() and list((self.data / "tool-backups").iterdir()))
        # code that builds such a note is ordinary text
        code = "s = `[${n} characters, ${k} lines: done, not repeated here to save room; x`;\n"
        self.assertTrue(self.run_tool("write_file", path=str(self.d / "ok.js"), content=code)["ok"])
        # the page looks for the same words, with the same pattern
        js = (Path(tools.__file__).parent / "web" / "js" / "runaway.js").read_text(encoding="utf-8")
        self.assertIn(f"/{tools.NOTE_RE.pattern}/m", js)

    def test_line_counts(self):
        f = self.d / "n.txt"
        for text, n in (("one line", 1), ("one line\n", 1), ("a\nb", 2), ("", 0)):
            self.assertIn(f"({n} lines,", self.run_tool("write_file", path=str(f), content=text)["output"], repr(text))
        self.run_tool("write_file", path=str(f), content="a\n")
        self.assertIn("now has 2 lines", self.run_tool("append_file", path=str(f), content="b")["output"])
        self.assertIn("now has 3 lines", self.run_tool("append_file", path=str(f), content="c\n")["output"])

    def test_write_in_parts_with_append(self):
        f = self.d / "big" / "app.py"
        res = self.run_tool("write_file", path=str(f), content="a", append=True)
        self.assertFalse(res["ok"])  # append needs the first part written already
        self.assertIn("append_file", res["output"])
        self.assertFalse(f.exists())
        self.assertTrue(self.run_tool("write_file", path=str(f), content="line 1\nline 2\n")["ok"])
        res = self.run_tool("write_file", path=str(f), content="line 3\n", append=True)
        self.assertTrue(res["ok"], res)
        self.assertIn("now has 3 lines", res["output"])
        res = self.run_tool("write_file", path=str(f), content="line 4\n", append="yes")  # only a real true appends
        self.assertEqual(f.read_text(), "line 4\n")
        self.run_tool("write_file", path=str(f), content="line 5\n", append=True)
        self.assertEqual(f.read_text(), "line 4\nline 5\n")
        # adding to the end loses nothing, so only the one overwrite made a backup
        self.assertEqual([b.read_text() for b in (self.data / "tool-backups").iterdir()], ["line 1\nline 2\nline 3\n"])
        spec = tools.SPECS["write_file"][1]["function"]
        self.assertEqual(spec["parameters"]["required"], ["path", "content"])

    def test_append_file_tool(self):
        # its own tool, so a small model can't "forget" a flag and wipe the first part
        f = self.d / "parts" / "app.py"
        res = self.run_tool("append_file", path=str(f), content="nope\n")
        self.assertFalse(res["ok"])
        self.assertIn("write_file", res["output"])
        self.assertFalse(f.exists())
        self.assertTrue(self.run_tool("write_file", path=str(f), content="part 1\n")["ok"])
        res = self.run_tool("append_file", path=str(f), content="part 2\n")
        self.assertTrue(res["ok"], res)
        self.run_tool("append_file", path=str(f), content="-\n", repeat=2)
        self.assertEqual(f.read_text(), "part 1\npart 2\n-\n-\n")
        self.assertFalse((self.data / "tool-backups").exists() and any((self.data / "tool-backups").iterdir()))
        self.assertTrue(tools.is_risky("append_file"))
        self.assertEqual(tools.assess("append_file", {"path": str(f), "content": "x"})["risk"], "medium")
        names = [d["function"]["name"] for d in tools.definitions()]
        self.assertIn("append_file", names)
        w = tools.SPECS["write_file"][1]["function"]["description"]
        self.assertIn("append_file", w)
        self.assertIn("replace", tools.SPECS["write_file"][1]["function"]["parameters"]["properties"])

    def test_write_repeat_exact_count(self):
        # a model can't count 17000 x's by typing; repeat writes exactly that many
        f = self.d / "test.log"
        res = self.run_tool("write_file", path=str(f), content="x", repeat=17000)
        self.assertTrue(res["ok"], res)
        self.assertEqual(f.read_text(), "x" * 17000)
        self.run_tool("write_file", path=str(f), content="ab\n", repeat=3, append=True)
        self.assertEqual(f.read_text(), "x" * 17000 + "ab\n" * 3)
        for bad in (0, -2, "lots"):
            res = self.run_tool("write_file", path=str(f), content="x", repeat=bad)
            self.assertFalse(res["ok"], bad)
            self.assertIn("repeat", res["output"])
        res = self.run_tool("write_file", path=str(f), content="xy", repeat=tools.MAX_REPEAT_CHARS)
        self.assertFalse(res["ok"])
        self.assertEqual(len(f.read_text()), 17009)  # refused writes changed nothing
        spec = tools.SPECS["write_file"][1]["function"]
        self.assertEqual(spec["parameters"]["properties"]["repeat"]["type"], "integer")
        self.assertNotIn("repeat", spec["parameters"]["required"])

    def test_errors_come_back_as_output(self):
        f = self.d / "a.txt"
        f.write_text("x x")
        res = self.run_tool("edit_file", path=str(f), old_text="x", new_text="y")
        self.assertFalse(res["ok"])
        self.assertIn("appears 2 times", res["output"])
        self.assertEqual(f.read_text(), "x x")
        (self.d / "b.bin").write_bytes(b"\x00\x01\x02")
        self.assertIn("binary", self.run_tool("read_file", path=str(self.d / "b.bin"))["output"])
        self.assertIn("no such file", self.run_tool("read_file", path=str(self.d / "nope.txt"))["output"])
        self.assertIn("unknown tool", self.run_tool("format_disk")["output"])

    def read_all(self, f, max_lines=None, max_chars=None):
        """Follow the "More:" hints like the model should; returns the text put back together and the calls made."""
        args, parts, calls = {"path": str(f)}, [], 0
        while True:
            if max_lines:
                args["max_lines"] = max_lines
            if max_chars:
                args["max_chars"] = max_chars
            res = self.run_tool("read_file", **args)
            self.assertTrue(res["ok"], res["output"][:300])
            self.assertFalse(res["truncated"], "a read must never come back with its middle cut out")
            head, _, body = res["output"].partition("\n")
            calls += 1
            m = re.search(r"start_line=(\d+)(?:, start_char=(\d+))?", head)
            cont = bool(args.get("start_char"))
            parts.append(("" if cont or not parts else "\n") + body)
            if not m:
                return "".join(parts), calls, head
            args = {"path": str(f), "start_line": int(m.group(1))}
            if m.group(2):
                args["start_char"] = int(m.group(2))

    def test_read_never_loses_text(self):
        # long lines: 400 of them would be far over the output cap, so parts end early, on whole lines
        f = self.d / "wide.csv"
        rows = [f"{i}," + "y" * 300 for i in range(1, 501)]
        f.write_text("\n".join(rows))
        text, calls, _ = self.read_all(f)
        self.assertEqual(text, "\n".join(rows))
        self.assertGreater(calls, 10)
        # asking for 2000 lines at once still stays under the cap
        text, _, _ = self.read_all(f, max_lines=2000)
        self.assertEqual(text, "\n".join(rows))
        # one huge line (minified code) comes in pieces with start_char
        f = self.d / "min.js"
        line = "".join(chr(97 + i % 26) for i in range(50_000))
        f.write_text("before\n" + line + "\nafter\n")
        text, calls, _ = self.read_all(f)
        self.assertEqual(text, "before\n" + line + "\nafter")
        self.assertGreaterEqual(calls, 5)
        out = self.run_tool("read_file", path=str(f), start_line=2)["output"]
        self.assertIn("Line 2 is very long (50,000 characters)", out)
        self.assertIn("start_line=2, start_char=12000", out)
        self.assertIn("only", self.run_tool("read_file", path=str(f), start_line=2, start_char=60_000)["output"])

    def test_code_with_brackets_reads_and_edits_back_exactly(self):
        # what read_file shows must be usable as edit_file's old_text, brackets and all (nothing rewrites them)
        f = self.d / "brackets.py"
        src = "def first(a):\n    x = a[0]\n    return [b[i] for i in range(3)], {'k': [1, [2]]}\n"
        f.write_bytes(src.encode())  # plain newlines
        shown = self.run_tool("read_file", path=str(f))["output"]
        self.assertIn("    x = a[0]", shown)
        self.assertIn("{'k': [1, [2]]}", shown)
        res = self.run_tool("edit_file", path=str(f), old_text="    x = a[0]\n", new_text="    x = a[-1]\n", approved=True)
        self.assertTrue(res["ok"], res["output"])
        self.assertEqual(f.read_bytes().decode(), src.replace("a[0]", "a[-1]"))
        # a Windows (CRLF) file: the model's plain-newline old_text still matches, and the file keeps CRLF throughout
        w = self.d / "crlf.py"
        w.write_bytes(src.replace("\n", "\r\n").encode())
        res = self.run_tool("edit_file", path=str(w), old_text="def first(a):\n    x = a[0]\n",
                            new_text="def first(a):\n    # newest\n    x = a[-1]\n", approved=True)
        self.assertTrue(res["ok"], res["output"])
        out = w.read_bytes().decode()
        self.assertIn("def first(a):\r\n    # newest\r\n    x = a[-1]\r\n", out)
        self.assertNotIn("\n", out.replace("\r\n", ""))  # no bare LF mixed in
        # a plain-newline file is untouched by the CRLF path
        self.assertNotIn(b"\r", f.read_bytes())

    def test_crlf_files_never_get_mixed_line_endings(self):
        f = self.d / "w.txt"
        edit = lambda old, new: self.run_tool("edit_file", path=str(f), old_text=old, new_text=new, approved=True)
        # one-line old_text, several-line new_text
        f.write_bytes(b"foo\r\nbar\r\n")
        self.assertTrue(edit("bar", "baz\nqux")["ok"])
        self.assertEqual(f.read_bytes(), b"foo\r\nbaz\r\nqux\r\n")
        # a bare-\n old_text can't match inside a \r\n (and leave the \r behind)
        f.write_bytes(b"a\r\nb\r\nc\r\n")
        self.assertTrue(edit("\nb", "\nB\nC")["ok"])
        self.assertEqual(f.read_bytes(), b"a\r\nB\r\nC\r\nc\r\n")
        # new_text that already has \r\n isn't doubled
        f.write_bytes(b"x\r\ny\r\n")
        self.assertTrue(edit("y", "y1\r\ny2")["ok"])
        self.assertEqual(f.read_bytes(), b"x\r\ny1\r\ny2\r\n")
        # the real count when the CRLF form matches twice
        f.write_bytes(b"k\r\nv\r\nk\r\nv\r\n")
        res = edit("k\nv", "z")
        self.assertFalse(res["ok"])
        self.assertIn("appears 2 times", res["output"])
        # an old_text ending in a lone \r (or starting with a \n right after one) would split a \r\n: refused, file unchanged
        f.write_bytes(b"foo\r\nbar\r\n")
        for old in ("foo\r", "o\r"):
            res = edit(old, "FOO")
            self.assertFalse(res["ok"], old)
            self.assertIn("middle of a line break", res["output"])
        self.assertFalse(edit("\r", "")["ok"])  # (matches twice, refused before that check)
        self.assertEqual(f.read_bytes(), b"foo\r\nbar\r\n")
        f.write_bytes(b"a\r\nb\nc\nd\n")  # mostly LF with one \r\n: "\nb" matched exactly would start inside it
        res = edit("\nb", "X")
        self.assertFalse(res["ok"])
        self.assertIn("middle of a line break", res["output"])
        self.assertEqual(f.read_bytes(), b"a\r\nb\nc\nd\n")
        f.write_bytes(b"a\r\nb\r\nc\n")  # mostly CRLF: "\nb" is taken as the whole "\r\nb", nothing split
        self.assertTrue(edit("\nb", "X")["ok"])
        self.assertEqual(f.read_bytes(), b"aX\r\nc\n")
        # whole lines with \r\n, and blank-line deletion, still work
        f.write_bytes(b"foo\r\n\r\nbar\r\n")
        self.assertTrue(edit("foo\r\n", "FOO\r\n")["ok"])
        self.assertTrue(edit("\r\n\r\n", "\r\n")["ok"])
        self.assertEqual(f.read_bytes(), b"FOO\r\nbar\r\n")
        # an LF file stays LF
        f.write_bytes(b"one\ntwo\n")
        self.assertTrue(edit("two", "2\n3")["ok"])
        self.assertEqual(f.read_bytes(), b"one\n2\n3\n")
        # append_file to a CRLF file adds CRLF lines
        f.write_bytes(b"h\r\n")
        self.assertTrue(self.run_tool("append_file", path=str(f), content="i\nj\n", approved=True)["ok"])
        self.assertEqual(f.read_bytes(), b"h\r\ni\r\nj\r\n")

    def test_edits_keep_the_files_encoding_and_bom(self):
        f = self.d / "enc.txt"
        edit = lambda old, new: self.run_tool("edit_file", path=str(f), old_text=old, new_text=new, approved=True)
        # UTF-8 with BOM keeps its BOM
        f.write_bytes(b"\xef\xbb\xbfcaf\xc3\xa9\n")
        self.assertTrue(edit("café", "caffè")["ok"])
        self.assertEqual(f.read_bytes(), "﻿caffè\n".encode("utf-8"))
        # UTF-16 LE and BE stay UTF-16 with the same BOM
        for codec, bom in (("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff")):
            f.write_bytes(bom + "Été\r\nfin\r\n".encode(codec))
            self.assertIn("Été", self.run_tool("read_file", path=str(f))["output"])
            self.assertTrue(edit("fin", "fin\nÉ")["ok"], codec)
            self.assertEqual(f.read_bytes(), bom + "Été\r\nfin\r\nÉ\r\n".encode(codec), codec)
            self.assertTrue(self.run_tool("append_file", path=str(f), content="+", approved=True)["ok"])
            self.assertEqual(f.read_bytes(), bom + "Été\r\nfin\r\nÉ\r\n+".encode(codec), codec)
        # write_file over a UTF-16 file keeps UTF-16 + BOM
        self.assertTrue(self.run_tool("write_file", path=str(f), content="neu", approved=True)["ok"])
        self.assertEqual(f.read_bytes(), b"\xfe\xff" + "neu".encode("utf-16-be"))
        # cp1252 bytes aren't UTF-8: edit and append refuse and leave the file exactly as it was
        f.write_bytes(b"\xc9t\xe9\n")
        for res in (edit("t", "T"), self.run_tool("append_file", path=str(f), content="x", approved=True)):
            self.assertFalse(res["ok"])
            self.assertIn("isn't UTF-8", res["output"])
        self.assertEqual(f.read_bytes(), b"\xc9t\xe9\n")
        # empty or non-text old_text is refused
        f.write_bytes(b"abc\n")
        self.assertFalse(edit("", "x")["ok"])
        self.assertFalse(self.run_tool("edit_file", path=str(f), old_text=5, new_text="x", approved=True)["ok"])

    def test_read_part_size_follows_the_room(self):
        # no fixed 12k / 400-line / 20k-output limit: the part is as big as the app says the model has room for
        f = self.d / "long.py"
        rows = [f"value_{i} = {i}  # " + "z" * 60 for i in range(1, 5001)]  # ~400k characters, 5000 lines
        f.write_text("\n".join(rows))
        whole = self.run_tool("read_file", path=str(f), max_chars=1_000_000)
        self.assertTrue(whole["ok"])
        self.assertFalse(whole["truncated"])
        self.assertEqual(whole["output"].split("\n", 1)[1], "\n".join(rows))
        self.assertIn("(5,000 lines)", whole["output"].split("\n", 1)[0])
        # a mid-size room: one part far past the old 12,000/400, ending on a whole line, nothing lost overall
        part = self.run_tool("read_file", path=str(f), max_chars=100_000)
        self.assertFalse(part["truncated"])
        body = part["output"].split("\n", 1)[1]
        self.assertGreater(len(body), 90_000)
        self.assertLessEqual(len(body), 100_000)
        self.assertGreater(body.count("\n"), 1000)
        text, calls, _ = self.read_all(f, max_chars=100_000)
        self.assertEqual(text, "\n".join(rows))
        self.assertLessEqual(calls, 5)
        # the model can still ask for fewer lines; with no size from the app the old default stays
        self.assertIn("showing 1-50", self.run_tool("read_file", path=str(f), max_chars=1_000_000, max_lines=50)["output"])
        plain = self.run_tool("read_file", path=str(f))["output"]
        self.assertLessEqual(len(plain), tools.READ_CHARS + 400)
        self.assertIn("More: start_line=", plain)

    def test_write_file_description_names_no_fixed_part_size(self):
        # the page tells the model how big a part may be for the loaded model (notes.js writePart)
        desc = tools.SPECS["write_file"][1]["function"]["description"]
        self.assertNotIn("150", desc)
        self.assertIn("append_file", desc)

    def test_read_ceiling_for_calls_not_sized_by_the_app(self):
        # a direct POST /api/tools/run or a schedule can't pull megabytes: the gateway passes a ceiling from the model
        self.assertEqual(tools.read_ceiling(16384), 16384 * tools.READ_PER_TOKEN)
        self.assertEqual(tools.read_ceiling(512), tools.READ_CHARS)  # never below the normal part
        for none in (None, 0, -5, "x", float("inf")):
            self.assertEqual(tools.read_ceiling(none), tools.READ_IDLE_MAX)
        f = self.d / "big.txt"
        f.write_text("\n".join("w" * 99 for _ in range(5000)))  # 500k characters
        res = tools.run("read_file", {"path": str(f), "max_chars": 4_000_000}, data_dir=self.data, read_max=30_000)
        self.assertTrue(res["ok"])
        self.assertLessEqual(len(res["output"].split("\n", 1)[1]), 30_000)
        self.assertIn("More: start_line=", res["output"])
        # the app's own smaller size and odd values are left alone; without a ceiling nothing changes
        small = tools.run("read_file", {"path": str(f), "max_chars": 5000}, data_dir=self.data, read_max=30_000)
        self.assertLessEqual(len(small["output"].split("\n", 1)[1]), 5000)
        self.assertTrue(tools.run("read_file", {"path": str(f), "max_chars": "lots"}, data_dir=self.data, read_max=30_000)["ok"])
        whole = tools.run("read_file", {"path": str(f), "max_chars": 4_000_000}, data_dir=self.data)
        self.assertNotIn("More:", whole["output"])

    def test_read_smaller_parts_with_max_chars(self):
        # the app asks for parts that fit a small memory: whole lines, never past max_chars, nothing lost
        f = self.d / "code.py"
        rows = [f"line_{i} = {i} * 2  # " + "c" * 40 for i in range(1, 401)]
        f.write_text("\n".join(rows))
        out = self.run_tool("read_file", path=str(f), max_chars=3000)["output"]
        body = out.split("\n", 1)[1]
        self.assertLessEqual(len(body), 3200)
        self.assertIn("More: start_line=", out)
        text, calls, _ = self.read_all(f, max_chars=3000)
        self.assertEqual(text, "\n".join(rows))
        self.assertGreater(calls, 5)
        # a huge max_chars is only bounded for memory safety: this small file comes back whole, never absurdly small
        big = self.run_tool("read_file", path=str(f), max_chars=10**9)["output"]
        self.assertEqual(big.split("\n", 1)[1], "\n".join(rows))
        self.assertNotIn("More:", big)
        tiny = self.run_tool("read_file", path=str(f), max_chars=1)["output"]
        self.assertIn("line_1 =", tiny)
        # zero means the normal part size; negative or tiny values can't shrink a part below the floor (500)
        self.assertEqual(self.run_tool("read_file", path=str(f), max_chars=0)["output"],
                         self.run_tool("read_file", path=str(f))["output"])
        for bad in (-5, -10**9, 1):
            res = self.run_tool("read_file", path=str(f), max_chars=bad)
            self.assertTrue(res["ok"], res["output"][:200])
            body = res["output"].split("\n", 1)[1]
            self.assertGreater(len(body), 400, bad)
            self.assertLessEqual(len(body), 600, bad)
        # a string is read as a number; junk falls back to the normal part size instead of failing
        self.assertTrue(self.run_tool("read_file", path=str(f), max_chars="3000")["ok"])
        self.assertEqual(self.run_tool("read_file", path=str(f), max_chars="lots")["output"],
                         self.run_tool("read_file", path=str(f))["output"])
        # infinity (JSON 1e999) never escapes as an uncaught OverflowError: max_chars falls back, the others are refused
        inf = float("inf")
        self.assertEqual(self.run_tool("read_file", path=str(f), max_chars=inf)["output"],
                         self.run_tool("read_file", path=str(f))["output"])
        for key in ("start_line", "max_lines", "start_char"):
            res = self.run_tool("read_file", path=str(f), **{key: inf})
            self.assertFalse(res["ok"], key)
            self.assertIn("Error", res["output"], key)

    def test_read_past_old_4mb_limit(self):
        f = self.d / "huge.log"
        with open(f, "w", newline="\n") as h:
            for i in range(1, 120_001):
                h.write(f"entry {i:06d} " + "z" * 40 + "\n")
        self.assertGreater(f.stat().st_size, 4_000_000)
        out = self.run_tool("read_file", path=str(f))["output"]
        self.assertIn("120,000 lines", out.split("\n")[0])  # the real total, not just the first 4 MB
        out = self.run_tool("read_file", path=str(f), start_line=119_999)["output"]
        self.assertIn("entry 119999", out)
        self.assertIn("entry 120000", out)
        self.assertNotIn("More:", out.split("\n")[0])
        with mock.patch.object(tools, "COUNT_MAX_BYTES", 1000):  # very big files: no full count, still readable
            out = self.run_tool("read_file", path=str(f), max_lines=3)["output"]
            self.assertIn("at least 3 lines", out)
            self.assertIn("start_line=4", out)
        self.assertIn("only 120,000 lines", self.run_tool("read_file", path=str(f), start_line=200_000)["output"])

    def test_read_encodings_and_empty(self):
        f = self.d / "u16.txt"
        f.write_text("héllo\nwörld\n", encoding="utf-16")
        self.assertIn("héllo\nwörld", self.run_tool("read_file", path=str(f))["output"])
        f = self.d / "crlf.txt"
        f.write_bytes(b"a\r\nb\r\n")
        out = self.run_tool("read_file", path=str(f))["output"]
        self.assertEqual(out.split("\n", 1)[1], "a\nb")
        self.assertIn("(2 lines)", out)
        (self.d / "empty.txt").write_text("")
        self.assertIn("empty file", self.run_tool("read_file", path=str(self.d / "empty.txt"))["output"])

    def test_long_files_and_output_are_cut(self):
        f = self.d / "long.txt"
        f.write_text("\n".join(f"line {i}" for i in range(1, 1001)))
        out = self.run_tool("read_file", path=str(f))["output"]
        self.assertIn("showing 1-400", out)
        self.assertIn("start_line=401", out)
        self.assertIn("line 401", self.run_tool("read_file", path=str(f), start_line=401, max_lines=5)["output"])
        text, cut = tools.cap("a" * 50_000)
        self.assertTrue(cut)
        self.assertLess(len(text), 21_000)

    def test_delete_goes_to_the_bin_and_refuses_broad_paths(self):
        f = self.d / "gone.txt"
        f.write_text("bye")
        with mock.patch.object(tools, "_recycle", side_effect=lambda p: p.unlink()) as rec:
            self.assertTrue(self.run_tool("delete_path", path=str(f))["ok"] if tools.IS_WIN else True)
        if tools.IS_WIN:
            rec.assert_called_once()
        boom = mock.Mock(side_effect=AssertionError("must not delete"))
        with mock.patch.object(tools, "_recycle", boom), mock.patch.object(tools.shutil, "move", boom):
            for p in (str(Path.home()), Path.home().anchor, str(tools.desktop())):
                res = self.run_tool("delete_path", path=p)
                self.assertFalse(res["ok"])
                self.assertIn("too broad", res["output"])
        boom.assert_not_called()

    def test_shell_output_exit_code_timeout_and_stop(self):
        shell = tools.SHELL
        res = self.run_tool(shell, command=SHELL_OK)
        self.assertEqual((res["ok"], res["exit_code"]), (True, 0))
        self.assertIn("hello-tools", res["output"])
        res = self.run_tool(shell, command="exit 3")
        self.assertEqual((res["ok"], res["exit_code"]), (False, 3))
        sleep = "Start-Sleep 30" if tools.IS_WIN else "sleep 30"
        t0 = time.monotonic()
        res = self.run_tool(shell, command=sleep, timeout_seconds=1)
        self.assertLess(time.monotonic() - t0, 15)
        self.assertIn("stopped after 1 s", res["output"])
        threading.Timer(1.0, lambda: tools.cancel("t1")).start()
        t0 = time.monotonic()
        res = self.run_tool(shell, command=sleep)
        self.assertLess(time.monotonic() - t0, 15)
        self.assertIn("stopped by the person", res["output"])

    @unittest.skipUnless(tools.IS_WIN, "PowerShell")
    def test_powershell_runs_from_a_temp_file_with_remotesigned_and_cleans_up(self):
        seen = []
        real = subprocess.Popen

        def spy(argv, *a, **kw):
            seen.append(list(argv))
            return real(argv, *a, **kw)

        with mock.patch.object(tools.subprocess, "Popen", spy):
            out, code = tools.run_shell("Write-Output 'hé → ok'")
        self.assertEqual((out, code), ("hé → ok", 0))  # the BOM keeps non-ASCII intact in PowerShell 5
        argv = seen[0]
        self.assertNotIn("-EncodedCommand", argv)
        self.assertEqual(argv[argv.index("-ExecutionPolicy") + 1], "RemoteSigned")
        script = Path(argv[argv.index("-File") + 1])
        self.assertFalse(script.parent.exists())  # the temp folder is gone afterwards

    def test_scope_keeps_file_tools_inside_shared_folders(self):
        shared, other = self.d / "shared", self.d / "other"
        (shared / "sub").mkdir(parents=True)
        other.mkdir()
        (other / "secret.txt").write_text("no")
        scope = tools.Scope(folders=[str(shared)])
        run = lambda name, **a: tools.run(name, a, data_dir=self.data, scope=scope)  # noqa: E731
        self.assertTrue(run("write_file", path=str(shared / "sub" / "a.txt"), content="ok")["ok"])
        self.assertTrue(run("list_dir")["ok"])  # no path: starts in the first shared folder
        for name, a in [("read_file", {"path": str(other / "secret.txt")}),
                        ("read_file", {"path": str(shared / ".." / "other" / "secret.txt")}),  # .. can't climb out
                        ("list_dir", {"path": str(self.d)}),
                        ("write_file", {"path": str(other / "b.txt"), "content": "x"}),
                        ("delete_path", {"path": str(other / "secret.txt")})]:
            res = run(name, **a)
            self.assertFalse(res["ok"], (name, a))
            self.assertIn("outside the folders shared", res["output"])
            self.assertTrue(res["outside"])
        self.assertTrue((other / "secret.txt").exists())
        self.assertFalse((other / "b.txt").exists())
        self.assertIn("too broad", run("delete_path", path=str(shared))["output"])  # the shared folder itself stays
        res = run(tools.SHELL, command=SHELL_OK)
        self.assertFalse(res["ok"])
        self.assertIn("whole PC", res["output"])
        self.assertNotIn(tools.SHELL, [d["function"]["name"] for d in tools.definitions(scope)])
        self.assertIn(tools.SHELL, [d["function"]["name"] for d in tools.definitions(tools.EVERYWHERE)])

    @unittest.skipUnless(tools.IS_WIN, "junctions are a Windows thing")
    def test_a_junction_inside_a_shared_folder_cant_lead_out(self):
        shared, other = self.d / "shared", self.d / "other"
        shared.mkdir()
        other.mkdir()
        (other / "secret.txt").write_text("no")
        import subprocess
        subprocess.run(["cmd", "/c", "mklink", "/J", str(shared / "door"), str(other)], check=True, capture_output=True)
        scope = tools.Scope(folders=[str(shared)])
        res = tools.run("read_file", {"path": str(shared / "door" / "secret.txt")}, data_dir=self.data, scope=scope)
        self.assertFalse(res["ok"])
        self.assertIn("outside", res["output"])
        res = tools.run("search_files", {"path": str(shared), "text": "no"}, data_dir=self.data, scope=scope)
        self.assertIn("0 found", res["output"])  # the search doesn't walk through it either

    def test_access_is_saved_per_person(self):
        self.assertEqual(tools.access_for(self.data, "a"), {"mode": "folders", "folders": [], "prompt_mode": "standard",
                                                            "always": [], "chat_rules": []})
        tools.set_access(self.data, "a", add=str(self.d))
        tools.set_access(self.data, "a", add=str(self.d))  # no duplicates
        tools.set_access(self.data, "b", mode="everywhere")
        self.assertEqual(tools.access_for(self.data, "a")["folders"], [str(self.d)])
        self.assertEqual(tools.access_for(self.data, "b")["mode"], "everywhere")
        with self.assertRaises(tools.ToolError):
            tools.set_access(self.data, "a", add=str(self.d / "missing"))
        with self.assertRaises(tools.ToolError):
            tools.set_access(self.data, "a", add=Path(self.d).anchor)  # a whole drive: use "whole PC"
        tools.set_access(self.data, "a", remove=str(self.d))
        self.assertEqual(tools.access_for(self.data, "a")["folders"], [])

    def test_definitions_mark_what_needs_approval(self):
        with mock.patch.object(tools, "MEMORY_ON", True):
            risky = {d["function"]["name"]: d["x_risky"] for d in tools.definitions()}
        self.assertEqual({k for k, v in risky.items() if v is False}, {"project_note", "list_dir", "read_file", "search_files", "system_info",
                                                                       "list_processes", "network_info", "installed_apps", "folder_size",
                                                                       "web_search", "fetch_page", "search_memory", "decompile"})
        self.assertTrue(risky["forget_memory"])  # forgetting asks
        self.assertIsNone(risky["run_sandboxed"])  # depends on the call: network or save_to asks
        self.assertTrue(risky[tools.SHELL])
        self.assertTrue(tools.is_risky("something_new"))  # unknown = treated as risky


def picture(kind: str, w: int, h: int) -> bytes:
    """The start of a picture file of that type and size, as the programs that make them write it."""
    b = lambda n, k: n.to_bytes(k, "big")  # noqa: E731
    s = lambda n, k: n.to_bytes(k, "little", signed=n < 0)  # noqa: E731
    return {
        "png": bytes([0x89]) + b"PNG" + bytes([13, 10, 26, 10]) + b(13, 4) + b"IHDR" + b(w, 4) + b(h, 4) + bytes(9),
        # camera details first (with a small preview that has its own size), then a table, then the real size
        "jpeg": bytes([0xFF, 0xD8, 0xFF, 0xE1]) + b(2 + 5000, 2) + (bytes([0xFF, 0xC0, 0, 17, 8]) + b(1, 2) + b(1, 2)).ljust(5000, b"x")
                + bytes([0xFF, 0xC4]) + b(6, 2) + b"abcd" + bytes([0xFF, 0xC2]) + b(17, 2) + bytes([8]) + b(h, 2) + b(w, 2) + bytes(20),
        "gif": b"GIF89a" + s(w, 2) + s(h, 2) + bytes(20),
        "bmp": b"BM" + bytes(12) + s(40, 4) + s(w, 4) + s(-h, 4) + s(1, 2) + bytes(20),
        "webp": b"RIFF" + bytes(4) + b"WEBPVP8X" + s(10, 4) + bytes(4) + s(w - 1, 3) + s(h - 1, 3) + bytes(20),
    }[kind]


class PictureFiles(unittest.TestCase):
    """read_file on a picture (v76): a chat gets it to look at, everyone else is told it isn't text."""
    setUp, tearDown, run_tool = Tools.setUp, Tools.tearDown, Tools.run_tool

    def look(self, path, scope=tools.EVERYWHERE, **args):
        return tools.run("read_file", {"path": str(path), **args}, data_dir=self.data, scope=scope, pictures=True)

    def save(self, name, raw):
        (self.d / name).write_bytes(raw)
        return self.d / name

    def test_each_type_is_known_by_its_content(self):
        for kind in ("png", "jpeg", "gif", "bmp", "webp"):
            raw = picture(kind, 640, 480)
            self.assertEqual(tools.picture_info(raw), (kind, 640, 480), kind)
            res = self.look(self.save(f"{kind}.txt", raw))  # the name says something else
            self.assertTrue(res["ok"], res)
            self.assertIn("640 x 480", res["output"])
            self.assertEqual(len(res["images"]), 1)
            head, _, data = res["images"][0].partition(",")
            self.assertEqual(head, f"data:image/{kind};base64")
            self.assertEqual(base64.b64decode(data), raw)
            for n in range(len(raw)):  # a file that ends early is never an error of ours
                tools.picture_info(raw[:n])

    def test_text_and_other_files_stay_as_they_were(self):
        f = self.save("a.png", b"only text\nin a file called png\n")
        self.assertIn("only text", self.look(f)["output"])
        self.assertNotIn("images", self.look(f))
        self.assertIn("BMW", self.look(self.save("b.txt", b"BMW and more words that go on for a while\n"))["output"])
        self.assertIn("binary file", self.look(self.save("c.bin", bytes(200)))["output"])
        self.assertIn("no such file", self.look(self.d / "gone.png")["output"].lower())

    def test_only_who_can_show_it_gets_it(self):
        res = self.run_tool("read_file", path=str(self.save("a.png", picture("png", 10, 10))))
        self.assertFalse(res["ok"])
        self.assertNotIn("images", res)

    def test_not_outside_the_shared_folders(self):
        f = self.save("a.png", picture("png", 10, 10))
        (self.d / "in").mkdir()
        scope = tools.Scope(folders=[self.d / "in"])
        res = self.look(f, scope)
        self.assertFalse(res["ok"])
        self.assertIn("outside", res)
        self.assertNotIn("images", res)
        inside = self.d / "in" / "x.txt"
        inside.write_text("x")
        res = self.look(inside, scope, parts=[{"path": str(f)}])
        self.assertFalse(res["ok"])
        self.assertNotIn("images", res)

    def test_too_big_is_said(self):
        res = self.look(self.save("bomb.png", picture("png", 60000, 60000)))
        self.assertFalse(res["ok"])
        self.assertIn("too big", res["output"])
        with mock.patch.object(tools, "PICTURE_MAX", 20):
            self.assertIn("too big", self.look(self.save("b.png", picture("png", 5, 5)))["output"])

    def test_a_part_of_it(self):
        f = self.save("a.png", picture("png", 3840, 2160))
        self.assertIn('name="top left"', self.look(f)["output"])
        self.assertNotIn("area", self.look(f))
        for words, area in (("top left", [0, 0, .5, .5]), ("Bottom-Right", [.5, .5, .5, .5]), ("center", [.25, .25, .5, .5]),
                            ("top", [0, 0, 1, .5]), ("right", [.5, 0, .5, 1]), ("top centre", [.25, 0, .5, .5]), ("left middle", [0, .25, .5, .5])):
            self.assertEqual(self.look(f, name=words)["area"], area, words)
        res = self.look(f, name="the button")
        self.assertNotIn("area", res)
        self.assertIn("name must be", res["output"])

    def test_several_places_and_pictures_dont_mix(self):
        f, t = self.save("a.png", picture("png", 10, 10)), self.save("t.txt", b"one\ntwo\n")
        for path, parts in ((f, [{"name": "top"}, {"name": "left"}]), (t, [{"path": str(f)}, {"start_line": 1}])):
            res = self.look(path, parts=parts)
            self.assertFalse(res["ok"])
            self.assertIn("on its own", res["output"])
        self.assertIn("two", self.look(t, parts=[{"start_line": 2}])["output"])
        # what the real model sent for one part of a picture
        self.assertEqual(self.look(f, parts=[{"path": str(f), "name": "bottom right"}])["area"], [.5, .5, .5, .5])
        self.assertEqual(self.look(f, parts=[{"name": "top"}])["area"], [0, 0, 1, .5])
        self.assertEqual(len(self.look(t, parts=[{"path": str(f)}])["images"]), 1)


class Gateway(Env):
    """Who may run tools, approval enforced by the server, and the audit log."""
    auth = '"accounts"'

    def setUp(self):
        super().setUp()
        self.url = self.inproc_gateway()
        self.req(self.url + "/api/account", {"action": "setup", "username": "owner1", "password": "owner-password"})
        self.home = self.tmp / "home"
        self.home.mkdir()

    def run_tool(self, body, headers=None):
        return self.req(self.url + "/api/tools/run", body, headers=headers)

    def login(self, name, pw):
        st, hdrs, _ = self.req(self.url + "/api/login", {"username": name, "password": pw}, headers=LAN)
        self.assertEqual(st, 200)
        return {**LAN, "Cookie": hdrs["Set-Cookie"].split(";")[0]}

    def test_this_pc_runs_and_logs_and_risky_needs_approval(self):
        info = self.req(self.url + "/api/tools")[2]
        self.assertTrue(info["allowed"], info)
        self.assertEqual(info["access"], {"mode": "folders", "folders": [], "prompt_mode": "standard",
                                          "always": [], "chat_rules": []})  # new people share nothing
        self.assertNotIn(tools.SHELL, [t["function"]["name"] for t in info["tools"]])  # commands need the whole PC
        code, _, res = self.run_tool({"name": "list_dir", "args": {"path": str(self.home)}})
        self.assertEqual(code, 200)
        self.assertFalse(res["ok"])
        self.assertEqual(Path(res["outside"]), self.home)  # the app offers to share this folder
        self.assertEqual(self.req(self.url + "/api/tools/access", {"add": str(self.home)})[0], 200)
        code, _, res = self.run_tool({"name": "list_dir", "args": {"path": str(self.home)}})
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"], res)
        f = self.home / "x.txt"
        code, _, res = self.run_tool({"name": "write_file", "args": {"path": str(f), "content": "hi"}})
        self.assertEqual((code, res["error"]["code"]), (403, "needs_approval"))
        self.assertFalse(f.exists())
        code, _, res = self.run_tool({"name": "write_file", "args": json.dumps({"path": str(f), "content": "hi"}), "approved": True})
        self.assertEqual(code, 200, res)
        self.assertEqual(f.read_text(), "hi")
        log = self.req(self.url + "/api/tools/log")[2]["entries"]
        self.assertEqual([(e["tool"], e["approved"], e["user"]) for e in log],
                         [("write_file", True, "owner1"), ("list_dir", False, "owner1"), ("list_dir", False, "owner1")])
        access = self.req(self.url + "/api/logs/activity?kind=access")[2]["entries"]
        self.assertEqual((access[0]["action"], access[0]["details"]["add"]), ("folders", str(self.home)))
        self.assertNotIn("output", log[0])  # what a tool printed isn't kept in the log

    def test_a_picture_file_goes_to_a_chat_and_never_to_the_log(self):
        self.req(self.url + "/api/tools/access", {"add": str(self.home)})
        f = self.home / "shot.png"
        f.write_bytes(picture("png", 1920, 1080))
        body = {"name": "read_file", "args": {"path": str(f)}}
        res = self.run_tool({**body, "chat_id": "chat-with-a-picture"})[2]
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["images"][0].startswith("data:image/png;base64,"))
        self.assertNotIn("images", self.run_tool(body)[2])
        self.assertNotIn("base64", json.dumps(self.req(self.url + "/api/tools/log")[2]))

    def test_other_devices_need_permission(self):
        h = self.login("owner1", "owner-password")
        info = self.req(self.url + "/api/tools", headers=h)[2]
        self.assertFalse(info["allowed"])
        self.assertEqual(info["tools"], [])
        self.assertIn("on this PC itself", info["reason"])
        self.assertEqual(self.run_tool({"name": "system_info"}, h)[0], 403)
        # an admin allows tools from every device
        self.req(self.url + "/api/users", {"action": "update", "username": "owner1", "tools": "all"})
        self.assertEqual(self.run_tool({"name": "system_info"}, h)[0], 200)
        # a person without the permission: never, also not on this PC's own screen
        self.req(self.url + "/api/users", {"action": "add", "username": "kid", "password": "kid-password", "role": "user"})
        kid = self.login("kid", "kid-password")
        self.assertEqual(self.run_tool({"name": "system_info"}, kid)[2]["error"]["code"], "tools_not_allowed")
        self.assertEqual(self.req(self.url + "/api/tools/log", headers=kid)[2]["entries"], [])  # sees only their own
        self.assertEqual(self.req(self.url + "/api/tools")[0], 200)

    def test_folder_access_is_changed_only_on_this_pc(self):
        self.req(self.url + "/api/users", {"action": "update", "username": "owner1", "tools": "all"})
        h = self.login("owner1", "owner-password")
        code, _, res = self.req(self.url + "/api/tools/access", {"mode": "everywhere"}, headers=h)
        self.assertEqual((code, res["error"]["code"]), (403, "local_only"))  # a phone can't widen it
        self.assertFalse(self.req(self.url + "/api/tools", headers=h)[2]["can_change_access"])
        self.assertEqual(self.req(self.url + "/api/tools/access", {"add": str(self.tmp / "nope")})[0], 400)
        # the whole PC, chosen explicitly on the PC itself: commands become available
        self.assertEqual(self.req(self.url + "/api/tools/access", {"mode": "everywhere"})[2]["access"]["mode"], "everywhere")
        info = self.req(self.url + "/api/tools", headers=h)[2]
        self.assertIn(tools.SHELL, [t["function"]["name"] for t in info["tools"]])
        res = self.run_tool({"name": tools.SHELL, "args": {"command": SHELL_OK}, "approved": True}, h)[2]
        self.assertIn("hello-tools", res["output"])
        # someone else's folders: admins only
        self.req(self.url + "/api/users", {"action": "add", "username": "kid", "password": "kid-password", "role": "user", "tools": "this_pc"})
        self.assertEqual(self.req(self.url + "/api/tools/access", {"user": "kid", "add": str(self.home)})[0], 200)
        self.assertEqual(tools.access_for(self.gw.data_dir, "kid")["folders"], [str(self.home)])

    def test_tools_can_be_switched_off_for_the_pc(self):
        self.gw.tools_on = False
        self.assertFalse(self.req(self.url + "/api/tools")[2]["allowed"])
        self.assertEqual(self.run_tool({"name": "system_info"})[0], 403)

    def test_signed_out_gets_nothing(self):
        self.assertEqual(self.req(self.url + "/api/tools", headers=LAN)[0], 401)
        self.assertEqual(self.run_tool({"name": "system_info"}, LAN)[0], 401)


class OnTheAiPc(Env):
    """This PC uses another PC's AI: "Run actions on: the AI PC" forwards the call, which that PC checks and logs."""
    token = "s3cret-relay-token"

    def setUp(self):
        super().setUp()
        self.remote = self.inproc_gateway({**self.cfg, "server": {**self.cfg["server"], "require_token": True}})
        self.remote_gw = self.gw
        with mock.patch.dict(os.environ, {"AI_TOKEN": ""}):
            cfg = aictl.connect(self.cfg, f"{self.remote}/#token={self.token}", name="Desktop PC", check=False)
        aictl.set_config_value(cfg["_path"], "server", "port", free_port())
        aictl.set_config_value(cfg["_path"], "server", "data_dir", (self.tmp / "this-pc-data").as_posix())
        os.environ["AI_TOKEN"] = ""
        local_cfg = aictl.load_config(cfg["_path"])
        aictl.write_servers(local_cfg, aictl.saved_servers(cfg))  # this PC's own data folder, separate from "the AI PC"
        self.local = self.inproc_gateway(local_cfg)
        self.local_gw = self.gw

    def test_target_picks_the_pc(self):
        info = self.req(self.local + "/api/tools")[2]
        self.assertTrue(info["allowed"])
        self.assertEqual(info["ai_pc"]["name"], "Desktop PC")
        self.assertTrue(info["ai_pc"]["allowed"])
        self.assertEqual(self.req(self.local + "/api/tools/run", {"name": "system_info", "target": "ai_pc"})[0], 200)
        self.assertEqual(self.req(self.local + "/api/tools/run", {"name": "system_info"})[0], 200)
        on_remote = self.remote_gw.tools_history({"role": "admin"})
        here = self.local_gw.tools_history({"role": "admin"})
        self.assertEqual((len(on_remote), len(here)), (1, 1))  # each PC logs what ran on it
        self.assertEqual(len(self.req(self.local + "/api/tools/log?on=ai_pc")[2]["entries"]), 1)
        # the AI PC enforces approval itself
        code, _, res = self.req(self.local + "/api/tools/run", {"name": tools.SHELL, "args": {"command": SHELL_OK}, "target": "ai_pc"})
        self.assertEqual((code, res["error"]["code"]), (403, "needs_approval"))


class CommandLine(Env):
    def test_on_off_and_log(self):
        self.quiet(aictl.cmd_tools, self.cfg, "off")
        self.assertIs(aictl.load_config(self.cfg_path)["server"]["tools"], False)
        self.assertIn("Nothing has run yet", self.quiet(aictl.cmd_tools, self.cfg, "log"))
        self.quiet(aictl.cmd_tools, self.cfg, "on")
        self.assertIs(aictl.load_config(self.cfg_path)["server"]["tools"], True)
        url = self.inproc_gateway(aictl.load_config(self.cfg_path))
        self.assertEqual(self.req(url + "/api/tools/run", {"name": "system_info"})[:3:2], (200, mock.ANY))
        self.assertIn("system_info", self.quiet(aictl.cmd_tools, self.cfg, "log"))

    def test_share_unshare_and_whole_pc(self):
        folder = self.tmp / "work"
        folder.mkdir()
        self.assertIn("none yet", self.quiet(aictl.cmd_tools, self.cfg, "access", user="sam"))
        self.assertIn(str(folder), self.quiet(aictl.cmd_tools, self.cfg, "share", str(folder), user="sam"))
        self.assertIn("whole PC", self.quiet(aictl.cmd_tools, self.cfg, "whole-pc", "on", user="sam"))
        self.quiet(aictl.cmd_tools, self.cfg, "whole-pc", "off", user="sam")
        self.assertIn("none yet", self.quiet(aictl.cmd_tools, self.cfg, "unshare", str(folder), user="sam"))
        with self.assertRaises(aictl.AiError):
            aictl.cmd_tools(self.cfg, "share", str(self.tmp / "missing"), "sam")


class ChatLoop(Env):
    """The fake engine asks for a tool; the request with tools and the tool result go through the gateway."""
    auth = '"accounts"'

    def test_tool_call_streams_through(self):
        self.start_engine("chat")
        url = self.inproc_gateway()
        self.req(url + "/api/account", {"action": "setup", "username": "owner1", "password": "owner-password"})
        defs = [{k: v for k, v in d.items() if k != "x_risky"} for d in self.req(url + "/api/tools")[2]["tools"]]
        code, _, raw = self.req(url + "/v1/chat/completions", {"messages": [{"role": "user", "content": "use a tool"}],
                                                                "tools": defs, "stream": True}, raw=True)
        self.assertEqual(code, 200)
        text = raw.decode()
        self.assertIn('"tool_calls"', text)
        self.assertIn('"finish_reason": "tool_calls"', text)
        self.assertEqual(self.req(url + "/api/tools/run", {"name": "system_info"})[0], 200)
        msgs = [{"role": "user", "content": "use a tool"},
                {"role": "assistant", "content": "", "tool_calls": [{"id": "call_fake1", "type": "function",
                                                                       "function": {"name": "system_info", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": "call_fake1", "content": "Computer: TESTPC"}]
        raw = self.req(url + "/v1/chat/completions", {"messages": msgs, "tools": defs, "stream": True}, raw=True)[2].decode()
        self.assertIn("TESTPC", raw)  # the answer came from reading the tool result
        sent = [e["body"] for e in self.fake_events() if e.get("path") == "/v1/chat/completions"]
        self.assertTrue(all(b.get("tools") for b in sent))  # the gateway passes tools through unchanged

    def test_live_counts_stream_through(self):
        # the web app asks for prompt-reading progress and per-token counts (meter.js: the live memory meter)
        self.start_engine("chat")
        url = self.inproc_gateway()
        self.req(url + "/api/account", {"action": "setup", "username": "owner1", "password": "owner-password"})
        raw = self.req(url + "/v1/chat/completions", {"messages": [{"role": "user", "content": "hello"}], "stream": True,
                                                       "timings_per_token": True, "return_progress": True}, raw=True)[2].decode()
        events = [json.loads(line[5:]) for line in raw.splitlines() if line.startswith("data:") and "[DONE]" not in line]
        progress = [e["prompt_progress"] for e in events if "prompt_progress" in e]
        self.assertTrue(progress and progress[-1]["processed"] == progress[-1]["total"])
        counts = [e["timings"]["predicted_n"] for e in events if e.get("choices") and e.get("timings")]
        self.assertEqual(counts, sorted(counts))   # grows with every chunk
        self.assertGreater(len(counts), 2)
        sent = [e["body"] for e in self.fake_events() if e.get("path") == "/v1/chat/completions"]
        self.assertTrue(sent[-1].get("timings_per_token") and sent[-1].get("return_progress"))  # passed through unchanged

    def test_web_app_asks_for_live_counts(self):
        api = (Path(__file__).resolve().parents[1] / "web" / "js" / "api.js").read_text(encoding="utf-8")
        self.assertIn("timings_per_token: true, return_progress: true", api)


if __name__ == "__main__":
    unittest.main()


class PromptModes(unittest.TestCase):
    """The 4 prompt modes and saved permissions: what asks, decided by tools.decide on the PC that runs it."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)

    def acc(self, mode, always=(), chat_rules=()):
        return {"prompt_mode": mode, "always": list(always), "chat_rules": list(chat_rules)}

    def test_matrix(self):
        look, change, sandbox = ("list_dir", {"path": "x"}), ("write_file", {"path": "x", "content": "y"}), ("run_sandboxed", {})
        want = {  # mode: (look, change medium, change high)
            "none": (False, False, False), "minimal": (False, False, True),
            "standard": (False, True, True), "strict": (True, True, True)}
        for mode, (a, b, c) in want.items():
            with self.subTest(mode=mode):
                self.assertEqual(tools.decide(*look, "low", self.acc(mode))["ask"], a)
                self.assertEqual(tools.decide(*change, "medium", self.acc(mode))["ask"], b)
                self.assertEqual(tools.decide(*change, "high", self.acc(mode))["ask"], c)
        self.assertFalse(tools.decide(*sandbox, "low", self.acc("standard"))["ask"])  # sandbox without network: no ask
        self.assertEqual(tools.decide(*change, "medium", self.acc("none"))["how"], "mode")
        self.assertEqual(tools.decide(*change, "medium", {})["ask"], True)  # nothing saved = Standard

    def test_saved_rules(self):
        name, args = "write_file", {"path": "x", "content": "y"}
        exact = {"tool": name, "args": tools.args_key(args), "added": 1}
        whole = {"tool": name, "args": None, "added": 1}
        for rule in (exact, whole):
            d = tools.decide(name, args, "medium", self.acc("standard", [rule]))
            self.assertEqual((d["ask"], d["how"]), (False, "forever"))
            self.assertTrue(tools.decide(name, args, "high", self.acc("standard", [rule]))["ask"])  # never for high risk
            self.assertTrue(tools.decide(name, args, "medium", self.acc("strict", [rule]))["ask"])  # strict ignores rules
        other = {"path": "x", "content": "z"}
        self.assertTrue(tools.decide(name, other, "medium", self.acc("standard", [exact]))["ask"])  # exact = exact
        self.assertFalse(tools.decide(name, other, "medium", self.acc("standard", [whole]))["ask"])  # whole tool
        self.assertEqual(tools.args_key({"b": 1, "a": 2}), tools.args_key({"a": 2, "b": 1}))
        chat = {**exact, "chat": "c1"}
        self.assertFalse(tools.decide(name, args, "medium", self.acc("standard", chat_rules=[chat]), "c1")["ask"])
        self.assertTrue(tools.decide(name, args, "medium", self.acc("standard", chat_rules=[chat]), "c2")["ask"])
        self.assertFalse(tools.decide(name, args, "high", self.acc("strict"))["forever_ok"])

    def test_store_and_revoke(self):
        with self.assertRaises(tools.ToolError):
            tools.set_access(self.d, "a", prompt_mode="sometimes")
        with self.assertRaises(tools.ToolError):
            tools.set_access(self.d, "a", add_rule={"tool": "no_such_tool", "args": None})
        with self.assertRaises(tools.ToolError):
            tools.set_access(self.d, "a", add_rule={"tool": "write_file", "args": None, "chat": "c1"})  # chat = exact only
        tools.set_access(self.d, "a", prompt_mode="minimal", add_rule={"tool": "write_file", "args": None})
        tools.set_access(self.d, "a", add_rule={"tool": "write_file", "args": None})  # no duplicates
        tools.set_access(self.d, "a", add_rule={"tool": "make_folder", "args": "{}", "chat": "c1", "title": "T"})
        a = tools.access_for(self.d, "a")
        self.assertEqual((a["prompt_mode"], len(a["always"]), a["chat_rules"][0]["title"]), ("minimal", 1, "T"))
        self.assertEqual(tools.access_for(self.d, "b")["always"], [])  # per person
        tools.set_access(self.d, "a", remove_chat="c1")
        self.assertEqual(tools.access_for(self.d, "a")["chat_rules"], [])
        tools.set_access(self.d, "a", add_rule={"tool": "make_folder", "args": "{}", "chat": "c1"})
        a = tools.set_access(self.d, "a", revoke_all=True)
        self.assertEqual((a["prompt_mode"], a["always"], a["chat_rules"]), ("standard", [], []))
        tools.set_access(self.d, "a", prompt_mode="strict")
        self.assertEqual(tools.set_access(self.d, "a", revoke_all=True)["prompt_mode"], "strict")  # strict stays

    def test_old_chat_rules_expire(self):
        f = self.d / "tool_access.json"
        f.write_text(json.dumps({"people": {"a": {"chat_rules": [
            {"tool": "make_folder", "args": "{}", "chat": "c", "added": time.time() - 31 * 86400},
            {"tool": "make_folder", "args": "{}", "chat": "c", "added": time.time()}]}}}), encoding="utf-8")
        self.assertEqual(len(tools.access_for(self.d, "a")["chat_rules"]), 1)


class PromptModesGateway(Env):
    """The server enforces the modes and saved permissions; revoking works from any device."""
    auth = '"accounts"'
    run_tool, login = Gateway.run_tool, Gateway.login

    def setUp(self):
        super().setUp()
        self.url = self.inproc_gateway()
        self.req(self.url + "/api/account", {"action": "setup", "username": "owner1", "password": "owner-password"})
        self.home = self.tmp / "home"
        self.home.mkdir()

    def test_modes_rules_and_revoke(self):
        self.req(self.url + "/api/tools/access", {"add": str(self.home)})
        f = self.home / "m"
        body = {"name": "make_folder", "args": {"path": str(f)}, "chat_id": "chat1"}
        chk = self.req(self.url + "/api/tools/check", body)[2]
        self.assertEqual((chk["ask"], chk["prompt_mode"], chk["can_save"]), (True, "standard", True))
        self.assertEqual(self.run_tool(body)[2]["error"]["code"], "needs_approval")
        # No Prompt needs the typed confirmation, then nothing asks
        self.assertEqual(self.req(self.url + "/api/tools/access", {"prompt_mode": "none"})[2]["error"]["code"], "confirm")
        self.assertEqual(self.req(self.url + "/api/tools/access", {"prompt_mode": "none", "confirm": "no prompt"})[0], 200)
        code, _, res = self.run_tool(body)
        self.assertEqual((code, res["how"]), (200, "mode"))
        log = self.req(self.url + "/api/logs/activity?kind=tool")[2]["entries"]
        self.assertEqual(log[0]["how"], "mode")
        # strict: even looking asks
        self.req(self.url + "/api/tools/access", {"prompt_mode": "strict"})
        self.assertEqual(self.run_tool({"name": "list_dir", "args": {"path": str(self.home)}})[2]["error"]["code"], "needs_approval")
        self.assertEqual(self.run_tool({**body, "approved": True, "remember": "tool"})[2]["error"]["code"], "cant_remember")
        # standard + Allow forever (whole tool) on this PC, then it runs unasked
        self.req(self.url + "/api/tools/access", {"prompt_mode": "standard"})
        g = {"name": "make_folder", "args": {"path": str(self.home / "n")}, "chat_id": "chat1"}
        self.assertEqual(self.run_tool({**g, "approved": True, "remember": "tool"})[0], 200)
        g2 = {"name": "make_folder", "args": {"path": str(self.home / "o")}}
        self.assertEqual(self.run_tool(g2)[2]["how"], "forever")
        # allowed in one chat only
        w = {"name": "write_file", "args": {"path": str(self.home / "w.txt"), "content": "1"}, "chat_id": "chat1", "chat_title": "My chat"}
        self.assertEqual(self.run_tool({**w, "approved": True, "remember": "chat"})[0], 200)
        self.assertEqual(self.run_tool(w)[2]["how"], "chat")
        self.assertEqual(self.run_tool({**w, "chat_id": "chat2"})[2]["error"]["code"], "needs_approval")
        info = self.req(self.url + "/api/tools")[2]["access"]
        self.assertEqual((len(info["always"]), info["chat_rules"][0]["title"]), (1, "My chat"))
        # a phone can't save permissions or loosen the mode, but can revoke everything
        self.req(self.url + "/api/users", {"action": "update", "username": "owner1", "tools": "all"})
        h = self.login("owner1", "owner-password")
        self.assertEqual(self.run_tool({**w, "chat_id": "c3", "approved": True, "remember": "exact"}, h)[2]["error"]["code"], "cant_remember")
        self.assertEqual(self.req(self.url + "/api/tools/access", {"prompt_mode": "minimal"}, headers=h)[2]["error"]["code"], "local_only")
        self.assertEqual(self.req(self.url + "/api/tools/access", {"prompt_mode": "strict"}, headers=h)[0], 200)  # asking more: fine
        self.req(self.url + "/api/tools/access", {"prompt_mode": "minimal"})
        code, _, res = self.req(self.url + "/api/tools/access", {"revoke_all": True}, headers=h)
        self.assertEqual(code, 200, res)
        self.assertEqual((res["access"]["prompt_mode"], res["access"]["always"], res["access"]["chat_rules"]), ("standard", [], []))
        self.assertEqual(self.run_tool(g2)[2]["error"]["code"], "needs_approval")

    def test_deleting_a_chat_drops_its_rules(self):
        self.req(self.url + "/api/tools/access", {"add": str(self.home)})
        tools.set_access(self.gw.data_dir, "owner1", add_rule={"tool": "make_folder", "args": "{}", "chat": "chat-xyz12"})
        if self.gw.chats_dir is None:
            self.skipTest("server history is off in this test setup")
        self.req(self.url + "/api/chats/chat-xyz12", method="DELETE")
        self.assertEqual(tools.access_for(self.gw.data_dir, "owner1")["chat_rules"], [])
