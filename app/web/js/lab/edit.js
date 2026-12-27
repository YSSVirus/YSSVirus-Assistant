// Model Lab editors: tests (what to ask, the box, how to check), suites (tests × variants × repeats) and profile
// presets (pre-messages and context blocks, versioned), plus starting a run.

import { h, iconBtn, ask, askForm, toast } from "../ui.js";
import { L, api, call, reload, go, field, input, num, area, select, check, btn, when, many, nameEl, fold, opens, pct, CATS } from "./common.js";
import { openRun, variantBits } from "./lab.js";
import { genView, templatesView } from "./gen.js";
import { openEditor } from "../editor.js";
import { runSize, tickChoices, ticked, variantResources } from "./res.js";

const CHECKS = [["contains", "The answer contains"], ["not_contains", "The answer doesn't contain"], ["number", "The final answer is the number"],
  ["choice", "The final answer is the letter"], ["file_exists", "It made the file"], ["file_contains", "A file it made contains"],
  ["script", "This command works afterwards"], ["max_seconds", "It took at most (seconds)"], ["tool_called", "It used the tool"], ["tool_not_called", "It never used the tool"],
  ["max_rounds", "It took at most (rounds of actions)"], ["max_tokens", "It wrote at most (tokens)"], ["regex", "The answer matches a pattern (regex)"]];
const NEEDS = { contains: ["value"], not_contains: ["value"], regex: ["value"], file_exists: ["path"],
  file_contains: ["path", "value"], script: ["value"], number: ["value"], choice: ["value"], tool_called: ["value"], tool_not_called: ["value"],
  max_rounds: ["n"], max_seconds: ["n"], max_tokens: ["n"] };
const TOOL_NAMES = ["run_command", "read_file", "write_file", "append_file", "edit_file", "list_dir", "delete_path", "web_search", "fetch_page"];

let draft = null; // the item being edited: {kind, id, v}

export function startEdit(kind, item) {
  const blank = kind === "tests"
    ? { name: "", turns: [""], tools: false, box: { network: false, image: "", memory: "", cpus: null, timeout: 900, max_rounds: 100, files: [] },
      checks: [], rubric: "", notes: "" }
    : { name: "", tests: [], variants: [{ profile: Object.keys(L.data.profiles)[0] || "chat" }], repeat: 1, fresh: true,
      judge: { on: false, profile: "" }, notes: "" };
  const v = item ? JSON.parse(JSON.stringify(item)) : blank;
  delete v.id; delete v.updated; delete v.by;
  draft = { kind, id: item?.id || null, v };
  go({ tab: kind, edit: { kind, id: draft.id } });
}

/** Save this test and run just this one: a test set of its own is made for it once, and used again after that. */
async function saveAndRun() {
  const t = await saveDraft();
  if (!t) return;
  let s = L.data.suites.find((x) => x.tests.length === 1 && x.tests[0] === t.id);
  if (!s) {
    const now = L.app.status?.engine?.profile, names = Object.keys(L.data.profiles);
    const r = await call(() => api.post("/suites", { id: null, values: { name: `Only: ${t.name}`.slice(0, 120), tests: [t.id], variants: [{ profile: names.includes(now) ? now : names[0] }],
      repeat: 1, fresh: true, judge: { on: false, profile: "" }, notes: "" } }));
    if (!r?.item) return;
    s = r.item;
    await reload();
  }
  draft = null;
  go({ tab: "tests" });
  startRunDialog(s.id);
}

async function saveDraft() {
  const v = draft.v;
  const values = draft.kind === "tests" ? { ...v, turns: v.turns.map((t) => t.trim()).filter(Boolean) } : v;
  const r = await call(() => api.post(`/${draft.kind}`, { id: draft.id, values }), "Saved");
  if (!r) return null;
  await reload();
  draft.id = r.item.id;
  return r.item;
}

