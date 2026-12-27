// Permissions: how often the assistant asks before an action (the 4 prompt modes), what was allowed
// forever or in one chat, and one button that takes every saved permission back. The PC that runs the
// tools keeps all of this and checks it on every run; this panel only shows and changes it.
// Taking permissions away works from any device; loosening them only on the PC itself.
import { h, icon, ask, toast, $ } from "./ui.js";
import { describe } from "./tools.js";

let app;
export function initPerms(ctx) { app = ctx; }

export const MODES = [
  { id: "none", name: "No Prompt", risk: "Highest Security Risk",
    text: "Every action runs without asking, high-risk ones included." },
  { id: "minimal", name: "Minimal Prompt", risk: "High Security Risk",
    text: "Only high-risk actions ask (deleting folders, risky commands…). Other changes run on their own." },
  { id: "standard", name: "Standard Prompt", risk: "Medium Security Risk",
    text: "Anything that changes something asks first. Looking at files runs on its own. (Default)" },
  { id: "strict", name: "Strict Prompt", risk: "Lowest Security Risk",
    text: "Every action asks, even just looking. Saved permissions are not used." },
];
export const modeOf = (id) => MODES.find((m) => m.id === id) || MODES[2];
export const risky = (id) => id === "none" || id === "minimal";

/** Which PC's permissions the panel shows: the one this chat's actions run on. */
function where() {
  const info = app.toolsInfo || {};
  const onAi = app.chat?.settings?.toolsOn === "ai_pc" && info.ai_pc?.allowed;
  const t = onAi ? info.ai_pc : info;
  return { target: onAi ? "ai_pc" : "here", t, host: t?.host || info.ai_pc?.name || info.host || "this PC",
    local: !onAi && !!info.can_change_access };
}

/** The current prompt mode of the PC this chat uses (for the shield's warning dot). */
export const currentMode = () => where().t?.access?.prompt_mode || "standard";

function ruleText(r) {
  if (r.args == null) return { title: `${describe({ name: r.tool, arguments: "{}" }).title.replace(/:.*$/, "")}`, detail: "Every action of this tool" };
  const d = describe({ name: r.tool, arguments: r.args });
  return { title: d.title, detail: d.detail };
}

const day = (t) => (t ? new Date(t * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "");

let dlg = null;

/** Open the permissions panel. */
export function openPerms() {
  if (!dlg) {
    dlg = h("dialog.dialog.perms", { id: "perms", "aria-label": "Permissions" });
    dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); }); // click outside closes
    document.body.append(dlg);
  }
  draw();
  if (!dlg.open) dlg.showModal();
}

async function change(body, okText) {
  const w = where();
  try {
    await app.api.toolsAccess({ ...body, target: w.target });
    await app.loadTools?.();
    if (okText) toast(okText);
  } catch (e) {
    toast(e.message || "Couldn't change it", { error: true });
  }
  if (dlg?.open) draw();
}

async function pickMode(id) {
  const w = where();
  const cur = w.t?.access?.prompt_mode || "standard";
  if (id === cur) return;
  const order = MODES.map((m) => m.id);
  const looser = order.indexOf(id) < order.indexOf(cur);
  if (looser && !w.local) return toast(`Asking less can only be chosen on ${w.host} itself. Asking more works from here.`, { error: true });
  let confirm;
  if (id === "none") {
    const typed = await ask({ title: "Switch to No Prompt?", danger: true, ok: "Switch",
      text: `Every action on ${w.host} will run without asking, including deleting folders and risky commands. Type "no prompt" to confirm.`,
      input: "", placeholder: "no prompt" });
    if ((typed || "").toLowerCase() !== "no prompt") return draw();
    confirm = "no prompt";
  } else if (id === "minimal") {
    if (!await ask({ title: "Switch to Minimal Prompt?", danger: true, ok: "Switch",
      text: "Changes (writing, deleting files, running commands) will run without asking. Only high-risk actions still ask." })) return draw();
  }
  change({ prompt_mode: id, ...(confirm ? { confirm } : {}) }, `${modeOf(id).name} is on`);
}

