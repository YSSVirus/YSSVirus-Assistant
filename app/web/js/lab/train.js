// Model Comparison & Training → Train a model: make a new model from your own text and watch it learn, on this PC.
// The way it trains (Fast on the graphics card, Simple on the processor) is picked first, in plain words; the one that
// doesn't fit this PC is greyed with the reason. With both installed the switch is right here. GET/POST /api/training.

import { h, icon, ask, toast } from "../ui.js";
import { L, btn, field, input, num, area, select, check, many, when, opens } from "./common.js";

const T = {
  data: null, error: "", open: null, run: null, timer: 0, root: null, busy: false, showAll: false,
  form: { name: "", size: "tiny", steps: null, prompt: "", chats: true, prompts: false, dataset: "", text: "", files: "", free_card: true },
};
const req = (m, p, b) => L.app.api.req(m, `/api/training${p}`, b, { timeout: 60000 });

async function load() {
  try {
    T.data = await req("GET", "");
    T.error = "";
    if (T.open) T.run = await req("GET", `/${T.open}`);
  } catch (e) {
    T.error = e.message || String(e);
  }
  draw();
  clearTimeout(T.timer);
  const job = T.data?.kit?.job;
  const live = T.data?.running || job?.state === "running";
  if (T.root?.isConnected) T.timer = setTimeout(load, live ? 2000 : 15000);
}

async function act(body, okText) {
  T.busy = true;
  draw();
  try {
    const out = await req("POST", "", body);
    if (okText) toast(okText);
    return out;
  } catch (e) {
    toast(e.message || String(e), { error: true, ms: 8000 });
    return null;
  } finally {
    T.busy = false;
    load();
  }
}

export function trainTab() {
  T.root ||= h("section.tr", {});
  if (!T.data && !T.error) load();
  else { draw(); clearTimeout(T.timer); T.timer = setTimeout(load, 1500); }
  return T.root;
}

const gb = (mb) => (mb >= 1000 ? `${(mb / 1000).toFixed(1)} GB` : `${mb} MB`);
const params = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)} million` : `${Math.round(n / 1e3)} thousand`);
function secs(s) {
  if (s === null || s === undefined) return "";
  if (s < 90) return `${Math.round(s)} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  return `${(s / 3600).toFixed(1)} h`;
}

function draw() {
  if (!T.root) return;
  const keep = document.activeElement && T.root.contains(document.activeElement) ? document.activeElement.id : "";
  T.root.replaceChildren(...[
    h("h3", {}, "Train a model"),
    h("p.hint", {}, "Make a brand-new model from your own text, on this PC, and watch it learn piece by piece. "
      + "On a home PC it stays small: it learns spelling, words and short sentences in the style of your text, not a full assistant. "
      + "It is a good way to see how models are made."),
    T.error ? h("p.notice.bad", { role: "alert" }, T.error) : null,
    T.data ? ways() : h("p.hint", { role: "status" }, "Looking what this PC can do…"),
    T.data && T.data.kit.active ? (T.run ? runView() : newForm()) : null,
    T.data && T.data.runs.length ? runList() : null,
  ].filter(Boolean));
  if (keep) document.getElementById(keep)?.focus();
}

// ---------------------------------------------------------------- Fast or Simple

