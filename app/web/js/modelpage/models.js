// Models page: what's installed (sizes, disk, unused files), a library to install from (nothing is installed until
// you click Install), Hugging Face search, Ollama names and any .gguf link. Removing deletes the model's files
// after you type its name. Admins only; installing and removing only on the PC that runs the AI (the server checks).

import { $, h, icon, toast, ask } from "../ui.js";
import { openEditor } from "../editor.js";
import { libraryView } from "./software.js";
import { templatesView } from "../templates.js";
import { watchHelp } from "../help.js";

const M = { app: null, data: null, tab: "installed", results: null, searching: false,
  goal: "everyday", filter: { kind: "text", maker: "", source: "hf", fits: false, tag: "", moe: false }, q: "", ollama: "", link: "" };
let pollTimer = 0;

const api = {
  get: () => M.app.api.req("GET", "/api/models", undefined, { timeout: 30000 }),
  post: (b) => M.app.api.req("POST", "/api/models", b, { timeout: 120000 }),
};

const TABS = [["templates", "Prompt templates"], ["tools", "Tools and functions"], ["auto", "Pick a model for me"], ["installed", "My models"], ["library", "More models"], ["link", "Model by link"]];
const FIT = { good: ["Runs well", ""], ok: ["Runs fine", ""], slow: ["Slow here", ".warn"], tight: ["Tight fit", ".warn"],
  too_big: ["Too big", ".bad"], no_space: ["Not enough disk", ".bad"], unknown: ["Size unknown", ".muted"] };

const gb = (bytes) => (bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : bytes > 0 ? `${Math.max(1, Math.round(bytes / 1e6))} MB` : "0 GB");
const fitTag = (f) => { const [w, c] = FIT[f?.level] || FIT.unknown; return h("span.tag" + c, { title: f?.reason || "" }, w); };
// what a model is good for, and the words for it; "small" is told by its size already
const TAGS = { chat: "Everyday", code: "Coding", reasoning: "Reasoning", vision: "Reads pictures", medical: "Medical", small: "Small" };
const tagsOf = (e) => [...(e.tags || []), ...(e.vision ? ["vision"] : [])];
const OPEN = ["apache-2.0", "mit", "bsd-3-clause", "cc0-1.0"];
const licence = (l) => (!l ? null : OPEN.includes(l) ? h("span.mp-tag", { title: `Licence: ${l}. Free to use, also for work.` }, "Open licence")
  : h("span.mp-tag", { title: `Licence: ${l === "other" ? "the maker's own" : l}. Read its terms before using it for work.` }, "Own terms"));
const TRUST = { official: ["From the maker", "The company that made this model put this file up itself."],
  known: ["", "Packed by well-known people from the maker's model."], other: ["Unknown packer", "This app doesn't know who packed this file."] };

/** Who made it and who packed the file: "Google · from the maker", "Qwen · packed by Unsloth". */
function whoLine(o) {
  if (!o) return null;
  const [word, why] = o.changed ? ["Changed version", `Someone changed ${o.vendor || "the maker"}'s model; it isn't the maker's own any more.`] : TRUST[o.trust] || TRUST.other;
  const badge = word ? h("span.mp-tag" + (o.changed || o.trust === "other" ? ".warn" : ".ok"), { title: why }, o.trust === "official" ? icon("i-check") : null, word) : null;
  const by = o.trust === "official" && !o.changed ? "" : o.by === "Ollama" ? "from Ollama's library" : `packed by ${o.by}`;
  return h("div.mp-who", {}, h("b", {}, o.vendor || o.by), by ? h("span.hint", {}, by) : null, badge);
}

const canEdit = () => !!M.data?.can_edit;

const OWN = ["templates", "tools"];   // these need nothing from the models list

export function initModelsPage(app) {
  M.app = app;
  $("#models-close").onclick = closeModelsPage;
  watchHelp($("#models-body"), "library");
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("#models-page").hidden && !document.querySelector("dialog[open]")) closeModelsPage();
  });
}

export async function openModelsPage(tab) {
  $("#models-page").hidden = false;
  if (tab) M.tab = tab;
  if (M.tab === "templates") M.templates = null;   // look again for changes made elsewhere
  if (OWN.includes(M.tab)) { M.data ||= null; draw(); }
  else $("#models-body").replaceChildren(h("p.hint.lab-loading", {}, "Loading models…"));
  await reload();
  draw();
  poll();
}

export function closeModelsPage() {
  $("#models-page").hidden = true;
  clearTimeout(pollTimer);
}

async function reload() {
  try { M.data = await api.get(); } catch (x) {
    if (OWN.includes(M.tab)) return null;
    $("#models-body").replaceChildren(h("p.lab-empty", {}, x.message || String(x)));
    return null;
  }
  return M.data;
}