function editorHead(title) {
  return h("div.lab-toolbar", {},
    iconBtn("i-left", "Back", () => { draft = null; go({ tab: L.view.tab }); }),
    h("h3", {}, title),
    h("div.row", {},
      draft.kind === "tests" && L.data.can_run ? btn("Save and run…", saveAndRun, "", "i-send") : null,
      btn("Save", async () => { if (await saveDraft()) { const k = draft.kind; draft = null; go({ tab: k }); } }, ".primary", "i-check"),
      draft.id ? btn("Archive", async () => {
        if (!await ask({ title: "Archive this?", text: "It disappears from the lists; the file stays on the PC and old runs keep their copy.", ok: "Archive" })) return;
        if (await call(() => api.post(`/${draft.kind}/archive`, { id: draft.id }), "Archived")) { await reload(); const k = draft.kind; draft = null; go({ tab: k }); }
      }) : null));
}

// ---------------------------------------------------------------- tests

export function testsTab() {
  if (L.view.edit?.kind === "tests" && draft?.kind === "tests") return testEditor();
  if (L.view.templates) return templatesView();
  if (L.view.gen) return genView();
  const list = L.data.tests;
  return [h("div.lab-toolbar", {}, h("h3", {}, "Tests"), h("div.row", {},
      btn("Templates", () => go({ tab: "tests", templates: true })),
      btn("Let the AI write some", () => go({ tab: "tests", gen: true }), "", "i-flask"),
      btn("New test", () => startEdit("tests"), ".primary", "i-plus"))),
    h("p.hint", {}, "One test is one task: what to ask, and how the answer is checked. Click one to change it."),
    ...(list.length ? testList(list) : [h("div.lab-empty", {}, h("p", {}, "No tests yet."))])];
}

const find = { q: "", cat: "" };
const catOf = (t) => t.category || "own";
const catName = (c) => (c === "own" ? "Your own" : CATS[c] || c);

function byCategory(list) {
  const order = ["own", ...Object.keys(CATS)], at = (t) => { const i = order.indexOf(catOf(t)); return i < 0 ? 999 : i; };
  return [...list].sort((a, b) => at(a) - at(b) || a.name.localeCompare(b.name));
}

/** All tests as one list, sorted by category, with a search. Typing redraws only the rows, so the field keeps the focus. */
function testList(list) {
  const all = byCategory(list);
  const cats = [...new Set(all.map(catOf))];
  if (!cats.includes(find.cat)) find.cat = "";
  const body = h("tbody"), count = h("span.hint", { role: "status" });
  const fill = () => {
    const q = find.q.trim().toLowerCase();
    const shown = all.filter((t) => (!find.cat || catOf(t) === find.cat) && (!q || `${t.name} ${t.turns.join(" ")}`.toLowerCase().includes(q)));
    count.textContent = shown.length === all.length ? many(all.length, "test") : `${shown.length} of ${many(all.length, "test")}`;
    body.replaceChildren(...(shown.length ? shown.map((t) => h("tr", opens(() => startEdit("tests", t)),
      h("td", {}, h("b", {}, t.name), h("div.hint.lab-line", {}, t.turns[0].slice(0, 200))),
      h("td.lab-nowrap", {}, catName(catOf(t))),
      h("td.lab-nowrap.lab-wide", {}, t.tools ? `Files and commands${t.box.network ? ", internet" : ""}` : "Words only"),
      h("td.lab-nowrap.lab-wide", {}, [t.checks.length ? many(t.checks.length, "check") : "", t.rubric ? "judge" : ""].filter(Boolean).join(" + ") || "you")))
      : [h("tr", {}, h("td", { colspan: 4 }, h("span.hint", {}, "Nothing matches.")))]));
  };
  fill();
  return [h("div.lab-find", {},
    input(find.q, (x) => { find.q = x; fill(); }, { type: "search", placeholder: "Search tests", "aria-label": "Search tests" }),
    select([["", "All categories"], ...cats.map((c) => [c, catName(c)])], find.cat, (x) => { find.cat = x; fill(); }, { "aria-label": "Category" }), count),
  h("div.lab-tablewrap", {}, h("table.lab-table.click.lab-list", {},
    h("thead", {}, h("tr", {}, h("th", {}, "Test"), h("th", {}, "Category"), h("th.lab-wide", {}, "May use"), h("th.lab-wide", {}, "Checked by"))), body))];
}

