// Settings → Models & profiles: switch profiles (the cards), edit / duplicate / delete profiles and models,
// add a model from a Hugging Face link (and download it), undo the last change. Changes go to config.toml
// through /api/config, which backs it up before every save; only an admin on the PC itself may change it.
import { h, icon, toast, ask } from "../ui.js";
import { openEditor } from "../editor.js";
import { openTemplates } from "../templates.js";

let ctx; // {app, sect, hint, refresh, setupProgress}
const st = { view: null, loading: false, at: 0, error: "" };
let pollTimer = 0;

export function initModels(c) { ctx = c; }

export async function loadConfig(force = false) {
  const { app } = ctx;
  if (st.loading || (!force && Date.now() - st.at < 10000)) return;
  if (typeof app.api.config !== "function") { st.error = "Editing models isn't available here."; return; } // the /?demo preview
  st.loading = true;
  try { st.view = await app.api.config(); st.error = st.view.error || ""; } catch (x) { st.error = x.message; }
  st.loading = false;
  st.at = Date.now();
  ctx.refresh();
}

/** After a change: the server answers with the new view; profiles (top bar, cards) are reloaded too. */
async function act(body, okText) {
  const { app } = ctx;
  const r = await app.api.configAction(body); // throws with the server's message
  st.view = r;
  st.at = Date.now();
  try { app.profiles = await app.api.profiles(); } catch { /* the cards keep the old list until the next load */ }
  for (const w of r.warnings || []) toast(w, { error: true, ms: 9000 });
  if (okText) toast(okText, r.backup ? { action: "Undo", onAction: () => undo(), ms: 7000 } : {});
  ctx.refresh();
  return r;
}

async function undo() {
  try { const r = await act({ action: "undo" }); toast(`Back to the version from ${backupTime(r.restored)}.`); }
  catch (x) { toast(x.message, { error: true }); }
}

const backupTime = (name) => {
  const m = /config-(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d)/.exec(name || "");
  return m ? new Date(+m[1], m[2] - 1, +m[3], +m[4], +m[5], +m[6]).toLocaleString([], { dateStyle: "short", timeStyle: "short" }) : name;
};

