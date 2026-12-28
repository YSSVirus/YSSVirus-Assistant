// Model Lab: one test of a run, every variant side by side. First what came out: the files it made, shown as what they are
// (web/js/show/), and the answer. Beside it the marks, the numbers and your rating, below it every step with the thinking.
// Nothing is folded away; what is long shows its beginning and says how much more there is.

import { h, iconBtn, askForm, toast } from "../ui.js";
import { renderMarkdown } from "../render.js";
import { drawMakes } from "../makes.js";
import { L, api, call, go, btn, ms, select, cellState, fold, pct, STATE_WORDS } from "./common.js";
import { showFiles, clamp } from "../show/show.js";
import { stepsOf, stepsEl } from "./steps.js";
import { variantBits } from "./lab.js";
import { cellTiming, dur } from "./timing.js";

const mdOf = (text) => { const el = h("div.md.lab-answer", { html: renderMarkdown(text) }); drawMakes(el); return el; };

const cache = new Map(); // `${run}|${key}` -> {result, files}
const loading = new Set();
const roundsOpen = new Set(); // cells whose time per round is open (the page is redrawn while a run goes)
const ui = { base: "", show: "answer" }; // base: variant index to diff against ("" = none)

async function load(run, key) {
  const k = `${run}|${key}`;
  if (cache.has(k) || loading.has(k)) return;
  loading.add(k);
  try {
    cache.set(k, await api.get(`/runs/${run}/cell?key=${encodeURIComponent(key)}&events=1`));
  } catch (e) {
    cache.set(k, { error: e.message });
  } finally {
    loading.delete(k);
    if (!comparePatch()) L.draw();
  }
}

const job_ = (r) => (L.data.job?.id === r.id ? L.data.job : null);

/** For the refresh every few seconds: what is on the page, in short. The same = leave the page alone, or a game that is
 *  being played, a video or a turned model would start again. A test that is running now is asked for its newest steps. */
export async function compareSign() {
  const r = L.run, tid = L.view.test, rep = L.view.rep || 1, job = L.data.job?.id === r?.id ? L.data.job : null;
  if (!r) return "";
  const keys = r.plan.suite.variants.map((_, vi) => `${vi}/${tid}/${rep}`), live = keys.find((k) => !r.cells[k] && job?.current === k);
  if (live) { const c = await api.get(`/runs/${r.id}/cell?key=${encodeURIComponent(live)}&events=1`).catch(() => null); if (c) cache.set(`${r.id}|${live}`, { ...c, live: true }); }
  return JSON.stringify([r.id, tid, rep, keys.map((k) => { const x = r.cells[k]; return x ? [x.passed, x.error, x.judge, x.score] : [job?.current === k, cache.get(`${r.id}|${k}`)?.events?.length]; })]);
}

function prepare(r, keys) {
  for (const k of keys) {
    const c = cache.get(`${r.id}|${k}`);
    if (c?.result && r.cells[k]?.judge && !c.result.judge) cache.delete(`${r.id}|${k}`); // judged since it was loaded
    if (c?.live && (r.cells[k] || job_(r)?.current !== k)) cache.delete(`${r.id}|${k}`); // it was running when this was loaded
    if (r.cells[k]) load(r.id, k);
  }
}

let drawn = null; // the columns on the page: {id, sigs, wrap}
const pageId = (r) => [r.id, L.view.test, L.view.rep || 1, ui.show].join("|");
const colSig = (r, k) => {
  const x = r.cells[k], c = cache.get(`${r.id}|${k}`);
  return JSON.stringify([x ? [x.passed, x.error, x.judge, x.score] : job_(r)?.current === k, c ? [c.live, c.events?.length, c.error, !!c.result] : null]);
};