/** Act, then show the new state (every answer carries the whole page's data). */
async function act(body, okText) {
  const r = await api.post(body); // throws with the server's message
  if (r.models) M.data = r;
  if (r.warning) toast(r.warning, { error: true, ms: 9000 });
  if (okText) toast(typeof okText === "function" ? okText(r) : okText, { ms: 6000 });
  draw();
  poll();
  return r;
}

function poll() {
  clearTimeout(pollTimer);
  if ($("#models-page").hidden) return;
  const busy = M.data?.setup?.state === "running" || M.data?.check?.state === "running";
  pollTimer = setTimeout(async () => {
    if ($("#models-page").hidden) return;
    const typing = document.activeElement?.closest?.("#models-body input, #models-body select");
    if (await reload().catch(() => null) && !typing && !document.querySelector("dialog[open]")) draw();
    poll();
  }, busy ? 2500 : 15000);
}

function draw() {
  if (!M.data && !OWN.includes(M.tab)) return;
  $("#models-tabs").replaceChildren(...TABS.map(([k, label]) => h("button", { type: "button", role: "tab",
    "aria-selected": String(M.tab === k), onclick: () => { M.tab = k; draw(); if (!M.data) openModelsPage(k); } }, label)));
  const body = $("#models-body");
  const keep = body.scrollTop;
  body.dataset.tab = M.tab;
  if (M.tab === "templates") {   // looks after itself: a redraw must not take what is being typed
    M.templates ||= templatesView(M.app, { toMessage: (text) => M.app.putInMessage(text), toChat: (text, t) => { closeModelsPage(); M.app.useRole(text, t.title); } });
    if (body.firstChild !== M.templates || body.childElementCount > 1) body.replaceChildren(M.templates);
    return;
  }
  if (M.tab === "tools") {   // the extra software and what it is for
    body.replaceChildren(libraryView(M.app, () => { if (!$("#models-page").hidden && M.tab === "tools") draw(); }, true));
    body.scrollTop = keep;
    return;
  }
  const view = { auto: autoTab, installed: installedTab, library: libraryTab, link: linkTab }[M.tab]();
  body.replaceChildren(...[machineLine(), jobCard(), checkCard(), !canEdit() ? h("p.notice.mp-note", {}, icon("i-lock"),
    "You can look around from here; installing and removing models only works on the PC that runs the AI.") : null,
  view].flat().filter(Boolean));
  body.scrollTop = keep;
}

function machineLine() {
  const m = M.data.machine || {};
  const used = (M.data.models || []).reduce((s, r) => s + (r.bytes || 0), 0)
    + (M.data.orphans || []).reduce((s, o) => s + (o.bytes || 0), 0);
  const bits = [m.ram_gb ? `${m.ram_gb} GB memory` : null, m.vram_gb ? `${m.vram_gb} GB graphics memory` : null,
    `models use ${gb(used)}`, m.disk_free_gb != null ? `${m.disk_free_gb} GB free on disk` : null].filter(Boolean);
  return h("p.hint.mp-machine", { title: m.models_dir || "" }, icon("i-chip"), `This PC: ${bits.join(" · ")}`);
}

function jobCard() {
  const j = M.data.setup;
  const queue = M.data.queue || [];
  if (j?.state !== "running" && !queue.length) {
    if (j && ["error", "stopped"].includes(j.state)) return h("p.notice.mp-note", {}, icon("i-warn"),
      `Download of ${j.model} ${j.state === "error" ? `failed: ${j.error}` : "stopped. Downloading again resumes where it stopped."}`);
    return null;
  }
  const pct = j?.total ? Math.min(100, Math.round((100 * j.done) / j.total)) : 0;
  const what = !j || j.state !== "running" ? "Waiting" : j.step === "engine" ? "Getting the engine"
    : j.phase === "safety" ? `Safety check: ${j.file || "starting"}` : j.phase === "verify" ? `Comparing ${j.file} with the original` : j.phase === "repair" ? `Mending ${j.file} from earlier copies: ${pct}%` : j.file ? `${j.file}: ${gb(j.done)} of ${gb(j.total)}${j.rate ? ` · ${j.rate} MB/s` : ""}` : "Starting";
  return h("div.lab-sub.mp-job", {},
    h("div.mp-row", {}, h("b.grow", {}, j?.state === "running" ? `Downloading ${j.model}` : "Downloads waiting"),
      canEdit() ? h("button.btn.small", { type: "button", onclick: () => run(() => act({ action: "cancel" }, "Stopped. What's downloaded is kept; downloading again resumes.")) },
        icon("i-x"), queue.length ? "Stop all" : "Stop") : null),
    j?.state === "running" ? h("div.meter", {}, h("div.lab", {}, h("span", {}, what), h("b", {}, `${pct}%`)),
      h("div.bar", {}, h("i", { style: `width:${pct}%` }))) : null,
    queue.length ? h("p.hint", {}, "Next: ", ...queue.flatMap((n, i) => [i ? ", " : "", n,
      canEdit() ? h("button.linkish", { type: "button", title: `Don't download ${n}`, onclick: () => run(() => act({ action: "unqueue", name: n })) }, " ×") : ""])) : null);
}

