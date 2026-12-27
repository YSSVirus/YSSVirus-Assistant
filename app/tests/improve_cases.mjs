// "Improve my prompt" (web/js/improve.js) through the real message box, with a scripted engine and model queue.
// In the browser at /web/?demo: (await import("/tests/run_browser_cases.mjs")).runAll(["improve"]) → [] = passed.
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const until = async (fn, ms = 4000) => { for (const t = Date.now(); Date.now() - t < ms; await sleep(5)) { const v = fn(); if (v) return v; } return null; };
const MINE = "fix login in C:\\web\\app.js pls, port 8123,\n  keep `userId`";
const BETTER = "Please fix the login in C:\\web\\app.js. It uses port 8123. Keep `userId`.";
const reply = (text = BETTER, assumed = "- It is a web app") => `<improved>\n${text}\n</improved>\n<assumed>\n${assumed}\n</assumed>`;

export async function runCases(I, S, app) {
  const fails = [];
  const C = await import("/web/js/chat.js");
  const okIn = (name) => (label, cond, got) => { if (!cond) fails.push(`${name}: ${label}: got ${JSON.stringify(got)?.slice(0, 400)}`); };
  const $ = (s) => document.querySelector(s);
  const names = ["chatStream", "status", "switchProfile", "cancelSwitch", "answering", "chains"];
  const keep = Object.fromEntries(names.map((n) => [n, app.api[n]]));
  const was = Object.fromEntries(["status", "chat", "profiles", "pollStatus", "toolsInfo", "chainsInfo"].map((n) => [n, app[n]]));
  const times = { ...S.TIMES };
  Object.assign(S.TIMES, { poll: 8, retry: 8, offer: 1e9 });

  const run = async (name, { ai, improve = {}, on = true, queue = ["loading", "done"], text = MINE }, body) => {
    const ok = okIn(name), w = { asked: [], sent: [], switches: [], cancelled: [], beats: [] };
    const profiles = { max: { model: "A", system: "MAX" }, code: { model: "B", system: "CODE", temperature: 0.2 } };
    const load = (p) => { app.status = { ...app.status, engine: { ...app.status.engine, state: "ready", profile: p, model: profiles[p].model, n_ctx: 32768 } }; };
    load("max");
    app.profiles = { profiles, models: {}, default: "max" };
    app.pollStatus = async () => app.status;
    app.toolsInfo = null;
    app.chainsInfo = { version: 0, chains: [], calls: { on: false, profiles: [], max: 8, reload: true }, improve: { new_chats: false, mode: "show", profile: "", instructions: "", ...improve } };
    let left = [...queue], want = "";
    Object.assign(app.api, {
      answering: async (x) => { w.beats.push(x); }, chains: async () => app.chainsInfo, cancelSwitch: async (id) => { w.cancelled.push(id); },
      switchProfile: async (p, o) => { w.switches.push([p, !!o.restore]); want = p; left = [...queue]; return { waiting: true, id: `s${w.switches.length}` }; },
      status: async (o = {}) => {
        if (!o.switchId) return app.status;
        const state = left.length > 1 ? left.shift() : left[0];
        if (state === "done") load(want);
        return { ...app.status, switch: { state, why: "busy" } };
      },
      chatStream: async (b, o) => {
        const mine = /^Rewrite the message/.test(b.messages.at(-1).content);
        (mine ? w.asked : w.sent).push({ body: JSON.parse(JSON.stringify(b)), model: app.status.engine.model });
        await sleep(1);
        const r = mine ? await ai(w.asked.length, o) : "Answer.";
        if (typeof r !== "string") return r;
        o.onDelta({ reasoning: "", content: r });
        return { finish: "stop", toolCalls: [], timings: null, usage: null };
      } });
    app.openChat({ id: "improve-case", version: 1, title: "t", created: 1, updated: 1, messages: [], settings: { system: "", temperature: 0.7, top_p: 0.9, compact: false, tools: false, improve: on } });
    const box = $("#improve-box"), inp = $("#input");
    inp.value = text;
    const send = () => $("#composer").dispatchEvent(new SubmitEvent("submit", { cancelable: true, submitter: $("#send") }));
    const press = async (label) => { const b = await until(() => [...box.querySelectorAll("button")].find((x) => label.test(x.textContent))); b?.click(); return !!b; };
    const idle = () => until(() => !I.improving() && !C.isStreaming());
    const answered = () => until(() => app.chat.messages.at(-1)?.content === "Answer." && !C.isStreaming());
    try { await body({ w, ok, send, press, idle, answered, box, inp }); } catch (e) { fails.push(`${name} threw: ${e.stack || e}`); }
    if (I.improving()) { fails.push(`${name}: still open`); I.stopImproving(); }
    await idle();
    inp.value = "";
    ok("beats end", !w.beats.length || w.beats.at(-1) === false, w.beats);
  };
  const lastAsk = (w) => JSON.stringify(w.sent.at(-1)?.body.messages.at(-1).content || "");

  document.activeElement?.blur();   // the helper takes the cursor only from a neutral place; the group before may have left it on a button
  try {
    await run("show, send improved", { ai: () => reply() }, async ({ w, ok, send, press, answered, box, inp }) => {
      send();
      await until(() => box.querySelector("textarea"));
      ok("nothing sent yet, the message is still in the box", !w.sent.length && inp.value === MINE);
      ok("the cursor is in it, and it says it can be changed", document.activeElement === box.querySelector("textarea") && /change anything/.test(box.textContent), document.activeElement?.className);
      ok("shows both, and what it assumed", box.textContent.includes("pls") && box.querySelector("textarea").value === BETTER && /It is a web app/.test(box.textContent), box.textContent);
      box.querySelector("textarea").value = `${BETTER} Thanks.`;
      await press(/Send improved/);
      ok("answered", await answered());
      const u = app.chat.messages[0];
      ok("my words stay the message", u.content === MINE && u.improved.text === `${BETTER} Thanks.`, u);
      ok("the AI got the improved one, with the change", lastAsk(w).includes("Thanks.") && !lastAsk(w).includes("pls"), lastAsk(w));
      const shown = () => [...document.querySelectorAll("#thread .msg.user .which, #thread .msg.user .bubble")].map((x) => x.textContent);
      ok("in the chat: improved first, the original under it, both labelled", JSON.stringify(shown()) === JSON.stringify(["Improved · what the AI got", `${BETTER} Thanks.`, "Original · what you wrote", MINE]), shown());
      // edited after sending: the improved one, and the original stays
      const edit = () => { $("#thread .msg.user [data-act=edit]").click(); return $("#thread .edit-box textarea"); };
      const sendEdit = async () => { const n = w.sent.length; [...document.querySelectorAll("#thread .edit-box button")].find((b) => b.textContent === "Send").click(); await until(() => w.sent.length > n); await answered(); };
      let ta = edit();
      ok("Edit opens the improved one", ta.value === `${BETTER} Thanks.`, ta.value);
      ta.value = `${BETTER} In blue.`;
      await sendEdit();
      ok("the changed improved one goes, my words stay", lastAsk(w).includes("In blue.") && app.chat.messages[0].content === MINE && shown()[1] === `${BETTER} In blue.` && shown()[3] === MINE, shown());
      ta = edit();
      const tab = (v) => $(`#thread .edit-which [data-v=${v}]`).click();
      ta.value = "half";
      tab("original");
      ok("the other version can be edited instead", ta.value === MINE);
      tab("improved");
      ok("what was typed is kept while switching", ta.value === "half");
      tab("original");
      ta.value = "just do it";
      await sendEdit();
      ok("then only that one is left", lastAsk(w).includes("just do it") && !app.chat.messages[0].improved && JSON.stringify(shown()) === '["just do it"]', shown());
      ok("box empty and closed", !inp.value && box.hidden);
    });
    await run("send original", { ai: () => reply() }, async ({ w, ok, send, press, answered }) => {
      send();
      await press(/Send original/);
      await answered();
      ok("as written", lastAsk(w).includes("pls") && !app.chat.messages[0].improved && app.chat.messages[0].content === MINE);
    });
    await run("try again", { ai: (n) => reply(`Version ${n} C:\\web\\app.js 8123 userId`) }, async ({ w, ok, send, press, answered }) => {
      send();
      await press(/Try again/);
      await until(() => w.asked.length === 2);
      await press(/Send improved/);
      await answered();
      ok("the second one", app.chat.messages[0].improved?.text.startsWith("Version 2"), app.chat.messages[0]);
    });
    await run("straight", { ai: () => reply(), improve: { mode: "straight" } }, async ({ ok, send, answered }) => {
      send();
      ok("sent by itself, original kept", await answered() && app.chat.messages[0].improved.text === BETTER && app.chat.messages[0].content === MINE);
    });
    await run("no usable result, even when it sends straight on", { ai: () => "Sure! Here is the login code…", improve: { mode: "straight" } }, async ({ w, ok, send, press, idle, inp, box }) => {
      send();
      await until(() => /couldn't be improved/.test(box.textContent));
      ok("not sent, still in the box", !w.sent.length && inp.value === MINE);
      await press(/Close/);
      await idle();
      ok("still there after closing", inp.value === MINE && !app.chat.messages.length && !inp.readOnly);
    });
    await run("fails", { ai: () => { throw new Error("engine went away"); } }, async ({ ok, send, press, answered }) => {
      send();
      await press(/Send original/);
      ok("the original can go", await answered() && app.chat.messages[0].content === MINE && !app.chat.messages[0].improved);
    });
    await run("cut at the limit", { ai: (n, o) => { o.onDelta({ content: "<improved>half</improved>" }); return { finish: "length", toolCalls: [] }; } }, async ({ w, ok, send, press, box }) => {
      send();
      ok("half isn't offered", await until(() => /too long/.test(box.textContent)) && !box.querySelector("textarea"));
      await press(/Close/);
      ok("nothing sent", !w.sent.length);
    });
    await run("Stop", { ai: (n, o) => new Promise((_, no) => { const end = () => no(new DOMException("stopped", "AbortError")); if (o.signal.aborted) end(); o.signal.addEventListener("abort", end); }) }, async ({ w, ok, send, press, idle, inp }) => {
      send();
      await until(() => w.asked.length);
      await press(/^Stop/);
      await idle();
      ok("the message is still in the box", inp.value === MINE && !w.sent.length && !app.chat.messages.length);
    });
    await run("another profile", { ai: () => reply(), improve: { profile: "code", mode: "straight" } }, async ({ w, ok, send, answered }) => {
      send();
      await answered();
      ok("improved by it, answered by the first", w.asked[0].model === "B" && w.sent[0].model === "A", [w.asked[0]?.model, w.sent[0]?.model]);
      ok("its own settings", w.asked[0].body.temperature === 0.2 && w.switches.map((x) => x[0]).join() === "code,max", w.switches);
    });
    await run("Stop while its model waits", { ai: () => reply(), improve: { profile: "code" }, queue: ["waiting"] }, async ({ w, ok, send, press, idle, inp, box }) => {
      send();
      ok("says what it waits for", await until(() => /Waiting to load code: busy/.test(box.textContent)));
      await press(/^Stop/);
      await idle();
      ok("taken back, first profile again, message kept", w.cancelled.length === 1 && w.switches.at(-1)[0] === "max" && w.switches.at(-1)[1] && inp.value === MINE, [w.cancelled, w.switches]);
    });
    await run("the page closes", { ai: (n, o) => new Promise((_, no) => { const end = () => no(new DOMException("stopped", "AbortError")); if (o.signal.aborted) end(); o.signal.addEventListener("abort", end); }) }, async ({ w, ok, send, press, idle }) => {
      send();
      await until(() => w.asked.length);
      const before = w.beats.length;
      dispatchEvent(new Event("pagehide"));
      ok("says it's over", w.beats.length === before + 1 && w.beats.at(-1) === false, w.beats);
      await press(/^Stop/);
      await idle();
    });
    for (const mode of ["show", "failed", "working"]) {
      const slow = (n, o) => new Promise((_, no) => { const end = () => no(new DOMException("stopped", "AbortError")); if (o.signal.aborted) end(); o.signal.addEventListener("abort", end); });
      await run(`another chat is opened (${mode})`, { ai: mode === "working" ? slow : () => (mode === "show" ? reply() : "no form") }, async ({ w, ok, send, box, inp }) => {
        const first = app.chat;
        send();
        await until(() => (mode === "show" ? box.querySelector("textarea") : mode === "failed" ? /couldn't be improved/.test(box.textContent) : w.asked.length));
        app.openChat({ id: "improve-other", version: 1, title: "o", created: 1, updated: 1, messages: [], settings: { improve: false, tools: false, compact: false } });
        ok("its box is free, the card is gone", await until(() => !inp.readOnly && !I.improving() && box.hidden, 1500), [inp.readOnly, I.improving(), box.hidden]);
        inp.value = "";
        app.openChat(first);
        ok("nothing sent, the message waits in the first chat", inp.value === MINE && !w.sent.length && !first.messages.length, [inp.value, w.sent.length]);
      });
    }
    await run("right after a chain", { ai: () => reply(), improve: { mode: "straight" } }, async ({ w, ok, send, answered }) => {
      app.status = { ...app.status, back_to: "max", engine: { ...app.status.engine, profile: "code", model: "B" } }; // the chain's model is still in
      send();
      await answered();
      ok("improved and answered by the person's own profile", w.asked[0].model === "A" && w.sent[0].model === "A", [w.asked[0]?.model, w.sent[0]?.model]);
    });
    for (const [says, on, asked] of [["off", true, 0], ["on", false, 1], ["chat", true, 1], ["chat", false, 0]]) {
      await run(`the chain says ${says}, the chat ${on}`, { ai: () => reply(), improve: { mode: "straight" }, on }, async ({ w, ok, send, answered }) => {
        const step = { id: "a", name: "Only", on: true, kind: "work", profile: "max", instructions: "x", tools: "none", gets: { request: true }, found: "fix", rounds: 0, fixer: "" };
        app.chainsInfo.chains = [{ id: "c9", name: "Mine", on: true, improve: says, steps: [step] }];
        app.chat.settings.chain = "c9";
        send();
        await answered();
        ok(asked ? "improved first" : "sent as written", w.asked.length === asked && lastAsk(w).includes("pls") === !asked, [w.asked.length, lastAsk(w)]);
      });
    }
    await run("off", { ai: () => reply(), on: false }, async ({ w, ok, send, answered }) => {
      send();
      await answered();
      ok("sent as written, no question asked", !w.asked.length && lastAsk(w).includes("pls"));
    });
  } finally {
    Object.assign(S.TIMES, times);
    Object.assign(app.api, keep);
    const { chat, ...rest } = was;
    Object.assign(app, rest);
    app.openChat(chat);
  }

  const ok = okIn("rules");
  const { h, chipText } = await import("/web/js/ui.js");
  const chip = h("div.chip", {}, chipText("a long name.txt", "1 KB")), name = chip.querySelector("button");
  name.click();
  ok("a tap shows the whole name", chip.classList.contains("full") && name.getAttribute("aria-expanded") === "true" && name.title === "a long name.txt");
  name.click();
  ok("and folds it again", !chip.classList.contains("full") && name.getAttribute("aria-expanded") === "false");
  ok("assumed: none", I.parseImproved(reply("x", "nothing"))?.assumed.length === 0);
  ok("not in the form", I.parseImproved("<improved></improved>") === null && I.parseImproved("hello") === null);
  ok("what got lost", I.lostParts(MINE, "Fix the login, port 8123").join() === "C:\\web\\app.js,userId", I.lostParts(MINE, "Fix the login, port 8123"));
  ok("nothing lost", I.lostParts(MINE, BETTER).length === 0, I.lostParts(MINE, BETTER));
  ok("the message is marked and whole", I.improveRequest(MINE).messages[1].content.includes(`<message>\n${MINE}\n</message>`));
  const short = I.improveRequest("make me a snake game"), rules = short.messages[0].content;
  ok("told to expand, never to keep it short", /several times as long/.test(rules) && !/as short as|nearly as it is/.test(rules), rules);
  ok("told not to make things up", /Never make up facts/.test(rules));
  ok("room for a long version of a short message, and a limit for a long one", short.max_tokens >= 2500 && I.improveRequest("x".repeat(90000)).max_tokens === 6000, short.max_tokens);
  ok("own instructions replace the built-in ones", !/expert prompt writer/.test(I.improveRequest("x", { instructions: "Be brief." }).messages[0].content));
  ok("own instructions keep the form", /<improved>/.test(I.improveRequest("x", { instructions: "Be brief." }).messages[0].content));
  return fails;
}