/** Draw only the columns that changed, so what runs in the others goes on. False: the page has to be drawn anew. */
export function comparePatch() {
  const r = L.run;
  if (!r || !drawn?.wrap.isConnected || drawn.id !== pageId(r) || ui.show === "diff") return false;
  const s = r.plan.suite, keys = s.variants.map((_, vi) => `${vi}/${L.view.test}/${L.view.rep || 1}`);
  prepare(r, keys);
  const longest = Math.max(1, ...keys.map((k) => r.cells[k]?.timing?.total_ms || 0));
  keys.forEach((k, vi) => {
    const sig = colSig(r, k), old = drawn.wrap.children[vi];
    if (sig === drawn.sigs[vi]) return;
    old.end?.();
    old.replaceWith(column(r, s.variants[vi], vi, k, null, false, job_(r), longest));
    drawn.sigs[vi] = sig;
  });
  return true;
}

/** Newer steps have come in than the page shows. */
export const compareStale = () => [...cache.values()].some((c) => c.live && !c.drawn);

export function compareView() {
  const r = L.run;
  if (!r) return h("p.hint", {}, "Loading…");
  const s = r.plan.suite;
  const tid = L.view.test;
  const t = r.plan.tests[tid];
  const rep = L.view.rep || 1;
  const keys = s.variants.map((_, vi) => `${vi}/${tid}/${rep}`);
  prepare(r, keys);
  const job = job_(r);
  const two = s.variants.length > 1, at = s.tests.indexOf(tid), step = (n) => go({ tab: "runs", run: r.id, test: s.tests[at + n], rep: 1 });
  if (!two) ui.show = "answer";
  const head = h("div.lab-toolbar", {},
    iconBtn("i-left", "Back to the result", () => go({ tab: "runs", run: r.id })),
    h("h3", {}, t.name),
    h("div.row", {},
      s.repeat > 1 ? h("label.lab-inline", {}, "Try ", select(Array.from({ length: s.repeat }, (_, i) => [i + 1, String(i + 1)]), rep,
        (v) => go({ ...L.view, rep: Number(v) }))) : null,
      two ? h("label.lab-inline", {}, "Show ", select([["answer", "Answers"], ["diff", "Differences"]], ui.show,
        (v) => { ui.show = v; L.draw(); })) : null,
      ui.show === "diff" ? h("label.lab-inline", {}, "against ", select(s.variants.map((v, i) => [i, v.label]), ui.base || 0,
        (v) => { ui.base = v; L.draw(); })) : null,
      s.tests.length > 1 ? [h("span.hint", {}, `Test ${at + 1} of ${s.tests.length}`),
        h("button.btn.small", { type: "button", disabled: at < 1, onclick: () => step(-1) }, "Previous"),
        h("button.btn.small", { type: "button", disabled: at >= s.tests.length - 1, onclick: () => step(1) }, "Next")] : null));
  const long = t.turns.length > 1 || t.turns[0].length > 500;
  const task = h("div.lab-asked", {}, h("span.hint", {}, "What was asked"), h("div", {}, long ? `${t.turns[0].slice(0, 300)}…` : t.turns[0]),
    fold("cmp:task", long ? "All of it, and how it is checked" : "How it is checked", "",
      ...(long ? t.turns.map((x, i) => h("div.lab-turn", {}, t.turns.length > 1 ? h("span.hint", {}, `Message ${i + 1}`) : null, h("pre.lab-pre", {}, x))) : []),
      t.checks?.length ? h("ul.lab-checks", {}, t.checks.map((c) => h("li", {}, checkWords(c)))) : h("p.hint", {}, "By nobody but you."),
      t.rubric ? h("p.hint", {}, `For an AI judge: ${t.rubric}`) : null,
      h("p.hint", {}, t.tools ? `It could use files and commands in its box: ${t.box.image || L.data.image}, internet ${!t.box.network ? "off" : t.box.sites?.length ? `only ${t.box.sites.join(", ")}` : "ON"}, at most ${t.box.max_rounds} rounds and ${t.box.timeout} s.` : "Words only: no files or commands.")));
  const baseText = ui.show === "diff" ? textOf(r.id, keys[Number(ui.base || 0)]) : null;
  const longest = Math.max(1, ...keys.map((k) => r.cells[k]?.timing?.total_ms || 0));
  const cols = s.variants.map((v, vi) => column(r, v, vi, keys[vi], baseText, Number(ui.base || 0) === vi, job, longest));
  const wrap = h("div", { class: `lab-cols${two ? "" : " one"}`, style: `--cols:${Math.min(s.variants.length, 4)}` }, cols);
  drawn = { id: pageId(r), sigs: keys.map((k) => colSig(r, k)), wrap };
  return [head, task, wrap];
}

