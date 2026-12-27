// Cases for v83: was what the AI changed really tried (checked.js)? The shared cases run in test_checked.py too. Then the real
// answer loop with a scripted engine: asked once, an exact continuation, the label when it stays untried, and the switch.
export async function runCases(K, C, app) {
  const fails = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}${got === undefined ? "" : `: got ${JSON.stringify(got)?.slice(0, 500)}`}`); };
  const cases = await (await fetch("/tests/checked_cases.json", { cache: "no-store" })).json();
  for (const c of cases) {
    const left = K.untried(c.rounds);
    ok(c.name, JSON.stringify(left?.files ?? null) === JSON.stringify(c.files) && (left?.why ?? "") === c.why, left);
    ok(`${c.name}: the note`, K.checkNote(left, ["run_app", "browser", "run_sandboxed"]) === c.note_full, K.checkNote(left, ["run_app", "browser", "run_sandboxed"]));
    ok(`${c.name}: the Lab's note`, K.checkNote(left, ["run_command", "read_file"]) === c.note_box);
  }
  ok("no tool to try it with: no note", K.checkNote(K.untried(cases[2].rounds), ["write_file"]) === "");

  const saved = { chatStream: app.api.chatStream, checkTool: app.api.checkTool, runTool: app.api.runTool, chat: app.chat };
  let bodies = [];
  const engine = (steps) => {
    bodies = [];
    let i = 0;
    app.api.chatStream = async (body, o) => {
      bodies.push(JSON.parse(JSON.stringify(body)));
      const s = steps[Math.min(i++, steps.length - 1)];
      if (typeof s === "string") { o.onDelta({ reasoning: "", content: s }); return { finish: "stop", toolCalls: [], cut: null, timings: null, usage: null }; }
      return { finish: "tool_calls", toolCalls: [{ id: `call_${i}`, name: s[0], arguments: JSON.stringify(s[1]) }], cut: null, timings: null, usage: null };
    };
  };
  app.api.checkTool = async () => ({ risk: "low", risky: false, ask: false, reasons: [] });
  let out = {};
  app.api.runTool = async (b) => ({ ok: true, output: out[b.name] || "done", ms: 5 });
  const say = async (id, settings) => {
    app.openChat({ id, version: 1, title: "checked case", created: Date.now(), updated: Date.now(), messages: [],
      settings: { ...(saved.chat?.settings || {}), tools: true, ...settings } });
    await C.send("Fix it");
    return app.chat.messages.at(-1);
  };
  const write = ["write_file", { path: "C:\\p\\calc.py", content: "x" }];
  const run = ["run_sandboxed", { language: "python", code: "import calc\nprint(calc.f(2))" }];
  const asked = (m) => (m.rounds || []).flatMap((r) => r.steer || []).filter((s) => s.app);
  try {
    engine([write, "Done!", run, "Done, and it gave 4."]);
    let m = await say("ckcase1", {});
    ok("it was asked once and tried it", asked(m).length === 1 && bodies.length === 4 && m.content === "Done, and it gave 4." && !m.untested, [asked(m), bodies.length, m.content, m.untested]);
    ok("the note is its own turn", bodies[2]?.messages.at(-1).role === "user" && bodies[2].messages.at(-1).content.startsWith("[Note from the app"), bodies[2]?.messages.at(-1));
    for (let i = 1; i < bodies.length; i++) {
      ok(`request ${i + 1} carries on exactly`, JSON.stringify(bodies[i].messages.slice(0, bodies[i - 1].messages.length)) === JSON.stringify(bodies[i - 1].messages));
    }
    ok("shown as the app's, not the person's", /The app asked it to try/.test(document.querySelector("#thread").textContent) && !/Your note/.test(document.querySelector("#thread").textContent));

    engine([write, "Done!", "I can't run it here."]);
    m = await say("ckcase2", {});
    ok("still untried: asked once, then labelled", asked(m).length === 1 && bodies.length === 3 && /^Not tested: calc\.py\./.test(m.untested || ""), [bodies.length, m.untested]);
    ok("the label is above the answer", (() => { const e = document.querySelector("#thread .msg.ai .untested"); return e && e === e.parentElement.firstElementChild; })());

    engine([write, "Done!"]);
    m = await say("ckcase3", { check: "off" });
    ok("switched off: not asked, still labelled", !asked(m).length && bodies.length === 2 && !!m.untested, [bodies.length, m.untested]);

    engine([write, run, "Works."]);
    m = await say("ckcase4", {});
    ok("tried by itself: nothing is added", !asked(m).length && bodies.length === 3 && !m.untested, [bodies.length, m.untested]);

    engine(["Hello."]);
    m = await say("ckcase5", {});
    ok("a plain answer: nothing", !m.rounds && !m.untested);
  } finally {
    Object.assign(app.api, { chatStream: saved.chatStream, checkTool: saved.checkTool, runTool: saved.runTool });
    if (saved.chat) app.openChat(saved.chat);
  }
  return fails;
}
