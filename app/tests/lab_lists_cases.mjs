// Cases for the Lab's lists (v77): the tests list with its search, the suites list and one run (web/js/lab/edit.js, lab.js).
// Browser only: open the app (/?demo) and call `await runCases()` ([] = all passed).

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const test = (id, name, category, more = {}) => ({ id, name, category, turns: [`Ask about ${name}`], tools: false, box: {}, checks: [], rubric: "", ...more });
const mean = (m, sd = 0) => ({ mean: m, sd, n: 2, min: m, max: m });

export async function runCases() {
  const at = (p) => import(new URL(p, document.baseURI));
  const { L, fold } = await at("js/lab/common.js"), { testsTab, suitesTab } = await at("js/lab/edit.js"), { runView, verdictText } = await at("js/lab/lab.js");
  const fails = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}${got === undefined ? "" : `: got ${JSON.stringify(got)?.slice(0, 300)}`}`); };
  const was = { app: L.app, data: L.data, view: L.view, draw: L.draw, redraw: L.redraw, run: L.run };
  const box = document.createElement("div");
  document.body.append(box);
  const show = (els) => box.replaceChildren(...[els].flat().filter(Boolean));
  const names = () => [...box.querySelectorAll("tbody tr td:first-child b")].map((b) => b.textContent);
  const tests = [test("w", "A poem", "writing"), test("m", "Sums <i>now</i>", "maths", { checks: [{}, {}], rubric: "x" }), test("o", "Mine", "")];
  const variants = [{ label: "one", profile: "chat", temperature: 0, seed: 1 }, { label: "two", profile: "chat", temperature: 1, seed: 1 }];
  const suite = { id: "s", name: "Quick mix: Maths and Writing", tests: ["w"], variants, repeat: 2 };
  L.data = { profiles: { chat: {} }, tests, suites: [suite], can_run: false, docker: { ok: true }, job: null,
    runs: [{ id: "r1", suite_id: "s", suite: suite.name, state: "done", done: 4, total: 4, started: 1, summary: [{ label: "one", pass_rate: 0.5 }, { label: "two", pass_rate: 1 }] }] };
  L.view = { tab: "tests" };
  L.draw = L.redraw = () => {};
  try {
    show(testsTab());
    ok("your own first, then by category", JSON.stringify(names()) === JSON.stringify(["Mine", "Sums <i>now</i>", "A poem"]), names());
    ok("names are text, never HTML", !box.querySelector("i"));
    ok("says how it is checked", /2 checks \+ judge/.test(box.textContent) && !/undefined|null|\[object/.test(box.textContent), box.textContent);
    const q = box.querySelector("input[type=search]");
    q.focus(); q.value = "POEM"; q.dispatchEvent(new Event("input"));
    ok("search finds it and keeps the field", names().join() === "A poem" && q.isConnected && /1 of 3 tests/.test(box.textContent), names());
    q.value = "zzz"; q.dispatchEvent(new Event("input"));
    ok("nothing found is said", /Nothing matches/.test(box.textContent));
    q.value = ""; q.dispatchEvent(new Event("input"));
    show(suitesTab());
    ok("a suite's name and what it holds", box.querySelector("tbody b").textContent === "Quick mix" && /Maths and Writing/.test(box.textContent));
    ok("the last run, from worst to best", /50% to 100% passed/.test(box.textContent), box.textContent);

    const cell = (s) => ({ variant: s, label: variants[s].label, cells: 2, passed: 2, pass_rate: 1, errors: 0, seconds: mean(3, 1), tok_s: mean(9), gen_tokens: mean(50), rounds: mean(0), judge: null, rating: null });
    L.run = { id: "r1", state: "done", started: 1, finished: 60, done: 4, total: 4, cells: {}, summary: [cell(0), cell(1)],
      plan: { suite, tests: { w: tests[0] }, hash: "h" } };
    L.view = { tab: "runs", run: "r1" };
    show(runView());
    const heads = [...box.querySelectorAll(".lab-sum th")].map((x) => x.textContent);
    ok("no columns without anything in them", JSON.stringify(heads) === JSON.stringify(["Tested", "Passed", "Time per test", "Tokens/s", "Tokens written"]), heads);
    ok("what is the same is said once", /The same for all: chat · seed 1/.test(box.textContent) && box.querySelector(".lab-sum tbody tr .hint").textContent === "temperature 0", box.querySelector(".lab-sum")?.textContent);
    L.run.summary[1].errors = 1;
    show(runView());
    ok("an error always shows", [...box.querySelectorAll(".lab-sum th")].some((x) => x.textContent === "Errors") && box.querySelector(".lab-sum .bad")?.textContent === "1");

    ok("one answer each is a word, several are squares", box.querySelectorAll(".lab-dot").length === 4 && !box.querySelector(".lab-mark-word"));
    const one = (label, n, share, more = {}) => ({ label, cells: 10, passed: n, pass_rate: n / 10, score: share, errors: 0, seconds: mean(3), ...more });
    const says = (...summary) => { const v = verdictText({ state: "done", summary }); return `${v.head} ${v.more.join(" ")}`; };
    ok("one model: how many right", says(one("chat", 7, 0.7)).startsWith("chat got 7 of 10 right."), says(one("chat", 7, 0.7)));
    ok("the best is named, whatever the order", says(one("a", 5, 0.5), one("b", 9, 0.9)).startsWith("b did best: 90%, then a with 50%."), says(one("a", 5, 0.5), one("b", 9, 0.9)));
    ok("a tie is a tie", says(one("a", 5, 0.501), one("b", 5, 0.502)).startsWith("They did equally well: 50% each."));
    ok("two of three share the first place", says(one("a", 9, 0.9), one("b", 9, 0.9), one("c", 1, 0.1)).startsWith("Best: a and b, 90% each."));
    ok("the quickest, only when it matters", /b was quickest/.test(says(one("a", 5, 0.5, { seconds: mean(9) }), one("b", 5, 0.5))) && !/quickest/.test(says(one("a", 5, 0.5), one("b", 5, 0.5))));
    ok("few tests: says it can be chance", /can be chance/.test(says(one("a", 5, 0.5), one("b", 9, 0.9))) && !/chance/.test(says(one("a", 5, 0.5))));
    ok("the weakest subjects", /weakest at: Maths \(20%\)/.test(says(one("a", 5, 0.5, { categories: { maths: { score: 0.2 }, coding: { score: 1 } } }))));
    ok("nothing finished: no made-up result", verdictText({ state: "stopped", summary: [] }).head === "No test was finished.");

    const a = fold("case:fold", "Title", "", "body");
    show(a);
    ok("folded at first", !a.open);
    a.open = true;
    for (let i = 0; i < 50 && !fold("case:fold", "Title", "").open; i++) await sleep(20);
    ok("stays open when drawn again", fold("case:fold", "Title", "").open);
  } finally {
    box.remove();
    Object.assign(L, was);
  }
  return fails;
}
