// The software library: on the left what the assistant can do, on the right the software that takes. Turning something on
// marks the software that is missing for it; each piece can also be picked by itself. Shown in the Library page and in
// Settings → Software library. Server: /api/tools/library (software.py has the one list for app, command line and Setup).
import { h, icon, toast, ask, fmtTook } from "../ui.js";

const L = { app: null, data: null, at: 0, loading: false, error: "", picked: new Set(), wanted: new Set(), look: "", busy: false, timer: 0, open: new Set(), redraw: () => {} };

const mb = (n) => (n >= 1000 ? `${(n / 1000).toFixed(1).replace(".0", "")} GB` : `${Math.round(n)} MB`);
const soft = (n) => L.data.software.find((s) => s.name === n);

/** These and what they need, without what is there already. Pure, for the tests. */
export function withNeeds(names, software) {
  const by = new Map(software.map((s) => [s.name, s]));
  const out = new Set();
  const add = (n) => { const s = by.get(n); if (!s || out.has(n)) return; s.needs.forEach(add); if (!s.installed) out.add(n); };
  names.forEach(add);
  return software.filter((s) => out.has(s.name)).map((s) => s.name);
}

async function load(force = false) {
  if (L.loading || (!force && Date.now() - L.at < 15000)) return;
  L.loading = true;
  try { L.data = await L.app.api.library(); L.error = ""; } catch (x) { L.error = x.message; }
  Object.assign(L, { loading: false, at: Date.now() });
  for (const n of [...L.picked]) if (L.data && soft(n)?.installed) L.picked.delete(n);
  L.redraw();
}

async function act(body, said) {
  if (L.busy) return false;
  L.busy = true;
  L.redraw();
  let ok = true;
  try { L.data = await L.app.api.libraryAct(body); L.at = Date.now(); if (said) toast(said); L.app.loadTools?.(); }
  catch (x) { ok = false; toast(x.message, { error: true, ms: 8000 }); }
  L.busy = false;
  L.redraw();
  return ok;
}

const pickedNow = () => {
  const from = L.data.functions.filter((f) => L.wanted.has(f.name)).flatMap((f) => f.needs);
  return withNeeds([...L.picked, ...from], L.data.software);
};

async function install() {
  const names = pickedNow();
  const wanted = [...L.wanted];
  const docker = names.includes("docker");
  if (docker && !(await ask({ title: "Install Docker Desktop first?", ok: "Install",
    text: "Docker's own setup opens in a window on this PC and shows its terms. Windows may ask once for permission and may want a restart. The rest is installed after it." }))) return;
  if (!(await act({ action: "install", names }))) return;
  for (const n of wanted) {
    const f = L.data.functions.find((x) => x.name === n);
    if (f?.on === false) await act({ action: "switch", function: n, on: true });
  }
  L.picked.clear();
  L.wanted.clear();
  L.redraw();
}

function functionRow(f, can) {
  const missing = f.missing.length > 0, wanted = L.wanted.has(f.name);
  const on = missing ? wanted : f.on !== false;
  const installing = missing && L.data.job?.state === "running" && f.missing.some((n) => L.data.job.todo.includes(n));
  const word = installing ? "being installed" : missing ? (wanted ? "will be installed" : `needs ${f.missing.map((n) => soft(n).title).join(", ")}`) : f.on === false ? "switched off" : "ready";
  const flip = () => {
    L.look = f.name;
    if (missing) { if (wanted) L.wanted.delete(f.name); else L.wanted.add(f.name); return L.redraw(); }
    if (f.on !== null) act({ action: "switch", function: f.name, on: !on }, `${f.title}: ${on ? "off" : "on"}`);
  };
  return h("li.sw-fn", { dataset: { look: String(L.look === f.name), ready: String(!missing && f.on !== false) } },
    h("button.sw-main", { type: "button", id: `sw-fn-${f.name}`, "aria-label": `${f.title}: show what it needs`, onclick: () => { L.look = L.look === f.name ? "" : f.name; L.redraw(); } },
      h("b", {}, f.title), h("span", {}, f.what), f.on === null && !missing ? null : h("small", {}, word)),
    f.on === null && !missing ? h("span.tag", {}, "Ready")
      : h("button.sw", { type: "button", role: "switch", id: `sw-on-${f.name}`, "aria-checked": String(on), "aria-label": f.title,
        disabled: L.busy || installing || (!can && !(f.on && !missing)), onclick: flip }, h("span")));
}

