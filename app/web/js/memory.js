// Long-term memory: Settings → Memory (look through it, forget one item, a batch, or everything), the small
// "From memory" chip under an answer, and the automatic recall before a message.
// Everything shown here came from chats, files and logs: it reaches the page as text only, never as HTML.
import { $, h, icon, toast, ask } from "./ui.js";

let app, refresh;
export function initMemory(ctx, rerender) { app = ctx; refresh = rerender; }

const KINDS = [["", "Everything"], ["chat", "Chats"], ["file", "Files"], ["activity", "Activity"]];
const AGES = [["", "Any age"], ["7", "Older than a week"], ["30", "Older than a month"], ["90", "Older than 3 months"]];
const KIND_WORD = { chat: "Chat", file: "File", activity: "Activity" };
const PAGE = 40;

const mem = { info: null, at: 0, q: "", kind: "", older: "", res: null, offset: 0, sel: new Set(), all: false, busy: false, error: "" };

const fmtBytes = (n) => n > 2 ** 20 ? `${(n / 2 ** 20).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;
const day = (t) => t ? new Date(t * 1000).toLocaleDateString([], { dateStyle: "medium" }) : "";
const filter = () => ({ query: mem.q.trim(), kind: mem.kind, older_days: mem.older ? +mem.older : undefined });

export async function loadMemory(force = false) {
  if (!force && Date.now() - mem.at < 10000) return;
  mem.at = Date.now();
  try { mem.info = await app.api.memoryInfo(); mem.error = ""; } catch (e) { mem.info = null; mem.error = e.status === 404 ? "" : e.message; }
  refresh();
}

async function search(offset = 0) {
  mem.busy = true;
  mem.offset = offset;
  if (!offset) { mem.sel.clear(); mem.all = false; }
  refresh();
  try { mem.res = await app.api.memorySearch({ filter: filter(), limit: PAGE, offset }); mem.error = ""; }
  catch (e) { mem.res = null; mem.error = e.message; }
  mem.busy = false;
  refresh();
}

/** Text with the search's \u0002…\u0003 marks as <mark>, built as text nodes (never HTML). */
function marked(s) {
  const out = [];
  String(s || "").split("\u0002").forEach((part, i) => {
    if (!i) { out.push(part.replace(/\u0003/g, "")); return; }
    const [hit, ...rest] = part.split("\u0003");
    out.push(h("mark", {}, hit), rest.join(""));
  });
  return out;
}

// ---------------------------------------------------------------- forgetting

/**
 * Forget what `what` names ({ids} | {filter} | {all: true}): asks first, showing how many items and,
 * when they come from chats, a box "Also delete the chats these came from", ticked the way it was last time.
 * Resolves to the server's answer, or null when cancelled.
 */
export async function forget(what, { title = "Forget from memory?" } = {}) {
  let pre;
  try { pre = await app.api.memoryForget({ ...what, dry_run: true }); } catch (e) { toast(e.message, { error: true }); return null; }
  if (!pre.count && !what.all) { toast("Nothing in memory matches that."); return null; }
  const ans = await confirmForget(title, pre, !!what.all);
  if (!ans) return null;
  let res;
  try { res = await app.api.memoryForget({ ...what, delete_chats: ans.deleteChats }); } catch (e) { toast(e.message, { error: true }); return null; }
  mem.info = res.stats || mem.info;
  if (res.chats_deleted) app.chatsRemoved?.(res.chats);
  toast(`Forgot ${res.count} item${res.count === 1 ? "" : "s"}${res.chats_deleted ? ` and moved ${res.chats_deleted} chat${res.chats_deleted === 1 ? "" : "s"} to the chat trash` : ""}.`);
  return res;
}

function confirmForget(title, pre, everything) {
  const dlg = $("#dialog");
  const form = $("#dialog-form");
  const chats = pre.chats?.length || 0;
  const kinds = Object.entries(pre.kinds || {}).map(([k, n]) => `${n} from ${k === "chat" ? "chats" : k === "file" ? "files" : "the activity log"}`).join(", ");
  const box = chats ? h("input", { type: "checkbox", id: "mem-del-chats", checked: !!pre.delete_chats }) : null;
  const typed = everything ? h("input", { id: "mem-typed", placeholder: "forget", "aria-label": "Type forget to confirm", autocomplete: "off", spellcheck: "false" }) : null;
  const okBtn = h("button.btn.danger", { type: "submit", value: "ok", disabled: everything }, everything ? "Forget everything" : `Forget ${pre.count}`);
  typed?.addEventListener("input", () => { okBtn.disabled = typed.value.trim().toLowerCase() !== "forget"; });
  form.replaceChildren(...[
    h("h2", {}, title),
    h("p", {}, everything
      ? `The assistant forgets all ${pre.count} item${pre.count === 1 ? "" : "s"} in your memory${kinds ? ` (${kinds})` : ""}, and nothing from before now is learned again unless you allow it later.`
      : `The assistant forgets ${pre.count} item${pre.count === 1 ? "" : "s"}${kinds ? ` (${kinds})` : ""}. They won't be learned again.`),
    box ? h("label.check", { for: "mem-del-chats" }, box,
      h("span", {}, `Also delete the ${chats} chat${chats === 1 ? "" : "s"} these came from`,
        h("small", {}, "They move to the chat trash on the AI PC (data/chat-trash) and can be put back from there."))) : null,
    h("p.hint", {}, box ? "Unticked: the chats stay in your history; only the assistant's memory of them goes. Files on your PC and the logs are never touched."
      : "Files on your PC, your chats and the logs are never touched: only the assistant's memory of them goes."),
    typed ? h("label.dlg-field", {}, "Type forget to confirm", typed) : null,
    h("div.row", {},
      h("button.btn", { type: "button", value: "cancel", onclick: () => dlg.close("cancel") }, "Cancel"), okBtn),
  ].filter(Boolean));
  return new Promise((resolve) => {
    dlg.addEventListener("close", () => resolve(dlg.returnValue === "ok" ? { deleteChats: !!box?.checked } : null), { once: true });
    form.onsubmit = (e) => { e.preventDefault(); if (!okBtn.disabled) dlg.close("ok"); };
    dlg.returnValue = "";
    dlg.showModal();
    (typed || okBtn).focus();
  });
}

