// The live browser in the chat (v62): what the AI's sandboxed browser shows right now, whose turn it is, and taking over.
// The endpoints are described in livebrowser.py. Rules kept here:
//  - what the person types while in control goes only into the "input" action: never into the chat, a draft, storage,
//    the console, an address or an error message;
//  - a page's address, its title and the held requests come from strangers: they reach the page only as text;
//  - nothing here ever takes the focus away from the message box by itself.
import { $, h, icon, iconBtn, toast, fmtTook } from "./ui.js";
import { makeInk, markText, markPicture } from "./livemark.js";
import { isStreaming } from "./chat.js";

let app;

// ---------------------------------------------------------------- small sums and words (pure; livebrowser_cases.mjs)

export const LIVE_TOOLS = new Set(["run_app", "browser"]);
export const BATCH_MAX = 100;       // events in one request (the server's limit)
export const TEXT_MAX = 2000;       // characters in one text event
const DRAG_FROM = 8;                // a press that moves further than this (screen pixels) scrolls instead of clicking
const MOVE_MS = 250;                // how often the page hears where the mouse is
const DOUBLE_MS = 260;              // a second click this soon makes it a double click

/** A point on the screen -> the page's own CSS pixels, however big the picture is shown. Null when that can't be known. */
export function pagePoint(x, y, rect, size) {
  if (!(rect?.width > 0) || !(rect?.height > 0) || !(size?.w > 0) || !(size?.h > 0)) return null;
  const at = (v, from, shown, real) => Math.max(0, Math.min(real - 1, Math.round(((v - from) / shown) * real)));
  return { x: at(x, rect.left, rect.width, size.w), y: at(y, rect.top, rect.height, size.h) };
}

/** Only a real JPEG data address is ever shown; anything else ("https://...", "data:image/svg+xml...") is refused. */
export const safePicture = (s) => typeof s === "string" && /^data:image\/jpeg;base64,[A-Za-z0-9+/]+={0,2}$/.test(s);

const APP = { copying: "Copying the project into the sandbox", installing: "Installing what the app needs",
  starting: "Starting the app", running: "The app is running", ended: "The app has stopped" };

/** Whose turn it is and what is going on, in one sentence. */
export function liveWords(s) {
  if (!s) return "";
  if (s.state === "closing") return "Closing";
  if (s.state === "resting") return "Put away to save memory";
  if (s.state === "starting") return s.step || APP[s.app?.state] || "Starting";
  if (s.control === "person") return s.waiting ? "You have control · the assistant is waiting to go on" : "You have control";
  if (s.paused) return s.waiting ? "Paused · the assistant is waiting to go on" : "Paused";
  return s.step || (s.browser ? "The assistant has control" : APP[s.app?.state] || "Ready");
}

/** "closes in 9 min without use", from the seconds left. */
export function leftWords(sec) {
  if (!Number.isFinite(sec)) return "";
  const s = Math.max(0, Math.round(sec));
  return s < 1 ? "closing now, not used" : `closes in ${s < 90 ? `${s} s` : `${Math.round(s / 60)} min`} without use`;
}

/** How long until the next look, in ms; null = don't look at all. */
export function pollDelay({ session = null, expecting = false, collapsed = false, hidden = false, fails = 0 } = {}) {
  if (hidden || (!session && !expecting)) return null;
  if (fails) return Math.min(10000, 1000 * 2 ** (fails - 1));
  if (!session) return 1500;
  if (collapsed) return 5000;
  return session.control === "person" ? 400 : 1000;
}

const KEYS = new Set(["Enter", "Tab", "Escape", "Backspace", "Delete", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight",
  "Home", "End", "PageUp", "PageDown"]);

/** What a pressed key means for the page: an event, "leave" (F6: back out of the page), or null (not for the page). */
export function keyEvent(e) {
  if (e.key === "F6") return "leave";
  const altGr = e.getModifierState?.("AltGraph");
  if (e.isComposing || (!altGr && (e.ctrlKey || e.metaKey || e.altKey))) return null;
  if (KEYS.has(e.key)) return { t: "key", key: e.key === "Tab" && e.shiftKey ? "Shift+Tab" : e.key };
  return [...(e.key || "")].length === 1 ? { t: "text", text: e.key } : null;
}

/** Put an event at the end of the queue; typing and scrolling that hasn't left yet grows instead of piling up. */
export function addEvent(q, ev) {
  const last = q[q.length - 1];
  if (ev.t === "text" && last?.t === "text" && last.text.length + ev.text.length <= TEXT_MAX) last.text += ev.text;
  else if (ev.t === "scroll" && last?.t === "scroll" && last.x === ev.x && last.y === ev.y) { last.dx += ev.dx; last.dy += ev.dy; }
  else if (ev.t === "move" && last?.t === "move") Object.assign(last, ev);
  else q.push({ ...ev });
  return q;
}

