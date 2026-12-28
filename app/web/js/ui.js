// Small UI helpers: element builder, icons, menus, dialogs, toasts, clipboard, dates.

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

/** h("button.icon-btn", {onclick, title}, child, ...) — strings become text nodes (never HTML). */
export function h(tag, props = {}, ...kids) {
  const [name, ...classes] = tag.split(".");
  const node = document.createElement(name || "div");
  if (classes.length) node.className = classes.join(" ");
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k === "dataset") Object.assign(node.dataset, v);
    else if (k === "html") node.innerHTML = v; // only for our own markup
    else if (k in node && typeof v !== "string") node[k] = v;
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false) node.append(kid);
  return node;
}

export function icon(name, cls = "") {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  if (cls) svg.setAttribute("class", cls);
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", `#${name}`);
  svg.append(use);
  return svg;
}

export function iconBtn(name, label, onclick, extra = {}) {
  return h("button.icon-btn", { type: "button", title: label, "aria-label": label, onclick, ...extra }, icon(name));
}

/** The name and size on a file's chip: a long name shows in full on hover, and on a tap or Enter. */
export function chipText(name, sub) {
  return h("button.txt", { type: "button", title: name, "aria-expanded": "false", onclick: (e) => {
    const full = e.currentTarget.closest(".chip").classList.toggle("full");
    e.currentTarget.setAttribute("aria-expanded", String(full));
  } }, h("b", {}, name), h("span", {}, sub));
}

// ---------------------------------------------------------------- toasts

export function toast(text, { action, onAction, error = false, ms = 4000 } = {}) {
  const box = $("#toasts");
  const t = h("div.toast" + (error ? ".err" : ""), { role: "status" }, h("span", {}, text));
  let timer;
  const close = () => { clearTimeout(timer); t.remove(); };
  if (action) t.append(h("button", { type: "button", onclick: () => { close(); onAction?.(); } }, action));
  box.append(t);
  timer = setTimeout(close, ms);
  return close;
}

// ---------------------------------------------------------------- dialog

/** confirm / prompt in one: resolves the input's value (prompt), true (confirm) or null (cancel). */
export function ask({ title, text = "", ok = "OK", cancel = "Cancel", danger = false, input = null, placeholder = "" }) {
  const dlg = $("#dialog");
  const form = $("#dialog-form");
  form.replaceChildren(...[ // replaceChildren would print a null as text
    h("h2", {}, title),
    text ? h("p", {}, text) : null,
    input !== null ? h("input", { id: "dialog-input", value: input, placeholder, "aria-label": title, maxlength: 120 }) : null,
    h("div.row", {},
      h("button.btn", { type: "button", value: "cancel", onclick: () => dlg.close("cancel") }, cancel),
      h("button.btn" + (danger ? ".danger" : ".primary"), { type: "submit", value: "ok" }, ok)),
  ].filter(Boolean));
  return new Promise((resolve) => {
    dlg.addEventListener("close", () => {
      if (dlg.returnValue !== "ok") return resolve(null);
      resolve(input !== null ? $("#dialog-input").value.trim() : true);
    }, { once: true });
    form.onsubmit = (e) => { e.preventDefault(); dlg.close("ok"); };
    dlg.returnValue = "";
    dlg.showModal();
    const inp = $("#dialog-input");
    if (inp) { inp.focus(); inp.select(); }
  });
}

/** A dialog with several fields, e.g. passwords. fields: [{id, label, type, autocomplete}].
 * Resolves to {id: value} or null when cancelled. */
export function askForm({ title, text = "", ok = "OK", danger = false, fields = [] }) {
  const dlg = $("#dialog");
  const form = $("#dialog-form");
  form.replaceChildren(...[ // replaceChildren, unlike h(), neither flattens lists nor skips nulls
    h("h2", {}, title),
    text ? h("p", {}, text) : null,
    ...fields.map((f) => h("label.dlg-field", {}, f.label,
      h("input", { id: "dlg-" + f.id, type: f.type || "text", autocomplete: f.autocomplete || "off", spellcheck: "false", maxlength: 256,
        value: f.value ?? undefined, placeholder: f.placeholder ?? undefined }))),
    h("div.row", {},
      h("button.btn", { type: "button", value: "cancel", onclick: () => dlg.close("cancel") }, "Cancel"),
      h("button.btn" + (danger ? ".danger" : ".primary"), { type: "submit", value: "ok" }, ok)),
  ].filter(Boolean));
  return new Promise((resolve) => {
    dlg.addEventListener("close", () => {
      if (dlg.returnValue !== "ok") return resolve(null);
      resolve(Object.fromEntries(fields.map((f) => [f.id, $("#dlg-" + f.id).value])));
    }, { once: true });
    form.onsubmit = (e) => { e.preventDefault(); dlg.close("ok"); };
    dlg.returnValue = "";
    dlg.showModal();
    form.querySelector("input")?.focus();
  });
}

