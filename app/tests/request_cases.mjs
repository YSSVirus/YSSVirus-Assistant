// Cases for how requests are built within one answer (web/js/chat.js requestBody): each request must be an exact
// continuation of the one before, so the engine reuses what it already read. On Qwen4 (a hybrid model) llama.cpp can
// only step back to a saved checkpoint, so a change near the end made it re-read ~11k tokens every round (2026-12-18).
// chat.js needs the page (DOM + app context), so these run in a browser: open the app (/?demo works), import this file
// and chat.js, and call runCases(chatModule). test_request.py checks the wiring without a browser.

const LINE = "0123456789 abcdefghij klmnopqrstuvwxyz ABCDEFGHIJ klmnopqrstuvwxyz 0123456789\n"; // 79 chars + newline

const st = {
  info: { host: "PC", os: "Windows", home: "C:\\Users\\me", desktop: "C:\\Users\\me\\Desktop", shell: "powershell",
    tools: ["write_file", "append_file", "read_file"].map((name) => ({ type: "function",
      function: { name, description: name, parameters: { type: "object", properties: {} } } })) },
};

function newChat() {
  const m = { id: "a1", role: "assistant", content: "", created: 1 };
  const chat = { id: "req-cases", version: 1, title: "t", settings: { temperature: 0.2, top_p: 0.9, system: "sys", tools: true },
    messages: [{ id: "u1", role: "user", content: "Write a long file in parts.", created: 0 }, m], notes: { text: "plan: parts 1-9" } };
  return { chat, m };
}

/** One round of the model's actions: write_file for the first part, append_file after, `chars` of text each. */
function addRound(m, i, chars, out = "") {
  const name = i === 0 ? "write_file" : "append_file";
  const content = LINE.repeat(Math.ceil(chars / LINE.length)).slice(0, chars);
  m.rounds = m.rounds || [];
  m.rounds.push({ content: "", calls: [{ id: `c${i}`, name, status: "ok",
    arguments: JSON.stringify({ path: "C:\\Users\\me\\big.txt", content }),
    output: out || `Added ${chars} characters to C:\\Users\\me\\big.txt: it now has ${(i + 1) * 40} lines (10 KB).` }] });
}

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
/** Index of the first message of `a` that `b` doesn't repeat exactly (-1: `a` is an exact prefix of `b`). */
function firstDiff(a, b) {
  for (let i = 0; i < a.length; i++) if (!same(a[i], b[i])) return i;
  return -1;
}

