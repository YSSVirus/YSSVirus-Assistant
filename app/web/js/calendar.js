// Settings → Google Calendar: connect / disconnect, who may use it, the access level, which calendars, and
// whether the assistant asks before each kind of action in each prompt mode. The server checks all of it again
// on every call; this panel only shows and changes the settings.
// Calendar names come from Google: they reach the page as text only, never as HTML.
import { h, icon, toast, ask } from "./ui.js";
import { MODES } from "./perms.js";

let app, refresh;
export function initCalendar(ctx, rerender) { app = ctx; refresh = rerender; }

const cal = { info: null, at: 0, error: "", busy: false, list: null, poll: 0 };

const USE = [["off", "Off"], ["this_pc", "This PC only"], ["any", "Any device"]];
const LEVEL = [["read", "Read only"], ["change", "Read + edit"], ["full", "Full"]];
const KIND_WORDS = { read: "Look at events", change: "Add or change events", delete: "Delete events", invite: "Email guests" };

export async function loadCalendar(force = false) {
  if (!force && Date.now() - cal.at < 10000) return;
  cal.at = Date.now();
  try { cal.info = await app.api.req("GET", "/api/calendar"); cal.error = ""; }
  catch (e) { cal.info = null; cal.error = e.message; }
  refresh();
}

async function act(body, okMsg) {
  cal.busy = true; refresh();
  try {
    const r = await app.api.req("POST", "/api/calendar", body, { timeout: 30000 });
    if (okMsg) toast(okMsg);
    return r;
  } catch (e) { toast(e.message, { error: true }); return null; }
  finally { cal.busy = false; await loadCalendar(true); app.loadTools?.(); }
}

const save = (patch, msg = "Saved") => act({ action: "settings", ...patch }, msg);

async function connect() {
  const r = await act({ action: "connect" });
  if (!r?.url) return;
  window.open(r.url, "_blank", "noopener,noreferrer");
  toast("Finish signing in on Google's page, then come back here.");
  clearInterval(cal.poll); // watch for the sign-in to finish (up to 10 minutes)
  const until = Date.now() + 600000;
  cal.poll = setInterval(async () => {
    await loadCalendar(true);
    if (cal.info?.connected || !cal.info?.signing_in || Date.now() > until) {
      clearInterval(cal.poll);
      if (cal.info?.connected) toast("Google Calendar connected");
    }
  }, 3000);
}

async function disconnect() {
  if (!await ask({ title: "Disconnect Google Calendar?", text: "The assistant loses access right away. The sign-in is "
    + "revoked at Google and removed from this PC. Your calendar itself isn't changed.", ok: "Disconnect", danger: true })) return;
  const r = await act({ action: "disconnect" });
  if (r) toast(r.revoke_skipped ? "Disconnected here. Not revoked at Google, because Gmail uses the same Google sign-in "
    + "and is still connected: disconnect Gmail too to revoke it."
    : r.revoked_at_google ? "Disconnected and revoked at Google" : "Removed here. Google didn't confirm the revoke: "
    + "you can also remove it at myaccount.google.com → Security → Third-party access.");
}

async function loadList() {
  try { cal.list = (await app.api.req("POST", "/api/calendar", { action: "calendars" })).items; }
  catch (e) { toast(e.message, { error: true }); cal.list = null; }
  refresh();
}

function seg(options, value, onPick, label, disabled) {
  return h("div.seg", { role: "group", "aria-label": label }, options.map(([v, text]) =>
    h("button", { type: "button", disabled, "aria-pressed": String(v === value), onclick: () => v !== value && onPick(v) }, text)));
}

function askTable(i) {
  const head = h("tr", {}, h("th", {}, "Ask first?"), MODES.map((m) => h("th", { scope: "col", title: `${m.risk}: ${m.text}` }, m.name.replace(" Prompt", ""))));
  const rows = i.kinds.map((k) => h("tr", {}, h("th", { scope: "row" }, KIND_WORDS[k] || k), MODES.map((m) => {
    const id = m.id;
    const on = i.ask?.[id]?.[k] !== false;
    const changed = on !== (i.default_ask?.[id]?.[k] !== false);
    return h("td", {}, h("input", { type: "checkbox", checked: on, disabled: cal.busy,
      "aria-label": `${KIND_WORDS[k]} in ${m.name}: ask first`, title: changed ? "Changed from the default for this mode" : "",
      class: changed ? "changed" : "",
      onchange: (e) => save({ ask: { [id]: { [k]: e.target.checked } } }) }));
  })));
  return h("table.cal-ask", {}, h("thead", {}, head), h("tbody", {}, rows));
}