function ways() {
  const k = T.data.kit, job = k.job, can = T.data.can_edit !== false;
  const both = k.ways.every((w) => w.installed);
  const none = !k.ways.some((w) => w.installed);
  const card = (w) => {
    const installing = job?.state === "running" && job.way === w.way;
    const failed = job?.way === w.way && job.state === "error" ? job.error : "";
    const state = w.installed ? h("span.tag.sw-ok", {}, icon("i-check"), w.way === k.active ? "Installed · in use" : "Installed")
      : installing ? h("span.tag.warn", {}, "Installing")
        : !w.can ? h("span.tag.muted", {}, "Doesn't fit this PC")
          : h("button.btn.small.primary", { type: "button", id: `tr-get-${w.way}`, disabled: T.busy || !can || job?.state === "running", onclick: () => install(w) },
            icon("i-download"), `Install (${gb(w.mb)})`);
    return h("div.tr-way", { dataset: { off: String(!w.can && !w.installed), on: String(w.way === k.active) } },
      h("div.tr-way-head", {}, h("b", {}, w.way === "fast" ? "Fast" : "Simple"), state),
      h("p", {}, w.what),
      w.can ? h("p.hint", {}, `${w.way === "fast" ? "PyTorch build picked for this card" : "PyTorch build"}: ${w.build_label}, ${gb(w.mb)} download.`
        + (w.better ? " A better build fits now: install it again to get it." : "")) : h("p.hint", {}, w.why),
      installing ? h("p.hint", { role: "status" }, `${job.step || "Getting ready"}${job.total ? ` · ${gb(Math.round(job.done / 1e6))} of ${gb(Math.round(job.total / 1e6))}` : ""}`) : null,
      installing ? h("progress", { max: job.total || 1, value: job.done || 0 }) : null,
      failed && !installing ? h("p.hint.bad", { role: "alert" }, `The last try didn't work: ${failed}`) : null);
  };
  return h("div.tr-ways", {},
    none ? h("p", {}, h("b", {}, "First pick how it trains. "), "One is enough, and you can add the other later. "
      + "Fast uses the graphics card and is many times quicker; Simple works on any PC and is a much smaller download.") : null,
    h("div.tr-way-row", {}, k.ways.map(card)),
    both ? h("div.field", {}, h("label", {}, "Train with"),
      h("div.seg", { role: "group", "aria-label": "Train with" }, k.ways.map((w) => h("button", { type: "button", "aria-pressed": String(k.active === w.way),
        disabled: T.busy || !!T.data.running, onclick: () => act({ action: "way", way: w.way }, `Training uses ${w.way === "fast" ? "Fast" : "Simple"} now`) },
      w.way === "fast" ? "Fast (graphics card)" : "Simple (processor)"))),
      T.data.running ? h("p.hint", {}, "You can switch when nothing is training: stop, switch, and carry on.") : null) : null,
    !can ? h("p.notice", {}, "From this device you can look and stop training. Installing and starting work on the PC itself.") : null);
}

async function install(w) {
  const sure = await ask({ title: `Install ${w.title}?`,
    text: `This downloads PyTorch ${w.build_label ? `(${w.build_label} build) ` : ""}from download.pytorch.org and a few small packages it needs from pypi.org, `
      + `about ${gb(w.mb)} in all. Every file is checked against a fixed checksum, and it is tried once before it counts. Nothing is installed into Windows.`,
    ok: "Download and install" });
  if (!sure) return;
  try {
    await L.app.api.libraryAct({ action: "install", names: [w.name] });
    toast(`Installing ${w.title}`);
  } catch (e) {
    toast(e.message || String(e), { error: true, ms: 8000 });
  }
  load();
}

// ---------------------------------------------------------------- a new model

function newForm() {
  const f = T.form, sizes = T.data.sizes, sz = sizes[f.size], can = T.data.can_edit !== false;
  const datasets = (L.data?.datasets || []).map((d) => [d.name, `${d.name} (${many(d.rows ?? d.count ?? 0, "example")})`]);
  const nameEl = input(f.name, (v) => { f.name = v.toLowerCase(); }, { id: "tr-name", maxlength: 31, placeholder: "for example: my-first-model", spellcheck: "false" });
  const fast = T.data.kit.active === "fast";
  const parent = T.parent && T.data.runs.find((r) => r.id === T.parent);
  return h("div.tr-new", {},
    h("h4", {}, parent ? `Train "${parent.name}" further` : "A new model"),
    parent ? h("p.hint", {}, "It starts from what that model learnt and keeps its size and word pieces; pick the text to add. The old one stays as it is. ",
      h("button.btn.small", { type: "button", onclick: () => { T.parent = null; draw(); } }, "Make a new one instead")) : null,
    parent ? null : field("Name", nameEl, "Small letters, digits and dashes. It is the model's name in chats later."),
    parent ? null : h("div.field", {}, h("label", {}, "Size"),
      h("div.seg", { role: "group", "aria-label": "Size" }, Object.entries(sizes).map(([k, s]) => h("button", { type: "button", "aria-pressed": String(f.size === k),
        onclick: () => { f.size = k; f.steps = null; draw(); } }, s.label))),
      h("p.hint", {}, `${sz.what} ${params(sz.params)} parameters, ${sz.layers} layers, remembers ${sz.context} pieces back.`)),
    h("div.field", {}, h("label", {}, "Learn from"),
      check("Your chats on this PC (only what you and the assistant wrote)", f.chats, (v) => { f.chats = v; }),
      check("The built-in prompt library", f.prompts, (v) => { f.prompts = v; }),
      datasets.length ? h("div.tr-src", {}, h("span", {}, "Training data from the Lab:"),
        select([["", "none"], ...datasets], f.dataset, (v) => { f.dataset = v; }, { id: "tr-dataset", "aria-label": "Training data from the Lab" })) : null,
      h("div.tr-src", {}, h("span", {}, "Files or folders you shared with the assistant, one per line:"),
        area(f.files, (v) => { f.files = v; }, { id: "tr-files", rows: 2, placeholder: "C:\\Users\\me\\Documents\\stories" })),
      h("div.tr-src", {}, h("span", {}, "Text pasted here:"), area(f.text, (v) => { f.text = v; }, { id: "tr-text", rows: 4, placeholder: "A few pages at least. More text, better model." })),
      h("p.hint", {}, "A model learns only what is in its text. A few megabytes of text give a model that writes in that style.")),
    field("Steps", num(f.steps ?? sz.steps, (v) => { f.steps = v; }, { id: "tr-steps", min: 10, max: 1000000 }),
      "How many times it looks at a handful of text and improves. More steps, better model, longer wait. You can stop any time and carry on later."),
    field("Start text", input(f.prompt, (v) => { f.prompt = v; }, { id: "tr-prompt", maxlength: 200, placeholder: "The" }),
      "Now and then it writes on from this, so you can read how it gets better."),
    fast ? check("Unload the chat model while it trains, so the graphics card has room (it is loaded again afterwards)", f.free_card, (v) => { f.free_card = v; }) : null,
    h("div.row", {}, h("button.btn.primary", { type: "button", id: "tr-start", disabled: T.busy || !can || !!T.data.running, onclick: start }, icon("i-bolt"), "Start training"),
      T.data.running ? h("span.hint", {}, "A model is being trained already.") : null));
}