async function forgetAndRefresh(what, opts) {
  const res = await forget(what, opts);
  if (!res) return;
  if (mem.res) await search(0); else refresh();
  loadMemory(true);
}

// ---------------------------------------------------------------- Settings → Memory

export function memorySect(sect, hint) {
  if (!app.status?.auth?.ok && app.status?.auth) return null;
  loadMemory();
  const i = mem.info;
  if (!i) return sect("Memory", hint(mem.error || "Loading…"));
  if (!i.on_here) return sect("Memory", hint("Memory is turned off on this PC ([memory] on = false in config.toml)."));
  const s = i.by_kind || {};
  const set = async (body) => {
    try { mem.info = await app.api.memorySettings(body); } catch (e) { toast(e.message, { error: true }); }
    refresh();
  };
  const segBtn = (opts, val, pick, label) => h("div.seg", { role: "group", "aria-label": label },
    opts.map(([v, t]) => h("button", { type: "button", "aria-pressed": String(v === val), onclick: () => pick(v) }, t)));
  const sources = h("div.row.wrap", { role: "group", "aria-label": "Learn from" }, [["chat", "Chats"], ["file", "Shared folders"], ["activity", "Activity log"]].map(([k, t]) =>
    h("label.check.inline", {}, h("input", { type: "checkbox", checked: i.sources.includes(k),
      onchange: (e) => set({ sources: e.target.checked ? [...new Set([...i.sources, k])] : i.sources.filter((x) => x !== k) }) }), h("span", {}, t))));

  const kids = [
    hint("The assistant keeps a searchable index of your earlier chats, the text files in folders you shared and what it did on this PC, so it can recall them later. "
      + `Before each message it adds at most ${i.recall_snippets} short snippets that clearly match (about ${i.recall_snippets * i.recall_chars} characters), and it can search for more.`),
    h("p.mem-stats", {}, h("b", {}, `${(i.items || 0).toLocaleString()} items`), ` · ${fmtBytes(i.bytes || 0)} · chats ${s.chat || 0} · files ${s.file || 0} · activity ${s.activity || 0}`,
      i.forgotten ? ` · ${i.forgotten} forgotten` : "", i.rebuilding ? h("span.tag", {}, "rebuilding…") : null),
    h("div.field", {}, h("div.lab", {}, "Memory"), segBtn([[true, "On"], [false, "Off"]], i.on, (v) => set({ on: v }), "Memory")),
    i.on ? h("div.field", {}, h("div.lab", {}, "Recall automatically"), segBtn([[true, "On"], [false, "Only when it searches"]], i.recall, (v) => set({ recall: v }), "Recall automatically")) : null,
    i.on ? h("div.field", {}, h("div.lab", {}, "Learn from"), sources) : null,
  ];

  // search + results
  const q = h("input", { type: "search", id: "mem-q", value: mem.q, placeholder: "Search your memory…", "aria-label": "Search memory",
    oninput: (e) => { mem.q = e.target.value; }, onkeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); search(0); } } });
  const sel = (opts, val, key, label) => h("select", { "aria-label": label, onchange: (e) => { mem[key] = e.target.value; search(0); } },
    opts.map(([v, t]) => h("option", { value: v, selected: val === v }, t)));
  kids.push(h("div.field.mem-search", {}, h("div.lab", {}, "Look through it"),
    h("div.row", {}, q, h("button.btn.small", { type: "button", onclick: () => search(0) }, icon("i-search"), "Search")),
    h("div.row", {}, sel(KINDS, mem.kind, "kind", "Kind"), sel(AGES, mem.older, "older", "Age"))));

  const r = mem.res;
  if (mem.busy && !r) kids.push(hint("Searching…"));
  else if (r) {
    const items = r.items || [];
    const pageAll = items.length > 0 && items.every((it) => mem.sel.has(it.id));
    const count = mem.all ? r.total : mem.sel.size;
    const rows = items.map((it) => h("li.mem-item", {},
      h("input", { type: "checkbox", checked: mem.all || mem.sel.has(it.id), disabled: mem.all, "aria-label": `Select ${it.title}`,
        onchange: (e) => { if (e.target.checked) mem.sel.add(it.id); else mem.sel.delete(it.id); refresh(); } }),
      h("div.mem-body", {},
        h("div.mem-head", {}, h("span.tag.muted", {}, KIND_WORD[it.kind] || it.kind), h("b", {}, it.title || ""), h("small", {}, day(it.created))),
        it.kind === "file" ? h("small.mem-src", {}, it.source) : null,
        h("p.mem-snip", {}, marked(it.snippet))),
      h("button.btn.small", { type: "button", title: "Forget this one", onclick: () => forgetAndRefresh({ ids: [it.id] }) }, "Forget")));
    kids.push(
      h("div.row.mem-bar", {},
        h("label.check.inline", {}, h("input", { type: "checkbox", checked: mem.all || pageAll, disabled: !items.length,
          onchange: (e) => { mem.all = false; items.forEach((it) => (e.target.checked ? mem.sel.add(it.id) : mem.sel.delete(it.id))); refresh(); } }),
        h("span", {}, `${r.total.toLocaleString()} match${r.total === 1 ? "" : "es"}`)),
        r.total > items.length && !mem.all ? h("button.btn.small", { type: "button", onclick: () => { mem.all = true; refresh(); } }, `Select all ${r.total.toLocaleString()}`) : null,
        mem.all ? h("button.btn.small", { type: "button", onclick: () => { mem.all = false; refresh(); } }, "Only the ones ticked") : null,
        h("button.btn.small.danger", { type: "button", disabled: !count,
          onclick: () => forgetAndRefresh(mem.all ? { filter: filter() } : { ids: [...mem.sel] }) }, icon("i-trash"), `Forget selected${count ? ` (${count.toLocaleString()})` : ""}`)),
      items.length ? h("ul.plain-list.mem-list", {}, rows) : hint("Nothing matches."),
      r.total > PAGE ? h("div.row", {},
        h("button.btn.small", { type: "button", disabled: mem.offset === 0, onclick: () => search(Math.max(0, mem.offset - PAGE)) }, "Previous"),
        h("small.mem-page", {}, `${mem.offset + 1}–${Math.min(r.total, mem.offset + PAGE)} of ${r.total.toLocaleString()}`),
        h("button.btn.small", { type: "button", disabled: mem.offset + PAGE >= r.total, onclick: () => search(mem.offset + PAGE) }, "Next")) : null);
  }
  if (mem.error && mem.info) kids.push(h("p.hint.bad", { role: "alert" }, mem.error));

  kids.push(h("div.row.mem-actions", {},
    h("button.btn.small.danger", { type: "button", disabled: !i.items, onclick: () => forgetAndRefresh({ all: true }, { title: "Forget everything?" }) }, icon("i-trash"), "Forget everything"),
    h("button.btn.small", { type: "button", disabled: i.rebuilding, title: "Read your chats, shared files and activity again (forgotten things stay forgotten)",
      onclick: async () => { try { await app.api.memoryRebuild(); toast("Rebuilding your memory in the background…"); } catch (e) { toast(e.message, { error: true }); } setTimeout(() => loadMemory(true), 1500); } },
    icon("i-refresh"), "Rebuild"),
    i.forgotten || i.cutoff ? h("button.btn.small", { type: "button", onclick: unforget }, "Allow forgotten things back") : null));
  kids.push(hint("Forgetting only removes the assistant's memory: your files and the activity and conversation logs are never changed. Deleting a chat also removes it from memory. Nobody else can see or search your memory."));
  const el = sect("Memory", ...kids.filter(Boolean));
  el.id = "memory-sect";
  return el;
}