const sourceText = (m) => (m.ollama ? `Ollama · ${m.ollama}` : m.url ? `link · ${m.url.split("/").pop()}` : `${m.repo || "?"} · ${m.quant || "?"}`);
const gb = (b) => (b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(b / 1e6))} MB`);
const blankToNull = (v) => (v === "" || v === undefined ? null : v);
const args = (t) => String(t || "").split(/\r?\n/).map((s) => s.trim()).filter(Boolean);

// ---------------------------------------------------------------- profiles

function profileFields(name, p, models) {
  return [
    { id: "name", label: "Name", value: name, required: true, placeholder: "e.g. coding", hint: "Lower-case letters, digits, '.', '_' or '-'." },
    { id: "description", label: "Description", value: p.description || "", placeholder: "Shown under the name" },
    { id: "model", label: "Model", type: "select", value: p.model || Object.keys(models)[0],
      options: Object.keys(models).map((m) => [m, `${m}${models[m].note ? ` · ${String(models[m].note).slice(0, 50)}` : ""}`]) },
    { id: "temperature", label: "Temperature", type: "number", min: 0, max: 2, step: 0.05, value: p.temperature ?? "",
      hint: "0 = focused and repeatable, 1+ = more varied. Empty = the engine's default." },
    { id: "top_p", label: "Top-p", type: "number", min: 0.01, max: 1, step: 0.01, value: p.top_p ?? "", hint: "Empty = the engine's default." },
    { id: "system", label: "System prompt", type: "textarea", rows: 6, value: p.system || "", placeholder: "How the assistant should behave in this profile" },
    h("button.btn.small.ed-tpl", { type: "button", onclick: (e) => { const box = e.currentTarget.closest("form").querySelector("#ed-system"); openTemplates(ctx.app, { pick: (text) => { box.value = text; box.focus(); } }); } }, "Pick a role from the templates"),
  ];
}

async function editProfile(name, { duplicate = false, isNew = false } = {}) {
  const v = st.view;
  const p = isNew ? {} : v.profiles[name] || {};
  const start = duplicate ? `${name}-copy` : isNew ? "" : name;
  await openEditor({
    title: isNew ? "New profile" : duplicate ? `Duplicate ${name}` : `Edit profile ${name}`,
    intro: "Profiles pick a model and how it answers. Saved in config.toml; the old file is backed up first.",
    fields: profileFields(start, p, v.models),
    onSave: async (f) => {
      const values = { description: blankToNull(f.description.trim()), model: f.model, temperature: blankToNull(f.temperature),
        top_p: blankToNull(f.top_p), system: blankToNull(f.system) };
      const fresh = isNew || duplicate;
      if (fresh && p.loras) values.loras = p.loras;
      const newName = f.name.trim();
      await act({ action: "save", kind: "profiles", name: newName, values, new: fresh,
        rename_from: !fresh && newName !== name ? name : undefined }, fresh ? `Profile ${newName} added` : `Profile ${newName} saved`);
      return true;
    },
  });
}

async function deleteProfile(name) {
  if (!(await ask({ title: `Delete the profile ${name}?`, text: "Its section is removed from config.toml (a backup is kept, and Undo puts it back). Chats aren't affected.", ok: "Delete", danger: true }))) return;
  try { await act({ action: "delete", kind: "profiles", name }, `Profile ${name} deleted`); } catch (x) { toast(x.message, { error: true }); }
}

async function makeDefault(name) {
  try { await act({ action: "default", name }, `${name} is the default profile now`); } catch (x) { toast(x.message, { error: true }); }
}

function profileCards() {
  const { app } = ctx;
  const e = app.status?.engine || {};
  const P = app.profiles;
  const v = st.view;
  const can = !!v?.can_edit;
  const cards = Object.entries(P.profiles).map(([name, p]) => {
    const model = P.models[p.model] || {};
    const on = e.profile === name;
    const card = h("button.prof", { type: "button", role: "radio", "aria-checked": String(on), "aria-pressed": String(on),
      onclick: () => app.switchProfile(name) },
    h("span.radio"),
    h("b", {}, name, on && e.state === "ready" ? h("span.tag", {}, "loaded") : null,
      v?.default_profile === name ? h("span.tag.muted", {}, "default") : null,
      model.vision ? h("span.tag.muted", {}, "vision") : null,
      model.downloaded === false ? h("span.tag.muted", {}, "not downloaded") : null),
    h("span.m", {}, p.model),
    h("span.d", {}, p.description || model.note || ""));
    if (!can || !v.profiles[name]) return card;
    const others = Object.keys(v.profiles).length > 1;
    return h("div.prof-wrap", {}, card, h("div.prof-acts", { role: "group", "aria-label": `${name} actions` },
      h("button.chip-btn", { type: "button", onclick: () => editProfile(name) }, icon("i-edit"), "Edit"),
      h("button.chip-btn", { type: "button", onclick: () => editProfile(name, { duplicate: true }) }, icon("i-copy"), "Duplicate"),
      v.default_profile !== name ? h("button.chip-btn", { type: "button", onclick: () => makeDefault(name) }, icon("i-check"), "Make default") : null,
      v.default_profile !== name && others && !on ? h("button.chip-btn", { type: "button", onclick: () => deleteProfile(name) }, icon("i-trash"), "Delete") : null));
  });
  return h("div.prof-cards", { role: "radiogroup", "aria-label": "Profile" }, cards);
}

export function profileSect() {
  const { app, sect, hint } = ctx;
  loadConfig();
  const e = app.status?.engine || {};
  if (!app.profiles) return sect("Profiles", hint("Loading profiles…"));
  const v = st.view;
  const kids = [];
  if (v?.needs_reload && v.loaded) {
    kids.push(h("div.notice.sg-reload", { role: "status" }, icon("i-refresh"),
      h("p", {}, `${v.loaded_model || "The loaded model"}'s settings changed. Reload it to use them (about 30 s).`),
      h("button.btn.small.primary", { type: "button", disabled: e.state === "loading", onclick: () => app.switchProfile(v.loaded, { reload: true }) }, "Reload")));
  }
  kids.push(profileCards());
  if (e.state === "loading") {
    const secs = e.loading_since ? Math.round(Date.now() / 1000 - e.loading_since) : 0;
    kids.push(h("div.loading-row", { role: "status" }, h("span.dot", { dataset: { state: "loading" } }),
      `Loading ${e.model || "model"}${secs ? ` · ${secs} s` : ""}…`));
  }
  if (v?.can_edit) {
    kids.push(h("div.row.wrap", {}, h("button.btn.small", { type: "button", onclick: () => editProfile("", { isNew: true }) }, icon("i-plus"), "New profile")));
  }
  kids.push(hint("Switching to a different model reloads it (about 30 s for large models). Profiles that share a model switch instantly."));
  return sect("Profiles", ...kids);
}

// ---------------------------------------------------------------- models

