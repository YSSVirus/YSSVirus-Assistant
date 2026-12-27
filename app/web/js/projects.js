// What the app remembers about a project folder (projectmap.py): goes with a question about files in it, and can be
// looked at, changed, removed or switched off in Settings → Memory. File names and part names only, never file text.
import { h, $, icon, toast, ask, askForm } from "./ui.js";

let app = null, info = null, busy = false, error = "";
let refresh = () => {};

const FILE_TOOLS = new Set(["read_file", "edit_file", "write_file", "append_file", "search_files", "list_dir"]);

/** The files this question is likely about: paths in its own words first, then the newest ones used in the chat. */
export function pathsOf(messages, text) {
  const out = [...String(text || "").matchAll(/[A-Za-z]:[\\/][^\s"'<>|*?`,;)]{2,240}|(?:^|\s)(\/[^\s"'<>|*?`,;)]{3,240})/g)]
    .map((m) => (m[1] || m[0]).trim().replace(/[.:]+$/, ""));
  const quoted = [...String(text || "").matchAll(/["'`“]([A-Za-z]:[\\/][^"'`”\n]{2,240})["'`”]/g)].map((m) => m[1]); // with spaces in them
  const used = [];
  for (const m of [...messages].reverse()) {
    for (const x of [m, ...(m.steps || [])]) {
      for (const r of [...(x.rounds || [])].reverse()) {
        for (const c of [...(r.calls || [])].reverse()) {
          if (!FILE_TOOLS.has(c.name) || c.status !== "ok") continue;
          try { const p = JSON.parse(c.arguments || "{}").path; if (p) used.push(String(p)); } catch { /* no path */ }
        }
      }
    }
    if (used.length >= 6) break;
  }
  return [...new Set([...quoted, ...out, ...used])].slice(0, 12);
}

/** Is this text already in the request, with an earlier question that is still sent whole? */
export const alreadySent = (messages, text) => messages.some((m) => m.project?.text === text && m.qNote?.includes(text));

/** What the app knows about the project this question is about: {root, text}, or null. Quick or nothing. */
export async function projectFor(a, chat, before, text, st, signal) {
  if (!st || st.memoryOnly || !st.info.tools.some((t) => t.function.name === "read_file")) return null;
  const paths = pathsOf(before, text);
  if (!paths.length || !a.api.projectFor) return null;
  try {
    const p = (await a.api.projectFor({ paths, target: st.target }, signal)).project;
    return p?.text && !alreadySent(before, p.text) ? { root: p.root, text: p.text } : null;
  } catch { return null; }
}

/** "Project notes" under an answer: what was added to its question. */
export function projectChip(m) {
  if (!m.project?.text) return null;
  return h("button.chip-btn", { type: "button", title: "What the app knows about this project was added to the question. Click to see it.", onclick: () => {
    const dlg = $("#dialog"), form = $("#dialog-form");
    form.replaceChildren(h("h2", {}, "About this project"), h("p", {}, "This went with your question, so the AI knows its way around:"),
      h("pre.project-text", {}, m.project.text),
      h("div.row", {}, h("button.btn", { type: "button", onclick: () => { dlg.close("cancel"); app?.openMemory?.(); } }, "Manage in Memory"),
        h("button.btn.primary", { type: "button", onclick: () => dlg.close("cancel") }, "Close")));
    form.onsubmit = (e) => { e.preventDefault(); dlg.close("cancel"); };
    dlg.returnValue = "";
    dlg.showModal();
  } }, icon("i-file"), "Project notes");
}

export function initProjects(a, rerender) { app = a; refresh = rerender; }

async function load(again = false) {
  if (busy || (info && !again) || !app?.api.projects) return;
  busy = true;
  try { info = await app.api.projects(); error = ""; } catch (e) { error = e.message; }
  busy = false;
  refresh();
}
async function act(body, said) {
  try { info = await app.api.projectsAction(body); if (said) toast(said); } catch (e) { toast(e.message, { error: true }); }
  refresh();
}

/** Settings → Memory → Projects. */
export function projectsSect(sect, hint) {
  if (!app?.api.projects) return null;
  if (!info) { if (!error) load(); return sect("Projects", hint(error || "Loading…")); }
  const seg = h("div.seg", { role: "group", "aria-label": "Project memory" }, [[true, "On"], [false, "Off"]].map(([v, t]) =>
    h("button", { type: "button", "aria-pressed": String(info.on === v), onclick: () => act({ action: "on", on: v }) }, t)));
  const rows = info.projects.map((p) => h("li.mem-item", {}, h("div.mem-body", {},
    h("div.mem-head", {}, h("b", {}, p.root.split(/[\\/]/).filter(Boolean).pop()), p.on ? null : h("span.tag.muted", {}, "off")),
    h("small.mem-src", {}, p.root),
    p.note ? h("p.mem-snip", {}, `Your note: ${p.note}`) : null,
    p.remarks.length ? h("ul.plain-list", {}, p.remarks.map((r) => h("li.proj-remark", {}, h("small", {}, `AI: ${r.text}`),
      h("button.icon-btn", { type: "button", "aria-label": `Remove this remark: ${r.text.slice(0, 60)}`, onclick: () => act({ action: "remove_remark", root: p.root, text: r.text }, "Removed") }, icon("i-x"))))) : null,
    h("div.row.wrap", {},
      h("button.btn.small", { type: "button", onclick: async () => {
        const f = await askForm({ title: "Your note about this project", ok: "Save", fields: [{ id: "note", label: "What the AI should know every time (how to run it, what matters)", value: p.note }] });
        if (f) act({ action: "note", root: p.root, note: f.note }, "Saved");
      } }, icon("i-edit"), p.note ? "Edit note" : "Add a note"),
      h("button.btn.small", { type: "button", onclick: () => act({ action: "use", root: p.root, on: !p.on }) }, p.on ? "Don't use" : "Use again"),
      h("button.btn.small", { type: "button", onclick: async () => {
        if (await ask({ title: "Forget this project?", text: "Your note and the AI's remarks about it go. The project's own files aren't touched. It comes back empty when you work on it again.", ok: "Forget", danger: true })) act({ action: "remove", root: p.root }, "Forgotten");
      } }, icon("i-trash"), "Forget")))));
  return sect("Projects",
    hint("When you ask about files in a project folder, the app adds a short overview of it to your question: its files, their main parts and how to run it. "
      + "The AI then knows where to look. Only folders you shared, only names, and nothing is written into the project."),
    h("div.field", {}, h("div.lab", {}, "Project memory"), seg),
    ...(rows.length ? [h("ul.plain-list.mem-list", {}, rows)] : [hint("No projects yet. They appear here once you work on files in one.")]));
}
