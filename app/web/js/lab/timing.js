// Model Lab: where the time went. Per variant (averages, spread, fastest and slowest, the difference from a baseline),
// per test and per round (one bar split into reading, writing, actions and everything else), what the PC was doing,
// and the whole run. The first half is plain sums and words (tests/lab_timing_cases.mjs), the second draws them.
// Every value is a number from the run (testruns.py cell_timing); what an older run didn't record is a dash.

import { h, copyText, download, toast } from "../ui.js";
import { L, api, call, btn, select, when } from "./common.js";
import { resName } from "./res.js";

export const PARTS = [["read", "Reading"], ["write", "Writing"], ["actions", "Actions"], ["other", "Everything else"]];
const SAME = 0.03; // a smaller difference than this is called "about the same"
const none = (v) => v === null || v === undefined || Number.isNaN(v);

// ---------------------------------------------------------------- words

/** Milliseconds in words: "820 ms", "7.1 s", "3 min 20 s", "1 h 5 min". */
export function dur(ms) {
  if (none(ms)) return "–";
  if (ms < 999.5) return `${Math.round(ms)} ms`;
  if (ms < 59950) return `${(ms / 1000).toFixed(1)} s`;
  const s = Math.round(ms / 1000);
  if (s < 3600) return `${Math.floor(s / 60)} min${s % 60 ? ` ${s % 60} s` : ""}`;
  const m = Math.round(s / 60);
  return `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`;
}

export const rate = (v) => (none(v) ? "–" : `${v >= 100 ? Math.round(v) : v.toFixed(1)} tokens/s`);
const gb = (mb) => (none(mb) ? "–" : `${(mb / 1024).toFixed(1)} GB`);
const percent = (v) => (none(v) ? "–" : `${Math.round(v)}%`);
const clock = (t) => (t ? new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "–");
export const fromTo = (t) => (t?.started ? `${clock(t.started)} to ${clock(t.finished)}` : "");

/** How `v` compares with `base`: {dir: "faster" | "slower" | "same", text}, or null when one is missing.
 * kind "time": less is faster. kind "speed": more is faster. */
export function diffWords(base, v, kind = "time") {
  if (none(base) || none(v) || base <= 0 || v < 0) return null;
  const change = kind === "time" ? (base - v) / base : (v - base) / base;
  if (Math.abs(change) < SAME) return { dir: "same", text: "about the same" };
  const dir = change > 0 ? "faster" : "slower";
  const times = v / base;
  if (times >= 2) return { dir, text: `${times.toFixed(1)}× as ${kind === "time" ? "long" : "fast"}` };
  return { dir, text: `${Math.round(Math.abs(change) * 100)}% ${dir}` };
}

/** What the engine really got, in words. */
export function gotWords(got) {
  if (!got) return "";
  const bits = [];
  if (!none(got.on_gpu) && got.layers) bits.push(`${got.on_gpu} of ${got.layers} ${got.moe ? "expert layers" : "layers"} on the GPU`);
  else if (got.gpu === false) bits.push("not on the GPU");
  if (got.context) bits.push(`chat memory ${got.context.toLocaleString("en-US")}`);
  if (got.threads) bits.push(`${got.threads} threads`);
  if (got.cores) bits.push(`${got.cores} cores`);
  if (got.priority) bits.push(`${got.priority === "below" ? "below normal" : got.priority} priority`);
  if (got.short_mb) bits.push(`${got.short_mb} MB less GPU memory free than asked`);
  if (got.soft_error) bits.push(got.soft_error);
  return bits.join(" · ");
}

// ---------------------------------------------------------------- sums

/** The times of one finished test, also from a run that only kept the total. Null when it didn't finish. */
export function timesOf(c) {
  if (!c || c.error || c.stopped) return null;
  if (c.timing) return c.timing;
  const s = c.stats || {};
  if (none(s.seconds)) return null;
  return { total_ms: s.seconds * 1000, first_text_ms: s.first_ms ?? null, write_tps: s.tok_s ?? null, written_tokens: s.gen_tokens ?? null };
}

/** The four parts of a time, or null when they weren't recorded: they always add up to the total. */
export function partsOf(t) {
  if (!t || none(t.read_ms)) return null;
  return PARTS.map(([k, label]) => ({ k, label, ms: t[`${k}_ms`] || 0 }));
}

