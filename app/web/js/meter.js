// The model's memory, made visible: the live meter next to Send, the memory events in the chat
// (condensing, older messages left out, shortened action history, cut-off actions, length limit),
// and the details panel that opens from the meter.
//
// chat.js feeds it: setLive() while an answer streams (live token counts from the engine, or estimates),
// addEvent()/updateEvent() when something happens to the chat's memory, and breakdown() for the panel.
import { $, h, icon, place, fmtNum, fmtDur, timeEl } from "./ui.js";
import { compactText, memoryRows } from "./progress.js";
import { KINDS, kindOn, startShare } from "./condense.js";

let app;
export function initMeter(ctx) {
  app = ctx;
  const m = $("#ctx");
  m.addEventListener("click", (e) => { e.preventDefault(); togglePanel(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && panel && !panel.hidden) closePanel(); });
  document.addEventListener("pointerdown", (e) => {
    if (panel && !panel.hidden && !panel.contains(e.target) && !m.contains(e.target)) closePanel();
  });
}

// ---------------------------------------------------------------- live counts while an answer streams

/** {phase, prompt, gen, reading, est} while an answer streams, else null. */
let liveUse = null;
let paintAt = 0, paintTimer = 0;

/** What the meter should count now: the live total, or null when nothing streams. */
export const liveUsed = () => (liveUse ? liveUse.prompt + liveUse.gen : null);
export const livePhase = () => liveUse;

/** Update the live state; the meter repaints at most 4 times a second. null ends it. */
export function setLive(u) {
  liveUse = u ? { ...(liveUse || {}), ...u } : null;
  if (!u) { clearTimeout(paintTimer); paintTimer = 0; app.updateCtx?.(); return; }
  const wait = 250 - (performance.now() - paintAt);
  if (wait <= 0) { paintAt = performance.now(); app.updateCtx?.(); }
  else if (!paintTimer) paintTimer = setTimeout(() => { paintTimer = 0; paintAt = performance.now(); app.updateCtx?.(); }, wait);
}

/** The meter's text: "reading 3.2k / 9.8k", "9.8k / 16k · writing", or "9.8k / 16k". */
export function meterText(used, nctx) {
  const u = liveUse;
  if (u?.phase === "reading" && u.reading?.total) {
    return `reading ${fmtNum(u.reading.processed)} / ${fmtNum(u.reading.total)}`;
  }
  const base = `${u?.est ? "~" : ""}${fmtNum(nctx ? Math.min(used, nctx) : used)} / ${fmtNum(nctx)}`;
  const word = { writing: "writing", thinking: "thinking", running: "running", waiting: "sending", condensing: "condensing" }[u?.phase];
  return word ? `${base} · ${word}` : base;
}

/** Text for the waiting line while the engine reads the prompt. */
export function readingText(r) {
  if (!r?.total) return "";
  const fresh = Math.max(0, r.total - r.cache);
  const done = Math.max(0, r.processed - r.cache);
  return `Reading the chat · ${fmtNum(done)} of ${fmtNum(fresh)} tokens`
    + (r.cache ? ` (${fmtNum(r.cache)} reused)` : "")
    + (r.ms >= 10000 && done > 0 && done < fresh ? ` · about ${fmtDur((r.ms * (fresh - done)) / done / 1000)} left` : "");
}

// ---------------------------------------------------------------- memory events in the chat

const ICON = { condense: "i-brain", dropped: "i-wrap", shortened: "i-wrap", cut: "i-warn", length: "i-warn", stuck: "i-warn",
  restore: "i-refresh", error: "i-warn" };


/** Record an event after message `after` (an id) and show it. Returns the event. */
export function addEvent(chat, { kind, after, text, detail = "", ...more }) {
  const ev = { id: `ev${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`, at: Date.now(), kind, after, text, detail, ...more };
  (chat.events ||= []).push(ev);
  if (chat.events.length > 200) chat.events.splice(0, chat.events.length - 200);
  if (chat === app.chat) placeEvent(ev);
  refreshPanel();
  return ev;
}

/** Change an event (a condensing line that counts up, then says how it went). */
export function updateEvent(chat, ev, patch) {
  Object.assign(ev, patch);
  const el = document.getElementById(ev.id);
  if (el) el.replaceWith(eventEl(ev));
  else if (chat === app.chat) placeEvent(ev);
  refreshPanel();
}

/** Remove an event that turned out to be nothing (nothing was worth condensing). */
export function dropEvent(chat, ev) {
  chat.events = (chat.events || []).filter((x) => x !== ev);
  document.getElementById(ev.id)?.remove();
  refreshPanel();
}

