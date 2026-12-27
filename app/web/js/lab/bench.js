// Model Lab, Benchmark: choose from the ready-made tests (labpack.py) by size and category and the profiles to compare, and
// get an ordinary suite. Installing the video tools some of them need is offered here.

import { h } from "../ui.js";
import { L, api, call, reload, go, btn, many, fold } from "./common.js";
import { startRunDialog } from "./edit.js";

const st = { info: null, loading: false, level: 1, cats: new Set(), profiles: null, timer: 0, busy: false };
const ABOUT = { 1: "One to three from every category: a first impression.", 2: "A good comparison of two or three models.", 3: "All tests. Can take a day or more on a slow PC." };

/** Open this page for a question: 1 = the model in use, 2 = that one and another to compare it with. */
export function openBench(n) {
  const names = Object.keys(L.data.profiles), now = L.app.status?.engine?.profile;
  const first = names.includes(now) ? now : names[0];
  st.profiles = new Set([first, ...names.filter((x) => x !== first)].slice(0, n));
  st.level = 1;
  st.cats.clear();
  go({ tab: "bench" });
}

async function load() {
  if (st.loading) return;
  st.loading = true;
  st.info = (await call(() => api.get("/bench"))) || st.info || { categories: [], levels: {}, sources: [], kits: {} };
  st.loading = false;
  if (L.view.tab === "bench") L.draw();
}

export function benchTab() {
  if (!st.info) { load(); return h("p.hint", {}, "Loading…"); }
  const d = st.info, names = Object.keys(L.data.profiles);
  st.profiles ||= new Set(names.slice(0, 1));
  const redraw = () => L.draw(), lv = String(st.level);
  const on = d.categories.filter((c) => !st.cats.size || st.cats.has(c.id));
  const count = on.reduce((n, c) => n + c.counts[lv], 0), need = new Set(on.flatMap((c) => c.needs[lv]));
  const profiles = names.filter((p) => st.profiles.has(p));
  const toggle = (set, k, x) => { if (x) set.add(k); else set.delete(k); redraw(); };
  const ready = count && profiles.length;
  return [h("div.lab-toolbar", {}, h("h3", {}, "Benchmark")),
    h("p.hint", {}, `${d.total} ready-made tests, checked by programs that play the games, measure the drawings and try the code.`),
    h("h4", {}, "How many tests"),
    h("div.lab-cards.bench-levels", {}, Object.entries(d.levels).map(([k, name]) => h("button.lab-card", { type: "button", "aria-pressed": String(k === lv), onclick: () => { st.level = Number(k); redraw(); } },
      h("b", {}, name), h("span.hint", {}, `${many(on.reduce((n, c) => n + c.counts[k], 0), "test")}. ${ABOUT[k] || ""}`)))),
    h("h4", {}, "Test which profiles?", h("span.hint", {}, "two or more are compared")),
    h("div.bench-chips", {}, names.map((p) => chip(p, "", "", st.profiles.has(p), (x) => toggle(st.profiles, p, x)))),
    h("h4", {}, "Subjects", h("span.hint", {}, st.cats.size ? `${st.cats.size} chosen` : "all, unless you choose some"),
      st.cats.size ? btn("All again", () => { st.cats.clear(); redraw(); }) : null),
    h("div.bench-chips", {}, d.categories.map((c) => chip(c.name, c.counts[lv], c.about, st.cats.has(c.id), (x) => toggle(st.cats, c.id, x)))),
    ...["browser", "media", "cad"].filter((k) => need.has(k)).map((k) => kit(k, d.kits?.[k])),
    fold("bench:about", "What is in each category", "",
      h("dl.bench-about", {}, d.categories.flatMap((c) => [h("dt", {}, c.name), h("dd", {}, c.about)]))),
    fold("bench:sources", "Where the public questions come from", "",
      h("ul", {}, d.sources.map((s) => h("li", {}, `${s.name}, ${s.by} (${s.license}): ${s.url}`))),
      h("p.hint", {}, "Small samples. Models may have seen public questions while they were made, so compare models with each other rather than reading a score as a grade.")),
    h("div.lab-foot", {}, h("p.hint", {}, ready ? "Next you see what will run; nothing starts before you say so. Tests you changed yourself are kept as they are."
      : "Choose at least one test and one profile."),
    btn(`Continue with ${many(count, "test")} × ${many(profiles.length, "profile")}`, () => (ready && !st.busy ? make(profiles) : null), ".primary", "i-flask"))];
}

const chip = (name, count, title, on, onchange) => h("label.bench-chip", { title: title || null },
  h("input", { type: "checkbox", checked: on, onchange: (e) => onchange(e.target.checked) }), h("span", {}, name), count === "" ? null : h("span.hint", {}, count));

async function make(profiles) {
  st.busy = true;
  const r = await call(() => api.post("/bench", { level: st.level, categories: [...st.cats], profiles }));
  st.busy = false;
  if (!r?.suite) return;
  st.info = null;
  await reload();
  L.draw();
  if (L.data.can_run) startRunDialog(r.suite.id);
}

/** What a category needs that isn't installed: what is downloaded, from where, its checksums, and a button. */
function kit(what, k) {
  if (!k || k.installed) return null;
  const name = { media: "the video tools", cad: "the CAD tools" }[what] || "the isolated browser";
  if (k.busy) {
    st.timer ||= setTimeout(() => { st.timer = 0; load(); }, 2000);
    return h("p.hint", { role: "status" }, `Installing ${name}: ${k.step || "getting ready"}…`);
  }
  return h("div.lb-kit", {},
    h("p", {}, h("b", {}, `Some of these tests need ${name}, not installed yet.`)),
    k.error ? h("p.hint.bad", { role: "alert" }, `The last try didn't work: ${k.error}`) : null,
    h("ul", {}, (k.parts || []).map((p) => h("li", {}, `${p.name}: ${p.by}, from ${p.source}, ${p.size}`))),
    h("details", {}, h("summary", {}, "Checksums (SHA-256)"), h("ul.lb-sums", {}, (k.parts || []).map((p) => h("li", {}, `${p.name}: `, h("code", {}, p.sha256))))),
    btn(`Install ${name}`, async () => { await call(() => L.app.api.liveSettingsSave({ install: what })); load(); }, ".primary"),
    h("p.hint", {}, "Every file is checked against these checksums before it is used. It all stays inside Docker. Without it, those tests show an error and the others still run."));
}
