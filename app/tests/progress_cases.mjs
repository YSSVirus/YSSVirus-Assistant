// Cases for v59: nothing waits without saying so. The memory panel's rows add up to its total, condensing shows how far
// it is and can be stopped, its line never stays busy after the page closed, and slow requests say what they are.
// Browser only: open the app (/?demo), import this file, chat.js and progress.js/busy.js are imported here, and call
// `await runCases(chatModule, window.__app)` ([] = all passed).

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const waitFor = async (cond, ms = 5000) => {
  const end = Date.now() + ms;
  while (!cond()) { if (Date.now() > end) return false; await sleep(20); }
  return true;
};

export async function runCases(C, app) {
  const P = await import(new URL("js/progress.js", document.baseURI)), B = await import(new URL("js/busy.js", document.baseURI));
  const fails = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}${got === undefined ? "" : `: got ${JSON.stringify(got)?.slice(0, 400)}`}`); };
  const sum = (rows) => rows.reduce((s, r) => s + r[2], 0);
  const saved = { chatStream: app.api.chatStream };
  const num = (s) => Number(String(s).replace(/[^\d]/g, ""));
  const drop = document.getElementById("ctx");
  const panel = () => document.querySelector(".ctx-panel:not([hidden])");
  const answers = (id, n = 6) => {
    const chat = { id, version: 1, title: id, created: Date.now(), updated: Date.now(), settings: { ...(app.chat?.settings || {}) }, messages: [] };
    for (let i = 0; i < n; i++) {
      chat.messages.push({ id: `${id}u${i}`, role: "user", content: `question ${i}`, created: Date.now() },
        { id: `${id}a${i}`, role: "assistant", content: `answer ${i} ${"with a good deal of detail ".repeat(60)}`, created: Date.now() });
    }
    return chat;
  };
  /** The panel's rows and Free, checked against its head and the model's whole memory. */
  const addsUp = (label) => {
    const p = panel(), nctx = app.status.engine.n_ctx;
    const dd = [...p.querySelectorAll(".ctx-legend dd")].map((x) => num(x.textContent));
    const free = dd.pop();
    const head = num(/([\d.,\s]+) of/.exec(p.querySelector(".ctx-panel-head span").textContent)?.[1]);
    ok(`${label}: the rows add up to the total`, dd.reduce((a, b) => a + b, 0) === head, { dd, head });
    ok(`${label}: total + free = the whole memory`, head + free === nctx, { head, free, nctx });
  };
  try {
    // ---- v65: a PC the model is too heavy for
    {
      const M = await import(new URL("js/meter.js", document.baseURI));
      ok("reading says how long it still takes", /about 40 min left/.test(M.readingText({ total: 34000, cache: 0, processed: 2000, ms: 150000 })), M.readingText({ total: 34000, cache: 0, processed: 2000, ms: 150000 }));
      ok("not before it can be known", !/left/.test(M.readingText({ total: 34000, cache: 0, processed: 2000, ms: 3000 })));
      const banner = document.getElementById("banner"), press = (t) => [...document.querySelectorAll("#banner button, dialog button, .modal button")].find((b) => b.textContent.trim() === t)?.click();
      const advise = async (a) => { app.api.adviceNow = a; for (let i = 0; i < 50 && (!app.online || app.status?.engine?.state !== "ready" || (app.status.advice?.text || "") !== (a?.text || "")); i++) { await app.realPoll(); await sleep(100); } };
      await advise({ kind: "spilled", do: "fit", model: null, now: "case-a", context: 65536, text: "case-a doesn't fit on this PC's 4 GB graphics card." });
      ok("the advice shows", !banner.hidden && /doesn't fit/.test(banner.textContent), banner.textContent);
      press("Not now");
      ok("not now hides it", !/doesn't fit/.test(banner.textContent));
      await advise({ kind: "slow", do: "model", model: "gpt-oss-20b", have: false, now: "case-a", context: 65536, text: "case-a is slow on this PC." });
      ok("other advice still shows", /gpt-oss-20b is lighter/.test(banner.textContent), banner.textContent);
      app.api.adapted = [];
      press("Use gpt-oss-20b");
      ok("it asks first, with the download", await waitFor(() => /about 12 GB/.test(document.body.textContent)) && app.api.adapted.length === 0);
      [...document.querySelectorAll("dialog[open] button")].find((b) => b.textContent.trim() === "Use gpt-oss-20b")?.click();
      ok("then it is done", await waitFor(() => app.api.adapted.length === 1) && app.api.adapted[0].model === "gpt-oss-20b", app.api.adapted);
      await advise(null);
      for (const k of Object.keys(localStorage)) if (k.includes("advice:")) localStorage.removeItem(k);
      // the engine is loaded again under an answer: nothing written yet = asked again, else it is said
      const A = await import(new URL("js/api.js", document.baseURI)), real = window.fetch;
      const api = Object.create(Object.values(A).find((x) => typeof x === "function" && x.prototype?.chatStream).prototype);
      Object.assign(api, { base: "", headers: () => ({}) });
      const cut = 'data: {"error":{"type":"engine_restarted","message":"The AI was loaded again"}}\n\n', word = 'data: {"choices":[{"delta":{"content":"Hi"}}]}\n\n';
      const codeOf = async (text) => { window.fetch = async () => new Response(text); try { await api.chatStream({}, { onDelta() {} }); return "no error"; } catch (e) { return e.code; } finally { window.fetch = real; } };
      ok("asked again", await codeOf(cut) === "engine_loading", await codeOf(cut));
      ok("half an answer isn't written twice", await codeOf(word + cut) === "engine_error", await codeOf(word + cut));
    }
    // ---- the rows always add up (owner's screenshot, 2026-12-18: 18,860 listed under "65,536")
    const shot = [["system", "", 5117], ["notes", "", 1119], ["user", "", 4235], ["answers", "", 2924], ["actions", "", 5465]];
    for (const used of [65536, 18860, 20000, 12345, 30001, 7, 0]) ok(`rows add up to ${used}`, sum(P.memoryRows(shot, used)) === used, P.memoryRows(shot, used));
    ok("a big gap is its own row", P.memoryRows(shot, 65536).some((r) => r[0] === "rest" && r[2] === 65536 - 18860));
    ok("no parts at all", sum(P.memoryRows([], 50)) === 50);

    // ---- words
    ok("quiet: nothing to say yet", P.quietText(5000, "writing") === "" && P.quietText(30000, "reading") === "");
    ok("quiet: says since when", P.quietText(20000, "writing") === " · no news for 20 s", P.quietText(20000, "writing"));
    ok("quiet: may be stuck", /may be stuck/.test(P.quietText(120000, "writing")) && /may be stuck/.test(P.quietText(6 * 60000, "reading")));
    ok("load: usual time", P.loadText("m", 20000, 60000) === "Loading m · 20 s of about 1 m 0 s", P.loadText("m", 20000, 60000));
    ok("load: just started", P.loadText("m", 0, 13000) === "Loading m · about 13 s", P.loadText("m", 0, 13000));
    ok("load: longer than usual", /longer than the usual/.test(P.loadText("m", 100000, 60000)));
    const c = P.newCompact([100, 100], 0);
    P.compactStep(c, 0, 50, 0);
    let last = P.compactShare(c);
    for (const n of [{ reading: { total: 100, cache: 0, processed: 50 } }, { reading: { total: 100, cache: 0, processed: 100 } }, { timings: { predicted_n: 10 } }, { timings: { predicted_n: 50 } }]) {
      P.compactNews(c, n, 1000);
      ok("progress only goes up", P.compactShare(c) >= last, [last, P.compactShare(c)]);
      last = P.compactShare(c);
    }
    P.compactStep(c, 1, 50, 60000);
    ok("half done after one of two", P.compactShare(c) === 0.5 && /2 of 2/.test(P.compactText(c, 60000).title) && /about 1 min left/.test(P.compactText(c, 60000).detail), P.compactText(c, 60000));
    ok("work: reading on the PC", P.workText({ phase: "reading", secs: 24, reading: { total: 9800, cache: 0, processed: 3200 } }) === "Reading the chat · 3.2k of 9.8k tokens · 24 s",
      P.workText({ phase: "reading", secs: 24, reading: { total: 9800, cache: 0, processed: 3200 } }));

    // ---- slow requests
    ok("busy: polling is quiet", !B.busyLabel("GET", "/api/status") && !B.busyLabel("GET", "/api/runs/x1") && !B.busyLabel("POST", "/api/runs/x1/beat") && !B.busyLabel("POST", "/v1/chat/completions"));
    ok("busy: saving says so", B.busyLabel("PUT", "/api/chats/c1") === "Saving this chat" && B.busyLabel("POST", "/api/anything/new") === "Saving" && B.busyLabel("GET", "/api/new") === "Loading");
    const end = B.busyStart("Testing the line");
    ok("busy: a quick one shows nothing", !document.querySelector("#busy-line:not([hidden])"));
    ok("busy: a slow one shows", await waitFor(() => /Testing the line · \d+ s/.test(document.querySelector("#busy-line:not([hidden])")?.textContent || ""), 4000));
    end();
    ok("busy: gone when it ends", !document.querySelector("#busy-line:not([hidden])"));

    // ---- the panel in the page, after an answer whose own count was the whole memory
    const full = answers("prog-full");
    full.messages.at(-1).stats = { prompt_n: 63000, cache_n: 2000, predicted_n: 536 };
    app.openChat(full);
    if (!panel()) drop.click();
    await waitFor(panel);
    addsUp("idle");
    ok("idle: says it's the next message", /next message/.test(panel().textContent));
    ok("idle: the last answer's own size, apart", /last answer filled 65.?536/.test(panel().textContent), panel().textContent);
    // tools arrive after the chat is open: the meter and the panel follow at once (live, 2026-12-18: 60k shown over 19k of rows)
    const tools = app.toolsInfo;
    app.toolsInfo = null;
    app.updateCtx();
    addsUp("before the tools load");
    app.toolsInfo = tools;
    app.compactingChanged(app.chat);
    addsUp("after the tools loaded");
    ok("no unexplained row when idle", !panel().querySelector("[data-seg=rest]"), panel().textContent);
    ok("the meter says the same as the panel", app.ctxUsed === num(/([\d.,\s]+) of/.exec(panel().querySelector(".ctx-panel-head span").textContent)[1]), app.ctxUsed);
    document.getElementById("input").value = "some words I am typing ".repeat(20);
    app.updateCtx();
    addsUp("typing");
    document.getElementById("input").value = "";
    app.updateCtx();

    // ---- condensing: visible in the chat and the panel, moves, and Stop works
    let gate = null, aborted = 0;
    app.api.chatStream = async (body, { signal, onDelta, onProgress }) => {
      onProgress({ reading: { total: 600, cache: 0, processed: 300, ms: 1 } });
      await new Promise((res, rej) => { gate = res; signal.addEventListener("abort", () => { aborted++; rej(new DOMException("stop", "AbortError")); }); });
      onProgress({ timings: { prompt_n: 600, predicted_n: 5 } });
      onDelta({ reasoning: "", content: "- short" });
      return { finish: "stop", toolCalls: [], timings: null };
    };
    const job = C.maybeCompact(app.chat, { force: true });
    await waitFor(() => gate);
    await sleep(1200);
    const boxes = () => [...document.querySelectorAll(".compact-box")];
    ok("condensing: in the chat and in the panel", boxes().length === 2, boxes().length);
    ok("condensing: which one and how far", boxes().every((b) => /1 of 4/.test(b.textContent) && /300 of 600 tokens/.test(b.textContent)), boxes()[0]?.textContent);
    const before = boxes()[0].textContent;
    await sleep(2100);
    ok("condensing: the clock moves on its own", boxes()[0].textContent !== before, before);
    let g = gate; gate = null; g();
    await waitFor(() => gate);
    await sleep(50);
    ok("condensing: goes on to the next", /2 of 4/.test(boxes()[0].textContent), boxes()[0].textContent);
    addsUp("condensing");
    boxes()[0].querySelector("button").click();
    const n = await job;
    ok("stop: ends it, keeps what was done", n === 1 && aborted >= 1 && !C.isCompacting(app.chat), { n, aborted });
    const ev = app.chat.events.at(-1);
    ok("stop: says so", !ev.busy && /You stopped condensing/.test(ev.text) && /1 of 4 condensed/.test(ev.text), ev);
    ok("stop: nothing left looking busy", !boxes().length && !document.querySelector(".mem-event.busy"));

    // a failure is told, with the reason
    app.api.chatStream = async () => { throw new Error("engine went away"); };
    await C.maybeCompact(app.chat, { force: true });
    ok("failure: says why", app.chat.events.at(-1).kind === "error" && /engine went away/.test(app.chat.events.at(-1).text), app.chat.events.at(-1));

    // nothing got shorter: still says it ran
    app.api.chatStream = async (b, { onDelta }) => { onDelta({ content: "x".repeat(9000) }); return { finish: "stop" }; };
    await C.maybeCompact(app.chat, { force: true });
    ok("no gain: says so", /nothing got shorter/.test(app.chat.events.at(-1).text), app.chat.events.at(-1));

    // the chat is opened again meanwhile (a fresh copy): the result lands in the open copy
    const two = answers("prog-two");
    app.openChat(two);
    gate = null;
    app.api.chatStream = async (b, { onDelta }) => { await new Promise((r) => { gate = r; }); onDelta({ content: "- short" }); return { finish: "stop" }; };
    const j2 = C.maybeCompact(two, { force: true });
    await waitFor(() => gate);
    app.openChat(structuredClone(two));
    ok("reopened: still shown as running", boxes().length >= 1);
    for (let i = 0; i < 4; i++) { await waitFor(() => gate); g = gate; gate = null; g(); await sleep(30); }
    await j2;
    ok("reopened: the open copy has the short versions", app.chat !== two && app.chat.messages.filter((m) => m.condensed?.text).length === 4, app.chat.messages.map((m) => !!m.condensed));
    ok("reopened: the line ends", !app.chat.events.some((e) => e.busy));

    // closed in the middle: not busy for ever
    const old = answers("prog-old");
    old.events = [{ id: "evold", at: Date.now(), kind: "condense", after: old.messages.at(-1).id, busy: true, text: "Condensing older messages · 2 of 5…" }];
    app.openChat(old);
    ok("page closed meanwhile: says interrupted", /interrupted/.test(document.getElementById("evold")?.textContent || "") && !document.querySelector(".mem-event.busy"));

    // a new message makes condensing give way, and what was done is kept
    const three = answers("prog-three");
    app.openChat(three);
    app.api.chatStream = async (b, { signal, onDelta }) => {
      if (/^You shorten/.test(b.messages[0].content)) return new Promise((_, rej) => signal.addEventListener("abort", () => rej(new DOMException("stop", "AbortError"))));
      onDelta({ content: "Hi." });
      return { finish: "stop", toolCalls: [], timings: null };
    };
    const j3 = C.maybeCompact(three, { force: true });
    await sleep(100);
    await C.send("Hello?");
    await j3;
    // reading reports carry timings too (b13132, predicted_n 0): they must not end "Reading" (live, 2026-12-18)
    const four = answers("prog-four", 1);
    app.openChat(four);
    let go = null;
    app.api.chatStream = async (b, { onDelta, onProgress }) => {
      onProgress({ reading: { total: 6000, cache: 0, processed: 2048, ms: 1 } });
      onProgress({ timings: { prompt_n: 2048, cache_n: 0, predicted_n: 0 } });
      await new Promise((r) => { go = r; });
      onProgress({ timings: { prompt_n: 6000, cache_n: 0, predicted_n: 1 } });
      onDelta({ content: "Read." });
      return { finish: "stop", toolCalls: [], timings: null };
    };
    const j4 = C.send("Read this.");
    await waitFor(() => go);
    await sleep(400);
    const wait = document.querySelector("#thread .waiting")?.textContent || "", meter = document.getElementById("ctx-text").textContent;
    ok("reading: says how far", /Reading the chat · 2\.0k of 6\.0k tokens/.test(wait) && /^reading/.test(meter), { wait, meter });
    go();
    await j4;
    ok("sending: condensing gives way", three.events.some((e) => /made way for your new message/.test(e.text)) && three.messages.at(-1).content === "Hi.", three.events);
  } catch (e) {
    fails.push(`threw: ${e.stack || e}`);
  } finally {
    Object.assign(app.api, { chatStream: saved.chatStream });
    if (panel()) drop.click();
  }
  return fails;
}