async function unforget() {
  if (!await ask({ title: "Allow forgotten things back?", text: "Things you told the assistant to forget can be learned again: your memory is rebuilt from the chats and files that still exist.", ok: "Allow" })) return;
  try { const r = await app.api.memoryUnforget(); toast(`${r.count} forgotten item${r.count === 1 ? "" : "s"} may come back; rebuilding…`); } catch (e) { toast(e.message, { error: true }); }
  setTimeout(() => loadMemory(true), 1500);
}

// ---------------------------------------------------------------- in a chat

/** A few strong matches for the message being answered (never from this same chat). Quick or nothing. */
export async function recallFor(chat, text, signal) {
  if (chat?.settings?.recall === false || !text?.trim()) return [];
  try { return (await app.api.memoryRecall({ text: text.slice(0, 4000), chat: chat.id }, signal)).items || []; } catch { return []; }
}

/** One short line for the system prompt. Kept tiny on purpose. */
export function recallHint(items) {
  if (!items?.length) return null;
  return "Maybe relevant, from your memory of earlier chats, files and activity (may be outdated; use only if it helps"
    + (app.toolsInfo?.memory_tools?.length ? ", search_memory finds more" : "") + "):\n"
    + items.map((it) => `- (${it.kind === "chat" ? `chat "${it.title}"` : it.kind === "file" ? `file ${it.title}` : it.title}, ${day(it.created)}) ${it.text}`).join("\n");
}