function softwareRow(s, chosen, can) {
  const job = L.data.job, running = job?.state === "running";
  const now = (running && job.now === s.name) || s.busy;
  const waits = running && !now && job.todo.includes(s.name) && !job.done.includes(s.name) && !job.failed[s.name];
  const failed = job?.failed?.[s.name] || (!s.installed && s.error);
  const need = L.look && L.data.functions.find((f) => f.name === L.look)?.needs.includes(s.name);
  const mine = L.picked.has(s.name);
  const off = s.can === false && !s.installed; // doesn't fit this PC: shown, greyed, with what would make it fit
  const box = h("input", { type: "checkbox", id: `sw-${s.name}`, "aria-label": `Install ${s.title}`, disabled: running || !can || off,
    onchange: () => {
      if (box.checked) L.picked.add(s.name);
      else { // leaving it out also leaves out what can't work without it
        for (const n of [...L.picked]) if (withNeeds([n], L.data.software).includes(s.name)) L.picked.delete(n);
        for (const n of [...L.wanted]) if (L.data.functions.find((f) => f.name === n)?.needs.includes(s.name)) L.wanted.delete(n);
      }
      L.redraw();
    } });
  box.checked = chosen.includes(s.name);
  const state = s.installed ? h("span.tag.sw-ok", {}, icon("i-check"), "Installed")
    : now ? h("span.tag.warn", {}, "Installing") : waits ? h("span.tag.muted", {}, "Next") : off ? h("span.tag.muted", {}, "Doesn't fit this PC") : box;
  const firsts = s.needs.map((n) => soft(n)?.title).filter(Boolean);
  return h("li.sw-item", { dataset: { need: String(!!need), on: String(chosen.includes(s.name)), off: String(off) } },
    h("div.sw-row", {}, h("label.sw-text", { for: `sw-${s.name}` }, h("b", {}, s.title), h("span", {}, s.what),
      h("small", {}, [s.size, firsts.length ? `needs ${firsts.join(" and ")}` : "", !mine && chosen.includes(s.name) ? "needed for your choice" : ""].filter(Boolean).join(" · "))), state),
    now ? h("p.hint", { role: "status" }, `${(job?.now === s.name && job.step) || s.step || "Getting ready"}${job?.now === s.name && job.total_bytes ? ` · ${mb(job.done_bytes / 1e6)} of ${mb(job.total_bytes / 1e6)}` : ""}`) : null,
    failed && !now ? h("p.hint.bad", { role: "alert" }, `The last try didn't work: ${failed}`) : null,
    off && s.why ? h("p.hint", { role: "status" }, s.why) : null,
    s.note ? h("p.hint", { role: "status" }, s.note) : null,
    s.active ? h("p.hint", { role: "status" }, "Training uses this one now. Switch in Model Comparison & Training → Train a model.") : null,
    h("details.sw-more", { open: L.open.has(s.name), ontoggle: (e) => { if (e.currentTarget.open) L.open.add(s.name); else L.open.delete(s.name); } },
      h("summary", {}, "Where it comes from"),
      h("ul", {}, (s.parts || []).map((p) => h("li", {}, `${p.name}: ${p.by}, from ${p.source}, ${p.size}`,
        p.sha256 ? h("code", {}, `SHA-256 ${p.sha256}`) : null)))));
}

