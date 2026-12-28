// Model Lab: a full page for shaping profiles (presets), saved tests and suites, unattended test runs in isolated
// boxes, side-by-side comparison and training datasets. Admins only; the server checks that too.

import { $, h, icon, iconBtn, ask } from "../ui.js";
import { watchHelp } from "../help.js";
import { thumb, codeClicks } from "../show/show.js";
import { L, api, call, reload, go, btn, when, ms, pct, cellState, many, nameEl, fold, opens, STATE_WORDS, CATS } from "./common.js";
import { benchTab, openBench } from "./bench.js";
import { compareView, compareSign, compareStale, comparePatch } from "./compare.js";
import { testsTab, suitesTab, profilesTab, startRunDialog, startEdit } from "./edit.js";
import { datasetsTab } from "./data.js";
import { wordsTab } from "./words.js";
import { trainTab } from "./train.js";
import { timingReport, wholeRun } from "./timing.js";
import { resName } from "./res.js";
import { restoreText } from "../settings/resources.js";

const TABS = [["runs", "Results"], ["bench", "Benchmark"], ["tests", "Tests"], ["suites", "Test sets"], ["profiles", "Profile extras"], ["datasets", "Training data"], ["train", "Train a model"], ["words", "Word by word"]];
let pollTimer = 0;

export function initLab(app) {
  L.app = app;
  L.redraw = () => draw();
  $("#lab-close").onclick = closeLab;
  codeClicks($("#lab-body"));
  watchHelp($("#lab-body"), "lab");
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("#lab").hidden && !document.querySelector("dialog[open]")) closeLab();
  });
}

export const isAdmin = (st) => st?.auth?.user?.role === "admin" || st?.auth?.mode === "off" || st?.auth?.mode === "token";

export async function openLab(view) {
  $("#lab").hidden = false;
  $("#app").dataset.lab = "open";
  if (view) L.view = view;
  $("#lab-body").replaceChildren(h("p.hint.lab-loading", {}, "Loading…"));
  await reload();
  draw();
  poll();
}

export function closeLab() {
  $("#lab").hidden = true;
  delete $("#app").dataset.lab;
  clearTimeout(pollTimer);
  leave();
  $("#lab-body").replaceChildren(); // a game or a video ends with the page
}

/** Refresh while a run is going (and the open run's details), every 2.5 s; slower otherwise. */
async function poll() {
  clearTimeout(pollTimer);
  if ($("#lab").hidden) return;
  const busy = ["queued", "running"].includes(L.data?.job?.state) || ["queued", "running"].includes(L.data?.gen?.state);
  pollTimer = setTimeout(async () => {
    if ($("#lab").hidden) return;
    const editing = L.view.edit || document.activeElement?.closest?.("#lab-body input, #lab-body textarea, #lab-body select");
    if (busy || L.view.run) {
      const d = await api.get("").catch(() => null);
      if (d) L.data = d;
      if (L.view.run) {
        const r = await api.get(`/runs/${L.view.run}`).catch(() => null);
        if (r) L.run = r;
      }
      const one = L.view.run && L.view.test, sign = one ? await compareSign() : "";
      if (one && (sign === shown || comparePatch())) { shown = sign; $("#lab-job")?.replaceChildren(...[jobCard()].filter(Boolean)); }
      else if (!editing) draw(sign);
    }
    poll();
  }, busy ? 2500 : 10000);
}

let shown = null; // what the page of one test shows, in short (compareSign)

/** What was open (a model, a game) lets go of what it holds. */
function leave() { for (const end of L.leaving || []) end(); L.leaving = []; }

function draw(sign = null) {
  if (!L.data) return;
  leave();
  shown = sign;
  if (sign === null && L.view.run && L.view.test) compareSign().then((s) => { if (shown !== null || !L.view.test) return; if (compareStale() && !comparePatch()) draw(s); else shown = s; });
  const tabs = $("#lab-tabs");
  tabs.replaceChildren(...TABS.map(([k, label]) => h("button", { type: "button", role: "tab",
    "aria-selected": String(L.view.tab === k), onclick: () => go({ tab: k }) }, label)));
  const body = $("#lab-body");
  const keep = body.scrollTop;
  let view;
  if (L.view.run && L.view.test) view = compareView();
  else if (L.view.run) view = runView();
  else view = { runs: runsTab, bench: benchTab, suites: suitesTab, tests: testsTab, profiles: profilesTab, datasets: datasetsTab, train: trainTab, words: wordsTab }[L.view.tab]();
  body.replaceChildren(...[h("div", { id: "lab-job" }, jobCard()), view].flat().filter(Boolean));
  body.scrollTop = keep;
}
L.draw = draw;

