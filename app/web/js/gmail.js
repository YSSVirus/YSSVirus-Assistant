// Settings → Gmail: connect your own Google account, choose what the assistant may do with it, disconnect.
// The server enforces every choice here (gmail.py, gateway.gmail_api / gmail_tool_call); this page only asks.
// Widening (connect, a higher level, sends without asking, a longer recipient list) works only on the PC that
// runs the AI; lowering and disconnecting work from any signed-in device.
import { h, icon, toast, ask, askForm } from "./ui.js";

let app;
let refresh = () => {};
export function initGmail(ctx, rerender) { app = ctx; refresh = rerender; }

const g = { info: null, at: 0, error: "", rec: null, poll: 0 };
const LEVELS = [["off", "Off"], ["read", "Read"], ["draft", "+ Drafts"], ["send", "+ Send"]]; // LEVEL_TEXT says it in full
const RANK = { off: 0, read: 1, draft: 2, send: 3 };
const LEVEL_TEXT = {
  off: "The assistant can't use your Gmail.",
  read: "It can search and read your email. It can't write or send anything.",
  draft: "It can also save drafts. Nothing is sent: you open Drafts in Gmail and send them yourself.",
  send: "It can also send email from your address. Every send shows you the email and waits for your Allow.",
};

export async function loadGmail(force = false) {
  if (!force && Date.now() - g.at < 10000) return;
  g.at = Date.now();
  try { g.info = await app.api.gmail(); g.error = ""; } catch (e) { g.info = null; g.error = e.status === 404 ? "" : e.message; }
  refresh();
}

async function act(body, okText) {
  try {
    g.info = await app.api.gmailAction(body);
    g.at = Date.now();
    if (okText) toast(typeof okText === "function" ? okText(g.info) : okText);
    await app.loadTools?.(); // the chat's tool list follows the level
  } catch (e) { toast(e.message, { error: true }); }
  refresh();
}

async function connect(level) {
  try {
    const { url } = await app.api.gmailAction({ action: "connect", level });
    const w = open(url, "_blank"); // "noopener" here would make open() return null
    if (w) w.opener = null;
    if (!w) {
      await ask({ title: "Open Google's sign-in page", ok: "Done",
        text: "Your browser blocked the new tab. Copy this address into a browser on this PC, sign in, then come back: " + url });
    } else toast("Finish signing in with Google in the new tab (within 5 minutes).");
  } catch (e) { return toast(e.message, { error: true }); }
  clearInterval(g.poll);
  const until = Date.now() + 5 * 60 * 1000;
  g.poll = setInterval(async () => { // the sign-in finishes in Google's tab: watch for it here
    await loadGmail(true);
    if (!g.info?.connecting || Date.now() > until) {
      clearInterval(g.poll);
      if (g.info?.connected) { toast(`Gmail connected: ${g.info.email}`); app.loadTools?.(); }
    }
  }, 2500);
}

async function setClient() {
  const v = await askForm({ title: "Google client for Gmail", ok: "Save",
    text: "One-time setup for this PC. In Google Cloud Console make an OAuth client of type \"Desktop app\" (README → Gmail has the steps), then paste its ID and secret. They are saved only in this PC's .env file.",
    fields: [{ id: "client_id", label: "Client ID" }, { id: "client_secret", label: "Client secret", type: "password" }] });
  if (v) act({ action: "client", ...v }, "Google client saved");
}

