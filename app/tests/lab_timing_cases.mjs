// Cases for the Lab's timing report and Start dialog (web/js/lab/timing.js, res.js). Browser only: open the app
// (/?demo), import this file and call `await runCases()` ([] = all passed). The runs are made up: they prove the sums
// and the words, not speed.

const timing = (read, write, actions, other, more = {}) => ({ started: 1766300000, finished: 1766300000 + (read + write + actions + other) / 1000,
  total_ms: read + write + actions + other, read_ms: read, write_ms: write, actions_ms: actions, other_ms: other, first_text_ms: read + 100,
  read_tps: 100, write_tps: 10, read_tokens: 200, reused_tokens: 0, written_tokens: 50, first_reused: 0, ...more });
const cell = (t, more = {}) => ({ passed: true, error: null, stats: { seconds: t.total_ms / 1000 }, timing: t, ...more });

/** Two variants of one profile, two tests, two repeats. */
export function sampleRun() {
  const used = { gpu_peak_mb: 5800, gpu_total_mb: 6144, ram_low_gb: 0.6, gpu_load: 41, cpu_load: 70 };
  return { id: "run-20261222-120000-abcd", state: "done", started: 1766300000, finished: 1766300400, done: 8, total: 8,
    time: { loading_ms: 95000, waiting_ms: 0, paused_ms: 61000, judging_ms: 0 },
    setups: [{ load_ms: 40000, got: { on_gpu: 0, layers: 48, moe: true, context: 65536, threads: 4, cores: 8, priority: null, load_seconds: 40 } },
      { load_ms: 55000, got: { on_gpu: 9, layers: 48, moe: true, context: 65536, threads: 4, cores: 4, priority: "below", load_seconds: 55 } }],
    plan: { hash: "x", tests: { a: { name: "Short question", turns: ["hi"] }, b: { name: "<img src=x onerror=alert(1)>", turns: ["write"] } },
      suite: { id: "s", name: "Speed", tests: ["a", "b"], repeat: 2, fresh: true, judge: { on: false }, variants: [
        { label: "chat · As now", profile: "chat", resources: "as-now", frozen: { name: "as-now", label: "As now", settings: null } },
        { label: "chat · Full", profile: "chat", resources: "full", frozen: { name: "full", label: "Full", settings: { gpu: "fill" } } }] } },
    cells: { "0/a/1": cell(timing(2000, 6000, 0, 200), { used }), "0/a/2": cell(timing(2200, 6400, 0, 200), { used }),
      "0/b/1": cell(timing(8000, 40000, 5000, 1000), { used }), "0/b/2": cell(timing(8000, 40000, 5000, 1000), { used }),
      "1/a/1": cell(timing(1500, 5000, 0, 200, { write_tps: 12 }), { used }), "1/a/2": cell(timing(1500, 5000, 0, 200, { write_tps: 12 }), { used }),
      "1/b/1": cell(timing(7000, 33000, 5000, 1000, { write_tps: 12 }), { used }), "1/b/2": { error: "timed out after 900 s", passed: false, stats: { seconds: 900 } } },
    summary: [] };
}

