// The answer loop (web/js/chat.js runRounds, used by generate(), chain steps and ask_model): scripted answers that take
// every path through it, with everything it sends to the model recorded. Two uses:
//  - `await runCases(C, app)`: the outcome of each script (how many requests, how the answer ended). [] = all passed.
//    Every script is also compared with loop_baseline.json: a fingerprint of what v61 (602bc96) sent and stored for it. A
//    difference means normal answers changed. When that is wanted, record again: `await baseline(C, app)` gives the new file.
//  - `await record(C, app)`: every request body, the finished answer and its events, as plain JSON with ids and times
//    taken out. Record on one version of chat.js and on another, compare: a refactoring of the loop must change nothing.
// Runs in the browser with the app open (/?demo). Each script has its own model name, so the token calibration (module
// state) starts fresh for every one.

const sleep = (ms, signal) => new Promise((res, rej) => {
  if (signal?.aborted) { rej(new DOMException("stopped", "AbortError")); return; }
  const t = setTimeout(res, ms);
  signal?.addEventListener("abort", () => { clearTimeout(t); rej(new DOMException("stopped", "AbortError")); }, { once: true });
});
const LINE = "const value = compute(input, 42); // a line of code that is about eighty characters long";
const lines = (n, from = 0) => Array.from({ length: n }, (_, i) => `${i + from}: ${LINE}`).join("\n") + "\n";

const fn = (name, extra = {}) => ({ type: "function", x_risky: false, ...extra,
  function: { name, description: `${name} tool`, parameters: { type: "object", properties: {} } } });
const TOOLS = { allowed: true, reason: "", host: "TEST-PC", os: "Windows 10", home: "C:\\Users\\t", desktop: "C:\\Users\\t\\Desktop",
  shell: "run_powershell", access: { mode: "everywhere", folders: [] }, can_change_access: true,
  tools: [fn("list_dir"), fn("read_file"), fn("write_file", { x_risky: true }), fn("append_file", { x_risky: true }), fn("run_powershell", { x_risky: true })] };

const done = (o = {}) => ({ finish: "stop", toolCalls: [], cut: null, timings: null, usage: null, ...o });
const call = (id, name, args) => ({ id, name, arguments: typeof args === "string" ? args : JSON.stringify(args) });
const say = (text) => async (o) => { await sleep(1, o.signal); o.onDelta({ reasoning: "", content: text }); return done(); };
const act = (calls, { text = "", think = "", ...r } = {}) => async (o) => {
  await sleep(1, o.signal);
  if (think) o.onDelta({ reasoning: think, content: "" });
  if (text) o.onDelta({ reasoning: "", content: text });
  for (const c of calls) o.onDelta({ reasoning: "", content: "", tool: c });
  return done({ finish: "tool_calls", toolCalls: calls, ...r });
};
const hang = async (o) => { for (;;) await sleep(1000, o.signal); };