// ---------------------------------------------------------------- the run going now

function jobCard() {
  const j = L.data.job;
  if (!j || !["queued", "running"].includes(j.state)) return null;
  if (j.restoring) return restoreCard(j);
  const share = j.total ? j.done / j.total : 0;
  return h("div.lab-job", {},
    h("div.lab-job-head", {}, icon("i-bolt"),
      h("b", {}, `Testing: ${j.suite || "a test set"}`),
      h("span.hint", {}, `${j.done}/${j.total} · ${j.paused ? "paused" : j.phase || "working"}${j.profile ? ` · model: ${j.profile}` : ""}`),
      h("div.row", {},
        btn("Open", () => openRun(j.id)),
        j.paused ? btn("Resume", () => act(j.id, "resume")) : btn("Pause", () => act(j.id, "pause")),
        btn("Stop", async () => { if (await ask({ title: "Stop this run?", text: "The test going now is stopped; finished results stay.", ok: "Stop run", danger: true })) act(j.id, "stop"); }, ".danger"))),
    h("div.lab-bar", {}, h("i", { style: `width:${Math.round(share * 100)}%` })),
    h("p.hint", {}, "Chats keep working: between tests the run waits while an answer is being written. "
      + "The model may be switched while it runs; the one you had is loaded again at the end."));
}

/** At the end of a run: what it waits for before the model you had is loaded again, and the two ways out. */
function restoreCard(j) {
  return h("div.lab-job", {},
    h("p", {}, h("b", {}, restoreText(j.restoring))),
    h("div.lab-job-head", {},
      h("div.row", {},
        btn("Open", () => openRun(j.id)),
        btn("Apply now", () => restoreNow(j.id)),
        btn("Stop waiting", () => act(j.id, "stop")))),
    h("p.hint", {}, "Until then the last test's model and settings stay loaded, so that answer isn't cut off. "
      + "Stop waiting ends the run now; the model you had is loaded as soon as it's free, and you can cancel that in the menu under the model's name. "
      + "If you do, the last test's model and settings stay loaded until you choose others."));
}

async function restoreNow(id) {
  try {
    await api.post(`/runs/${id}/now`);
  } catch (x) {
    if (x.code !== "interrupts") { await call(() => { throw x; }); return; }
    const text = `${x.message[0].toUpperCase()}${x.message.slice(1)}. What was written so far stays, but that answer stops.`;
    if (!(await ask({ title: "Interrupt that answer?", text, ok: "Apply now", danger: true }))) return;
    await call(() => api.post(`/runs/${id}/now`, { confirm: true }));
  }
  await reload(); draw(); poll();
}

async function act(id, what) {
  if (await call(() => api.post(`/runs/${id}/${what}`))) { await reload(); draw(); poll(); }
}

export async function openRun(id) {
  const r = await call(() => api.get(`/runs/${id}`));
  if (!r) return;
  L.run = r;
  go({ tab: "runs", run: id });
  poll();
}

// ---------------------------------------------------------------- runs list

/** The three things people come here for, in their words. */
function ways() {
  const way = (ico, title, text, go) => h("button.lab-way", { type: "button", onclick: go }, icon(ico), h("b", {}, title), h("span.hint", {}, text));
  return h("div.lab-ways", {},
    way("i-flask", "How good is my model?", "Ready-made questions, puzzles, code and drawings, marked for you.", () => openBench(1)),
    way("i-chain", "Which one is better?", "The same tests on two or more profiles, side by side.", () => openBench(2)),
    way("i-edit", "Can it do my own task?", "Write what to ask and what the answer must contain, then run it.", () => startEdit("tests")));
}

