// Model Lab: how an answer came about, step by step and all of it: what was asked, what the model thought, what it did, what
// came back. From the events a run writes down (testruns.py), so it also works while a test is still running.

import { h } from "../ui.js";
import { renderMarkdown } from "../render.js";
import { drawMakes } from "../makes.js";
import { codeEl, clamp, extOf } from "../show/show.js";
import { dur } from "./timing.js";

const mdOf = (text) => { const el = h("div.md", { html: renderMarkdown(text) }); drawMakes(el); return el; };

/** [{kind: asked | think | say | do | note | memory | box | answer, ...}]. Pure (show_cases.mjs). `result`: for old runs without events. */
export function stepsOf(events, result = {}) {
  const out = [], turns = events?.filter((e) => e.kind === "user").length || 0;
  let asked = 0;
  for (const e of events || []) {
    if (e.kind === "user") { if (turns > 1) out.push({ kind: "asked", n: ++asked, text: e.content }); }
    else if (e.kind === "response") {
      if (e.reasoning) out.push({ kind: "think", text: e.reasoning, ms: e.ms, typed: !!(Array.isArray(e.calls) ? e.calls.length : e.calls) || !!e.content });
      const n = Array.isArray(e.calls) ? e.calls.length : e.calls || 0;
      if (e.content) out.push({ kind: n || e.cut || e.runaway ? "say" : "answer", text: e.content, ms: e.reasoning ? null : e.ms });
      if (e.runaway) out.push({ kind: "note", text: "It wrote the same thing over and over, so it was stopped here." });
    } else if (e.kind === "tool") out.push({ kind: "do", name: e.name, args: e.arguments, status: e.status, output: e.output, exit: e.exit_code, ms: e.ms });
    else if (e.kind === "cut") out.push({ kind: "note", text: `An action was cut off and not done. It was told: ${e.output}` });
    else if (e.kind === "asked") out.push({ kind: "note", text: "It was about to finish without trying what it changed, so it was asked once to try it." });
    else if (e.kind === "stuck") out.push({ kind: "note", text: e.stopped ? "Stopped: it kept going round in circles after a warning." : "It was going round in circles and got a warning." });
    else if (e.kind === "memory") out.push({ kind: "memory", text: e.text, more: e.summary || "" });
    else if (e.kind === "sandbox") out.push({ kind: "box", text: boxWords(e), ms: e.ms });
    else if (e.kind === "error") out.push({ kind: "note", bad: true, text: e.message });
  }
  if (out.length) return out;
  for (const r of result.rounds || []) {
    if (r.reasoning) out.push({ kind: "think", text: r.reasoning });
    if (r.content) out.push({ kind: "say", text: r.content });
    for (const c of r.calls) out.push({ kind: "do", name: c.name, args: c.arguments, status: c.status, output: c.output, exit: c.exit_code, ms: c.ms });
  }
  if (result.reasoning) out.push({ kind: "think", text: result.reasoning });
  if (result.answer) out.push({ kind: "answer", text: result.answer });
  return out;
}

/** What a box was when it started, in one line. Pure. */
export const boxWords = (e) => ["A new, locked box started", !e.network ? "no internet" : e.sites?.length ? `internet: only ${e.sites.join(", ")}` : "public websites only",
  e.memory ? `${String(e.memory).toUpperCase().replace(/([KMGT])$/, " $1B")} of memory at most` : "", e.note].filter(Boolean).join(" · ");

const VERBS = { write_file: "Wrote", append_file: "Added to", edit_file: "Changed", read_file: "Read", list_dir: "Looked in", search_files: "Searched", run_command: "Ran", working_notes: "Its notes" };
const lines = (s) => s.split("\n").length;
const short = (p) => String(p || "").replace(/^\/work\/?/, "") || "its folder";

