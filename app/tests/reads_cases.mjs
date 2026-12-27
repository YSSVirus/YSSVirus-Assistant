// What the AI already has of a file (web/js/reads.js), and that the next message carries on from the last answer's
// requests exactly (chat.js requestBody, v71): earlier results stay as they were sent until the memory fills.

const P = "C:\\x\\game.py", NL = String.fromCharCode(10);
const line = (i, tag = "") => `    value_${i} = compute(${i}, "some text to fill the line up")${tag}`;
const body = (a, b, tag = "", shift = 0) => Array.from({ length: b - a + 1 }, (_, k) => line(a + k - shift, tag)).join(NL);
const read = (a, b, total = 900, text = body(a, b), more = "") => `${P} (${total} lines, showing ${a}-${b})${more}${NL}${text}`;
const st = { info: { host: "PC", os: "Windows", home: "C:\\Users\\me", desktop: "C:\\Users\\me\\Desktop", shell: "powershell",
  tools: ["read_file", "edit_file"].map((name) => ({ type: "function", function: { name, description: name, parameters: { type: "object", properties: {} } } })) } };
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

export function runCases(R, C) {
  const fails = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}${got === undefined ? "" : `: got ${JSON.stringify(got)}`}`); };

  // ---- reading the headers
  let b = R.readBlocks(read(10, 40, 900, body(10, 40), ". More: start_line=41"));
  ok("one place", b.length === 1 && b[0].a === 10 && b[0].b === 40 && b[0].lines.length === 31 && b[0].lines[5].n === 15, b);
  ok("a whole file", R.readBlocks(`${P} (3 lines)${NL}a${NL}b${NL}c`)[0]?.lines.length === 3);
  ok("a big file with its size", R.readBlocks(`${P} (at least 1,900 lines, 70.1 MB, showing 1-2)${NL}a${NL}b`)[0]?.b === 2);
  b = R.readBlocks(`${read(1, 3)}${NL}${NL}Error: no such file${NL}${NL}${read(50, 60)}`);
  ok("several places", b.length === 2 && b[1].a === 50, b.map((x) => [x.a, x.b]));
  b = R.readBlocks(`${P} (900 lines, showing 1-20). More: start_line=21${NL}[Map of the file, with line numbers.]${NL}1-9 a()${NL}[End of the map. The file's lines:]${NL}${body(1, 20)}`);
  ok("behind a map", b.length === 1 && b[0].lines.length === 20 && b[0].lines[0].t === line(1), b[0]?.lines[0]);
  ok("a named part", R.readBlocks(`${P} (900 lines, showing 5-6) = draw()${NL}a${NL}b`)[0]?.a === 5);
  ok("not a read", R.readBlocks("hello" + NL + "there").length === 0);

  // ---- leaving out what is there
  let s = R.slimRead(read(100, 300), [{ text: read(1, 200), round: 2 }]);
  ok("the part it has is left out", !!s && s.text.includes("[Lines 100-200: unchanged") && !s.text.includes(line(150)) && s.text.includes(line(201)) && s.from === 2, s?.text.slice(0, 300));
  ok("nothing new at all", /Lines 1-200: unchanged/.test(R.slimRead(read(1, 200), [{ text: read(1, 200) }])?.text || ""));
  const changed = body(1, 200).replace(line(90), "    value_90 = 'fixed'");
  s = R.slimRead(read(1, 200, 900, changed), [{ text: read(1, 200) }]);
  ok("a changed line always comes", !!s && s.text.includes("'fixed'") && s.text.includes("[Lines 1-89: unchanged") && s.text.includes("[Lines 91-200: unchanged"), s?.text);
  s = R.slimRead(read(11, 210, 900, body(11, 210, "", 10)), [{ text: read(1, 200) }]);
  ok("moved lines say where they are", !!s && /Lines 11-210: unchanged.*there as lines 1-200/.test(s.text), s?.text.slice(0, 300));
  ok("another file is another file", R.slimRead(read(1, 200), [{ text: read(1, 200).replace("game.py", "other.py") }]) === null);
  ok("a short look is simply sent", R.slimRead(read(100, 115), [{ text: read(1, 200) }]) === null);
  const cut = read(1, 200).split(NL);
  const clipped = [...cut.slice(0, 11), "[... 9000 characters of this older result left out to save room. ...]", ...cut.slice(-5)].join(NL);
  s = R.slimRead(read(1, 200), [{ text: clipped }]);
  ok("what was cut out isn't there", !s || s.text.includes(line(100)), s?.text.slice(0, 200));
  s = R.slimRead(read(1, 200), [{ text: R.slimRead(read(1, 200), [{ text: read(1, 100) }]).text }]);
  ok("a gap is no source", !!s && s.text.includes(line(50)) && s.text.includes("[Lines 101-200: unchanged"), s?.text.slice(0, 200));
  const t0 = performance.now();
  R.slimRead(read(1, 9000, 9000, "        return True" + (NL + "        return True").repeat(8999)), [{ text: read(1, 9000, 9000, "        return True" + (NL + "        return True").repeat(8999)) }]);
  ok("quick on a file of equal lines", performance.now() - t0 < 1500, performance.now() - t0);

  // ---- asked again: in full
  const call = (out, left) => ({ name: "read_file", status: "ok", output: out, left });
  const left = [{ path: P.toLowerCase(), a: 1, b: 200 }];
  ok("left out last time: full now", R.askedAgain(read(1, 200), [call(read(1, 200)), call(read(1, 200), left)]));
  ok("full last time: not again", !R.askedAgain(read(1, 200), [call(read(1, 200), left), call(read(1, 200))]));
  ok("other lines", !R.askedAgain(read(300, 400), [call(read(1, 200), left)]));

  // ---- a read that has to be shortened keeps its names
  const code = Array.from({ length: 200 }, (_, i) => (i % 20 === 0 ? `def part_${i}(x):` : line(i))).join(NL);
  const stub = R.readStub(read(1, 200, 900, code), 1200);
  ok("names and lines", !!stub && stub.includes("21 part_20") && stub.includes("lines 1-200") && stub.length < 1300, stub);
  ok("no names, no stub", R.readStub(read(1, 200), 1200) === null);

  // ---- from one message to the next: an exact continuation
  const round = (id, a, z, more = {}) => ({ content: "", calls: [{ id, name: "read_file", status: "ok", arguments: JSON.stringify({ path: P, start_line: a }), output: read(a, z), ...more }] });
  const newChat = (id) => {
    const m = { id: "a1", role: "assistant", content: "", created: 1 };
    return { m, chat: { id, version: 1, title: "t", settings: { temperature: 0.2, top_p: 0.9, system: "sys", tools: true },
      messages: [{ id: "u1", role: "user", content: "Look at the file.", created: 0 }, m], notes: { text: "plan: read it all" } } };
  };
  const next = (chat, n) => {
    const m = { id: `a${n}`, role: "assistant", content: "", created: n };
    chat.messages.push({ id: `u${n}`, role: "user", content: `Question ${n}`, created: n }, m);
    return m;
  };
  const isPrefix = (a, z) => a.every((x, i) => same(x, z[i]));
  {
    const { chat, m } = newChat("reads-next");
    C.requestBody(chat, 1, m, st);
    m.rounds = [round("c1", 1, 60)];
    C.requestBody(chat, 1, m, st);
    chat.notes = { text: "plan: read it all; 1-60 seen", msg: m.id, round: 0 };
    m.rounds.push(round("c2", 61, 120));
    const last = C.requestBody(chat, 1, m, st);
    m.content = "It is fine.";
    const m2 = next(chat, 2);
    const now = C.requestBody(chat, 3, m2, st);
    const d = last.messages.findIndex((x, i) => !same(x, now.messages[i]));
    ok("the next message carries on exactly", d === -1 && same(last.tools, now.tools), { d, was: last.messages[d], now: now.messages[d] });
    ok("then the answer and the question", now.messages[last.messages.length]?.content === "It is fine." && now.messages.at(-1).content.startsWith("Question 2"));
    ok("the older answer can still be sent short", C.requestBody(chat, 3, m2, st, 0.5).messages.length > 0);
  }
  {
    // a long chat: earlier answers are shortened a few at once, rarely, and the newest stay whole the longest
    const { chat, m } = newChat("reads-long");
    let prev = null, breaks = 0, cur = m;
    for (let n = 2; n < 40; n++) {
      const upto = chat.messages.length - 1;
      cur.rounds = [];
      C.requestBody(chat, upto, cur, st);
      cur.rounds.push(round(`c${n}`, 1 + n * 60, 60 + n * 60));
      const body2 = C.requestBody(chat, upto, cur, st);
      if (prev && !isPrefix(prev, body2.messages)) breaks++;
      prev = body2.messages;
      cur.content = `Answer ${n}`;
      cur = next(chat, n);
    }
    ok("few breaks in a long chat", breaks >= 1 && breaks <= 12, breaks);
    ok("the newest result is whole", prev.some((x) => x.role === "tool" && x.content.includes(line(39 * 60 + 30))));
    ok("your first question is still there", prev.some((x) => x.role === "user" && String(x.content).startsWith("Look at the file.")));
  }
  {
    // lines left out come back in full once the result they lean on is shortened
    const { chat, m } = newChat("reads-lean");
    m.rounds = [round("c1", 1, 100), round("c2", 200, 230), round("c3", 1, 100, { slim: "SHORT", slimAt: 0 })];
    const t = (list) => list.filter((x) => x.role === "tool").map((x) => x.content);
    ok("short while the older one is whole", t(C.roundMessages(m, true)).at(-1).startsWith("SHORT"));
    ok("full once it isn't", t(C.roundMessages(m, true, 1200, 0, 0, false, 1)).at(-1).includes(line(50)));
    ok("full once it is folded", t(C.roundMessages(m, true, 0, 0, 1)).at(-1).includes(line(50)));
  }
  return fails;
}
