// Switching to another profile: what the person is told first, and when their own answer stops (web/js/main.js).
// In the browser at /web/?demo, tab in front:  (await import("/tests/switch_cases.mjs")).runCases()
import { switchText } from "/web/js/settings/resources.js";
import { isStreaming, stop } from "/web/js/chat.js";

const wait = async (fn, ms = 6000) => { for (const t = Date.now(); Date.now() - t < ms;) { if (fn()) return true; await new Promise((r) => setTimeout(r, 40)); } return false; };

export async function runCases() {
  const out = [];
  const ok = (name, pass, got) => out.push({ name, pass: !!pass, ...(pass ? {} : { got }) });
  const has = (t, ...xs) => xs.every((x) => t.includes(x));
  const m = { model: "big", vision: true, reload: true };
  let t = switchText({ ...m, why: "a Lab test run is going", mine: true });
  ok("says that it waits, for what, and that the own answer goes on till then", has(t, "big (with vision)", "wait first: a Lab test run is going", "cancel", "stops only when"), t);
  t = switchText({ ...m, why: null, mine: false });
  ok("free now: it may still wait", has(t, "If someone else's answer or a test run") && !t.includes("our answer") && !t.includes("null"), t);
  t = switchText({ ...m, reload: false, why: null, mine: true });
  ok("nothing to load: only the own answer", t === "Your answer that is being written now will stop.", t);

  const app = window.__app, api = app.api, sent = [];
  const real = { status: api.status, checkSwitch: api.checkSwitch, switchProfile: api.switchProfile };
  let sw = null;
  const cur = app.status.engine.profile;
  const name = Object.keys(app.profiles.profiles).find((n) => n !== cur && app.profiles.profiles[n].model !== app.status.engine.model);
  api.status = async function (...a) { return { ...(await real.status.apply(api, a)), switch: sw }; };
  api.checkSwitch = async () => ({ ok: true, reload: true, why: "an answer is going on another page" });
  api.switchProfile = async (n, o) => { sent.push([n, o]); sw = { id: "s9", state: "waiting", kind: "profile", profile: n, why: "an answer is going on another page", since: Date.now() / 1000, mine: true, only: null }; return { ok: true, waiting: true, id: "s9" }; };
  const banner = () => document.querySelector("#banner").textContent;
  const say = async (text) => {
    const box = document.querySelector("#input");
    box.value = text;
    box.dispatchEvent(new Event("input", { bubbles: true }));
    document.querySelector("#send").click();
    return wait(isStreaming);
  };
  try {
    ok("an answer is being written", await say("tell me a long story"));
    const done = app.switchProfile(name);
    const dlg = await wait(() => document.querySelector("dialog[open]"));
    const d = document.querySelector("dialog[open]");
    ok("the question says what it waits for", dlg && has(d.textContent, "another page", "goes on meanwhile"), d?.textContent);
    ok("nothing stopped or sent while it asks", isStreaming() && !sent.length);
    [...d.querySelectorAll("button")].find((b) => b.textContent === "Switch").click();
    await done;
    ok("always sent with wait", JSON.stringify(sent) === JSON.stringify([[name, { wait: true }]]), sent);
    ok("someone else is in the way: the own answer goes on", isStreaming());
    ok("and the page shows what it waits for", has(banner(), name, "another page", "Cancel"), banner());
    sw = { ...sw, only: "own", why: "your own answer is still going" };
    await app.pollStatus();
    ok("only the own answer is left: now it stops", await wait(() => !isStreaming(), 3000));
    ok("a later answer isn't stopped for it", await say("and another one") && (await app.pollStatus(), isStreaming()));
  } finally {
    if (isStreaming()) stop();
    Object.assign(api, real);
    sw = null;
    await app.pollStatus();
  }
  return { passed: out.filter((x) => x.pass).length, total: out.length, failed: out.filter((x) => !x.pass) };
}