/** Each script: the question, the engine's replies one after the other (the last repeats), and what must come out. */
function scripts(C, ApiError) {
  const overflow = (n) => async () => { throw new ApiError(400, "exceed", "the request exceeds the available context size", { type: "exceed_context_size_error", n_prompt_tokens: n }); };
  const read = (i, n = 40) => act([call(`T${i}`, "read_file", { path: "C:\\big.js", start_line: i * n })], { text: `Part ${i}.`, think: "next part" });
  return {
    text: { ask: "Say hello.", steps: [async (o) => { o.onDelta({ reasoning: "hm ", content: "" }); o.onDelta({ reasoning: "", content: "Hello." }); return done(); }],
      want: { n: 1, content: "Hello." } },
    tools: { ask: "Look at the desktop.", notes: "goal: look", steps: [act([call("T1", "list_dir", { path: "C:\\a" })], { text: "Looking.", think: "look first" }),
      act([call("T2", "read_file", { path: "C:\\a\\b.txt" }), call("T3", "list_dir", { path: "C:\\c" })]),
      act([call("T4", "working_notes", { content: "found b.txt" })]), say("Two folders.")], want: { n: 4, content: "Two folders.", rounds: 3 } },
    longrun: { ask: "Read the whole big file.", nctx: 16384, out: () => lines(120), steps: [...Array.from({ length: 14 }, (_, i) => read(i + 1)), say("Read it all.")],
      want: { n: 15, content: "Read it all.", rounds: 14 } },
    cut: { ask: "Write a long file.", steps: [
      async (o) => { o.onDelta({ tool: call("T1", "run_powershell", `{"command": "${"x".repeat(1700)}`) }); return done({ cut: "Failed to parse tool call arguments as JSON: column 1790", finish: null }); },
      say("Shorter now.")], want: { n: 2, content: "Shorter now.", rounds: 1, events: ["cut"] } },
    memfull: { ask: "List it.", steps: [act([call("T1", "list_dir", '{"path": "C:\\\\a')], { finish: "length" }), act([call("T2", "list_dir", { path: "C:\\a" })]), say("Listed.")],
      want: { n: 3, content: "Listed.", rounds: 2, events: ["cut"] } },
    cutout: { ask: "Write forever.", steps: [async (o) => { o.onDelta({ tool: call("T1", "run_powershell", "{") }); return done({ cut: "Failed to parse tool call arguments as JSON: column 9000", finish: null }); }],
      want: { n: 4, error: /too long to fit in its memory/ } },
    // v83 would ask it to try the file it wrote (checked_cases.mjs tests that); here only what v61 recorded counts
    salvage: { ask: "Write a big file.", settings: { check: "off" }, steps: [
      async (o) => { const c = call("T1", "write_file", `{"path": "C:\\\\a\\\\big.js", "content": ${JSON.stringify(lines(60)).slice(0, -1)}half a li`); o.onDelta({ tool: c }); return done({ finish: "length", toolCalls: [c] }); },
      act([call("T2", "append_file", { path: "C:\\a\\big.js", content: lines(30, 60) })]), say("Written.")], want: { n: 3, content: "Written.", rounds: 2, events: ["cut"] } },
    runawayTool: { ask: "Write x many times.", steps: [
      async (o) => { let a = '{"path": "C:\\\\x.txt", "content": "'; for (let i = 0; i < 40; i++) { a += "x".repeat(200); o.onDelta({ tool: call("T1", "write_file", a) }); await sleep(0, o.signal); } return done(); },
      say("Used repeat.")], want: { n: 2, content: "Used repeat.", rounds: 1 } },
    runawayText: { ask: "Go.", steps: [async (o) => { for (let i = 0; i < 40; i++) { o.onDelta({ reasoning: "", content: "ha ".repeat(60) }); await sleep(0, o.signal); } return done(); }],
      want: { n: 1, notice: /same text over and over/ } },
    steerText: { ask: "Summarise.", steps: [async (o) => { o.onDelta({ reasoning: "", content: "Here is" }); C.steerLocal("Add costs."); return hang(o); }, say("With costs.")],
      want: { n: 2, content: "With costs.", rounds: 1 } },
    steerTool: { ask: "List.", steps: [async (o) => { const c = call("T1", "list_dir", { path: "C:\\a" }); o.onDelta({ tool: c }); C.steerLocal("Also D:."); return done({ finish: "tool_calls", toolCalls: [c] }); }, say("Both.")],
      want: { n: 2, content: "Both.", rounds: 1 } },
    steerEnd: { ask: "Quick.", steps: [async (o) => { const p = o.onDelta; p({ tool: call("T1", "list_dir", "{}") }); C.steerLocal("One more."); p({ content: "Done", reasoning: "" }); return done(); }, say("One more done.")],
      want: { n: 2, content: "One more done.", rounds: 1 } },
    stop: { ask: "List.", steps: [act([call("T1", "list_dir", { path: "C:\\a" })]), async (o) => { o.onDelta({ reasoning: "", content: "Half" }); C.stop(); return hang(o); }],
      want: { n: 2, content: "Half", rounds: 1, stopped: true } },
    overflow: { ask: "Go on.", steps: [act([call("T1", "read_file", { path: "C:\\a" })]), overflow(20000), overflow(0), say("Fits.")], out: () => lines(200),
      want: { n: 4, content: "Fits.", rounds: 1, events: ["dropped"] } },
    overflowOut: { ask: "Go on.", steps: [overflow(0)], want: { n: 5, error: /didn't fit in the model's memory/ } },
    nearfull: { ask: "Read.", nctx: 16384, steps: [act([call("T1", "read_file", { path: "C:\\a" })], { timings: { prompt_n: 14000, cache_n: 0, predicted_n: 900 } }),
      act([call("T2", "read_file", { path: "C:\\b" })]), say("OK.")], out: () => lines(100), want: { n: 3, content: "OK.", events: ["dropped"] } },
    reload: { ask: "Hi.", steps: [async () => { throw new ApiError(503, "engine_stopped", "not loaded"); }, say("Back.")], want: { n: 2, content: "Back." } },
    failed: { ask: "Hi.", steps: [act([call("T1", "list_dir", {})]), async () => { throw new ApiError(500, "boom", "it broke"); }], want: { n: 2, error: /it broke/, rounds: 1 } },
    loop: { ask: "Try.", steps: [act([call("T1", "list_dir", { path: "same" })])], out: () => "same", want: { notice: /repeating|circle/ } },
    stuck: { ask: "Build it.", fail: true, steps: Array.from({ length: 12 }, (_, i) => act([call(`T${i}`, i % 2 ? "run_powershell" : "list_dir", i % 2 ? { command: "build" } : { path: `p${i}` })])),
      out: () => "error: build failed", want: { notice: /same failure|circle/, events: ["stuck"] } },
    late: { ask: "Quick.", steps: [async (o) => { o.onDelta({ reasoning: "", content: "First answer." }); await sleep(1, o.signal); queueMicrotask(() => C.steerLocal("And this.")); return done(); }, say("That too.")],
      want: { n: 2, content: "That too.", rounds: 1 } },
    steerRun: { ask: "List.", steps: [act([call("T1", "list_dir", { path: "C:\\a" })]), say("Both of them.")], out: () => { C.steerLocal("Also E:."); return "listed"; },
      want: { n: 2, content: "Both of them.", rounds: 1 } },
    approve: { ask: "Run it.", gate: /^(allow|approve|run)/i, steps: [act([call("T1", "run_powershell", { command: "dir" })]), say("It ran.")],
      want: { n: 2, content: "It ran.", rounds: 1, ran: 1 } },
    deny: { ask: "Run it.", gate: /^(deny|don)/i, steps: [act([call("T1", "run_powershell", { command: "dir" })]), say("Then not.")],
      want: { n: 2, content: "Then not.", rounds: 1, ran: 0 } },
    stopAct: { ask: "Run it.", steps: [act([call("T1", "run_powershell", { command: "wait" }), call("T2", "list_dir", { path: "C:\\a" })])], out: () => { C.stop(); return "partly"; },
      want: { n: 1, rounds: 1, stopped: true, ran: 1 } },
    again: { ask: "Say hello.", again: 1, steps: [say("One."), act([call("T1", "list_dir", { path: "C:\\a" })]), say("Two.")], want: { n: 3, content: "Two.", rounds: 1 } },
    notools: { ask: "Hello.", tools: false, steps: [say("Hi.")], want: { n: 1, content: "Hi." } },
    maxtokens: { ask: "Hello.", settings: { max_tokens: 50 }, steps: [async (o) => { o.onDelta({ reasoning: "", content: "Cut of" }); return done({ finish: "length" }); }],
      want: { n: 1, content: "Cut of", notice: /length limit/ } },
    followup: { ask: "And now?", before: true, steps: [act([call("T1", "read_file", { path: "C:\\z" })]), say("Now this.")], want: { n: 2, content: "Now this." } },
  };
}