/** {title, code, ext, before, rest} of one action. Pure. */
export function actionOf(s) {
  let a;
  try { a = JSON.parse(s.args || "{}"); } catch { return { title: VERBS[s.name] || s.name, code: String(s.args || ""), ext: "" }; }
  if (!a || typeof a !== "object") a = {};
  const what = a.path ? short(a.path) : a.query || a.text || a.name || "";
  const title = `${VERBS[s.name] || s.name.replaceAll("_", " ")}${s.name === "run_command" ? "" : what ? ` ${what}` : ""}`;
  if (s.name === "run_command") return { title, code: String(a.command ?? ""), ext: "sh" };
  if (s.name === "working_notes") return { title: a.mode === "find" ? "Looked in its notes" : `${{ change: "Changed", remove: "Took a line out of" }[a.mode] || "Wrote in"} its notes`, code: [a.section, a.line, a.content].filter(Boolean).join("\n"), ext: "md" };
  if (["write_file", "append_file"].includes(s.name)) return { title, code: String(a.content ?? a.text ?? ""), ext: extOf(a.path || "") };
  if (s.name === "edit_file") {
    const list = Array.isArray(a.edits) ? a.edits : [a];
    return { title, changes: list.map((e) => [String(e?.old_text ?? ""), String(e?.new_text ?? "")]) };
  }
  const { path, ...rest } = a;
  return { title, code: Object.keys(rest).length && !(rest.query && Object.keys(rest).length === 1) ? JSON.stringify(rest, null, 1) : "", ext: "json" };
}

const took = (ms) => (ms === null || ms === undefined ? null : h("small", {}, dur(ms)));
const plain = (text, cls = "") => h(`pre.lab-pre${cls}`, {}, text);
// a very long line is many lines on the screen
const tall = (text) => text.split("\n").reduce((n, l) => n + 1 + Math.floor(l.length / 110), 0);

function stepEl(s) {
  if (s.kind === "do") {
    const a = actionOf(s), bad = s.status === "error" || (s.exit ?? 0) !== 0;
    return h("li", { dataset: { kind: "do", bad: String(bad) } }, h("div.step-head", {}, h("b", {}, a.title), took(s.ms), s.exit ? h("small.bad", {}, `failed (exit ${s.exit})`) : s.status === "error" ? h("small.bad", {}, "didn't work") : null),
      a.code ? clamp(codeEl(a.code, a.ext), lines(a.code)) : null,
      ...(a.changes || []).map(([from, to]) => clamp(h("div.step-diff", {}, from ? h("pre.del", {}, from) : null, h("pre.ins", {}, to || "(removed)")), tall(from) + tall(to))),
      s.output ? h("div.step-out", {}, clamp(plain(s.output), tall(s.output), 8)) : null);
  }
  const head = { think: "Thought", say: "Said", asked: `Message ${s.n}`, note: "Note", memory: "Memory", box: "Box", answer: "Answered" }[s.kind];
  const body = s.kind === "think" ? clamp(h("p.step-think", {}, s.text), tall(s.text), 8)
    : s.kind === "note" || s.kind === "asked" ? h("p.step-note", {}, s.text) : clamp(mdOf(s.text), tall(s.text), 8);
  if (s.kind === "memory" || s.kind === "box") {
    return h("li", { dataset: { kind: "note", bad: "false" } }, h("div.step-head", {}, h("b", {}, head), took(s.ms)), h("p.step-note", {}, s.text),
      s.more ? clamp(h("div.md", { html: renderMarkdown(s.more) }), tall(s.more), 8) : null);
  }
  return h("li", { dataset: { kind: s.kind, bad: String(!!s.bad) } }, h("div.step-head", {}, h("b", {}, head), s.typed && s.ms ? h("small", {}, `${dur(s.ms)} with writing what follows`) : took(s.ms)), body);
}

const LONG = 60;
const openAll = new Set();
/** The steps as a list. A very long one starts with its beginning and its end, and says what is in between. */
export function stepsEl(key, steps) {
  const thoughts = steps.filter((s) => s.kind === "think").length, acts = steps.filter((s) => s.kind === "do").length;
  const many = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`, box = h("ol.steps");
  const draw = () => {
    const cut = steps.length > LONG && !openAll.has(key);
    box.replaceChildren(...(cut ? steps.slice(0, 20) : steps).map(stepEl),
      ...(cut ? [h("li", { dataset: { kind: "note" } }, h("button.show-more", { type: "button", onclick: () => { openAll.add(key); draw(); } }, `Show the ${steps.length - 40} steps in between`)), ...steps.slice(-20).map(stepEl)] : []));
  };
  draw();
  return h("section.lab-part", {}, h("h4", {}, "How it got there", h("span.hint", {}, [many(thoughts, "thought"), many(acts, "action")].join(", "))), box);
}
