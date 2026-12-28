// Model comparison, Word by word: the chance the model gave to every piece of its answer, what it almost wrote, and how the
// answer goes on from another word. The numbers come from the engine (logprobs): they are what the model worked out, not a story
// about it. "Actions" does the same for the tool it picks; nothing is carried out. Nothing here is saved.

import { h, icon, toast } from "../ui.js";
import { L, field, num, select, check, btn, many } from "./common.js";
import { toolState, toolDefs } from "../tools.js";

const W = { root: null, ask: "", see: "words", think: false, length: 200, heat: null, out: null, busy: null, pick: null };

// ---------------------------------------------------------------- the numbers

const chance = (x) => Math.min(1, Math.exp(Number(x)) || 0);

/** The engine's list as pieces: [{t, p, alts: [{t, p}]}]. A letter spread over several pieces (é, emoji) becomes one. */
export function pieces(list) {
  const dec = (b) => new TextDecoder().decode(new Uint8Array(b)), out = [];
  let open = null;
  for (const x of Array.isArray(list) ? list : []) {
    if (!x || typeof x !== "object") continue;
    const text = Array.isArray(x.bytes) && x.bytes.length ? dec(x.bytes) : String(x.token ?? "");
    const alts = (x.top_logprobs || []).map((a) => ({ t: Array.isArray(a.bytes) && a.bytes.length ? dec(a.bytes) : String(a.token ?? ""), p: chance(a.logprob) })).sort((a, b) => b.p - a.p);
    const one = { t: text, p: chance(x.logprob), alts, bytes: x.bytes || [] };
    if (open) {
      open.bytes = [...open.bytes, ...one.bytes];
      open.t = dec(open.bytes);
      open.p *= one.p;
      open.alts = [];
      if (!open.t.endsWith("\ufffd") || open.bytes.length > 8) open = null;
      continue;
    }
    out.push(one);
    if (one.t.endsWith("\ufffd") && one.bytes.length) open = one;
  }
  return out;
}

/** What a list of pieces says in short: how many words, how sure, and the moments it was least sure of. */
export function summary(list, most = 6) {
  const words = list.map((x) => x.t).join("").split(/\s+/).filter(Boolean).length;
  const open = (x) => (x.alts.length ? 1 - x.alts[0].p : 0);   // how much was left for everything but the favourite
  return { pieces: list.length, words, sure: list.length ? list.filter((x) => x.p >= .9).length / list.length : 0,
    other: list.filter((x) => x.alts.length && x.p < x.alts[0].p - 1e-6).length,
    hard: list.map((x, i) => [open(x), i]).filter(([o, i]) => o > .3 && /[\p{L}\p{N}]/u.test(list[i].t)).sort((a, b) => b[0] - a[0]).slice(0, most).map(([, i]) => i) };
}

/** How likely each tool was at the moment `name` was written. The name comes in pieces ("=read", "_file"); where another tool's name
 *  parts from the way taken, that piece's chance is its chance. [{tools: [names], p}], the likeliest first; together they are 1. */
export function toolChances(list, name, names, from = 0) {
  let text = "", at = -1, start = 0;
  for (let i = from; i < list.length; i++) {
    text += list[i].t;
    const k = text.indexOf(name);
    if (k >= 0) { at = k; break; }
  }
  if (at < 0) return null;
  let i = from, before = 0;
  while (before + list[i].t.length <= at) { before += list[i].t.length; i++; }
  start = at - before;
  const got = new Map(), add = (tools, p) => { const k = tools.join(" or "); if (tools.length && p > 0) got.set(k, { tools, p: (got.get(k)?.p || 0) + p }); };
  let way = 1, done = "";
  const lead = list[i].t.slice(0, start);
  for (; i < list.length && done.length < name.length; i++) {
    const cut = (t) => (done === "" ? (t.startsWith(lead) ? t.slice(lead.length) : null) : t);
    // the engine lets it write only names that exist, so the chance is counted among those
    const fits = (word) => (word ? names.filter((n) => (done + word).startsWith(n) || n.startsWith(done + word)) : []);
    const others = list[i].alts.filter((a) => a.t !== list[i].t).map((a) => ({ p: a.p, tools: fits(cut(a.t)) })).filter((a) => a.tools.length);
    const total = others.reduce((n, a) => n + a.p, list[i].p) || 1;
    for (const a of others) add(a.tools, way * a.p / total);
    way *= list[i].p / total;
    done += cut(list[i].t) ?? "";
  }
  add([name], way);
  return { list: [...got.values()].sort((a, b) => b.p - a.p), end: i };
}

