// The "i" beside a name: what it does, how things stand and an example. Opens by resting on it, by keyboard focus and by tap,
// so the pages stay short without losing anything. The texts are in helptexts.js. Long plain explanations that a page writes
// under a setting are folded into the "i" too: they stay in the page (hidden, so search and screen readers have them).
// Warnings, errors, anything with a button or link, and anything that says how it is going right now always stay visible.
import { h, icon, place } from "./ui.js";
import { HELP, BUTTONS } from "./helptexts.js";

const SHORT = 72;     // a hint up to this long stays where it is
// says what is missing or can't be done here: must be seen without asking
const STATE = /^(loading|not |no |none|nothing|only an|an admin|another pc|the owner|this browser|this pc doesn't|change this on|connecting,|sharing,|from (here|this)|off:|available once|signed in with)|isn't (there|here|ready|installed|set up)|turned off on|needs docker/i;
const info = new WeakMap(); // the button -> { key, host }
let box = null, from = null, timer = 0, pinned = false, drawn = 0;

export const keyOf = (t) => (t || "").toLowerCase().replace(/\d[\d.,]*×?/g, "").replace(/\s+/g, " ").trim();
export const helpFor = (text, scope = "") => { const k = keyOf(text); return HELP[`${scope}:${k}`] || HELP[k] || null; };

/** May this explanation go behind the "i"? */
export function foldable(p) {
  return !p.classList.contains("folded") && p.textContent.trim().length > SHORT && !p.hasAttribute("role") && !p.matches(".bad,.warn,.err,.error,.keep")
    && !p.querySelector("button,a,input,select,code") && !STATE.test(p.textContent.trim()) && !p.closest(".lab-verdict,.lab-col,.lb-kit,.setup,dialog,.notice");
}

const labelOf = (f) => f.querySelector(":scope > label, :scope > .lab");
const ownText = (el) => [...el.childNodes].filter((n) => n.nodeType === 3 || n.matches?.("b,.help-t,label")).map((n) => n.textContent).join(" ").trim() || el.textContent.trim();

function addButton(el, name, folds, scope) {
  if (el.querySelector(".help")) return;
  const b = h("button.help", { type: "button", "aria-label": `About ${name}`, "aria-expanded": "false" }, icon("i-info"));
  info.set(b, { name, scope, folds });
  const t = [...el.childNodes].find((n) => (n.nodeType === 3 && n.textContent.trim()) || n.matches?.("label"));
  if (t && el.matches("label,.lab,label.check > span")) { const s = h("span.help-t"); t.before(s); s.append(t, b); } else el.append(b);
}

/** Give everything under `root` its "i". Safe to call again and again. */
export function dress(root, scope) {
  const folds = new Map(); // the label or heading -> its folded explanations
  const under = (el, p) => { if (el.hidden) el = el.closest(".sg-page")?.querySelector(".sg-name") || el; p.classList.add("folded"); folds.set(el, [...(folds.get(el) || []), p]); };
  for (const p of root.querySelectorAll("p.hint")) {
    if (!foldable(p)) continue;
    const f = p.closest(".field"), l = f && root.contains(f) && labelOf(f);
    if (l) { under(l, p); continue; }
    const s = p.closest(".sect");
    if (s && !s.querySelector("button:not(.help),input,select,textarea,dl,ul")) continue; // all this part has to say
    let e = p.previousElementSibling;
    while (e && !e.matches("h3,h4,h5")) e = scope === "settings" ? e.previousElementSibling : null;
    e ||= scope === "settings" && s ? s.querySelector("h3") : null;
    if (e) under(e, p);
  }
  for (const small of root.querySelectorAll("label.check > span > small")) { // a tick with a long note under it
    if (small.textContent.trim().length <= 44 || small.classList.contains("folded")) continue;
    under(small.parentElement, small);
  }
  for (const el of root.querySelectorAll("h3,h4,h5,.field > label:not(.check),label.check > span,.field > .lab,.lab.condense-lab")) {
    if (el.hidden || el.querySelector(".help") || el.closest(".lab-col,.lab-verdict,.lab-answer,.md") || (el.closest(".sg-frame") && !el.matches(".sg-name"))) continue;
    const name = ownText(el);
    if (folds.has(el) || helpFor(name, scope)?.some(Boolean)) addButton(el, name, folds.get(el) || [], scope);
  }
  for (const [el, list] of folds) if (!el.querySelector(".help")) addButton(el, ownText(el), list, scope);
  for (const b of root.querySelectorAll("button.btn:not([data-help])")) if (!b.title && BUTTONS[keyOf(b.textContent)]) b.dataset.help = keyOf(b.textContent);
}

/** Keeps a part of the page dressed, however often it is drawn again. */
export function watchHelp(root, scope) {
  wire();
  new MutationObserver(() => {
    dress(root, scope);
    if (from && !from.isConnected) { // drawn again while it was open: carry on at the new button
      const same = [...root.querySelectorAll(".help")].find((b) => info.get(b)?.name === box.dataset.name);
      if (same && !same.closest("[hidden]")) { from = same; same.setAttribute("aria-expanded", "true"); place(box, same, { align: "start" }); drawn = Date.now(); } else hideHelp();
    }
  }).observe(root, { childList: true, subtree: true });
  dress(root, scope);
}

function content(b) {
  if (b.dataset.help) return [h("p", {}, BUTTONS[b.dataset.help])];
  const { name, scope, folds } = info.get(b);
  const own = helpFor(name, scope) || ["", ""];
  const more = folds.map((p) => p.textContent.trim()).filter(Boolean);
  return [h("h6", {}, name), own[0] ? h("p", {}, own[0]) : null, ...more.map((t) => h("p", {}, t)),
    own[1] ? h("p.help-ex", {}, h("b", {}, "Example"), " ", own[1]) : null].filter(Boolean);
}

export function showHelp(b, pin = false) {
  clearTimeout(timer);
  if (!box) {
    box = h("div.help-pop", { id: "help-pop", role: "tooltip", hidden: true });
    box.addEventListener("pointerenter", () => clearTimeout(timer));
    box.addEventListener("pointerleave", () => !pinned && later(hideHelp, 200));
    document.body.append(box);
  }
  if (from && from !== b) from.setAttribute("aria-expanded", "false");
  from = b;
  pinned = pin;
  box.dataset.name = info.get(b)?.name || "";
  box.replaceChildren(...content(b));
  box.hidden = false;
  if (b.matches(".help")) { b.setAttribute("aria-expanded", "true"); b.setAttribute("aria-describedby", "help-pop"); }
  place(box, b, { align: "start" });
}

/** Closes it; says whether there was one. */
export function hideHelp() {
  clearTimeout(timer);
  if (!box || box.hidden) return false;
  box.hidden = true;
  from?.setAttribute("aria-expanded", "false");
  from = null;
  pinned = false;
  return true;
}
const later = (f, ms) => { clearTimeout(timer); timer = setTimeout(f, ms); };

let wired = false;
function wire() {
  if (wired) return;
  wired = true;
  const at = (e) => e.target.closest?.(".help,button[data-help]");
  document.addEventListener("pointerover", (e) => {
    const b = e.pointerType !== "touch" && at(e);
    if (b && b !== from) later(() => b.isConnected && showHelp(b), b.matches(".help") ? 120 : 700);
  });
  document.addEventListener("pointerout", (e) => {
    const b = at(e);
    if (b && !b.contains(e.relatedTarget)) { if (from === b && !pinned) later(hideHelp, 200); else if (from !== b) clearTimeout(timer); }
  });
  document.addEventListener("focusin", (e) => { const b = e.target.closest?.(".help"); if (b && b.matches(":focus-visible")) showHelp(b); });
  document.addEventListener("focusout", (e) => { if (e.target === from && !pinned) hideHelp(); });
  document.addEventListener("click", (e) => {
    const b = e.target.closest?.(".help");
    if (b) { e.preventDefault(); e.stopPropagation(); if (from === b && pinned) hideHelp(); else showHelp(b, true); return; }
    if (box && !box.contains(e.target)) hideHelp();
  }, true);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && hideHelp()) { e.preventDefault(); e.stopPropagation(); } }, true);
  document.addEventListener("scroll", (e) => { if (box && !box.hidden && !box.contains(e.target) && Date.now() - drawn > 150) hideHelp(); }, true); // (a redraw sets the scroll place again)
}