const STATES = { done: "Finished", stopped: "Stopped", failed: "Failed", error: "Failed", running: "Running", queued: "Waiting", paused: "Paused" };
const stateTag = (s) => h("span.lab-state", { dataset: { s } }, STATES[s] || s);

/** One bar: a name, how much was right, and the number. */
function bar(label, share, text, best = false) {
  return h("div", { class: `lab-score${best ? " best" : ""}` },
    h("span.lab-score-name", { title: label }, label),
    h("span.lab-score-bar", {}, h("i", { style: `width:${Math.round((share || 0) * 100)}%` })),
    h("b", {}, text));
}

function runsTab() {
  const d = L.data;
  const dockerNote = d.docker?.ok ? null : h("p.hint", {}, `Tests that use files or commands run in a Docker box. ${d.docker?.how || "Docker isn't ready."}`);
  const top = [h("h3.lab-title", {}, "What do you want to find out?"), ways(), dockerNote,
    d.can_run ? null : h("p.hint", {}, "Tests start only on the PC that runs the AI (open the app there). From here you can watch, stop and compare."),
    h("div.lab-toolbar.lab-gap", {}, h("h3", {}, "Results"),
      h("div.row", {}, d.suites.length && d.can_run ? btn("Run a test set again…", () => startRunDialog(), "", "i-send") : null))];
  if (!d.runs.length) return [...top, h("div.lab-empty", {}, h("p", {}, "Nothing here yet. Pick one of the three above; the result shows up here."))];
  return [...top, h("div.lab-results", {}, d.runs.map((r) => {
    const list = r.summary || [];
    const top_ = Math.max(...list.map((s) => s.pass_rate ?? -1));
    return h("div.lab-result", { role: "button", ...opens(() => openRun(r.id)) },
      h("div.lab-result-what", {}, nameEl(r.suite),
        h("div.lab-result-when", {}, stateTag(r.state), h("span.hint", {}, `${when(r.started || r.created)} · ${r.state === "done" ? many(r.total, "answer") : `${r.done} of ${many(r.total, "answer")}`}`))),
      h("div.lab-scores", {}, list.length ? list.map((s) => bar(s.label, s.pass_rate, pct(s.pass_rate), list.length > 1 && s.pass_rate === top_ && list.some((x) => x.pass_rate < top_)))
        : h("span.hint", {}, r.error || "No answers yet")));
  }))];
}

// ---------------------------------------------------------------- one run

export function runView() {
  const r = L.run;
  if (!r || r.id !== L.view.run) return h("p.hint", {}, "Loading the run…");
  const s = r.plan.suite;
  const going = ["queued", "running"].includes(r.state);
  const head = h("div.lab-toolbar", {},
    iconBtn("i-left", "Back to the results", () => go({ tab: "runs" })),
    h("h3", {}, nameEl(s.name)),
    stateTag(r.state),
    h("span.hint", {}, `${when(r.started)} · ${r.done} of ${many(r.total, "answer")}${r.finished ? ` · took ${ms(r.finished - r.started)}` : ""}`
      + `${r.restored ? ` · ${r.restored} loaded again after` : ""}`),
    h("div.row", {},
      going && !r.restoring ? btn("Stop", () => act(r.id, "stop"), ".danger") : null,
      !going && L.data.can_run ? btn("Run again…", () => startRunDialog(null, r)) : null));
  const err = r.error ? h("p.hint.bad", {}, r.error) : null;
  return [head, err, verdict(r), gridTable(r), categoryTable(r), fold(`numbers:${r.id}`, "Speed and other numbers", "", summaryTable(r)), timing(r), planNote(r)];
}

const scoreOf = (s) => s.score ?? s.pass_rate ?? 0;