/** Condensing under way: what it is doing, a bar and Stop. Kept up to date in place by paintCompact. */
function compactBox() {
  const chat = app.chat, c = app.compactInfo?.(chat);
  const box = h("div.compact-box", { role: "group", "aria-label": "Condensing" },
    h("div.compact-text", {}, h("b"), h("span.compact-detail")),
    h("button.btn.small", { type: "button", onclick: () => app.stopCompact(chat) }, "Stop"),
    h("div.compact-bar", { "aria-hidden": "true" }, h("i")));
  fillCompact(box, c);
  return box;
}

function fillCompact(box, c) {
  if (!c) return;
  const t = compactText(c);
  box.querySelector("b").textContent = t.title;
  box.querySelector(".compact-detail").textContent = t.detail;
  box.querySelector(".compact-bar i").style.width = `${(t.share * 100).toFixed(1)}%`;
}

let compactAt = 0;
/** Bring every condensing box on the page up to date, at most once every `every` ms. */
export function paintCompact(chat, c, every = 0) {
  if (app.chat?.id !== chat.id || performance.now() - compactAt < every) return;
  compactAt = performance.now();
  for (const box of document.querySelectorAll(".compact-box")) fillCompact(box, c);
}

export function eventEl(ev) {
  if (ev.busy && ev.kind === "condense" && app.compactInfo?.(app.chat)?.ev?.id === ev.id) {
    return h("div.mem-event.busy.condensing", { id: ev.id, role: "note", dataset: { kind: ev.kind } }, icon(ICON.condense), compactBox());
  }
  return h(`div.mem-event${ev.busy ? ".busy" : ""}`, { id: ev.id, role: "note", dataset: { kind: ev.kind }, title: ev.detail || "" },
    icon(ICON[ev.kind] || "i-info"), h("span", {}, ev.text), timeEl(ev.at));
}

/** Events to show right after message `id` (renderThread asks for each message). */
export const eventsAfter = (chat, id) => (chat.events || []).filter((e) => e.after === id);

/** Events whose message is gone: shown at the end. */
export const orphanEvents = (chat) => {
  const ids = new Set(chat.messages.map((m) => m.id));
  return (chat.events || []).filter((e) => !ids.has(e.after));
};

/** Put an event into the open thread, after its message and the events already there. */
function placeEvent(ev) {
  const thread = $("#thread");
  if (!thread) return;
  document.getElementById(ev.id)?.remove();
  let at = thread.querySelector(`.msg[data-id="${CSS.escape(ev.after || "")}"]`);
  if (!at) { thread.append(eventEl(ev)); return; }
  while (at.nextElementSibling?.classList.contains("mem-event")) at = at.nextElementSibling;
  at.after(eventEl(ev));
}

// ---------------------------------------------------------------- the details panel

let panel = null;

function togglePanel() {
  if (panel && !panel.hidden) return closePanel();
  if (!app.chat || !app.status?.engine?.n_ctx) return;
  panel ||= document.body.appendChild(h("div.ctx-panel", { role: "dialog", "aria-label": "The model's memory", hidden: true }));
  panel.hidden = false;
  $("#ctx").setAttribute("aria-expanded", "true");
  refreshPanel();
}

function closePanel() {
  if (!panel) return;
  panel.hidden = true;
  $("#ctx").setAttribute("aria-expanded", "false");
}

const SEG = [
  ["system", "Instructions and tools"], ["preset", "Profile preset (Lab)"], ["notes", "Working notes"], ["user", "Your messages"], ["files", "Attached files"], ["pictures", "Your pictures"],
  ["answers", "Answers"], ["actions", "Actions and results"], ["between", "Text between actions"], ["steps", "Chain steps and called AIs"], ["writing", "Being written now"], ["typed", "What you're typing"],
];

let held = false;                // a button in the panel is being pressed: redrawing it now would lose the click
document.addEventListener("pointerdown", (e) => { held = !!panel?.contains(e.target); }, true);
for (const t of ["pointerup", "pointercancel"]) document.addEventListener(t, () => { setTimeout(() => { held = false; }, 0); }, true);

/** Each kind of thing in the chat: how big it is in full, how big as the model gets it, and whether it may be condensed. */
function kindsList(b, s) {
  const rows = KINDS.map((k) => [k, b.kinds?.[k.id]]).filter(([, x]) => x?.before > 0);
  if (!rows.length) return null;
  const say = (k, x) => {
    const on = kindOn(s, k.id), to = Math.min(x.before, x.after);
    if (k.id === "notes" && !x.after) return `${fmtNum(x.before)} → in the actions' summary`;
    // the first few percent are the request's own marks around it, not a change
    if (to < x.before * 0.95) return `${fmtNum(x.before)} → ${fmtNum(to)}`;
    return `${fmtNum(x.before)}, ${on ? "in full" : k.id === "mine" ? "word for word" : "in full (switched off)"}`;
  };
  return h("div.ctx-kinds", {}, h("div.ctx-events-h", {}, "In full → as the model gets it"),
    h("dl", {}, rows.flatMap(([k, x]) => [h("dt", {}, k.label), h("dd", {}, say(k, x))])),
    h("p.ctx-notes", {}, "Never condensed: the instructions and tools, and pictures you attached."));
}