/** Sends events in order, one request at a time; what arrives meanwhile goes together in the next one. After a failure
 *  the rest is dropped: clicks and keys on a page that missed some would land in the wrong place. */
export function makeSender({ post, onReply = () => {}, onFail = () => {} }) {
  const q = [];
  let busy = false, waiting = [];
  const pump = async () => {
    if (busy) return;
    busy = true;
    while (q.length) {
      try { onReply(await post(q.splice(0, BATCH_MAX))); } catch (e) { q.length = 0; onFail(e); }
    }
    busy = false;
    for (const f of waiting.splice(0)) f();
  };
  return {
    push(ev) { addEvent(q, ev); pump(); },
    clear() { q.length = 0; },
    idle: () => (busy ? new Promise((r) => waiting.push(r)) : Promise.resolve()),
  };
}

// ---------------------------------------------------------------- state

const L = { gen: 0, epoch: 0, session: null, shot: "", have: 0, got: 0, closed: "", target: "here", collapsed: false, big: false,
  polling: null, timer: 0, tick: 0, asked: 0, fails: 0, lastOk: 0, error: "", acting: null, expectUntil: 0, stopSent: "",
  mark: null, keys: matchMedia("(hover:none)").matches }; // mark: {image, why} while the person marks things on a page that stands still
let ui = null, sender = null, held = null; // held: a click waiting a moment to see whether it becomes a double click

const mine = (s) => (s && s.chat === app.chat?.id ? s : null);
const runningTool = () => !!$("#thread .tool[data-live][data-state=running]");
const expecting = () => Date.now() < L.expectUntil || runningTool();
const inControl = () => L.session?.control === "person" && L.session.state === "ready" && !L.acting && !L.mark;

