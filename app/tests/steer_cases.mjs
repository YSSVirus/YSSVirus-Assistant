// Cases for v56: steering a running answer (a note from the person goes in at a safe point and the answer carries on)
// and wall-clock times on messages, rounds, actions and events. They drive the real answer loop (chat.js generate())
// with a scripted engine, so they run in the browser: open the app (/?demo), import this file, chat.js and ui.js, and
// call `await runCases(chatModule, uiModule, window.__app)`. It returns the list of failures ([] = all passed).
// test_request.py / test_runs.py check the server side and the wiring without a browser.

const sleep = (ms, signal) => new Promise((res, rej) => {
  if (signal?.aborted) { rej(new DOMException("stopped", "AbortError")); return; } // like a real stream: nothing after a cut
  const t = setTimeout(res, ms);
  signal?.addEventListener("abort", () => { clearTimeout(t); rej(new DOMException("stopped", "AbortError")); }, { once: true });
});
const waitFor = async (cond, ms = 4000) => {
  const end = Date.now() + ms;
  while (!cond()) { if (Date.now() > end) return false; await sleep(10); }
  return true;
};
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
/** -1 when `a` is an exact prefix of `b`, else the first message that differs. */
function firstDiff(a, b) {
  for (let i = 0; i < a.length; i++) if (!same(a[i], b[i])) return i;
  return -1;
}
async function words(text, think, o, ms = 15) {
  for (const w of text.split(/(?<= )/)) { await sleep(ms, o.signal); o.onDelta(think ? { reasoning: w, content: "" } : { reasoning: "", content: w }); }
}
const done = () => ({ finish: "stop", toolCalls: [], cut: null, timings: null, usage: null });