// ---------------------------------------------------------------- menus & popovers

let openMenu = null;

export function closeMenu() {
  if (!openMenu) return;
  const { el, anchor, onClose } = openMenu;
  el.hidden = true;
  anchor?.setAttribute("aria-expanded", "false");
  openMenu = null;
  onClose?.();
  if (anchor && el.contains(document.activeElement)) anchor.focus();
}

export function place(el, anchor, { align = "end", gap = 6 } = {}) {
  el.style.left = el.style.top = "0px";
  const r = anchor.getBoundingClientRect();
  const w = el.offsetWidth, hgt = el.offsetHeight;
  const vw = innerWidth, vh = innerHeight;
  let left = align === "end" ? r.right - w : r.left;
  left = Math.max(8, Math.min(left, vw - w - 8));
  let top = r.bottom + gap;
  if (top + hgt > vh - 8 && r.top - gap - hgt > 8) top = r.top - gap - hgt;
  el.style.left = `${Math.round(left)}px`;
  el.style.top = `${Math.round(Math.max(8, top))}px`;
}

/**
 * items: [{label, sub, icon, onClick, danger, checked, disabled} | "hr" | {header}]
 */
export function showMenu(anchor, items, opts = {}) {
  const el = $("#menu");
  if (openMenu?.anchor === anchor) return closeMenu();
  closeMenu();
  el.replaceChildren(...items.map((it) => {
    if (it === "hr") return h("hr");
    if (it.header) return h("div.menu-h", {}, it.header);
    return h("button" + (it.danger ? ".danger" : ""), {
      type: "button", role: it.checked !== undefined ? "menuitemradio" : "menuitem",
      "aria-checked": it.checked !== undefined ? String(!!it.checked) : null, disabled: it.disabled,
      onclick: () => { closeMenu(); it.onClick?.(); },
    }, it.icon ? icon(it.icon) : null, h("span.lbl", {}, it.label, it.sub ? h("span.sub", {}, it.sub) : null));
  }));
  el.hidden = false;
  place(el, anchor, opts);
  anchor.setAttribute("aria-expanded", "true");
  openMenu = { el, anchor, onClose: opts.onClose };
  el.querySelector("button:not([disabled])")?.focus({ preventScroll: true });
}

export function menuKeys(e) {
  if (!openMenu) return false;
  const items = $$("button:not([disabled])", openMenu.el);
  const i = items.indexOf(document.activeElement);
  if (e.key === "Escape") { closeMenu(); return true; }
  if (e.key === "ArrowDown") { items[(i + 1) % items.length]?.focus(); return true; }
  if (e.key === "ArrowUp") { items[(i - 1 + items.length) % items.length]?.focus(); return true; }
  if (e.key === "Tab") { closeMenu(); return false; }
  return false;
}

document.addEventListener("pointerdown", (e) => {
  if (openMenu && !openMenu.el.contains(e.target) && !openMenu.anchor.contains(e.target)) closeMenu();
});
addEventListener("resize", () => closeMenu());

// ---------------------------------------------------------------- misc

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const ta = h("textarea", { style: "position:fixed;opacity:0" });
    ta.value = text;
    document.body.append(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch { /* ignore */ }
    ta.remove();
    return ok;
  }
}