function testEditor() {
  const v = draft.v;
  const b = v.box;
  const redraw = () => L.draw();
  const turns = v.turns.map((t, i) => h("div.lab-listrow", {},
    field(v.turns.length > 1 ? `Message ${i + 1}` : "What to ask", area(t, (x) => { v.turns[i] = x; }, { rows: 4 })),
    v.turns.length > 1 ? iconBtn("i-x", "Remove this message", () => { v.turns.splice(i, 1); redraw(); }) : null));
  const files = b.files.map((f, i) => h("div.lab-listrow", {},
    h("div.grow", {}, field("Path in /work", input(f.path, (x) => { f.path = x; }, { placeholder: "data/input.csv" })),
      field("Content", area(f.content, (x) => { f.content = x; }, { rows: 3 }))),
    iconBtn("i-x", "Remove this file", () => { b.files.splice(i, 1); redraw(); })));
  const checks = v.checks.map((c, i) => {
    const need = NEEDS[c.kind] || [];
    if (c.kind === "script" && String(c.value).includes("\n")) {   // a program: one line can't hold it
      return h("div.lab-listrow", {}, h("details.grow", {}, h("summary", {}, `Program in the box: ${c.label || "must succeed"}`),
        area(c.value, (x) => { c.value = x; }, { rows: 14, "aria-label": "Program" })),
      iconBtn("i-x", "Remove this check", () => { v.checks.splice(i, 1); redraw(); }));
    }
    return h("div.lab-listrow.check", {},
      select(CHECKS, c.kind, (k) => { c.kind = k; redraw(); }, { "aria-label": "Kind of check" }),
      need.includes("path") ? input(c.path, (x) => { c.path = x; }, { placeholder: "/work/out.txt", "aria-label": "Path" }) : null,
      need.includes("value") && c.kind.startsWith("tool")
        ? select(TOOL_NAMES.map((n) => [n, n]), c.value || "run_command", (x) => { c.value = x; }, { "aria-label": "Tool" })
        : need.includes("value") ? input(c.value, (x) => { c.value = x; }, { placeholder: c.kind === "script" ? "test -s out.txt" : "text", "aria-label": "Value" }) : null,
      need.includes("n") ? num(c.value, (x) => { c.value = x; }, { "aria-label": "Number", min: 0 }) : null,
      c.kind === "number" ? num(c.tol, (x) => { c.tol = x; }, { "aria-label": "Allowed difference", min: 0, placeholder: "± 0" }) : null,
      ["contains", "not_contains"].includes(c.kind) ? check("match case", c.case, (x) => { c.case = x; }) : null,
      iconBtn("i-x", "Remove this check", () => { v.checks.splice(i, 1); redraw(); }));
  });
  return [editorHead(draft.id ? "Change a test" : "New test"),
    h("div.lab-form", {},
      field("Name", input(v.name, (x) => { v.name = x; }, { maxlength: 120, placeholder: "For example: Sort a shopping list" })),
      ...turns,
      h("div.row", {}, btn("Add a follow-up message", () => { v.turns.push(""); redraw(); }, "", "i-plus")),
      h("h4", {}, "When is the answer right?", h("span.hint", {}, checks.length > 1 ? "all of these must be true" : "")),
      checks.length ? null : h("p.hint", {}, "Nothing is checked yet: you read the answers and judge them yourself."), ...checks,
      h("div.row", {}, btn("Add a check", () => { v.checks.push({ kind: "contains", value: "" }); redraw(); }, "", "i-plus")),
      h("h4", {}, "What may it use?"),
      check("Files and commands, in a sealed-off box of its own (never this PC)", v.tools, (x) => { v.tools = x; redraw(); }),
      v.tools ? fold("test:box", "The box", [files.length ? many(files.length, "file") : "empty", b.network ? (b.sites?.length ? `only ${b.sites.join(", ")}` : "internet") : "no internet", `${b.timeout ?? 900} s at most`].join(" · "),
        h("h4", {}, "Files it starts with"), ...files,
        h("div.row", {}, btn("Add a file", () => { b.files.push({ path: "", content: "" }); redraw(); }, "", "i-plus")),
        h("h4", {}, "Limits"),
        check("Internet in the box", b.network, (x) => { b.network = x; redraw(); }),
        b.network ? h("p.hint.warn", {}, "It reaches public websites through a filter, never this PC or anything on your home network. Name the websites the task needs, or it may look the answer up.") : null,
        b.network ? field("Only these websites (empty = any)", input((b.sites || []).join(", "), (x) => { b.sites = x.split(/[,\s]+/).filter(Boolean); }, { placeholder: "For example: wikipedia.org, python.org" })) : null,
        h("div.lab-grid2", {},
          field("Time limit (s)", num(b.timeout, (x) => { b.timeout = x; }, { min: 5 })),
          field("Most rounds of actions", num(b.max_rounds, (x) => { b.max_rounds = x; }, { min: 1, max: 1000 })),
          field("Memory", input(b.memory, (x) => { b.memory = x; }, { placeholder: "1g" })),
          field("CPUs", num(b.cpus, (x) => { b.cpus = x; }, { min: 0.1, placeholder: "2" })),
          field("Docker image", input(b.image, (x) => { b.image = x; }, { placeholder: L.data.image })))) : null,
      fold("test:more", "Marked by another AI, and notes", v.rubric ? "has marking instructions" : "optional",
        field("What makes a good answer?", area(v.rubric, (x) => { v.rubric = x; }, { rows: 3, placeholder: "An AI reads this and gives 1 to 10, when the test set has one chosen." })),
        field("Notes for yourself", area(v.notes, (x) => { v.notes = x; }, { rows: 2 }))))];
}

