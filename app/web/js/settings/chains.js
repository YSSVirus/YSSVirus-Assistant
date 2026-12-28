// Settings → Chains and helpers: chains of AI steps (list and editor), whether the assistant may call other AIs, and
// the prompt helper. Only what is saved: steps.js runs chains, improve.js improves prompts. Server: /api/chains
// (chains.py; everyone who can chat reads it, admins change it). The editor is a pop-up outside the drawer, and works
// on its own copy, so the drawer redrawing on every status poll never touches what is being typed.
import { h, icon, toast, ask, uid } from "../ui.js";
import { openEditor, field } from "../editor.js";
import { openTemplates } from "../templates.js";
import { limitWords, NO_LIMITS } from "../steps.js";

export const MAX_STEPS = 12;
export const MAX_TEXT = 8000;
const SWAP = "about 30 seconds";
const READY = ["plan-code-security", "code-security", "plan-do"]; // chains.READY_IDS
const RETRY = 15000;

let ctx; // {app, sect, hint, refresh}
const st = { page: null, loading: false, at: 0, error: "", open: {} };
let queue = Promise.resolve(); // changes go one after the other, each from the version the one before it left

export function initChains(c) { ctx = c; st.page = null; st.error = ""; st.at = 0; }

function setPage(p) {
  st.page = p;
  st.error = "";
  st.at = Date.now();
  ctx.app.chainsInfo = p; // for the chat (steps.js, improve.js)
  ctx.app.chainsChanged?.(p);
}

export async function loadChains(force = false) {
  if (st.loading || (!force && Date.now() - st.at < RETRY)) return;
  st.loading = true;
  try { setPage(await ctx.app.api.chains()); }
  catch (x) { st.error = x.status === 404 ? "The PC that runs the AI has an older version of the assistant, without chains." : x.message; }
  st.loading = false;
  st.at = Date.now();
  ctx.refresh();
}

/** One change. make(page) builds the body at its turn. Throws with the server's reason; after a clash with another
 *  device the page already holds the current state. */
function send(make) {
  const run = queue.then(async () => {
    try {
      setPage(await ctx.app.api.chainsAction({ version: st.page.version, ...make(st.page) }));
      await ctx.app.loadTools?.(); // the chain names and allowed AIs are in the tool list
    } catch (x) {
      if (x.code === "stale" && x.info?.current) setPage(x.info.current);
      throw x;
    } finally { ctx.refresh(); }
    return st.page;
  });
  queue = run.catch(() => {});
  return run;
}

async function act(make, okText) {
  try { await send(make); if (okText) toast(okText); return true; }
  catch (x) { toast(x.message, { error: true, ms: 8000 }); return false; }
}

// ---------------------------------------------------------------- what a chain needs (pure)

/** Everything worth knowing about each step before it runs: {stepId: [{warn, text}]} and how many times the model
 *  changes. profs = GET /api/profiles; start = the profile the chat starts with. */
export function stepNotes(steps, profs, start) {
  const notes = {}, P = profs?.profiles || {}, M = profs?.models || {};
  let swaps = 0;
  const key = (p) => (P[p] ? JSON.stringify([P[p].model, P[p].loras || []]) : null);
  let loaded = key(start);
  const works = [];
  for (const s of steps) {
    const list = notes[s.id] = [];
    const name = s.profile || start;
    if (s.profile && profs && !P[s.profile]) list.push({ warn: true, text: `There is no profile called "${s.profile}" on this PC, so this step can't run.` });
    else if (P[name]) {
      if (M[P[name].model] && !M[P[name].model].downloaded) {
        list.push({ warn: true, text: `The model of "${name}" isn't downloaded, so this step can't run. Download it under Models & profiles.` });
      }
      if (s.on) {
        const k = key(name);
        if (loaded !== null && k !== loaded) {
          swaps++;
          list.push({ warn: false, text: `Changes the model here (to ${P[name].model}${P[name].loras?.length ? " with its fine-tunes" : ""}): ${SWAP}.` });
        }
        loaded = k;
      }
    }
    if (s.kind === "check" && s.found === "fix" && s.on) {
      const fixer = s.fixer ? works.find((w) => w.id === s.fixer) : works.filter((w) => w.on).at(-1);
      if (!fixer) list.push({ warn: true, text: "No work step that is on comes before this check, so nothing can fix what it finds." });
      else if (!fixer.on) list.push({ warn: true, text: `"${fixer.name}" should fix what this check finds, but that step is off.` });
    }
    if (s.kind === "work") works.push(s);
  }
  return { notes, swaps };
}