async function revokeAll() {
  const a = where().t?.access || {};
  const n = (a.always?.length || 0) + (a.chat_rules?.length || 0);
  const reset = risky(a.prompt_mode);
  const parts = [n ? `remove ${n} saved permission${n === 1 ? "" : "s"}` : "", reset ? "switch back to Standard Prompt" : ""].filter(Boolean);
  if (!parts.length) return toast("Nothing to revoke: no saved permissions.");
  if (!await ask({ title: "Revoke all permissions?", danger: true, ok: "Revoke all",
    text: `This will ${parts.join(" and ")}. Every change will ask again.` })) return;
  change({ revoke_all: true }, "All permissions revoked");
}

function ruleRow(r, chatRule) {
  const t = ruleText(r);
  return h("li.perm-rule", {},
    h("div.perm-rule-text", {},
      h("b", {}, t.title),
      h("span.perm-rule-detail", {}, t.detail.length > 200 ? t.detail.slice(0, 200) + "…" : t.detail),
      h("span.perm-rule-date", {}, (chatRule ? "" : r.args == null ? "Whole tool · " : "Exact action · ") + "added " + day(r.added))),
    h("button.btn.small", { type: "button", "aria-label": `Remove permission: ${t.title}`,
      onclick: () => change({ remove_rule: { tool: r.tool, args: r.args, chat: r.chat || null } }, "Permission removed") }, "Remove"));
}

function draw() {
  const w = where();
  const a = w.t?.access;
  const kids = [h("div.perm-head", {},
    h("h2", {}, icon("i-lock"), " Permissions"),
    h("button.icon-btn", { type: "button", "aria-label": "Close", onclick: () => dlg.close() }, icon("i-x")))];
  if (!a) {
    kids.push(h("p.hint", {}, w.t?.reason || "Tools aren't available here, so there's nothing to manage."));
    return dlg.replaceChildren(...kids);
  }
  const cur = a.prompt_mode || "standard";
  const always = a.always || [];
  const chats = a.chat_rules || [];
  kids.push(h("p.hint", {}, `For actions on ${w.host}.` + (w.local ? "" : " From this device you can only take permissions away.")));

  kids.push(h("h3", {}, "When to ask"),
    h("div.perm-modes", { role: "radiogroup", "aria-label": "Prompt mode" }, MODES.map((m) =>
      h("button.perm-mode", { type: "button", role: "radio", "aria-checked": String(m.id === cur), dataset: { mode: m.id },
        onclick: () => pickMode(m.id) },
      h("span.perm-mode-name", {}, m.name, h("span.perm-risk", { dataset: { mode: m.id } }, m.risk)),
      h("span.perm-mode-text", {}, m.text)))));

  kids.push(h("h3", {}, `Allowed forever (${always.length})`),
    always.length ? h("ul.perm-rules", {}, always.map((r) => ruleRow(r, false)))
      : h("p.hint", {}, "Nothing yet. Use “Allow forever” on an action to add one."));

  const byChat = new Map();
  for (const r of chats) {
    if (!byChat.has(r.chat)) byChat.set(r.chat, []);
    byChat.get(r.chat).push(r);
  }
  kids.push(h("h3", {}, `Allowed in chats (${chats.length})`));
  if (!chats.length) kids.push(h("p.hint", {}, "Nothing yet. “Allow for this chat” adds one; they go away after 30 days or when the chat is deleted."));
  for (const [cid, rules] of byChat) {
    kids.push(h("div.perm-chat", {},
      h("span", {}, rules[0].title || "Untitled chat"),
      h("button.btn.small", { type: "button", onclick: () => change({ remove_chat: cid }, "Removed") }, "Remove all for this chat")),
    h("ul.perm-rules", {}, rules.map((r) => ruleRow(r, true))));
  }

  kids.push(h("div.perm-revoke", {},
    h("button.btn.danger.perm-revoke-btn", { type: "button", onclick: revokeAll }, icon("i-x"), "Revoke all permissions"),
    h("p.hint", {}, "Removes everything above" + (risky(cur) ? " and switches back to Standard Prompt" : "") + ". Works from any device.")));
  dlg.replaceChildren(...kids);
  $(".perm-mode[aria-checked=true]", dlg)?.focus();
}