// ---------------------------------------------------------------- suites

/** "100% passed", or "60% to 100% passed" when the variants differ. */
function passed(list) {
  const rates = list.map((x) => x.pass_rate).filter((x) => x !== null && x !== undefined);
  if (!rates.length) return "done";
  const low = pct(Math.min(...rates)), high = pct(Math.max(...rates));
  return `${low === high ? low : `${low} to ${high}`} passed`;
}

export function suitesTab() {
  if (L.view.edit?.kind === "suites" && draft?.kind === "suites") return suiteEditor();
  const list = L.data.suites;
  return [h("div.lab-toolbar", {}, h("h3", {}, "Test sets"),
    h("div.row", {}, L.data.tests.length ? btn("New test set", () => startEdit("suites"), ".primary", "i-plus") : null)),
  h("p.hint", {}, "Which tests to run together, and on what: one profile, or several to compare. The Benchmark page makes these for you."),
  list.length ? h("div.lab-tablewrap", {}, h("table.lab-table.click.lab-list", {},
    h("thead", {}, h("tr", {}, h("th", {}, "Test set"), h("th", {}, "Size"), h("th.lab-wide", {}, "Runs on"), h("th.lab-wide", {}, "Last run"), h("th", {}, ""))),
    h("tbody", {}, list.map((s) => {
      const last = L.data.runs.find((r) => r.suite_id === s.id);
      return h("tr", opens(() => startEdit("suites", s)),
        h("td", {}, nameEl(s.name)),
        h("td.lab-nowrap", {}, many(s.tests.length, "test"), s.repeat > 1 ? h("div.hint", {}, `${s.repeat} times each`) : null),
        h("td.lab-wide", {}, s.variants.map((v) => v.label).join(", "), s.judge?.on ? h("div.hint", {}, `judged by ${s.judge.profile}`) : null),
        h("td.lab-nowrap.lab-wide", {}, last ? [when(last.started || last.created), h("div.hint", {}, last.state === "done"
          ? passed(last.summary || []) : last.state)] : h("span.hint", {}, "never")),
        h("td.lab-do", {}, h("div.row", {}, btn("Edit", () => startEdit("suites", s)),
          L.data.can_run ? btn("Run", () => startRunDialog(s.id), ".primary") : null)));
    }))))
    : h("div.lab-empty", {}, h("p", {}, L.data.tests.length ? "No test sets yet." : "Make a test first."))];
}
function suiteEditor() {
  const v = draft.v;
  const redraw = () => L.draw();
  const profiles = Object.keys(L.data.profiles).map((p) => [p, p]);
  const groups = new Map();
  for (const t of byCategory(L.data.tests)) groups.set(catOf(t), [...(groups.get(catOf(t)) || []), t]);
  const tests = [...groups].map(([cat, list]) => {
    const on = list.filter((t) => v.tests.includes(t.id)).length;
    const all = (x) => { const ids = list.map((t) => t.id); v.tests = [...v.tests.filter((i) => !ids.includes(i)), ...(x ? ids : [])]; redraw(); };
    return fold(`pick:${cat}`, catName(cat), `${on} of ${list.length}`,
      h("div.row", {}, on < list.length ? btn("All", () => all(true)) : null, on ? btn("None", () => all(false)) : null),
      h("div.lab-checklist", {}, list.map((t) => check(t.name, v.tests.includes(t.id), (x) => {
        v.tests = x ? [...v.tests, t.id] : v.tests.filter((i) => i !== t.id);
        redraw();
      }))));
  });
  const variants = v.variants.map((x, i) => {
    const p = L.data.profiles[x.profile] || {};
    const extra = variantBits(x).split(" · ").slice(1);
    return h("div.lab-variant", {},
      h("div.lab-variant-head", {}, h("b", {}, x.label || x.profile),
        iconBtn("i-copy", "Copy this one", () => { v.variants.splice(i + 1, 0, { ...JSON.parse(JSON.stringify(x)), label: "" }); redraw(); }),
        v.variants.length > 1 ? iconBtn("i-x", "Remove this one", () => { v.variants.splice(i, 1); redraw(); }) : null),
      h("div.lab-grid2", {},
        field("Profile", select(profiles, x.profile, (y) => { x.profile = y; redraw(); })),
        field("Name in the results", input(x.label, (y) => { x.label = y; }, { placeholder: "made from the settings" }))),
      fold(`variant:${i}`, "Change its settings", extra.join(" · ") || "as in the profile", h("div.lab-grid2", {},
        field("Temperature", num(x.temperature, (y) => { x.temperature = y ?? undefined; }, { min: 0, max: 5, placeholder: String(p.temperature ?? "") })),
        field("Top p", num(x.top_p, (y) => { x.top_p = y ?? undefined; }, { min: 0, max: 1, placeholder: String(p.top_p ?? "") })),
        field("Max tokens", num(x.max_tokens, (y) => { x.max_tokens = y ?? undefined; }, { min: 1, placeholder: "no limit" })),
        field("Seed", num(x.seed, (y) => { x.seed = y ?? undefined; }, { min: 0, placeholder: "random" })),
        field("Preset version", num(x.preset_version, (y) => { x.preset_version = y ?? undefined; }, { min: 0, placeholder: "newest" })),
        field("Thinking", select([["", "as the model does"], ["on", "on"], ["off", "off"]], x.thinking === undefined ? "" : x.thinking ? "on" : "off",
          (y) => { if (y === "") delete x.thinking; else x.thinking = y === "on"; })),
        field("When its memory fills up", select([["", "as in chats"], ["off", "send everything"]], x.memory === false ? "off" : "",
          (y) => { if (y) x.memory = false; else delete x.memory; })),
        (p.loras || []).length ? field(`LoRA strengths (${p.loras.map((l) => l.file).join(", ")})`,
          input((x.loras || []).join(", "), (y) => { x.loras = y.trim() ? y.split(/[,\s]+/).filter(Boolean).map(Number) : undefined; }, { placeholder: p.loras.map((l) => l.scale).join(", ") })) : null,
        variantResources(x, redraw)[0]),
      variantResources(x, redraw)[1],
      check("Its own system prompt", x.system !== undefined, (y) => { if (y) x.system = p.system || ""; else delete x.system; redraw(); }),
      x.system !== undefined ? area(x.system, (y) => { x.system = y; }, { rows: 4, "aria-label": "System prompt" }) : null,
      check("No files or commands", x.tools === false, (y) => { if (y) x.tools = false; else delete x.tools; })));
  });
  return [editorHead(draft.id ? "Change a test set" : "New test set"),
    h("div.lab-form", {},
      field("Name", input(v.name, (x) => { v.name = x; }, { maxlength: 120 })),
      h("h4", {}, "Tests", h("span.hint", {}, `${many(v.tests.length, "test")} chosen`)), h("div.lab-foldlist", {}, tests),
      h("h4", {}, "Run them on", h("span.hint", {}, "add a second one to compare")), ...variants,
      h("div.row", {}, btn("Add another", () => { v.variants.push({ profile: v.variants.at(-1)?.profile || profiles[0]?.[0] }); redraw(); }, "", "i-plus")),
      h("h4", {}, "How to run"),
      h("div.lab-grid2", {},
        field("Tries per test", num(v.repeat, (x) => { v.repeat = x || 1; }, { min: 1, max: 100 })),
        field("Another AI gives marks", select([["", "no"], ...profiles], v.judge?.on ? v.judge.profile : "", (x) => { v.judge = { on: !!x, profile: x }; }))),
      check("Every try starts from scratch. Off: they continue the same conversation.", v.fresh, (x) => { v.fresh = x; }),
      h("p.hint", {}, "Another profile means the model is loaded again (never counted in a test's time). The model you had is loaded again at the end."),
      field("Notes", area(v.notes, (x) => { v.notes = x; }, { rows: 2 })))];
}

