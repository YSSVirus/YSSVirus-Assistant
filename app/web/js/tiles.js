// The work overview (v92): one tile for each sub-agent, chain step, plan phase and longer action of an answer, with how
// long it has run and about how long is left. Plain rules with no page or app state, so tests/tiles_cases.mjs can check
// them with Node. tileview.js draws them; chat.js feeds it.
//
// Estimates come from how long the same kind of work took before on this device (the last KEEP times, the middle one),
// else from the finished steps of the same kind in this answer. With neither there is no number: never a made-up one.

export const KEEP = 12;            // times kept for each kind of work
export const MAX_KINDS = 200;      // kinds kept at most; the ones not seen for longest go first
export const LINGER = 8000;        // ms a finished tile stays in view before it folds away
export const LONG_TOOL = 10000;    // ms: an action running this long gets a tile, also when nothing else runs
export const SKIP_TOOLS = ["working_notes", "ask_model", "run_chain", "save_chain"]; // notes are no work; the others are tiles as steps

const RUNNING = ["running", "switching"];
const WAITING = ["waiting"];

/** "Sub-agent 2 of 3" and "Sub-agent" are the same kind of work; so are "Step 4" and "Step 1". */
export const baseName = (n) => String(n || "").replace(/\s+\d+\s+of\s+\d+\s*$/i, "").replace(/\s*\d+\s*$/, "").trim().toLowerCase();

/** The key the times of a step or an action are kept under. */
export function kindKey(x) {
  if (x.tool) return `tool|${x.tool}`;
  return `step|${x.kind || "work"}|${x.profile || ""}|${baseName(x.name)}`;
}

export function median(list) {
  const a = (list || []).filter((n) => Number.isFinite(n) && n > 0).sort((p, q) => p - q);
  if (!a.length) return 0;
  const i = a.length >> 1;
  return a.length % 2 ? a[i] : Math.round((a[i - 1] + a[i]) / 2);
}

/** A new history with one more time for `key`. hist: {key: {t: [ms...], at: when last seen}}. */
export function learn(hist, key, ms, now = Date.now()) {
  if (!key || !(ms > 0) || !Number.isFinite(ms)) return hist || {};
  const out = { ...(hist || {}) };
  out[key] = { t: [...(out[key]?.t || []), Math.round(ms)].slice(-KEEP), at: now };
  const keys = Object.keys(out);
  if (keys.length > MAX_KINDS) keys.sort((a, b) => (out[a].at || 0) - (out[b].at || 0)).slice(0, keys.length - MAX_KINDS).forEach((k) => delete out[k]);
  return out;
}

/** About how long work of this kind takes, in ms; 0 when nothing is known. */
export const usual = (hist, key) => median(hist?.[key]?.t);