const DROP = new Set(["at", "ms", "created", "started", "done", "updated", "id", "notesAt", "notesOps", "notesFacts", "mapAt", "picsPack"]); // picsPack: v62, which pictures were sent
/** Ids and clock times out, so two recordings of the same behaviour are equal. */
function clean(x, top = true) {
  if (typeof x === "string") return x.replace(/loop-model-\d+/g, "loop-model").replace(/\b(call|run|m)[-_]?[0-9a-f]{12,}\b/g, "$1-ID").replace(/\bat \d\d:\d\d\b/g, "at HH:MM").replace(/Today's date: [^.]+\./, "DATE.");
  if (Array.isArray(x)) return x.map((v) => clean(v, false));
  if (x && typeof x === "object") {
    return Object.fromEntries(Object.entries(x).filter(([k, v]) => v !== undefined && !(DROP.has(k) && !(k === "id" && /^T/.test(v)))).map(([k, v]) => [k, k === "think_ms" || k === "predicted_per_second" ? typeof v : clean(v, false)]));
  }
  return x;
}

let runs = 0;
/** Press the first button of the card that asks for permission whose label fits. */
async function press(label) {
  for (let i = 0; i < 200; i++) {
    const b = [...document.querySelectorAll("#thread .tool-ask button")].find((x) => label.test(x.textContent.trim()));
    if (b) { b.click(); return; }
    await sleep(10);
  }
}

async function play(C, app, id, s) {
  const bodies = [];
  let i = 0;
  app.api.chatStream = async (body, o) => { bodies.push(JSON.parse(JSON.stringify(body))); return s.steps[Math.min(i++, s.steps.length - 1)](o); };
  app.api.checkTool = async () => (s.gate ? { risk: "medium", risky: true, ask: true, can_save: true, reasons: ["it runs a command"] } : { risk: "low", risky: false, ask: false, reasons: [] });
  const ran = [];
  app.api.runTool = async (b) => { ran.push(clean(b)); return { ok: !s.fail, output: s.out ? s.out(b) : `result of ${b.name}\nline two`, ms: 1 }; };
  app.toolsInfo = JSON.parse(JSON.stringify(TOOLS));
  app.status = { ...app.status, engine: { ...app.status.engine, state: "ready", n_ctx: s.nctx || 32768, model: `loop-model-${++runs}`, profile: "chat" } };
  const before = s.before ? [{ id: "u0", role: "user", content: "Earlier question.", created: 1 },
    { id: "a0", role: "assistant", content: "Earlier answer.", created: 2, rounds: [{ content: "Looked.", calls: [{ id: "T0", name: "read_file", arguments: '{"path":"C:\\\\y"}', status: "ok", output: lines(60) }] }] }] : [];
  app.openChat({ id: `loop-${id}`, version: 1, title: "loop case", created: Date.now(), updated: Date.now(), messages: before,
    settings: { system: "You are a test.", temperature: 0.2, top_p: 0.9, reasoning: "collapse", loras: [], compact: false, makes: false, tools: s.tools !== false, ...(s.settings || {}) },
    ...(s.notes ? { notes: { text: s.notes } } : {}) });
  const chat = app.chat;
  if (s.gate) press(s.gate);
  await C.send(s.ask);
  for (let k = 0; k < (s.again || 0); k++) await C.regenerate(chat.messages.at(-1));
  const m = chat.messages.at(-1);
  return { bodies, m, chat, ran, live: C.isStreaming(), html: [...document.querySelectorAll("#thread .msg.ai")].at(-1)?.textContent || "" };
}

async function withApp(app, fn) {
  while (!app.booted || !app.chat || !app.toolsInfo) await sleep(20); // the page may still be starting
  const keep = { chatStream: app.api.chatStream, checkTool: app.api.checkTool, runTool: app.api.runTool };
  const was = { toolsInfo: app.toolsInfo, status: app.status, pollStatus: app.pollStatus, loadModel: app.loadModel, waitReady: app.waitReady, chat: app.chat };
  app.pollStatus = async () => app.status; // the page's own poll would put the demo's engine back
  const real = app.api.status;
  app.api.status = async () => app.status;
  app.loadModel = async () => true;
  app.waitReady = async () => true;
  try { return await fn(); } finally {
    Object.assign(app.api, keep, { status: real });
    Object.assign(app, { toolsInfo: was.toolsInfo, status: was.status, pollStatus: was.pollStatus, loadModel: was.loadModel, waitReady: was.waitReady });
    app.openChat(was.chat);
  }
}

export async function record(C, app) {
  const { ApiError } = await import("/web/js/api.js");
  return withApp(app, async () => {
    const out = {};
    for (const [id, s] of Object.entries(scripts(C, ApiError))) {
      const r = await play(C, app, id, s);
      out[id] = what(r);
    }
    return out;
  });
}

/** `untested` is new in v83: v61 had no such field. */
const what = (r) => ({ bodies: clean(r.bodies), m: clean((({ untested, ...m }) => m)(r.m)), ran: r.ran, notes: r.chat.notes?.text,
  events: (r.chat.events || []).map((e) => [e.kind, e.text, e.detail]) });
/** The same whatever the order of the fields. */
const flat = (x) => (Array.isArray(x) ? `[${x.map(flat).join()}]` : x && typeof x === "object"
  ? `{${Object.keys(x).sort().map((k) => `${k}:${flat(x[k])}`).join()}}` : JSON.stringify(x) ?? "-");
async function print(v) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(flat(v)));
  return [...new Uint8Array(d)].slice(0, 8).map((b) => b.toString(16).padStart(2, "0")).join("");
}
/** A fingerprint of every part of every script, so a difference names what changed. */
async function prints(rec) {
  const out = {};
  for (const [id, r] of Object.entries(rec)) {
    out[id] = {};
    for (const [k, v] of Object.entries(r)) if (v !== undefined) out[id][k] = await print(v);
  }
  return out;
}
export const baseline = async (C, app) => prints(await record(C, app));

