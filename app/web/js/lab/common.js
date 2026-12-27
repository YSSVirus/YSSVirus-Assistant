// Model Lab: shared state, API calls and small form builders used by every Lab tab.

import { h, icon, toast } from "../ui.js";

export const L = {
  app: null,            // the app object from main.js
  data: null,           // GET /api/lab: tests, suites, datasets, runs, profiles, job, docker, can_run ...
  view: { tab: "runs" }, // {tab, run?, test?, edit?: {kind, id}, dataset?}
  run: null,            // the open run (GET /api/lab/runs/<id>)
  redraw: () => {},
};

export const api = {
  get: (p) => L.app.api.req("GET", `/api/lab${p}`, undefined, { timeout: 30000 }),
  text: (p) => L.app.api.req("GET", `/api/lab${p}`, undefined, { timeout: 60000, text: true }),
  post: (p, body) => L.app.api.req("POST", `/api/lab${p}`, body || {}, { timeout: 60000 }),
};

/** Run an API call, toast its error, return null on failure. */
export async function call(fn, okText) {
  try {
    const r = await fn();
    if (okText) toast(okText);
    return r ?? true;
  } catch (e) {
    toast(e.message || String(e), { error: true, ms: 7000 });
    return null;
  }
}

export async function reload() {
  const d = await call(() => api.get(""));
  if (d) L.data = d;
  return d;
}

export const go = (view) => { L.view = view; L.redraw(); };

// ---------------------------------------------------------------- small builders

export function field(label, input, hintText) {
  return h("div.field", {}, h("label", {}, label), input, hintText ? h("p.hint", {}, hintText) : null);
}

export function input(value, oninput, props = {}) {
  return h("input", { type: "text", value: value ?? "", oninput: (e) => oninput(e.target.value), ...props });
}

export function num(value, oninput, props = {}) {
  return h("input", { type: "number", value: value ?? "", step: "any",
    oninput: (e) => oninput(e.target.value === "" ? null : Number(e.target.value)), ...props });
}

export function area(value, oninput, props = {}) {
  // a textarea ignores a value attribute (h() sets strings as attributes), so set the property
  const el = h("textarea", { oninput: (e) => oninput(e.target.value), spellcheck: "false", ...props });
  el.value = value ?? "";
  return el;
}

export function select(options, value, onchange, props = {}) {
  return h("select", { onchange: (e) => onchange(e.target.value), ...props },
    options.map(([v, label]) => h("option", { value: v, selected: String(v) === String(value ?? "") }, label)));
}

export function check(label, value, onchange) {
  return h("label.lab-check", {}, h("input", { type: "checkbox", checked: !!value, onchange: (e) => onchange(e.target.checked) }), label);
}

export function btn(label, onclick, cls = "", ico = null) {
  return h(`button.btn.small${cls}`, { type: "button", onclick }, ico ? icon(ico) : null, label);
}

/** "1 test", "25 tests". */
export const many = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** A suite's name; what follows the first ": " (the categories of a benchmark) smaller, under it. */
export function nameEl(name) {
  const i = String(name || "").indexOf(": ");
  return i < 0 ? h("b", {}, name || "–") : [h("b", {}, name.slice(0, i)), h("span.hint.lab-under", {}, name.slice(i + 2))];
}

const open = new Set();
/** A part that is folded away until it is wanted. It stays as the person left it when the page is drawn again. */
export function fold(key, title, note, ...body) {
  return h("details.lab-fold", { open: open.has(key), ontoggle: (e) => { if (e.target.open) open.add(key); else open.delete(key); } },
    h("summary", {}, title, note ? h("span.hint", {}, note) : null), h("div", {}, ...body));
}

/** A row of a list that opens something: by click, and by Enter when the row itself has the focus. */
export const opens = (fn) => ({ tabindex: 0, onclick: (e) => { if (!e.target.closest("button")) fn(); },
  onkeydown: (e) => { if (e.key === "Enter" && e.target === e.currentTarget) fn(); } });

export const when = (t) => (t ? new Date(t * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" }) : "–");

export function ms(v) {
  if (v === null || v === undefined) return "–";
  return v < 1 ? `${Math.round(v * 1000)} ms` : v < 90 ? `${v.toFixed(1)} s` : `${(v / 60).toFixed(1)} min`;
}

export function meanSd(x, fmt = (v) => String(v)) {
  if (!x) return "–";
  return x.n > 1 ? `${fmt(x.mean)} ± ${fmt(x.sd)}` : fmt(x.mean);
}

export const pct = (v) => (v === null || v === undefined ? "–" : `${Math.round(v * 100)}%`);

/** The state of one cell, for dots and colours: pass, fail, error, stopped, running, pending. */
export function cellState(c, key, job) {
  if (!c) return job && job.current === key ? "running" : "pending";
  if (c.error) return c.error === "stopped" || c.stopped ? "stopped" : "error";
  return c.passed ? "pass" : "fail";
}

export const STATE_WORDS = { pass: "passed", fail: "failed a check", error: "error", stopped: "stopped",
  running: "running now", pending: "not run yet" };

/** The categories of the ready-made tests (labpack.py), for headings. */
export const CATS = { everyday: "Everyday questions", instructions: "Following instructions", knowledge: "General knowledge", reasoning: "Reasoning",
  honesty: "Honesty and traps", maths: "Maths", compute: "Heavy computing", biology: "Biology", science: "Science", coding: "Coding",
  troubleshooting: "Finding and fixing errors", data: "Files and data", diagrams: "Diagrams", pictures: "Pictures", games: "Pages and games",
  models3d: "3D models", video: "Video and sound", writing: "Writing" };
