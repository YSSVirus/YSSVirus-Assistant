// Model Lab: generate tests with a model (describe it / from a template / random, just a number) and manage the
// templates. Generated tests are drafts: nothing is saved until the owner picks them.

import { h, iconBtn, ask } from "../ui.js";
import { L, api, call, reload, go, field, input, num, area, select, check, btn } from "./common.js";

const MODES = [["random", "Random: just a number"], ["template", "From a template"], ["prompt", "Describe it"]];
const BOX = [["", "As the template says"], ["off", "No tools"], ["box", "Isolated box, no internet"], ["net", "Isolated box + internet"]];

const KEEP = "lab-writer"; // the AI picked last to write tests, on this device
const form = { mode: "random", count: 5, prompt: "", template: "", box: "", profile: "", temperature: 0.9 };
const picked = new Map(); // draft index -> ticked (default ticked)
let suiteName = "";
let tplDraft = null; // template being edited: {id, v}

const running = () => ["queued", "running"].includes(L.data?.gen?.state);

// ---------------------------------------------------------------- generate

export function genView() {
  const d = L.data;
  const profiles = Object.keys(d.profiles);
  if (!profiles.includes(form.profile)) form.profile = [localStorage.getItem(KEEP), d.current, profiles[0]].find((p) => p && profiles.includes(p)) || "";
  const writer = d.profiles[form.profile] || {};
  const same = profiles.filter((p) => p !== form.profile && d.profiles[p].model && d.profiles[p].model === writer.model);
  const tpls = d.templates || [];
  if (form.mode === "template" && !tpls.some((t) => t.id === form.template)) form.template = tpls[0]?.id || "";
  const redraw = () => L.draw();
  const boxFor = (v) => (v === "" ? {} : { tools: v !== "off", network: v === "net" });
  const g = d.gen;

  const formEl = h("div.lab-form", {},
    field("Which AI writes the tests", select(profiles.map((p) => [p, d.profiles[p].model ? `${p} · ${d.profiles[p].model}` : p]), form.profile,
      (x) => { form.profile = x; try { localStorage.setItem(KEEP, x); } catch { /* not kept */ } redraw(); }),
      [writer.description, `It only writes them; which AIs then take the tests is your choice in the suite. ${same.length ? `${same.join(", ")} use${same.length === 1 ? "s" : ""} the same model: tests by a different model are the fairer check.`
        : "Tests from a stronger model, or simply another one, are the fairer check."}`].filter(Boolean).join(" ")),
    field("How", select(MODES, form.mode, (x) => { form.mode = x; redraw(); }),
      { random: "Each batch takes a template from your list at random (templates with more weight come up more often).",
        template: "Every test follows the one template you pick.",
        prompt: "Write what the tests should check; the model writes them." }[form.mode]),
    form.mode === "prompt" ? field("What should the tests check?", area(form.prompt, (x) => { form.prompt = x; },
      { rows: 4, placeholder: "e.g. Questions about Python errors a beginner hits, with the exact fix in the answer" })) : null,
    form.mode === "template" ? field("Template", tpls.length
      ? select(tpls.map((t) => [t.id, t.name]), form.template, (x) => { form.template = x; redraw(); })
      : h("p.hint.bad", {}, "No templates: add one under Templates.")) : null,
    form.mode === "template" && tpls.find((t) => t.id === form.template)
      ? h("p.hint", {}, tpls.find((t) => t.id === form.template).instructions) : null,
    h("div.lab-grid2", {},
      field("How many", num(form.count, (x) => { form.count = x; }, { min: 1, max: 50, step: 1 })),
      field("Tools", select(form.mode === "prompt" ? BOX.slice(1) : BOX, form.mode === "prompt" ? (form.box || "off") : form.box,
        (x) => { form.box = x; redraw(); })),
      field("Variety (temperature)", num(form.temperature, (x) => { form.temperature = x; }, { min: 0, max: 2, step: 0.1 }))),
    form.box === "net" ? h("p.hint.warn", {}, "These tests' boxes will be able to reach the internet (never this PC or your network shares).") : null,
    !d.can_run ? h("p.hint.bad", {}, "Tests can only be generated on the PC that runs the AI.") : null,
    h("div.row", {},
      running()
        ? btn("Stop", () => call(() => api.post("/generate/stop")).then(reload).then(redraw), ".danger")
        : btn("Generate", start, ".primary", "i-flask")),
    h("p.hint", {}, "This loads the writing model if another one is loaded and puts yours back afterwards. "
      + "Nothing is saved until you pick the tests below."));

  return [h("div.lab-toolbar", {},
      iconBtn("i-left", "Back to tests", () => go({ tab: "tests" })),
      h("h3", {}, "Generate tests"),
      h("div.row", {}, btn("Templates", () => go({ tab: "tests", templates: true })))),
    formEl, g ? drafts(g) : null];

  async function start() {
    if (form.mode === "prompt" && !form.prompt.trim()) return call(() => Promise.reject(new Error("Describe what the tests should check.")));
    const body = { mode: form.mode, count: form.count, profile: form.profile, temperature: form.temperature,
      ...(form.mode === "prompt" ? boxFor(form.box || "off") : boxFor(form.box)),
      ...(form.mode === "prompt" ? { prompt: form.prompt } : {}), ...(form.mode === "template" ? { template: form.template } : {}) };
    picked.clear();
    if (await call(() => api.post("/generate", body), "Generating…")) { await reload(); redraw(); }
  }
}