/** Redraw the panel if it is open (called on every meter update and event). */
export function refreshPanel() {
  if (!panel || panel.hidden || !app.chat || held) return;
  const nctx = app.status?.engine?.n_ctx || 0;
  if (!nctx) return closePanel();
  const b = app.breakdown(app.chat);
  const u = liveUse;
  // idle: from the rows themselves, never from a number worked out earlier (before the tools had loaded: 60k over 19k)
  const used = u ? app.ctxUsed || b.total : app.chat.messages.length ? b.next + (app.ctxTyped || 0) : app.ctxUsed || b.total;
  // one count for everything: while an answer runs, the engine's; else what the next message will send. The rows are
  // made to add up to it (memoryRows), and Free is what is left of it.
  b.typed = u ? 0 : app.ctxTyped || 0;
  const shown = Math.min(used, nctx);
  const typed = Math.min(b.typed, used);
  const parts = [...memoryRows(SEG.filter(([k]) => k !== "typed").map(([k, label]) => [k, label, b[k] || 0]), used - typed,
    { restLabel: "Everything else in this answer" }), ...(typed ? [["typed", "What you're typing", typed]] : [])];
  const free = Math.max(0, nctx - used);
  const pct = Math.min(100, (used / nctx) * 100);
  const scale = used > nctx ? nctx / used : 1;
  const last = u ? 0 : app.lastAnswerUse?.(app.chat) || 0;
  const busy = app.isCompacting?.(app.chat);
  const state = u?.phase === "reading" ? readingText(u.reading)
    : u ? { writing: "Writing the answer", thinking: "Thinking", running: "Running an action", waiting: "Sending", condensing: "Condensing earlier actions to make room" }[u.phase] || ""
      : "";
  const events = (app.chat.events || []).filter((e) => !(busy && e.busy)).slice(-6).reverse(); // condensing has its own box above
  panel.replaceChildren(...[
    h("div.ctx-panel-head", {}, h("b", {}, "The model's memory"),
      h("span", {}, used > nctx ? `full: about ${used.toLocaleString()} tokens, ${nctx.toLocaleString()} fit`
        : `${u && !u.est ? "now " : u ? "now about " : "next message: about "}${shown.toLocaleString()} of ${nctx.toLocaleString()} tokens · ${pct.toFixed(0)}%`)),
    state ? h("div.ctx-panel-state", {}, h("span.dot"), state) : null,
    busy ? compactBox() : null,
    h("div.ctx-stack", { "aria-hidden": "true" },
      ...parts.map(([key, , n]) => h("i", { dataset: { seg: key }, style: `width:${((n * scale) / nctx) * 100}%` }))),
    h("dl.ctx-legend", {},
      ...parts.flatMap(([key, label, n]) => [h("dt", { dataset: { seg: key } }, label), h("dd", {}, n.toLocaleString())]),
      h("dt", { dataset: { seg: "free" } }, "Free"), h("dd", {}, free.toLocaleString())),
    h("p.ctx-notes", {},
      [last > used * 1.1 ? `The last answer filled ${last.toLocaleString()} tokens while it worked; its thinking and long results aren't sent again.` : "",
        b.condensed ? `${b.condensed} older ${b.condensed === 1 ? "part is" : "parts are"} sent condensed (saves about ${fmtNum(b.condensedSaved)}).` : "",
        b.left ? `${b.left} oldest ${b.left === 1 ? "message no longer fits" : "messages no longer fit"} and ${b.left === 1 ? "is" : "are"} left out.` : "",
        b.shortened ? `Written files are sent again as short notes (saves about ${fmtNum(b.shortened)}).` : "",
        b.write ? `About ${fmtNum(b.write)} are kept free for the model to write in.` : "",
        app.chat.settings.compact === false ? "Condensing is off for this chat." : `Older parts are condensed when the chat fills ${Math.round(startShare(app.chat.settings) * 100)}%.`]
        .filter(Boolean).join(" ")),
    kindsList(b, app.chat.settings),
    events.length ? h("div.ctx-events", {}, h("div.ctx-events-h", {}, "What happened"), ...events.map(eventEl)) : null,
    h("div.ctx-panel-btns", {},
      h("button.btn.small", { type: "button", disabled: !!u, hidden: !!busy,
        onclick: () => { app.compactNow(); refreshPanel(); } }, "Condense now"),
      app.chat.notes?.text ? h("button.btn.small", { type: "button", disabled: !!u, title: app.chat.notes.text,
        onclick: () => { app.chat.notes = undefined; app.chat.index = undefined; app.saveChat(app.chat); refreshPanel(); } }, "Clear working notes") : null)]
    .filter(Boolean));
  place(panel, $("#ctx"), { align: "end", gap: 8 });
}
