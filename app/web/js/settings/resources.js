// How much of the PC the model may use: Settings → Server → Resources, and the quick switch in the model menu.
// The server decides and does everything (resources.py, resourcectl.py); this only shows it and sends choices.
// What still waits (a resource change, a model switch) is shown here too, with who is in the way for admins.
import { h, icon, toast, ask, fmtDur } from "../ui.js";

let app = null;
let refresh = () => {};
let view = null;           // the server's answer to {action: "resources", do: "view"}
let failed = "";
let asked = 0;             // when the view was asked for last
let busy = "";             // what is being sent now
let open = "";             // the profile whose settings are open
let draft = {};            // typed but not saved yet: the drawer is drawn again with every status poll
let told = "";             // the failed switch the person was told about

export function initResources(ctx, rerender) { app = ctx; refresh = rerender; }

// ---------------------------------------------------------------- words (pure, tested in resources_cases.mjs)

const gb = (mb) => `${(mb / 1024).toFixed(1)} GB`;
const count = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
export const PRIORITY = [["low", "Low"], ["below", "Below normal"], ["normal", "Normal"], ["high", "High"]];
const GPU = [["model", "As the model is set up"], ["fill", "Fill it with as much as fits"], ["layers", "A fixed number of layers"], ["none", "Don't use it"]];
const CONTEXT = [4096, 8192, 16384, 32768, 49152, 65536, 98304, 131072, 196608, 262144];
const MEMORY = [["card", "On the graphics card (fast)"], ["small", "On the graphics card, compressed (8-bit)"], ["ram", "In normal memory, RAM (slow, much more room)"]];
export const RELOADS = ["gpu", "layers", "free_gb", "context", "memory", "threads"]; // the rest changes at once

/** One line about a profile's settings; null = As now. */
export function settingsText(s, cpus = 0) {
  if (!s) return "Exactly how each model is set up, nothing changed";
  const idle = s.idle === 0 ? "never unloaded" : s.idle > 0 ? `unloaded after ${s.idle} idle min` : "";
  return [
    s.gpu === "fill" ? `fills the graphics card, keeps ${s.free_gb} GB free` : s.gpu === "none" ? "doesn't use the graphics card"
      : s.gpu === "layers" ? `${count(s.layers, "layer")} on the graphics card` : "graphics card as the model is set up",
    s.context || (s.memory && s.memory !== "card") ? `chat memory ${s.context ? s.context.toLocaleString("en-US") : ""}${s.memory === "ram" ? " in RAM" : s.memory === "small" ? " compressed" : ""}`.replace("  ", " ") : "",
    s.cores && s.cores !== cpus ? `${s.cores}${cpus ? ` of ${cpus}` : ""} processor cores` : "all processor cores",
    s.threads ? count(s.threads, "thread") : "",
    `${(PRIORITY.find(([v]) => v === s.priority) || ["", s.priority])[1].toLowerCase()} priority`, idle].filter(Boolean).join(" · ");
}

/** What the loaded engine really got, as [label, text] rows. */
export function gotRows(e) {
  if (!e) return [];
  const what = e.moe ? "expert layers" : "layers";
  return [
    ["Graphics card", e.gpu === false ? "not used" : e.on_gpu === null || e.on_gpu === undefined ? "as the model is set up"
      : `${e.on_gpu} of ${e.layers} ${what}${e.moe && !e.on_gpu ? " (the rest of the model is on it)" : ""}`],
    ["Chat memory", `${e.context ? e.context.toLocaleString("en-US") : "the model's own"}${e.memory === "ram" ? ", in normal memory (RAM)" : e.memory === "small" ? ", compressed (8-bit)" : ""}`],
    ["Threads", e.threads ? String(e.threads) : "the engine's own choice"],
    ["Processor cores", String(e.cores)],
    ["Priority", e.priority ? (PRIORITY.find(([v]) => v === e.priority) || ["", e.priority])[1] : "not changed"],
    ["Loading took", e.load_seconds ? `${fmtDur(e.load_seconds)}${e.loads > 1 ? ` (${e.loads} tries to find what fits)` : ""}` : ""],
  ].filter(([, t]) => t);
}