function drafts(g) {
  const list = g.drafts || [];
  const on = (i) => picked.get(i) !== false;
  const n = list.filter((_, i) => on(i)).length;
  const state = running() ? `Writing… ${g.done}/${g.count}${g.profile ? ` with ${g.profile}` : ""}`
    : g.state === "error" ? "Failed" : g.state === "stopped" ? `Stopped at ${g.done}/${g.count}` : `${list.length} written${g.profile ? ` by ${g.profile}` : ""}`;
  return h("div.lab-sub", {},
    h("div.lab-job-head", {}, h("b", {}, state), running() ? null : h("span.hint", {}, `${n} picked`)),
    running() ? h("div.lab-bar", {}, h("i", { style: `width:${Math.round(100 * g.done / Math.max(1, g.count))}%` })) : null,
    g.error ? h("p.hint.bad", {}, g.error) : null,
    list.length ? h("div.lab-rows", {}, list.map((t, i) => h("div.lab-row", {},
      h("div.lab-row-head", {},
        check("", on(i), (x) => { picked.set(i, x); L.draw(); }),
        h("b", {}, t.name),
        h("span.hint", {}, [t.source?.template_name, t.tools ? (t.box.network ? "box + internet" : "box") : "no tools",
          `${t.checks.length} check(s)`].filter(Boolean).join(" · "))),
      h("p", {}, t.turns[0]),
      t.checks.length ? h("ul.lab-checks", {}, t.checks.map((c) => h("li", {},
        `${c.kind.replace(/_/g, " ")} ${c.path ? `${c.path} ` : ""}${c.value !== undefined ? JSON.stringify(c.value) : ""}`))) : null,
      t.rubric ? h("p.hint", {}, `Judge: ${t.rubric}`) : null))) : null,
    list.length && !running() ? h("div.lab-toolbar", {},
      field("Also make a suite (optional)", input(suiteName, (x) => { suiteName = x; }, { placeholder: "Suite name", maxlength: 120 })),
      h("div.row", {},
        btn("All", () => { list.forEach((_, i) => picked.set(i, true)); L.draw(); }),
        btn("None", () => { list.forEach((_, i) => picked.set(i, false)); L.draw(); }),
        btn(`Save ${n} test(s)`, () => saveDrafts(list.filter((_, i) => on(i))), ".primary", "i-check"))) : null);
}

async function saveDrafts(list) {
  if (!list.length) return;
  const ids = [];
  for (const t of list) {
    const how = t.source?.template_name ? `template "${t.source.template_name}"` : t.source?.mode || "generator";
    const values = { name: t.name, turns: t.turns, tools: t.tools, box: t.box, checks: t.checks, rubric: t.rubric,
      notes: `Generated${L.data.gen?.profile ? ` by ${L.data.gen.profile}` : ""} (${how}). Check it before trusting its checks.` };
    const r = await call(() => api.post("/tests", { values }));
    if (!r) break;
    ids.push(r.item.id);
  }
  const madeSuite = !!(ids.length && suiteName.trim());
  if (madeSuite) {
    const prof = form.profile || Object.keys(L.data.profiles)[0];
    await call(() => api.post("/suites", { values: { name: suiteName.trim(), tests: ids, variants: [{ profile: prof }], repeat: 1 } }));
  }
  await call(async () => ids.length, `Saved ${ids.length} test(s)${madeSuite ? " and the suite" : ""}`);
  suiteName = "";
  picked.clear();
  await reload();
  go({ tab: madeSuite ? "suites" : "tests" });
}