/** A name nobody uses yet: "X (copy)", "X (copy 2)"… within the length limit. */
export function copyName(name, taken) {
  const used = new Set(taken.map((n) => n.toLowerCase()));
  for (let n = 1; ; n++) {
    const tail = n === 1 ? " (copy)" : ` (copy ${n})`;
    const out = name.slice(0, 60 - tail.length).trimEnd() + tail;
    if (!used.has(out.toLowerCase())) return out;
  }
}

const newStep = (over = {}) => ({ id: uid("s"), name: "", on: true, kind: "work", profile: "", instructions: "", tools: "all",
  gets: { request: true, plan: false, previous: true }, pause: false, found: "fix", rounds: 0, minutes: 0, fixer: "", ...over });

/** After adding, moving or deleting: a check can only name a work step that still comes before it. */
export function mendFixers(steps) {
  steps.forEach((s, i) => { if (s.fixer && !steps.slice(0, i).some((w) => w.id === s.fixer && w.kind === "work")) s.fixer = ""; });
  return steps;
}

const startProfile = () => ctx.app.chat?.profile || ctx.app.status?.engine?.profile || ctx.app.profiles?.default || "";
const TOOLS = [["all", "Everything the chat may do (asks as usual)"], ["read", "Only look at things"], ["none", "No tools"]];
const TOOL_WORD = { all: "all tools", read: "read only", none: "no tools" };
const FOUND = [["fix", "Have it fixed, then check again"], ["report", "Only report it"], ["ask", "Ask me each time"]];

function toggle(on, label, onChange, disabled = false) {
  return h("button.sw", { type: "button", role: "switch", "aria-checked": String(!!on), "aria-label": label, title: label, disabled,
    onclick: () => onChange(!on) }, h("span"));
}

const noteList = (list) => (list.length ? h("ul.ch-notes", {}, list.map((n) => h("li", { class: n.warn ? "warn" : "" }, icon(n.warn ? "i-warn" : "i-refresh"), n.text))) : null);

function profileOptions(value, first) {
  const { profiles = {}, models = {} } = ctx.app.profiles || {};
  const out = [["", first], ...Object.entries(profiles).map(([n, p]) =>
    [n, `${n}${models[p.model]?.downloaded === false ? " (model not downloaded)" : ""}`])];
  if (value && !profiles[value]) out.push([value, `${value} (not on this PC)`]);
  return out;
}

// ---------------------------------------------------------------- the editor