/** Short duration: "40 s", "3 min", "1 h 5 min". */
export function dur(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.round(s / 60)} min`;
  const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60);
  return m ? `${h} h ${m} min` : `${h} h`;
}

/** The tools of an answer's rounds as plain items. A call has no state yet while it waits for a yes. */
export function callItems(rounds, label = (c) => c.title || c.name) {
  const out = [];
  for (const r of rounds || []) for (const c of r.calls || []) {
    if (!c || SKIP_TOOLS.includes(c.name)) continue;
    const state = !c.status || c.status === "asking" ? "waiting" : c.status === "running" ? "running" : c.status === "ok" ? "done" : c.status;
    out.push({ id: `c:${c.id}`, tool: c.name, name: label(c) || c.name, state, started: c.at || 0, ms: c.ms || 0,
      done: c.at && c.ms ? c.at + c.ms : 0, asking: !c.status || c.status === "asking" });
  }
  return out;
}

/** The newest action a step runs now, for the line under its name. */
function nowDoing(s) {
  const r = s.rounds?.at(-1);
  const c = r?.calls?.findLast?.((x) => x.status === "running") || null;
  return c ? (c.title || c.name) : "";
}

/**
 * The tiles of an answer. steps: m.steps (chain steps, plan phases, sub-agents); calls: callItems(m.rounds).
 * live: the answer is still being written here or on the AI PC (a saved answer has nothing running). liveNow: what the
 * step liveId does now, in words (chat.js workText).
 * Returns {tiles, left, atLeast, running, waiting, done, failed, total, took, show}: left = ms until all is done (0 = unknown);
 * atLeast = when that is unknown, how long the known part alone still takes (0 = nothing known).
 */
export function tilesFor({ steps = [], calls = [], hist = {}, now = Date.now(), live = false, liveId = "", liveNow = "" }) {
  const tiles = [];
  // peers: finished steps of the same kind in this answer, for when the device has no times yet
  const peerTimes = {};
  for (const s of steps) if (s.state === "done" && s.ms && !s.kept) (peerTimes[kindKey(s)] ||= []).push(s.ms);
  const est = (key) => usual(hist, key) || median(peerTimes[key]);
  let queue = 0, queueKnown = true; // steps run one after another: one waiting starts when the ones before it are done
  let least = 0;                      // the known part alone: all takes at least this long
  for (const s of steps) {
    const key = kindKey(s), e = est(key);
    let state = s.state || "waiting";
    if (!live && (RUNNING.includes(state) || WAITING.includes(state))) state = "stopped"; // a saved answer: nothing runs any more
    const t = { id: s.id, key, kind: s.by ? "agent" : s.kind === "check" ? "check" : "step", name: s.name || "Step", who: s.instead || s.profile || "",
      state, est: e, started: s.started || 0, ms: s.ms || 0, done: s.done || 0, now: "", left: 0, share: 0, startsIn: 0, late: false,
      found: s.check?.state === "findings" ? s.check.findings.length : 0, kept: !!s.kept };
    if (state === "running" || state === "switching") {
      const ran = t.started ? Math.max(0, now - t.started) : 0;
      t.ms = (s.ms || 0) + ran;
      t.now = state === "switching" ? (s.wait || "getting the model ready") : (s.id === liveId && liveNow) || nowDoing(s) || "working";
      if (e) { t.left = Math.max(0, e - ran); t.share = Math.min(0.97, ran / e); t.late = ran > e * 1.25; }
      if (e && !t.late) { queue += t.left; least += t.left; } else queueKnown = false;
    } else if (state === "waiting") {
      t.startsIn = queueKnown ? queue : 0;
      t.now = s.wait || "waiting its turn";
      if (e) { queue += e; least += e; } else queueKnown = false;
      t.left = e;
    } else if (state === "done") t.share = 1;
    tiles.push(t);
  }
  // actions of the answer itself: they run beside the steps, each with its own clock
  for (const c of calls) {
    const key = kindKey(c), e = usual(hist, key);
    let state = c.state;
    if (!live && (state === "running" || state === "waiting")) state = "stopped";
    const t = { id: c.id, key, kind: "tool", name: c.name, who: c.tool, state, est: e, started: c.started, ms: c.ms, done: c.done,
      now: c.asking ? "waiting for your yes" : state === "running" ? "running" : "", left: 0, share: state === "done" ? 1 : 0, startsIn: 0, late: false, found: 0, kept: false };
    if (state === "running") {
      t.ms = c.started ? Math.max(0, now - c.started) : 0;
      if (e) { t.left = Math.max(0, e - t.ms); t.share = Math.min(0.97, t.ms / e); t.late = t.ms > e * 1.25; }
    }
    tiles.push(t);
  }
  const count = (st) => tiles.filter((t) => st.includes(t.state)).length;
  const running = count(RUNNING), waiting = count(WAITING), done = count(["done"]), failed = count(["failed", "error", "stopped", "denied", "skipped"]);
  // all is done when the slowest of the steps' queue and the actions running beside it is
  const toolsLeft = tiles.filter((t) => t.kind === "tool" && t.state === "running");
  // an action waiting for the person's yes: nobody knows when that comes
  const toolsKnown = toolsLeft.every((t) => t.est && !t.late) && !tiles.some((t) => t.kind === "tool" && t.state === "waiting");
  const stepsBusy = tiles.some((t) => t.kind !== "tool" && (RUNNING.includes(t.state) || WAITING.includes(t.state)));
  const known = (!stepsBusy || queueKnown) && toolsKnown;
  const left = running + waiting && known ? Math.max(stepsBusy ? queue : 0, ...toolsLeft.map((t) => t.left)) : 0;
  const took = tiles.reduce((a, t) => a + (t.kind === "tool" ? 0 : t.ms || 0), 0);
  const atLeast = running + waiting && !left ? Math.max(least, ...toolsLeft.filter((t) => t.est && !t.late).map((t) => t.left)) : 0;
  return { tiles, left, atLeast, running, waiting, done, failed, total: tiles.length, took, show: wantsTiles({ steps, calls, live, now }) };
}

/** Whether an answer gets the overview: any sub-agent, chain or plan; while live also several actions at once or a long one. */
export function wantsTiles({ steps = [], calls = [], live = false, now = Date.now() }) {
  if (steps.length) return true;
  if (!live) return false;
  const busy = calls.filter((c) => c.state === "running" || c.state === "waiting");
  return busy.length >= 2 || busy.some((c) => c.state === "running" && c.started && now - c.started >= LONG_TOOL);
}

/** Which tiles are in view: working and waiting ones always, finished ones for LINGER after they finished (or all when
 *  `all`). Returns {shown, folded}: folded = how many finished ones are out of view. */
export function inView(tiles, { now = Date.now(), all = false, seen = {} } = {}) {
  const shown = [], folded = [];
  for (const t of tiles) {
    const over = !RUNNING.includes(t.state) && !WAITING.includes(t.state);
    // when it finished: its own end, else when this page first saw it finished (a saved answer: long ago)
    const end = t.done || seen[t.id] || 0;
    if (all || !over || (end && now - end < LINGER)) shown.push(t); else folded.push(t);
  }
  return { shown, folded };
}

/** The words on a tile under its name. */
export function tileWords(t) {
  switch (t.state) {
    case "running": case "switching": {
      const bits = [t.now, `${dur(t.ms)}`];
      if (t.late) bits.push(`longer than usual (about ${dur(t.est)})`);
      else if (t.est) bits.push(`about ${dur(t.left)} left`);
      return bits.filter(Boolean).join(" · ");
    }
    case "waiting": return [t.now, t.startsIn ? `starts in about ${dur(t.startsIn)}` : "", t.est ? `takes about ${dur(t.est)}` : ""].filter(Boolean).join(" · ");
    case "done": return [t.found ? `${t.found} found` : "", t.kept ? "finished earlier" : "", t.ms ? `took ${dur(t.ms)}` : "done"].filter(Boolean).join(" · ");
    case "failed": case "error": return "didn't finish";
    case "denied": return "not allowed";
    case "skipped": return "not run";
    default: return "stopped";
  }
}

/** The line at the top of the overview. */
export function headWords(sum) {
  const bits = [];
  if (sum.running) bits.push(`${sum.running} working`);
  if (sum.waiting) bits.push(`${sum.waiting} waiting`);
  if (sum.done) bits.push(`${sum.done} done`);
  if (sum.failed) bits.push(`${sum.failed} didn't finish`);
  if (sum.running + sum.waiting) bits.push(sum.left ? `all done in about ${dur(sum.left)}` : sum.atLeast ? `at least about ${dur(sum.atLeast)} more` : "no estimate yet");
  else if (sum.took) bits.push(`took ${dur(sum.took)}`);
  return bits.join(" · ");
}
