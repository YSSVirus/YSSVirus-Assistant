// Settings → Tools: built-in tools on/off, "never ask" per tool (a saved permission, the same as in the
// Permissions panel), what the AI is told each tool does, and hand-made tools (command, web address,
// sandbox script, saved instruction) with a test run. Server: /api/tools/custom (admin; adding or widening
// only on the PC itself; switching off, deleting and "ask again" from any device).
import { h, icon, toast, ask, download, uid } from "../ui.js";
import { openEditor } from "../editor.js";
import { modeOf } from "../perms.js";

let ctx; // {app, sect, hint, refresh}
const st = { page: null, loading: false, at: 0, error: "", showTrash: false, open: {} };

export function initToolsMgr(c) { ctx = c; }

export async function loadToolsPage(force = false) {
  if (st.loading || (!force && Date.now() - st.at < 15000)) return;
  if (ctx.app.status?.auth?.user && ctx.app.status.auth.user.role !== "admin") return; // admins only
  if (typeof ctx.app.api.toolsCustom !== "function") { st.error = "Managing tools isn't available here."; return; } // the /?demo preview
  st.loading = true;
  try { st.page = await ctx.app.api.toolsCustom(); st.error = ""; } catch (x) { st.error = x.message; }
  st.loading = false;
  st.at = Date.now();
  ctx.refresh();
}

async function act(body, okText) {
  try {
    const r = await ctx.app.api.toolsCustomAction(body);
    st.page = r;
    st.at = Date.now();
    if (okText) toast(okText);
    await ctx.app.loadTools?.(); // chats use the new tool list straight away
    ctx.refresh();
    return r;
  } catch (x) {
    toast(x.message, { error: true });
    ctx.refresh();
    return null;
  }
}

const KIND = {
  command: ["Run a command", "i-tool", "A PowerShell or bash script on this PC. Always asks before it runs."],
  web: ["Call a web address", "i-share", "GET or POST to a public address (or one home-network address you allow)."],
  sandbox: ["Run in the sandbox", "i-chip", "A script in a throwaway container that can't see this PC."],
  instruction: ["Saved instruction", "i-info", "No action: gives the AI a stored text when it asks for it."],
};
const pretty = (n) => n.replace(/^my_/, "").replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());

function toggle(on, label, onChange, disabled = false) {
  return h("button.sw", { type: "button", role: "switch", "aria-checked": String(!!on), "aria-label": label, title: label, disabled,
    onclick: () => onChange(!on) }, h("span"));
}

// ---------------------------------------------------------------- built-in tools

async function editBuiltin(t) {
  await openEditor({
    title: `What the AI is told: ${pretty(t.name)}`,
    intro: "The description the model reads to decide when to use this tool. Empty = the built-in text.",
    fields: [{ id: "description", label: "Description", type: "textarea", rows: 8, value: t.description || t.default_description }],
    onSave: async (f) => {
      const d = f.description.trim() === t.default_description.trim() ? "" : f.description;
      return !!(await act({ action: "builtin", name: t.name, description: d }, "Saved"));
    },
  });
}

function neverAsk(t, can, mode) {
  if (!t.risky) return h("span.sg-pill.muted", { title: "Only looks: never needs your OK" }, "no OK needed");
  if (mode === "strict") return h("span.sg-pill.muted", { title: "Strict asks before every action" }, "asks (Strict)");
  const on = t.always;
  return h("button.sg-pill" + (on ? ".warn" : ""), { type: "button", disabled: !on && !can,
    title: on ? "Runs without asking (except high-risk actions). Click to ask again." : "Click to stop asking for this tool (high-risk actions still ask)",
    onclick: async () => {
      if (!on && !(await ask({ title: `Never ask before ${pretty(t.name)}?`, ok: "Never ask", danger: true,
        text: "It then runs without waiting for your OK, except actions rated high risk, which always ask. You can take this back here or in Permissions." }))) return;
      act({ action: "always", name: t.name, on: !on }, on ? "It asks again" : "It won't ask for this tool");
    } }, on ? "never asks" : "asks first");
}