/** Give the person a file. text: a string or bytes. In the phone app the phone saves it: its page can't download by itself. */
export function download(name, text, type = "application/json") {
  const phone = window.YSSAndroid;
  if (phone) {
    if (typeof phone.saveFile !== "function") { toast("This phone app is too old to save files. Install the newest one from the AI PC.", { error: true }); return; }
    const r = new FileReader();
    r.onload = () => {
      const said = phone.saveFile(name, String(r.result).split(",")[1] || "", type);
      if (said === "ok") toast(`Saved in Downloads: ${name}`); else toast(said || "The phone couldn't save the file.", { error: true });
    };
    r.readAsDataURL(new Blob([text], { type }));
    return;
  }
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = h("a", { href: url, download: name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

export function uid(prefix = "") {
  const a = new Uint8Array(8);
  crypto.getRandomValues(a);
  return prefix + [...a].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export function dayGroup(ts) {
  const d = new Date(ts), now = new Date();
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  if (ts >= start) return "Today";
  if (ts >= start - 864e5) return "Yesterday";
  if (ts >= start - 7 * 864e5) return "Previous 7 days";
  if (ts >= start - 30 * 864e5) return "Previous 30 days";
  return d.toLocaleDateString(undefined, { month: "long", year: "numeric" });
}

export function greeting() {
  const hr = new Date().getHours();
  return hr < 5 ? "Working late?" : hr < 12 ? "Good morning" : hr < 18 ? "Good afternoon" : "Good evening";
}

export const fmtNum = (n) => (n >= 1000 ? `${(n / 1000).toFixed(n >= 10000 ? 0 : 1)}k` : String(Math.round(n)));
export const fmtSecs = (ms) => (ms < 1000 ? `${Math.round(ms)} ms` : ms < 60000 ? `${(ms / 1000).toFixed(1)} s`
  : `${Math.floor(ms / 60000)} m ${Math.round((ms % 60000) / 1000)} s`);
export const fmtDur = (s) => (s < 60 ? `${Math.round(s)} s` : s < 3600 ? `${Math.round(s / 60)} min`
  : `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`);
/** How long something took, from milliseconds: "42 s", "3 m 5 s", "1 h 12 m". */
export const fmtTook = (ms) => {
  const s = Math.max(0, Math.round((ms || 0) / 1000));
  return s < 60 ? `${s} s` : s < 3600 ? `${Math.floor(s / 60)} m ${s % 60} s` : `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} m`;
};

// ---------------------------------------------------------------- wall-clock times (v56)
// Times in chats are shown in the AI PC's time zone (its UTC offset comes with /api/status), so the phone and the PC
// show the same "07:42". Until the offset is known, or when it is the device's own, the device's clock settings are used.
let pcOffset = null; // minutes east of UTC
export function setClockZone(min) { pcOffset = Number.isFinite(min) ? min : null; }
const shifted = (t) => pcOffset != null && pcOffset !== -new Date(t).getTimezoneOffset();
function fmtAt(t, opts) {
  if (!shifted(t)) return new Date(t).toLocaleString([], opts);
  return new Date(t + pcOffset * 60000).toLocaleString([], { ...opts, timeZone: "UTC" });
}
const dayKey = (t) => fmtAt(t, { year: "numeric", month: "2-digit", day: "2-digit" });
/** "07:42", or "17 Dec 07:42" when it isn't today (in the PC's time zone). */
export function clockText(t, now = Date.now()) {
  const hm = fmtAt(t, { hour: "2-digit", minute: "2-digit" });
  return dayKey(t) === dayKey(now) ? hm : `${fmtAt(t, { day: "numeric", month: "short" })} ${hm}`;
}
/** Always "07:42" (24-hour, no date): for text the model reads, which must not change from one request to the next. */
export const hhmm = (t) => fmtAt(t, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
/** The full time, for hover and tap: "Fri 18 Dec 2026, 07:42:13". */
export function fullTime(t) {
  const s = fmtAt(t, { weekday: "short", day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" });
  if (!shifted(t)) return s;
  const o = pcOffset, sign = o < 0 ? "-" : "+", a = Math.abs(o);
  return `${s} (AI PC time, UTC${sign}${String(Math.floor(a / 60)).padStart(2, "0")}:${String(a % 60).padStart(2, "0")})`;
}
/** A compact time that shows the full time on hover, and on tap (phones have no hover). */
export function timeEl(t, { prefix = "", suffix = "", title = "" } = {}) {
  if (!t) return null;
  return h("time.stamp", { datetime: new Date(t).toISOString(), title: `${title ? `${title} ` : ""}${fullTime(t)}`,
    dataset: { short: `${prefix}${clockText(t)}${suffix}`, full: `${prefix}${fullTime(t)}${suffix}` } }, `${prefix}${clockText(t)}${suffix}`);
}
if (typeof document !== "undefined") {
  document.addEventListener("click", (e) => {
    const el = e.target?.closest?.("time.stamp");
    if (!el?.dataset.full) return;
    const open = el.dataset.open === "1";
    el.dataset.open = open ? "" : "1";
    el.textContent = open ? el.dataset.short : el.dataset.full;
  });
}

/** Keep keyboard focus inside a panel while it is open; returns a release function. */
export function trapFocus(panel) {
  const prev = document.activeElement;
  const onKey = (e) => {
    if (e.key !== "Tab") return;
    const f = $$('button:not([disabled]),input:not([disabled]),textarea,select,a[href],[tabindex]:not([tabindex="-1"])', panel)
      .filter((x) => x.offsetParent !== null);
    if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  };
  panel.addEventListener("keydown", onKey);
  return () => { panel.removeEventListener("keydown", onKey); prev?.focus?.(); };
}