/** When less graphics memory is free than was asked, even with no layers on the card. */
export function shortText(e) {
  if (!e?.short_mb) return "";
  return `Not enough graphics memory: ${gb(e.free_mb || 0)} is free, ${gb(e.short_mb)} less than you asked for, with no ${e.moe ? "expert " : ""}layers on the card. `
    + (e.suggest_context ? `A chat memory of ${e.suggest_context.toLocaleString("en-US")} should fit. Nothing was made smaller by itself.`
      : e.memory === "ram" ? "Even in RAM a big chat memory needs some of the card for working space, so a smaller one helps."
        : "A smaller chat memory alone wouldn't be enough.");
}

const since = (at, now) => (at ? ` · ${fmtDur(Math.max(0, Math.round(now / 1000 - at)))}` : "");

/** Everything that waits or loads, from one status: [{text, id, kind, mine, now}]. `now`: an admin may apply it at once. */
export function waits(st, now = Date.now()) {
  const out = [], seen = new Set(), sw = st?.switch, r = st?.resources?.waiting;
  if (sw?.state === "waiting" && sw.kind !== "resources") {
    seen.add(sw.id);
    const q = (st.switch_queue || []).find((x) => x.id === sw.id);
    out.push({ id: sw.id, kind: "profile", mine: true, now: !!q,
      text: `Switching to ${sw.profile} waits: ${sw.why || "checking"}${q?.by ? ` (${q.by})` : ""}${since(sw.since, now)}` });
  }
  if (r && r.state !== "loading") {
    seen.add(r.id);
    const q = (st.switch_queue || []).find((x) => x.id === r.id);
    out.push({ id: r.id, kind: "resources", mine: !!r.id && sw?.id === r.id, now: !!q,
      text: `${r.label} waits: ${r.why || "checking"}${q?.by ? ` (${q.by})` : ""}${since(r.since, now)}` });
  }
  for (const q of st?.switch_queue || []) {
    if (seen.has(q.id)) continue;
    out.push({ id: q.id, kind: q.kind, mine: false, now: true,
      text: `${q.person || "Someone"} waits for ${q.profile}: ${q.why || "checking"}${q.by ? ` (${q.by})` : ""}${since(q.since, now)}` });
  }
  return out;
}

/** The tests are over and the run waits to load the owner's model again. */
export function restoreText(r, now = Date.now()) {
  return `The tests are done. Loading ${r.profile} again waits: ${r.why}${since(r.since, now)}`;
}

/** What the person is told before a switch: how long, what it waits for, and what happens to their own answer. */
export function switchText({ model, vision, reload, why, mine }) {
  return [
    reload ? `This loads ${model}${vision ? " (with vision)" : ""}, which takes about 30 seconds.` : "",
    why ? `It has to wait first: ${why}. It switches by itself after that, and you can cancel until then.`
      : reload ? "If someone else's answer or a test run is using the model by then, it waits for that first." : "",
    mine ? (why ? "Your own answer goes on meanwhile and stops only when the switch can really happen."
      : "Your answer that is being written now will stop.") : "",
  ].filter(Boolean).join(" ");
}

/** Only what differs from the profile's saved values. */
export function changes(saved, typed) {
  return Object.fromEntries(Object.entries(typed || {}).filter(([k, v]) => saved && saved[k] !== v));
}

// ---------------------------------------------------------------- talking to the server

const send = (body, opts) => app.api.resources(body, opts);

async function load() {
  asked = Date.now();
  try { view = await send({ do: "view" }, { quiet: true }); failed = ""; } catch (x) { failed = x.message; }
  refresh();
}

async function change(body, done, label = "Saving") {
  if (busy) return false;
  busy = label;
  refresh();
  let r = null;
  try {
    r = await send(body);
    toast(r.waiting ? "It is applied as soon as nothing uses the model." : r.after_lab ? "Saved. It counts after the test run." : done);
  } catch (x) { toast(x.message, { error: true, ms: 8000 }); }
  busy = "";
  await app.pollStatus();
  await load();
  return !!r;
}