/** The steps part of the editor: draws `draft.steps` and writes every key press straight back into it. */
function stepsEditor(draft, open, readOnly) {
  const box = h("div.ch-steps");
  const bind = (s, spec, set, redraw = false) => {
    const el = field({ ...spec, id: `${s.id}-${spec.id}` });
    const inp = el.querySelector("input,select,textarea");
    inp.disabled = readOnly;
    const read = () => { set(spec.type === "check" ? inp.checked : spec.type === "number" ? (inp.value.trim() === "" ? null : Number(inp.value)) : inp.value); };
    inp.addEventListener("input", read);
    inp.addEventListener("change", () => { read(); if (redraw) draw(); });
    return el;
  };
  const move = (i, by) => { const [s] = draft.steps.splice(i, 1); draft.steps.splice(i + by, 0, s); mendFixers(draft.steps); draw(); };
  const small = (name, label, id, fn, disabled = false, cls = "") => h("button.icon-btn", { type: "button", id, "aria-label": label, title: label, disabled, onclick: fn }, icon(name, cls));

  function card(s, i, notes) {
    const isOpen = readOnly || !!open[s.id];
    const label = s.name || `Step ${i + 1}`;
    const works = draft.steps.slice(0, i).filter((w) => w.kind === "work");
    const count = h("small", {});
    const counted = () => { count.textContent = `${s.instructions.length.toLocaleString("en")} of ${MAX_TEXT.toLocaleString("en")} characters`; count.classList.toggle("bad", s.instructions.length > MAX_TEXT); };
    counted();
    const text = bind(s, { id: "text", label: "Instructions", type: "textarea", rows: 7, value: s.instructions,
      placeholder: s.kind === "check" ? "What should it look for?" : "What should this step do?" }, (v) => { s.instructions = v; counted(); });
    text.append(count);
    if (!readOnly) text.append(h("button.btn.small.ch-tpl", { type: "button", onclick: () => openTemplates(ctx.app, { title: "Pick a role for this step", pick: (t) => { s.instructions = t; draw(); } }) }, "Use a template"));
    const title = h("b", {}, label);
    return h("li", { class: s.on ? "ch-step" : "ch-step off", dataset: { step: s.id } },
      h("div.ch-head", {},
        toggle(s.on, `${label} ${s.on ? "on" : "off"}`, (v) => { s.on = v; draw(); }, readOnly),
        h("button.ch-name", { type: "button", id: `ch-open-${s.id}`, "aria-expanded": String(isOpen), disabled: readOnly,
          onclick: () => { open[s.id] = !isOpen; draw(); } },
        title, h("small", {}, `${i + 1}. ${s.kind === "check" ? "checks" : "works"} · ${TOOL_WORD[s.tools]}`), readOnly ? null : icon("i-down", isOpen ? "up" : "")),
        // which AI does it: always in sight, not only in an opened step
        h("select.ch-ai", { id: `ed-${s.id}-profile`, "aria-label": `Which AI does ${label}`, title: "Which AI does this step", disabled: readOnly,
          onchange: (e) => { s.profile = e.target.value; draw(); } },
        profileOptions(s.profile, "The chat's own AI").map(([v, t]) => h("option", { value: v, selected: v === s.profile }, t))),
        readOnly ? null : h("div.ch-btns", {},
          small("i-down", `Move ${label} up`, `ch-up-${s.id}`, () => move(i, -1), i === 0, "up"),
          small("i-down", `Move ${label} down`, `ch-down-${s.id}`, () => move(i, 1), i === draft.steps.length - 1),
          small("i-copy", `Copy ${label}`, `ch-copy-${s.id}`, () => {
            const c = { ...structuredClone(s), id: uid("s"), name: `${s.name.slice(0, 33)} (copy)` };
            draft.steps.splice(i + 1, 0, c); mendFixers(draft.steps); open[c.id] = true; draw();
          }, draft.steps.length >= MAX_STEPS),
          small("i-trash", `Delete ${label}`, `ch-del-${s.id}`, () => { draft.steps.splice(i, 1); mendFixers(draft.steps); draw(); }, draft.steps.length === 1))),
      noteList(notes),
      isOpen ? h("div.ch-body", {},
        bind(s, { id: "name", label: "Name", value: s.name, placeholder: "e.g. Plan" }, (v) => { s.name = v; title.textContent = v || `Step ${i + 1}`; }),
        bind(s, { id: "kind", label: "What it is", type: "select", value: s.kind, options: [["work", "It does work"], ["check", "It checks the work before it"]] },
          (v) => { s.kind = v; if (v === "check" && !works.length) s.found = "report"; mendFixers(draft.steps); }, true),
        text,
        bind(s, { id: "tools", label: "What it may do", type: "select", value: s.tools, options: TOOLS }, (v) => { s.tools = v; }, true),
        h("fieldset.ch-gets", {}, h("legend", {}, "What it gets to read"),
          bind(s, { id: "g-request", label: "Your request", type: "check", value: s.gets.request }, (v) => { s.gets.request = v; }),
          bind(s, { id: "g-plan", label: "The plan (the first step's result)", type: "check", value: s.gets.plan }, (v) => { s.gets.plan = v; }),
          bind(s, { id: "g-previous", label: "The result of the step before it", type: "check", value: s.gets.previous }, (v) => { s.gets.previous = v; })),
        s.kind === "check" ? bind(s, { id: "found", label: "When it finds something", type: "select", value: s.found, options: FOUND }, (v) => { s.found = v; }, true) : null,
        s.kind === "check" && s.found !== "report" ? bind(s, { id: "fixer", label: "Who fixes it", type: "select", value: s.fixer,
          options: [["", "The nearest work step before it"], ...works.map((w) => [w.id, w.name || `Step ${draft.steps.indexOf(w) + 1}`])] }, (v) => { s.fixer = v; }, true) : null,
        s.kind === "check" && s.found !== "report" ? bind(s, { id: "rounds", label: "Stop after this many rounds", type: "number", min: 0, max: 100, step: 1, value: s.rounds || "", placeholder: "no limit",
          hint: "It always stops when the check is clean or finds exactly the same things again." }, (v) => { s.rounds = v || 0; }) : null,
        bind(s, { id: "minutes", label: "Time limit for this step, in minutes", type: "number", min: 0, max: 1440, step: 1, value: s.minutes || "",
          placeholder: "same as the chain", hint: "Only its own work counts, not loading a model or waiting for you." }, (v) => { s.minutes = v || 0; }),
        bind(s, { id: "pause", label: "Wait for my OK after this step", type: "check", value: s.pause }, (v) => { s.pause = v; })) : null);
  }

  function draw() {
    const dlg = box.closest("dialog"), top = dlg?.scrollTop, active = document.activeElement?.id;
    const { notes, swaps } = stepNotes(draft.steps, ctx.app.profiles, startProfile());
    box.replaceChildren(...[
      h("ol.ch-list", {}, draft.steps.map((s, i) => card(s, i, notes[s.id]))),
      readOnly ? null : h("button.btn.small", { type: "button", id: "ch-add", disabled: draft.steps.length >= MAX_STEPS,
        onclick: () => { const s = newStep(); draft.steps.push(s); open[s.id] = true; draw(); box.querySelector(`#ed-${s.id}-name`)?.focus(); } }, icon("i-plus"), "Add a step"),
      draft.steps.length >= MAX_STEPS ? h("p.hint", {}, `A chain can have ${MAX_STEPS} steps.`) : null,
      h("p.hint", { role: "status" }, swapText(swaps)),
    ].filter(Boolean));
    if (dlg) dlg.scrollTop = top;
    if (active && box.querySelector(`[id="${active}"]`)) box.querySelector(`[id="${active}"]`).focus({ preventScroll: true });
  }
  draw();
  return box;
}