export async function runCases(C, app) {
  const fails = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}: got ${JSON.stringify(got)?.slice(0, 300)}`); };
  const { ApiError } = await import("/web/js/api.js");
  const base = await (await fetch("/tests/loop_baseline.json", { cache: "no-store" })).json();
  await withApp(app, async () => {
    for (const [id, s] of Object.entries(scripts(C, ApiError))) {
      let r;
      try { r = await play(C, app, id, s); } catch (e) { fails.push(`${id} threw: ${e.stack || e}`); continue; }
      const { m, bodies } = r, w = s.want;
      const { [id]: now } = await prints({ [id]: what(r) });
      for (const k of new Set([...Object.keys(now), ...Object.keys(base[id] || {})])) ok(`${id}: ${k} the same as in v61`, now[k] === base[id]?.[k], what(r)[k]);
      if (w.ran !== undefined) ok(`${id} actions run`, r.ran.length === w.ran, r.ran);
      if (w.n !== undefined) ok(`${id} requests`, bodies.length === w.n, bodies.length);
      if (w.content !== undefined) ok(`${id} text`, m.content === w.content, m.content);
      if (w.rounds !== undefined) ok(`${id} rounds`, (m.rounds || []).length === w.rounds, (m.rounds || []).length);
      for (const k of ["error", "notice"]) if (w[k]) ok(`${id} ${k}`, w[k].test(m[k] || ""), m[k]); else ok(`${id} no ${k}`, !m[k], m[k]);
      ok(`${id} stopped`, !!m.stopped === !!w.stopped, m.stopped);
      for (const k of w.events || []) ok(`${id} event ${k}`, (r.chat.events || []).some((e) => e.kind === k), r.chat.events);
      ok(`${id} ended`, !r.live && m.done >= m.started, [r.live, m.started, m.done]);
      ok(`${id} drawn`, !m.content || r.html.includes(m.content.slice(0, 20)), r.html.slice(0, 100));
    }
  });
  return fails;
}