function builtinRows(p) {
  const can = p.can_edit;
  const groups = {};
  for (const t of p.builtins) (groups[t.group] ||= []).push(t);
  return Object.entries(groups).map(([g, list]) => h("div.sg-tgroup", {}, h("h4", {}, g),
    h("ul.sg-tools", {}, list.map((t) => {
      const open = st.open[t.name];
      return h("li", { class: t.enabled ? "" : "off" },
        h("div.sg-trow", {},
          toggle(t.enabled, `${pretty(t.name)} ${t.enabled ? "on" : "off"}`, (v) => act({ action: "builtin", name: t.name, enabled: v }, v ? "Tool on" : "Tool off"), !t.enabled && !can),
          h("button.sg-tname", { type: "button", "aria-expanded": String(!!open), onclick: () => { st.open[t.name] = !open; ctx.refresh(); } },
            h("b", {}, pretty(t.name)), h("code", {}, t.name), t.description ? h("span.tag.muted", {}, "edited") : null),
          t.unavailable ? h("span.sg-pill.muted", { title: t.unavailable }, t.unavailable) : neverAsk(t, can, p.prompt_mode)),
        open ? h("div.sg-tdetail", {},
          h("p", {}, t.description || t.default_description),
          Object.keys(t.params?.properties || {}).length ? h("p.hint", {}, "Inputs: ", Object.keys(t.params.properties).join(", ")) : null,
          can ? h("div.row", {}, h("button.chip-btn", { type: "button", onclick: () => editBuiltin(t) }, icon("i-edit"), "Edit description")) : null) : null);
    }))));
}

/** Tools on call: listed by name for the AI, described in full only when it asks (oncall.js). */
function onCallRows(p) {
  if (!p.on_call?.length) return [];
  const open = st.open["(on call)"], full = p.on_call.filter((t) => t.described).length;
  return [h("div.sg-tgroup", {},
    h("button.sg-more", { type: "button", "aria-expanded": String(!!open), onclick: () => { st.open["(on call)"] = !open; ctx.refresh(); } },
      `On call (${p.on_call.length - full}${full ? `, ${full} always described` : ""})`),
    ctx.hint("The AI has all of these, but sees only one line about each until it needs one. That leaves more room in its memory. "
      + "Switch one on here if the AI forgets that it has it."),
    open ? h("ul.sg-tools", {}, p.on_call.map((t) => h("li", {}, h("div.sg-trow", {},
      toggle(t.described, `Always describe ${pretty(t.name)}`, (v) => act({ action: "described", name: t.name, on: v }, v ? "Always described" : "On call"), !p.can_edit),
      h("span.sg-tname", {}, h("b", {}, pretty(t.name)), h("code", {}, t.name)),
      h("span.sg-pill.muted", {}, t.described ? "always described" : "on call"))))) : null)];
}

// ---------------------------------------------------------------- hand-made tools

function inputsEditor(inputs) {
  const list = h("div.ed-inputs");
  const row = (i = {}) => {
    const r = h("div.ed-input", {},
      h("input", { type: "text", placeholder: "name", value: i.name || "", "aria-label": "Input name", class: "in-name", spellcheck: "false" }),
      h("select", { "aria-label": "Type", class: "in-type" }, ["string", "integer", "number", "boolean"].map((t) => h("option", { value: t, selected: t === (i.type || "string") }, t))),
      h("input", { type: "text", placeholder: "what it is (for the AI)", value: i.description || "", "aria-label": "Input description", class: "in-desc" }),
      h("label.ed-req", {}, h("input", { type: "checkbox", class: "in-req", checked: i.required !== false }), "needed"),
      h("button.icon-btn", { type: "button", "aria-label": "Remove input", onclick: () => r.remove() }, icon("i-x")));
    list.append(r);
  };
  for (const i of inputs || []) row(i);
  return h("div.ed-field", {}, h("label", {}, "Inputs the AI fills in"), list,
    h("button.btn.small", { type: "button", onclick: () => { if (list.children.length < 12) row(); } }, icon("i-plus"), "Add input"),
    h("small", {}, "Use {name} in the script, address or code where an input's value goes."));
}

const readInputs = (form) => [...form.querySelectorAll(".ed-input")].map((r) => ({
  name: r.querySelector(".in-name").value.trim(), type: r.querySelector(".in-type").value,
  description: r.querySelector(".in-desc").value.trim(), required: r.querySelector(".in-req").checked,
})).filter((i) => i.name);