export const percent = (p) => (p >= .9995 ? "100%" : p >= .1 ? `${Math.round(p * 100)}%` : p >= .001 ? `${(p * 100).toFixed(1)}%` : "<0.1%");
const show = (t) => t.replace(/\n/g, "⏎").replace(/\t/g, "⇥").replace(/ /g, "·") || "(end)";
const step = (p) => (p >= .9 ? 0 : p >= .7 ? 1 : p >= .5 ? 2 : p >= .25 ? 3 : 4);

// ---------------------------------------------------------------- asking

const profileNow = () => L.app.status?.engine?.profile || L.app.chat?.profile || "";

function messages() {
  const sys = L.app.profiles?.profiles?.[profileNow()]?.system;
  return [...(sys ? [{ role: "system", content: sys }] : []), ...(W.before || []), { role: "user", content: W.ask.trim() }];
}

function request(more = {}) {
  return { model: profileNow() || undefined, messages: messages(), max_tokens: Math.min(1500, Math.max(1, Math.round(W.length || 200))), logprobs: true, top_logprobs: 8,
    ...(W.heat == null ? {} : { temperature: W.heat }), chat_template_kwargs: { enable_thinking: W.think }, ...more };
}

async function run(work) {
  const ctrl = new AbortController();
  W.busy = ctrl;
  draw();
  try { await work(ctrl.signal); }
  catch (e) {
    if (e.name !== "AbortError") {
      const off = /engine_stopped|engine_loading/.test(e.code || "");
      W.error = off ? "The model isn't loaded. Load it, then try again." : e.message || String(e);
      W.off = off;
    }
  } finally { W.busy = null; draw(); }
}

function ask() {
  if (!W.ask.trim()) { toast("Write a question first"); return; }
  Object.assign(W, { out: { think: [], words: [], branches: [], calls: null }, pick: null, error: "", off: false });
  run((signal) => (W.see === "actions" ? askActions(signal) : stream(request(), signal, W.out)));
}

async function stream(body, signal, into) {
  let last = 0;
  await L.app.api.chatStream(body, { signal, onDelta: () => {}, onWords: (list, thinking) => {
    (thinking ? into.thinkRaw ||= [] : into.raw ||= []).push(...list);
    if (thinking) into.think = pieces(into.thinkRaw); else into.words = pieces(into.raw);
    if (Date.now() - last > 120) { last = Date.now(); drawOut(); }
  } });
}

/** The engine gives no numbers while it streams a tool call, so this one comes in one piece. */
async function askActions(signal) {
  const st = toolState({ ...L.app.chat, settings: { ...L.app.chat?.settings, tools: true, plan: false } }) || (L.app.toolsInfo?.tools?.length ? { info: L.app.toolsInfo } : null);
  if (!st) throw new Error("There are no tools switched on for your account, so there is no action to choose.");
  const tools = toolDefs(st);
  const r = await L.app.api.complete(request({ tools, max_tokens: Math.max(400, Math.round(W.length || 0)) }), { signal, timeout: 900000 });
  const c = r.choices?.[0] || {}, all = pieces(c.logprobs?.content);
  const end = all.findIndex((x) => x.t.includes("</think>")), names = tools.map((t) => t.function.name);
  let from = 0;
  W.out.calls = (c.message?.tool_calls || []).map((t) => {
    const got = toolChances(all, t.function.name, names, from);
    if (got) from = got.end;
    return { name: t.function.name, args: t.function.arguments, list: got?.list || [] };
  });
  W.out.think = end > 0 ? all.slice(0, end) : [];
  W.out.words = all.slice(end + 1).filter((x) => x.t);
}

/** The same answer up to here, then the other word, and on from there. */
function whatIf(list, i, alt) {
  const start = list.slice(0, i).map((x) => x.t).join("") + alt.t;
  const b = { from: show(list[i].t), to: alt, start, words: [], think: [] };
  W.out.branches.unshift(b);
  W.pick = null;
  const body = request({ chat_template_kwargs: { enable_thinking: false } });
  body.messages = [...body.messages, { role: "assistant", content: start }];
  run((signal) => stream(body, signal, b));
}

// ---------------------------------------------------------------- the page

let outBox = null;

export function wordsTab() {
  W.root ||= h("section.wb", {});
  draw();
  return W.root;
}