/** {mean, sd, n, min, max} like testruns._mean_sd, or null. */
export function stat(xs) {
  const v = xs.filter((x) => !none(x));
  if (!v.length) return null;
  const mean = v.reduce((a, b) => a + b, 0) / v.length;
  return { mean, sd: Math.sqrt(v.reduce((a, b) => a + (b - mean) ** 2, 0) / v.length), n: v.length, min: Math.min(...v), max: Math.max(...v) };
}

const cellsOf = (r, vi, tid = null) => Object.entries(r.cells || {})
  .filter(([k]) => { const [a, b] = k.split("/"); return Number(a) === vi && (tid === null || b === tid); });

/** The numbers of one variant: the run's own summary, or what an older run's tests recorded. */
export function variantTimes(r, vi) {
  const s = (r.summary || []).find((x) => x.variant === vi);
  if (s?.timing) return s.timing;
  const ts = cellsOf(r, vi).map(([, c]) => timesOf(c)).filter(Boolean);
  if (!ts.length) return null;
  return { n: ts.length, ...Object.fromEntries(METRICS.map(([k]) => [k, stat(ts.map((t) => t[k]))])) };
}

/** One number of a variant against the baseline's, over the tests both finished (else a variant that broke on the
 * long test would look faster). Returns diffWords plus n, the number of tests compared; null when there are none. */
export function against(r, base, vi, key, kind = "time") {
  if (base === vi) return null;
  const a = [], b = [];
  for (const [k, c] of cellsOf(r, vi)) {
    const x = timesOf(c)?.[key], y = timesOf(r.cells[k.replace(/^\d+/, String(base))])?.[key];
    if (none(x) || none(y)) continue;
    a.push(y); b.push(x);
  }
  const d = a.length ? diffWords(stat(a).mean, stat(b).mean, kind) : null;
  if (!d) return null;
  // say so when the averages next to it are over other tests than this comparison
  const all = [base, vi].every((i) => cellsOf(r, i).filter(([, c]) => timesOf(c)).length === a.length);
  return { ...d, n: a.length, text: all ? d.text : `${d.text} (on the ${a.length} both finished)` };
}

/** A variant's time on one test: one repeat, or (rep 0) the average of the repeats that finished. */
export function testTime(r, vi, tid, rep = 0) {
  if (rep) return timesOf(r.cells?.[`${vi}/${tid}/${rep}`]);
  const ts = cellsOf(r, vi, tid).map(([, c]) => timesOf(c)).filter(Boolean);
  if (ts.length < 2) return ts[0] || null;
  const mean = (k) => stat(ts.map((t) => t[k]))?.mean ?? null;
  return { ...Object.fromEntries(["total_ms", "read_ms", "write_ms", "actions_ms", "other_ms", "first_text_ms"].map((k) => [k, mean(k)])), n: ts.length };
}

/** The whole run: [[label, words]]. */
export function wholeRun(r) {
  const t = r.time || {};
  const tests = Object.values(r.cells || {}).map((c) => c.timing?.total_ms ?? (none(c.stats?.seconds) ? null : c.stats.seconds * 1000)).filter((x) => !none(x));
  const out = [["Started", r.started ? when(r.started) : "–"], ["Finished", r.finished ? when(r.finished) : r.started ? "still running" : "–"],
    ["Total", r.finished && r.started ? dur((r.finished - r.started) * 1000) : "–"],
    ["Running tests", tests.length ? dur(tests.reduce((a, b) => a + b, 0)) : "–"],
    ["Loading models", dur(t.loading_ms)], ["Waiting for chats", dur(t.waiting_ms)], ["Paused", dur(t.paused_ms)]];
  if (t.judging_ms) out.push(["Judging", dur(t.judging_ms)]);
  return out;
}

/** How long the variant's model took to load, and a word about it. */
export function loadOf(r, vi) {
  const s = r.setups?.[vi];
  if (!s) return { ms: null, note: "" };
  if (s.error) return { ms: null, note: "didn't load" };
  const ms = none(s.got?.load_seconds) ? s.load_ms : s.got.load_seconds * 1000;
  return { ms, note: s.already ? "was already loaded" : s.shared ? "same load as another variant" : "" };
}

