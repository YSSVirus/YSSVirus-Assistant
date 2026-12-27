// Cases for v58: files may be any length. A long write_file / append_file that is stopped (longer than one call may
// be) or cut off by the model's memory keeps every complete line typed so far: it runs as a normal action and the
// model is told to carry on from the next line, instead of everything typed being thrown away. A looping action
// (the same piece over and over) is still thrown away. Browser only: open the app (/?demo), import this file and
// chat.js, and call `await runCases(chatModule, window.__app)` ([] = all passed).

const sleep = (ms, signal) => new Promise((res, rej) => {
  if (signal?.aborted) { rej(new DOMException("stopped", "AbortError")); return; }
  const t = setTimeout(res, ms);
  signal?.addEventListener("abort", () => { clearTimeout(t); rej(new DOMException("stopped", "AbortError")); }, { once: true });
});
const done = (text = "") => async (o) => { if (text) o.onDelta({ reasoning: "", content: text }); return { finish: "stop", toolCalls: [], cut: null, timings: null, usage: null }; };

/** Streams one action's arguments in pieces of `step` characters (stops when the app aborts the step). */
async function streamTool(o, name, args, step = 2000) {
  for (let k = step; k < args.length + step; k += step) {
    await sleep(1, o.signal);
    o.onDelta({ tool: { name, arguments: args.slice(0, k) } });
  }
  return { finish: "tool_calls", toolCalls: [{ id: "call_w", name, arguments: args }], cut: null, timings: null, usage: null };
}