/** What came out, in a sentence or two: who did best, who was quickest, what went worst. Pure (lab_lists_cases.mjs). */
export function verdictText(r) {
  const list = (r.summary || []).filter((s) => s.cells);
  if (!list.length) return { head: ["queued", "running"].includes(r.state) ? "No answers yet." : "No test was finished.", more: [] };
  const more = [], sorted = [...list].sort((a, b) => scoreOf(b) - scoreOf(a)), best = sorted[0], cells = list.reduce((n, s) => n + s.cells, 0);
  let head;
  if (list.length === 1) head = `${best.label} got ${best.passed} of ${best.cells} right.`;
  else {
    const winners = sorted.filter((s) => Math.round(scoreOf(s) * 100) === Math.round(scoreOf(best) * 100));
    head = winners.length === list.length ? `They did equally well: ${pct(scoreOf(best))} each.`
      : winners.length > 1 ? `Best: ${winners.map((s) => s.label).join(" and ")}, ${pct(scoreOf(best))} each.`
        : `${best.label} did best: ${pct(scoreOf(best))}, then ${sorted[1].label} with ${pct(scoreOf(sorted[1]))}.`;
    const timed = list.filter((s) => s.seconds?.mean).sort((a, b) => a.seconds.mean - b.seconds.mean);
    if (timed.length > 1 && timed.at(-1).seconds.mean > timed[0].seconds.mean * 1.1) {
      more.push(`${timed[0].label} was quickest: ${ms(timed[0].seconds.mean)} per test; ${timed.at(-1).label} took ${ms(timed.at(-1).seconds.mean)}.`);
    }
  }
  const weak = Object.entries(best.categories || {}).filter(([, c]) => c.score < 0.7).sort((a, b) => a[1].score - b[1].score).slice(0, 3);
  if (weak.length) more.push(`${list.length > 1 ? `${best.label} was` : "It was"} weakest at: ${weak.map(([k, c]) => `${CATS[k] || k} (${pct(c.score)})`).join(", ")}.`);
  const errors = list.reduce((n, s) => n + (s.errors || 0), 0);
  if (errors) more.push(`${many(errors, "answer")} ended with an error, which counts as wrong.`);
  if (list.length > 1 && cells / list.length < 30) more.push("With this few tests a small difference can be chance.");
  return { head, more };
}

function verdict(r) {
  const v = verdictText(r);
  if (r.state === "stopped" && r.done < r.total) v.more.unshift(`Stopped after ${r.done} of ${many(r.total, "answer")}, so this is only part of the picture.`);
  const list = (r.summary || []).filter((s) => s.cells), top = Math.max(...list.map(scoreOf));
  return h("div.lab-verdict", {}, h("p.lab-verdict-head", {}, v.head), v.more.length ? h("p.hint", {}, v.more.join(" ")) : null,
    list.length ? h("div.lab-scores", {}, list.map((s) => bar(s.label, scoreOf(s), pct(scoreOf(s)), list.length > 1 && scoreOf(s) === top && list.some((x) => scoreOf(x) < top)))) : null);
}

/** The whole timing report, folded: the first look at a run is what passed. */
function timing(r) {
  const el = timingReport(r);
  if (!el) return null;
  const t = Object.fromEntries(wholeRun(r));
  return fold(`timing:${r.id}`, "Timing", [t.Total && `${t.Total} in all`, t["Loading models"] && `${t["Loading models"]} loading models`].filter(Boolean).join(", "), el);
}

/** One row per variant. A column that has nothing to say in any row is left out, and what is the same for every variant
 *  stands once above the table instead of in each row. */