// ---------------------------------------------------------------- starting a run

/** Which tests, how often, and with which resource settings. `suiteId`: chosen already; `run`: run this one again. */
export async function startRunDialog(suiteId, run = null) {
  if (!L.data.can_run) { toast("Runs start only on the PC that runs the AI.", { error: true }); return; }
  const suites = L.data.suites;
  const again = run ? `run:${run.id}` : "";
  const st = { what: again || suiteId || suites[0]?.id, repeat: null, ticks: new Set(), own: false, values: {} };
  const box = h("div.ed-body");
  const label = (x) => {
    const twin = suites.filter((y) => y.name === x.name).length > 1 || /^Benchmark/.test(x.name);
    return `${x.name}${twin ? ` (${x.variants.map((v) => v.label || v.profile).join(", ")})` : ""}`;
  };
  const suite = () => (st.what === again && run ? run.plan.suite : suites.find((s) => s.id === st.what));
  const draw = () => {
    const s = suite(), size = runSize(s, st.repeat, ticked(st)), at = document.activeElement?.getAttribute("aria-label");
    const size_ = h("p.hint", { role: "status" });
    const say = (x) => { size_.textContent = `${many(x.cells, "answer")} to get, ${x.loads === 1 ? "one model load" : `about ${x.loads} model loads`}. Chats keep working; the model you have now is loaded again at the end.`; };
    say(size);
    box.replaceChildren(...[
      ed("What to run", select([...(run ? [[again, `${run.plan.suite.name}, exactly as in this run`]] : []),
        ...suites.map((x) => [x.id, run && x.id === run.plan.suite.id ? `${x.name}, as the test set is now` : label(x)])], st.what,
      (x) => { st.what = x; draw(); }, { "aria-label": "What to run" })),
      ed("Tries per test", num(st.repeat, (x) => { st.repeat = x; say(runSize(s, x, ticked(st))); }, { min: 1, max: 100, step: 1, placeholder: String(s.repeat), "aria-label": "Tries per test" })),
      L.data.resources ? fold("start:resources", "Compare PC power settings", ticked(st).length ? `${ticked(st).length} ticked` : "optional",
        h("p.hint", {}, "Everything runs once with each ticked setting, so you can see what speed it brings. Nothing ticked: as saved."), tickChoices(st, draw)) : null,
      size_].filter(Boolean));
    if (at) [...box.querySelectorAll("[aria-label]")].find((x) => x.getAttribute("aria-label") === at)?.focus();
  };
  draw();
  const r = await openEditor({ title: "Run tests", fields: [box], ok: "Start", wide: false, onSave: () => {
    const res = ticked(st);
    return api.post("/runs", { ...(st.what === again && run ? { rerun: run.id } : { suite: st.what }), repeat: st.repeat, ...(res.length ? { resources: res } : {}) });
  } });
  await started(r);
}