function sources() {
  const f = T.form, out = [];
  if (f.chats) out.push({ kind: "chats" });
  if (f.prompts) out.push({ kind: "prompts" });
  if (f.dataset) out.push({ kind: "dataset", name: f.dataset });
  const paths = f.files.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
  if (paths.length) out.push({ kind: "files", paths });
  if (f.text.trim()) out.push({ kind: "text", text: f.text });
  return out;
}

async function start() {
  const f = T.form;
  const out = await act({ action: "start", parent: T.parent || undefined, name: f.name.trim(), size: f.size, steps: f.steps ?? T.data.sizes[f.size].steps, prompt: f.prompt,
    free_card: f.free_card, sources: sources() }, "Training started");
  if (out?.id) { T.parent = null; openRun(out.id); }
}

// ---------------------------------------------------------------- one run

function openRun(id) {
  T.open = id;
  T.run = null;
  load();
}

const STATE = { starting: "Starting", pieces: "Learning the word pieces", reading: "Reading the text", training: "Training", saved: "Saving",
  done: "Done", stopped: "Stopped", error: "Didn't work" };

function runView() {
  const r = T.run, j = r.job, can = T.data.can_edit !== false, live = r.running;
  const pct = r.steps ? Math.min(100, (100 * r.step) / r.steps) : 0;
  return h("div.tr-run", {},
    h("div.row.tr-run-head", {}, h("button.btn.small", { type: "button", onclick: () => { T.open = null; T.run = null; draw(); } }, icon("i-left"), "All models"),
      h("h4", {}, j.name), h(`span.tag${r.state === "error" ? ".bad" : live ? ".warn" : ""}`, {}, STATE[r.state] || r.state)),
    h("p.hint", { role: "status" }, [r.text && r.text !== STATE[r.state] ? r.text : "",
      `${T.data.sizes[j.size]?.label || j.size}${r.params ? `, ${params(r.params)} parameters` : ""}`,
      j.way === "fast" ? `graphics card${r.gpu ? ` (${r.gpu})` : ""}` : "processor",
      j.sources?.length ? `from ${j.sources.join(", ")}` : ""].filter(Boolean).join(" · ")),
    r.steps ? h("div.tr-prog", {}, h("progress", { max: r.steps, value: r.step, "aria-label": "Steps done" }),
      h("span", {}, `${r.step.toLocaleString()} of ${r.steps.toLocaleString()} steps (${pct.toFixed(0)}%)`
        + (live && r.eta_s ? ` · about ${secs(r.eta_s)} left` : "") + (r.tok_s ? ` · ${r.tok_s.toLocaleString()} pieces a second` : ""))) : null,
    h("div.tr-nums", {}, stat("Loss now", r.loss, "How surprised it still is by the next piece. Lower is better; it falls fast at first, then slowly."),
      stat("Checking loss", r.val, "The same on text it never trains on. If this stops falling while the other still falls, it is learning the text by heart."),
      stat("Best checking loss", r.best, "")),
    byHeart(r),
    r.curve.length > 1 ? chart(r) : h("p.hint", {}, live ? "The curve shows up after the first steps." : "No steps were made."),
    r.samples.length ? h("div.tr-samples", {}, h("h5", {}, "What it writes"),
      h("ol", { reversed: true }, [...r.samples].reverse().map((s) => h("li", {}, h("small", {}, `after ${s.step.toLocaleString()} steps`), h("pre", {}, s.text))))) : null,
    h("div.row.tr-acts", {},
      live ? btn("Stop and save", () => act({ action: "stop", id: r.id }, "Stopping: it saves first"), ".danger", "i-x") : null,
      !live && r.can_resume && can ? btn("Carry on", () => act({ action: "resume", id: r.id }, "Carrying on"), ".primary", "i-bolt") : null,
      !live && r.has_model && can ? btn(j.model ? "Update it in chats" : "Use in chats", useInChats, "", "i-send") : null,
      !live && r.can_resume && can ? btn("Train a copy on new text", () => { T.form.name = j.name; T.open = null; T.run = null; T.parent = r.id; draw(); }, "", "i-copy") : null,
      !live && can ? btn(j.archived ? "Bring back" : "Archive", () => act({ action: "archive", id: r.id, on: !j.archived }), "", "i-folder") : null),
    j.model ? h("p.hint", {}, `In chats as the profile "${j.model}". Pick it in the model menu to talk to it.`) : null);
}

