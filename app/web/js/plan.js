// Planning together (v70): the AI only looks, asks questions and proposes a plan in phases; the person answers, changes the
// plan, and starts it. A started plan runs as a chain (steps.js), one phase after another, each with a fresh memory.
// This file: what the AI is told, reading its questions and plans, their cards, and turning a plan into steps.
// chat.js sends the messages. Nothing the AI writes starts anything: only the person's click on Start does.
import { h, icon, iconBtn } from "./ui.js";

export const MAX_PHASES = 60; // a guard against a runaway list, not a limit on how big a plan may be

/** What the AI is told while planning. `memory`: tokens one phase has; `subagents`: it may send sub-agents to look. The same
 *  for the whole plan, so nothing is read twice. */
export const planHint = (memory, subagents = false) => `You are planning together with the person. Nothing is carried out yet: you may look at things (read files, search), `
  + `but you change nothing and you don't write the finished work here. Work like this:
1. Look first. Anything you can find out yourself with your tools, find out instead of asking.${subagents ? `
   To look through a lot (many files, a long file, several options), hand the looking to sub-agents with ask_model: one task each, several at once in tasks, tools read. Only their short reports come back, so your memory stays free for the plan.` : ""}
2. Ask what only the person can decide: goal, scope, what must not change, preferences, how to know it is finished. Ask as many rounds as the job needs, at most 6 questions a time, the most important first. Offer likely answers. Never ask what they already answered.
3. When you know enough, or they tell you to go ahead, write the plan. When they ask for a change, send the whole plan again with the change in it.

End every reply with exactly one block, and nothing after it. Before it, a few short sentences in plain words: what you found and why you ask or plan it this way. Don't repeat the block's content there.

To ask:
\`\`\`questions
{"questions": [{"q": "The question", "why": "what depends on it, in a few words", "options": ["likely answer", "another"], "many": false}]}
\`\`\`
"many": true when several options can be right together.

To propose the plan:
\`\`\`plan
{"goal": "what will exist at the end", "decided": ["what was decided or assumed"], "phases": [{"name": "Short name", "do": "exactly what to do, with files, names and numbers", "done": "how to check that this phase is finished"}], "risks": ["what could go wrong and what then"]}
\`\`\`
Each phase is carried out by an AI that knows only the plan and the reports of the phases before it, and has room for about ${memory} tokens of reading and writing. So write everything it needs into the phase, and split big work into as many phases as it takes. Put them in the order they must happen. Each one ends with something that can be checked. The block must be valid JSON: inside it write a line break as \\n.

The person is waiting, so think briefly: only settle what to ask, or which phases there are and in what order (a line each). Never draft questions, phases or details in your thoughts; write them once, straight into the block.`;

// ---------------------------------------------------------------- reading what the AI wrote