/** "From memory" under an answer: what was added, with Forget next to each. */
export function recallChip(m) {
  if (!m.recall?.length) return null;
  return h("button.chip-btn", { type: "button", title: "Things from your memory were added to this question. Click to see them.",
    onclick: () => showRecall(m) }, icon("i-brain"), "From memory");
}

function showRecall(m) {
  const dlg = $("#dialog");
  const form = $("#dialog-form");
  const list = h("ul.plain-list.mem-list", {}, m.recall.map((it) => h("li.mem-item", {},
    h("div.mem-body", {}, h("div.mem-head", {}, h("span.tag.muted", {}, KIND_WORD[it.kind] || it.kind), h("b", {}, it.title || ""), h("small", {}, day(it.created))),
      h("p.mem-snip", {}, it.text)),
    h("button.btn.small", { type: "button", onclick: async () => {
      dlg.close("cancel");
      const res = await forget({ ids: [it.id] });
      if (res) { m.recall = m.recall.filter((x) => x.id !== it.id); app.saveChat(app.chat); app.rerender(); loadMemory(true); }
    } }, "Forget this"))));
  form.replaceChildren(h("h2", {}, "From your memory"),
    h("p", {}, "These were added to your question, so the model could use them:"), list,
    h("div.row", {}, h("button.btn", { type: "button", onclick: () => { dlg.close("cancel"); app.openMemory?.(); } }, "Manage memory"),
      h("button.btn.primary", { type: "button", onclick: () => dlg.close("cancel") }, "Close")));
  form.onsubmit = (e) => { e.preventDefault(); dlg.close("cancel"); };
  dlg.returnValue = "";
  dlg.showModal();
}