const use = (name, label) => change({ do: "use", name }, `${label} is active.`, `Changing to ${label}`);

export async function cancelWait(w) {
  try {
    if (w.kind === "resources") await send({ do: "cancel" });
    else await app.api.cancelSwitch(w.id);
    toast("Cancelled.");
  } catch (x) { toast(x.message, { error: true }); }
  await app.pollStatus();
  refresh();
}

export async function applyNow(w) {
  try {
    await app.api.applySwitchNow(w.id);
  } catch (x) {
    if (x.code !== "interrupts") { toast(x.message, { error: true }); return; }
    const text = `${x.message[0].toUpperCase()}${x.message.slice(1)}. What was written so far stays, but that answer stops.`;
    if (!(await ask({ title: "Interrupt that answer?", text, ok: "Apply now", danger: true }))) return;
    try { await app.api.applySwitchNow(w.id, true); } catch (y) { toast(y.message, { error: true }); return; }
  }
  await app.pollStatus();
  refresh();
}

/** Tell the person once when their own queued switch failed. */
export function tellFailed(st) {
  const sw = st?.switch;
  if (sw?.state !== "error" || !sw.mine || sw.id === told) return;
  told = sw.id;
  toast(sw.kind === "resources" ? sw.error : `Couldn't switch to ${sw.profile}: ${sw.error}`, { error: true, ms: 10000 });
}

// ---------------------------------------------------------------- the model menu

/** Items for the menu under the model's name: what waits, and which resource profile is used. */
export function resourceItems(st, admin) {
  const items = [];
  const ws = waits(st).filter((w) => w.mine || admin);
  if (ws.length) {
    items.push("hr", { header: "Waiting" });
    for (const w of ws) {
      if (w.id) items.push({ label: "Cancel", sub: w.text, icon: "i-x", onClick: () => cancelWait(w) });
      else items.push({ label: "Waiting", sub: w.text, icon: "i-info", disabled: true });
      if (w.now && admin) items.push({ label: "Apply now", sub: "can cut off someone's answer; you're asked first", icon: "i-bolt", onClick: () => applyNow(w) });
    }
  }
  const r = st?.resources;
  if (admin && r?.choices?.length && !st.relay?.url) {
    items.push("hr", { header: "PC resources" }, ...r.choices.map((c) => ({ label: c.label, checked: c.name === r.active, icon: "i-server",
      sub: c.name === r.active && c.name === "auto" ? `${r.label} now${r.why ? `: ${r.why}` : ""}` : "",
      onClick: () => c.name !== r.active && use(c.name, c.label) })));
  }
  return items;
}

// ---------------------------------------------------------------- the settings screen

const btn = (text, onclick, cls = "", extra = {}) => h(`button.btn.small${cls}`, { type: "button", onclick, disabled: !!busy, ...extra }, text);

function pick(id, label, options, value, onPick, note) {
  const sel = h("select", { id, onchange: () => onPick(sel.value) }, options.map(([v, t]) => h("option", { value: String(v) }, t)));
  sel.value = String(value);
  return h("div.field", {}, h("label", { for: id }, label), sel, note ? h("p.hint", {}, note) : null);
}

function range(id, label, min, max, step, value, fmt, onPick, note) {
  const out = h("output", {}, fmt(value));
  const inp = h("input", { type: "range", id, min, max, step });
  inp.value = value;
  inp.addEventListener("input", () => { out.textContent = fmt(+inp.value); onPick(+inp.value, false); });
  inp.addEventListener("change", () => onPick(+inp.value, true));
  return h("div.field", {}, h("label", { for: id }, label, out), inp, note ? h("p.hint", {}, note) : null);
}

function bar(label, used, total, text) {
  return h("div.meter", {}, h("div.lab", {}, h("span", {}, label), h("b", {}, text)),
    h("div.bar", {}, h("i", { style: `width:${Math.max(0, Math.min(100, (100 * used) / total)).toFixed(1)}%` })));
}