function bar(chosen, can) {
  const job = L.data.job;
  if (job?.state === "running") {
    clearTimeout(L.timer);
    L.timer = setTimeout(() => load(true), 2000);
    const n = job.done.length + Object.keys(job.failed).length + 1;
    return h("div.sw-bar", { role: "status" }, h("span", {}, h("b", {}, `Installing ${n} of ${job.todo.length}: ${soft(job.now)?.title || ""}`), h("small", {}, `${job.step || "Getting ready"} · ${fmtTook(job.secs * 1000)}. You can close this; it goes on.`)),
      h("button.btn.small", { type: "button", id: "sw-stop", disabled: !can, onclick: () => act({ action: "cancel" }, "Stopping after the current step") }, icon("i-x"), "Stop"));
  }
  if (!chosen.length) {
    const bad = Object.keys(job?.failed || {}).length;
    return job ? h("p.hint", { role: "status" }, job.state === "stopped" ? "Stopped. What was finished stays." : bad ? "Some of it didn't work: see the note beside it." : job.todo.length ? "Everything you chose is installed." : "") : null;
  }
  return h("div.sw-bar", {}, h("span", {}, h("b", {}, `${chosen.length} to install, about ${mb(chosen.reduce((a, n) => a + soft(n).mb, 0))}`), h("small", {}, chosen.map((n) => soft(n).title).join(", "))),
    h("button.btn.small", { type: "button", onclick: () => { L.picked.clear(); L.wanted.clear(); L.redraw(); } }, "Clear"),
    h("button.btn.small.primary", { type: "button", id: "sw-install", disabled: L.busy || !can, onclick: install }, icon("i-download"), "Install"));
}

/** The split panel. `wide`: side by side (the Library page); else one under the other (the Settings panel). */
export function libraryView(app, redraw, wide = false) {
  L.app = app;
  L.redraw = redraw;
  if (typeof app.api.library !== "function") return h("p.hint", {}, "Not available here.");
  load();
  if (!L.data) return h("p.hint", { role: "status" }, L.error || "Looking what is installed…");
  const d = L.data, can = d.can_edit !== false, chosen = pickedNow();
  const cats = Object.entries(d.categories).map(([k, title]) => [title, d.software.filter((s) => s.category === k)]).filter(([, l]) => l.length);
  return h("div.sw-lib", { dataset: { wide: String(wide) } },
    can ? null : h("p.notice", {}, "From this device you can look and switch things off. Installing Docker or voice, and switching on, works on the PC itself."),
    h("div.sw-split", {},
      h("section.sw-col", { "aria-label": "What it can do" }, h("h4", {}, "What it can do"),
        h("p.hint", {}, "Turn something on and the software it needs is chosen for you."),
        h("ul.sw-list", {}, d.functions.map((f) => functionRow(f, can)),
          h("li.sw-fn", {}, h("button.sw-main", { type: "button", id: "sw-models", onclick: () => app.openModelsPage?.("library") }, h("b", {}, "More AI models"),
            h("span", {}, "Bigger, faster or specialised models, each with a note on how it runs here."), h("small", {}, "opens the model library")), icon("i-right")))),
      h("section.sw-col", { "aria-label": "Software" }, h("h4", {}, "Software"),
        h("p.hint", {}, "Or pick single pieces. Every file is checked before it is used."),
        cats.map(([title, list]) => h("div.sw-cat", {}, h("h5", {}, title), h("ul.sw-list", {}, list.map((s) => softwareRow(s, chosen, can))))))),
    L.error ? h("p.hint.bad", { role: "alert" }, L.error) : null,
    bar(chosen, can));
}

export function librarySummary() {
  if (!L.data) return "CAD, browser, Ghidra, voice and AI models";
  const n = L.data.software.filter((s) => s.installed).length;
  return L.data.job?.state === "running" ? `Installing ${soft(L.data.job.now)?.title || ""}` : `${n} of ${L.data.software.length} installed`;
}

/** Tests only. */
export function _reset(data = null) { Object.assign(L, { data, at: data ? Date.now() : 0, error: "", look: "", busy: false }); L.picked.clear(); L.wanted.clear(); }