function summaryTable(r) {
  const list = r.summary || [], variants = r.plan.suite.variants;
  if (!list.length) return null;
  const bits = list.map((s) => variantBits(variants[s.variant]).split(" · ").filter(Boolean));
  const same = list.length > 1 ? bits[0].filter((b) => bits.every((x) => x.includes(b))) : [];
  const mean = (x, fmt = String) => (x ? [fmt(x.mean), x.n > 1 && x.sd ? h("div.hint", {}, `± ${fmt(x.sd)}`) : null] : "–");
  const cols = [
    ["Passed", (s) => [h("b", {}, `${s.passed} of ${s.cells}`), h("div.hint", {}, pct(s.pass_rate))], () => true],
    ["Errors", (s) => (s.errors ? h("span.bad", {}, s.errors) : "0"), (s) => s.errors],
    ["Time per test", (s) => mean(s.seconds, ms), (s) => s.seconds],
    ["Tokens/s", (s) => mean(s.tok_s), (s) => s.tok_s],
    ["Tokens written", (s) => mean(s.gen_tokens, (x) => Math.round(x)), (s) => s.gen_tokens],
    ["Rounds", (s) => mean(s.rounds), (s) => s.rounds?.max || s.rounds?.mean],
    ["Judge (1-10)", (s) => mean(s.judge), (s) => s.judge],
    ["Your rating", (s) => mean(s.rating), (s) => s.rating],
  ].filter(([, , has]) => list.some(has));
  return h("div.lab-tablewrap", {}, h("table.lab-table.lab-sum", {},
    same.length ? h("caption", {}, `The same for all: ${same.join(" · ")}`) : null,
    h("thead", {}, h("tr", {}, h("th", {}, "Tested"), ...cols.map(([t]) => h("th.num", {}, t)))),
    h("tbody", {}, list.map((s, i) => {
      const own = bits[i].filter((b) => !same.includes(b)).join(" · ");
      return h("tr", {}, h("td", {}, h("b", {}, s.label), own && own !== s.label ? h("div.hint", {}, own) : null), ...cols.map(([t, cell]) => h("td.num", { dataset: { t } }, cell(s))));
    }))));
}

/** The ready-made tests: how much was right per category, best of each row marked. */
function categoryTable(r) {
  const sum = r.summary || [], cats = Object.keys(CATS).filter((c) => sum.some((s) => s.categories?.[c]));
  if (cats.length < 2) return null;
  return h("section", {}, h("h4", {}, "By subject", h("span.hint", {}, "Work that is partly right gets part of the points.")),
    h("div.lab-subjects", {}, cats.map((c) => {
      const xs = sum.map((s) => s.categories?.[c]?.score ?? -1), top = Math.max(...xs);
      return h("div.lab-subject", {}, h("b", {}, CATS[c]), h("div.lab-scores", {}, sum.map((s, i) => (xs[i] < 0 ? null
        : bar(sum.length > 1 ? s.label : "", xs[i], pct(xs[i]), xs[i] === top && xs.some((x) => x >= 0 && x < top))))));
    })));
}

export function variantBits(v) {
  if (!v) return "";
  const bits = [v.profile];
  for (const k of ["temperature", "top_p", "max_tokens", "seed"]) if (v[k] !== undefined) bits.push(`${k.replace("_", " ")} ${v[k]}`);
  if (v.preset_version !== undefined) bits.push(`preset v${v.preset_version}`);
  if (v.thinking !== undefined) bits.push(v.thinking ? "thinking on" : "thinking off");
  if (v.loras) bits.push(`LoRA ${v.loras.join(", ")}`);
  if (v.system !== undefined) bits.push("own system prompt");
  if (v.tools === false) bits.push("no tools");
  if (v.memory === false) bits.push("memory not managed");
  if (resName(v)) bits.push(`resources: ${resName(v)}`);
  return bits.join(" · ");
}