function liveBox() {
  const { gpu, ram_total: total, ram_free: free } = view.live;
  return h("div.res-live", {},
    gpu ? bar("Graphics memory", gpu.used, gpu.total, `${gb(gpu.used)} of ${gb(gpu.total)} · ${gb(gpu.free)} free`)
      : h("p.hint", {}, "No NVIDIA graphics card answered, so its use can't be shown."),
    total ? bar("Memory (RAM)", total - free, total, `${(total - free).toFixed(1)} of ${total.toFixed(1)} GB · ${free.toFixed(1)} GB free`) : null);
}

function nowBox(st) {
  const e = view.engine, short = shortText(e);
  const kids = [h("div.res-now", {}, h("b", {}, view.active === "auto" ? `Auto: ${view.label} now` : `${view.label} is active`),
    view.why ? h("span.hint", {}, view.why) : null)];
  if (busy) kids.push(h("p.res-wait", { role: "status" }, h("span.dot", { dataset: { state: "loading" } }), `${busy}…`));
  if (st?.engine?.state === "loading") {
    kids.push(h("p.res-wait", { role: "status" }, h("span.dot", { dataset: { state: "loading" } }),
      `Loading ${st.engine.model || "the model"}${st.engine.note ? `: ${st.engine.note}` : ""}${since(st.engine.loading_since, Date.now())}`));
  }
  for (const w of waits(st).filter((x) => x.kind === "resources")) {
    kids.push(h("div.notice", {}, icon("i-info"), h("p", {}, w.text), h("div.row", {},
      w.now ? btn("Apply now", () => applyNow(w)) : null, w.id ? btn("Cancel", () => cancelWait(w)) : null)));
  }
  if (view.lab) kids.push(h("p.hint", {}, "A test run is going with its own settings. What you change here is saved and used after it."));
  if (view.error) kids.push(h("p.hint.bad", { role: "alert" }, view.error.message));
  if (view.other && !busy && !view.waiting) { // e.g. a test run's, when putting the model back was cancelled
    kids.push(h("div.notice", {}, icon("i-info"), h("p", {}, "The loaded model still has other settings than the ones chosen here, for example those of a test run."),
      h("div.row", {}, btn("Load it with these", () => use(view.active, view.label)))));
  }
  if (short) {
    kids.push(h("p.hint.warn", {}, short));
    if (e.suggest_context && e.resources.name === view.name && view.profiles.some((p) => p.name === view.name)) {
      kids.push(btn(`Use ${e.suggest_context.toLocaleString("en-US")} in ${view.label}`, () => change({ do: "save", name: view.name, values: { context: e.suggest_context } }, "Saved.")));
    }
  }
  for (const t of [e?.note, e?.soft_error].filter(Boolean)) kids.push(h("p.hint.warn", {}, t[0].toUpperCase() + t.slice(1)));
  if (e) {
    kids.push(h("details.res-got", { open: gotOpen, ontoggle: (ev) => { gotOpen = ev.currentTarget.open; } }, h("summary", {}, "What the loaded model got"),
      h("dl", {}, gotRows(e).map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]).flat())));
  } else kids.push(h("p.hint", {}, "No model is loaded. The choice counts from the next load on."));
  return h("div.res-status", {}, ...kids);
}
let gotOpen = false;