// ---------------------------------------------------------------- safety check

function checkCard() {
  const c = M.data.check;
  if (c?.state === "error") return h("p.notice.mp-note", {}, icon("i-warn"), `The check of ${c.model} didn't finish: ${c.error}`);
  if (c?.state !== "running") return null;
  const pct = c.total ? Math.min(100, Math.round((100 * c.done) / c.total)) : 0;
  return h("div.lab-sub.mp-job", {},
    h("div.mp-row", {}, h("b.grow", {}, `Checking ${c.model}`),
      canEdit() ? h("button.btn.small", { type: "button", onclick: () => run(() => act({ action: "check_cancel" }, "The check stops.")) }, icon("i-x"), "Stop") : null),
    h("div.meter", {}, h("div.lab", {}, h("span", {}, c.text), c.total ? h("b", {}, `${pct}%`) : null),
      c.total ? h("div.bar", {}, h("i", { style: `width:${pct}%` })) : null));
}

const CHECK = { ok: ["Checked: nothing unsafe found", "ok"], note: ["Checked: nothing unsafe, some of it couldn't be checked", "ok"],
  bad: ["Problem found", "bad"] };
const SHOW = new Set();     // whose check is unfolded: it stays so when the page is drawn again

function checkRow(r) {
  if (!r.have) return null;
  const c = r.check;
  if (!c) return h("div.mp-check", {}, h("span.hint", {}, "Not checked for malware yet"),
    canEdit() ? h("button.linkish", { type: "button", disabled: M.data.check?.state === "running", onclick: () => run(() => act({ action: "check", name: r.name })) }, "Check now") : null);
  const [words, cls] = CHECK[c.level] || CHECK.note;
  return h("details.mp-check", { open: SHOW.has(r.name), ontoggle: (e) => { if (e.target.open) SHOW.add(r.name); else SHOW.delete(r.name); } },
    h("summary", {}, h("span.mp-dot", { "data-s": cls }), words),
    h("ul", {}, c.checks.map((x) => h("li", { "data-ok": String(x.ok) }, icon(x.ok === true ? "i-check" : x.ok === false ? "i-warn" : "i-info"), h("span", {}, x.text)))),
    h("p.hint", {}, `${new Date(c.at * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}. No check can prove that a file is harmless. `,
      canEdit() ? h("button.linkish", { type: "button", onclick: () => run(() => act({ action: "check", name: r.name })) }, "Check again") : null),
    c.level === "bad" && !c.accepted && canEdit() ? h("button.btn.small.danger", { type: "button", onclick: () => accept(r) }, "Load it anyway…") : null,
    c.accepted ? h("p.hint", {}, "You chose to load it anyway.") : null);
}

async function accept(r) {
  await openEditor({ title: `Load ${r.name} anyway?`, danger: true, ok: "Allow loading",
    intro: `The check found: ${r.check.checks.filter((x) => x.ok === false).map((x) => x.text).join("; ")}. Only go on if you know why that is.`,
    fields: [{ id: "confirm", label: `Type ${r.name} to confirm`, required: true, placeholder: r.name }],
    onSave: async (f) => {
      if (f.confirm.trim() !== r.name) throw new Error(`Type ${r.name} exactly.`);
      await act({ action: "accept", name: r.name, confirm: r.name }, `${r.name} can be loaded now.`);
      return true;
    } });
}

// ---------------------------------------------------------------- pick for me

const AUTO = [["offer", "Offer a better one", "You get a message with a button. Nothing changes until you click it."],
  ["switch", "Switch by itself", "It moves to a better model that is already on this PC, once nobody is waiting for an answer. It never downloads by itself."],
  ["off", "Do nothing", "No messages about slow models."]];

