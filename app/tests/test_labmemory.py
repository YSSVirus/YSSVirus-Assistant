"""A Lab test's memory (labmemory.py) works like a chat's. The rules themselves are compared with the page's own code through
labmemory_cases.json.gz (see labmemory_cases.mjs); the rest here is how they work together in a conversation."""
import gzip
import json
import re
import unittest
from pathlib import Path

from common import PROJECT
import labmemory as L

HERE = Path(__file__).resolve().parent
CAMEL = {"oldTo": "old_to", "notesTo": "notes_to", "notesAt": "notes_at", "notesOps": "notes_ops", "mapAt": "map_at", "notesSent": "notes_sent",
         "appNote": "app_note", "slimAt": "slim_at"}


def snake(x):
    """The page's names in this port's words, in answers and results (never inside text)."""
    if isinstance(x, list):
        return [snake(y) for y in x]
    return {CAMEL.get(k, k): snake(v) for k, v in x.items()} if isinstance(x, dict) else x


def plain(x):
    return json.loads(json.dumps(x))


def _salvage(t):
    r = L.salvage_call(t)
    return r and {k: r[k] for k in ("name", "arguments", "salvaged")}


def _pack(m, *a):
    r = L.pack_rounds(m, *a)
    return r if isinstance(r, bool) else {**r, "pack": m["pack"]}


def _cut(res, part, how):
    raw = (res.get("toolCalls") or [{}])[0].get("arguments") or ""
    col = re.search(r"column (\d+)", res.get("cut") or "")
    path = re.search(r'"path"\s*:\s*"([^"]*)"', raw)
    return L.cut_message(max(int(col[1]) if col else 0, len(raw)), path[1] if path else "", part, **how)


RULES = {
    "bodyStub": L.body_stub, "sentArgs": L.sent_args, "capped": L.capped, "foldedNote": L.folded_note, "roundMessages": L.round_messages,
    "packRounds": _pack, "salvageCall": _salvage, "salvageNote": L.salvage_note, "cutRound": _cut, "quoteResult": L.quote_result,
    "unquote": L.unquote, "unquoteArgs": L.unquote_args, "writeRoomFor": L.write_room, "writePart": L.write_part, "partText": L.part_text,
    "afterCut": lambda o: L.after_cut(**o), "partChars": L.part_chars, "fitAfterCut": L.fit_after_cut, "notesBlockFor": L.notes_block,
    "notesMaxFor": lambda b: max(L.NOTES_MIN, int(max(0, b) * L.NOTES_SHARE * 3.6)), "factsOf": L.facts_of, "nudgeFor": L.nudge_for,
    "notesHintFor": L.notes_hint, "applyNotes": L.apply_notes, "archiveWith": L.archive_with,
    "readBlocks": lambda t: [{**{k: b[k] for k in ("path", "a", "b")}, "lines": b["lines"]} for b in L.read_blocks(t)],
    "slimRead": L.slim_read, "askedAgain": L.asked_again, "readStub": L.read_stub, "addOutline": L.add_outline, "movedText": L.moved_text, "indexBlock": L.index_block,
    "nameNudge": L.name_nudge, "runningAsk": L.running_ask,
}


class SameAsThePage(unittest.TestCase):
    maxDiff = 3000

    def test_every_rule_gives_what_the_page_gives(self):
        cases = json.loads(gzip.decompress((HERE / "labmemory_cases.json.gz").read_bytes()))
        self.assertGreaterEqual(len(cases), 100)
        self.assertEqual({c["f"] for c in cases}, set(RULES), "every rule has a case")
        for i, c in enumerate(cases):
            with self.subTest(i=i, rule=c["f"]):
                self.assertEqual(plain(RULES[c["f"]](*snake(plain(c["a"])))), snake(c["want"]))

    def test_the_numbers_are_the_pages(self):
        js = "".join((PROJECT / "web" / "js" / f"{n}.js").read_text(encoding="utf-8") for n in ("chat", "notes", "reads", "fileindex", "condense"))
        for name in ("RESERVE", "KEEP_ROUNDS", "ROUNDS_SHARE", "CAP_SHARE", "MIN_CAP", "FIT_TRIES", "FIT_MIN", "SHORT_CUT", "BIG_ARG", "PACK_AIM",
                     "PAST_AIM", "MIN_TOKENS", "RUN_TRIES", "RUN_THINK", "RUN_THINK_MIN", "CUT_MIN", "RUN_MIN", "FULL_AGAIN", "ARCHIVE_CHARS",
                     "INDEX_FILES", "INDEX_CHARS", "WRITE_SHARE", "WRITE_MAX", "NOTES_SHARE", "NOTES_MIN", "HEAVY", "MIN_SAVED"):
            found = re.search(rf"\b{name} = ([\d.]+)", js)
            self.assertTrue(found, name)
            self.assertEqual(float(found[1]), getattr(L, name), name)
        self.assertIn(L.KEPT_RESULT, js)

    def test_the_notes_tool_is_the_chats(self):
        js = (PROJECT / "web" / "js" / "tools.js").read_text(encoding="utf-8")
        for bit in ("Your working notes for this chat: a short scratchpad that is ALWAYS shown to you", "Only you and the person see them.",
                    "For change and remove: a few words that only that line has. For find: the words to look for."):
            self.assertIn(bit, js)
            self.assertIn(bit, json.dumps(L.NOTES_DEF))


