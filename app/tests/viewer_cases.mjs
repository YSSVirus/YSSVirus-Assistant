// Cases for v56: the phone (or another device) watching an answer that runs on the AI PC draws it like one written
// here. The live thinking box follows Settings -> reasoning ("collapse", "show", "hide"), it is updated in place (not
// rebuilt every poll), and the person's own open/closed toggle survives the polls. Browser only: open the app (/?demo),
// import this file and chat.js, and call `await runCases(chatModule, window.__app)` ([] = all passed).

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const waitFor = async (cond, ms = 4000) => {
  const end = Date.now() + ms;
  while (!cond()) { if (Date.now() > end) return false; await sleep(20); }
  return true;
};

export async function runCases(C, app) {
  const fails = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}${got === undefined ? "" : `: got ${JSON.stringify(got)?.slice(0, 300)}`}`); };
  // v84: a whole new version of a file is not its next part (the same cases as SecondVersion in test_boxtools.py)
  const start = "<?xml version='1.0'?>\n<svg xmlns='http://www.w3.org/2000/svg' width='800' height='600'>\n<title>House</title>\n";
  const old = start + "<circle/>".repeat(30);
  ok("new version", C.newVersion(old, start + "<rect/>".repeat(30)) === true);
  for (const part of ["<path/>".repeat(40), start, "short", undefined]) ok("next part", C.newVersion(old, part) === false, part);
  ok("nothing written before", C.newVersion(null, old) === false);
  const saved = { runsFor: app.api.runsFor, runGet: app.api.runGet, getChat: app.api.getChat, runs: app.status?.runs };
  try {
    for (const mode of ["collapse", "show", "hide"]) {
      const chat = { id: `viewer-${mode}`, version: 1, title: "watch", created: Date.now(), updated: Date.now(),
        settings: { ...(app.chat?.settings || {}), reasoning: mode },
        messages: [{ id: "u1", role: "user", content: "Job.", created: Date.now() }, { id: "a1", role: "assistant", content: "", created: Date.now() }] };
      app.openChat(chat);
      const started = Date.now();
      let view = { id: `rv-${mode}`, chat_id: chat.id, msg_id: "a1", state: "running", steer: [], steer_seen: 0,
        live: { m: { content: "", reasoning: "First I look at the folder. ", rounds: [], started }, phase: "thinking" } };
      let polls = 0;
      app.status.runs = true;
      app.api.runsFor = async () => ({ runs: [view] });
      app.api.runGet = async () => { polls++; return JSON.parse(JSON.stringify(view)); };
      app.api.getChat = async () => JSON.parse(JSON.stringify(chat));
      await C.attachRuns(app.chat);
      const next = async () => { const p = polls; await waitFor(() => polls > p + 0 && polls >= p + 1); await sleep(30); };
      await next();
      const box = () => document.querySelector("#thread .msg.remote details.think");
      const first = box();
      const status = () => document.querySelector("#thread .msg.remote .remote-status");
      ok(`${mode}: the status line is there, under the live view`, !!status() && status() === status().parentElement.lastElementChild);
      if (mode === "hide") {
        ok("hide: no thinking box", !first);
      } else {
        ok(`${mode}: live thinking box, open`, first?.open === true && first.classList.contains("live"), first?.outerHTML?.slice(0, 200));
        ok(`${mode}: says Thinking`, /Thinking/.test(first?.querySelector("summary")?.textContent || ""));
      }
      // poll 2: more thinking
      view.live.m.reasoning += "Then I read each file and note what it does. ";
      await next();
      if (mode !== "hide") {
        ok(`${mode}: the same box, updated in place`, box() === first);
        ok(`${mode}: the text grows`, box()?.querySelector(".think-text").textContent.includes("note what it does"));
        // the person closes it: the next poll must not open it again
        box().open = false;
      }
      // poll 3: still thinking
      view.live.m.reasoning += "Then I write the summary. ";
      await next();
      if (mode !== "hide") {
        ok(`${mode}: your toggle survives a poll`, box() === first && box().open === false, box()?.open);
        box().open = true; // open again to see what the setting does when the answer text starts
      }
      // poll 4: the answer text starts
      view.live.m.content = "Here is the **summary**";
      view.live.m.think_ms = 4200;
      view.live.phase = "writing";
      await next();
      const b = box();
      if (mode === "collapse") ok("collapse: closes once the text starts", b && !b.open && !b.classList.contains("live"), b?.open);
      if (mode === "show") ok("show: stays open", b && b.open && !b.classList.contains("live"), b?.open);
      if (mode === "hide") ok("hide: still no thinking box", !b);
      if (b) ok(`${mode}: says how long it thought`, /Thought for 4 s/.test(b.querySelector("summary").textContent), b.querySelector("summary").textContent);
      ok(`${mode}: the text shows as it streams`, /summary/.test(document.querySelector("#thread .msg.remote .cur .body")?.textContent || ""));
      // a finished round arrives; the person opened its action card: it stays open on the next poll
      view.live.m.rounds = [{ content: "Looking.", calls: [{ id: "k1", name: "list_dir", arguments: "{\"path\":\"C:\\\\x\"}", status: "ok", output: "a\nb", ms: 5 }], at: started, ms: 900 }];
      view.live.m.content = "";
      view.live.m.reasoning = "";
      view.live.phase = "waiting";
      await next();
      const card = document.querySelector("#thread .msg.remote .rounds .tool");
      ok(`${mode}: the finished round is drawn`, !!card);
      card?.querySelector(".tool-head")?.click();
      ok(`${mode}: card opened`, card?.dataset.open === "true");
      view.live.m.rounds[0].steer = [{ text: "also this", at: Date.now() }]; // the round changes: it is redrawn
      await next();
      const card2 = document.querySelector("#thread .msg.remote .rounds .tool");
      ok(`${mode}: an open card stays open when its round is redrawn`, card2?.dataset.open === "true", card2?.dataset.open);
      ok(`${mode}: the note shows`, !!document.querySelector("#thread .msg.remote .steer-note"));
      // end
      view = { ...view, state: "done" };
      await waitFor(() => !C.canSteer(), 3000);
    }
  } catch (e) {
    fails.push(`threw: ${e.stack || e}`);
  } finally {
    Object.assign(app.api, { runsFor: saved.runsFor, runGet: saved.runGet, getChat: saved.getChat });
    if (app.status) app.status.runs = saved.runs;
  }
  return fails;
}