function editor(p) {
  const d = draft[p.name] ||= {};
  const s = { ...p.settings, ...d }, lim = view.limits, id = (k) => `f-res-${k}`;
  const set = (k, redraw = true) => (v) => { d[k] = v; if (redraw) refresh(); };
  const slide = (k) => (v, done) => { d[k] = v; if (done) refresh(); };
  const ctx = [...new Set([...CONTEXT, s.context].filter(Boolean))].sort((a, b) => a - b);
  const idle = [[-1, `As the server is set (${lim.idle ? `${lim.idle} min` : "never"})`], [0, "Never"], [5, "5 minutes"], [15, "15 minutes"], [30, "30 minutes"], [60, "1 hour"]];
  if (!idle.some(([v]) => v === s.idle)) idle.push([s.idle, `${s.idle} minutes`]);
  const diff = changes(p.settings, d), n = Object.keys(diff).length;
  const reload = Object.keys(diff).some((k) => RELOADS.includes(k));
  return h("div.res-edit", {},
    h("h4", {}, "Changing these reloads the model"),
    pick(id("gpu"), "Graphics card", GPU, s.gpu, set("gpu"),
      s.gpu === "fill" ? "Loads as many layers as leave the space below free. The first load with new settings can take a few tries." : ""),
    s.gpu === "layers" ? range(id("layers"), "Layers on the graphics card", 0, Math.max(lim.layers || 60, s.layers), 1, s.layers, (v) => (lim.layers ? `${v} of ${lim.layers}` : v), slide("layers"),
      "More layers are faster, until the card is full: then it gets much slower.") : null,
    s.gpu === "fill" ? range(id("free"), "Graphics memory to keep free", 0, 6, 0.1, s.free_gb, (v) => `${v.toFixed(1)} GB`, slide("free_gb"),
      "For games, videos and other programs. Too little makes the whole PC stutter.") : null,
    pick(id("context"), "Chat memory", [[0, `As the model is set up${lim.context ? ` (${lim.context.toLocaleString("en-US")})` : ""}`], ...ctx.map((v) => [v, v.toLocaleString("en-US")])],
      s.context, (v) => set("context")(+v), "How much of a chat the model can hold at once. More needs more memory; a model never gets more than it was made for."),
    pick(id("memory"), "Keep the chat memory", MEMORY, s.memory || "card", set("memory"),
      s.memory === "ram" ? "Room for the longest chats. Writing is several times slower, more so the fuller the chat is."
        : s.memory === "small" ? "About twice as much fits on the card, at close to the usual speed. It is stored a little less exactly." : "Choose compressed or RAM for a bigger chat memory than the card can hold."),
    range(id("threads"), "Processor threads", 0, lim.cpus, 1, s.threads, (v) => v || (lim.threads ? `as set (${lim.threads})` : "as set"), slide("threads")),
    h("h4", {}, "These change at once"),
    range(id("cores"), "Processor cores it may use", 1, lim.cpus, 1, s.cores || lim.cpus, (v) => `${v} of ${lim.cpus}`, (v, done) => slide("cores")(v === lim.cpus && !p.settings.cores ? 0 : v, done)),
    pick(id("priority"), "Priority", PRIORITY, s.priority, set("priority"), s.priority === "high" ? "High can make the rest of the PC slow to react." : "Below normal and Low let other programs go first."),
    pick(id("idle"), "Free the model when idle", idle, s.idle, (v) => set("idle")(+v)),
    h("div.row", {},
      btn(n ? `Save ${count(n, "change")}` : "Saved", async () => {
        if (await change({ do: "save", name: p.name, values: diff }, "Saved.")) { delete draft[p.name]; refresh(); }
      }, ".primary", { disabled: !n || !!busy }),
      n ? btn("Discard", () => { delete draft[p.name]; refresh(); }) : null,
      p.builtin && p.changed.length ? btn("Reset to the default", async () => { if (await change({ do: "reset", name: p.name }, "Reset.")) { delete draft[p.name]; refresh(); } }) : null,
      btn("Save as a new profile…", () => saveNew(s, p.name)),
      p.builtin ? null : btn("Rename…", () => rename(p)),
      p.builtin ? null : btn("Delete…", () => remove(p), ".danger")),
    n && reload && view.name === p.name ? h("p.hint", {}, "Saving reloads the model, as soon as nothing uses it.") : null);
}

async function saveNew(values, from) {
  const label = await ask({ title: "Save as a new profile", input: "", placeholder: "e.g. Gaming", ok: "Save" });
  if (label && await change({ do: "new", label, values }, `${label} is saved.`)) { delete draft[from]; open = ""; refresh(); }
}

async function rename(p) {
  const label = await ask({ title: `Rename ${p.label}`, input: p.label, ok: "Rename" });
  if (label && label !== p.label) change({ do: "rename", name: p.name, label }, "Renamed.");
}