function autoTab() {
  const A = M.data.auto || { picks: {}, mode: "offer" };
  const p = A.picks[M.goal] || {};
  const now = (M.data.models || []).find((r) => r.loaded);
  const same = now && p.listed_as === now.name;
  const poor = now && (["slow", "tight", "too_big"].includes(now.fit?.level) || (A.advice && A.advice.now === now.name));
  return [
    h("div.lab-toolbar", {}, h("h3.grow", {}, "What do you want to use it for?")),
    h("div.mp-chips", { role: "group", "aria-label": "What for" }, Object.entries(A.picks).map(([k, g]) => h("button.mp-chip", { type: "button",
      "aria-pressed": String(M.goal === k), onclick: () => { M.goal = k; draw(); } }, g.label))),
    p.id ? h("div.lab-card.mp-pick", {},
      h("div.mp-pick-main", {},
        h("span.hint", {}, "Best fit for this PC"),
        h("h3", {}, p.name), whoLine(p.origin), h("p", {}, `${p.why}.`),
        h("p.hint", {}, p.have ? "Already on this PC." : `${p.size_gb} GB to download. It is checked for malware before it is used.`)),
      h("div.mp-pick-do", {}, p.loaded ? h("span.mp-tag.ok", {}, icon("i-check"), "In use now")
        : canEdit() ? h("button.btn.primary", { type: "button", onclick: () => use(p, now) }, icon(p.have ? "i-bolt" : "i-download"), p.have ? "Use it" : "Download and use it") : null))
      : h("p.lab-empty", {}, "Nothing in the library suits this PC for that. Another PC on your network could run the AI instead (Settings → Server)."),
    now && !same ? h("p.hint.mp-now", {}, h("b", {}, `In use now: ${now.name}. `),
      poor ? h("span.warn", {}, `${A.advice?.now === now.name ? A.advice.text : now.fit.reason}`) : "It runs fine here too; changing is up to you.") : null,
    h("h4", {}, "When the model in use runs badly on this PC"),
    h("div.mp-modes", { role: "radiogroup", "aria-label": "When a model runs badly" }, AUTO.map(([k, t, note]) => h("label.mp-mode", {},
      h("input", { type: "radio", name: "mp-auto", checked: A.mode === k, disabled: !canEdit(), onchange: () => run(() => act({ action: "auto", mode: k }, "Saved.")) }),
      h("span", {}, h("b", {}, t), h("span.hint", {}, note))))),
    h("p.hint", {}, "How it picks: the model has to fit this PC's memory and run at a usable speed. Of those, the ones this app is built and tested with come first. It doesn't rank how clever they are, but Model Comparison can compare them on your own questions."),
  ];
}

async function use(p, now) {
  const text = p.have ? `${now ? `${now.name} is put away and ` : ""}${p.name} is loaded. An answer that is going on is finished first.`
    : `${p.size_gb} GB is downloaded in the background, checked for malware, and then loaded. You can keep chatting meanwhile. Nothing that is here now is removed.`;
  if (!(await ask({ title: p.have ? `Use ${p.name}?` : `Download ${p.name}?`, text, ok: p.have ? "Use it" : "Download" }))) return;
  await run(() => act({ action: "use", id: p.id }, (x) => (x.have ? `Changing to ${x.name}` : x.queued ? `${x.name} downloads after the current one.` : `Downloading ${x.name}…`)));
  M.app.pollStatus?.();
}

async function run(fn) {
  try { return await fn(); } catch (x) { toast(x.message || String(x), { error: true, ms: 8000 }); return null; }
}

// ---------------------------------------------------------------- installed

function installedTab() {
  const rows = M.data.models || [];
  const orphans = M.data.orphans || [];
  return [
    h("div.lab-toolbar", {}, h("h3.grow", {}, `Installed (${rows.filter((r) => r.have).length} of ${rows.length} downloaded)`),
      h("button.btn", { type: "button", onclick: () => { M.tab = "library"; draw(); } }, icon("i-plus"), "Get more models")),
    rows.length ? h("div.mp-rows", {}, [...rows].sort((a, b) => b.loaded - a.loaded || b.have - a.have).map(modelCard)) : h("p.lab-empty", {}, "No models yet: get one from the Repo."),
    orphans.length ? h("div.lab-sub", {},
      h("h4", {}, `Not used by any model (${gb(orphans.reduce((s, o) => s + o.bytes, 0))})`),
      h("p.hint", {}, "Files in the models folder that no model in the list points to: old downloads, unfinished parts (.part) or files that failed a check (.bad)."),
      orphans.map((o) => h("div.lab-listrow", {},
        h("span.grow.mono", {}, o.path + (o.folder ? `/ (${o.files} file${o.files === 1 ? "" : "s"})` : "")),
        h("span.hint", {}, gb(o.bytes)),
        canEdit() ? h("button.btn.small.danger", { type: "button", onclick: () => removeOrphan(o) }, icon("i-trash"), "Delete") : null))) : null,
  ];
}