/** From a chat: the question before this answer, with what was said before it (the newest part, when it is long). */
export function wordsFrom(chat, m) {
  const at = chat.messages.indexOf(m), q = chat.messages.slice(0, at).findLastIndex((x) => x.role === "user");
  if (q < 0) return false;
  const before = [];
  let room = 24000;
  for (const x of chat.messages.slice(0, q).reverse()) {
    if (typeof x.content !== "string" || !x.content || !["user", "assistant"].includes(x.role)) continue;
    if ((room -= x.content.length) < 0) break;
    before.unshift({ role: x.role, content: x.content });
  }
  while (before.length && before[0].role !== "user") before.shift();
  Object.assign(W, { before, ask: String(chat.messages[q].content || ""), out: null, pick: null, error: "" });
  return true;
}

function draw() {
  if (!W.root) return;
  const typing = W.root.contains(document.activeElement) && document.activeElement.matches("textarea,input") ? document.activeElement.id : "";
  const el = h("textarea", { id: "wb-ask", rows: 3, placeholder: "For example: Is a tomato a fruit?", oninput: () => { W.ask = el.value; } });
  el.value = W.ask;
  outBox = h("div.wb-out", {});
  W.root.replaceChildren(...[
    h("h3", {}, "Word by word"),
    h("p.hint", {}, "See how sure the model was of every piece it wrote, and what it almost wrote instead. Nothing is saved, and no action is carried out."),
    field("Question", el, W.before?.length ? `Asked after the ${many(W.before.length, "message")} before it in your chat.` : ""),
    W.before?.length ? btn("Without the chat before it", () => { W.before = null; draw(); }) : null,
    h("div.wb-opts", {},
      field("Look at", select([["words", "The words it writes"], ["actions", "The action it picks first"]], W.see, (v) => { W.see = v; })),
      field("Pieces at most", num(W.length, (v) => { W.length = v; }, { min: 1, max: 1500, step: 1, id: "wb-len" })),
      field("Randomness (temperature)", num(W.heat, (v) => { W.heat = v; }, { min: 0, max: 2, step: .1, id: "wb-heat", placeholder: "as in the profile" })),
      check("Let it think first", W.think, (v) => { W.think = v; })),
    h("div.row", {}, W.busy ? btn("Stop", () => W.busy?.abort(), ".danger", "i-stop") : btn("Ask", ask, ".primary", "i-send"),
      h("span.hint", { role: "status" }, W.busy ? (W.see === "actions" && !W.out?.branches.length ? "Working. This one shows when it is done…" : "Writing…") : L.app.status?.engine?.model ? `Asks ${L.app.status.engine.model}, the model that is loaded.` : "")),
    W.error ? h("p.hint.bad", { role: "alert" }, W.error, " ", W.off ? btn("Load the model", async () => {
      try { await L.app.api.serverAction({ action: "load", profile: profileNow() || undefined }); W.error = "Loading the model. Ask again when the point in the chat menu is green."; W.off = false; }
      catch (e) { W.error = e.message; }
      draw();
    }) : null) : null,
    outBox,
    check("Show a Word by word button under the answers in my chats", !!L.app.prefs?.wordButton, (v) => { L.app.setPref("wordButton", v || undefined); L.app.rerender?.(); })].filter(Boolean));
  drawOut();
  if (typing) document.getElementById(typing)?.focus({ preventScroll: true });
}

function drawOut() {
  if (!outBox || !W.out) { outBox?.replaceChildren(); return; }
  const o = W.out;
  outBox.replaceChildren(...[
    o.calls ? actions(o.calls) : null,
    o.words.length || o.think.length ? legend() : null,
    o.think.length ? h("details.wb-think", { open: W.thinkOpen !== false, ontoggle: (e) => { W.thinkOpen = e.target.open; } }, h("summary", {}, `Its thinking (${many(o.think.length, "piece")})`), text(o.think, "think")) : null,
    o.words.length ? h("div", {}, h("h4", {}, o.calls ? "All it wrote, the action too" : "Its answer"), text(o.words, "words", !o.calls), facts(o.words, "words")) : null,
    ...o.branches.map((b, k) => h("div.wb-branch", {}, h("h4", {}, "If it had written ", h("code", {}, show(b.to.t)), ` (${percent(b.to.p)}) instead of `, h("code", {}, b.from)),
      h("p.wb-start", {}, b.start), text(b.words, `b${o.branches.length - k}`)))].filter(Boolean));
}

const legend = () => h("div.wb-legend", { "aria-hidden": "true" }, "How sure it was: ", ...[["90% or more", 0], ["70%", 1], ["50%", 2], ["25%", 3], ["less", 4]].map(([t, s]) => h("span", { dataset: { s: String(s) } }, t)));