def talk(nctx=16384, on=True, tools=True, **kw):
    said = []
    m = L.Memory(on, lambda how, text, **more: said.append((how, text, more)))
    m.set(nctx, "You help.", None, tools)
    m.said = said
    return m


def build(messages, hint, defs):
    b = {"messages": [{"role": "system", "content": "You help." + hint}, *messages]}
    return {**b, "tools": [{"type": "function", "function": {"name": "read_file"}}] + defs}


def read(path, a, b, tag=""):
    return f"/work/{path} (900 lines, showing {a}-{b})\n" + "\n".join(f"    value_{i} = compute({i}, 'some text to fill the line up'){tag}" for i in range(a, b + 1))


def act(m, i, output, name="read_file", args=None):
    c = {"id": f"c{i}", "name": name, "arguments": json.dumps(args or {"path": f"f{i}.py"})}
    rnd = {"content": "", "calls": []}
    m.add(rnd)
    c.update(status="ok", output=output)
    m.ran(c, rnd["calls"])
    rnd["calls"].append(c)
    return c


def res(prompt, wrote=50, **more):
    return {"content": "", "reasoning": "", "calls": [], "timings": {"prompt_n": prompt, "cache_n": 0, "predicted_n": wrote}, **more}


class Conversation(unittest.TestCase):
    def test_a_long_answer_stays_inside_the_memory(self):
        m = talk()
        m.ask("Check all files")
        for i in range(25):
            b = m.body(build)
            self.assertLess(L.body_tokens(b), m.nctx - m.room, i)
            m.answered(b, res(L.body_tokens(b)))
            act(m, i, read(f"f{i}.py", 1, 120))
        self.assertGreater(m.used["shortened"], 0)
        self.assertEqual(m.said[0][0], "shortened")
        raw = talk(on=False)
        raw.ask("Check all files")
        for i in range(25):
            act(raw, i, read(f"f{i}.py", 1, 120))
        self.assertGreater(L.body_tokens(raw.body(build)), 16384, "in full it doesn't fit at all")
        self.assertNotIn("working_notes", json.dumps(raw.body(build)))

    def test_requests_carry_on_exactly_until_the_memory_fills(self):
        m = talk(65536)
        m.ask("Go")
        before = None
        for i in range(8):
            b = m.body(build)["messages"]
            if before:
                self.assertEqual(b[:len(before)], before, f"request {i} starts with the one before")
            before = b
            act(m, i, read(f"f{i}.py", 1, 60))
        self.assertEqual(m.used["shortened"], 0)
        m.done("All read.")
        first = m.body(build)["messages"]
        m.ask("And now?")
        after = m.body(build)["messages"]
        self.assertEqual(after[:len(first)], first, "the next question too")

    def test_lines_it_has_are_left_out_and_come_back_when_asked_twice(self):
        m = talk(65536)
        m.ask("Go")
        m.body(build)
        act(m, 0, read("a.py", 1, 200))
        m.body(build)
        c = act(m, 1, read("a.py", 100, 300))
        self.assertIn("[Lines 100-200: unchanged", c["slim"])
        self.assertIn("value_150", c["output"], "the result that is kept stays whole")
        self.assertGreater(m.used["left_out"], 1500)
        m.body(build)
        self.assertNotIn("slim", act(m, 2, read("a.py", 100, 200)))

    def test_notes_are_shown_again_after_the_rounds_are_gone(self):
        m = talk()
        m.ask("Go")
        m.body(build)
        m.add({"content": "", "calls": []})
        r = m.save_notes({"content": "The door code is 4711", "section": "findings", "mode": "append"})
        self.assertEqual(r["status"], "ok")
        m.m["rounds"][-1]["calls"].append({"id": "n", "name": "working_notes", "arguments": "{}", **r})
        for i in range(25):
            b = m.body(build)
            act(m, i, read(f"f{i}.py", 1, 120))
        self.assertIn("The door code is 4711", json.dumps(b["messages"]))
        m.done("Done")
        m.ask("What was the code?")
        self.assertIn("The door code is 4711", m.body(build)["messages"][-1]["content"])

    def full(self, m, rounds=12):
        """An answer whose older rounds are about to be cut down, and its last request."""
        m.ask("Go")
        for i in range(rounds):
            b = m.body(build)
            m.answered(b, res(L.body_tokens(b)))
            act(m, i, read(f"f{i}.py", 1, 100))
            if L.pack_rounds(m.m, *reversed(m._sizes()), dry=True):
                return b
        self.fail("it never filled up")

    def test_the_model_sums_up_its_older_rounds(self):
        m, asked = talk(32768), []
        b = self.full(m)

        def stream(body):
            asked.append(body)
            return {**res(100), "content": "I read files f0 to f5: value_1 is computed in each.", "finish": "stop"}
        self.assertTrue(m.condense(stream))
        self.assertEqual(asked[0]["messages"][:len(b["messages"])], b["messages"], "asked right after what it already read")
        self.assertEqual((asked[0]["tool_choice"], asked[0]["tools"]), ("none", b["tools"]))
        self.assertEqual((m.said[-1][0], m.used["summaries"]), ("summary", 1))
        now = json.dumps(m.body(build)["messages"])
        self.assertIn("I read files f0 to f5", now)
        self.assertFalse(m.condense(stream), "not twice in one round")

    def test_a_useless_summary_falls_back_to_shortening(self):
        for bad in ({"content": ""}, {"content": "x", "calls": [{"id": "1", "name": "read_file", "arguments": "{}"}]}, {"cut": "broken"}):
            m = talk(32768)
            self.full(m)
            self.assertTrue(m.condense(lambda body: {**res(10), "finish": "stop", **bad}))
            self.assertEqual((m.said[-1][0], m.used["summaries"], m.m.get("groups")), ("failed", 0, None))
            self.assertLess(L.body_tokens(m.body(build)), m.nctx - m.room)
            m.tried_at = -1
            self.assertFalse(m.condense(lambda body: self.fail("asked again")))

    def test_too_big_for_the_engine_is_tried_again_smaller(self):
        m = talk()
        m.ask("Go")
        for i in range(4):
            act(m, i, read(f"f{i}.py", 1, 60))
        b = m.body(build)
        msg = 'engine answered 400: {"error":{"message":"request (20000 tokens) exceeds the available context size","n_prompt_tokens":20000}}'
        self.assertTrue(m.too_big(b, msg))
        self.assertLess(L.body_tokens(m.body(build)), L.body_tokens(b))
        self.assertFalse(m.too_big(b, "engine answered 500: something else"))
        for _ in range(L.FIT_TRIES - 1):
            self.assertTrue(m.too_big(b, msg))
        self.assertFalse(m.too_big(b, msg), "not for ever")
        self.assertFalse(talk(on=False).too_big(b, msg))

    def test_nothing_changes_without_tools_or_a_known_size(self):
        for m in (talk(None), talk(65536, tools=False)):
            m.ask("What is 2 + 2?")
            self.assertEqual(m.body(lambda ms, hint, defs: {"messages": ms, "said": [hint, defs]}), {"messages": [{"role": "user", "content": "What is 2 + 2?"}], "said": ["", []]})
            self.assertEqual(m.hint(["read_file"]), "")

    def test_a_full_memory_is_not_the_actions_fault(self):
        m = talk()
        m.ask("Go")
        m.answered(m.body(build), res(15000))
        fit = m.fit
        self.assertIn("The action itself was fine", m.cut(1, 300, True, "a.py"))
        self.assertLess(m.fit, fit)
        self.assertEqual(m.scale, 1)
        self.assertIn("Split it up", m.cut(1, 9000, True, "a.py"))


if __name__ == "__main__":
    unittest.main()