function modelCard(r) {
  const state = r.downloading ? h("span.tag", {}, "Downloading") : r.have ? h("span.tag", {}, "Downloaded")
    : r.partial ? h("span.tag.warn", {}, "Partly downloaded") : h("span.tag.muted", {}, "Not downloaded");
  const prof = r.profiles[0];
  const facts = [r.bytes ? gb(r.bytes) : null, r.moe ? `mixture of experts (${moeWords(r)})` : null, r.mmproj ? "reads pictures" : null, r.context ? `${Math.round(r.context / 1024)}k context` : null,
    r.profiles.length ? `used by ${r.profiles.join(", ")}` : "no profile uses it"].filter(Boolean);
  const poor = r.have && ["slow", "tight", "too_big"].includes(r.fit?.level);
  return h("div.mp-inst", {},
    h("div.mp-inst-main", {},
      h("div.mp-inst-name", {}, h("b", {}, r.name), r.loaded ? h("span.tag", {}, "In use") : r.have ? null : state, r.have && r.fit ? h("span", { title: r.fit.reason }, fitTag(r.fit)) : null),
      whoLine(r.origin),
      h("p.hint", { title: `${r.label}\n${r.folder}` }, facts.join(" · ")),
      r.note ? h("p.hint", {}, r.note) : null,
      poor ? h("p.hint", {}, `${r.fit.reason}. `, h("button.linkish", { type: "button", onclick: () => { M.tab = "auto"; draw(); } }, "Find a better one")) : null,
      checkRow(r)),
    h("div.row", {},
      !r.have && !r.downloading && canEdit() ? h("button.btn.small.primary", { type: "button",
        onclick: () => run(() => act({ action: "download", name: r.name }, (x) => (x.queued ? `${r.name} will download after the current one.` : `Downloading ${r.name}…`))) },
        icon("i-download"), r.partial ? "Resume download" : "Download") : null,
      r.have && !r.loaded && prof ? h("button.btn.small", { type: "button", title: `Load profile ${prof}`,
        onclick: () => run(async () => { await M.app.api.serverAction({ action: "load", profile: prof }); toast(`Loading ${prof}…`); }) },
        icon("i-bolt"), "Load") : null,
      canEdit() ? h("button.btn.small.danger", { type: "button", onclick: () => removeModel(r) }, icon("i-trash"), "Remove") : null));
}

