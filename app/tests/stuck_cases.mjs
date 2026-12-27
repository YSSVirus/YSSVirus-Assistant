// Cases for stuckCheck (web/js/runaway.js): real work must never look stuck, loops must.
// test_stuck.py runs these with Node when it is installed.
// The same cases also run in a browser: import this file and call runCases(module).

const call = (name, args, output, status = "ok", exit_code) =>
  ({ name, arguments: JSON.stringify(args), output, status, ...(exit_code === undefined ? {} : { exit_code }) });
const round = (...calls) => ({ calls });

export function runCases(R) {
  const fails = [];
  const expect = (label, rounds, kind, from = 0) => {
    const got = R.stuckCheck(rounds, from);
    if ((got?.kind || null) !== kind) fails.push(`${label}: expected ${kind}, got ${JSON.stringify(got)}`);
  };

  // real work: a long build writing new parts and reading new places never trips
  const build = [];
  for (let i = 0; i < 60; i++) {
    build.push(round(call("append_file", { path: "app.py", content: `part ${i}` }, `appended part ${i}`)));
    if (i % 5 === 0) build.push(round(call("read_file", { path: "app.py", start_line: i * 40 }, `lines ${i * 40}...`)));
  }
  expect("long build", build, null);

  // fixing a failing test where the failure changes each time is progress
  const fixing = [];
  for (let i = 0; i < 6; i++) {
    fixing.push(round(call("edit_file", { path: "a.py", old: `x${i}`, new: `y${i}` }, "edited")));
    fixing.push(round(call("run_sandboxed", { code: "pytest" }, `FAILED test_${i}`, "error", 1)));
  }
  expect("fixing with changing failures", fixing, null);

  // the same single action and result three times in a row
  const same = [1, 2, 3].map(() => round(call("list_dir", { path: "C:/x" }, "a b c")));
  expect("same action x3", same, "cycle");

  // the same write three times: only the name of the backup copy differs (2026-12-24, 53 times in one answer)
  const wrote = (n, name = "e.js") => `Wrote C:\\g\\${name} (11 lines, 479 B). The previous version was saved to C:\\d\\tool-backups\\20261224-1618${n}-${name}. No syntax errors.`;
  const again = ["01", "20", "20-2"].map((n) => round(call("write_file", { path: "e.js", content: "x" }, wrote(n))));
  expect("same write x3, other backup names", again, "cycle");
  if (!R.repeatsLoop(again.slice(0, 2), again[2].calls[0])) fails.push("the third same write isn't skipped");
  expect("other text each time", ["01", "20", "40"].map((n) => round(call("write_file", { path: "e.js", content: n }, wrote(n)))), null);
  if (R.sameOutput(wrote("01", "a.js")) === R.sameOutput(wrote("01", "b.js"))) fails.push("backups of two files look the same");
  if (R.sameOutput(undefined) !== "") fails.push("no output");

  // the app's note written as text
  const NOTE = "[15210 characters, 421 lines: done, not repeated here to save room; read_file shows the file. It ended with a line break.";
  for (const [label, args, want] of [
    ["whole file", { path: "e.js", content: `${NOTE}\n}` }, true],
    ["after real text", { path: "e.js", content: `let a;\n${NOTE}\n}` }, true],
    ["edit", { path: "e.js", old_text: "a", new_text: NOTE }, true],
    ["one of several edits", { path: "e.js", edits: [{ old_text: "a", new_text: "b" }, { old_text: "c", new_text: NOTE }] }, true],
    ["real code", { path: "e.js", content: "const s = `[${n} characters, ${k} lines: done, not repeated here to save room; x`;" }, false],
    ["the words in a sentence", { path: "e.md", content: "It said: done, not repeated here to save room; odd." }, false],
    ["no text", { path: "e.js" }, false],
    ["nothing", null, false],
  ]) if (R.noteAsText(args) !== want) fails.push(`note as text, ${label}: expected ${want}`);

  // A B A B A B with the same results
  const ab = [];
  for (let i = 0; i < 3; i++) {
    ab.push(round(call("read_file", { path: "t.py" }, "source")));
    ab.push(round(call("run_sandboxed", { code: "python t.py" }, "Traceback ... KeyError", "error", 1)));
  }
  expect("A B cycle x3", ab, "cycle");

  // only two repeats of a pattern is not yet a loop
  expect("A B cycle x2", ab.slice(2), null);

  // the screenshot case: different edits between, but the test fails exactly the same way three times
  const stuckFix = [];
  for (let i = 0; i < 3; i++) {
    stuckFix.push(round(call("edit_file", { path: "engine.py", old: `a${i}`, new: `b${i}` }, "edited")));
    stuckFix.push(round(call("run_sandboxed", { os: "linux", code: "python test_engine.py" }, "ImportError: no module named engine", "ok", 1)));
  }
  expect("same failure x3 despite edits", stuckFix, "failing");

  // failures spread out wider than the window don't count together
  const spread = [];
  for (let i = 0; i < 3; i++) {
    spread.push(round(call("run_sandboxed", { code: "make" }, "error 2", "error", 2)));
    for (let j = 0; j < 7; j++) spread.push(round(call("write_file", { path: `f${i}_${j}.txt`, content: "x" }, "written")));
  }
  expect("same failure spread out", spread, null);

  // 25+ rounds that only redo old actions with old results, in no short pattern
  const idle = [];
  const acts = [0, 1, 2, 3, 4, 5, 6].map((k) => round(call("read_file", { path: `f${k}.py` }, `content ${k}`)));
  acts.forEach((r) => idle.push(r));
  for (let i = 0; i < 26; i++) idle.push(acts[(i * 3) % 7]);
  expect("idle re-reading", idle, "idle");

  // after a warning, earlier rounds don't count again
  expect("from after the warning", ab, null, ab.length);
  expect("from: new loop after the warning", [...ab, ...ab], "cycle", ab.length);

  // rounds without actions (cut rounds etc.) and empty input
  expect("empty", [], null);
  expect("too few", same.slice(0, 2), null);

  // messages
  for (const s of [R.stuckCheck(same), R.stuckCheck(stuckFix), R.stuckCheck(idle)]) {
    if (!/look stuck/.test(R.stuckMessage(s))) fails.push(`message for ${s.kind}`);
    if (!/stopped/.test(R.stuckNotice(s))) fails.push(`notice for ${s.kind}`);
  }
  return fails;
}