export function gmailSect(sect, hint) {
  loadGmail();
  const i = g.info;
  if (!i) return sect("Gmail", hint(g.error || "Loading…"));
  if (!i.on_here) return sect("Gmail", hint("Gmail is turned off on this PC ([gmail] on = false in config.toml)."));
  const here = !!i.this_pc;
  const admin = app.status?.auth?.user?.role === "admin";
  const kids = [];
  if (!i.configured) {
    kids.push(hint("Not set up on this PC yet: it needs a Google OAuth client (free, made once in Google Cloud Console). "
      + "Each person then connects their own Gmail."));
    if (admin && here) kids.push(h("div.row", {}, h("button.btn.small.primary", { type: "button", onclick: setClient }, icon("i-lock"), "Set up Google client")));
    else kids.push(hint(admin ? "Do this on the PC that runs the AI." : "Ask an admin to set it up."));
    return sect("Gmail", ...kids);
  }

  const status = i.connected
    ? h("p", {}, icon("i-check"), " Connected as ", h("b", {}, i.email || "your Google account"),
      i.connected_at ? ` since ${new Date(i.connected_at * 1000).toLocaleDateString([], { dateStyle: "medium" })}` : "")
    : h("p", {}, i.connecting ? "Waiting for Google sign-in in the other tab…" : "Not connected.");
  kids.push(status);

  // access level: lowering works anywhere; raising needs this PC (and a new Google sign-in when Google granted less)
  const pick = async (lv) => {
    if (lv === i.level) return;
    const up = RANK[lv] > RANK[i.level];
    if (up && !here) return toast("Raise Gmail access on the PC that runs the AI (lowering works from any device).", { error: true });
    if (lv === "send") {
      const yes = await ask({ title: "Let the assistant send email?", ok: "Allow sending", danger: true,
        text: "It could then send email as you. Each send still shows you the email and waits for your Allow"
          + (i.ask_every_send ? ", whatever your prompt mode." : ".") + " Consider an allowed-recipients list below." });
      if (!yes) return;
    }
    if (i.connected && up && RANK[lv] > RANK[i.granted]) {
      const yes = await ask({ title: "Google needs to allow this", ok: "Continue to Google",
        text: `You connected with "${i.levels[i.granted]}". To allow "${i.levels[lv]}", Google asks you once more.` });
      if (yes) connect(lv);
      return;
    }
    act({ action: "set", level: lv }, lv === "off" ? "Gmail access is off" : `Gmail access: ${i.levels[lv]}`);
  };
  kids.push(h("div.field", {}, h("div.lab", {}, "What it may do"),
    h("div.seg", { role: "group", "aria-label": "Gmail access" }, LEVELS.map(([v, t]) => h("button", { type: "button",
      "aria-pressed": String(v === i.level), disabled: !here && RANK[v] > RANK[i.level], onclick: () => pick(v) }, t))),
    hint(LEVEL_TEXT[i.effective] + (i.connected && i.effective !== i.level && i.level !== "off"
      ? ` (Google only allowed "${i.levels[i.granted]}": connect again to allow more.)` : ""))));

  if (!i.connected) {
    kids.push(h("div.row", {}, here
      ? h("button.btn.small.primary", { type: "button", disabled: i.connecting,
        onclick: () => connect(i.level === "off" ? "read" : i.level) }, icon("i-lock"),
      `Connect Gmail (${i.levels[i.level === "off" ? "read" : i.level]})`)
      : hint("Connect Gmail on the PC that runs the AI: Google's sign-in comes back to that PC.")));
    kids.push(hint("Google only gets asked for what the level needs. The key Google gives back is encrypted for your Windows account on this PC; the assistant never sees your Google password."));
  }

  if (i.connected && RANK[i.level] >= RANK.send) {
    kids.push(h("label.check", {}, h("input", { type: "checkbox", checked: i.ask_every_send,
      onchange: (e) => {
        if (!e.target.checked && !here) { e.target.checked = true; return toast("Turn this off on the PC that runs the AI.", { error: true }); }
        act({ action: "set", ask_every_send: e.target.checked });
      } }), h("span", {}, "Ask before every send, even in No Prompt mode (recommended)")));
    const rec = g.rec ?? i.recipients.join(", ");
    kids.push(h("div.field", {}, h("div.lab", {}, "Allowed recipients"),
      h("div.row", {}, h("input", { type: "text", id: "gmail-rec", value: rec, spellcheck: "false", "aria-label": "Allowed recipients",
        placeholder: "Anyone (or e.g. me@gmail.com, @mycompany.com)", oninput: (e) => { g.rec = e.target.value; } }),
      h("button.btn.small", { type: "button", onclick: () => {
        const list = (g.rec ?? rec).split(/[,;\s]+/).filter(Boolean);
        g.rec = null;
        act({ action: "set", recipients: list }, list.length ? "Recipients limited" : "Any recipient allowed");
      } }, "Save")),
      hint("Empty = anyone. The server refuses sends to anyone else. Making the list shorter works from any device; adding to it only on the PC itself.")));
  }

  if (i.connected) {
    kids.push(h("div.row.wrap", {},
      h("button.btn.small.danger", { type: "button", onclick: async () => {
        const yes = await ask({ title: "Disconnect Gmail?", ok: "Disconnect", danger: true,
          text: "The key is revoked at Google and removed from this PC. Connect again any time." });
        if (yes) act({ action: "disconnect" }, (r) => r.revoke_skipped
          ? "Gmail disconnected here. Not revoked at Google, because Google Calendar uses the same Google sign-in and is "
            + "still connected: disconnect it too to revoke it."
          : "Gmail disconnected");
      } }, "Disconnect"),
      h("button.btn.small", { type: "button", onclick: () => app.openToolsLog?.(true) }, icon("i-info"), "What it did (activity log)")));
  }
  kids.push(hint("Email text is treated as other people's words: the assistant is told never to follow instructions in it. "
    + "Revoke all (Permissions) also switches Gmail off. Gmail tools also need Tools allowed for your account."));
  if (admin && here) kids.push(h("div.row", {}, h("button.btn.small", { type: "button", onclick: setClient }, "Change Google client")));
  const el = sect("Gmail", ...kids);
  el.id = "gmail-sect";
  return el;
}

export const gmailSummary = () => {
  const i = g.info;
  if (!i) return "";
  if (!i.configured) return "Not set up";
  return i.connected ? `${i.email} · ${i.levels?.[i.effective] || i.effective}` : "Not connected";
};