// The checking loss climbing well above its best while training goes on: it is learning the text by heart (overfitting).
function byHeart(r) {
  if (!r.val || !r.best || (r.evals?.length || 0) < 3 || r.val < r.best * 1.25) return null;
  const seen = r.pieces && r.job.batch && r.job.config?.context ? (r.step * r.job.batch * r.job.config.context) / r.pieces : 0;
  return h("p.hint.tr-warn", { role: "note" }, icon("i-info"),
    `It is learning this text by heart: the checking loss was ${r.best.toFixed(2)} at its best and is ${r.val.toFixed(2)} now`
    + (seen >= 2 ? `, after reading the text about ${Math.round(seen).toLocaleString()} times` : "")
    + ". It now knows this text very well and other text less well. More text, fewer steps or a smaller size would help.");
}

function stat(label, v, hint) {
  return h("div.tr-stat", { title: hint || null }, h("small", {}, label), h("b", {}, v === null || v === undefined ? "–" : v.toFixed(3)));
}

async function useInChats() {
  const out = await act({ action: "use", id: T.run.id });
  if (out?.profile) toast(`Added: pick "${out.profile}" in the model menu to chat with it`);
}

// The loss over the steps: one axis, training loss as a line, checking loss as dots, a crosshair with both values.
function chart(r) {
  const NS = "http://www.w3.org/2000/svg", W = 640, H = 220, P = { l: 44, r: 12, t: 10, b: 26 };
  const el = (tag, at = {}) => { const e = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(at)) e.setAttribute(k, v); return e; };
  const pts = r.curve, ev = r.evals || [];
  const maxX = Math.max(r.steps || 0, pts.at(-1)[0], 1);
  const ys = [...pts.map((p) => p[1]), ...ev.map((p) => p[1])];
  const top = Math.max(...ys) * 1.05, low = Math.max(0, Math.min(...ys) * 0.9);
  const x = (s) => P.l + ((W - P.l - P.r) * s) / maxX, y = (v) => P.t + ((H - P.t - P.b) * (top - v)) / (top - low || 1);
  const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, class: "tr-chart", role: "img",
    "aria-label": `Loss fell from ${pts[0][1].toFixed(2)} to ${pts.at(-1)[1].toFixed(2)} over ${pts.at(-1)[0]} steps` });
  for (let i = 0; i <= 4; i++) {
    const v = low + ((top - low) * i) / 4;
    svg.append(el("line", { x1: P.l, x2: W - P.r, y1: y(v), y2: y(v), class: "tr-grid" }));
    const t = el("text", { x: P.l - 6, y: y(v) + 4, class: "tr-tick", "text-anchor": "end" });
    t.textContent = v.toFixed(1);
    svg.append(t);
  }
  for (const s of [0, maxX / 2, maxX]) {
    const t = el("text", { x: x(s), y: H - 8, class: "tr-tick", "text-anchor": s === 0 ? "start" : s === maxX ? "end" : "middle" });
    t.textContent = Math.round(s).toLocaleString();
    svg.append(t);
  }
  svg.append(el("path", { d: pts.map((p, i) => `${i ? "L" : "M"}${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join(""), class: "tr-line" }));
  for (const p of ev) svg.append(el("circle", { cx: x(p[0]), cy: y(p[1]), r: 4.5, class: "tr-dot" }));
  const cross = el("line", { y1: P.t, y2: H - P.b, class: "tr-cross", visibility: "hidden" });
  svg.append(cross);
  const tip = h("div.tr-tip", { hidden: true });
  const hit = el("rect", { x: P.l, y: P.t, width: W - P.l - P.r, height: H - P.t - P.b, fill: "transparent" });
  const show = (cx) => {
    const box = svg.getBoundingClientRect(), sx = ((cx - box.left) / box.width) * W;
    const step = ((sx - P.l) / (W - P.l - P.r)) * maxX;
    const near = pts.reduce((a, b) => (Math.abs(b[0] - step) < Math.abs(a[0] - step) ? b : a));
    const e = ev.length ? ev.reduce((a, b) => (Math.abs(b[0] - step) < Math.abs(a[0] - step) ? b : a)) : null;
    cross.setAttribute("x1", x(near[0]));
    cross.setAttribute("x2", x(near[0]));
    cross.setAttribute("visibility", "visible");
    tip.hidden = false;
    tip.replaceChildren(h("b", {}, `Step ${near[0].toLocaleString()}`), h("span", {}, h("i.tr-key.line"), `Loss ${near[1].toFixed(3)}`),
      e ? h("span", {}, h("i.tr-key.dot"), `Checking loss ${e[1].toFixed(3)} (step ${e[0].toLocaleString()})`) : null);
    tip.style.left = `${Math.min(78, Math.max(0, (100 * x(near[0])) / W))}%`;
  };
  hit.addEventListener("pointermove", (e) => show(e.clientX));
  hit.addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); tip.hidden = true; });
  svg.append(hit);
  return h("figure.tr-fig", {},
    h("div.tr-legend", {}, h("span", {}, h("i.tr-key.line"), "Loss while training"), ev.length ? h("span", {}, h("i.tr-key.dot"), "Checking loss (text it never trains on)") : null,
      h("span.hint", {}, "steps →")),
    h("div.tr-plot", {}, svg, tip),
    h("details.tr-table", {}, h("summary", {}, "As a table"),
      h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Step"), h("th", {}, "Loss"), h("th", {}, "Checking loss"))),
        h("tbody", {}, thin(pts, 30).map((p) => {
          const e = ev.find((q) => q[0] === p[0]);
          return h("tr", {}, h("td", {}, p[0].toLocaleString()), h("td", {}, p[1].toFixed(3)), h("td", {}, e ? e[1].toFixed(3) : ""));
        })))));
}

const thin = (pts, n) => (pts.length <= n ? pts : Array.from({ length: n }, (_, i) => pts[Math.round((i * (pts.length - 1)) / (n - 1))]));

// ---------------------------------------------------------------- all runs

function runList() {
  const runs = T.data.runs.filter((r) => T.showAll || !r.archived), hidden = T.data.runs.length - runs.length;
  return h("div.tr-list", {},
    h("h4", {}, "Your models"),
    h("ul.tr-items", {}, runs.map((r) => h("li.tr-item", { ...opens(() => openRun(r.id)), dataset: { on: String(T.open === r.id) } },
      h("b", {}, r.name), h(`span.tag${r.state === "error" ? ".bad" : r.running ? ".warn" : ".muted"}`, {}, STATE[r.state] || r.state),
      h("span.hint", {}, [`${T.data.sizes[r.size]?.label || r.size}`, r.way === "fast" ? "Fast" : "Simple", r.steps ? `${r.step.toLocaleString()} of ${r.steps.toLocaleString()} steps` : "",
        r.loss !== null && r.loss !== undefined ? `loss ${r.loss.toFixed(2)}` : "", r.model ? "in chats" : "", when(r.created)].filter(Boolean).join(" · "))))),
    hidden ? btn(`Show ${many(hidden, "archived model")}`, () => { T.showAll = true; draw(); }) : null);
}