const bare = (text) => text.replace(" tokens/s", "");
/** "± 0.4 s" and "7.1 s to 8.2 s"; empty when every test gave the same. */
const range = (x, fmt) => (!x || x.n < 2 || none(x.min) || fmt(x.min) === fmt(x.max) ? null : [`± ${bare(fmt(x.sd))}`, `${bare(fmt(x.min))} to ${bare(fmt(x.max))}`]);
const spread = (x, fmt) => { const r = range(x, fmt); return x ? `${fmt(x.mean)}${r ? ` ${r[0]} (${r[1]})` : ""}` : "–"; };
const METRICS = [["first_text_ms", "Time to first text", "time", dur], ["read_ms", "Reading", null, dur], ["read_tps", "Reading speed", "speed", rate],
  ["write_ms", "Writing", null, dur], ["write_tps", "Writing speed", "speed", rate], ["actions_ms", "Actions", null, dur],
  ["other_ms", "Everything else", null, dur], ["total_ms", "Total per test", "time", dur]];

/** Tests whose first request still found a saved prompt although the run compares resources: [keys]. */
export function reusedPrompts(r) {
  const vs = r.plan.suite.variants;
  if (r.plan.suite.fresh === false || new Set(vs.map((v) => JSON.stringify(v.frozen?.settings ?? null))).size < 2) return [];
  return Object.entries(r.cells || {}).filter(([, c]) => c.timing?.first_reused > 0).map(([k]) => k);
}

/** The whole report as plain text, to paste somewhere. */
export function reportText(r, base = 0) {
  const s = r.plan.suite, out = [`${s.name} (${r.id})`, ...wholeRun(r).map(([k, v]) => `${k}: ${v}`)];
  s.variants.forEach((v, vi) => {
    const t = variantTimes(r, vi), load = loadOf(r, vi), got = gotWords(r.setups?.[vi]?.got);
    out.push("", `${v.label}${vi === base && s.variants.length > 1 ? " (baseline)" : ""}`);
    if (resName(v)) out.push(`  Resources: ${resName(v)}${got ? ` (${got})` : ""}`);
    if (r.setups?.[vi]?.error) out.push(`  ${r.setups[vi].error}`);
    out.push(`  Model load: ${dur(load.ms)}${load.note ? ` (${load.note})` : ""}`);
    if (!t) { out.push("  No test finished."); return; }
    for (const [key, label, kind, fmt] of METRICS) {
      const d = kind ? against(r, base, vi, key, kind) : null;
      out.push(`  ${label}: ${spread(t[key], fmt)}${d ? `, ${d.text}` : ""}`);
    }
    out.push(`  Peak GPU memory: ${gb(t.gpu_peak_mb)}, lowest free RAM: ${none(t.ram_low_gb) ? "–" : `${t.ram_low_gb.toFixed(1)} GB`}, `
      + `average load: GPU ${percent(t.gpu_load)}, CPU ${percent(t.cpu_load)}`);
  });
  return `${out.join("\n")}\n`;
}

// ---------------------------------------------------------------- drawing

/** One bar: its length is the time against `max`, its pieces are the parts. The words under it say the same. */
export function barEl(t, max) {
  const parts = partsOf(t);
  const share = max > 0 ? Math.min(100, (t.total_ms / max) * 100) : 0;
  if (!parts) return h("div.lt-track", { "aria-hidden": "true" }, h("div.lt-bar", { style: `width:${share}%` }, h("i", { dataset: { part: "other" }, style: "flex-grow:1" })));
  return h("div.lt-track", { "aria-hidden": "true" }, h("div.lt-bar", { style: `width:${share}%` },
    parts.filter((p) => p.ms > 0).map((p) => h("i", { dataset: { part: p.k }, title: `${p.label}: ${dur(p.ms)}`, style: `flex-grow:${p.ms}` }))));
}

const key = (k, text) => h("span.lt-key", { dataset: { part: k } }, text);

/** The parts in words, each with its colour next to it. */
export function partsLine(t) {
  const parts = partsOf(t);
  if (!parts) return h("p.lt-parts.hint", {}, "This run only recorded the total.");
  return h("p.lt-parts", {}, parts.filter((p) => p.ms > 0).map((p) => key(p.k, `${p.label} ${dur(p.ms)}`)));
}

/** A name, its total, the bar and the parts. */
export function barRow(name, t, max, note = "") {
  return h("div.lt-row", {}, h("div.lt-row-head", {}, h("span", {}, name), note ? h("span.hint", {}, note) : null, h("b", {}, dur(t?.total_ms))),
    t ? [barEl(t, max), partsLine(t)] : h("p.lt-parts.hint", {}, "No finished test."));
}