/** The chain's own limits: empty means none. Writes straight into `draft.limits`. */
function limitsEditor(draft, readOnly) {
  const l = draft.limits = { ...NO_LIMITS, ...draft.limits };
  const num = (key, label, max, placeholder, hint) => {
    const el = field({ id: `chain-${key}`, label, type: "number", min: 0, max, step: 1, value: l[key] === NO_LIMITS[key] ? "" : l[key], placeholder, hint });
    const inp = el.querySelector("input");
    inp.disabled = readOnly;
    inp.addEventListener("input", () => { l[key] = inp.value.trim() === "" ? NO_LIMITS[key] : Number(inp.value); });
    return el;
  };
  return h("fieldset.ch-gets.ch-limits", {}, h("legend", {}, "Limits (none unless you set them)"),
    num("minutes", "Time limit for each step, in minutes", 1440, "no limit", "A step that takes longer is stopped. Half a result is never handed on."),
    num("retries", "Try again by itself, this many times", 100, "no limit", "When a step runs out of time or fails. 0 = never, it asks you at once. It also asks when trying again can't help."),
    num("wait", "Wait before trying again, in seconds", 86400, "30"),
    num("repeats", "Repeats in the whole chain, at most", 1000, "no limit", "Every fix with its new check, and every try by itself, counts as one."));
}

const FIRST = [["chat", "As the chat is set"], ["on", "Always"], ["off", "Never"]];
/** Does the prompt helper come before the first step? Writes straight into `draft.improve`. */
function firstEditor(draft, readOnly) {
  const el = field({ id: "chain-improve", label: "Improve my message before the first step", type: "select", value: draft.improve, options: FIRST,
    hint: "The prompt helper expands your message first. Which AI does that, and its instructions, are under “Improve my prompt” in these settings. Choose Never when a step of this chain already does it." });
  const sel = el.querySelector("select");
  sel.disabled = readOnly;
  sel.addEventListener("change", () => { draft.improve = sel.value; });
  return el;
}

const swapText = (n) => (n ? `The model changes ${n === 1 ? "once" : `${n} times`} in this chain when the chat starts with "${startProfile()}": ${SWAP} each, plus reading its text from the start.`
  : `The model doesn't change in this chain when the chat starts with "${startProfile()}".`);