function text(list, key, branch = false) {
  const picked = W.pick?.key === key ? W.pick.i : -1;
  const box = h("div.wb-text", { role: "group", "aria-label": "The pieces, one by one",
    onclick: (e) => { const i = e.target.closest("[data-i]")?.dataset.i; if (i != null) { W.pick = picked === +i ? null : { key, i: +i }; drawOut(); } },
    onkeydown: (e) => {
      if ((e.key === "Enter" || e.key === " ") && e.target.dataset.i != null) { e.preventDefault(); const i = e.target.dataset.i; e.target.click(); outBox.querySelector(`[data-key="${key}"] [data-i="${i}"]`)?.focus(); return; }
      const d = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
      if (!d || e.target.dataset.i == null) return;
      e.preventDefault();
      W.pick = { key, i: Math.max(0, Math.min(list.length - 1, +e.target.dataset.i + d)) };
      drawOut();
      outBox.querySelector(`[data-key="${key}"] [data-i="${W.pick.i}"]`)?.focus();
    }, dataset: { key } },
    list.map((x, i) => h("span", { role: "button", dataset: { i, s: String(step(x.p)) }, tabindex: i === Math.max(0, picked) ? "0" : "-1", "aria-pressed": String(i === picked), title: `${show(x.t)}: ${percent(x.p)}` }, x.t.replace(/\n/g, "⏎\n"))));
  return h("div", {}, box, picked >= 0 && list[picked] ? card(list, picked, branch) : null);
}

function card(list, i, branch) {
  const x = list[i], rows = x.alts.some((a) => a.t === x.t) ? x.alts : [...x.alts, { t: x.t, p: x.p }];
  const rest = 1 - rows.reduce((n, a) => n + a.p, 0);
  return h("div.wb-card", {},
    h("p", {}, "It wrote ", h("code", {}, show(x.t)), ` with a chance of ${percent(x.p)}.`, rows[0]?.t !== x.t && rows[0]?.p > x.p ? " Not its first choice: the randomness picked it." : ""),
    x.alts.length ? h("div.wb-bars", {}, rows.map((a) => h("div.wb-bar", { dataset: { on: String(a.t === x.t) } }, h("code", {}, show(a.t)), h("span.wb-track", {}, h("i", { style: `width:${Math.max(.5, a.p * 100)}%` })), h("span", {}, percent(a.p)),
      branch && a.t !== x.t && a.t && !W.busy ? btn("What if?", () => whatIf(list, i, a)) : h("span"))),
      rest > .005 ? h("p.hint", {}, `Everything else together: ${percent(rest)}.`) : null) : h("p.hint", {}, "This sign was written in several pieces, so there is no list of others."));
}

function facts(list, key) {
  const s = summary(list);
  return h("div.wb-facts", {},
    h("p.hint", {}, `${many(s.pieces, "piece")} for ${many(s.words, "word")}. It was at least 90% sure of ${Math.round(s.sure * 100)}% of them${s.other ? `, and ${s.other} ${s.other === 1 ? "wasn't" : "weren't"} its first choice` : ""}. Chances are from before the randomness is applied.`),
    s.hard.length ? h("p", {}, "Least sure of: ", s.hard.map((i) => h("button.btn.small", { type: "button", onclick: () => { W.pick = { key, i }; drawOut(); outBox.querySelector(`[data-key="${key}"] [data-i="${i}"]`)?.focus(); } }, `${show(list[i].t)} ${percent(list[i].p)}`))) : null);
}

function actions(calls) {
  if (!calls.length) return h("p", {}, "It didn't pick an action: it answered straight away.");
  return h("div", {}, h("h4", {}, calls.length === 1 ? "The action it picked" : "The actions it picked"), calls.map((c) => h("div.wb-card", {},
    h("p", {}, h("b", {}, h("code", {}, c.name)), " ", h("span.hint", {}, String(c.args || "").slice(0, 300))),
    c.list.length ? h("div.wb-bars", {}, c.list.slice(0, 8).map((a) => h("div.wb-bar", { dataset: { on: String(a.tools[0] === c.name) } }, h("code", {}, a.tools.length > 3 ? `${a.tools.slice(0, 3).join(" or ")}…` : a.tools.join(" or ")), h("span.wb-track", {}, h("i", { style: `width:${Math.max(.5, a.p * 100)}%` })), h("span", {}, percent(a.p)), h("span"))))
      : h("p.hint", {}, "The engine gave no numbers for this name."))),
    h("p.hint", {}, "Chances are among the tools it has, at the moment it wrote the name. Nothing was carried out."));
}
