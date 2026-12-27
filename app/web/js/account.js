// Settings → "Account & security" (your password, two-step sign-in, signed-in devices, sign-in links)
// and "People" (admins: add users, roles, who may let the AI run actions). Server side: /api/account,
// /api/users (gateway.py) backed by auth.py. Shown only when the server uses accounts.
import { h, icon, toast, ask, askForm, download } from "./ui.js";

let app, refresh;
let acct = null;   // GET /api/account
let people = null; // GET /api/users (admins)
let enrol = null;  // two-step setup in progress: {secret, qr_svg}
let fresh = null;  // recovery codes or a new sign-in link, shown once

export function initAccount(ctx, rerender) { app = ctx; refresh = rerender; }

const on = () => app.status?.auth?.mode === "accounts" && !app.conn.base && !app.api.demo;
const isAdmin = () => app.status?.auth?.user?.role === "admin";
const when = (t) => (t ? new Date(t * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "never");
const VIA = { this_pc: "this PC (trusted)", session: "password", token: "sign-in link", password: "old shared password" };
const TOOLS = [["none", "No"], ["this_pc", "On the AI PC only"], ["all", "From any device"]];

export async function loadAccount() {
  if (!on()) { acct = people = null; return; }
  try { acct = await app.api.account(); } catch (x) { acct = { error: x.message }; }
  if (isAdmin()) { try { people = (await app.api.users()).users; } catch { people = null; } }
  refresh();
}

async function act(body, done) {
  try {
    const r = await app.api.account(body);
    if (done) done(r);
    await loadAccount();
    return r;
  } catch (x) {
    toast(x.message, { error: true });
    return null;
  }
}

function deviceName(ua = "") {
  const os = /Android/.test(ua) ? "Android" : /iPhone|iPad/.test(ua) ? "iPhone/iPad" : /Windows/.test(ua) ? "Windows"
    : /Mac OS/.test(ua) ? "Mac" : /Linux/.test(ua) ? "Linux" : "";
  const br = /Edg\//.test(ua) ? "Edge" : /Chrome\//.test(ua) ? "Chrome" : /Firefox\//.test(ua) ? "Firefox" : /Safari\//.test(ua) ? "Safari" : "";
  return [br, os].filter(Boolean).join(" on ") || (ua ? ua.slice(0, 40) : "Unknown device");
}

const qrImg = (svg, alt) => h("img.qr", { src: "data:image/svg+xml;base64," + btoa(svg), alt, width: 168, height: 168 });

function codesBox(codes) {
  return h("div.once", { role: "status" },
    h("b", {}, "Your recovery codes"),
    h("p.hint", {}, "Each one signs you in once if you lose your phone. Keep them somewhere safe. They won't be shown again."),
    h("ol.codes", {}, codes.map((c) => h("li", {}, c))),
    h("div.row", {},
      h("button.btn.small", { type: "button", onclick: () => download("yssvirus-recovery-codes.txt", codes.join("\n") + "\n", "text/plain") }, icon("i-download"), "Download"),
      h("button.btn.small", { type: "button", onclick: async () => {
        try { await navigator.clipboard.writeText(codes.join("\n")); toast("Copied"); } catch { toast("Couldn't copy", { error: true }); }
      } }, icon("i-copy"), "Copy"),
      h("button.btn.small.primary", { type: "button", onclick: () => { fresh = null; refresh(); } }, "I saved them")));
}

function mfaField(u) {
  if (enrol) {
    // the drawer redraws on every status poll: keep what was typed
    const code = h("input.code-in", { id: "f-mfa-code", inputmode: "numeric", autocomplete: "one-time-code", maxlength: 7, placeholder: "123456",
      "aria-label": "Code from the app", value: enrol.code || "", oninput: (e) => { enrol.code = e.target.value; } });
    return h("div.field", {}, h("div.lab", {}, "Two-step sign-in"),
      h("div.share", {}, qrImg(enrol.qr_svg, "QR code to add this account to an authenticator app"),
        h("div.share-txt", {},
          h("b", {}, "Scan with an authenticator app"),
          h("p", {}, "Google Authenticator, Microsoft Authenticator, 1Password, Authy… or type this key:"),
          h("code.key", {}, enrol.secret.replace(/(.{4})/g, "$1 ").trim()),
          h("p.hint", {}, "Then type the 6-digit code the app shows:"),
          h("div.row", {}, code,
            h("button.btn.small.primary", { type: "button", onclick: () => act({ action: "mfa_confirm", code: code.value.trim() },
              (r) => { enrol = null; fresh = { codes: r.recovery }; toast("Two-step sign-in is on"); }) }, "Turn on"),
            h("button.btn.small", { type: "button", onclick: () => { enrol = null; refresh(); } }, "Cancel")))));
  }
  if (!u.mfa) {
    return h("div.field", {}, h("div.lab", {}, "Two-step sign-in"),
      h("p.hint", {}, "Off. Turn it on so a stolen password isn't enough: phones and other PCs then also ask for a code from an app on your phone."),
      h("div.row", {}, h("button.btn.small", { type: "button", id: "mfa-on", onclick: () => act({ action: "mfa_begin" }, (r) => { enrol = r; }) }, icon("i-lock"), "Set up")));
  }
  const pw = (title, action, ok, msg) => async () => {
    const v = await askForm({ title, ok, fields: [{ id: "pw", label: "Your password", type: "password", autocomplete: "current-password" }] });
    if (v) act({ action, password: v.pw }, (r) => { if (r.recovery) fresh = { codes: r.recovery }; if (msg) toast(msg); });
  };
  return h("div.field", {}, h("div.lab", {}, "Two-step sign-in"),
    h("p.hint", {}, `On. ${u.recovery_left} recovery code${u.recovery_left === 1 ? "" : "s"} left.`),
    h("div.row", {},
      h("button.btn.small", { type: "button", onclick: pw("New recovery codes", "recovery", "Make new codes") }, "New recovery codes"),
      h("button.btn.small.danger", { type: "button", onclick: pw("Turn off two-step sign-in?", "mfa_off", "Turn off", "Two-step sign-in is off") }, "Turn off")));
}

async function changePassword() {
  const v = await askForm({ title: "Change password", ok: "Change", fields: [
    { id: "old", label: "Current password", type: "password", autocomplete: "current-password" },
    { id: "new", label: "New password (at least 8 characters)", type: "password", autocomplete: "new-password" },
    { id: "again", label: "New password again", type: "password", autocomplete: "new-password" }] });
  if (!v) return;
  if (v.new !== v.again) return toast("The new passwords don't match", { error: true });
  act({ action: "password", old: v.old, new: v.new }, () => toast("Password changed. Other devices are signed out."));
}

export function accountSect(sect, hint) {
  if (!on() || !app.status?.auth?.ok) return null;
  if (!acct) return sect("Account & security", hint("Loading…"));
  if (acct.error) return sect("Account & security", hint(acct.error));
  const u = acct.user;
  if (!u) return sect("Account & security", hint("Signed in with the old shared password, which has no account. Sign in with a username to manage one."));
  const kids = [h("dl.kv", {},
    h("dt", {}, "Signed in as"), h("dd", {}, h("b", {}, u.name), u.role === "admin" ? h("span.tag", {}, "admin") : null),
    h("dt", {}, "Using"), h("dd", {}, VIA[acct.via] || acct.via),
    h("dt", {}, "Last sign-in"), h("dd", {}, when(u.last_login)))];
  if (fresh?.codes) kids.push(codesBox(fresh.codes));
  kids.push(h("div.row", {}, h("button.btn.small", { type: "button", onclick: changePassword }, icon("i-lock"), "Change password")));
  kids.push(mfaField(u));

  const sessions = acct.sessions || [];
  kids.push(h("div.field", {}, h("div.lab", {}, "Signed-in browsers"),
    sessions.length ? h("ul.plain-list", {}, sessions.map((s) => h("li", {},
      h("span", {}, h("b", {}, deviceName(s.device)), h("small", {}, ` ${s.ip || ""} · since ${when(s.created)}`)),
      h("button.btn.small", { type: "button", onclick: () => act({ action: "session_revoke", id: s.id }, () => toast("Signed out")) }, "Sign out"))))
      : h("p.hint", {}, acct.via === "this_pc" ? "None. This PC doesn't need one: it's trusted." : "None.")));

  const tokens = acct.tokens || [];
  kids.push(h("div.field", {}, h("div.lab", {}, "Sign-in links"),
    tokens.length ? h("ul.plain-list", {}, tokens.map((t) => h("li", {},
      h("span", {}, h("b", {}, t.label), h("small", {}, ` made ${when(t.created)} · used ${when(t.last_used)}`)),
      h("button.btn.small", { type: "button", onclick: async () => {
        if (await ask({ title: `Remove “${t.label}”?`, text: "Devices and PCs that use this link are signed out.", ok: "Remove", danger: true })) {
          act({ action: "token_revoke", id: t.id }, () => toast("Link removed"));
        }
      } }, "Remove"))))
      : h("p.hint", {}, "None. Make one under Server (with sharing on) to sign in a phone or another PC.")));

  if (acct.legacy_password) {
    kids.push(h("div.notice", {}, h("p", {}, "The old shared password (AI_TOKEN) still signs devices in as the owner. Once your phones and PCs use sign-in links, remove it."),
      h("button.btn.small.danger", { type: "button", onclick: async () => {
        if (await ask({ title: "Remove the old shared password?", text: "Devices still using it must sign in again with an account or a sign-in link.", ok: "Remove", danger: true })) {
          act({ action: "legacy_off" }, () => toast("Old password removed"));
        }
      } }, "Remove")));
  }
  return sect("Account & security", ...kids);
}

// ---------------------------------------------------------------- people (admins)

async function userAct(body, msg) {
  try {
    await app.api.users(body);
    if (msg) toast(msg);
    await loadAccount();
  } catch (x) { toast(x.message, { error: true }); }
}

async function addUser() {
  const v = await askForm({ title: "Add a person", ok: "Add", fields: [
    { id: "name", label: "Username" },
    { id: "pw", label: "Password (at least 8 characters, they can change it)", type: "password", autocomplete: "new-password" }] });
  if (v) userAct({ action: "add", username: v.name.trim(), password: v.pw }, `Added ${v.name.trim()}`);
}

export function peopleSect(sect, hint) {
  if (!on() || !isAdmin() || !people) return null;
  const me = acct?.user?.name;
  const rows = people.map((u) => {
    const role = h("select", { "aria-label": `${u.name}'s role`, onchange: (e) => userAct({ action: "update", username: u.name, role: e.target.value }) },
      h("option", { value: "user", selected: u.role === "user" }, "User"), h("option", { value: "admin", selected: u.role === "admin" }, "Admin"));
    const tools = h("select", { "aria-label": `Can ${u.name} let the AI run actions?`, onchange: (e) => userAct({ action: "update", username: u.name, tools: e.target.value }) },
      TOOLS.map(([v, t]) => h("option", { value: v, selected: u.tools === v }, t)));
    return h("li.person", { dataset: { disabled: String(u.disabled) } },
      h("div.p-head", {}, h("b", {}, u.name), u.owner ? h("span.tag", {}, "owner") : null,
        u.mfa ? h("span.tag.muted", {}, "two-step") : null, u.disabled ? h("span.tag.muted", {}, "disabled") : null,
        h("small", {}, `last sign-in ${when(u.last_login)}`)),
      h("div.p-ctl", {}, h("label", {}, "Role", role), h("label", {}, "Run actions", tools)),
      h("div.row", {},
        h("button.btn.small", { type: "button", onclick: async () => {
          const v = await askForm({ title: `New password for ${u.name}`, ok: "Set", fields: [{ id: "pw", label: "New password", type: "password", autocomplete: "new-password" }] });
          if (v) userAct({ action: "update", username: u.name, password: v.pw }, "Password set. They're signed out everywhere.");
        } }, "Set password"),
        u.mfa ? h("button.btn.small", { type: "button", onclick: async () => {
          if (await ask({ title: `Turn off two-step for ${u.name}?`, text: "For when they lost their phone and recovery codes. They can turn it on again.", ok: "Turn off" })) {
            userAct({ action: "update", username: u.name, mfa_off: true }, "Two-step sign-in turned off");
          }
        } }, "Reset two-step") : null,
        u.name === me ? null : h("button.btn.small" + (u.disabled ? "" : ".danger"), { type: "button", onclick: () =>
          userAct({ action: "update", username: u.name, disabled: !u.disabled }, u.disabled ? `${u.name} can sign in again` : `${u.name} is signed out and can't sign in`) },
        u.disabled ? "Enable" : "Disable")));
  });
  return sect("People",
    h("ul.people", {}, rows),
    h("div.row", {}, h("button.btn.small.primary", { type: "button", id: "add-person", onclick: addUser }, icon("i-plus"), "Add a person")),
    hint("Each person has their own chats. Admins can change the server and manage people. “Run actions” is who may let the AI run commands and change files (always with an Allow button first). People are disabled, never deleted, so their chats stay."));
}

// ---------------------------------------------------------------- sign-in link (Server section)

export function linkMaker() {
  if (fresh?.link) {
    return h("div.once", {},
      h("div.share", {}, qrImg(fresh.link.qr_svg, "QR code: opens the assistant on a phone and signs it in"),
        h("div.share-txt", {},
          h("b", {}, `“${fresh.link.label}” is ready`),
          h("p", {}, "Scan it with the phone's camera, or copy the link into the installer on another PC. It signs in as you."),
          h("p.hint", {}, "Shown once. Anyone with it can use your account: don't share screenshots. Remove it any time under Account & security."),
          h("div.row", {},
            h("button.btn.small", { type: "button", onclick: async () => {
              try { await navigator.clipboard.writeText(fresh.link.link); toast("Link copied"); } catch { toast("Couldn't copy", { error: true }); }
            } }, icon("i-copy"), "Copy link"),
            h("button.btn.small.primary", { type: "button", onclick: () => { fresh = null; refresh(); } }, "Done")))));
  }
  return h("div.row", {}, h("button.btn.small.primary", { type: "button", id: "make-link", onclick: async () => {
    const label = await ask({ title: "Sign in a phone or another PC", text: "Give the device a name, so you can remove its access later.", input: "My phone", ok: "Make QR code" });
    if (!label) return;
    try {
      const r = await app.api.serverAction({ action: "link", label });
      fresh = { link: { ...r, label } };
      await loadAccount();
    } catch (x) { toast(x.message, { error: true }); }
  } }, icon("i-share"), "Sign in a phone or PC…"));
}