export async function runCases() {
  const T = await import(new URL("js/lab/timing.js", document.baseURI));
  const fails = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}${got === undefined ? "" : `: got ${JSON.stringify(got)?.slice(0, 300)}`}`); };
  const is = (label, got, want) => ok(label, JSON.stringify(got) === JSON.stringify(want), got);

  // ---- words
  is("durations", [null, undefined, 0, 820, 999.6, 7101, 59960, 60000, 200000, 3600000, 3899000].map(T.dur),
    ["–", "–", "0 ms", "820 ms", "1.0 s", "7.1 s", "1 min", "1 min", "3 min 20 s", "1 h", "1 h 5 min"]);
  const w = (...a) => T.diffWords(...a)?.text ?? null;
  is("time: less is faster", [w(100, 82), w(100, 130), w(100, 101), w(100, 300), w(100, 40)],
    ["18% faster", "30% slower", "about the same", "3.0× as long", "60% faster"]);
  is("speed: more is faster", [w(10, 11.8, "speed"), w(10, 7, "speed"), w(10, 25, "speed"), w(10, 10.1, "speed")],
    ["18% faster", "30% slower", "2.5× as fast", "about the same"]);
  is("direction", [T.diffWords(100, 300).dir, T.diffWords(10, 25, "speed").dir], ["slower", "faster"]);
  is("nothing to compare", [w(null, 5), w(5, null), w(0, 5)], [null, null, null]);

  // ---- sums
  const r = sampleRun();
  for (const c of Object.values(r.cells)) if (c.timing) ok("parts add up", T.partsOf(c.timing).reduce((n, p) => n + p.ms, 0) === c.timing.total_ms);
  const avg = T.testTime(r, 0, "a");
  ok("an average adds up too", Math.abs(T.partsOf(avg).reduce((n, p) => n + p.ms, 0) - avg.total_ms) < 0.001 && avg.n === 2, avg);
  is("one repeat", T.testTime(r, 0, "a", 2).total_ms, 8800);
  is("a test that broke has no time", T.testTime(r, 1, "b", 2), null);
  const d = T.against(r, 0, 1, "total_ms");
  is("only tests both finished are compared", [d.n, d.text], [3, "16% faster (on the 3 both finished)"]); // 71.0 s against 59.4 s over the same three
  is("the baseline has no difference", T.against(r, 0, 0, "total_ms"), null);
  is("what the engine got", T.gotWords(r.setups[1].got), "9 of 48 expert layers on the GPU · chat memory 65,536 · 4 threads · 4 cores · below normal priority");
  is("whole run", Object.fromEntries(T.wholeRun(r)).Total, "6 min 40 s");
  is("loading and paused", [Object.fromEntries(T.wholeRun(r))["Loading models"], Object.fromEntries(T.wholeRun(r)).Paused], ["1 min 35 s", "1 min 1 s"]);
  is("a saved prompt is noticed", T.reusedPrompts({ ...r, cells: { "0/a/1": cell(timing(1, 1, 1, 1, { first_reused: 90 })) } }), ["0/a/1"]);
  is("no comparison: no warning", T.reusedPrompts({ ...r, plan: { ...r.plan, suite: { ...r.plan.suite, variants: [r.plan.suite.variants[0]] } },
    cells: { "0/a/1": cell(timing(1, 1, 1, 1, { first_reused: 90 })) } }), []);
  const text = T.reportText(r);
  ok("the text has both variants and the difference", text.includes("chat · As now (baseline)") && text.includes("% faster") && !/undefined|NaN|null/.test(text), text);

  // ---- an older run: only totals
  const old = { id: "run-1", started: 1, finished: 30, plan: { tests: r.plan.tests, suite: { ...r.plan.suite, repeat: 1, tests: ["a"],
    variants: [{ label: "A", profile: "chat" }, { label: "B", profile: "chat" }] } }, summary: [{ variant: 0, label: "A" }],
  cells: { "0/a/1": { passed: true, stats: { seconds: 12.5, first_ms: 900, tok_s: 9.5 } }, "1/a/1": { passed: true, stats: { seconds: 10, first_ms: 900, tok_s: 9.5 } } } };
  is("old run: total and first text", [T.variantTimes(old, 0).total_ms.mean, T.variantTimes(old, 0).first_text_ms.mean], [12500, 900]);
  is("old run: still compared", T.against(old, 0, 1, "total_ms").text, "20% faster");
  ok("old run: dashes, never undefined", !/undefined|NaN|null/.test(T.reportText(old)) && T.reportText(old).includes("Reading: –"), T.reportText(old));

  // ---- on the page
  for (const [name, run] of [["new", r], ["old", old]]) {
    const el = T.timingReport(run);
    ok(`${name}: no undefined on the page`, !/undefined|NaN|null|\[object/.test(el.textContent), el.textContent);
    ok(`${name}: names are text, never HTML`, !el.querySelector("img"));
    ok(`${name}: every bar has its words`, [...el.querySelectorAll(".lt-track")].every((x) => x.nextElementSibling?.matches(".lt-parts")));
  }
  const bars = [...T.timingReport(r).querySelectorAll(".lt-test:first-of-type .lt-bar")].map((b) => parseFloat(b.style.width));
  ok("the longest bar fills the row, the other is shorter", bars[0] === 100 && bars[1] < 100, bars);
  is("nothing ran yet: no report", T.timingReport({ ...r, cells: {} }), null);

  // ---- choosing resources
  const R = await import(new URL("js/lab/res.js", document.baseURI)), C = await import(new URL("js/lab/common.js", document.baseURI));
  const data = C.L.data;
  C.L.data = { resources: { label: "Balanced", choices: [["as-now", "As now"], ["full", "Full"], ["mine", "My own"], ["auto", "Auto"]].map(([name, label]) => ({ name, label })) } };
  try {
    is("Auto can't be tested", R.resChoices().map((c) => c.name), ["as-now", "full", "mine"]);
    is("names", [{}, { resources: "mine" }, { resources: "gone" }, { resources: { cores: 2 } }, { resources: "full", frozen: { label: "Full then" } }].map(R.resName),
      ["", "My own", "gone", "Own values", "Full then"]);
    const pickIn = (el, value) => { const s = el.querySelector("select"); s.value = value; s.dispatchEvent(new Event("change")); };
    const v = { profile: "chat", resources: "gone" };
    ok("a deleted profile stays visible", /gone \(doesn't exist/.test(R.variantResources(v, () => {})[0].textContent));
    pickIn(R.variantResources(v, () => {})[0], ":own");
    is("own values start empty", v.resources, {});
    pickIn(R.variantResources(v, () => {})[1], "fill");
    is("and hold only what was chosen", v.resources, { gpu: "fill" });
    pickIn(R.variantResources(v, () => {})[1], "layers");
    pickIn(R.variantResources(v, () => {})[1], "none");
    is("no layers left behind", v.resources, { gpu: "none" });
    pickIn(R.variantResources(v, () => {})[0], "");
    ok("back to whatever is active: nothing is saved", !("resources" in v));
    const st = { ticks: new Set(), own: false, values: { context: 32768 } };
    is("nothing ticked", R.ticked(st), []);
    const tick = R.tickChoices(st, () => {}).querySelector("input"); // not in the page: click() would fire no change
    tick.checked = true;
    tick.dispatchEvent(new Event("change"));
    st.own = true;
    is("ticks", R.ticked(st), ["active", { context: 32768 }]);
    const suite = { tests: ["a", "b"], repeat: 3, variants: [{ label: "A", profile: "chat" }, { label: "B", profile: "chat" }] };
    is("size as the suite says", R.runSize(suite, null, []), { cells: 12, loads: 1 });
    is("size with two settings", R.runSize(suite, 1, ["full", "light"]), { cells: 8, loads: 2 });
    is("variants that only differ in resources are replaced once", R.runSize({ ...suite, variants: [{ label: "A", profile: "chat" },
      { label: "B", profile: "chat", resources: "full" }] }, 1, ["light"]), { cells: 2, loads: 1 });
    is("a run that compared goes back to its variants", R.runSize({ ...suite, variants: ["Full", "Light"].map((x) => ({ label: `A · ${x}`, base_label: "A", profile: "chat" })) }, 1, ["full"]),
      { cells: 2, loads: 1 });
  } finally { C.L.data = data; }
  return fails;
}
