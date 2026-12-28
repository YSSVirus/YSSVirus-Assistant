// The template library (promptlib.py): ready-made prompts and the person's own. On the left the list with search and groups,
// on the right the chosen one with its blanks to fill in. Opened from the message box ("/" too), the Library page, and wherever a
// system prompt or a step's instructions are written (then only to pick a role: `pick`).
import { h, icon, iconBtn, toast, ask, copyText } from "./ui.js";

const T = { app: null, data: null, error: "", loading: null };
const BLANK = /\{\{\s*([^\s{}|][^{}|\n]*?)\s*(?:\|([^{}\n]*))?\}\}/g;
const LITERAL = "like this";   // "{{like this}}" in a text explains how blanks are written; it is none itself

/** The blanks of a text, each once: [{name, example}]. */
export function blanks(text) {
  const out = new Map();
  for (const [, name, example] of String(text || "").matchAll(BLANK)) if (name !== LITERAL && (!out.has(name) || (!out.get(name) && example))) out.set(name, (example || "").trim());
  return [...out].map(([name, example]) => ({ name, example }));
}

/** The text with the blanks filled in. An empty one takes its line along when the line is only a label for it
 *  ("Budget: {{How much}}"); anywhere else, and always in the first line, it stays visible as [How much]. */
export function fill(text, values = {}) {
  const val = (name) => String(values[name] ?? "").trim();
  const lines = String(text || "").split("\n").filter((line, i) => {
    const found = [...line.matchAll(BLANK)].filter((x) => x[1] !== LITERAL);
    if (!i || !found.length || found.some((x) => val(x[1]))) return true;
    return !/^[^:{}]{1,60}:\s*$/.test(line.replace(BLANK, ""));
  });
  return lines.join("\n").replace(BLANK, (all, name) => (name === LITERAL ? all : val(name) || `[${name}]`)).replace(/\n{3,}/g, "\n\n").trim();
}

/** Which ones fit the search and the group. Every word must be somewhere in it; hits in the title come first. */
export function find(list, words, group = "") {
  const w = String(words || "").toLowerCase().split(/\s+/).filter(Boolean);
  const inGroup = list.filter((t) => !group || (group === "*" ? t.star : group.startsWith("f:") ? t.folder === group.slice(2) : group === "mine" ? t.mine : t.cat === group && !t.mine));
  if (!w.length) return inGroup;
  const rank = (t) => {
    const title = t.title.toLowerCase(), about = `${title} ${t.what} ${t.cat}`.toLowerCase(), all = `${about} ${t.text}`.toLowerCase();
    if (!w.every((x) => all.includes(x))) return 0;
    return w.every((x) => title.includes(x)) ? 3 : w.every((x) => about.includes(x)) ? 2 : 1;
  };
  return inGroup.map((t, i) => [rank(t), i, t]).filter(([r]) => r).sort((a, b) => b[0] - a[0] || a[1] - b[1]).map(([, , t]) => t);
}

async function load(force = false) {
  if (T.data && !force) return T.data;
  T.loading ||= T.app.api.templates().then((d) => { T.data = d; T.error = d.error || ""; }, (x) => { T.error = x.message; }).finally(() => { T.loading = null; });
  await T.loading;
  return T.data;
}

const all = () => T.data?.templates || [];
const folders = () => T.data?.folders || [];

/** A small picture for a group of ready-made ones and for a template: by what its name says. */
const PICTURES = [[/base/i, "i-cube"], [/specialist|role/i, "i-brain"], [/fix|problem|error/i, "i-tool"], [/game/i, "i-bolt"], [/code|program|build/i, "i-chip"], [/test|review|check/i, "i-check"],
  [/write|writing|text|mail/i, "i-edit"], [/learn|study|explain/i, "i-book"], [/data|number|table/i, "i-server"], [/plan|decide|work/i, "i-chain"], [/web|research|search/i, "i-search"], [/picture|image|design|look/i, "i-image"]];
const picture = (t) => (t.kind === "role" && t.cat !== "Base" ? "i-brain" : PICTURES.find(([re]) => re.test(t.cat || ""))?.[1] || (t.mine ? "i-edit" : "i-file"));