/** Open the editor on a chain ({} = a new one). Resolves to true when it was saved. */
export async function editChain(chain = null) {
  const readOnly = !st.page?.can_edit;
  const draft = structuredClone(chain || { id: "", name: "", on: true, steps: [newStep()] });
  limitsEditor(draft, true); // fills in what an older chain doesn't have, so that isn't a change
  draft.improve ||= "chat";
  const before = JSON.stringify(draft);
  const open = chain ? {} : { [draft.steps[0].id]: true };
  for (;;) {
    const name = field({ id: "chain-name", label: "Name", value: draft.name, placeholder: "e.g. Write and check" });
    const inp = name.querySelector("input");
    inp.disabled = readOnly;
    inp.addEventListener("input", () => { draft.name = inp.value; });
    const saved = await openEditor({
      title: readOnly ? draft.name : chain ? `Edit ${chain.name}` : "New chain", ok: readOnly ? "Close" : "Save",
      intro: "The steps run from top to bottom. Pick the AI for each step on its line; open a step by its name to change the rest. Each one starts fresh and sees only what you let it read.",
      extra: h("div.ch-editor", {}, name, firstEditor(draft, readOnly), stepsEditor(draft, open, readOnly), limitsEditor(draft, readOnly)),
      onSave: async () => {
        if (readOnly) return true;
        if (!draft.name.trim()) throw new Error("Give the chain a name.");
        const i = draft.steps.findIndex((s) => !s.name.trim());
        if (i >= 0) throw new Error(`Give step ${i + 1} a name.`);
        try { await send(() => ({ action: "save", chain: draft })); }
        catch (x) {
          if (x.code === "stale") throw new Error("Chains were changed on another device in the meantime. Your text is still here: press Save again to keep yours, or Cancel to see theirs.");
          throw x;
        }
        toast("Chain saved");
        return true;
      },
    });
    if (saved || readOnly) return !!saved;
    if (JSON.stringify(draft) === before) return false;
    if (await ask({ title: "Throw away your changes?", text: "This chain has changes you haven't saved.", ok: "Throw away", cancel: "Keep editing", danger: true })) return false;
  }
}

// ---------------------------------------------------------------- the sections

function chainRow(c, p) {
  const can = p.can_edit;
  const { notes, swaps } = stepNotes(c.steps, ctx.app.profiles, startProfile());
  const bad = c.steps.filter((s) => s.on).flatMap((s) => notes[s.id].filter((n) => n.warn).map((n) => ({ warn: true, text: `${s.name}: ${n.text}` })));
  if (!c.steps.some((s) => s.on)) bad.push({ warn: true, text: "Every step is off, so this chain does nothing." });
  const open = !!st.open[c.id];
  return h("li", { class: c.on ? "" : "off" },
    h("div.sg-trow", {},
      toggle(c.on, `${c.name} ${c.on ? "on" : "off"}`, (v) => act((now) => ({ action: "save", chain: { ...(now.chains.find((x) => x.id === c.id) || c), on: v } }), v ? "Chain on" : "Chain off"), !can),
      h("button.sg-tname", { type: "button", id: `ch-row-${c.id}`, "aria-expanded": String(open), onclick: () => { st.open[c.id] = !open; ctx.refresh(); } },
        h("b", {}, c.name), c.ready ? h("span.tag.muted", {}, "ready-made") : null, bad.length ? h("span.tag.warn", {}, "needs a look") : null)),
    open ? h("div.sg-tdetail", {},
      c.improve === "on" || c.improve === "off" ? h("p.hint", {}, c.improve === "on" ? "Your message is always improved first." : "Your message is never improved first.") : null,
      h("ol.ch-flow", {}, c.steps.map((s) => h("li", { class: s.on ? "" : "off" }, h("b", {}, s.name),
        ` ${s.profile || "the chat's own AI"} · ${s.kind === "check" ? "checks" : "works"} · ${TOOL_WORD[s.tools]}${s.pause ? " · waits for your OK" : ""}${s.on ? "" : " · off"}`))),
      noteList(bad),
      h("p.hint", {}, swapText(swaps)),
      h("p.hint", {}, limitWords(c) ? `Limits: ${limitWords(c)}.` : "No limits: it goes on until it is done."),
      h("div.row.wrap", {},
        h("button.chip-btn", { type: "button", onclick: () => editChain(c) }, icon(can ? "i-edit" : "i-info"), can ? "Edit" : "See the steps"),
        can ? h("button.chip-btn", { type: "button", onclick: () => act((now) => ({ action: "save",
          chain: { ...c, id: "", name: copyName(c.name, now.chains.map((x) => x.name)) } }), "Copied") }, icon("i-copy"), "Copy") : null,
        can && c.ready ? h("button.chip-btn", { type: "button", onclick: async () => {
          if (await ask({ title: `Put ${c.name} back as it came?`, text: "Your changes to this chain are replaced. The old version stays in the backup.", ok: "Put back", danger: true })) act(() => ({ action: "restore_ready", id: c.id }), "Back as it came");
        } }, icon("i-refresh"), "Reset") : null,
        can ? h("button.chip-btn", { type: "button", onclick: async () => {
          if (await ask({ title: `Delete ${c.name}?`, text: "A copy stays in data/chain-backups on the PC that runs the AI." + (c.ready ? " You can bring a ready-made chain back here." : ""), ok: "Delete", danger: true })) act(() => ({ action: "delete", id: c.id }), "Deleted");
        } }, icon("i-trash"), "Delete") : null)) : null);
}