const ed = (label, inner, hint) => h("div.ed-field", {}, h("label", {}, label), inner, hint ? h("small", {}, hint) : null);

async function started(r) {
  if (r?.run) { toast(`Started: ${many(r.run.total, "answer")} to get`); await reload(); openRun(r.run.id); }
}

async function start(id, repeat, variants) {
  await started(await call(() => api.post("/runs", { suite: id, repeat, variants })));
}

// ---------------------------------------------------------------- profiles (presets)

const prof = { name: "", doc: null, draft: null, loading: false };

export function profilesTab() {
  const names = Object.keys(L.data.profiles);
  if (!prof.name || !names.includes(prof.name)) prof.name = names[0] || "";
  if (prof.name && (!prof.doc || prof.doc.profile !== prof.name) && !prof.loading) loadPreset();
  const p = L.data.profiles[prof.name] || {};
  const head = [h("div.lab-toolbar", {}, h("h3", {}, "Profile extras"),
    h("label.lab-inline", {}, "Profile ", select(names.map((n) => [n, n]), prof.name, (x) => { prof.name = x; prof.doc = null; prof.draft = null; L.draw(); }))),
  h("p.hint", {}, "Example messages and background text that every chat with a profile starts with. Chats use the newest version; tests can pick any. "
    + "Model, temperature and the system prompt itself live in Settings → Models & profiles."),
  h("div.lab-profile", {}, h("b", {}, prof.name), h("div.hint", {}, `${p.model} · temperature ${p.temperature ?? "–"} · top p ${p.top_p ?? "–"}`
    + `${(p.loras || []).length ? ` · LoRA ${p.loras.map((l) => `${l.file} ${l.scale}`).join(", ")}` : ""}`),
  h("details", {}, h("summary", {}, "System prompt"), h("pre.lab-pre", {}, p.system || "(none)")))];
  if (!prof.doc) return [...head, h("p.hint", {}, "Loading…")];
  const d = prof.draft;
  const redraw = () => L.draw();
  const can = L.data.can_edit_presets;
  const pre = d.pre_messages.map((m, i) => h("div.lab-listrow.lab-pm", {},
    select([["user", "User"], ["assistant", "Assistant"]], m.role, (x) => { m.role = x; }, { "aria-label": "Who says it", disabled: !can }),
    area(m.content, (x) => { m.content = x; }, { rows: 2, "aria-label": `Pre-message ${i + 1}`, disabled: !can }),
    can ? h("div.lab-move", {},
      i ? iconBtn("i-down", "Move up", () => { d.pre_messages.splice(i - 1, 0, d.pre_messages.splice(i, 1)[0]); redraw(); }, { dataset: { up: "" } }) : null,
      iconBtn("i-x", "Remove", () => { d.pre_messages.splice(i, 1); redraw(); })) : null));
  const ctx = d.context.map((c, i) => h("div.lab-listrow.lab-ctx", {},
    h("div.grow", {}, input(c.title, (x) => { c.title = x; }, { placeholder: "Title (optional)", "aria-label": "Title", disabled: !can }),
      area(c.text, (x) => { c.text = x; }, { rows: 4, "aria-label": `Context block ${i + 1}`, disabled: !can }),
      check("On", c.on !== false, (x) => { c.on = x; })),
    can ? iconBtn("i-x", "Remove", () => { d.context.splice(i, 1); redraw(); }) : null));
  const versions = [...prof.doc.versions].reverse().map((v) => h("li", {},
    h("b", {}, `v${v.v}`), h("span.hint", {}, ` ${when(v.at)}${v.by ? ` · ${v.by}` : ""}${v.note ? ` · ${v.note}` : ""} · `
      + `${v.pre_messages.length} pre-message(s), ${v.context.length} context block(s)`),
    h("div.row", {},
      btn("Load into editor", () => { prof.draft = JSON.parse(JSON.stringify(v)); redraw(); }),
      can && v.v !== prof.doc.versions.at(-1)?.v ? btn("Restore", async () => {
        if (await call(() => api.post("/preset", { profile: prof.name, restore: v.v }), `Restored as a new version`)) { prof.doc = null; L.draw(); }
      }) : null)));
  const newest = prof.doc.versions.at(-1);
  return [...head,
    can ? null : h("p.hint", {}, "Presets change only on the PC that runs the AI; here you can look."),
    h("div.lab-form", {},
      h("div.lab-sub", {}, h("h4", {}, "Pre-messages"), h("p.hint", {}, pre.length ? "Sent before every chat, in this order." : "None yet. Example exchanges sent before every chat, in order."), ...pre,
      can ? h("div.row", {}, btn("Add a pre-message", () => { d.pre_messages.push({ role: d.pre_messages.at(-1)?.role === "user" ? "assistant" : "user", content: "" }); redraw(); }, "", "i-plus")) : null),
      h("div.lab-sub", {}, h("h4", {}, "Context blocks"), h("p.hint", {}, ctx.length ? "Added to the system prompt." : "None yet. Text added to the system prompt."), ...ctx,
      can ? h("div.row", {}, btn("Add a context block", () => { d.context.push({ title: "", text: "", on: true }); redraw(); }, "", "i-plus")) : null),
      field("Notes", area(d.notes, (x) => { d.notes = x; }, { rows: 2, disabled: !can })),
      can ? h("div.row", {},
        btn("Save as a new version", async () => {
          const f = await askForm({ title: "Save preset", text: "Chats with this profile use it from the next message on.", ok: "Save", fields: [{ id: "note", label: "What changed (optional)" }] });
          if (!f) return;
          const r = await call(() => api.post("/preset", { profile: prof.name, values: d, note: f.note }), "Saved");
          if (r) { prof.doc = null; L.draw(); }
        }, ".primary", "i-check"),
        newest && L.data.suites.length && L.data.can_run ? btn("Test this change", () => testChange(newest)) : null) : null),
    h("h4", {}, "Versions"),
    prof.doc.versions.length ? h("ol.lab-versions", {}, versions) : h("p.hint", {}, "No preset saved yet: this profile sends only its system prompt.")];
}