export async function runCases(C, app) {
  const fails = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}${got === undefined ? "" : `: got ${JSON.stringify(got)?.slice(0, 400)}`}`); };
  const saved = { chatStream: app.api.chatStream, checkTool: app.api.checkTool, runTool: app.api.runTool, chat: app.chat };
  let bodies = [], runs = [];
  const engine = (steps) => {
    bodies = []; runs = [];
    let i = 0;
    app.api.chatStream = async (body, o) => { bodies.push(JSON.parse(JSON.stringify(body))); return steps[Math.min(i++, steps.length - 1)](o); };
  };
  app.api.checkTool = async () => ({ risk: "medium", risky: true, ask: false, reasons: [] });
  app.api.runTool = async (req) => { runs.push(req); return { ok: true, output: `Wrote ${String(req.args?.content || "").split("\n").length - 1} lines to ${req.args?.path}`, ms: 5 }; };
  const newChat = (id) => {
    app.openChat({ id, version: 1, title: "salvage", created: Date.now(), updated: Date.now(), messages: [],
      settings: { ...(saved.chat?.settings || {}), tools: true, reasoning: "collapse" } });
    return app.chat;
  };
  const lines = (n, from = 1) => Array.from({ length: n }, (_, i) => `    line_${from + i} = compute(${from + i})  # some code here`).join("\n") + "\n";
  const noteIn = (b) => JSON.stringify(b.messages.slice(-3));

  try {
    // ---- unit: the exact decoder and what may be salvaged
    {
      const f = C.exactField('{"path":"C:\\\\a\\"b.py","content":"x\\ty\\u00e9\\nz', "content");
      ok("decoder: escapes", f.text === "x\ty\u00e9\nz" && !f.done, f);
      ok("decoder: complete field", C.exactField('{"path":"C:\\\\a.py","c', "path").done === true);
      ok("salvage: needs a finished path", C.salvageCall({ name: "write_file", arguments: '{"path":"C:\\\\a.p' }) === null);
      ok("salvage: needs one whole line", C.salvageCall({ name: "write_file", arguments: '{"path":"a.py","content":"no line break yet' }) === null);
      ok("salvage: never repeat=", C.salvageCall({ name: "write_file", arguments: '{"path":"a.py","repeat":5,"content":"x\\ny' }) === null);
      ok("salvage: only file writes", C.salvageCall({ name: "run_powershell", arguments: '{"command":"a\\nb' }) === null);
      const s = C.salvageCall({ id: "k", name: "append_file", arguments: '{"path":"a.py","content":"one\\ntwo\\nthr' });
      ok("salvage: complete lines only", s && JSON.parse(s.arguments).content === "one\ntwo\n" && s.salvaged.lines === 2 && s.salvaged.last === "two", s);
    }

    // ---- 1. one write longer than a call may be: the complete lines are written, the model carries on from there
    {
      const chat = newChat("salvage-1");
      const max = C.partOf(chat).max;
      const big = lines(Math.ceil(max / 40) + 400);
      const args = JSON.stringify({ path: "C:\\proj\\big.py", content: big });
      engine([(o) => streamTool(o, "write_file", args),
        (o) => streamTool(o, "append_file", JSON.stringify({ path: "C:\\proj\\big.py", content: "tail\n" })),
        done("All written.")]);
      await C.send("Write big.py, about 2000 lines.");
      const m = chat.messages.at(-1);
      ok("1 the first action ran with what was typed", runs[0]?.name === "write_file", runs.map((r) => r.name));
      const content = runs[0]?.args?.content || "";
      ok("1 only complete lines, nothing invented", content.endsWith("\n") && big.startsWith(content) && content.length > max * 0.8, content.length);
      // (the demo's tool list has no append_file, so it can't run here; that it was asked for is what counts)
      ok("1 the model carried on with append_file", m.rounds?.[1]?.calls?.[0]?.name === "append_file", m.rounds?.map((r) => r.calls?.[0]?.name));
      ok("1 the answer finished", m.content === "All written." && !m.error && !m.stopped, m.error || m.content);
      const note = noteIn(bodies[1]);
      ok("1 the model is told nothing is lost and where to go on", /Nothing is lost/.test(note) && /no limit on files/.test(note), note.slice(-600));
      const lastLine = content.split("\n").at(-2);
      ok("1 the note names the last line written", note.includes(JSON.stringify(JSON.stringify(lastLine)).slice(1, -1)), lastLine);
      ok("1 an event says so", (chat.events || []).some((e) => e.kind === "cut" && /were kept/.test(e.text)), chat.events);
    }

    // ---- 2. cut off by the memory part-way through: the same, and the parts get smaller from then on
    {
      const chat = newChat("salvage-2");
      const partial = JSON.stringify({ path: "C:\\proj\\cut.py", content: lines(300) }).slice(0, -200);
      engine([async (o) => { await streamTool(o, "write_file", partial); return { finish: "length", toolCalls: [{ id: "call_c", name: "write_file", arguments: partial }], cut: "failed to parse tool call arguments at column 9000", timings: null, usage: null }; },
        done("Done.")]);
      await C.send("Write cut.py.");
      ok("2 the typed lines were written", runs[0]?.name === "write_file" && (runs[0].args.content || "").split("\n").length > 250, runs[0]?.args?.content?.length);
      ok("2 told it was cut off by memory", /cut off because it was too long for the room left/.test(noteIn(bodies[1])));
      ok("2 not an error", !chat.messages.at(-1).error);
    }

    // ---- 3. a looping action is still thrown away (it would never end at the right length)
    {
      const chat = newChat("salvage-3");
      const loop = JSON.stringify({ path: "C:\\x.txt", content: "abc\n".repeat(3000) });
      engine([(o) => streamTool(o, "write_file", loop, 500), done("ok")]);
      await C.send("Write x.txt.");
      ok("3 nothing written for a loop", runs.length === 0, runs.length);
      ok("3 the model was told why", /typing the same/.test(JSON.stringify(bodies[1]?.messages?.slice(-2))));
    }

    // ---- 4. cut off before one whole line: as before (nothing ran, told to split)
    {
      const chat = newChat("salvage-4");
      const partial = '{"path":"C:\\\\y.py","content":"' + Array.from({ length: 900 }, (_, i) => `w${i * 7}`).join(" "); // no line break, no loop
      engine([async (o) => { await streamTool(o, "write_file", partial); return { finish: "length", toolCalls: [{ id: "call_y", name: "write_file", arguments: partial }], cut: "failed to parse", timings: null, usage: null }; },
        done("ok")]);
      await C.send("Write y.py.");
      ok("4 nothing ran", runs.length === 0, runs.length);
      ok("4 the old message, which says files may be long", /may be as long as it needs to be/.test(JSON.stringify(bodies[1]?.messages?.slice(-2))));
    }

    // ---- memory full (2026-12-18: a long answer grew ~100 tokens a round until the memory ran out mid-action; the cut
    //      action ran with broken arguments, "weren't valid JSON", then three cut-off retries failed and the answer died)
    ok("full: a short cut is a full memory", C.memoryWasFull({ cut: "Failed to parse tool call arguments as JSON: parse error at line 1, column 2" }));
    ok("full: a long cut is not", !C.memoryWasFull({ cut: "Failed to parse tool call arguments at column 9000" }));
    ok("full: MEMORY_FULL with a short action", C.memoryWasFull({ cut: C.MEMORY_FULL, toolCalls: [{ arguments: '{"pa' }] }));
    ok("full: MEMORY_FULL on a long write is not (that one gets split or kept)", !C.memoryWasFull({ cut: C.MEMORY_FULL, toolCalls: [{ arguments: "x".repeat(4000) }] }));
    ok("full: nearFull", C.nearFull({ nctx: 65536, room: 16384, used: 60000 }) && !C.nearFull({ nctx: 65536, room: 16384, used: 50000 }));
    const longChat = (id) => {
      const chat = newChat(id);
      chat.settings.compact = false; // condensing is streamed too (v59) and would take the replies scripted below
      for (let i = 0; i < 12; i++) {
        chat.messages.push({ id: `u${i}`, role: "user", content: `question ${i} ` + "words and more words ".repeat(140), created: Date.now() },
          { id: `a${i}`, role: "assistant", content: `answer ${i} ` + "a reply with some detail ".repeat(120), started: Date.now(), done: Date.now() });
      }
      return chat;
    };
    const histChars = (b) => JSON.stringify(b.messages.filter((x) => x.role !== "tool" && !x.tool_calls)).length;
    {
      // 5. the memory fills up while it writes an action: that action never runs, and the next request is smaller
      const chat = longChat("full-5");
      engine([
        async (o) => { await sleep(1, o.signal); return { finish: "length", toolCalls: [{ id: "call_t", name: "read_file", arguments: '{"path":"C:\\\\a.' }], cut: null, timings: null, usage: null }; },
        done("ok")]);
      await C.send("Read a.txt and tell me.");
      const m = chat.messages.at(-1);
      ok("5 the cut action did not run", runs.length === 0, runs.length);
      ok("5 never sent as an action with broken arguments", !m.rounds?.[0]?.calls?.some((c) => /weren't valid JSON/.test(c.output || "")), m.rounds?.[0]?.calls);
      const out = m.rounds?.[0]?.calls?.[0]?.output || "";
      ok("5 the model is told the memory was full, not to split it", /memory filled up/.test(out) && !/Split it up/.test(out), out);
      ok("5 the next request is smaller", bodies.length === 2 && histChars(bodies[1]) < histChars(bodies[0]), bodies.map(histChars));
      ok("5 the answer carried on", m.content === "ok" && !m.error, m.error);
      ok("5 an event says so", (chat.events || []).some((e) => e.kind === "cut" && /memory filled up/.test(e.text)), chat.events);
    }
    {
      // 6. the engine says the request nearly filled the memory: the next request is shortened before anything breaks
      const chat = longChat("full-6");
      const nctx = app.status?.engine?.n_ctx || 16384;
      engine([
        async (o) => { const r = await streamTool(o, "list_dir", JSON.stringify({ path: "C:\\proj" })); return { ...r, timings: { prompt_n: 40, cache_n: nctx - 400, predicted_n: 60 } }; },
        done("ok")]);
      await C.send("List C:\\proj.");
      ok("6 the next request is smaller", bodies.length === 2 && histChars(bodies[1]) < histChars(bodies[0]), bodies.map(histChars));
      ok("6 an event says the memory was nearly full", (chat.events || []).some((e) => /nearly full/.test(e.text)), chat.events);
      ok("6 the answer carried on", chat.messages.at(-1).content === "ok");
    }
    {
      // 7. plenty of room: requests stay exact continuations (nothing shortened)
      const chat = longChat("full-7");
      engine([
        async (o) => { const r = await streamTool(o, "list_dir", JSON.stringify({ path: "C:\\proj" })); return { ...r, timings: { prompt_n: 40, cache_n: 2000, predicted_n: 60 } }; },
        done("ok")]);
      await C.send("List C:\\proj.");
      const a = JSON.stringify(bodies[0].messages), b = JSON.stringify(bodies[1]?.messages?.slice(0, bodies[0].messages.length));
      ok("7 the second request starts with the first", a === b);
      ok("7 no event", !(chat.events || []).some((e) => /nearly full/.test(e.text)));
    }
  } catch (e) {
    fails.push(`threw: ${e.stack || e}`);
  } finally {
    Object.assign(app.api, { chatStream: saved.chatStream, checkTool: saved.checkTool, runTool: saved.runTool });
  }
  return fails;
}