function modelFields(name, m) {
  return [
    { id: "name", label: "Name", value: name, required: true, hint: "Lower-case letters, digits, '.', '_' or '-'. Profiles using it follow a rename." },
    ...(m.ollama ? [{ id: "ollama", label: "Ollama model", value: m.ollama, required: true, placeholder: "name:tag" }]
      : m.url ? [{ id: "url", label: "Download link (.gguf)", value: m.url, required: true, placeholder: "https://…/model.gguf" }]
      : [{ id: "repo", label: "Hugging Face repository", value: m.repo || "", required: true, placeholder: "owner/name" },
        { id: "quant", label: "File (quant)", value: m.quant || "", required: true, placeholder: "e.g. Q4_K_M", hint: "Part of the .gguf file name in that repository." }]),
    { id: "context", label: "Context (tokens)", type: "number", min: 512, max: 1048576, step: 512, value: m.context ?? "",
      hint: "How much the model can keep in mind. On a 6 GB graphics card, past ~64k usually spills into system memory and gets slow." },
    { id: "gpu_layers", label: "Layers on the graphics card", type: "number", min: 0, max: 999, step: 1, value: m.gpu_layers ?? "", hint: "99 = as many as fit. 0 = CPU only." },
    { id: "cpu_moe", label: "Keep the expert weights in system memory (MoE models)", type: "check", value: !!m.cpu_moe,
      hint: "For mixture-of-experts models on a small graphics card." },
    { id: "mmproj", label: "Vision file (mmproj)", value: m.mmproj || "", placeholder: "Empty = no image input" },
    { id: "extra_args", label: "Extra engine flags", type: "code", rows: 4, value: (m.extra_args || []).join("\n"),
      hint: "One per line, e.g. --flash-attn on the first line and on on the next. Checked against the installed engine." },
    { id: "note", label: "Note", value: m.note || "", placeholder: "Shown under profiles that use it" },
  ];
}

function modelValues(f) {
  const ctxv = f.context, gl = f.gpu_layers;
  const src = "ollama" in f ? { ollama: f.ollama.trim() } : "url" in f ? { url: f.url.trim() } : { repo: f.repo.trim(), quant: f.quant.trim() };
  return { ...src, context: ctxv === "" ? null : ctxv, gpu_layers: gl === "" ? null : gl,
    cpu_moe: f.cpu_moe ? true : null, mmproj: blankToNull(f.mmproj.trim()), extra_args: args(f.extra_args).length ? args(f.extra_args) : null,
    note: blankToNull(f.note.trim()) };
}

async function editModel(name) {
  const m = st.view.models[name] || {};
  await openEditor({
    title: `Edit model ${name}`,
    intro: "Changes apply the next time this model loads. Files on disk are never deleted.",
    fields: modelFields(name, m),
    onSave: async (f) => {
      const newName = f.name.trim();
      await act({ action: "save", kind: "models", name: newName, values: modelValues(f), rename_from: newName !== name ? name : undefined }, `Model ${newName} saved`);
      return true;
    },
  });
}

async function deleteModel(name) {
  if (!(await ask({ title: `Remove ${name} from the list?`, text: "Its section is removed from config.toml (Undo puts it back). The downloaded files stay on disk.", ok: "Remove", danger: true }))) return;
  try { await act({ action: "delete", kind: "models", name }, `${name} removed from the list`); } catch (x) { toast(x.message, { error: true }); }
}

async function download(name) {
  try { await ctx.app.api.serverAction({ action: "setup", model: name, use: false }); toast(`Downloading ${name}…`); }
  catch (x) { toast(x.message, { error: true }); }
  loadConfig(true);
}

async function addModel() {
  const { app } = ctx;
  const look = await openEditor({
    title: "Add a model",
    intro: "Paste a Hugging Face link to a GGUF model (the repository, or one .gguf file in it).",
    fields: [{ id: "link", label: "Link", required: true, placeholder: "https://huggingface.co/owner/name-GGUF" }],
    ok: "Look it up",
    onSave: async (f) => {
      const r = await app.api.configAction({ action: "hf_look", link: f.link.trim() });
      if (r.error) throw new Error(r.error);
      return r;
    },
  });
  if (!look) return;
  const quants = look.quants || [];
  await openEditor({
    title: `Add ${look.repo}`,
    intro: "Pick which file to use. Smaller files load faster and need less memory; bigger ones answer better.",
    fields: [
      { id: "quant", label: "File", type: "select", value: look.quant || quants[0]?.quant,
        options: quants.map((q) => [q.quant, `${q.label} · ${gb(q.bytes)}${q.files > 1 ? ` · ${q.files} parts` : ""}`]) },
      { id: "name", label: "Name in the app", value: look.name, required: true },
      { id: "context", label: "Context (tokens)", type: "number", min: 512, max: 1048576, step: 512, value: 8192 },
      { id: "gpu_layers", label: "Layers on the graphics card", type: "number", min: 0, max: 999, step: 1, value: 99 },
      { id: "cpu_moe", label: "Keep the expert weights in system memory (MoE models)", type: "check", value: /a\d+b|moe/i.test(look.repo) },
      { id: "mmproj", label: "Vision file", type: "select", value: "", options: [["", "None"], ...(look.mmproj || []).map((x) => [x, x])] },
      { id: "download", label: "Download it now (runs in the background)", type: "check", value: true },
    ],
    ok: "Add",
    onSave: async (f) => {
      const body = { action: "add_model", repo: look.repo, quant: f.quant, name: f.name.trim(), context: f.context, gpu_layers: f.gpu_layers,
        cpu_moe: f.cpu_moe, download: f.download };
      if (f.mmproj) body.mmproj = f.mmproj;
      const r = await act(body, `${f.name.trim()} added${f.download ? ": downloading" : ""}`);
      if (r.setup?.state === "running") watchSetup();
      return true;
    },
  });
}