export function calendarSect(sect, hint) {
  loadCalendar();
  const i = cal.info;
  if (!i) return sect("Google Calendar", hint(cal.error ? `Can't load: ${cal.error}` : "Loading…"));
  const local = i.local;
  const kids = [];
  if (!i.configured) {
    kids.push(hint("Not set up yet: the owner makes a Google OAuth client (type Desktop app) and puts GOOGLE_CLIENT_ID and "
      + "GOOGLE_CLIENT_SECRET in .env on the PC that runs the assistant, then restarts it. README: Google Calendar."));
  }
  // connection
  const status = i.connected
    ? h("p", {}, icon("i-check"), ` Connected${i.account ? ` to ${i.account}` : ""} · granted: ${i.granted}`
      + (i.encrypted ? " · sign-in stored encrypted (Windows)" : " · sign-in stored readable only by this user"))
    : h("p", {}, i.signing_in ? "Waiting for you to finish on Google's page…" : "Not connected.");
  kids.push(status);
  if (i.signin_error) kids.push(h("p.hint.error", {}, i.signin_error));
  if (i.needs_reconnect) kids.push(h("p.hint", {}, icon("i-warn"), " The access level is higher than what Google granted: connect again to grant it."));
  kids.push(h("div.row", {},
    i.connected && !i.needs_reconnect ? null : h("button.btn.small.primary", { type: "button", disabled: cal.busy || !i.configured || !local,
      title: local ? "" : "Only on the PC that runs the assistant", onclick: connect }, i.connected ? "Connect again" : "Connect Google Calendar"),
    i.signing_in ? h("button.btn.small", { type: "button", onclick: () => act({ action: "cancel" }) }, "Cancel sign-in") : null,
    i.connected ? h("button.btn.small.danger", { type: "button", disabled: cal.busy, onclick: disconnect }, "Disconnect") : null));
  if (!local) kids.push(hint("Connecting, and giving the assistant more access, only work on the PC that runs it. Taking access away works from here."));
  // who / what
  kids.push(h("div.field", {}, h("label", {}, "Who may use it (your account)"),
    seg(USE, i.use, (v) => save({ use: v }), "Who may use Google Calendar", cal.busy)));
  kids.push(h("div.field", {}, h("label", {}, "What the assistant may do"),
    seg(LEVEL, i.access, (v) => save({ access: v }, v === "read" ? "Saved" : "Saved: connect again so Google grants it"),
      "Access level", cal.busy)));
  kids.push(hint("Read only: Google itself refuses any change. Read + edit: add and change events. Full: also delete "
    + "events, add guests and email them invites. \"Any device\" means signed-in devices like your phone."));
  // calendars
  const chosen = i.calendars || [];
  const calRow = h("div.field", {}, h("label", {}, "Calendars it may use"),
    h("p", {}, chosen.includes("*") ? "All calendars on the account" : chosen.join(", ") || "none"),
    i.connected ? h("button.btn.small", { type: "button", onclick: loadList }, "Choose…") : null);
  kids.push(calRow);
  if (cal.list) {
    kids.push(h("ul.cal-list", {}, cal.list.map((c) => h("li", {}, h("label", {},
      h("input", { type: "checkbox", checked: chosen.includes("*") || chosen.includes(c.id), disabled: cal.busy || chosen.includes("*"),
        onchange: (e) => save({ calendars: e.target.checked ? [...chosen, c.id] : chosen.filter((x) => x !== c.id) }) }),
      ` ${c.name || c.id}`, h("small", {}, ` · ${c.role}`)))),
    h("li", {}, h("label", {}, h("input", { type: "checkbox", checked: chosen.includes("*"), disabled: cal.busy,
      onchange: (e) => save({ calendars: e.target.checked ? ["*"] : ["primary"] }) }), " All, including ones added later"))));
  }
  // asking
  kids.push(h("div.field", {}, h("label", {}, "When it asks first, per prompt mode"), askTable(i)));
  kids.push(hint("Defaults follow your prompt mode (reads ask only in Strict; changes ask in Standard and Strict). "
    + "Ticked = asks before that kind of action. Your current mode is set under Permissions (the lock by the wrench)."));
  return h("section.sect", { id: "calendar-sect" }, h("h3", {}, "Google Calendar"), ...kids.filter(Boolean));
}

export const calendarSummary = () => !cal.info ? "" : cal.info.connected
  ? `Connected · ${(LEVEL.find(([v]) => v === cal.info.access) || [, ""])[1]}` : "Not connected";