function textOf(run, key) {
  const c = cache.get(`${run}|${key}`);
  return c?.result ? c.result.answer || "" : null;
}

const CHECKS = { contains: "The answer contains", not_contains: "The answer doesn't contain", regex: "The answer matches", file_exists: "It made the file", file_contains: "The file contains",
  number: "The number is", choice: "The choice is", tool_called: "It used", tool_not_called: "It didn't use", max_rounds: "Rounds, at most", max_seconds: "Seconds, at most", max_tokens: "Tokens, at most",
  script: "A program checked it" };

function checkWords(c) {
  if (c.label) return c.label;
  const v = c.value !== undefined && c.kind !== "script" ? ` ${String(c.value).slice(0, 80)}` : "";
  return `${CHECKS[c.kind] || c.kind.replaceAll("_", " ")}${c.path ? ` ${c.path}${v ? ":" : ""}` : ""}${v}`;
}

const part = (title, note, ...kids) => h("section.lab-part", {}, h("h4", {}, title, note ? h("span.hint", {}, note) : null), ...kids);

function column(r, v, vi, key, baseText, isBase, job, longest) {
  const summary = r.cells[key];
  const st = cellState(summary, key, job);
  const head = h("div.lab-col-head", {},
    h("b", {}, v.label), h("span.lab-state", { dataset: { s: st } }, STATE_WORDS[st]),
    h("div.hint", {}, variantBits(v)));
  const full = cache.get(`${r.id}|${key}`);
  if (!summary) {
    const steps = full?.live ? stepsOf(full.events) : [];
    if (full?.live) full.drawn = true;
    return h("section.lab-col", {}, head, h("p.hint", { role: "status" }, st === "running" ? "Working on it now. New steps show up here by themselves." : "Not run (yet)."),
      steps.length ? stepsEl(`${r.id}|${key}`, steps) : null);
  }
  if (!full) return h("section.lab-col", {}, head, h("p.hint", {}, "Loading…"));
  if (full.error) return h("section.lab-col", {}, head, h("p.hint.bad", {}, full.error));
  const res = full.result, stats = res.stats || {}, files = full.files || [];
  const text = res.answer || "";
  const answer = part("Answer", "", baseText !== null && !isBase ? diffEl(baseText, text)
    : text ? clamp(mdOf(text), text.split("\n").reduce((n, l) => n + 1 + Math.floor(l.length / 110), 0), 30) : h("p.hint", {}, "It wrote no answer."));
  let made = null, end = null;
  if (files.length && full.show) {
    const el = showFiles({ base: full.show, files, count: full.count, folder: L.data.can_run ? full.folder : null }), n = files.filter((f) => !f.by).length;
    (L.leaving ||= []).push(end = el.end);
    made = part("What it made", n ? `${n} file${n === 1 ? "" : "s"}` : "no files of its own", el);
  }
  const own = files.some((f) => !f.by);
  const checks = res.checks || [], right = checks.filter((c) => c.ok).length;
  const marks = checks.length || res.judge ? part("Marks", checks.length ? `${right} of ${checks.length} right` : "",
    checks.length ? h("ul.lab-checks", {}, checks.map((c) => h("li", { dataset: { ok: String(c.ok) } },
      h("b", {}, c.ok ? "✓ " : "✗ ", checkWords(c)), c.score !== undefined && !c.ok ? ` (${pct(c.score)})` : null, c.detail ? h("div.hint.lab-detail", {}, c.detail) : null))) : null,
    res.judge ? h("p.lab-judge", {}, res.judge.score ? h("b", {}, `Judge ${res.judge.score}/10 `) : h("b", {}, "Judge: no score "),
      h("span.hint", {}, res.judge.reason || res.judge.error || "")) : null) : null;
  const numbers = part("Numbers", "", h("div.lab-stats", {},
    stat("Time", ms(stats.seconds)), stat("First text", stats.first_ms !== null && stats.first_ms !== undefined ? ms(stats.first_ms / 1000) : "–"),
    stat("Tokens", stats.gen_tokens ?? "–"), stat("Speed", stats.tok_s ? `${stats.tok_s}/s` : "–"),
    stat("Rounds", stats.rounds ?? 0), stat("Actions", stats.tool_calls ?? 0),
    ...extraStats(res).map(([k, v]) => stat(k, v))),
  cellTiming(res, longest, roundsOpen.has(`${r.id}|${key}`), (open) => roundsOpen[open ? "add" : "delete"](`${r.id}|${key}`)));
  const col = h("section.lab-col", {}, head,
    res.error ? h("p.hint.bad", {}, `Error: ${res.error}`) : null,
    res.notice ? h("p.hint", {}, res.notice) : null,
    h("div.lab-main", {}, ...(own ? [made, answer] : [answer, made]).filter(Boolean)),
    h("div.lab-side", {}, marks, numbers, part("Your opinion", "", ratingEl(r, key, res), h("div.row", {}, btn("Add to a dataset", () => toDataset(r, vi, key, res))))),
    h("div.lab-steps", {}, stepsEl(`${r.id}|${key}`, stepsOf(full.events, res))));
  col.end = end;
  return col;
}