async function removeModel(r) {
  if (r.loaded) return toast(`${r.name} is loaded right now: load another model or free the memory first.`, { error: true, ms: 8000 });
  if (r.profiles.length) {
    return ask({ title: `${r.name} is used by ${r.profiles.length === 1 ? "a profile" : "profiles"}`,
      text: `Point ${r.profiles.join(", ")} at another model first (Settings → Models & profiles), or delete ${r.profiles.length === 1 ? "that profile" : "those profiles"}. Then remove the model.`, ok: "OK", cancel: "Close" });
  }
  await openEditor({
    title: `Remove ${r.name}?`,
    intro: r.bytes
      ? `This deletes ${gb(r.bytes)} of model files (${r.files.length} file${r.files.length === 1 ? "" : "s"}) from ${r.folder} and takes ${r.name} off the list. `
        + "Files another model still uses are kept. config.toml is backed up first, so you can download it again later; the deleted files can't be brought back."
      : `${r.name} has no files on disk; this only takes it off the list (config.toml is backed up first).`,
    fields: [{ id: "confirm", label: `Type ${r.name} to confirm`, required: true, placeholder: r.name }],
    ok: r.bytes ? "Delete files and remove" : "Remove",
    danger: true,
    onSave: async (f) => {
      if (f.confirm.trim() !== r.name) throw new Error(`Type ${r.name} exactly.`);
      await act({ action: "remove", name: r.name, confirm: f.confirm.trim() },
        (x) => `${r.name} removed${x.freed ? `: ${gb(x.freed)} freed` : ""}.${x.failed?.length ? ` Couldn't delete: ${x.failed.join(", ")}` : ""}`);
      return true;
    },
  });
}

async function removeOrphan(o) {
  const nm = o.path.split("/").pop();
  await openEditor({
    title: `Delete ${nm}?`,
    intro: `No model in the list uses it. This deletes ${gb(o.bytes)}${o.folder ? ` (the whole folder, ${o.files} file${o.files === 1 ? "" : "s"})` : ""} for good.`,
    fields: [{ id: "confirm", label: `Type ${nm} to confirm`, required: true, placeholder: nm }],
    ok: "Delete", danger: true,
    onSave: async (f) => {
      if (f.confirm.trim() !== nm) throw new Error(`Type ${nm} exactly.`);
      await act({ action: "remove_orphan", path: o.path, confirm: f.confirm.trim() }, (x) => `Deleted: ${gb(x.freed)} freed.`);
      return true;
    },
  });
}

// ---------------------------------------------------------------- library

const RANK = { good: 0, ok: 1, slow: 2, tight: 3, unknown: 4, no_space: 5, too_big: 6 };

/** A mixture-of-experts model in words: "35B in all, 3B at work per word"; "" for any other model. Pure. */
export const moeWords = (e) => (!e?.moe ? "" : [e.total_b ? `${Math.round(e.total_b)}B in all` : "", e.active_b ? `${e.active_b}B at work per word` : "only a part at work per word"].filter(Boolean).join(", "));

function libraryTab() {
  const lib = M.data.library || [];
  const F = M.filter;
  const kinds = M.data.kinds || { text: "Text and chat" };
  const kindOf = (e) => e.type || "text";
  const ofKind = (k) => lib.filter((e) => !k || kindOf(e) === k).length;
  const base = lib.filter((e) => (!F.kind || kindOf(e) === F.kind) && (!F.source || (F.source === "ollama") === !!e.source.ollama)
    && (!F.fits || ["good", "ok"].includes(e.fit?.level)) && (!F.tag || tagsOf(e).includes(F.tag)) && (!F.moe || e.moe));
  const count = new Map();
  for (const e of lib) count.set(e.maker, 0);
  for (const e of base) count.set(e.maker, count.get(e.maker) + 1);
  const makers = [...count].sort((x, y) => y[1] - x[1] || x[0].localeCompare(y[0]));
  const shown = base.filter((e) => !F.maker || e.maker === F.maker);
  const groups = makers.map(([k]) => [k, shown.filter((e) => e.maker === k).sort((x, y) => RANK[x.fit?.level] - RANK[y.fit?.level])]).filter(([, es]) => es.length);
  const set = (k, v) => { M.filter[k] = v; draw(); };
  const chip = (v, text, n) => h("button.mp-chip", { type: "button", "aria-pressed": String(F.maker === v), disabled: !n && F.maker !== v,
    onclick: () => set("maker", v) }, text, h("span.hint", {}, String(n)));
  return [
    h("form.lab-toolbar.mp-search", { onsubmit: (e) => { e.preventDefault(); search(); } },
      h("input.grow", { type: "search", value: M.q, placeholder: "Search all of Hugging Face, e.g. gemma or muse", "aria-label": "Search Hugging Face",
        oninput: (e) => { M.q = e.target.value; } }),
      h("button.btn", { type: "submit", disabled: M.searching }, icon("i-search"), M.searching ? "Searching…" : "Search")),
    M.results ? searchResults() : null,
    h("div.mp-chips.mp-kinds", { role: "group", "aria-label": "Kind of model" },
      [["", "Every kind"], ...Object.entries(kinds)].map(([k, text]) => h("button.mp-chip", { type: "button", "aria-pressed": String(F.kind === k),
        disabled: !ofKind(k), onclick: () => { M.filter.kind = k; M.filter.source = k === "text" ? "hf" : ""; draw(); } }, text, h("span.hint", {}, String(ofKind(k)))))),
    F.kind && F.kind !== "text" ? h("p.hint", {}, "These are other kinds of AI model, shown so you can see what exists. Greyed ones need an engine this app doesn't have yet, so they have no Install; "
      + "speech and voice models are installed from Settings → Voice. Pictures and videos made with code work today: ask any model, it uses make_media.") : null,
    h("div.mp-chips", { role: "group", "aria-label": "Maker" }, chip("", "All makers", base.length), makers.map(([k, n]) => chip(k, k, n))),
    h("div.lab-toolbar.mp-filters", {},
      h("select", { "aria-label": "Good for", onchange: (e) => set("tag", e.target.value) },
        h("option", { value: "" }, "Good for anything"), Object.entries(TAGS).map(([k, t]) => h("option", { value: k, selected: F.tag === k }, t))),
      h("select", { "aria-label": "Source", onchange: (e) => set("source", e.target.value) },
        [["hf", "From Hugging Face"], ["ollama", "From Ollama"], ["", "Both places"]].map(([v, t]) => h("option", { value: v, selected: F.source === v }, t))),
      h("label.lab-check", {}, h("input", { type: "checkbox", checked: F.fits, onchange: (e) => set("fits", e.target.checked) }), "Runs well here"),
      h("label.lab-check", {}, h("input", { type: "checkbox", checked: F.moe, onchange: (e) => set("moe", e.target.checked) }), "Mixture of experts"),
      h("button.linkish", { type: "button", onclick: () => { M.tab = "auto"; draw(); } }, "Pick one for me")),
    F.moe ? h("p.hint", {}, "A mixture of experts is a big model that uses only a few of its parts for each word. It knows what a big model knows and writes about as fast as a small one. "
      + "It still needs the memory of a big one; this app keeps the parts in normal memory, so a small graphics card is enough.") : null,
    ...(groups.length ? groups.map(([k, es]) => h("section.mp-group", {}, h("h4", {}, k), h("div.lab-cards", {}, es.map(libCard))))
      : [h("p.lab-empty", {}, "Nothing matches. ", h("button.linkish", { type: "button", onclick: () => { M.filter = { kind: "", maker: "", source: "hf", fits: false, tag: "", moe: false }; draw(); } }, "Show everything"))]),
    h("p.hint", {}, `Nothing is downloaded until you click Install. Every download is compared with the original and checked for malware before it is used. Sizes were read on ${M.data.checked || "?"}; "Runs well" is worked out from this PC's memory and graphics card.`),
    h("div.lab-sub", {}, h("h4", {}, "Any model from the Ollama library"),
      h("form.mp-row", { onsubmit: (e) => { e.preventDefault(); if (M.ollama.trim()) install({ link: "ollama:" + M.ollama.trim().replace(/^ollama:/i, "") }); } },
        h("input.grow", { type: "text", value: M.ollama, placeholder: "name:tag, e.g. gemma4:12b", "aria-label": "Ollama model name",
          oninput: (e) => { M.ollama = e.target.value; } }),
        h("button.btn", { type: "submit" }, "Look it up")),
      h("p.hint", {}, "The name and tag from ollama.com/library. Its file is read from Ollama's registry and checked (SHA-256).")),
  ];
}

function libCard(e) {
  const src = e.source.hf ? `Hugging Face · ${e.source.hf}${e.source.file ? ` · ${e.source.file}` : ""}` : `Ollama · ${e.source.ollama}`;
  if ((e.type || "text") !== "text") {
    const here = e.with === "voice";
    return h("div.lab-card.mp-card.mp-lib" + (here ? "" : ".mp-off"), { title: here ? "" : "This app can't run this kind of model yet" },
      h("b", { title: src }, e.name, h("span.tag.muted", {}, (M.data.kinds || {})[e.type] || e.type)),
      whoLine(e.origin),
      h("span.hint", {}, e.about),
      h("span.hint" + (here ? "" : ".mp-needs"), {}, e.runs || "This app can't run it yet."),
      e.gated ? h("span.hint", {}, "You accept the maker's terms on Hugging Face before it can be downloaded.") : null,
      h("div.mp-tags", {}, licence(e.license)),
      h("div.mp-foot", {}, h("span.hint", {}, `${e.size_gb >= 1 ? e.size_gb + " GB" : Math.round(e.size_gb * 1000) + " MB"}`)));
  }
  return h("div.lab-card.mp-card.mp-lib", {},
    h("b", { title: src }, e.name, e.installed ? h("span.tag", {}, "Installed") : e.listed ? h("span.tag.muted", {}, "In the list") : null),
    whoLine(e.origin),
    h("span.hint", {}, e.about),
    e.moe ? h("span.hint", {}, `Mixture of experts: ${moeWords(e)}`) : null,
    h("div.mp-tags", {}, tagsOf(e).filter((t) => TAGS[t] && t !== "chat").map((t) => h("span.mp-tag", {}, TAGS[t])), licence(e.license)),
    h("div.mp-foot", {}, h("span.hint", { title: e.fit?.reason || "" }, fitTag(e.fit), ` ${e.size_gb} GB`),
      canEdit() && !e.installed ? h("button.btn.small" + (["good", "ok"].includes(e.fit?.level) ? ".primary" : ""), { type: "button", onclick: () => install({ id: e.id }) }, icon("i-download"), "Install…") : null));
}

async function search() {
  if (!M.q.trim()) return;
  M.searching = true; draw();
  const r = await run(() => api.post({ action: "search", q: M.q.trim() }));
  M.searching = false;
  if (r) M.results = r.results || [];
  draw();
}

function searchResults() {
  return h("div.lab-sub", {},
    h("div.mp-row", {}, h("h4.grow", {}, `Hugging Face: "${M.q}" (${M.results.length})`),
      h("button.btn.small", { type: "button", onclick: () => { M.results = null; draw(); } }, icon("i-x"), "Close")),
    M.results.length ? M.results.map((r) => h("div.lab-listrow", {},
      h("span.grow", {}, h("span.mono", {}, r.repo), whoLine(r.origin), h("span.hint", {}, `${r.license ? `${r.license} · ` : ""}${r.vision ? "reads pictures · " : ""}${r.downloads.toLocaleString()} downloads · updated ${r.updated}${r.moe ? " · mixture-of-experts" : ""}`)),
      h("button.btn.small", { type: "button", onclick: () => install({ link: r.repo }) }, "Look…")))
      : h("p.hint", {}, "No GGUF models found. Try fewer or other words."));
}

// ---------------------------------------------------------------- add by link

function linkTab() {
  return h("div.lab-form", {},
    h("h3", {}, "Add a model from a link"),
    h("p.hint", {}, "Paste any of these. You'll see what it is, how big, and whether it runs well here before anything downloads."),
    h("ul.hint.mp-list", {},
      h("li", {}, "A Hugging Face model: huggingface.co/owner/name (or one .gguf file in it), or just owner/name"),
      h("li", {}, "An Ollama model: ollama.com/library/name:tag, or name:tag"),
      h("li", {}, "A direct https link to a .gguf file on any public site (it must really be a GGUF model file; it is only downloaded, never run)")),
    h("form.mp-row", { onsubmit: (e) => { e.preventDefault(); if (M.link.trim()) install({ link: M.link.trim() }); } },
      h("input.grow", { type: "text", value: M.link, placeholder: "https://huggingface.co/owner/name-GGUF", "aria-label": "Link",
        oninput: (e) => { M.link = e.target.value; } }),
      h("button.btn.primary", { type: "submit" }, "Look it up")));
}

// ---------------------------------------------------------------- install

async function install(what) {
  if (!canEdit()) return toast("Installing works on the PC that runs the AI.", { error: true });
  toast("Looking it up…", { ms: 2500 });
  const r = await run(() => api.post({ action: "look", ...what }));
  if (!r?.found) return;
  const f = r.found;
  const free = M.data.machine?.disk_free_gb;
  const fields = [];
  if (f.kind === "hf") {
    fields.push({ id: "quant", label: "File", type: "select", value: f.quant,
      options: f.quants.map((q) => [q.quant, `${q.label} · ${gb(q.bytes)}${q.files > 1 ? ` · ${q.files} parts` : ""} · ${(FIT[q.fit?.level] || FIT.unknown)[0]}`]),
      hint: "Smaller files load faster and need less memory; bigger ones answer a little better." });
    if (f.mmproj?.length) fields.push({ id: "mmproj", label: "Image input (vision file)", type: "select", value: f.mmproj_pick ?? "",
      options: [["", "None"], ...f.mmproj.map((x) => [x, x])] });
  }
  if (f.kind === "ollama" && f.vision) fields.push({ id: "vision", label: `Also download the image-input file (${f.vision_gb} GB)`, type: "check", value: true });
  fields.push(
    { id: "name", label: "Name in the app", value: f.name, required: true, hint: "Lower-case letters, digits, '.', '_' or '-'." },
    { id: "context", label: "Context (tokens)", type: "number", min: 512, max: 1048576, step: 512, value: f.context || 8192,
      hint: "How much it keeps in mind. On a 6 GB graphics card, past ~64k gets slow." },
    { id: "cpu_moe", label: "Keep the expert weights in system memory (mixture-of-experts models)", type: "check", value: !!f.moe,
      hint: f.guessed ? "Guessed from the name." : "" },
    { id: "profile", label: "Also make a profile for it (optional)", value: "", placeholder: "e.g. gemma", hint: "A profile is what you pick in the top bar." },
    { id: "download", label: "Download it now (in the background; you can keep chatting)", type: "check", value: true });
  const where = f.kind === "hf" ? `Hugging Face · ${f.repo}` : f.kind === "ollama" ? `Ollama library · ${f.ollama}` : `${f.host} · ${f.url}`;
  await openEditor({
    title: `Install ${f.kind === "hf" ? f.repo.split("/")[1] : f.kind === "ollama" ? f.ollama : f.url.split("/").pop()}`,
    fields: [h("div.mp-found", {},
      h("p.mono.hint", {}, where),
      h("p", {}, fitTag(f.fit), " ", f.size_gb ? `${f.size_gb} GB` : "Size unknown", f.fit?.reason ? ` · ${f.fit.reason}` : "",
        free != null ? ` · ${free} GB free on disk` : ""),
      f.origin ? h("p", {}, whoLine(f.origin)) : null,
      f.scan ? h("p" + (f.scan.ok === false ? ".bad" : ".hint"), {}, `${f.scan.text}. The file is checked again on this PC after the download.`) : h("p.hint", {}, "The file is checked for malware on this PC after the download."),
      f.engine_knows === false ? h("p.bad", {}, `This app's engine doesn't know this kind of model (${f.arch}) yet, so it won't load.`) : null,
      f.better ? h("p.notice.mp-better", {}, h("span.grow", {}, `${f.better.name} suits this PC better${f.better.have ? " and is already here" : ` (${f.better.size_gb} GB)`}.`),
        h("button.btn.small", { type: "button", onclick: (e) => { e.target.closest("dialog")?.close(); M.tab = "auto"; M.goal = "everyday"; draw(); } }, "Show me")) : null), ...fields],
    ok: "Install",
    onSave: async (v) => {
      const body = { action: "install", found: f, name: v.name.trim(), context: v.context || 8192, cpu_moe: !!v.cpu_moe,
        download: !!v.download, profile: (v.profile || "").trim() || undefined };
      if (f.kind === "hf") { body.quant = v.quant; if (v.mmproj) body.mmproj = v.mmproj; }
      if (f.kind === "ollama") body.vision = !!v.vision;
      await act(body, (x) => `${x.name} added${x.profile ? ` with profile ${x.profile}` : ""}${v.download ? (x.queued ? ": it downloads after the current one" : ": downloading") : ""}.`);
      M.tab = "installed";
      draw();
      return true;
    },
  });
}