/** For the comparison of one test: this test's time and every round of it. `max`: the longest one next to it. */
export function cellTiming(res, max, open, onopen) {
  const t = res.timing;
  if (!t) return null;
  const rounds = t.rounds || [], longest = Math.max(1, ...rounds.map((x) => x.total_ms));
  const read = [none(t.read_tokens) ? null : `read ${t.read_tokens.toLocaleString("en-US")} tokens at ${rate(t.read_tps)}`,
    t.reused_tokens ? `${t.reused_tokens.toLocaleString("en-US")} more were still in memory` : null,
    none(t.written_tokens) ? null : `wrote ${t.written_tokens.toLocaleString("en-US")} at ${rate(t.write_tps)}`,
    t.box_ms > 500 ? `starting the box took ${dur(t.box_ms)}` : null].filter(Boolean).join(" · ");
  const u = res.used || {};
  return h("div.lt-cell", {}, barRow("Time", t, max, fromTo(t)), read ? h("p.hint", {}, read) : null,
    none(u.gpu_peak_mb) && none(u.ram_low_gb) ? null : h("p.hint", {}, usedWords(u)),
    rounds.length > 1 ? h("details.lab-fold", { open: !!open, ontoggle: (e) => onopen?.(e.target.open) }, h("summary", {}, `Time per round (${rounds.length})`),
      h("div", {}, rounds.slice(0, 200).map((x, i) => barRow(`Round ${i + 1}`, x, longest, fromTo(x))),
        rounds.length > 200 ? h("p.hint", {}, `and ${rounds.length - 200} more`) : null)) : null);
}

const usedWords = (u) => `GPU memory up to ${gb(u.gpu_peak_mb)} · free RAM down to ${none(u.ram_low_gb) ? "–" : `${u.ram_low_gb.toFixed(1)} GB`} · `
  + `load: GPU ${percent(u.gpu_load)}, CPU ${percent(u.cpu_load)}`;

const ui = { run: "", base: 0, rep: 0 };

function metric(r, vi, t, k, fmt, kind) {
  const x = t?.[k];
  const d = kind ? against(r, ui.base, vi, k, kind) : null;
  return h("div.lt-num", {}, h("b", {}, x ? fmt(x.mean) : "–"),
    (range(x, fmt) || []).map((words) => h("span.hint", {}, words)),
    d ? h("span.lt-diff", { dataset: { dir: d.dir } },
      `${{ faster: "▲ ", slower: "▼ ", same: "" }[d.dir]}${d.text}`) : null);
}

function variantTable(r) {
  const s = r.plan.suite;
  const rows = s.variants.map((v, vi) => {
    const t = variantTimes(r, vi), load = loadOf(r, vi), setup = r.setups?.[vi];
    return h("tr", {},
      h("th", { scope: "row" }, h("b", {}, v.label), vi === ui.base && s.variants.length > 1 ? h("span.lab-state", {}, "baseline") : null,
        setup?.error ? h("div.hint.bad", {}, setup.error) : h("div.hint", {}, [resName(v), gotWords(setup?.got)].filter(Boolean).join(" · ")),
        setup?.got?.note ? h("div.hint", {}, setup.got.note) : null),
      h("td", {}, metric(r, vi, t, "total_ms", dur, "time")),
      h("td", {}, metric(r, vi, t, "first_text_ms", dur, "time")),
      h("td", {}, metric(r, vi, t, "read_tps", rate, "speed"), metric(r, vi, t, "read_ms", dur)),
      h("td", {}, metric(r, vi, t, "write_tps", rate, "speed"), metric(r, vi, t, "write_ms", dur)),
      h("td", {}, metric(r, vi, t, "actions_ms", dur)),
      h("td", {}, h("div.lt-num", {}, h("b", {}, dur(load.ms)), load.note ? h("span.hint", {}, load.note) : null)));
  });
  return h("div.lab-tablewrap", {}, h("table.lab-table.lt-table", {},
    h("caption", {}, "Average per finished test ± spread, then fastest to slowest. Loading the model is not part of a test's time. "
      + "Answers differ in length, so the speeds say more than the totals."),
    h("thead", {}, h("tr", {}, ["Variant", "Total", "First text (thinking counts)", "Reading", "Writing", "Actions", "Model load"].map((x) => h("th", { scope: "col" }, x)))),
    h("tbody", {}, rows)));
}