// ---------------------------------------------------------------- templates

export function templatesView() {
  if (tplDraft) return templateEditor();
  const list = L.data.templates || [];
  const total = list.reduce((s, t) => s + (t.weight || 0), 0) || 1;
  return [h("div.lab-toolbar", {},
      iconBtn("i-left", "Back to generating", () => go({ tab: "tests", gen: true })),
      h("h3", {}, "Templates"),
      h("div.row", {}, btn("New template", () => editTemplate(null), ".primary", "i-plus"))),
    h("p.hint", {}, "Kinds of test the generator can write. \"Random\" picks among these by weight (0 = never picked "
      + "at random, still usable on its own). Archive one to drop it; nothing is deleted."),
    list.length ? h("div.lab-cards", {}, list.map((t) => h("button.lab-card", { type: "button", onclick: () => editTemplate(t) },
      h("b", {}, t.name),
      h("span.hint", {}, t.instructions.slice(0, 160)),
      h("span.hint", {}, [t.tools ? (t.network ? "box + internet" : "box") : "no tools",
        `weight ${t.weight ?? 0} (${Math.round(100 * (t.weight || 0) / total)}% of random)`].join(" · ")))))
      : h("div.lab-empty", {}, h("p", {}, "No templates. Add one, or describe tests in your own words instead."))];
}

function editTemplate(t) {
  const v = t ? JSON.parse(JSON.stringify(t)) : { name: "", instructions: "", tools: false, network: false, rubric: "", weight: 1, notes: "" };
  const id = t?.id || null;
  delete v.id; delete v.updated; delete v.by;
  tplDraft = { id, v };
  go({ tab: "tests", templates: true, edit: { kind: "templates", id } });
}

function templateEditor() {
  const { v } = tplDraft;
  const redraw = () => L.draw();
  const back = () => { tplDraft = null; go({ tab: "tests", templates: true }); };
  return [h("div.lab-toolbar", {},
      iconBtn("i-left", "Back", back),
      h("h3", {}, tplDraft.id ? `Template: ${v.name}` : "New template"),
      h("div.row", {},
        btn("Save", async () => {
          if (await call(() => api.post("/templates", { id: tplDraft.id, values: v }), "Saved")) { await reload(); back(); }
        }, ".primary", "i-check"),
        tplDraft.id ? btn("Archive", async () => {
          if (!await ask({ title: "Archive this template?", text: "It leaves the list and random picks; the file stays.", ok: "Archive" })) return;
          if (await call(() => api.post("/templates/archive", { id: tplDraft.id }), "Archived")) { await reload(); back(); }
        }) : null)),
    h("div.lab-form", {},
      field("Name", input(v.name, (x) => { v.name = x; }, { maxlength: 120 })),
      field("What kind of tests", area(v.instructions, (x) => { v.instructions = x; }, { rows: 5,
        placeholder: "e.g. Small data-cleaning jobs on a CSV file in the box; name the input and output files exactly" }),
        "The model gets this as its brief. Ask for exact names and answers so the checks can verify them."),
      check("Give these tests an isolated box (files and commands)", v.tools, (x) => { v.tools = x; if (!x) v.network = false; redraw(); }),
      v.tools ? check("Internet in the box", v.network, (x) => { v.network = x; redraw(); }) : null,
      v.network ? h("p.hint.warn", {}, "Generated tests from this template will be able to reach the internet.") : null,
      field("Rubric for the AI judge (used when a test doesn't bring its own)", area(v.rubric, (x) => { v.rubric = x; }, { rows: 2 })),
      field("Weight for random picks (0-10)", num(v.weight, (x) => { v.weight = x; }, { min: 0, max: 10, step: 1 })),
      field("Notes", area(v.notes, (x) => { v.notes = x; }, { rows: 2 })))];
}

export const genBusy = running;