const OPEN = /^[ \t]*```[ \t]*(questions|plan|json)[ \t]*$/gim;
const str = (v, max = 6000) => (typeof v === "string" ? v : v == null || typeof v === "object" ? "" : String(v)).trim().slice(0, max);
const list = (v, max = 40) => (Array.isArray(v) ? v : typeof v === "string" && v.trim() ? [v] : []).map((x) => str(x, 1000)).filter(Boolean).slice(0, max);

/** JSON as models write it: also with real line breaks inside a text, or a comma too many. null when it can't be read. */
export function looseJson(text) {
  try { return JSON.parse(text); } catch { /* mended below */ }
  let out = "", inText = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (inText && c === "\\") { out += c + (text[++i] ?? ""); continue; }
    if (c === '"') inText = !inText;
    if (inText && c === "\n") { out += "\\n"; continue; }
    if (inText && c === "\r") continue;
    if (inText && c === "\t") { out += "\\t"; continue; }
    if (!inText && c === "," && /^\s*[\]}]/.test(text.slice(i + 1))) continue;
    out += c;
  }
  try { return JSON.parse(out); } catch { return null; }
}

/** Where the block of a planning reply starts: {at, from, kind}, or null while there is none. The last one counts. */
function opening(text) {
  let hit = null;
  for (const m of String(text || "").matchAll(OPEN)) {
    const from = m.index + m[0].length, kind = m[1].toLowerCase();
    if (kind !== "json" || /^\s*\{\s*("(questions|goal|phases)"|$)/.test(text.slice(from))) hit = { at: m.index, from, kind };
  }
  return hit;
}

export const cleanPlan = (v) => ({ goal: str(v?.goal), decided: list(v?.decided), risks: list(v?.risks),
  phases: (Array.isArray(v?.phases) ? v.phases : []).map((p) => (typeof p === "string" ? { name: p } : p || {}))
    .map((p) => ({ name: str(p.name, 80), do: str(p.do, 20000), done: str(p.done, 6000), ...(str(p.profile, 80) ? { profile: str(p.profile, 80) } : {}) }))
    .filter((p) => p.name || p.do).map((p, i) => ({ ...p, name: p.name || `Phase ${i + 1}` })).slice(0, MAX_PHASES) });

/**
 * A planning reply in parts: {text (the words before the block), kind: "questions" | "plan" | "", data, broken}.
 * broken: there is a block, but it can't be read (while it is being written it isn't whole yet either).
 */
export function readReply(content) {
  const all = String(content || ""), o = opening(all);
  if (!o) return { text: all, kind: "", data: null, broken: false };
  const text = all.slice(0, o.at).trimEnd();
  const rest = all.slice(o.from), end = rest.lastIndexOf("}");
  const v = end < 0 ? null : looseJson(rest.slice(0, end + 1));
  if (Array.isArray(v?.questions)) {
    const qs = v.questions.map((q) => (typeof q === "string" ? { q } : q || {}))
      .map((q) => ({ q: str(q.q || q.question, 1000), why: str(q.why, 500), options: list(q.options, 12), many: q.many === true })).filter((q) => q.q).slice(0, 20);
    if (qs.length) return { text, kind: "questions", data: qs, broken: false };
  } else if (v && Array.isArray(v.phases)) {
    const plan = cleanPlan(v);
    if (plan.phases.length) return { text, kind: "plan", data: plan, broken: false };
  }
  return { text, kind: o.kind === "json" ? "" : o.kind, data: null, broken: true };
}

/** While it is being written: the words, and a line that says how far the block is. */
export function writingReply(content) {
  const o = opening(content);
  if (!o) return { text: content, line: "" };
  const part = content.slice(o.from), n = (part.match(/"(name|q)"\s*:/g) || []).length;
  const what = /"(phases|goal)"/.test(part) || o.kind === "plan" ? "plan" : "questions";
  return { text: content.slice(0, o.at).trimEnd(), line: what === "plan" ? `Writing the plan${n ? ` · phase ${n}` : ""}` : `Writing its questions${n ? ` · ${n} so far` : ""}` };
}

// ---------------------------------------------------------------- words for the AI

/** The plan as text: what the AI and every phase read. */
export function planText(p) {
  const part = (t, l) => (l.length ? [`${t}:\n${l.map((x) => `- ${x}`).join("\n")}`] : []);
  return [`Goal: ${p.goal || "(see the phases)"}`, ...part("Decided", p.decided),
    ...p.phases.map((x, i) => [`Phase ${i + 1}: ${x.name}`, x.do, x.done ? `Finished when: ${x.done}` : ""].filter(Boolean).join("\n")),
    ...part("Watch out for", p.risks)].join("\n\n");
}

/** The person's answers as a message. answers: [{pick: [text], text}], note: anything else they wrote. */
export function answerText(questions, answers = [], note = "") {
  const lines = questions.map((q, i) => {
    const a = answers[i] || {}, said = [...(a.pick || []), str(a.text)].filter(Boolean).join("; ");
    return `${i + 1}. ${q.q}\n   ${said || "You decide, and say what you chose."}`;
  });
  return [`My answers:\n\n${lines.join("\n")}`, str(note)].filter(Boolean).join("\n\n");
}

export const NOW_TEXT = "That's enough to go on. Write the plan now; decide what is still open yourself and list it under “decided”.";
export const AGAIN_TEXT = "The block at the end of your last reply couldn't be read. Send the same thing again as valid JSON in one block, as described.";

/** What the person asks for: their changed plan first (when they changed it), then their words. */
export const changeText = (plan, edited, words) => [edited ? `I changed the plan myself. This is how it is now; keep my changes:\n\n${planText(plan)}` : "",
  str(words) ? `${edited ? "Also change this" : "Change the plan like this"}: ${str(words)}` : "Check it once more and send it again whole."].filter(Boolean).join("\n\n");

/** A planning reply as a person reads it (copy, read aloud). */
export function plainReply(content) {
  const r = readReply(content);
  return [r.text, r.kind === "plan" && r.data ? planText(r.data) : r.data ? r.data.map((q, i) => `${i + 1}. ${q.q}${q.options.length ? ` (${q.options.join(" / ")})` : ""}`).join("\n") : ""].filter(Boolean).join("\n\n");
}

// ---------------------------------------------------------------- a plan as steps

const phaseWords = (i, n) => `Carry out phase ${i + 1} of the plan in the message below, and only that one. The other phases are other AIs' work: earlier ones are finished, later ones come after you.
Really do the work with your tools; don't only describe it. Then check it yourself against “Finished when”, and put right what isn't.
End with a report for the next phase: what you did, how you checked it, every file with its full path, what you decided, and what is still open. If something in the plan turned out to be wrong, say so plainly.`
  + (i === n - 1 ? " This is the last phase: also say in a few sentences for the person what now exists and how to use it." : "");
const checkWords = (i) => `Check phase ${i + 1} of the plan in the message below, and only that one: look at the files and results themselves, not only at the report. `
  + "Judge it by its “Finished when” and by what the phase says to do. Report only what is really missing or wrong, not what later phases will do.";

/** after: "go" (straight on), "check" (another look at each phase, problems are fixed), "ask" (the person says go on). */
export function planChain(run) {
  const { plan, after } = run, n = plan.phases.length;
  const base = { on: true, tools: "all", rounds: 0, fixer: "", found: "fix", gets: { request: true, plan: false, previous: false, all: true } };
  return { id: "", name: run.name || "the plan", phases: true,
    steps: plan.phases.flatMap((p, i) => [
      { ...base, id: `p${i + 1}`, name: p.name, kind: "work", profile: p.profile || "", instructions: phaseWords(i, n), pause: after === "ask",
        ...(run.subagents ? { subagents: true } : {}) },
      ...(after === "check" ? [{ ...base, id: `c${i + 1}`, name: `Check: ${p.name}`, kind: "check", profile: p.profile || "", instructions: checkWords(i), tools: "read", pause: false }] : [])]) };
}

/** What of a started plan is finished, from the answer it ran in: [{step, content, files, check}], in order. A check counts
 *  only when it really came to an end: nothing found, or it gave up on what is left. */
export function finished(chain, records, filesOf) {
  const out = [];
  for (const st of chain.steps) {
    const mine = (records || []).filter((s) => s.step === st.id), s = mine.findLast((x) => x.state === "done");
    if (!s) break; // everything after it builds on this one
    if (st.kind === "check" && !(s.check?.state === "clean" || s.check?.note)) break;
    out.push({ step: st.id, content: s.content || "", files: [...new Set(mine.flatMap(filesOf))], ...(s.check ? { check: s.check } : {}) });
  }
  return out;
}

// ---------------------------------------------------------------- the cards

const area = (value, label, rows, oninput, extra = {}) => {
  const t = h("textarea", { "aria-label": label, rows, spellcheck: "true", ...extra });
  t.value = value;
  t.addEventListener("input", () => oninput(t.value));
  return t;
};
const btn = (label, onclick, cls = "") => h(`button.btn.small${cls}`, { type: "button", onclick }, label);

/**
 * The card under a planning reply. m: the reply (m.planEdit keeps what the person typed or changed), r: readReply(m.content).
 * act: null when it is over (a later message is there), else {save(), send(text), start(plan, after), profiles: [name]}.
 */
export function planCard(m, r, act) {
  if (r.broken) {
    return h("div.plan-card", {}, h("p.plan-note", {}, icon("i-warn"), h("span", {}, act ? "The AI's questions or plan can't be read." : "This one couldn't be read.")),
      act ? h("div.plan-btns", {}, btn("Ask it to write it again", () => act.send(AGAIN_TEXT), ".primary")) : null);
  }
  return r.kind === "questions" ? questionCard(m, r.data, act) : r.kind === "plan" ? phaseCard(m, r.data, act) : null;
}

function questionCard(m, qs, act) {
  if (!act) {
    return h("div.plan-card.over", {}, h("div.plan-head", {}, h("b", {}, qs.length === 1 ? "1 question" : `${qs.length} questions`)),
      h("ol.plan-qs", {}, qs.map((q) => h("li", {}, q.q))));
  }
  const E = m.planEdit?.answers ? m.planEdit : (m.planEdit = { answers: qs.map(() => ({ pick: [], text: "" })), note: "" });
  const one = (q, i) => {
    const a = E.answers[i] ||= { pick: [], text: "" };
    const opts = q.options.map((o) => h("button.plan-opt", { type: "button", "aria-pressed": String(a.pick.includes(o)), onclick: () => {
      const on = a.pick.includes(o);
      a.pick = q.many ? (on ? a.pick.filter((x) => x !== o) : [...a.pick, o]) : on ? [] : [o];
      opts.forEach((b, k) => b.setAttribute("aria-pressed", String(a.pick.includes(q.options[k]))));
      act.save();
    } }, o));
    return h("li", {}, h("p.plan-q", {}, q.q), q.why ? h("p.plan-why", {}, q.why) : null,
      opts.length ? h("div.plan-opts", {}, opts, q.many ? h("span.plan-why", {}, "More than one is fine") : null) : null,
      area(a.text, `Your answer: ${q.q}`, 1, (v) => { a.text = v; act.save(); }, { placeholder: opts.length ? "Or in your own words" : "Your answer" }));
  };
  return h("div.plan-card", {}, h("div.plan-head", {}, h("b", {}, qs.length === 1 ? "1 question for you" : `${qs.length} questions for you`),
    h("span.plan-why", {}, "What you leave empty, the AI decides")),
  h("ol.plan-qs", {}, qs.map(one)),
  area(E.note || "", "Anything else", 1, (v) => { E.note = v; act.save(); }, { placeholder: "Anything else it should know" }),
  h("div.plan-btns", {}, btn("Send answers", () => act.send(answerText(qs, E.answers, E.note)), ".primary"),
    btn("Write the plan now", () => act.send(`${answerText(qs, E.answers, E.note)}\n\n${NOW_TEXT}`))));
}

const AFTER = [["go", "Go straight on"], ["check", "Check it first, and fix what's wrong"], ["ask", "Ask me first"]];

function phaseCard(m, first, act) {
  const E = act && !m.planEdit?.plan ? (m.planEdit = { plan: structuredClone(first), edited: false, after: "go", words: "" }) : m.planEdit || {};
  const plan = E.plan || first;
  const el = h("div.plan-card" + (act ? "" : ".over"));
  const items = (t, l) => (l.length ? h("details.plan-more", {}, h("summary", {}, `${t} (${l.length})`), h("ul", {}, l.map((x) => h("li", {}, x)))) : null);
  const subs = () => E.subagents ?? !!act?.subagents; // what the chat's switch says, until the person changes it here
  let open = -1; // the phase being changed
  const changed = () => { E.edited = true; act.save(); };
  const move = (i, by) => { const [p] = plan.phases.splice(i, 1); plan.phases.splice(i + by, 0, p); open = -1; changed(); draw(); };
  const shown = (p, i) => h("li.plan-phase", {}, h("div.plan-line", {}, h("b", {}, p.name), p.profile ? h("span.step-profile", {}, p.profile) : null,
    act ? h("span.plan-tools", {},
      iconBtn("i-arrow-down", `Move “${p.name}” up`, () => move(i, -1), { disabled: i === 0, class: "icon-btn up" }),
      iconBtn("i-arrow-down", `Move “${p.name}” down`, () => move(i, 1), { disabled: i === plan.phases.length - 1 }),
      iconBtn("i-edit", `Change “${p.name}”`, () => { open = i; draw(); el.querySelector(".plan-edit input")?.focus(); }),
      iconBtn("i-trash", `Remove “${p.name}”`, () => { plan.phases.splice(i, 1); open = -1; changed(); draw(); }, { disabled: plan.phases.length < 2 })) : null),
  p.do ? h("p.plan-do", {}, p.do) : null, p.done ? h("p.plan-done", {}, h("b", {}, "Finished when: "), p.done) : null);
  const editing = (p, i) => {
    const name = h("input", { type: "text", value: p.name, maxlength: 80, "aria-label": "Name of the phase" });
    name.addEventListener("input", () => { p.name = name.value.trim() || `Phase ${i + 1}`; changed(); });
    const who = h("select", { "aria-label": "Which AI does it", onchange: (e) => { if (e.target.value) p.profile = e.target.value; else delete p.profile; changed(); } },
      h("option", { value: "" }, "The AI that is loaded"), act.profiles.map((x) => h("option", { value: x, selected: x === p.profile }, x)));
    return h("li.plan-phase", {}, h("div.plan-edit", {}, h("label", {}, "Name", name),
      h("label", {}, "What to do", area(p.do, "What to do", 5, (v) => { p.do = v; changed(); })),
      h("label", {}, "Finished when", area(p.done, "Finished when", 2, (v) => { p.done = v; changed(); })),
      h("label", {}, "Done by", who), h("div.plan-btns", {}, btn("Done", () => { open = -1; draw(); }))));
  };
  const draw = () => {
    const goal = act ? area(plan.goal, "Goal", 2, (v) => { plan.goal = v; changed(); }) : h("p.plan-do", {}, plan.goal);
    const again = act ? btn("Ask for changes", () => act.send(changeText(plan, E.edited, E.words))) : null;
    const can = () => { if (again) again.disabled = !(E.edited || E.words.trim()); };
    el.replaceChildren(...[
      h("div.plan-head", {}, h("b", {}, `The plan · ${plan.phases.length} phase${plan.phases.length === 1 ? "" : "s"}`), E.edited ? h("span.plan-why", {}, "changed by you") : null),
      plan.goal || act ? h("label.plan-goal", {}, "Goal", goal) : null,
      items("Decided", plan.decided),
      h("ol.plan-phases", {}, plan.phases.map((p, i) => (act && i === open ? editing : shown)(p, i))),
      act ? h("div.plan-btns", {}, btn("Add a phase", () => {
        plan.phases.push({ name: `Phase ${plan.phases.length + 1}`, do: "", done: "" });
        open = plan.phases.length - 1;
        changed();
        draw();
        el.querySelector(".plan-edit input")?.select();
      })) : null,
      items("Could go wrong", plan.risks),
      act ? area(E.words, "What should be different", 2, (v) => { E.words = v; act.save(); can(); }, { placeholder: "What should be different? The AI writes the plan again" }) : null,
      act ? h("label.plan-after", {}, "After each phase", h("select", { "aria-label": "After each phase", onchange: (e) => { E.after = e.target.value; act.save(); } },
        AFTER.map(([v, t]) => h("option", { value: v, selected: v === E.after }, t)))) : null,
      act?.canSub ? h("label.ed-check.plan-subs", { title: "A phase can hand self-contained parts, like reading many files or a second opinion, to sub-agents with a fresh memory. They report back to the phase." },
        h("input", { type: "checkbox", checked: subs(), onchange: (e) => { E.subagents = e.target.checked; act.save(); } }),
        h("span", {}, "Phases may use sub-agents")) : null,
      act ? h("div.plan-btns", {}, btn("Start", () => act.start(cleanPlan(plan), E.after, !!act.canSub && subs()), ".primary"), again) : null].filter(Boolean));
    can();
  };
  draw();
  return el;
}
