// Cases for v92: the work overview. Each sub-agent, step and longer action gets a tile; estimates come only from times
// really seen (never made up); waiting steps start after the ones before them; finished tiles fold away; a saved answer
// has nothing running. Node: `runCases(T)` with T = web/js/tiles.js ([] = all passed).

export function runCases(T) {
  const fails = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}${got === undefined ? "" : `: got ${JSON.stringify(got)?.slice(0, 400)}`}`); };
  const now = 1_000_000_000;
  const MIN = 60000;

  // ---- names and keys
  ok("sub-agent numbers are the same kind", T.baseName("Sub-agent 2 of 3") === T.baseName("Sub-agent") && T.baseName("Sub-agent") === "sub-agent", T.baseName("Sub-agent 2 of 3"));
  ok("step numbers are the same kind", T.baseName("Step 4") === "step");
  ok("step key has kind, profile and name", T.kindKey({ kind: "check", profile: "code", name: "Security 2" }) === "step|check|code|security");
  ok("tool key", T.kindKey({ tool: "run_sandboxed" }) === "tool|run_sandboxed");

  // ---- the history of times
  ok("median odd", T.median([5, 1, 3]) === 3);
  ok("median even", T.median([4, 1, 3, 2]) === 3, T.median([4, 1, 3, 2]));
  ok("median ignores junk", T.median([0, -1, NaN, 10]) === 10);
  ok("median of nothing is 0", T.median([]) === 0 && T.median(undefined) === 0);
  let hist = {};
  for (let i = 1; i <= T.KEEP + 5; i++) hist = T.learn(hist, "k", i * 1000, now + i);
  ok("keeps only the newest times", hist.k.t.length === T.KEEP && hist.k.t[0] === 6000, hist.k.t);
  ok("learn ignores a bad time", T.learn({}, "k", 0).k === undefined && T.learn({}, "k", NaN).k === undefined && T.learn({}, "", 5).k === undefined);
  const before = { a: { t: [1], at: 1 } };
  T.learn(before, "a", 2000);
  ok("learn returns a new history", before.a.t.length === 1);
  let many = {};
  for (let i = 0; i < T.MAX_KINDS + 10; i++) many = T.learn(many, `k${i}`, 1000, now + i);
  ok("the oldest kinds go first", Object.keys(many).length === T.MAX_KINDS && !many.k0 && many[`k${T.MAX_KINDS + 9}`], Object.keys(many).length);

  // ---- durations in words
  ok("dur seconds", T.dur(40_400) === "40 s");
  ok("dur minutes", T.dur(3 * MIN) === "3 min");
  ok("dur hours", T.dur(65 * MIN) === "1 h 5 min" && T.dur(120 * MIN) === "2 h");

  // ---- tiles of a chain that runs
  const sub = (i, extra) => ({ id: `s${i}`, name: `Sub-agent ${i} of 3`, profile: "code", kind: "work", by: "c1", ...extra });
  hist = { "step|work|code|sub-agent": { t: [4 * MIN, 5 * MIN, 6 * MIN], at: now } };
  let r = T.tilesFor({ live: true, now, hist, steps: [
    sub(1, { state: "done", ms: 5 * MIN, done: now - 2 * MIN }),
    sub(2, { state: "running", started: now - 2 * MIN }),
    sub(3, { state: "waiting" }),
  ] });
  ok("one tile a step", r.tiles.length === 3 && r.tiles.every((t) => t.kind === "agent"), r.tiles.map((t) => t.kind));
  const [t1, t2, t3] = r.tiles;
  ok("running: time so far", t2.ms === 2 * MIN, t2.ms);
  ok("running: left from the usual time", t2.left === 3 * MIN && t2.est === 5 * MIN, [t2.left, t2.est]);
  ok("running: share of the way", Math.abs(t2.share - 0.4) < 1e-9, t2.share);
  ok("waiting: starts when the one before is done", t3.startsIn === 3 * MIN, t3.startsIn);
  ok("all done in: running left + waiting", r.left === 8 * MIN, r.left);
  ok("counts", r.running === 1 && r.waiting === 1 && r.done === 1 && r.show, r);
  ok("head line", T.headWords(r) === "1 working · 1 waiting · 1 done · all done in about 8 min", T.headWords(r));
  ok("tile words running", T.tileWords(t2) === "working · 2 min · about 3 min left", T.tileWords(t2));
  ok("tile words waiting", T.tileWords(t3) === "waiting its turn · starts in about 3 min · takes about 5 min", T.tileWords(t3));
  ok("tile words done", T.tileWords(t1) === "took 5 min", T.tileWords(t1));

  // ---- the step that is writing says what it does
  r = T.tilesFor({ live: true, now, hist, liveId: "s2", liveNow: "Writing 2,000 tokens", steps: [sub(2, { state: "running", started: now - MIN })] });
  ok("live step uses the app's words", r.tiles[0].now === "Writing 2,000 tokens", r.tiles[0].now);
  r = T.tilesFor({ live: true, now, hist, steps: [sub(2, { state: "running", started: now - MIN, rounds: [{ calls: [{ name: "read_file", title: "Read file", status: "running" }] }] })] });
  ok("a step shows its running action", r.tiles[0].now === "Read file", r.tiles[0].now);

  // ---- no times known: never a made-up number
  r = T.tilesFor({ live: true, now, hist: {}, steps: [{ id: "a", name: "Plan", profile: "chat", state: "running", started: now - MIN }, { id: "b", name: "Code", profile: "code", state: "waiting" }] });
  ok("unknown: no estimate", r.left === 0 && r.atLeast === 0 && r.tiles[0].est === 0 && r.tiles[0].share === 0 && r.tiles[1].startsIn === 0, r);
  ok("unknown: says so", T.headWords(r).endsWith("no estimate yet") && T.tileWords(r.tiles[0]) === "working · 1 min", [T.headWords(r), T.tileWords(r.tiles[0])]);
  // a finished peer of the same kind in this answer is a fair guess
  r = T.tilesFor({ live: true, now, hist: {}, steps: [sub(1, { state: "done", ms: 4 * MIN }), sub(2, { state: "running", started: now - MIN })] });
  ok("peers give an estimate", r.tiles[1].est === 4 * MIN && r.left === 3 * MIN, [r.tiles[1].est, r.left]);
  // a step that was finished in an earlier answer doesn't count as a time
  r = T.tilesFor({ live: true, now, hist: {}, steps: [sub(1, { state: "done", ms: 4 * MIN, kept: true }), sub(2, { state: "running", started: now - MIN })] });
  ok("kept steps aren't times", r.tiles[1].est === 0 && T.tileWords(r.tiles[0]) === "finished earlier · took 4 min", T.tileWords(r.tiles[0]));

  // ---- longer than usual
  r = T.tilesFor({ live: true, now, hist, steps: [sub(2, { state: "running", started: now - 9 * MIN }), sub(3, { state: "waiting" })] });
  ok("late: flagged, no countdown", r.tiles[0].late && r.tiles[0].left === 0, r.tiles[0]);
  ok("late: says so", T.tileWords(r.tiles[0]) === "working · 9 min · longer than usual (about 5 min)", T.tileWords(r.tiles[0]));
  ok("late: the total is unknown, not a wrong number", r.left === 0 && r.tiles[1].startsIn === 0, r.left);
  ok("late: the known part is a minimum", r.atLeast === 5 * MIN && T.headWords(r).endsWith("at least about 5 min more"), [r.atLeast, T.headWords(r)]);
  r = T.tilesFor({ live: true, now, hist, steps: [sub(2, { state: "running", started: now - MIN }), { id: "k", name: "Security", profile: "sec", kind: "check", state: "waiting" }] });
  ok("one unknown step: total unknown, known part shown", r.left === 0 && r.atLeast === 4 * MIN && T.headWords(r).endsWith("at least about 4 min more"), [r.left, r.atLeast]);
  ok("share never reaches the end while it runs", T.tilesFor({ live: true, now, hist, steps: [sub(2, { state: "running", started: now - 5.5 * MIN })] }).tiles[0].share <= 0.97);

  // ---- checks
  r = T.tilesFor({ live: true, now, steps: [{ id: "c", name: "Security", profile: "sec", kind: "check", state: "done", ms: MIN, check: { state: "findings", findings: [{}, {}] } }] });
  ok("check tile with findings", r.tiles[0].kind === "check" && T.tileWords(r.tiles[0]) === "2 found · took 1 min", T.tileWords(r.tiles[0]));

  // ---- a saved answer: nothing runs any more
  r = T.tilesFor({ live: false, now, hist, steps: [sub(1, { state: "done", ms: MIN }), sub(2, { state: "running", started: now - MIN }), sub(3, { state: "waiting" })] });
  ok("saved: running and waiting count as stopped", r.running === 0 && r.waiting === 0 && r.tiles[1].state === "stopped" && r.tiles[2].state === "stopped", r.tiles.map((t) => t.state));
  ok("saved: head says how long it took", T.headWords(r) === "1 done · 2 didn't finish · took 1 min", T.headWords(r));

  // ---- actions
  const rounds = [{ calls: [
    { id: "n", name: "working_notes", status: "ok", at: now - 5000, ms: 10 },
    { id: "q", name: "ask_model", status: "running", at: now - 5000 },
    { id: "x", name: "run_sandboxed", status: "running", at: now - 30000 },
    { id: "y", name: "read_file", title: "Read file", status: "ok", at: now - 9000, ms: 2000 },
    { id: "z", name: "write_file" },
  ] }];
  const calls = T.callItems(rounds, (c) => (c.name === "run_sandboxed" ? "Run in sandbox" : c.title));
  ok("notes and AI calls are no action tiles", calls.map((c) => c.tool).join() === "run_sandboxed,read_file,write_file", calls.map((c) => c.tool));
  ok("action label", calls[0].name === "Run in sandbox" && calls[2].name === "write_file", calls.map((c) => c.name));
  ok("waiting for a yes", calls[2].state === "waiting" && calls[2].asking);
  ok("done action has its end", calls[1].state === "done" && calls[1].done === now - 7000, calls[1]);
  r = T.tilesFor({ live: true, now, calls, hist: { "tool|run_sandboxed": { t: [60000], at: now } } });
  const box = r.tiles.find((t) => t.id === "c:x");
  ok("action: its own clock", box.ms === 30000 && box.left === 30000, box);
  ok("action asking: says so", T.tileWords(r.tiles.find((t) => t.id === "c:z")) === "waiting for your yes");
  ok("an action waiting for a yes: the total is unknown", r.left === 0, r.left);
  r = T.tilesFor({ live: true, now, calls: calls.slice(0, 2), hist: { "tool|run_sandboxed": { t: [60000], at: now } } });
  ok("actions only: total from the running one", r.left === 30000, r.left);

  // ---- when the overview shows at all
  ok("any step: yes", T.wantsTiles({ steps: [{}], live: false }));
  ok("saved answer with only actions: no", !T.wantsTiles({ calls: [{ state: "done" }, { state: "done" }], live: false }));
  ok("one short action: no", !T.wantsTiles({ calls: [{ state: "running", started: now - 2000 }], live: true, now }));
  ok("one long action: yes", T.wantsTiles({ calls: [{ state: "running", started: now - T.LONG_TOOL }], live: true, now }));
  ok("two at once: yes", T.wantsTiles({ calls: [{ state: "running", started: now }, { state: "waiting" }], live: true, now }));

  // ---- folding finished tiles away
  const tiles = [{ id: "a", state: "running" }, { id: "b", state: "waiting" }, { id: "c", state: "done", done: now - 2000 },
    { id: "d", state: "done", done: now - T.LINGER - 1 }, { id: "e", state: "done" }, { id: "f", state: "failed" }];
  let v = T.inView(tiles, { now, seen: { f: now - 1000 } });
  ok("working, waiting and just finished stay", v.shown.map((t) => t.id).join() === "a,b,c,f", v.shown.map((t) => t.id));
  ok("old and never-seen finished fold", v.folded.map((t) => t.id).join() === "d,e", v.folded.map((t) => t.id));
  v = T.inView(tiles, { now, all: true });
  ok("show finished shows all", v.shown.length === tiles.length && !v.folded.length);

  return fails;
}