/** The beginning of an answer without its marks: only what is formatting goes, never a file name or a sum. Pure. */
export function glanceText(md) {
  return md.replace(/^\s*```.*$/gm, "").replace(/^\s*(#{1,6}|[-*+]|>)\s+/gm, "").replace(/^[ \t|:-]+$/gm, "").replace(/^[ \t]*\|(.*)\|[ \t]*$/gm, (_, r) => r.split("|").map((x) => x.trim()).join(", "))
    .replace(/\*\*(.+?)\*\*/g, "$1").replace(/`([^`]*)`/g, "$1").replace(/\s+/g, " ").trim();
}

const SHORT = { pass: "Right", fail: "Wrong", error: "Error", stopped: "Stopped", running: "Now", pending: "Waiting" };
const only = { run: "", wrong: false };

/** Every test with how it went. One answer each: a word; several: a square for each. */
function gridTable(r) {
  const s = r.plan.suite;
  const job = L.data.job?.id === r.id ? L.data.job : null;
  if (only.run !== r.id) Object.assign(only, { run: r.id, wrong: false });
  const all = s.tests.map((tid) => ({ tid, t: r.plan.tests[tid], cells: s.variants.map((v, vi) => Array.from({ length: s.repeat }, (_, i) => {
    const key = `${vi}/${tid}/${i + 1}`;
    return { c: r.cells[key], st: cellState(r.cells[key], key, job), i };
  })) }));
  const bad = all.filter((x) => x.cells.flat().some((y) => ["fail", "error"].includes(y.st)));
  const shown = only.wrong ? bad : all;
  const show = (tid, i) => go({ tab: "runs", run: r.id, test: tid, rep: i + 1 });
  const cell = ({ c, st, i }, v, tid) => h(s.repeat > 1 ? "button.lab-dot" : "button.lab-mark-word", { type: "button", dataset: { s: st }, disabled: !c,
    title: `${s.repeat > 1 ? `Try ${i + 1}: ` : ""}${STATE_WORDS[st]}${c?.judge?.score ? ` · judge ${c.judge.score}` : ""}`,
    "aria-label": `${v.label}${s.repeat > 1 ? `, try ${i + 1}` : ""}: ${STATE_WORDS[st]}`, onclick: () => c && show(tid, i) },
  c?.rating?.thumbs === "up" ? "+" : c?.rating?.thumbs === "down" ? "−" : s.repeat > 1 ? "" : st === "pending" && !["queued", "running"].includes(r.state) ? "Not run" : SHORT[st]);
  /** What came out of one answer, to see at a glance: its picture and the beginning of its words. */
  const glance = (vi, tid) => {
    const key = `${vi}/${tid}/1`, c = r.cells[key], m = r.made?.[key];
    if (!c) return null;
    const words = c.error || glanceText(c.answer_head || "");
    return h("div.lab-glance", {}, m?.best && m.show ? thumb(m.show, m.best) : null,
      h("div", {}, h("p", { class: c.error ? "bad" : null }, words || "No words, only files."), h("span.hint", {}, [c.stats?.seconds ? ms(c.stats.seconds) : "", m?.files ? many(m.files, "file") : ""].filter(Boolean).join(" · "))));
  };
  return h("section", {}, h("div.lab-toolbar.lab-gap", {}, h("h4", {}, "What came out"),
    bad.length && bad.length < all.length ? h("div.mp-chips", { role: "group", "aria-label": "Which tests" },
      h("button.mp-chip", { type: "button", "aria-pressed": String(!only.wrong), onclick: () => { only.wrong = false; L.draw(); } }, `All ${all.length}`),
      h("button.mp-chip", { type: "button", "aria-pressed": String(only.wrong), onclick: () => { only.wrong = true; L.draw(); } }, `Not right ${bad.length}`)) : null,
    s.repeat > 1 ? h("span.hint", {}, "Each square is one try: green right, amber wrong, red an error.") : null),
  h("div.lab-outs", { style: `--cols:${s.variants.length}` }, shown.map(({ tid, t, cells }) => h("div.lab-out", opens(() => show(tid, 0)),
    h("div.lab-out-what", {}, h("b", {}, t.name), h("div.hint.lab-line", {}, t.turns[0].slice(0, 200))),
    h("div.lab-out-all", {}, cells.map((list, vi) => h("div.lab-out-one", {},
      h("div.lab-out-head", {}, s.variants.length > 1 ? h("span.hint", {}, s.variants[vi].label) : null, h("div.lab-dots", {}, list.map((x) => cell(x, s.variants[vi], tid)))), glance(vi, tid))))))),
  h("p.hint.lab-after", {}, "Click a test for everything: its files, the whole answer, the marks, and every thought and action."));
}

function planNote(r) {
  const s = r.plan.suite;
  return fold(`plan:${r.id}`, "Exactly what was tested", "settings and questions as they were at the start",
    h("p.hint", {}, `${many(s.tests.length, "test")} × ${many(s.variants.length, "setup")} × ${s.repeat === 1 ? "1 try" : `${s.repeat} tries`}, `
      + `${s.fresh ? "each repeat fresh (new conversation, new box)" : "repeats continue the same conversation and box"}`
      + `${s.judge?.on ? `, judged by ${s.judge.profile}` : ""}. Plan hash ${r.plan.hash || "–"}.`),
    h("pre.lab-pre", {}, JSON.stringify(r.plan, null, 2)));
}