/**
 * One library view: a node that looks after itself. opts:
 *   pick(text, t)  only roles are offered, and choosing one calls this
 *   toMessage(text, t), toChat(text, t)  what the buttons of a task and a role do
 *   draft()        text to start a new template with
 */
export function templatesView(app, opts = {}) {
  T.app = app;
  const S = { q: "", group: "", id: "", values: {}, edit: null, busy: false };
  const icons = () => app.prefs?.tplView === "icons";
  const root = h("div.tp", { dataset: { pick: String(!!opts.pick), view: icons() ? "icons" : "list" } });
  if (typeof app.api.templates !== "function") { root.append(h("p.hint", {}, "Not available here.")); return root; }
  const list = h("div.tp-list"), right = h("section.tp-one", { "aria-label": "The chosen template" });
  const search = h("input.tp-search", { type: "search", placeholder: opts.pick ? "Search roles" : "Search templates", "aria-label": "Search templates", autocomplete: "off", spellcheck: "false",
    oninput: () => { S.q = search.value; drawList(); } });
  const group = h("select.tp-group", { "aria-label": "Group", onchange: () => { S.group = group.value; drawList(); } });
  const mine = () => all().filter((t) => !opts.pick || t.kind === "role");
  const now = () => all().find((t) => t.id === S.id);

  const act = async (body, said) => {
    if (S.busy) return null;
    S.busy = true;
    try { T.data = await app.api.templatesAction(body); T.error = T.data.error || ""; if (said) toast(said); return T.data; }
    catch (x) { toast(x.message, { error: true, ms: 8000 }); return null; }
    finally { S.busy = false; }
  };

  function drawGroups() {
    const cats = [...new Set(mine().filter((t) => !t.mine).map((t) => t.cat))];
    const n = (g) => find(mine(), "", g).length;
    if (S.group.startsWith("f:") && !folders().includes(S.group.slice(2))) S.group = "";
    group.replaceChildren(...[["", `All (${mine().length})`], ["*", `Starred (${n("*")})`], ["mine", `My templates (${n("mine")})`], ...folders().map((f) => [`f:${f}`, `Folder: ${f} (${n(`f:${f}`)})`]), ...cats.map((c) => [c, `${c} (${n(c)})`])]
      .map(([v, t]) => h("option", { value: v, selected: v === S.group }, t)));
  }

  // a template can be dragged onto a folder; its own page has the same as a list, for the keyboard and for phones
  const drag = (t) => ({ draggable: "true", ondragstart: (e) => { e.dataTransfer.setData("text/x-template", t.id); e.dataTransfer.effectAllowed = "move"; } });
  const drop = (f) => ({
    ondragover: (e) => { if (e.dataTransfer.types.includes("text/x-template")) { e.preventDefault(); e.currentTarget.dataset.over = "1"; } },
    ondragleave: (e) => { delete e.currentTarget.dataset.over; },
    ondrop: (e) => { e.preventDefault(); delete e.currentTarget.dataset.over; const id = e.dataTransfer.getData("text/x-template"); if (id) move(id, f); } });
  async function move(id, folder) {
    if (await act({ action: "move", id, folder }, folder ? `Moved to ${folder}` : "Taken out of the folder")) redraw();
  }
  function redraw() { drawGroups(); drawList(); drawOne(); }
  function go(g) { S.group = g; S.q = search.value = ""; drawGroups(); drawList(); list.scrollTop = 0; }

  async function newFolder() {
    const name = await ask({ title: "New folder", input: "", placeholder: "Name", ok: "Make it" });
    if (!name?.trim()) return null;
    return (await act({ action: "folder_new", name })) ? name.trim().replace(/\s+/g, " ") : null;
  }
  async function renameFolder(f) {
    const to = await ask({ title: `Rename “${f}”`, input: f, ok: "Rename" });
    if (!to?.trim() || to.trim() === f || !(await act({ action: "folder_rename", name: f, to }))) return;
    if (S.group === `f:${f}`) S.group = `f:${to.trim().replace(/\s+/g, " ")}`;
    redraw();
  }
  async function deleteFolder(f) {
    const n = find(all(), "", `f:${f}`).length;
    if (n && !(await ask({ title: `Delete the folder “${f}”?`, text: `The ${n === 1 ? "template" : `${n} templates`} in it ${n === 1 ? "stays" : "stay"}, only the folder goes.`, ok: "Delete folder", danger: true }))) return;
    if (await act({ action: "folder_delete", name: f }, "Folder deleted")) redraw();
  }
  const folderActs = (f) => h("span.tp-facts", {}, iconBtn("i-edit", `Rename the folder ${f}`, () => renameFolder(f)), iconBtn("i-trash", `Delete the folder ${f}`, () => deleteFolder(f)));

  const tile = (t) => h("button.tp-tile", { type: "button", dataset: { id: t.id }, title: t.what, "aria-current": String(t.id === S.id), onclick: () => choose(t.id), ...drag(t) },
    h("span.tp-pic", {}, icon(picture(t))), h("b", {}, t.title), h("span", {}, t.what), t.star ? icon("i-star", "tp-on") : null);
  const folderTile = (name, g, pic, more = {}) => { const n = find(mine(), "", g).length;
    return h("button.tp-tile.tp-folder", { type: "button", onclick: () => go(g), ...more }, h("span.tp-pic", {}, icon(pic)), h("b", {}, name), h("span", {}, n === 1 ? "1 template" : `${n} templates`)); };

  /** Icons: folders first, like in a file window; one click goes in, All templates goes back out. */
  function drawIcons() {
    const words = S.q.trim(), found = find(mine(), S.q, S.group), parts = [], f = S.group.startsWith("f:") ? S.group.slice(2) : "";
    if (S.group) {
      parts.push(h("div.tp-path", {}, h("button.btn.small", { type: "button", onclick: () => go("") }, icon("i-left"), "All templates"), h("b", {}, f || (S.group === "*" ? "Starred" : S.group === "mine" ? "My templates" : S.group)), f ? folderActs(f) : null));
    }
    const grid = (name, kids) => kids.length ? h("section", {}, name ? h("h5", {}, name) : null, h("div.tp-grid", {}, kids)) : null;
    if (words || S.group) parts.push(grid("", found.map(tile)));
    else {
      const cats = [...new Set(mine().filter((t) => !t.mine).map((t) => t.cat))];
      parts.push(grid("My folders", [...folders().map((x) => folderTile(x, `f:${x}`, "i-folder", drop(x))),
        h("button.tp-tile.tp-add", { type: "button", onclick: async () => { if (await newFolder()) redraw(); } }, h("span.tp-pic", {}, icon("i-plus")), h("b", {}, "New folder"))]));
      parts.push(grid("Starred", found.filter((t) => t.star).map(tile)), grid("My templates", found.filter((t) => t.mine && !t.folder).map(tile)));
      parts.push(grid("Ready-made", cats.map((c) => folderTile(c, c, picture({ cat: c })))));
    }
    if (!found.length && (words || S.group)) parts.push(h("p.hint", { role: "status" }, words ? "Nothing fits. Try fewer words, or All templates." : f ? "This folder is empty. Drag a template onto it, or open one and choose this folder there." : S.group === "*" ? "Nothing starred yet: press the star on a template you use often." : "None of your own yet. Start with New."));
    list.replaceChildren(...parts.filter(Boolean));
  }

  function row(t) {
    return h("button.tp-row", { ...drag(t), type: "button", dataset: { id: t.id }, "aria-current": String(t.id === S.id), onclick: () => choose(t.id) },
      h("span.tp-words", {}, h("b", {}, t.title), h("span", {}, t.what)), t.star ? icon("i-star", "tp-on") : null);
  }

  function drawList() {
    const keep = list.scrollTop;
    if (icons()) { drawIcons(); list.scrollTop = keep; return; }
    const found = find(mine(), S.q, S.group);
    const starred = !S.q.trim() && !S.group ? found.filter((t) => t.star) : [];
    const parts = [];
    if (starred.length) parts.push(["Starred", starred]);
    if (S.q.trim()) parts.push(["", found]);
    else if (S.group.startsWith("f:")) parts.push([S.group.slice(2), found, true]);
    else if (!S.group) for (const f of folders()) parts.push([f, found.filter((t) => t.folder === f), true]);
    if (!S.q.trim() && !S.group.startsWith("f:")) for (const t of found) {
      if (t.mine && t.folder && !S.group) continue; // in its folder, above
      const name = t.mine ? "My templates" : t.cat;
      let p = parts.find((x) => x[0] === name && !x[2]);
      if (!p) parts.push(p = [name, []]);
      p[1].push(t);
    }
    list.replaceChildren(...parts.filter((p) => p[1].length || p[2]).map(([name, ts, own]) => h("section", own ? drop(name) : {}, name ? h("h5", {}, own ? icon("i-folder") : null, h("span", {}, name), own ? folderActs(name) : null) : null,
      ts.length ? ts.map(row) : h("p.hint", {}, "Empty. Drag a template here, or open one and choose this folder."))),
      ...(found.length ? [] : [h("p.hint", { role: "status" }, S.group === "*" ? "Nothing starred yet: press the star on a template you use often."
        : S.group === "mine" && !S.q ? "None of your own yet. Start with New, or change a ready-made one and save it as yours." : "Nothing fits. Try fewer words, or All.")]));
    list.scrollTop = keep;
  }

  function choose(id) {
    if (S.id !== id) S.values = {};
    Object.assign(S, { id, edit: null });
    drawList();
    drawOne();
    root.dataset.one = "true";
    if (icons() || matchMedia("(max-width:760px)").matches) right.querySelector("button")?.focus({ preventScroll: true });
  }

  function back() {
    S.edit = null;
    root.dataset.one = "false";
    drawOne();
    list.querySelector('[aria-current="true"]')?.focus();
  }
  const backBtn = () => h("button.btn.small.tp-back", { type: "button", onclick: back }, icon("i-left"), "All templates");

  function edit(t, copy) {
    S.edit = { id: copy ? "" : t.id, from: copy && t.id ? t.id : undefined, kind: t.kind, title: copy && t.id ? `${t.title} (mine)`.slice(0, 80) : t.title, what: t.what, cat: t.mine ? t.cat : S.group.startsWith("f:") ? S.group.slice(2) : "", text: t.text };
    root.dataset.one = "true";
    drawOne();
    right.querySelector("input")?.focus();
  }

  function drawEdit() {
    const e = S.edit;
    const area = (v, rows, on) => { const el = h("textarea", { rows, spellcheck: "true", id: "tp-text", oninput: () => on(el.value) }); el.value = v; return el; };
    const line = (id, label, v, on, more = {}) => { const el = h("input", { type: "text", id, maxlength: 160, autocomplete: "off", ...more, oninput: () => on(el.value) }); el.value = v; return h("label.tp-field", { for: id }, h("span", {}, label), el); };
    const kind = h("select", { id: "tp-kind", disabled: !!opts.pick, onchange: () => { e.kind = kind.value; } },
      [["task", "A message, with blanks to fill in"], ["role", "A role: how the assistant works"]].map(([v, t]) => h("option", { value: v, selected: v === e.kind }, t)));
    right.replaceChildren(backBtn(), h("h3", {}, e.id ? "Change my template" : "New template"),
      h("form.tp-form", { onsubmit: async (ev) => {
        ev.preventDefault();
        const r = await act({ action: "save", id: e.id || undefined, from: e.from, kind: e.kind, title: e.title, what: e.what, cat: e.cat, text: e.text }, "Saved in My templates");
        if (!r) return;
        Object.assign(S, { id: r.id, edit: null, values: {} });
        drawGroups(); drawList(); drawOne();
      } },
      line("tp-title", "Name", e.title, (v) => { e.title = v; }, { maxlength: 80, required: true }),
      line("tp-what", "What it is for", e.what, (v) => { e.what = v; }),
      h("label.tp-field", { for: "tp-kind" }, h("span", {}, "Kind"), kind),
      h("label.tp-field", { for: "tp-text" }, h("span", {}, "Text"), area(e.text, 14, (v) => { e.text = v; })),
      h("p.hint", {}, "Write a blank as {{What it is}}, or with an example as {{What it is|an example}}. You fill it in each time you use the template."),
      h("div.tp-acts", {}, h("button.btn.primary", { type: "submit" }, "Save"), h("button.btn", { type: "button", onclick: () => { S.edit = null; if (S.id) drawOne(); else back(); } }, "Cancel"))));
  }

  async function toProfile(t) {
    const P = app.profiles?.profiles || {};
    const sel = h("select", { id: "tp-prof", "aria-label": "Profile" }, Object.keys(P).map((n) => h("option", { value: n, selected: n === app.chat?.profile }, n)));
    const box = right.querySelector(".tp-prof");
    if (box.childElementCount) { box.replaceChildren(); return; }
    box.append(h("label", { for: "tp-prof" }, "New chats with the profile "), sel, " start with this role.", h("button.btn.small.primary", { type: "button", onclick: async () => {
      const name = sel.value;
      try {
        await app.api.configAction({ action: "save", kind: "profiles", name, values: { system: t.text } });
        app.profiles = await app.api.profiles().catch(() => app.profiles);
        toast(`${name} uses “${t.title}” now. The settings file was backed up first; chats you already have keep theirs.`, { ms: 7000 });
        box.replaceChildren();
      } catch (x) { toast(x.message, { error: true, ms: 8000 }); }
    } }, "Save"));
    sel.focus();
  }

  function drawOne() {
    if (S.edit) return drawEdit();
    const t = now();
    if (!t) {
      right.replaceChildren(h("div.tp-none", {}, h("p", {}, opts.pick ? "Pick a role on the left to read it." : "Pick a template on the left: fill in the blanks and put it in your message."),
        opts.pick ? null : h("p.hint", {}, "A role sets how the assistant works for a whole chat. The other groups are messages for one job.")));
      return;
    }
    const role = t.kind === "role", bs = role ? [] : blanks(t.text);
    const text = h("div.tp-text", { tabindex: "0", role: "region", "aria-label": "The text" });
    const show = () => { text.textContent = role ? t.text : fill(t.text, S.values); };
    show();
    const admin = !app.status?.auth?.user || app.status.auth.user.role === "admin";
    const main = opts.pick ? ["Use this role", () => opts.pick(t.text, t)]
      : role ? ["Use in this chat", () => opts.toChat?.(t.text, t)] : ["Put in my message", () => opts.toMessage?.(fill(t.text, S.values), t)];
    const field = (b, i) => {
      const long = i === 0 || b.example.length > 60;
      const el = h(long ? "textarea" : "input", { id: `tp-b-${i}`, rows: long ? 2 : undefined, type: long ? undefined : "text", placeholder: b.example ? `for example ${b.example}` : "", autocomplete: "off",
        oninput: () => { S.values[b.name] = el.value; show(); } });
      el.value = S.values[b.name] || "";
      return h("label.tp-field", { for: el.id }, h("span", {}, b.name), el);
    };
    const where = h("select", { id: "tp-folder", onchange: async () => {
      const to = where.value === "+" ? await newFolder() : where.value;
      if (to == null) { where.value = t.folder || ""; return; }
      await move(t.id, to);
    } }, [["", "None"], ...folders().map((f) => [f, f]), ["+", "New folder…"]].map(([v, x]) => h("option", { value: v, selected: v === (t.folder || "") }, x)));
    right.replaceChildren(...[backBtn(),
      h("div.tp-head", {}, h("div", {}, h("h3", {}, t.title), h("p", {}, t.what)),
        h("button.icon-btn", { type: "button", "aria-pressed": String(!!t.star), title: t.star ? "Remove the star" : "Star it: shown first", "aria-label": "Starred", dataset: { on: String(!!t.star) },
          onclick: async () => { if (await act({ action: "star", id: t.id, on: !t.star })) { drawGroups(); drawList(); drawOne(); } } }, icon("i-star"))),
      bs.length ? h("div.tp-fields", {}, bs.map(field), h("p.hint", {}, "Leave empty what doesn't matter: its line is left out.")) : null,
      text,
      h("label.tp-where", { for: "tp-folder" }, icon("i-folder"), "Folder", where),
      role && !opts.pick ? h("div.tp-prof") : null,
      h("div.tp-acts", {}, h("button.btn.primary", { type: "button", id: "tp-use", onclick: main[1] }, main[0]),
        role && !opts.pick && admin ? h("button.btn", { type: "button", onclick: () => toProfile(t) }, "Use for a profile…") : null,
        t.mine ? h("button.btn", { type: "button", onclick: () => edit(t) }, "Change") : h("button.btn", { type: "button", onclick: () => edit(t, true) }, "Change a copy"),
        h("button.btn", { type: "button", onclick: async () => toast(await copyText(role ? t.text : fill(t.text, S.values)) ? "Copied" : "Copying didn't work") }, "Copy"),
        t.mine ? h("button.btn.danger", { type: "button", onclick: async () => {
          if (!(await ask({ title: `Delete “${t.title}”?`, text: "Chats that used it stay as they are.", ok: "Delete", danger: true }))) return;
          if (await act({ action: "delete", id: t.id }, "Deleted")) { S.id = ""; drawGroups(); drawList(); back(); }
        } }, "Delete") : null)].filter(Boolean));
    right.scrollTop = 0;
  }

  const add = h("button.btn.small", { type: "button", id: "tp-new", onclick: () => edit({ kind: opts.pick ? "role" : "task", title: "", what: "", cat: "", text: opts.draft?.() || "" }, true) }, icon("i-plus"), "New");
  const views = h("div.tp-views", { role: "group", "aria-label": "Show as" }, [["list", "i-list", "List"], ["icons", "i-grid", "Icons"]].map(([v, pic, name]) =>
    h("button.icon-btn", { type: "button", title: name, "aria-label": name, dataset: { v }, onclick: () => {
      app.setPref("tplView", v);
      root.dataset.view = v; root.dataset.one = "false"; S.edit = null;
      if (v === "icons") S.id = "";
      press(); redraw(); list.scrollTop = 0;
    } }, icon(pic))));
  const press = () => views.childNodes.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === root.dataset.view)));
  press();
  const addFolder = h("button.icon-btn.tp-newf", { type: "button", title: "New folder", "aria-label": "New folder", onclick: async () => { if (await newFolder()) redraw(); } }, icon("i-folder-plus"));
  root.append(h("div.tp-left", {}, h("div.tp-find", {}, search, add), h("div.tp-bar", {}, group, addFolder, views), list), right);
  root.focusSearch = () => search.focus();
  root.choose = choose;
  const draw = () => {
    if (!T.data) { list.replaceChildren(h("p.hint", { role: T.error ? "alert" : "status" }, T.error || "Loading the templates…")); return; }
    drawGroups(); drawList(); drawOne();
    if (T.error) list.prepend(h("p.hint.bad", { role: "alert" }, T.error));
  };
  draw();
  load(true).then(draw);
  return root;
}

let dlg = null;

/** The library in a window. `pick(text)`: only choose a role. Without it: for this chat and its message. */
export function openTemplates(app, { pick = null, title = "", start = "" } = {}) {
  if (!dlg) {
    dlg = h("dialog.dialog.tp-dialog", { "aria-labelledby": "tp-title-h" });
    document.body.append(dlg);
  }
  const close = () => dlg.close();
  const view = templatesView(app, pick ? { pick: (text, t) => { close(); pick(text, t); } } : {
    toMessage: (text) => { close(); app.putInMessage(text); },
    toChat: (text, t) => { close(); app.useRole(text, t.title); },
    draft: () => document.querySelector("#input")?.value.trim() || "",
  });
  dlg.replaceChildren(h("div.tp-top", {}, h("h2", { id: "tp-title-h" }, title || (pick ? "Pick a role" : "Prompt templates")),
    h("button.icon-btn", { type: "button", "aria-label": "Close", onclick: close }, icon("i-x"))), view);
  dlg.showModal();
  if (start) view.choose(start);
  else if (!matchMedia("(pointer:coarse)").matches) view.focusSearch?.();
}