function kindFields(kind, t, shell) {
  if (kind === "command") return [
    { id: "shell", label: "Shell", type: "select", value: t.shell || shell, options: [["powershell", "PowerShell"], ["bash", "bash"]] },
    { id: "script", label: "Script", type: "code", rows: 8, required: true, value: t.script || "",
      hint: "Input values reach the script as environment variables, never pasted into it, so they can't change what it does." },
    { id: "timeout_seconds", label: "Time limit (seconds)", type: "number", min: 1, max: 600, value: t.timeout_seconds ?? 120 },
  ];
  if (kind === "web") return [
    { id: "method", label: "Method", type: "select", value: t.method || "GET", options: [["GET", "GET (read)"], ["POST", "POST (send)"]] },
    { id: "url", label: "Address", required: true, value: t.url || "", placeholder: "https://api.example.com/v1/items?q={query}", hint: "{inputs} only in the path or after the ?." },
    { id: "headers", label: "Headers", type: "code", rows: 3, value: Object.entries(t.headers || {}).map(([k, v]) => `${k}: ${v}`).join("\n"), placeholder: "Accept: application/json", hint: "One per line, Name: value." },
    { id: "body", label: "Body (POST, JSON)", type: "code", rows: 4, value: t.body && Object.keys(t.body).length ? JSON.stringify(t.body, null, 2) : "", placeholder: "{\"text\": \"{text}\"}" },
    { id: "home_network", label: "It's an address on my home network", type: "check", value: !!t.home_network,
      hint: "Off: public addresses only. On: only that exact address, and every call asks first. Never this PC." },
  ];
  if (kind === "sandbox") return [
    { id: "lang", label: "Runs as", type: "select", value: `${t.os || "linux"}/${t.language || "python"}`,
      options: [["linux/python", "Python (Linux container)"], ["linux/bash", "bash (Linux container)"], ["linux/sh", "sh (Linux container)"], ["windows/powershell", "PowerShell (Windows Sandbox)"]] },
    { id: "code", label: "Code", type: "code", rows: 8, required: true, value: t.code || "" },
    { id: "network", label: "Give it internet access (then every run asks first)", type: "check", value: !!t.network },
    { id: "timeout_seconds", label: "Time limit (seconds)", type: "number", min: 1, max: 600, value: t.timeout_seconds ?? 120 },
  ];
  return [{ id: "text", label: "The instruction", type: "textarea", rows: 8, required: true, value: t.text || "",
    hint: "Returned to the AI as is when it uses this tool, e.g. a checklist or house style." }];
}

function toolFromForm(kind, f, form, base) {
  const t = { name: f.name.trim(), label: f.label.trim(), description: f.description.trim(), kind, inputs: readInputs(form), enabled: base.enabled !== false };
  if (kind === "command") Object.assign(t, { shell: f.shell, script: f.script, timeout_seconds: f.timeout_seconds === "" ? undefined : f.timeout_seconds });
  else if (kind === "web") {
    const headers = {};
    for (const line of f.headers.split(/\r?\n/)) {
      if (!line.trim()) continue;
      const i = line.indexOf(":");
      if (i < 1) throw new Error(`Header line "${line.trim()}" needs Name: value`);
      headers[line.slice(0, i).trim()] = line.slice(i + 1).trim();
    }
    let body;
    if (f.method === "POST" && f.body.trim()) {
      try { body = JSON.parse(f.body); } catch { throw new Error("The body isn't valid JSON"); }
    }
    Object.assign(t, { method: f.method, url: f.url.trim(), headers, body, home_network: f.home_network });
  } else if (kind === "sandbox") {
    const [os, language] = f.lang.split("/");
    Object.assign(t, { os, language, code: f.code, network: f.network, timeout_seconds: f.timeout_seconds === "" ? undefined : f.timeout_seconds });
  } else t.text = f.text;
  return t;
}

async function editTool(t = null, kind = t?.kind, copy = false) {
  const p = st.page;
  const base = t || {};
  await openEditor({
    title: t && !copy ? `Edit ${base.label || base.name}` : `New tool: ${KIND[kind][0]}`,
    intro: KIND[kind][2],
    fields: [
      { id: "label", label: "Name shown in chats", value: base.label || "", placeholder: "e.g. Check the printer" },
      { id: "name", label: "Tool name (for the AI)", required: true, value: base.name || "my_", hint: "Starts with my_, then lower-case letters, digits and _." },
      { id: "description", label: "When should the AI use it?", type: "textarea", rows: 3, required: true, value: base.description || "",
        placeholder: "e.g. Shows the printer's ink levels. Use when the person asks about the printer." },
      ...kindFields(kind, base, p.shell),
    ],
    extra: inputsEditor(base.inputs),
    onSave: async (f, form) => {
      const tool = toolFromForm(kind, f, form, base);
      const r = await ctx.app.api.toolsCustomAction({ action: "save", tool, old_name: t && !copy ? t.name : undefined }); // throws: shown in the editor
      st.page = r;
      st.at = Date.now();
      await ctx.app.loadTools?.();
      ctx.refresh();
      toast(t && !copy ? "Tool saved" : "Tool added: the AI can use it in new messages");
      return true;
    },
  });
}

