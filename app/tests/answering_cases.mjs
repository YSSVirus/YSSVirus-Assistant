// The beat a page sends while it works on an answer (web/js/answering.js). In the browser at /web/?demo:
//   (await import("/tests/answering_cases.mjs")).runCases()
import { answering } from "/web/js/answering.js";
import { Api } from "/web/js/api.js";
import { busyLabel } from "/web/js/busy.js";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export async function runCases() {
  const out = [];
  const ok = (name, pass, got) => out.push({ name, pass: !!pass, ...(pass ? {} : { got }) });
  let seen = [];
  const api = { async answering(on) { await sleep(on ? 15 : 1); seen.push(on); } };

  let over = answering(api, 40);
  await sleep(110);
  ok("beats again and again", seen.length >= 2 && seen.every((x) => x === true), seen);
  await over();
  ok("ends with no, after every yes", seen.at(-1) === false && seen.filter((x) => !x).length === 1, seen);
  const n = seen.length;
  await over();
  await sleep(80);
  ok("ending twice is harmless and the beat has stopped", seen.length === n, seen);

  seen = [];
  const a = answering(api, 1000), b = answering(api, 1000);
  await a();
  ok("two at once: still answering after the first ends", !seen.includes(false), seen);
  await b();
  ok("two at once: over after the second", seen.at(-1) === false, seen);

  seen = [];
  const bad = { async answering() { seen.push(1); throw new Error("offline"); } };
  over = answering(bad, 20);
  await sleep(70);
  await over();
  ok("a server that can't be reached doesn't stop the beat or throw", seen.length >= 3, seen);

  const p = new Api(), q = new Api();
  ok("every page has its own id, sent with every request", /^[0-9a-f]{24}$/.test(p.page) && p.page !== q.page
    && p.headers()["X-Page"] === p.page && p.headers(false)["X-Page"] === p.page, [p.page, q.page]);
  ok("a slow beat shows no line", busyLabel("POST", "/api/answering") === "");
  const calls = [];
  p.req = (m, path, body) => calls.push([m, path, body]);
  p.status({ switchId: "s1" }); p.status(); p.cancelSwitch("s1"); p.cancelSwitch();
  ok("ask for and cancel one switch by its id", JSON.stringify(calls.map((c) => c[1])) ===
    JSON.stringify(["/api/status?switch=s1", "/api/status", "/api/profile?id=s1", "/api/profile"]), calls);
  return { passed: out.filter((x) => x.pass).length, total: out.length, failed: out.filter((x) => !x.pass) };
}