const k1 = (n) => (n < 1000 ? String(n) : `${(n / 1000).toFixed(n < 10000 ? 1 : 0)}k`);
/** How full the memory got, what was done about it, and what the box was. [[name, words]]; nothing for runs from before v81. Pure. */
export function extraStats(res) {
  const m = res.memory, b = res.box, out = [];
  if (m?.most) out.push(["Fullest memory", m.holds ? `${k1(m.most)} of ${k1(m.holds)}` : k1(m.most)]);
  if (m && !m.on) out.push(["Managed", "no"]);
  if (m?.summaries) out.push(["Summed up", `${m.summaries}×`]);
  if (m?.shortened) out.push(["Shortened", `${m.shortened}×`]);
  if (m?.left_out) out.push(["Reading saved", `${k1(m.left_out)} chars`]);
  if (b) out.push(["Box start", !b.used ? "not needed" : b.ms ? dur(b.ms) : "–"]);
  return out;
}

const stat = (k, v) => h("div", {}, h("span", {}, k), h("b", {}, String(v)));

// ---------------------------------------------------------------- rating

function ratingEl(r, key, res) {
  const cur = res.rating || {};
  const st = { score: cur.score ?? null, thumbs: cur.thumbs || null, note: cur.note || "" };
  const save = async () => {
    const out = await call(() => api.post(`/runs/${r.id}/rate`, { key, ...st }), "Rating saved");
    if (out?.rating) {
      res.rating = out.rating;
      if (r.cells[key]) r.cells[key].rating = out.rating;
      el.replaceWith(ratingEl(r, key, res)); // only this: a game or a video on the page goes on
    }
  };
  const thumb = (val, label) => h("button.btn.small", { type: "button", "aria-pressed": String(st.thumbs === val),
    onclick: () => { st.thumbs = st.thumbs === val ? null : val; save(); } }, label);
  const el = h("div.lab-rate", {},
    thumb("up", "👍"), thumb("down", "👎"),
    select([["", "score"], ...Array.from({ length: 11 }, (_, i) => [i, String(i)])], st.score ?? "",
      (v) => { st.score = v === "" ? null : Number(v); save(); }, { "aria-label": "Score 0 to 10" }),
    h("input", { type: "text", value: st.note, placeholder: "Note (why)", "aria-label": "Note",
      onchange: (e) => { st.note = e.target.value; save(); } }));
  return el;
}