async function newTool() {
  const pick = await openEditor({
    title: "Make a tool", wide: false, ok: "Next",
    fields: [{ id: "kind", label: "What should it do?", type: "select", value: "command", options: Object.entries(KIND).map(([k, v]) => [k, `${v[0]}: ${v[2]}`]) }],
  });
  if (pick) editTool(null, pick.kind);
}

async function testTool(t) {
  const { app } = ctx;
  const fields = t.inputs.map((i) => (i.type === "boolean"
    ? { id: i.name, label: i.description || i.name, type: "check" }
    : { id: i.name, label: `${i.name}${i.description ? `: ${i.description}` : ""}`, type: i.type === "string" ? "text" : "number", required: i.required }));
  const vals = fields.length ? await openEditor({ title: `Test ${t.label}`, intro: "Values for this test run.", fields, ok: "Run", wide: false }) : {};
  if (!vals) return;
  const args = {};
  for (const i of t.inputs) if (vals[i.name] !== "" && vals[i.name] !== undefined) args[i.name] = vals[i.name];
  let risk;
  try { risk = await app.api.checkTool({ name: t.name, args, target: "here" }); } catch (x) { return toast(x.message, { error: true }); }
  if (risk.ask && !(await ask({ title: `Run ${t.label} now?`, ok: "Run", danger: risk.risk === "high",
    text: [`Risk: ${risk.risk}.`, ...(risk.reasons || [])].join(" ") }))) return;
  toast(`Running ${t.label}…`);
  let r;
  try { r = await app.api.runTool({ name: t.name, args, approved: true, high: risk.risk === "high", run_id: uid("run"), target: "here", chat_title: "Test run (Settings)" }); }
  catch (x) { r = { ok: false, output: `Error: ${x.message}` }; }
  await openEditor({ title: `${t.label}: ${r.ok ? "done" : "failed"}`, ok: "Close", wide: true,
    fields: [{ id: "out", label: r.exit_code ? `Output (exit code ${r.exit_code})` : "Output", type: "code", rows: 14, value: String(r.output ?? "") }] });
}

async function importTools() {
  const inp = h("input", { type: "file", accept: "application/json,.json" });
  inp.onchange = async () => {
    const f = inp.files?.[0];
    if (!f) return;
    let payload;
    try { payload = JSON.parse(await f.text()); } catch { return toast("That file isn't JSON", { error: true }); }
    const r = await act({ action: "import", payload });
    if (!r) return;
    const im = r.imported || {};
    toast(`Added ${im.added?.length || 0}` + (im.skipped?.length ? `, skipped ${im.skipped.length} (name taken)` : "")
      + (im.invalid?.length ? `, ${im.invalid.length} not valid` : ""), { ms: 8000, error: !!im.invalid?.length });
  };
  inp.click();
}

async function exportTools() {
  try { download(`yssvirus-tools-${new Date().toISOString().slice(0, 10)}.json`, await ctx.app.api.toolsCustomExport()); }
  catch (x) { toast(x.message, { error: true }); }
}