function listSect(p) {
  const missing = READY.some((id) => !p.chains.some((c) => c.id === id));
  return ctx.sect("Chains",
    p.notice ? h("div.notice", { role: "alert" }, icon("i-warn"), h("p", {}, p.notice)) : null,
    ctx.hint("A chain passes one job through several AIs, one after the other: for example one plans, one writes and one checks."),
    p.can_edit ? null : ctx.hint("You can use these chains and look at their steps. Only an admin can change them, because everyone here shares them."),
    p.chains.length ? h("ul.sg-tools", {}, p.chains.map((c) => chainRow(c, p))) : ctx.hint("No chains yet."),
    p.can_edit ? h("div.row.wrap.ch-add", {},
      h("button.btn.small.primary", { type: "button", onclick: () => editChain() }, icon("i-plus"), "Make a chain"),
      missing ? h("button.btn.small", { type: "button", onclick: () => act(() => ({ action: "restore_ready" }), "The ready-made chains are back") }, icon("i-refresh"), "Bring back the ready-made ones") : null) : null);
}

const line = (label, text, control) => h("div.ch-line", {}, h("div", {}, h("b", {}, label), text ? h("small", {}, text) : null), control);
const pick = (id, label, options, value, onPick, disabled) => h("select", { id, "aria-label": label, disabled, onchange: (e) => onPick(e.target.value) },
  options.map(([v, t]) => h("option", { value: v, selected: String(v) === String(value) }, t)));
const problemsOf = (p, part) => noteList((p.problems || []).filter((x) => x[part]).map((x) => ({ warn: true, text: x.text })));

function callsSect(p) {
  const c = p.calls, can = p.can_edit;
  const set = (over, text) => act((now) => ({ action: "calls", calls: { ...now.calls, ...over(now.calls) } }), text);
  const { profiles = {}, models = {} } = ctx.app.profiles || {};
  const names = [...new Set([...Object.keys(profiles), ...c.profiles])];
  const counts = [...new Set([1, 2, 3, 5, 8, 12, 20, 30, 50, c.max])].sort((a, b) => a - b);
  return ctx.sect("Let the AI call other AIs",
    line("Calling other AIs", "When you ask for it, for example \"have max plan this and code write it\", the AI can hand work to other profiles and run chains, and use sub-agents where a chat has them on. Off: it can't, and nothing is added to your chats.",
      toggle(c.on, "Calling other AIs", (v) => set(() => ({ on: v }), v ? "The AI may call other AIs" : "Off"), !can)),
    ...(c.on ? [
      line("Sub-agents in new chats", "New chats start with Use sub-agents on: the AI may hand parts of a job to helpers with a fresh memory by itself, also while planning. Each chat can switch it in the Big jobs menu beside the message box.",
        toggle(!!c.default, "Sub-agents in new chats", (v) => set(() => ({ default: v }), v ? "New chats start with sub-agents" : "New chats start without sub-agents"), !can)),
      line("Which AIs it may call", null, pick("ch-which", "Which AIs it may call", [["all", "All of them"], ["some", "Only some"]], c.profiles.length ? "some" : "all",
        (v) => set(() => ({ profiles: v === "all" ? [] : names.filter((n) => profiles[n]) })), !can)),
      c.profiles.length ? h("div.ch-ticks", {}, names.map((n) => h("label.ed-check", {},
        h("input", { type: "checkbox", id: `ch-p-${n}`, checked: c.profiles.includes(n), disabled: !can || (c.profiles.length === 1 && c.profiles.includes(n)),
          onchange: (e) => { const on = e.target.checked; set((now) => ({ profiles: on ? [...now.profiles, n] : now.profiles.filter((x) => x !== n) })); } }),
        h("span", {}, n, !profiles[n] ? " (not on this PC)" : models[profiles[n].model]?.downloaded === false ? " (model not downloaded)" : "")))) : null,
      problemsOf(p, "calls"),
      line("Calls in one answer", "At most this many, so it can't keep going by itself. A called AI can't call others.",
        pick("ch-max", "Calls in one answer", counts.map((n) => [n, String(n)]), c.max, (v) => set(() => ({ max: Number(v) })), !can)),
      line("Load the first model again at the end", `After a call or chain that changed the model, go back to the one the chat started with (${SWAP}).`,
        toggle(c.reload, "Load the first model again at the end", (v) => set(() => ({ reload: v })), !can)),
    ].filter(Boolean) : [
      line("Load the first model again at the end", `After a chain that changed the model, go back to the one the chat started with (${SWAP}).`,
        toggle(c.reload, "Load the first model again at the end", (v) => set(() => ({ reload: v })), !can))]));
}

