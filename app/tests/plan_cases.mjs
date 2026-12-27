// Planning together (web/js/plan.js, its side in chat.js and steps.js) with a scripted AI.
// In the browser at /web/?demo: (await import("/tests/run_browser_cases.mjs")).runAll(["plan"]) → [] = passed.
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const until = async (fn, ms = 4000) => { for (const t = Date.now(); Date.now() - t < ms; await sleep(5)) { const v = fn(); if (v) return v; } return null; };
const F = "`".repeat(3);
const fn = (name, risky) => ({ type: "function", x_risky: risky, function: { name, description: name, parameters: { type: "object", properties: {} } } });
const QS = [{ q: "Move or copy?", why: "room", options: ["Move", "Copy"] }, { q: "What else?", options: ["Doubles", "Blurry"], many: true }, { q: "By when?" }];
const PLAN = { goal: "Photos sorted", decided: ["moved"], phases: [{ name: "Take stock", do: "List them", done: "one line each" },
  { name: "Sort", do: "Move them", done: "same count" }, { name: "Doubles", do: "Set aside", done: "no doubles" }], risks: ["same names"] };
const block = (kind, v) => `Short words first.\n\n${F}${kind}\n${typeof v === "string" ? v : JSON.stringify(v)}\n${F}`;
const clean = `Fine.\n\n${F}check\n{"clean": true, "findings": []}\n${F}`;
const bad = `Hm.\n\n${F}check\n{"clean": false, "findings": [{"severity": "high", "file": "a", "problem": "One is missing", "fix": "Add it"}]}\n${F}`;