function myRows(p) {
  const can = p.can_edit;
  if (!p.custom.length) return [ctx.hint("None yet. A tool can run a script, call a web address, run code in the sandbox, or hand the AI a saved instruction.")];
  return [h("ul.sg-tools", {}, p.custom.map((t) => h("li", { class: t.enabled ? "" : "off" },
    h("div.sg-trow", {},
      toggle(t.enabled, `${t.label} ${t.enabled ? "on" : "off"}`, (v) => act({ action: "enable", name: t.name, enabled: v }, v ? "Tool on" : "Tool off"), !t.enabled && !can),
      h("button.sg-tname", { type: "button", "aria-expanded": String(!!st.open[t.name]), onclick: () => { st.open[t.name] = !st.open[t.name]; ctx.refresh(); } },
        h("b", {}, t.label), h("code", {}, t.name), h("span.tag.muted", {}, KIND[t.kind]?.[0] || t.kind)),
      t.unavailable ? h("span.sg-pill.muted", { title: t.unavailable }, t.unavailable) : neverAsk(t, can, p.prompt_mode)),
    st.open[t.name] ? h("div.sg-tdetail", {}, h("p", {}, t.description),
      t.inputs.length ? h("p.hint", {}, "Inputs: ", t.inputs.map((i) => `${i.name} (${i.type}${i.required ? "" : ", optional"})`).join(", ")) : null,
      h("div.row.wrap", {},
        can ? h("button.chip-btn", { type: "button", onclick: () => editTool(t) }, icon("i-edit"), "Edit") : null,
        can ? h("button.chip-btn", { type: "button", onclick: () => editTool({ ...t, name: `${t.name}_2`.slice(0, 43), label: `${t.label} (copy)` }, t.kind, true) }, icon("i-copy"), "Duplicate") : null,
        t.enabled && !t.unavailable ? h("button.chip-btn", { type: "button", onclick: () => testTool(t) }, icon("i-bolt"), "Test run") : null,
        h("button.chip-btn", { type: "button", onclick: async () => {
          if (await ask({ title: `Delete ${t.label}?`, text: "It moves to Recently deleted, where you can restore it.", ok: "Delete", danger: true })) act({ action: "delete", name: t.name }, "Deleted");
        } }, icon("i-trash"), "Delete"))) : null)))];
}

// ---------------------------------------------------------------- the sections

export function builtinSect() {
  const { sect, hint, app } = ctx;
  if (app.status?.auth?.user && app.status.auth.user.role !== "admin") return null;
  loadToolsPage();
  const p = st.page;
  if (!p) return sect("Built-in tools", hint(st.error || "Loading…"));
  const m = modeOf(p.prompt_mode);
  return sect("Built-in tools",
    h("div.notice.sg-mode", {}, icon("i-lock"), h("p", {}, h("b", {}, m.name), ` (${m.risk}): ${m.text}`),
      h("button.btn.small", { type: "button", onclick: () => app.openPerms?.() }, "Permissions")),
    ...builtinRows(p),
    ...onCallRows(p),
    p.can_edit ? null : hint("Turning tools on and editing descriptions works on this PC itself. Switching off works from any device."));
}

export function mySect() {
  const { sect, hint, app } = ctx;
  if (app.status?.auth?.user && app.status.auth.user.role !== "admin") return null;
  const p = st.page;
  if (!p) return null;
  const kids = [...myRows(p)];
  if (p.can_edit) {
    kids.push(h("div.row.wrap", {},
      h("button.btn.small.primary", { type: "button", onclick: newTool }, icon("i-plus"), "Make a tool"),
      h("button.btn.small", { type: "button", onclick: importTools }, icon("i-download"), "Import"),
      p.custom.length ? h("button.btn.small", { type: "button", onclick: exportTools }, icon("i-share"), "Export") : null));
  }
  if (p.trash.length) {
    kids.push(h("button.sg-more", { type: "button", "aria-expanded": String(st.showTrash), onclick: () => { st.showTrash = !st.showTrash; ctx.refresh(); } },
      `Recently deleted (${p.trash.length})`));
    if (st.showTrash) {
      kids.push(h("ul.plain-list", {}, [...p.trash].reverse().map((t) => h("li", {},
        h("span", {}, h("b", {}, t.label || t.name), " ", h("small", {}, `${t.name} · ${new Date(t.deleted * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" })}`)),
        p.can_edit ? h("button.btn.small", { type: "button", onclick: () => act({ action: "restore", name: t.name }, "Restored") }, "Restore") : null))));
    }
  }
  kids.push(hint("Saved in data/custom_tools.json on this PC. Commands always ask before they run, whatever the prompt mode."));
  return sect("My tools", ...kids);
}

export function toolsSummary() {
  const p = st.page;
  const info = ctx.app.toolsInfo;
  if (!p) return info ? (info.allowed ? "allowed" : info.reason || "") : "";
  const on = p.builtins.filter((t) => t.enabled && !t.unavailable).length + p.custom.filter((t) => t.enabled).length;
  return `${on} tools on${p.custom.length ? ` · ${p.custom.length} of yours` : ""} · ${modeOf(p.prompt_mode).name}`;
}