function improveSect(p) {
  const m = p.improve, can = p.can_edit;
  const set = (over, text) => act((now) => ({ action: "improve", improve: { ...now.improve, ...over } }), text);
  const { profiles } = ctx.app.profiles || {};
  const swap = m.profile && stepNotes([newStep({ id: "x", profile: m.profile })], ctx.app.profiles, startProfile()).swaps;
  return ctx.sect("Improve my prompt",
    ctx.hint("An AI turns your message into a longer, more detailed prompt before the main AI gets it. Your own words always stay in the chat."),
    line("Use it in new chats", "Each chat can still switch it on or off.", toggle(m.new_chats, "Use it in new chats", (v) => set({ new_chats: v }), !can)),
    line("Before sending", null, pick("ch-mode", "Before sending", [["show", "Show me the new version first"], ["straight", "Send it straight away"]], m.mode, (v) => set({ mode: v }), !can)),
    line("Which AI writes it", swap ? `This changes the model before and after each message: ${SWAP} each time.` : null,
      pick("ch-improver", "Which AI writes it", profileOptions(m.profile, "The one that is loaded"), m.profile, (v) => set({ profile: v }), !can || !profiles)),
    problemsOf(p, "improve"),
    line("Its instructions", m.instructions ? "Your own instructions" : "The built-in instructions",
      h("button.btn.small", { type: "button", onclick: () => editInstructions(m, can) }, can ? "Change" : "See")));
}

async function editInstructions(m, can) {
  let text = m.instructions;
  for (;;) {
    const box = field({ id: "improve-text", label: "Instructions for the AI that improves your prompt", type: "textarea", rows: 12, value: text,
      hint: "Empty = the built-in instructions." });
    const inp = box.querySelector("textarea");
    inp.readOnly = !can;
    inp.addEventListener("input", () => { text = inp.value; });
    const saved = await openEditor({ title: "Improve my prompt", ok: can ? "Save" : "Close", extra: box,
      onSave: async () => {
        if (!can) return true;
        if (text.length > MAX_TEXT) throw new Error(`That is ${text.length.toLocaleString("en")} characters; at most ${MAX_TEXT.toLocaleString("en")} fit.`);
        await send((now) => ({ action: "improve", improve: { ...now.improve, instructions: text.trim() ? text : "" } }));
        toast("Instructions saved");
        return true;
      } });
    if (saved || !can || text === m.instructions) return;
    if (await ask({ title: "Throw away your changes?", text: "These instructions have changes you haven't saved.", ok: "Throw away", cancel: "Keep editing", danger: true })) return;
  }
}

/** The group's sections, for settings.js. */
export function chainSects() {
  if (!st.page) { loadChains(); return [() => ctx.sect("Chains", ctx.hint(st.error || "Loading…"))]; }
  const p = st.page;
  return [
    () => (st.error ? ctx.sect("Not up to date", h("p.hint.bad", {}, `${st.error} This is what it was before.`)) : null),
    () => listSect(p), () => callsSect(p), () => improveSect(p)];
}

export function chainsSummary() {
  const p = st.page;
  if (!p) return "";
  const on = p.chains.filter((c) => c.on).length;
  return `${on} ${on === 1 ? "chain" : "chains"} on · calling other AIs ${p.calls.on ? "on" : "off"}`;
}