async function remove(p) {
  if (!(await ask({ title: `Delete ${p.label}?`, text: "Only these settings are removed. Models and chats stay.", ok: "Delete", danger: true }))) return;
  if (await change({ do: "delete", name: p.name }, "Deleted.")) { open = ""; refresh(); }
}

function choice(name, label, sub, kids = null) {
  const on = view.active === name;
  return h("div.res-choice", { dataset: { on: String(on) } }, h("div.res-row", {},
    h("button.res-pick", { type: "button", "aria-pressed": String(on), disabled: !!busy, onclick: () => !on && use(name, label) },
      h("span.res-mark", { "aria-hidden": "true" }), h("span", {}, h("b", {}, label), on ? h("span.res-on", {}, "active") : null, h("span.sub", {}, sub))),
    kids ? btn(open === name ? "Close" : "Change", () => { open = open === name ? "" : name; refresh(); }, "", { "aria-expanded": String(open === name), "aria-label": `${open === name ? "Close" : "Change"} ${label}` }) : null),
  kids && open === name ? kids() : null);
}

function autoEditor() {
  const a = view.auto;
  const opts = [["as-now", "As now"], ...view.profiles.map((p) => [p.name, p.label])];
  const set = (values) => change({ do: "auto", ...values }, "Saved.");
  const mins = [...new Set([5, 10, 15, 30, 60, a.away_minutes])].sort((x, y) => x - y).map((m) => [m, count(m, "minute")]);
  const box = h("input", { type: "checkbox", id: "f-auto-games", onchange: () => set({ games: box.checked }) });
  box.checked = a.games;
  return h("div.res-edit", {},
    pick("f-auto-using", "While you use the PC", opts, a.using, (v) => set({ using: v })),
    pick("f-auto-away", "When you're away", opts, a.away, (v) => set({ away: v })),
    pick("f-auto-mins", "Away means no mouse or keyboard for", mins, a.away_minutes, (v) => set({ away_minutes: +v })),
    h("label.res-check", { for: "f-auto-games" }, box, h("span", {}, "A full-screen game or video counts as using the PC")),
    h("p.hint", {}, "Priority and cores follow at once. A change that reloads the model waits until nothing uses it, and at least 10 minutes after the last load."));
}

export function resourcesSect(sect, hint) {
  const st = app.status;
  const role = st?.auth?.user?.role;
  if (role === "user") return null;
  if (st?.relay?.url) return sect("Resources", hint("Another PC runs the AI. How much of it the model may use is set on that PC."));
  if (Date.now() - asked > 4500 && !busy) load(); // drawn with every status poll while Settings is open
  if (!view) return sect("Resources", hint(failed ? `Couldn't load: ${failed}` : "Loading…"));
  const cpus = view.limits.cpus;
  return sect("Resources", hint("How much of this PC the model may use. Less leaves more for games and other programs; answers get slower."),
    liveBox(), nowBox(st),
    h("div.res-choices", { role: "group", "aria-label": "Resource profile" },
      choice("as-now", "As now", settingsText(null)),
      ...view.profiles.map((p) => choice(p.name, p.label, settingsText(p.settings, cpus), () => editor(p))),
      choice("auto", "Auto", `${labelOf(view.auto.using)} while you use the PC, ${labelOf(view.auto.away)} when you're away`, autoEditor)),
    view.limits.native ? null : hint("The engine runs in Docker here, so priority and cores can't be set."),
    failed ? h("p.hint.bad", { role: "alert" }, `The numbers may be old: ${failed}`) : null);
}

const labelOf = (name) => (name === "as-now" ? "As now" : view.profiles.find((p) => p.name === name)?.label || name);

/** For "Free memory when idle" in the Server section: which resource profile has its own time. */
export function idleNote() {
  const p = view?.profiles.find((x) => x.name === view.name);
  if (!p || p.settings.idle < 0) return "";
  return `${p.label} (Resources) has its own time, which counts now: ${p.settings.idle ? `${p.settings.idle} minutes` : "never"}.`;
}

/** Tests only. */
export function _set(v) { view = v; asked = Date.now(); failed = ""; busy = ""; open = ""; draft = {}; }
export function _open(name) { open = name; }