export async function runCases(C, P, app) {
  const fails = [];
  const okIn = (name) => (label, cond, got) => { if (!cond) fails.push(`${name}: ${label}: got ${JSON.stringify(got)?.slice(0, 500)}`); };

  // ---- reading what the AI wrote
  {
    const ok = okIn("reading");
    const q = P.readReply(block("questions", { questions: QS }));
    ok("questions", q.kind === "questions" && q.data.length === 3 && q.data[1].many && q.text === "Short words first.", q);
    const p = P.readReply(block("plan", PLAN));
    ok("plan", p.kind === "plan" && p.data.phases.length === 3 && p.data.phases[1].done === "same count" && !p.broken, p);
    const loose = P.readReply(`x\n${F}plan\n{"goal": "a", "phases": [{"name": "One", "do": "line 1\nline 2 with ${F} in it", "done": "ok",},]}\n${F}`);
    ok("real line breaks, extra commas and a fence inside a text", loose.data?.phases[0].do.startsWith("line 1\nline 2"), loose);
    ok("called json", P.readReply(block("json", PLAN)).kind === "plan");
    ok("other json is just text", P.readReply(block("json", { a: 1 })).kind === "" && !P.readReply(block("json", { a: 1 })).broken);
    const cut = P.readReply(`x\n${F}plan\n{"goal": "a", "phases": [{"name": "On`);
    ok("cut off: broken, never half a plan", cut.broken && !cut.data, cut);
    ok("no phases: broken", P.readReply(block("plan", { goal: "a", phases: [] })).broken);
    ok("plain words", P.readReply("Just words").text === "Just words" && !P.readReply("Just words").kind);
    ok("while writing", P.writingReply(`Hi\n${F}plan\n{"phases": [{"name": "a"}, {"name": "b`).line === "Writing the plan · phase 2" && P.writingReply(`Hi\n${F}plan\n{`).text === "Hi");
  }

  const apis = ["chatStream", "checkTool", "runTool", "status", "switchProfile", "cancelSwitch", "answering"];
  const keep = Object.fromEntries(apis.map((n) => [n, app.api[n]]));
  const was = Object.fromEntries(["toolsInfo", "status", "chat", "profiles", "pollStatus", "sendWords", "chainsInfo"].map((n) => [n, app[n]]));
  const S = await import("/web/js/steps.js"), times = { ...S.TIMES };
  Object.assign(S.TIMES, { poll: 8, retry: 8, second: 4 });

  const world = (reply) => {
    const w = { sent: [], ran: [], n: 0 };
    app.status = { ...app.status, engine: { ...app.status.engine, state: "ready", profile: "chat", model: "A", n_ctx: 65536 }, back_to: null };
    app.profiles = { profiles: { chat: { model: "A", system: "You are Chat." }, other: { model: "A", system: "You are Other." } }, models: { A: { context: 65536 } }, default: "chat" };
    app.pollStatus = async () => app.status;
    app.toolsInfo = { allowed: true, host: "TEST-PC", home: "C:\\Users\\t", desktop: "C:\\Users\\t\\Desktop", os: "Windows", shell: "run_powershell",
      access: { mode: "everywhere", folders: [] }, tools: [fn("read_file", false), fn("write_file", true), fn("run_powershell", null)] };
    Object.assign(app.api, { status: async () => app.status, answering: async () => {}, checkTool: async () => ({ risk: "low", risky: false, ask: false, reasons: [] }),
      runTool: async (b) => { w.ran.push(b.name); return { ok: true, output: "done", ms: 1 }; }, switchProfile: async () => ({ waiting: false }),
      chatStream: async (body, o) => {
        w.sent.push(JSON.parse(JSON.stringify(body)));
        await sleep(1);
        if (o.signal?.aborted) throw new DOMException("stopped", "AbortError");
        const r = await reply(body, ++w.n, o);
        if (typeof r !== "string") return { finish: "stop", cut: null, usage: null, timings: null, ...r };
        o.onDelta({ reasoning: "", content: r });
        return { finish: "stop", toolCalls: [], cut: null, usage: null, timings: null };
      } });
    return w;
  };
  let k = 0;
  const open = (settings = {}) => {
    app.openChat({ id: `plan-case-chat-${++k}`, version: 1, title: "plan case", created: 1, updated: 1, messages: [],
      settings: { system: "", temperature: 0.7, top_p: 0.9, reasoning: "collapse", loras: [], compact: false, tools: true, ...settings } });
    return app.chat;
  };
  const card = () => document.querySelector("#thread .msg:last-child .plan-card:not(.over)");
  const press = (label) => { const b = [...(card()?.querySelectorAll("button") || [])].find((x) => (x.title || x.textContent).startsWith(label)); b?.click(); return !!b && !b.disabled; };
  const idle = async () => { await sleep(10); return until(() => !C.isStreaming()); };
  const names = (b) => b.tools.map((t) => t.function.name).join();
  const sys = (b) => b.messages[0].content;
  const said = (b) => { const c = b.messages.findLast((m) => m.role === "user").content; return typeof c === "string" ? c : c.map((p) => p.text || "").join(""); };
  const step = (b) => /the step "([^"]+)"/.exec(sys(b))?.[1] || "";
  const run = async (name, reply, body) => {
    try { await body(world(reply), okIn(name)); } catch (e) { fails.push(`${name} threw: ${e.stack || e}`); }
    if (C.isStreaming()) { fails.push(`${name}: still running`); C.stop(); await until(() => !C.isStreaming()); }
  };
  const fill = (el, v) => { el.value = v; el.dispatchEvent(new Event("input", { bubbles: true })); };

  try {
    await run("back and forth, then start", (b, n) => (n === 1 ? block("questions", { questions: QS }) : n === 2 ? block("plan", PLAN)
      : n === 3 ? block("plan", { ...PLAN, goal: "Photos sorted again" }) : `REPORT ${step(b)}`), async (w, ok) => {
      const chat = open({ plan: true, chain: "c1" });
      await C.send("Sort my photos");
      ok("told how to plan", sys(w.sent[0]).includes("You are planning together"), sys(w.sent[0]).slice(-200));
      ok("may only look", names(w.sent[0]) === "read_file,working_notes", w.sent[0].tools.map((t) => t.function.name));
      ok("the chain waits", !chat.messages[0].chain && !chat.messages[1].steps, chat.messages[0]);
      ok("a card, not raw text", card()?.querySelectorAll(".plan-qs li").length === 3 && !document.querySelector("#thread .msg:last-child").textContent.includes('"questions"'), card()?.textContent);
      press("Copy"); press("Move"); press("Doubles"); press("Blurry");
      fill(card().querySelectorAll("textarea")[2], "By Friday");
      C.renderThread();
      ok("typed answers stay when it is drawn again", card().querySelectorAll("textarea")[2].value === "By Friday" && card().querySelectorAll('[aria-pressed="true"]').length === 3);
      press("Send answers");
      await idle();
      const a = said(w.sent[1]);
      ok("answers", a.includes("1. Move or copy?\n   Move\n") && a.includes("Doubles; Blurry") && a.includes("By Friday"), a);
      ok("the start stays the same", sys(w.sent[1]) === sys(w.sent[0]) && JSON.stringify(w.sent[1].tools) === JSON.stringify(w.sent[0].tools));
      ok("old questions are over", !document.querySelectorAll("#thread .msg")[1].querySelector("button.primary"));
      ok("the plan", card()?.querySelectorAll(".plan-phase").length === 3, card()?.textContent);
      ok("nothing to ask for yet", !press("Ask for changes"));
      press("Move “Doubles” up");
      press("Change “Sort”");
      fill(card().querySelector(".plan-edit textarea"), "Move them by year");
      press("Done");
      fill(card().querySelectorAll("textarea")[1], "Add a backup");
      ok("can ask now", press("Ask for changes"));
      await idle();
      const c = said(w.sent[2]);
      ok("my changes and my words reach it", c.includes("Phase 2: Doubles") && c.includes("Move them by year") && c.includes("Also change this: Add a backup"), c);
      ok("still planning", chat.settings.plan === true && !w.ran.length);
      press("Remove “Doubles”");
      press("Start");
      await idle();
      const m = chat.messages.at(-1), q = chat.messages.at(-2);
      ok("planning is over", !chat.settings.plan && !q.plan && q.planRun.plan.phases.length === 2, chat.settings);
      ok("one step a phase", m.steps?.map((s) => `${s.name}:${s.state}`).join() === "Take stock:done,Sort:done", m.steps?.map((s) => [s.name, s.state]));
      ok("a phase gets the plan and may work", said(w.sent[3]).includes("Phase 2: Sort") && sys(w.sent[3]).includes("Carry out phase 1") && names(w.sent[3]).includes("write_file") && !sys(w.sent[3]).includes("planning together"), sys(w.sent[3]));
      ok("and the reports before it", said(w.sent[4]).includes("REPORT Take stock"), said(w.sent[4]).slice(-300));
      ok("the answer", m.content.includes("REPORT Sort") && !m.plan, m.content);
      ok("nothing left to carry on", !document.querySelector("#thread .msg:last-child .plan-card"));
      await C.send("And now?");
      ok("a normal chat again", !sys(w.sent.at(-1)).includes("planning together") && names(w.sent.at(-1)).includes("write_file"));
    });

    await run("every phase knows all reports", (b) => `REPORT ${step(b)}`, async (w, ok) => {
      open();
      await C.send("go", [], { planRun: { name: "x", plan: { ...PLAN, phases: PLAN.phases.map((p, i) => (i === 1 ? { ...p, profile: "other" } : p)) }, after: "go" } });
      const t = said(w.sent[2]);
      ok("both", t.includes("REPORT Take stock") && t.includes("REPORT Sort"), t);
      ok("its own AI", sys(w.sent[1]).includes("You are Other.") && sys(w.sent[2]).includes("You are Chat."), w.sent.map((x) => sys(x).slice(0, 30)));
    });

    await run("checked phases", (b, n) => (step(b).startsWith("Check: ") ? (n === 4 ? bad : clean) : `REPORT ${step(b)} ${n}`), async (w, ok) => {
      const chat = open();
      await C.send("go", [], { planRun: { name: "x", plan: PLAN, after: "check" } });
      const m = chat.messages.at(-1);
      // 1 stock, 2 its check, 3 sort, 4 check finds, 5 fix, 6 check again, 7 doubles, 8 check: phase 1's check isn't run again
      ok("the fix doesn't start the earlier checks again", w.sent.length === 8, w.sent.map(step));
      ok("checks only look", names(w.sent[1]) === "read_file,working_notes", names(w.sent[1]));
      ok("said how they ended", (m.content.match(/nothing found/g) || []).length === 3 && !m.content.includes("before the last change") && !m.content.includes("not checked"), m.content);
    });

    let broke = true;
    await run("stopped, then carried on", async (b, n, o) => {
      if (step(b) === "Sort" && broke) { broke = false; setTimeout(() => C.stop(), 5); await new Promise((r, x) => o.signal.addEventListener("abort", () => x(new DOMException("stopped", "AbortError")))); }
      return `REPORT ${step(b)}`;
    }, async (w, ok) => {
      const chat = open();
      await C.send("go", [], { planRun: { name: "x", plan: PLAN, after: "go" } });
      ok("stopped", chat.messages.at(-1).stopped === true, chat.messages.at(-1));
      ok("offers the next one", card()?.textContent.includes("1 of 3") && card().textContent.includes("Carry on from “Sort”"), card()?.textContent);
      ok("called a plan", chat.messages.at(-1).content.includes("**The plan was stopped"), chat.messages.at(-1).content);
      const n = w.sent.length;
      press("Carry on");
      await idle();
      const m = chat.messages.at(-1);
      ok("only what was left ran", w.sent.slice(n).map(step).join() === "Sort,Doubles", w.sent.slice(n).map(step));
      ok("with the earlier report", said(w.sent[n]).includes("REPORT Take stock"), said(w.sent[n]).slice(-200));
      ok("whole now", m.steps.map((s) => s.state).join() === "done,done,done" && m.steps[0].kept && m.content.includes("REPORT Doubles") && !card(), m.steps.map((s) => [s.name, s.state]));
    });

    await run("can't be read", (b, n) => (n === 1 ? `Words\n${F}plan\n{"goal": ` : block("plan", PLAN)), async (w, ok) => {
      open({ plan: true });
      await C.send("Sort");
      ok("says so, no Start", card()?.textContent.includes("can't be read") && !press("Start"), card()?.textContent);
      press("Ask it to write it again");
      await idle();
      ok("asked again", said(w.sent[1]).startsWith("The block at the end") && card()?.querySelectorAll(".plan-phase").length === 3, said(w.sent[1]));
    });

    await run("a plan in a normal answer starts nothing", () => block("plan", PLAN), async (w, ok) => {
      open();
      await C.send("Show me the format");
      ok("just text", !card() && document.querySelector("#thread .msg:last-child").textContent.includes("Take stock"));
    });

    await run("planning can't be talked into changing things", (b, n) => (n === 1 ? { finish: "tool_calls", toolCalls: [{ id: "t1", name: "write_file", arguments: "{\"path\": \"a\", \"content\": \"b\"}" }] } : block("plan", PLAN)), async (w, ok) => {
      open({ plan: true });
      await C.send("Sort");
      ok("not run", !w.ran.length && card(), w.ran);
    });
  } finally {
    Object.assign(S.TIMES, times);
    Object.assign(app.api, keep);
    Object.assign(app, was);
    if (was.chat) app.openChat(was.chat);
  }
  return fails;
}