function testBars(r) {
  const s = r.plan.suite;
  const rows = s.tests.map((tid) => {
    const ts = s.variants.map((v, vi) => testTime(r, vi, tid, ui.rep));
    if (!ts.some(Boolean)) return null;
    const max = Math.max(1, ...ts.map((t) => t?.total_ms || 0));
    return h("section.lt-test", {}, h("h4", {}, r.plan.tests[tid].name),
      s.variants.map((v, vi) => barRow(v.label, ts[vi], max, ts[vi]?.n > 1 ? `average of ${ts[vi].n}` : fromTo(ts[vi]))));
  }).filter(Boolean);
  if (!rows.length) return null;
  return h("div.lt-tests", {},
    h("div.lab-toolbar", {}, h("h3", {}, "Where the time went"),
      s.repeat > 1 ? h("label.lab-inline", {}, "Show ", select([[0, "the average of all repeats"], ...Array.from({ length: s.repeat }, (_, i) => [i + 1, `repeat ${i + 1}`])],
        ui.rep, (x) => { ui.rep = Number(x); L.draw(); })) : null),
    h("p.lt-parts.lt-legend", {}, PARTS.map(([k, label]) => key(k, label))),
    h("p.hint", {}, "Everything else is starting the box, waiting for the engine and the app's own work. The bars of one test share a scale."), rows);
}

function usedTable(r) {
  const s = r.plan.suite, ts = s.variants.map((_, vi) => variantTimes(r, vi));
  if (!ts.some((t) => t && !(none(t.gpu_peak_mb) && none(t.ram_low_gb) && none(t.cpu_load)))) return null;
  return h("div.lab-tablewrap", {}, h("table.lab-table", {},
    h("caption", {}, "What the PC was doing during the tests, looked at about once a second (everything on the PC counts, not only the model)"),
    h("thead", {}, h("tr", {}, ["Variant", "Most GPU memory", "Least free RAM", "GPU load", "CPU load"].map((x, i) => h(i ? "th.num" : "th", { scope: "col" }, x)))),
    h("tbody", {}, s.variants.map((v, vi) => h("tr", {}, h("th", { scope: "row" }, v.label),
      h("td.num", {}, none(ts[vi]?.gpu_peak_mb) ? "–" : `${gb(ts[vi].gpu_peak_mb)} of ${gb(ts[vi].gpu_total_mb)}`),
      h("td.num", {}, none(ts[vi]?.ram_low_gb) ? "–" : `${ts[vi].ram_low_gb.toFixed(1)} GB`),
      h("td.num", {}, percent(ts[vi]?.gpu_load)), h("td.num", {}, percent(ts[vi]?.cpu_load)))))));
}

async function exportCsv(r) {
  const text = await call(() => api.text(`/runs/${r.id}/export`));
  if (typeof text === "string") download(`${r.id}.csv`, `\uFEFF${text.replace(/^\uFEFF/, "")}`, "text/csv"); // the mark tells Excel it's UTF-8
}

/** The timing report of a run: goes into the run's page. */
export function timingReport(r) {
  const s = r.plan.suite;
  if (ui.run !== r.id) Object.assign(ui, { run: r.id, base: 0, rep: 0 });
  if (ui.base >= s.variants.length) ui.base = 0;
  if (!Object.keys(r.cells || {}).length) return null;
  const reused = reusedPrompts(r);
  return h("section.lt", {},
    h("div.lab-toolbar", {}, h("h3", {}, "Timing"),
      s.variants.length > 1 ? h("label.lab-inline", {}, "Compare with ", select(s.variants.map((v, i) => [i, v.label]), ui.base,
        (x) => { ui.base = Number(x); L.draw(); })) : null,
      h("div.row", {}, btn("Export CSV", () => exportCsv(r), "", "i-download"),
        btn("Copy as text", async () => ((await copyText(reportText(r, ui.base))) ? toast("Report copied") : toast("Couldn't copy", { error: true })), "", "i-copy"))),
    h("dl.lt-whole", {}, wholeRun(r).map(([k, v]) => h("div", {}, h("dt", {}, k), h("dd", {}, v)))),
    reused.length ? h("p.hint.warn", {}, `${reused.length} test(s) started with a prompt the engine still had in memory, so their reading time isn't comparable.`) : null,
    variantTable(r), testBars(r), usedTable(r));
}