function watchSetup() {
  clearTimeout(pollTimer);
  pollTimer = setTimeout(async () => {
    await loadConfig(true);
    if (st.view?.setup?.state === "running") watchSetup();
  }, 1500);
}

export function modelsSect() {
  const { sect, hint, app } = ctx;
  const v = st.view;
  if (!v) return sect("Models", hint(st.error || "Loading…"));
  if (v.error && !v.models) return sect("Models", hint(v.error));
  const can = v.can_edit;
  const job = v.setup;
  if (job?.state === "running") watchSetup();
  const rows = Object.entries(v.models).map(([name, m]) => {
    const s = v.status?.[name] || {};
    const used = s.used_by || [];
    const dl = job?.state === "running" && job.model === name;
    return h("li.sg-model", {},
      h("div.sg-model-main", {},
        h("b", {}, name, v.loaded_model === name ? h("span.tag", {}, "loaded") : null,
          s.downloaded === false ? h("span.tag.muted", {}, "not downloaded") : null, m.mmproj ? h("span.tag.muted", {}, "vision") : null),
        h("span.m", {}, sourceText(m)),
        h("span.d", {}, [m.context ? `${Math.round(m.context / 1024)}k context` : null, m.cpu_moe ? "experts in RAM" : null,
          used.length ? `used by ${used.join(", ")}` : "no profile uses it"].filter(Boolean).join(" · "))),
      can ? h("div.prof-acts", {},
        h("button.chip-btn", { type: "button", onclick: () => editModel(name) }, icon("i-edit"), "Edit"),
        s.downloaded === false && !dl ? h("button.chip-btn", { type: "button", disabled: job?.state === "running", onclick: () => download(name) }, icon("i-download"), "Download") : null,
        !used.length ? h("button.chip-btn", { type: "button", onclick: () => deleteModel(name) }, icon("i-trash"), "Remove") : null) : null,
      dl ? h("div.sg-progress", {}, ...ctx.setupProgress(job).filter(Boolean),
        h("button.btn.small", { type: "button", onclick: async () => { try { await app.api.serverAction({ action: "setup_cancel" }); } catch (x) { toast(x.message, { error: true }); } loadConfig(true); } }, icon("i-x"), "Stop")) : null);
  });
  const kids = [h("ul.plain-list.sg-models", {}, rows)];
  if (job && job.state === "error" && job.error) kids.push(h("p.hint.bad", {}, `The last download didn't finish: ${job.error}`));
  if (can) {
    kids.push(h("div.row.wrap", {},
      h("button.btn.small.primary", { type: "button", onclick: () => app.openModelsPage?.("library") }, icon("i-chip"), "Manage models: library, install, remove"),
      h("button.btn.small", { type: "button", onclick: addModel }, icon("i-plus"), "Add from a Hugging Face link"),
      v.backups?.length ? h("button.btn.small", { type: "button", title: `Back to the version from ${backupTime(v.backups[0])}`, onclick: undo }, icon("i-refresh"), "Undo last change") : null));
    kids.push(hint("Every change backs config.toml up first (data/config-backups). Model files on disk are never deleted from here: "
      + "the Models page can delete them, after you type the model's name."));
  } else {
    kids.push(hint(v.relay ? "These are the models of the PC that runs the AI. Change them on that PC."
      : "Only an admin, on this PC itself, can change models and profiles."));
  }
  return sect("Models", ...kids);
}

/** One-line summary for the folded group header. */
export function modelsSummary() {
  const e = ctx.app.status?.engine || {};
  const st2 = { ready: "loaded", loading: "loading…", stopped: "not loaded", error: "engine error" }[e.state] || "";
  return [e.profile, e.model, st2].filter(Boolean).join(" · ");
}