/** What was typed in the address bar -> an address. Words that aren't one are searched for. */
export function addressOf(text) {
  const t = String(text || "").trim();
  if (!t) return "";
  if (/^https?:\/\//i.test(t)) return t;
  if (/^yss-app(:\d+)?(\/|$)/i.test(t)) return `http://${t}`;
  if (!/\s/.test(t) && /^[^/?#]+\.[a-z\d-]{2,}(:\d+)?([/?#]|$)/i.test(t)) return `https://${t}`;
  return `https://duckduckgo.com/?q=${encodeURIComponent(t)}`;
}

/** The PCs the browser of this chat can be on: where its tools run, and the AI PC when answers run there. */
function targets() {
  const ai = !!app.toolsInfo?.ai_pc;
  if (!ai) return ["here"];
  return app.chat?.settings?.toolsOn === "ai_pc" ? ["ai_pc", "here"] : ["here", "ai_pc"];
}

function forget() {
  clearTimeout(L.timer);
  clearTimeout(held?.timer);
  held = null;
  L.polling?.abort();
  sender.clear();
  L.gen++;
  endMark();
  Object.assign(L, { session: null, shot: "", have: 0, closed: "", fails: 0, error: "", acting: null, expectUntil: 0 });
}

/** A chat was opened: look once whether a browser is open for it. */
async function chatOpened() {
  if (app.runner) return;
  forget();
  if (ui) { ui.text.value = ""; draw(); }
  if (!app.chat?.messages?.length) return; // a new chat can't have one
  const gen = L.gen;
  for (let i = 0; i < 20 && !app.toolsInfo; i++) await new Promise((r) => setTimeout(r, 100)); // which PC: known once the tools are
  if (gen !== L.gen) return;
  for (const t of targets()) {
    L.target = t;
    await look();
    if (gen !== L.gen || L.session) return;
  }
  L.target = targets()[0];
}

/** A run_app / browser action is running in this chat (drawn by tools.js, here or in an answer watched from the AI PC). */
function toolSeen(c) {
  if (app.runner || !LIVE_TOOLS.has(c.name)) return;
  if (c.status !== "running" && !(isStreaming() && (c.status === "ok" || c.status === "error"))) return;
  const fresh = Date.now() >= L.expectUntil;
  L.expectUntil = Date.now() + 15000;
  if (!L.session && fresh) schedule(100);
}

// ---------------------------------------------------------------- talking to the server

function schedule(ms) {
  clearTimeout(L.timer);
  const d = pollDelay({ session: L.session, expecting: expecting(), collapsed: L.collapsed, hidden: document.hidden, fails: L.fails });
  if (d == null || app.runner) return;
  L.timer = setTimeout(look, ms ?? d);
}

/** One look at the server; never two at the same time. */
async function look() {
  clearTimeout(L.timer);
  if (L.polling || !app.api?.live || !app.chat) return;
  const { gen, epoch } = L, ctrl = L.polling = new AbortController();
  L.asked = Date.now();
  let again;
  try {
    const r = await app.api.live({ chat: app.chat.id, since: L.have, target: L.target }, { signal: ctrl.signal });
    if (gen === L.gen) {
      if (epoch === L.epoch) take(r);
      else again = 50; // the person pressed a button meanwhile: this answer is from before it
      L.fails = 0;
    }
  } catch (e) {
    if (gen === L.gen) {
      L.fails++;
      if (e.status === 401) L.error = "You're signed out, so the picture has stopped.";
    }
  }
  if (L.polling === ctrl) L.polling = null;
  if (gen !== L.gen) return;
  if (!L.session && !L.fails && expecting()) { // not on this PC (yet): try the other one next
    const t = targets();
    L.target = t[(t.indexOf(L.target) + 1) % t.length];
  }
  draw();
  schedule(again);
}

/** What the server said (to a look or to an action). */
function take(r) {
  const s = mine(r?.session), had = L.session;
  if (s) {
    if (had?.id !== s.id) { endMark(); Object.assign(L, { shot: "", have: 0, error: "" }); }
    L.closed = "";
    if (safePicture(r.image)) { L.shot = r.image; L.have = s.frame || 0; }
    else if (r.image) L.error = "The picture was in a form this app doesn't accept, so it isn't shown.";
  } else if (had) {
    L.closed = (typeof r?.closed === "string" && r.closed) || "The live browser has closed.";
    L.shot = "";
    L.have = 0;
    endMark();
  }
  if (s?.control !== "person") { sender.clear(); clearTimeout(held?.timer); held = null; }
  L.session = s;
  L.got = L.lastOk = Date.now();
}

const WHY = { no_live_browser: "This browser has already closed.", not_yours: "This browser belongs to someone else's chat.",
  tools_not_allowed: "You may watch, but your account can't take control here.", not_in_control: "You no longer have control of this browser." };
const why = (e) => WHY[e.code] || (e.status === 0 ? "Can't reach the server. Try again in a moment." : e.message || "That didn't work.");

const DOING = { pause: "Pausing", resume: "Resuming", takeover: "Taking control", handback: "Handing back", close: "Closing", snap: "Holding the page still" };

async function act(action) {
  const s = L.session;
  if (!s || L.acting) return;
  const { gen } = L;
  L.error = "";
  L.acting = { action, at: Date.now() };
  draw();
  if (action === "handback") { flushClick(); await sender.idle(); } // the last keys go first
  if (gen !== L.gen) return;
  L.epoch++;
  if (action === "close") sender.clear();
  draw();
  try {
    const r = await app.api.liveAction(body(s, { action }));
    if (gen !== L.gen) return;
    take(r);
  } catch (e) {
    if (gen !== L.gen) return;
    L.error = why(e);
    L.stopSent = "";
  }
  L.epoch++;
  L.acting = null;
  draw();
  if (action === "takeover" && inControl() && !matchMedia("(hover:none)").matches) ui.frame.focus({ preventScroll: true }); // they asked for the page
  schedule(50);
}

// ---------------------------------------------------------------- marking (livemark.js)

function endMark() {
  if (!L.mark) return;
  L.mark = null;
  ui.ink.stop();
}

/** Select or Circle: the page stands still, and what is pressed or drawn on it is a mark. */
async function startMark(tool) {
  const s = L.session;
  if (L.mark) { ui.ink.use(tool); return draw(); }
  if (!s || L.acting) return;
  const { gen } = L;
  L.error = "";
  L.acting = { action: "snap", at: Date.now() };
  draw();
  flushClick();
  await sender.idle();
  if (gen !== L.gen) return;
  L.epoch++;
  try {
    const r = await app.api.liveAction(body(s, { action: "snap" }));
    if (gen !== L.gen) return;
    take(r);
    if (L.session && r.snap) {
      L.mark = { image: safePicture(r.snap.image) ? r.snap.image : "", why: String(r.snap.why || "") };
      ui.ink.start(tool, r.snap.items || [], { url: String(L.session.url || ""), title: String(L.session.title || ""), size: L.session.size });
    }
  } catch (e) {
    if (gen !== L.gen) return;
    L.error = why(e);
  }
  L.epoch++;
  L.acting = null;
  draw();
  schedule(50);
}

/** The marks go into the message box, as words and (when the model can see) as a picture; the person writes the rest. */
async function useMarks() {
  const { marks, page } = ui.ink, m = L.mark;
  if (!m || !marks.length) return;
  const vision = !!app.status?.engine?.vision, pic = m.image && vision ? await markPicture(m.image, marks, page).catch(() => null) : null;
  if (L.mark !== m) return;
  const n = marks.length;
  app.addMarks(markText(marks, page, !!pic), pic);
  endMark();
  draw();
  toast(`${n === 1 ? "Your mark is" : `Your ${n} marks are`} with your message. Write what you want done with ${n === 1 ? "it" : "them"}.`
    + (pic ? "" : vision ? " Only in words: the picture could show something you typed." : " Only in words: this model can't see pictures."));
}

/** Stop pressed for an answer on this device (chat.js stop()): the open chat's browser closes, no other. Its own session
 *  id goes along, so the server never closes a newer one or someone else's. Nothing open, or closing already: nothing. */
function stopped() {
  const s = L.session;
  if (!s || s.state === "closing" || L.acting?.action === "close" || L.stopSent === s.id) return;
  L.stopSent = s.id;
  if (!L.acting) act("close");
  else app.api.liveAction(body(s, { action: "close" })).catch(() => { L.stopSent = ""; }); // another button's request is still on its way
}

const body = (s, more) => ({ chat: s.chat, session: s.id, ...(L.target === "ai_pc" ? { target: "ai_pc" } : {}), ...more });

function makeInput() {
  let gen = 0;
  return makeSender({
    post: (events) => { gen = L.gen; return app.api.liveAction(body(L.session, { action: "input", events })); },
    onReply: (r) => { if (gen === L.gen && !L.acting) { take(r); draw(); } },
    // own words only: a server message about typed text could repeat it
    onFail: (e) => {
      if (gen !== L.gen) return;
      L.error = `${WHY[e.code] || (e.status === 0 ? "Can't reach the server." : "The page didn't take that.")} Your last clicks or typing may be missing.`;
      draw();
      schedule(50);
    },
  });
}

function flushClick() {
  if (!held) return;
  clearTimeout(held.timer);
  const { ev } = held;
  held = null;
  if (L.session) sender.push(ev);
}

function input(ev) {
  if (!inControl()) return;
  flushClick();
  L.error = "";
  sender.push(ev);
}

function type(text) {
  const chars = [...text];
  while (chars.length) input({ t: "text", text: chars.splice(0, TEXT_MAX / 2).join("") }); // whole characters, also emoji
}

/** Where the mouse is, now and then: menus open under it. Never between the two clicks of a double click. */
function moved(p) {
  if (!inControl() || held || Date.now() - (L.movedAt || 0) < MOVE_MS) return;
  L.movedAt = Date.now();
  sender.push({ t: "move", ...p });
}

function click(p, button) {
  if (!inControl()) return;
  if (held && button === "left" && Math.abs(held.ev.x - p.x) < 12 && Math.abs(held.ev.y - p.y) < 12) {
    held.ev.count = 2;
    return flushClick();
  }
  flushClick();
  L.error = "";
  const ev = { t: "click", x: p.x, y: p.y, button, count: 1 };
  if (button !== "left") return sender.push(ev);
  held = { ev, timer: setTimeout(flushClick, DOUBLE_MS) };
}

// ---------------------------------------------------------------- the panel

function build() {
  const btn = (act_, label, ico, cls = "") => h(`button.btn.small${cls}`, { type: "button", dataset: { act: act_ }, onclick: () => act(act_) }, icon(ico), label);
  const key = (label, k, title = label) => h("button.chip-btn", { type: "button", title, "aria-label": title, onclick: () => input({ t: "key", key: k }) }, label);
  const u = ui = {};
  u.words = h("span.lb-words", { role: "status" });
  u.took = h("span.lb-took", { "aria-hidden": "true" });
  u.big = iconBtn("i-expand", "Bigger picture", () => { L.big = !L.big; draw(); });
  u.fold = iconBtn("i-down", "Hide the live browser", () => { L.collapsed = !L.collapsed; draw(); if (L.collapsed) schedule(); else look(); });
  u.gone = iconBtn("i-x", "Dismiss", () => { L.closed = ""; draw(); });
  u.note = h("p.lb-note", { role: "alert" });
  u.stale = h("p.lb-note.warn", { role: "status" });
  // the browser's own bar
  const go = (ico, label, ev) => h("button.icon-btn", { type: "button", title: label, "aria-label": label, onclick: () => input(ev) }, icon(ico));
  u.navs = [go("i-left", "Page back", { t: "back" }), go("i-right", "Page forward", { t: "forward" }), go("i-refresh", "Reload the page", { t: "reload" })];
  u.go = h("input.lb-go", { type: "text", "aria-label": "Address", inputmode: "url", autocomplete: "off", autocapitalize: "off", autocorrect: "off", spellcheck: "false",
    enterkeyhint: "go", "data-lpignore": "true", "data-1p-ignore": "", onfocus: () => u.go.select(),
    onkeydown: (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); u.go.blur(); draw(); } } });
  u.addr = h("form.lb-addr", { autocomplete: "off", onsubmit: (e) => {
    e.preventDefault();
    const to = addressOf(u.go.value);
    if (!to || !inControl()) return;
    input({ t: "open", url: to });
    u.frame.focus({ preventScroll: true });
  } });
  u.where = h("span.tag.muted");
  u.url = h("span.lb-url");
  u.title = h("span.lb-title");
  u.img = h("img", { alt: "", draggable: false });
  u.mark = h("span.lb-mark", { title: "Where the assistant last clicked" });
  u.tap = h("span.lb-tap");
  u.ink = makeInk({ onChange: () => { if (L.mark) draw(); } });
  u.offer = h("button.btn.small.primary.lb-offer", { type: "button", onclick: (e) => { e.stopPropagation(); act("takeover"); } }, icon("i-edit"), "Take control");
  u.frame = h("div.lb-frame", {}, u.img, u.mark, u.tap, u.ink.svg, u.ink.tip, u.offer);
  u.none = h("p.lb-none");
  u.heldList = h("ul");
  u.held = h("div.lb-held", {}, h("b", {}, icon("i-warn"), "Held back, not sent"), u.heldList,
    h("p", {}, "The assistant has to ask you before this goes out."));
  u.text = h("input", { type: "text", "aria-label": "Text for the page", placeholder: "Type for the page…", autocomplete: "off", autocapitalize: "off",
    autocorrect: "off", spellcheck: "false", enterkeyhint: "send", maxlength: TEXT_MAX, "data-lpignore": "true", "data-1p-ignore": "" });
  u.dots = h("button.chip-btn", { type: "button", "aria-pressed": "false", title: "Show dots instead of the text", "aria-label": "Show dots instead of the text",
    onclick: () => { const on = u.text.classList.toggle("dots"); u.dots.setAttribute("aria-pressed", String(on)); } }, icon("i-lock"));
  u.type = h("form.lb-type", { autocomplete: "off", onsubmit: (e) => {
    e.preventDefault();
    if (!inControl()) return;
    const t = u.text.value;
    u.text.value = "";
    if (t) type(t); else input({ t: "key", key: "Enter" });
  } }, u.text, u.dots, h("button.btn.small", { type: "submit" }, "Type it"));
  u.keys = h("div.lb-keys", { role: "group", "aria-label": "Keys for the page" },
    key("Enter", "Enter"), key("Tab", "Tab"), key("⌫", "Backspace", "Backspace"), key("Esc", "Escape", "Escape"), key("←", "ArrowLeft", "Left"), key("↑", "ArrowUp", "Up"),
    key("↓", "ArrowDown", "Down"), key("→", "ArrowRight", "Right"),);
  u.help = h("p.lb-help", {}, "What you type goes only to this browser, not to the chat or the assistant.",
    h("span", {}, " Click the page to use your keyboard on it; F6 leaves it."));
  u.hold = h("p.lb-help"); // what the assistant typed is still kept in the page
  u.after = h("p.lb-help", {}, "After you hand back: The assistant can now open links on sites you signed in to. It only asks before sending data.");
  u.pause = btn("pause", "Pause", "i-stop");
  u.resume = btn("resume", "Resume", "i-right", ".primary");
  u.over = btn("takeover", "Take control", "i-edit", ".primary");
  u.back = btn("handback", "Hand back", "i-check", ".primary");
  const own = (name, label, ico, fn, cls = "", title = label) => h(`button.btn.small${cls}`, { type: "button", dataset: { act: name }, title, onclick: fn }, icon(ico), label);
  u.pick = own("select", "Select", "i-check", () => startMark("select"), "", "Pick things on the page and tell the assistant about them");
  u.circle = own("circle", "Circle", "i-edit", () => startMark("circle"), "", "Draw around something on the page and tell the assistant about it");
  u.keysBtn = own("keys", "Keys", "i-more", () => { L.keys = !L.keys; draw(); }, "", "Show a text field and keys for the page");
  u.undo = own("undo", "Undo", "i-left", () => u.ink.undo());
  u.grow = own("grow", "Bigger", "i-expand", () => u.ink.bigger(), "", "Select what is around it instead");
  u.unmark = own("unmark", "Cancel", "i-x", () => { endMark(); draw(); });
  u.use = own("use", "Add to message", "i-send", useMarks, ".primary");
  u.markHelp = h("p.lb-help", { role: "status" });
  u.close = btn("close", "Close", "i-x");
  u.left = h("span.lb-left");
  u.body = h("div.lb-body", {}, h("div.lb-bar", {}, ...u.navs, u.addr), h("div.lb-stage", {}, u.frame, u.none), u.held);
  u.addr.append(u.where, u.url, u.go);
  u.foot = h("div.lb-foot", {}, u.markHelp, u.hold, u.help, u.type, u.keys, u.after, h("div.lb-acts", {}, u.over, u.back, u.pick, u.circle, u.undo, u.grow,
    u.use, u.unmark, u.pause, u.resume, u.keysBtn, u.close, u.left));
  u.el = h("section.lb", { id: "live-browser", "aria-label": "Live browser", hidden: true },
    h("div.lb-head", {}, h("div.lb-tab", {}, icon("i-device"), u.title), u.words, u.took, u.big, u.fold, u.gone), u.note, u.stale, u.body, u.foot);
  wireFrame(u.frame);
  u.text.addEventListener("keydown", (e) => { // nothing typed yet: these are meant for the page
    if (u.text.value || !/^(Backspace|Delete|Arrow)/.test(e.key) || !inControl()) return;
    const ev = keyEvent(e);
    if (ev) { e.preventDefault(); input(ev); }
  });
  u.el.addEventListener("keydown", (e) => { // Escape is the page's while you have control: it must not stop the answer
    if (e.key !== "Escape" || !(inControl() || L.mark)) return;
    e.preventDefault();
    e.stopPropagation();
    if (L.mark) { endMark(); return draw(); }
    input({ t: "key", key: "Escape" });
  });
  $(".composer-wrap").before(u.el);
}

/** Clicks, scrolling and the keyboard on the picture, while the person has control. */
function wireFrame(f) {
  let press = null; // {id, x, y, p, sx, sy, moved}
  const point = (e) => pagePoint(e.clientX, e.clientY, f.getBoundingClientRect(), L.session?.size);
  const scale = () => L.session.size.w / f.getBoundingClientRect().width;
  f.addEventListener("pointerdown", (e) => {
    if (!inControl() || e.button !== 0) return;
    const p = point(e);
    if (!p) return;
    press = { id: e.pointerId, x: e.clientX, y: e.clientY, p, sx: 0, sy: 0, moved: false };
    try { f.setPointerCapture(e.pointerId); } catch { /* the pointer is already gone */ }
  });
  f.addEventListener("pointermove", (e) => {
    if (!press && e.pointerType === "mouse") { const at = point(e); if (at) moved(at); }
    if (press?.id !== e.pointerId || !inControl()) return;
    const mx = press.x - e.clientX, my = press.y - e.clientY;
    if (!press.moved && Math.hypot(mx, my) < DRAG_FROM) return;
    press.moved = true;
    if (e.pointerType === "mouse") return; // a mouse has a wheel to scroll with: this drags on the page (sent when it lets go)
    const k = scale(), dx = Math.round(mx * k) - press.sx, dy = Math.round(my * k) - press.sy;
    press.sx += dx;
    press.sy += dy;
    if (dx || dy) input({ t: "scroll", ...press.p, dx, dy });
  });
  f.addEventListener("pointerup", (e) => {
    if (press?.id !== e.pointerId) return;
    const { moved: far, p } = press;
    press = null;
    if (!inControl()) return;
    if (far) {
      const to = e.pointerType === "mouse" && point(e);
      if (to) { f.focus({ preventScroll: true }); input({ t: "drag", ...p, x2: to.x, y2: to.y }); }
      return;
    }
    if (e.pointerType !== "touch") f.focus({ preventScroll: true }); // you clicked the page: your keyboard goes there
    ripple(p);
    click(p, "left");
  });
  f.addEventListener("mousedown", (e) => { if (inControl()) e.preventDefault(); }); // a tap must not close the phone's keyboard
  f.addEventListener("pointercancel", () => { press = null; });
  f.addEventListener("contextmenu", (e) => {
    if (!inControl()) return;
    e.preventDefault();
    press = null;
    const p = point(e);
    if (p) { ripple(p); click(p, "right"); }
  });
  f.addEventListener("wheel", (e) => {
    if (!inControl() || e.ctrlKey) return;
    const p = point(e);
    if (!p) return;
    e.preventDefault();
    const k = e.deltaMode === 1 ? 32 : e.deltaMode === 2 ? L.session.size.h : 1;
    const last = f.wheelAt && Date.now() - f.wheelAt.t < 400 ? f.wheelAt.p : p; // one spin stays in one place, so it can be added up
    f.wheelAt = { t: Date.now(), p: last };
    input({ t: "scroll", ...last, dx: Math.round(e.deltaX * k), dy: Math.round(e.deltaY * k) });
  }, { passive: false });
  f.addEventListener("keydown", (e) => {
    if (!inControl()) return;
    const ev = keyEvent(e);
    if (!ev) return;
    e.preventDefault();
    e.stopPropagation(); // nor any of the app's own shortcuts
    if (ev === "leave") ui.back.focus();
    else if (ev.t === "text") type(ev.text);
    else input(ev);
  });
  f.addEventListener("paste", (e) => {
    if (!inControl()) return;
    const t = e.clipboardData?.getData("text/plain");
    e.preventDefault();
    e.stopPropagation();
    if (t) type(t);
  });
}

function place(el, p) {
  const { w, h: hgt } = L.session.size;
  el.style.left = `${(p.x / w) * 100}%`;
  el.style.top = `${(p.y / hgt) * 100}%`;
}

function ripple(p) {
  place(ui.tap, p);
  ui.tap.classList.remove("on");
  void ui.tap.offsetWidth; // start the animation again
  ui.tap.classList.add("on");
}

const setText = (el, t) => { if (el.textContent !== t) el.textContent = t; };

/** Bring the panel up to date. It takes its room from the chat: someone reading the newest lines keeps seeing them. */
function draw() {
  if (!ui) { if (!L.session && !L.closed) return; build(); }
  const box = $("#scroller"), end = box.scrollHeight - box.scrollTop - box.clientHeight < 60, before = ui.el.offsetHeight;
  redraw();
  if (end && ui.el.offsetHeight !== before) box.scrollTop = box.scrollHeight;
}

/** In place: a button is never replaced under a finger. */
function redraw() {
  const s = L.session;
  const u = ui, person = s?.control === "person", ready = s?.state === "ready", busy = !!L.acting;
  u.el.hidden = !s && !L.closed;
  if (u.el.hidden || !s) { clearInterval(L.tick); L.tick = 0; } else L.tick ||= setInterval(drawTimes, 1000);
  if (u.el.hidden) return;
  const open = !!s && !L.collapsed;
  Object.assign(u.el.dataset, { open: String(open), big: String(L.big), control: s?.control || "" });
  setText(u.words, L.acting ? DOING[L.acting.action] : s ? liveWords(s) : L.closed);
  u.fold.hidden = !s;
  u.big.hidden = !open || !L.shot;
  u.gone.hidden = !!s;
  u.fold.setAttribute("aria-expanded", String(open));
  for (const [b, t] of [[u.fold, open ? "Hide the live browser" : "Show the live browser"], [u.big, L.big ? "Smaller picture" : "Bigger picture"]]) { b.title = t; b.setAttribute("aria-label", t); }
  const note = s ? L.error || String(s.notice || "") : "";
  setText(u.note, note);
  u.note.hidden = !note;
  u.body.hidden = u.foot.hidden = !open;
  drawTimes();
  if (!s) { u.text.value = ""; u.img.removeAttribute("src"); return; }

  u.where.hidden = !s.where;
  setText(u.where, s.where === "app" ? "Your app" : s.where === "web" ? "Website" : "");
  const typing = document.activeElement === u.go;
  setText(u.url, s.where === "app" ? String(s.url || "").replace(/^https?:\/\/yss-app(:\d+)?/i, "") || "/" : String(s.url || "").replace(/^about:blank$/, ""));
  u.url.title = String(s.url || "");
  setText(u.title, String(s.title || "") || (s.browser ? "New page" : "Live browser"));
  const shot = s.browser && !!L.shot && s.size?.w > 0 && s.size?.h > 0;
  u.frame.hidden = !shot;
  u.none.hidden = shot;
  if (shot) {
    const pic = L.mark?.image || L.mark?.shot || L.shot;
    if (L.mark && !L.mark.image) L.mark.shot = pic; // stands still too, but only here: this one isn't given to the assistant
    if (u.img.getAttribute("src") !== pic) u.img.src = pic;
    u.img.alt = `The page as the assistant's browser shows it${s.title ? `: ${s.title}` : ""}`;
    u.frame.style.setProperty("--ar", String(s.size.w / s.size.h));
    u.frame.style.setProperty("--pw", `${s.size.w}px`);
    u.mark.hidden = !s.click || person || !!L.mark;
    if (s.click) { place(u.mark, s.click); u.mark.classList.toggle("old", s.now - s.click.at > 10); }
  } else {
    u.img.removeAttribute("src");
    const a = s.app;
    setText(u.none, s.browser ? "Waiting for the first picture…"
      : a ? `${APP[a.state] || "The app"}: ${a.folder || ""}${a.port ? ` (port ${a.port})` : ""}. No page is open yet.` : "No page is open yet.");
  }
  const marking = !!L.mark, control = person && ready && !marking;
  u.frame.classList.toggle("live", control);
  if (control) { u.frame.tabIndex = 0; u.frame.setAttribute("role", "application"); u.frame.setAttribute("aria-label", "The page: your clicks and keys go here. F6 leaves it."); }
  else {
    const lost = document.activeElement === u.frame;
    for (const a of ["tabindex", "role", "aria-label"]) u.frame.removeAttribute(a);
    if (lost) u.frame.blur();
    if (!person) { u.text.value = ""; if (typing) u.go.blur(); } // not in control any more: nothing half-typed stays behind
  }
  const list = (s.held || []).flatMap((x) => (x.what || []).map(String));
  u.held.hidden = !list.length;
  if (u.heldKey !== list.join("\n")) { u.heldKey = list.join("\n"); u.heldList.replaceChildren(...list.map((t) => h("li", {}, t))); }
  u.help.hidden = !control;
  u.type.hidden = u.keys.hidden = !control || !L.keys;
  u.keysBtn.hidden = !control;
  u.keysBtn.setAttribute("aria-pressed", String(L.keys));
  u.go.hidden = !control;
  u.url.hidden = control;
  if (control && document.activeElement !== u.go) u.go.value = String(s.url || "").replace(/^about:blank$/, "");
  for (const b of u.navs) b.disabled = !control || busy;
  // marking: its own buttons take the place of the others
  u.el.dataset.mark = marking ? u.ink.tool : "";
  u.pick.hidden = u.circle.hidden = !s.can_control || !shot;
  for (const [b, t] of [[u.pick, "select"], [u.circle, "circle"]]) { b.disabled = busy || !ready; b.setAttribute("aria-pressed", String(marking && u.ink.tool === t)); }
  u.undo.hidden = u.use.hidden = u.unmark.hidden = u.markHelp.hidden = !marking;
  u.grow.hidden = !marking || !u.ink.canGrow();
  u.undo.disabled = u.use.disabled = !u.ink.marks.length;
  setText(u.markHelp, !marking ? "" : (u.ink.tool === "select" ? "Click the things you mean. Click one again to drop it." : "Draw around what you mean.")
    + " The page stands still while you do." + (L.mark.image ? "" : " The assistant gets your marks in words, without a picture."));
  for (const b of u.foot.querySelectorAll(".lb-type button,.lb-type input,.lb-keys button")) b.disabled = busy;
  u.pause.hidden = marking || person || s.paused;
  u.resume.hidden = marking || person || !s.paused;
  u.over.hidden = u.offer.hidden = marking || person || !s.can_control || !s.browser;
  u.offer.disabled = busy || !ready;
  u.back.hidden = marking || !person;
  u.after.hidden = !control;
  u.close.hidden = marking;
  u.hold.hidden = marking || !s.holding || u.over.hidden && !person;
  const lets = "Any click on the page, even just into a field, or Enter lets it go: to this site and to other sites the page uses.";
  setText(u.hold, person ? `What the assistant typed on this page is held for now. ${lets} Going to another address first throws it away, and may sign this browser out.`
    : `If you take control, what the assistant typed on this page is held at first. ${lets}`);
  for (const b of [u.pause, u.resume, u.over, u.back]) b.disabled = busy || !ready;
  u.close.disabled = busy || s.state === "closing";
}

/** The parts that move by themselves: how long a step takes, time left, and whether the server still answers. */
function drawTimes() {
  const s = L.session, now = Date.now();
  const since = (now - L.got) / 1000;
  const took = L.acting ? now - L.acting.at : s?.step && s.step_since && liveWords(s) === s.step ? (s.now - s.step_since + since) * 1000 : 0;
  setText(ui.took, took >= 1000 ? fmtTook(took) : "");
  setText(ui.left, s && s.idle_left != null ? leftWords(s.idle_left - since) : "");
  const quiet = now - L.lastOk;
  const lost = !!s && !document.hidden && (L.fails > 0 || (!!L.polling && now - L.asked > 4000));
  ui.stale.hidden = !lost;
  setText(ui.stale, lost ? `No answer from the server for ${fmtTook(quiet)}. The picture may be out of date; still trying.` : "");
}

export function initLiveBrowser(ctx) {
  app = ctx;
  sender = makeInput();
  app.liveChatOpened = chatOpened;
  app.liveTool = toolSeen;
  app.liveStop = stopped;
  document.addEventListener("visibilitychange", () => { if (document.hidden) clearTimeout(L.timer); else if (L.session || expecting()) look(); });
}