export function runCases(C) {
  const fails = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}${got === undefined ? "" : `: got ${JSON.stringify(got)}`}`); };

  // ---- the stub for long written text: the last lines word for word, and whether it ended with a line break
  const text = LINE.repeat(100);
  const stub = C.bodyStub(text);
  ok("stub is short", stub.length < 2200, stub.length);
  ok("stub keeps the end word for word", stub.endsWith(LINE.repeat(3)) && stub.includes("ended with a line break"), stub.slice(0, 200));
  const open = C.bodyStub(text + "tail without newline");
  ok("stub says no line break", open.includes("did not end with a line break") && open.endsWith("tail without newline"), open.slice(0, 200));
  ok("the note is known when a model writes it", C.noteAsText({ content: stub }) && C.noteAsText({ content: open }) && !C.noteAsText({ content: text }));
  ok("short text is not stubbed", C.bodyStub(LINE.repeat(5)) === LINE.repeat(5));
  const call = { name: "append_file", status: "ok", arguments: JSON.stringify({ path: "x", content: text }) };
  ok("sentArgs stubs the newest round too", JSON.parse(C.sentArgs(call)).content === stub);
  ok("sentArgs full keeps it", C.sentArgs(call, true) === call.arguments);

  // ---- a write-in-parts answer: request N is an exact prefix of request N+1, notes changing on the way
  {
    const { chat, m } = newChat();
    let prev = C.requestBody(chat, 1, m, st);
    ok("round 0 carries the notes with the question", JSON.stringify(prev.messages).includes("plan: parts 1-9"));
    for (let i = 0; i < 8; i++) {
      addRound(m, i, 3000);
      if (i === 3) chat.notes = { text: "plan: parts 1-9; part 4 done", msg: "elsewhere", round: 3 }; // not by a call of this answer
      const body = C.requestBody(chat, 1, m, st);
      const d = firstDiff(prev.messages, body.messages);
      ok(`request ${i} is an exact prefix of request ${i + 1}`, d === -1, { at: d, was: prev.messages[d], now: body.messages[d] });
      ok(`tools unchanged ${i + 1}`, same(prev.tools, body.tools));
      prev = body;
    }
    const all = JSON.stringify(prev.messages);
    ok("changed notes went out again", all.includes("part 4 done"));
    ok("the same notes are not sent every round", all.split("plan: parts 1-9").length - 1 <= 2, all.split("plan: parts 1-9").length - 1);
    ok("a retry of the same round is identical", same(C.requestBody(chat, 1, m, st), prev));
  }

  // ---- v74: the model's own working_notes calls show what changed, so no full copy goes along, only the facts
  {
    const { chat, m } = newChat();
    let prev = C.requestBody(chat, 1, m, st);
    const copies = (b) => JSON.stringify(b.messages).split("Your working notes, pinned").length - 1;
    ok("one full copy with the question", copies(prev) === 1, copies(prev));
    for (let i = 0; i < 16; i++) {
      addRound(m, i, 300);
      if (i > 0 && i < 14) {
        m.rounds.at(-1).calls = [{ id: `n${i}`, name: "working_notes", status: "ok", output: "Saved.",
          arguments: JSON.stringify({ mode: "append", content: `found ${i}` }) }];
        chat.notes = { text: `${chat.notes.text}\nfound ${i}`, msg: m.id, round: i, facts: i > 5 ? "Changed files: a.js" : "" };
        m.notesOps = (m.notesOps || 0) + 1;
      }
      const body = C.requestBody(chat, 1, m, st);
      ok(`own notes: request ${i} is an exact prefix`, firstDiff(prev.messages, body.messages) === -1);
      if (i === 5) ok("own notes: no second copy", copies(body) === 1, copies(body));
      if (i === 7) ok("the facts go once", JSON.stringify(body.messages).split("Changed files: a.js").length === 2);
      prev = body;
    }
    ok("the whole notes again after many changes, once", copies(prev) === 2, copies(prev));
  }

  // ---- v74: the file index goes with the question, once, and again only when that copy is out of sight
  {
    const { chat, m } = newChat();
    chat.index = [{ path: "C:\\Users\\me\\big.js", map: "1-40 load()\n41-90 draw()\n91-120 save()" }];
    let prev = C.requestBody(chat, 1, m, st);
    const maps = (b) => JSON.stringify(b.messages).split("Files you worked on and where").length - 1;
    ok("the index goes with the question", maps(prev) === 1 && JSON.stringify(prev.messages).includes("41-90 draw()"));
    for (let i = 0; i < 6; i++) {
      addRound(m, i, 300);
      chat.index = [{ ...chat.index[0], map: `1-${40 + i} load()\n${41 + i}-90 draw()\n91-120 save()` }];
      const body = C.requestBody(chat, 1, m, st);
      ok(`a new map changes nothing before ${i}`, firstDiff(prev.messages, body.messages) === -1 && maps(body) === 1);
      prev = body;
    }
  }

  // ---- v74: old reminders don't stay behind when rounds are shortened and no copy of the notes is among them
  {
    const { chat, m } = newChat();
    delete chat.notes;
    for (let i = 0; i < 12; i++) { addRound(m, i, 300, "result line\n".repeat(400)); m.rounds.at(-1).calls[0].notesSent = `\n\n[Note from the app: reminder ${i}.]`; }
    const all = (r) => JSON.stringify(r.rounds);
    const r = C.packRounds(m, 20000, 3000);
    ok("reminders of shortened rounds are gone", !all(r).includes("reminder 1.") && all(r).includes("reminder 11."), m.pack);
    m.pack = undefined;
    Object.assign(m, { notesAt: 5, notesOps: 0 });
    C.packRounds(m, 20000, 3000);
    ok("the newest full copy of the notes stays", m.pack.notesTo === 5, m.pack);
  }

  // ---- under memory pressure: requests change the past only when the packing had to shrink, and a write-in-parts
  // answer shrinks in a few big steps (huge results in a small memory can need a step every round or two: no way out)
  for (const [label, out, most] of [["writing", "", 8], ["huge results", "result line\n".repeat(900), 40]]) {
    const { chat, m } = newChat();
    let prev = C.requestBody(chat, 1, m, st), breaks = 0, steps = 0, pack = JSON.stringify(m.pack);
    for (let i = 0; i < 40; i++) {
      addRound(m, i, 3000, out);
      const body = C.requestBody(chat, 1, m, st);
      const changed = JSON.stringify(m.pack) !== pack;
      pack = JSON.stringify(m.pack);
      if (changed) steps++;
      const d = firstDiff(prev.messages, body.messages);
      if (d !== -1) {
        breaks++;
        ok(`${label}: request ${i + 1} only changes the past when it had to shrink`, changed, { at: d, pack: m.pack });
      }
      prev = body;
    }
    ok(`${label}: shrank in at most ${most} steps`, steps >= 1 && steps <= most, { steps, breaks });
  }
  return fails;
}