// ---------------------------------------------------------------- datasets

async function toDataset(r, vi, key, res) {
  const s = r.plan.suite;
  const others = s.variants.map((v, i) => [i, v.label]).filter(([i]) => i !== vi);
  const names = (L.data.datasets || []).map((d) => d.name);
  const f = await askForm({ title: "Add this answer to a dataset",
    text: `Saved as a training example: the task's messages and this answer. ${names.length ? `Existing: ${names.join(", ")}.` : ""} `
      + (others.length ? "To make a preference pair (for DPO), type the number of a worse column: " + others.map(([i, l]) => `${i} = ${l}`).join(", ") + "." : ""),
    ok: "Add", fields: [{ id: "name", label: "Dataset name" }, ...(others.length ? [{ id: "worse", label: "Worse column (optional)" }] : [])] });
  if (!f || !f.name.trim()) return;
  const t = r.plan.tests[L.view.test];
  const messages = [];
  t.turns.forEach((turn, i) => {
    messages.push({ role: "user", content: turn });
    const a = res.answers?.[i];
    if (a && i < t.turns.length - 1) messages.push({ role: "assistant", content: a.content || "" });
  });
  messages.push({ role: "assistant", content: res.answer || "" });
  const row = { messages, rating: res.rating?.score ?? (res.rating?.thumbs === "up" ? 8 : res.rating?.thumbs === "down" ? 2 : 0),
    source: `${r.id} ${key}`, note: res.rating?.note || "" };
  if (f.worse !== undefined && f.worse.trim() !== "") {
    const wi = Number(f.worse);
    const wk = key.replace(/^\d+\//, `${wi}/`);
    const worse = cache.get(`${r.id}|${wk}`)?.result;
    if (!worse) { toast("That column isn't loaded (or doesn't exist).", { error: true }); return; }
    row.rejected = worse.answer || "";
  }
  if (await call(() => api.post("/datasets", { name: f.name.trim(), rows: [row] }), `Added to ${f.name.trim()}`)) {
    const d = await api.get("").catch(() => null);
    if (d) L.data = d;
  }
}

// ---------------------------------------------------------------- word diff

/** The second text, with words not in the first marked as added and the first's missing words shown struck out. */
export function diffEl(a, b) {
  const A = a.split(/(\s+)/).filter((x) => x !== "");
  const B = b.split(/(\s+)/).filter((x) => x !== "");
  if (A.length * B.length > 4_000_000) {
    return h("div.lab-answer", {}, h("p.hint", {}, "Too long to compare word by word; showing the answer."), h("pre.lab-pre", {}, b));
  }
  const n = A.length, m = B.length;
  const dp = new Uint32Array((n + 1) * (m + 1));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      dp[i * (m + 1) + j] = A[i] === B[j] ? dp[(i + 1) * (m + 1) + j + 1] + 1
        : Math.max(dp[(i + 1) * (m + 1) + j], dp[i * (m + 1) + j + 1]);
    }
  }
  const out = h("div.lab-answer.lab-diff");
  let i = 0, j = 0;
  const push = (cls, text) => {
    const last = out.lastChild;
    if (last && last.dataset.k === cls) last.textContent += text;
    else out.append(h(cls === "same" ? "span" : cls === "add" ? "ins" : "del", { dataset: { k: cls } }, text));
  };
  while (i < n && j < m) {
    if (A[i] === B[j]) { push("same", B[j]); i++; j++; }
    else if (dp[(i + 1) * (m + 1) + j] >= dp[i * (m + 1) + j + 1]) { push("del", A[i]); i++; }
    else { push("add", B[j]); j++; }
  }
  while (i < n) push("del", A[i++]);
  while (j < m) push("add", B[j++]);
  return out;
}
