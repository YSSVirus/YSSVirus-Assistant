// The resources screen, the menu items and what they say (web/js/settings/resources.js). In the browser at /web/?demo:
//   (await import("/tests/resources_cases.mjs")).runCases()
import * as R from "/web/js/settings/resources.js";
import { h } from "/web/js/ui.js";

const S = { gpu: "fill", layers: 0, free_gb: 1, context: 0, threads: 0, cores: 6, priority: "below", idle: -1 };
const wait = async (fn, ms = 3000) => { for (const t = Date.now(); Date.now() - t < ms;) { if (fn()) return true; await new Promise((r) => setTimeout(r, 30)); } return false; };

export async function runCases() {
  const out = [];
  const ok = (name, pass, got) => out.push({ name, pass: !!pass, ...(pass ? {} : { got }) });
  const has = (t, ...xs) => xs.every((x) => t.includes(x));

  let t = R.settingsText(S, 8);
  ok("a profile in one line", has(t, "keeps 1 GB free", "6 of 8 processor cores", "below normal priority") && !t.includes("idle"), t);
  t = R.settingsText({ ...S, gpu: "none", cores: 0, idle: 0, context: 32768, threads: 1 }, 8);
  ok("every setting that is set is named", has(t, "doesn't use the graphics card", "32,768", "all processor cores", "1 thread ", "never unloaded"), t);
  ok("as now", R.settingsText(null).includes("nothing changed"));

  const e = { moe: true, on_gpu: 0, layers: 40, gpu: true, context: 65536, cores: 8, priority: null, threads: 4, loads: 3, load_seconds: 95 };
  t = JSON.stringify(R.gotRows(e));
  ok("what the engine got", has(t, "0 of 40 expert layers", "65,536", "3 tries", "not changed"), t);
  ok("nothing loaded: no rows", R.gotRows(null).length === 0);
  t = R.shortText({ ...e, free_mb: 512, short_mb: 512, suggest_context: 28672 });
  ok("too little memory: how much, and what would fit", has(t, "0.5 GB is free", "28,672", "Nothing was made smaller"), t);
  ok("enough memory: nothing to say", R.shortText(e) === "");

  const now = 1000_000;
  const st = { switch: { id: "s1", state: "waiting", kind: "profile", profile: "code", why: "an answer is being written", since: 940, mine: true },
    switch_queue: [{ id: "s1", kind: "profile", profile: "code", person: "you", why: "x", by: "ann", since: 940 },
      { id: "s2", kind: "profile", profile: "max", person: "bob", why: "an answer is being written", by: "ann", since: 880 }],
    resources: { active: "auto", label: "Light", why: "you're using the PC", choices: [{ name: "as-now", label: "As now" }, { name: "auto", label: "Auto" }],
      waiting: { id: "s3", label: "Full", state: "waiting", why: "a test run is going", since: 990 } } };
  let w = R.waits(st, now);
  ok("each waiting change once, with why, who and how long", w.length === 3 && has(w[0].text, "code", "being written", "ann", "1 min") && has(w[2].text, "bob", "max", "2 min"), w);
  ok("mine first, others can be applied", w[0].mine && w[0].now && !w[2].mine && w[2].now && w[1].kind === "resources" && !w[1].now && !w[1].mine, w);
  w = R.waits({ switch: { ...st.switch, id: "s3", kind: "resources" }, resources: st.resources }, now);
  ok("a resource change of my own is mine, said once", w.length === 1 && w[0].mine && w[0].kind === "resources", w);
  w = R.waits({ ...st, switch_queue: null, resources: null }, now);
  ok("a user sees their own only, without the name", w.length === 1 && !w[0].text.includes("ann") && !w[0].now, w);
  t = R.restoreText({ profile: "chat", why: "an answer is being written", since: 880 }, now);
  ok("the end of a test run: what it waits for and how long", has(t, "tests are done", "chat", "an answer is being written", "2 min"), t);
  ok("nothing waits", R.waits({}, now).length === 0 && R.waits(null).length === 0);

  let items = R.resourceItems(st, true);
  const labels = items.map((i) => i.label || i.header || i);
  ok("menu: cancel, apply now, profiles", has(labels.join("|"), "Waiting|Cancel|Apply now", "PC resources|As now|Auto"), labels);
  ok("menu: the active one is marked and explained", items.at(-1).checked && has(items.at(-1).sub, "Light", "using the PC"), items.at(-1));
  items = R.resourceItems({ ...st, switch_queue: null, resources: { ...st.resources, waiting: null } }, false);
  ok("menu: a user can cancel their own switch and change nothing else", items.filter((i) => i.onClick).map((i) => i.label).join() === "Cancel", items);
  ok("menu: not for another PC's AI", !R.resourceItems({ ...st, relay: { url: "http://x" } }, true).some((i) => i.header === "PC resources"));
  ok("only what was changed is saved", JSON.stringify(R.changes(S, { free_gb: 1, cores: 4 })) === '{"cores":4}');

  // the screen, with a stand-in server
  const sent = [];
  const view = { active: "balanced", name: "balanced", label: "Balanced", why: "", choices: [], waiting: null, error: { message: "The model didn't load with Full: <b>x</b>" },
    profiles: [{ name: "balanced", label: "Balanced", builtin: true, changed: ["cores"], settings: S, defaults: S }, { name: "mine", label: "<i>Mine</i>", builtin: false, changed: [], settings: S, defaults: S }],
    auto: { away: "balanced", using: "as-now", away_minutes: 10, games: true }, limits: { cpus: 8, context: 65536, threads: 4, idle: 30, layers: 40, native: true },
    live: { gpu: null, ram_total: 46, ram_free: 20 }, engine: { ...e, resources: { name: "balanced" }, free_mb: 512, short_mb: 512, suggest_context: 28672 }, loading: null, lab: false };
  const app = { status: { auth: { user: { role: "admin" } }, engine: { state: "ready" } }, async pollStatus() {},
    api: { async resources(b) { sent.push(b); return b.do === "view" ? structuredClone(view) : { ok: true, waiting: false }; } } };
  const real = window.__app;
  const box = h("div", { style: "position:fixed;left:-2000px;width:320px" });
  document.body.append(box);
  const draw = () => box.replaceChildren(...[R.resourcesSect((title, ...k) => h("section", {}, ...k), (x) => h("p", {}, x))].filter(Boolean));
  try {
    R.initResources(app, draw);
    R._set(structuredClone(view));
    R._open("balanced");
    draw();
    ok("names and errors are shown as text", !box.querySelector("i:not([style])") && !box.querySelector(".hint b") && has(box.textContent, "<i>Mine</i>", "<b>x</b>"), box.innerHTML.slice(0, 300));
    ok("no card: says so, no made-up bar", has(box.textContent, "No NVIDIA graphics card answered"));
    ok("nothing prints null", !/\bnull\b|undefined|NaN|\[object/.test(box.textContent), box.textContent);
    ok("the right settings: no notice", !box.textContent.includes("Load it with these"));
    R._set({ ...structuredClone(view), other: true });
    draw();
    ok("other settings than chosen: says so, with a way out", has(box.textContent, "still has other settings", "Load it with these"));
    R._set(structuredClone(view));
    R._open("balanced");
    draw();
    const cores = box.querySelector("#f-res-cores");
    cores.value = 3;
    cores.dispatchEvent(new Event("input"));
    draw(); // a status poll
    ok("what was moved stays when the drawer is drawn again", box.querySelector("#f-res-cores").value === "3");
    const save = [...box.querySelectorAll("button")].find((b) => b.textContent.startsWith("Save 1"));
    ok("counts the changes", !!save && !box.textContent.includes("Saving reloads"), save?.textContent);
    save.click();
    ok("sends only the change", await wait(() => sent.some((b) => b.do === "save")) && JSON.stringify(sent.find((b) => b.do === "save")) === '{"do":"save","name":"balanced","values":{"cores":3}}', sent);
    await wait(() => sent.some((b) => b.do === "view"));
    await wait(() => [...box.querySelectorAll("button")].some((b) => b.textContent === "Saved"));
    [...box.querySelectorAll("button")].find((b) => b.textContent.includes("28,672")).click();
    ok("the smaller chat memory is only taken when pressed", await wait(() => sent.some((b) => b.values?.context === 28672)), sent);
    await wait(() => !box.textContent.includes("Saving…"));
    ok("every control has a name", [...box.querySelectorAll("select,input")].every((x) => x.labels?.length), 0);
    ok("fits a narrow phone", box.scrollWidth <= 321, box.scrollWidth);
    app.status.auth.user.role = "user";
    draw();
    ok("a normal user has no such section", box.childElementCount === 0);
  } finally {
    box.remove();
    R._set(null);
    if (real) R.initResources(real, () => import("/web/js/settings.js").then((m) => m.refreshDrawer()));
  }
  return { passed: out.filter((x) => x.pass).length, total: out.length, failed: out.filter((x) => !x.pass) };
}