async function loadPreset() {
  prof.loading = true;
  const doc = await call(() => api.get(`/preset?profile=${encodeURIComponent(prof.name)}`));
  prof.loading = false;
  if (!doc) return;
  prof.doc = doc;
  const last = doc.versions.at(-1) || { pre_messages: [], context: [], notes: "" };
  prof.draft = JSON.parse(JSON.stringify({ pre_messages: last.pre_messages, context: last.context, notes: last.notes }));
  L.draw();
}

/** Run a suite with the newest preset version against the one before it (two variants of this profile). */
async function testChange(newest) {
  const suites = L.data.suites;
  const prev = prof.doc.versions.length > 1 ? prof.doc.versions.at(-2).v : 0;
  const f = await askForm({ title: `Test preset v${newest.v} against v${prev}`,
    text: `Runs a suite with two variants of ${prof.name}: preset v${prev} and v${newest.v}. Suites: ${suites.map((s, i) => `${i + 1} = ${s.name}`).join(", ")}`,
    ok: "Start", fields: [{ id: "n", label: "Suite number" }] });
  if (!f) return;
  const s = suites[Number(f.n) - 1];
  if (!s) { toast("No suite with that number.", { error: true }); return; }
  const variants = [{ profile: prof.name, preset_version: prev, label: `${prof.name} preset v${prev}` },
    { profile: prof.name, preset_version: newest.v, label: `${prof.name} preset v${newest.v}` }];
  await start(s.id, null, variants);
}