export async function runCases(C, U, app) {
  const fails = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}${got === undefined ? "" : `: got ${JSON.stringify(got)?.slice(0, 400)}`}`); };
  const saved = { chatStream: app.api.chatStream, checkTool: app.api.checkTool, runTool: app.api.runTool, runBeat: app.api.runBeat,
    runJob: app.api.runJob, runDone: app.api.runDone, getChat: app.api.getChat, runsFor: app.api.runsFor, runGet: app.api.runGet,
    runSteer: app.api.runSteer, flushSave: app.flushSave, runs: app.status?.runs, chat: app.chat };
  const flags = {};
  let bodies = [];
  const engine = (steps) => {
    bodies = [];
    let i = 0;
    app.api.chatStream = async (body, o) => { bodies.push(JSON.parse(JSON.stringify(body))); return steps[Math.min(i++, steps.length - 1)](o); };
  };
  let toolRuns = 0;
  app.api.checkTool = async () => ({ risk: "low", risky: false, ask: false, reasons: [] });
  app.api.runTool = async () => { toolRuns++; flags.toolRunning = true; await sleep(flags.toolMs || 50); flags.toolRunning = false; return { ok: true, output: "a.txt\nb.txt", ms: flags.toolMs || 50 }; };
  const toolStep = async (o) => {
    await words("Let me look first. ", false, o);
    const args = JSON.stringify({ path: "C:\\Users\\me\\Desktop" });
    for (let k = 4; k <= args.length + 3; k += 4) {
      await sleep(12, o.signal);
      o.onDelta({ tool: { name: "list_dir", arguments: args.slice(0, k) } });
      flags.writingTool = true; // from the first piece of the action on (before it, a note cuts the text: also right)
    }
    flags.writingTool = false;
    return { finish: "tool_calls", toolCalls: [{ id: "call_1", name: "list_dir", arguments: args }], cut: null, timings: null, usage: null };
  };
  const newChat = (id) => {
    const chat = { id, version: 1, title: "steer case", created: Date.now(), updated: Date.now(), messages: [],
      settings: { ...(saved.chat?.settings || {}), tools: true, reasoning: "collapse" } };
    app.openChat(chat);
    return app.chat;
  };
  const answer = (chat) => chat.messages.at(-1);
  const prefixOk = (label) => {
    for (let i = 1; i < bodies.length; i++) {
      const d = firstDiff(bodies[i - 1].messages, bodies[i].messages);
      ok(`${label}: request ${i} is an exact prefix of request ${i + 1}`, d === -1, { at: d, was: bodies[i - 1].messages[d], now: bodies[i].messages[d] });
      ok(`${label}: tools unchanged ${i + 1}`, same(bodies[i - 1].tools, bodies[i].tools));
    }
  };
  const lastUser = (b) => b.messages.at(-1);

  try {
    // ---- 1. a note while it thinks: cut there, the thought kept, the note goes in after it, the answer carries on
    {
      const chat = newChat("steer-c1");
      engine([async (o) => { await words("I should list the folder and then read every file one by one carefully. ".repeat(4), true, o); return done(); },
        async (o) => { await words("OK, doing X instead.", false, o); return done(); }]);
      const p = C.send("Do the thing.");
      await waitFor(() => (answer(chat).reasoning || "").length > 20);
      ok("1 a note can be sent while it thinks", C.canSteer());
      ok("1 steer accepted", await C.steer("Wrong way: do X instead."));
      await p;
      const m = answer(chat);
      ok("1 two requests", bodies.length === 2, bodies.length);
      prefixOk("1");
      const last = lastUser(bodies[1]);
      ok("1 the note is the last turn, from the person", last?.role === "user" && last.content.includes("Wrong way: do X instead."), last);
      ok("1 the model is told it was cut off", last?.content.includes("cut off"), last?.content);
      ok("1 the cut round says so (no text yet)", bodies[1].messages.at(-2)?.role === "assistant" && bodies[1].messages.at(-2).content === "…",
        bodies[1].messages.at(-2));
      ok("1 the question keeps its own note from the app", !last.content.includes("Note from the app"));
      ok("1 the thought so far is kept", m.rounds?.[0]?.cut === "steer" && (m.rounds[0].reasoning || "").length > 20, m.rounds?.[0]);
      ok("1 the answer carried on", m.content === "OK, doing X instead." && !m.stopped && !m.error, m.content);
      ok("1 times on the answer", m.started > 0 && m.done >= m.started, [m.started, m.done]);
      ok("1 time on the round", m.rounds[0].at >= m.started && m.rounds[0].ms >= 0, m.rounds[0]);
      ok("1 time on the note", m.rounds[0].steer?.[0]?.at >= m.started && m.rounds[0].steer[0].cut === true, m.rounds[0].steer);
      ok("1 the note shows in the chat", !!document.querySelector('#thread .steer-note') && !!document.querySelector("#thread .cut-mark"));
      ok("1 times show in the chat", document.querySelectorAll("#thread time.stamp").length >= 3, document.querySelectorAll("#thread time.stamp").length);
      ok("1 done line", /Done at .* took /.test(document.querySelector("#thread .msg.ai .msg-time")?.textContent || ""),
        document.querySelector("#thread .msg.ai .msg-time")?.textContent);
      // persisted: the times and the note are in the saved chat (server and phone read the same data)
      await app.flushSave(chat);
      const back = await app.api.getChat(chat.id);
      const bm = back?.messages?.at(-1);
      ok("1 saved with its times", bm?.started === m.started && bm?.done === m.done && bm?.rounds?.[0]?.at === m.rounds[0].at, bm && { started: bm.started, done: bm.done });
      ok("1 saved with the note", bm?.rounds?.[0]?.steer?.[0]?.text === "Wrong way: do X instead.");
      ok("1 the question has its time", back?.messages?.[0]?.created > 0);
    }

    // ---- 2. a note while it writes an action: the action is never cut; it runs; the note goes in after its result
    {
      const chat = newChat("steer-c2");
      toolRuns = 0;
      flags.toolMs = 60;
      engine([toolStep, async (o) => { await words("Done, and I added the extra thing.", false, o); return done(); }]);
      const p = C.send("List my desktop.");
      await waitFor(() => flags.writingTool);
      ok("2 steer accepted", await C.steer("Also add one thing."));
      await p;
      const m = answer(chat);
      ok("2 the action ran", toolRuns === 1 && m.rounds?.[0]?.calls?.[0]?.status === "ok", toolRuns);
      ok("2 not cut", !m.rounds[0].cut, m.rounds[0].cut);
      ok("2 two requests", bodies.length === 2, bodies.length);
      prefixOk("2");
      const msgs = bodies[1].messages;
      ok("2 the note comes right after the action's result", msgs.at(-2)?.role === "tool" && msgs.at(-2).tool_call_id === "call_1"
        && msgs.at(-1)?.role === "user" && msgs.at(-1).content.includes("Also add one thing.") && !msgs.at(-1).content.includes("cut off"), msgs.slice(-2));
      ok("2 time on the action", m.rounds[0].calls[0].at >= m.started, m.rounds[0].calls[0].at);
      ok("2 round time includes its action", m.rounds[0].ms >= 60, m.rounds[0].ms);
    }

    // ---- 3. a note while an action runs: it waits for the result
    {
      const chat = newChat("steer-c3");
      toolRuns = 0;
      flags.toolMs = 300;
      engine([toolStep, async (o) => { await words("Finished.", false, o); return done(); }]);
      const p = C.send("List my desktop.");
      await waitFor(() => flags.toolRunning);
      ok("3 steer accepted", await C.steer("Use the D: drive next."));
      ok("3 the action is still running", flags.toolRunning);
      await p;
      const m = answer(chat);
      ok("3 the action finished normally", toolRuns === 1 && m.rounds[0].calls[0].status === "ok");
      ok("3 two requests", bodies.length === 2, bodies.length);
      prefixOk("3");
      ok("3 note after the result", bodies[1].messages.at(-1)?.content.includes("Use the D: drive next.") && bodies[1].messages.at(-2)?.role === "tool");
      ok("3 the answer carried on", m.content === "Finished.");
    }

    // ---- 4. a note while it writes its text answer ("also add this"): cut there, the text so far kept
    {
      const chat = newChat("steer-c4");
      engine([async (o) => { await words("Here is the summary of everything you asked for, in order, with all the details. ".repeat(3), false, o); return done(); },
        async (o) => { await words("Added the extra line.", false, o); return done(); }]);
      const p = C.send("Summarise.");
      await waitFor(() => (answer(chat).content || "").length > 30);
      ok("4 steer accepted", await C.steer("Add a line about costs."));
      await p;
      const m = answer(chat);
      ok("4 two requests", bodies.length === 2, bodies.length);
      prefixOk("4");
      const cutText = m.rounds?.[0]?.content || "";
      ok("4 the text so far is kept", cutText.length > 30 && cutText.length < 240 && m.rounds[0].cut === "steer", cutText.length);
      ok("4 the model sees what it wrote", bodies[1].messages.at(-2)?.content === cutText);
      ok("4 the answer carried on", m.content === "Added the extra line.");
    }

    // ---- 5. a note while the engine still reads the prompt: nothing is thrown away, it cuts at the first word
    {
      const chat = newChat("steer-c5");
      engine([async (o) => { await sleep(250, o.signal); await words("First words of a long answer that goes on. ", false, o, 25); return done(); },
        async (o) => { await words("Right, changed.", false, o); return done(); }]);
      const p = C.send("Go.");
      await sleep(60);
      ok("5 steer accepted before the first word", await C.steer("Change of plan."));
      await p;
      const m = answer(chat);
      ok("5 two requests", bodies.length === 2, bodies.length);
      prefixOk("5");
      ok("5 cut at its first word", m.rounds?.[0]?.cut === "steer" && (m.rounds[0].content || "").length <= 8, m.rounds?.[0]?.content);
    }

    // ---- 6. Stop still stops (and a note that never reached the model is reported, with its text)
    {
      const chat = newChat("steer-c6");
      flags.toolMs = 400;
      engine([toolStep, async (o) => { await words("never", false, o); return done(); }]);
      const p = C.send("List.");
      await waitFor(() => flags.toolRunning);
      await C.steer("A note that won't make it.");
      C.stop();
      await p;
      const m = answer(chat);
      ok("6 stopped", m.stopped === true, m.stopped);
      ok("6 nothing sent after Stop", bodies.length === 1, bodies.length);
      ok("6 the unsent note is reported", (m.notice || "").includes("A note that won't make it."), m.notice);
      ok("6 nothing to steer now", !C.canSteer());
      ok("6 stopped time", m.done >= m.started && /Stopped at/.test(document.querySelector("#thread .msg.ai .msg-time")?.textContent || ""));
      flags.toolMs = 50;
    }

    // ---- 7. two notes in a row, and the note text is frozen once sent (a later time zone change can't rewrite it)
    {
      const m = { id: "x", role: "assistant", content: "", rounds: [{ content: "", calls: [], at: 1 }] };
      const r = C.takeSteer(m, [{ text: "one", at: Date.UTC(2026, 11, 18, 6, 5) }, { text: "two", at: Date.UTC(2026, 11, 18, 6, 6) }]);
      const sent = r.steer.map((s) => s.sent);
      U.setClockZone(-new Date().getTimezoneOffset() + 180);
      const msgs = C.roundMessages(m, true);
      ok("7 both notes, in order, each its own turn", msgs.length === 3 && msgs[1].content.endsWith("one") && msgs[2].content.endsWith("two"), msgs);
      ok("7 frozen text", msgs[1].content === sent[0] && msgs[2].content === sent[1]);
      U.setClockZone(null);
      // folded rounds keep the person's notes word for word
      const f = C.foldedNote([{ content: "", calls: [{ id: "a", name: "list_dir", arguments: "{}", status: "ok", output: "x" }], steer: [{ text: "keep this", at: 5 }] }]);
      ok("7 a folded round keeps its note", f.includes("keep this"), f);
    }

    // ---- 8. times in the AI PC's time zone (a phone set to another zone shows the PC's clock)
    {
      const t = Date.UTC(2026, 11, 18, 6, 42);
      const dev = -new Date(t).getTimezoneOffset();
      U.setClockZone(dev + 90);
      const pc = new Date(t + (dev + 90) * 60000);
      const want = `${String(pc.getUTCHours()).padStart(2, "0")}:${String(pc.getUTCMinutes()).padStart(2, "0")}`;
      ok("8 PC time shown", U.hhmm(t) === want, [U.hhmm(t), want]);
      ok("8 full time names the PC's zone", U.fullTime(t).includes("AI PC time"), U.fullTime(t));
      U.setClockZone(dev);
      ok("8 same zone: plain local time", !U.fullTime(t).includes("AI PC time"));
      U.setClockZone(null);
      const el = U.timeEl(t);
      el.click?.();
      ok("8 tap shows the full time", el.dataset.full.includes("2026"), el.dataset.full);
      ok("8 not today shows the date", /\d/.test(U.clockText(t - 3 * 864e5)) && U.clockText(t - 3 * 864e5) !== U.clockText(t), U.clockText(t - 3 * 864e5));
    }

    // ---- 9. the runner page on the AI PC: a note from the phone arrives with a beat and goes in, with the PC's time
    {
      const chat = { id: "steer-c9", version: 1, title: "run", created: Date.now(), updated: Date.now(),
        settings: { ...(saved.chat?.settings || {}), tools: true }, messages: [
          { id: "u9", role: "user", content: "Long job.", created: Date.now() }, { id: "a9", role: "assistant", content: "", created: Date.now() }] };
      const pcAt = Date.now() - 1000;
      let beats = 0, seenSent = [], ended = null;
      app.api.runJob = async () => ({ id: "r1", chat_id: chat.id, msg_id: "a9", mode: "send" });
      app.api.getChat = async () => JSON.parse(JSON.stringify(chat));
      app.flushSave = async () => {};
      app.api.runDone = async (id, b) => { ended = b; };
      app.api.runBeat = async (id, b) => {
        beats++;
        seenSent.push(b.steer_seen);
        // the server keeps the note until the runner says it has it (steer_seen), so repeating it is harmless
        return { stop: false, answer: null, steer: (b.steer_seen || 0) < 1 && beats >= 2 ? [{ n: 1, text: "From the phone: skip the tests.", at: pcAt }] : [] };
      };
      app.runner = true;
      engine([async (o) => { await words("Working through the job step by step and carefully. ".repeat(10), true, o, 60); return done(); },
        async (o) => { await words("Skipped the tests, as you asked.", false, o, 300); return done(); }]); // long enough for another beat
      await C.runJob("r1");
      app.runner = false;
      const m = app.chat.messages.at(-1);
      ok("9 the run ended done", ended?.state === "done", ended);
      ok("9 the note went in", bodies.length === 2 && bodies[1].messages.at(-1)?.content.includes("From the phone: skip the tests."), bodies.length);
      prefixOk("9");
      ok("9 with the PC's time", m.rounds?.[0]?.steer?.[0]?.at === pcAt && bodies[1].messages.at(-1).content.includes(U.hhmm(pcAt)), m.rounds?.[0]?.steer);
      ok("9 the runner tells the server what it has", seenSent.includes(1), seenSent);
      ok("9 the note is taken once", m.rounds.flatMap((r) => r.steer || []).length === 1);
    }

    // ---- 10. the phone watching a run on the PC: Steer sends the note there; the status says it's waiting
    {
      const chat = { id: "steer-c10", version: 1, title: "watch", created: Date.now(), updated: Date.now(), settings: { ...(saved.chat?.settings || {}) },
        messages: [{ id: "u10", role: "user", content: "Job.", created: Date.now() }, { id: "a10", role: "assistant", content: "", created: Date.now() }] };
      app.openChat(chat);
      let view = { id: "r10", chat_id: chat.id, msg_id: "a10", state: "running", live: { m: { content: "", reasoning: "thinking", started: Date.now() }, phase: "thinking" },
        steer: [], steer_seen: 0 };
      let sent = null;
      app.status.runs = true;
      app.api.runsFor = async () => ({ runs: [view] });
      app.api.runGet = async () => view;
      app.api.runSteer = async (id, text) => { sent = { id, text }; view = { ...view, steer: [{ n: 1, at: Date.now(), text }] }; return { note: view.steer[0], run: view }; };
      app.api.getChat = async () => JSON.parse(JSON.stringify(chat));
      await C.attachRuns(app.chat);
      ok("10 watching: a note can be sent", C.canSteer());
      ok("10 steer accepted", await C.steer("Phone note."));
      ok("10 sent to the run on the PC", sent?.id === "r10" && sent.text === "Phone note.", sent);
      ok("10 the status says it waits for a safe point", /next safe point/.test(document.querySelector(".remote-status")?.textContent || ""),
        document.querySelector(".remote-status")?.textContent);
      view = { ...view, state: "done" };
      await waitFor(() => !C.canSteer(), 3000);
      ok("10 nothing to steer once it ended", !C.canSteer());
    }
  } catch (e) {
    fails.push(`threw: ${e.stack || e}`);
  } finally {
    Object.assign(app.api, { chatStream: saved.chatStream, checkTool: saved.checkTool, runTool: saved.runTool, runBeat: saved.runBeat,
      runJob: saved.runJob, runDone: saved.runDone, getChat: saved.getChat, runsFor: saved.runsFor, runGet: saved.runGet, runSteer: saved.runSteer });
    app.flushSave = saved.flushSave;
    app.runner = false;
    if (app.status) app.status.runs = saved.runs;
    U.setClockZone(null);
  }
  return fails;
}
