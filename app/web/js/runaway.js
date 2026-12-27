// Runaway guards: notice when the model is stuck writing the same text over and over (a loop it can't get
// out of by itself, common with long or repetitive output) or writes one action far bigger than any write
// should be, and stop it early instead of letting it fill its whole memory.

import { writePart, partText, ACTION_MIN } from "./notes.js";

export const MAX_ACTION_CHARS = ACTION_MIN;   // one action longer than this is stopped: the floor; the real limit is
                                               // writePart(room).max, twice the part size the model was given
export const LOOP_WINDOW = 3000;         // the newest this-many characters ...
export const LOOP_MAX_PERIOD = 400;      // ... all being one piece of at most this length, repeated, is a loop
export const CHECK_EVERY = 500;          // check again after this many new characters

/**
 * If the end of `s` is one short piece repeated (the last LOOP_WINDOW characters repeat with a period of
 * at most LOOP_MAX_PERIOD), the length of that piece; otherwise 0. Real code and prose never repeat
 * exactly for that long, a stuck model does.
 */
export function loopPeriod(s, window = LOOP_WINDOW, maxPeriod = LOOP_MAX_PERIOD) {
  if (!s || s.length < window) return 0;
  const t = s.slice(-window);
  for (let p = 1; p <= maxPeriod; p++) {
    if (t.charCodeAt(t.length - 1) !== t.charCodeAt(t.length - 1 - p)) continue; // quick reject
    if (t.slice(p) === t.slice(0, -p)) return p;
  }
  return 0;
}

/**
 * Checks the answer being written. Returns null while all is well, or {where, chars, period} when it ran
 * away: where is "tool" (inside an action), "answer" or "thinking"; period is the repeated piece's length
 * (0 when the action was simply too long).
 */
export function checkRunaway({ reasoning = "", content = "", args = "", inTool = false, maxChars = MAX_ACTION_CHARS }) {
  if (inTool) {
    // a finished action ends in its closing quote and brace (and maybe a short field): look past that end too
    const p = loopPeriod(args) || loopPeriod(args.slice(0, -80));
    if (p) return { where: "tool", chars: args.length, period: p };
    if (args.length > maxChars) return { where: "tool", chars: args.length, period: 0 };
  }
  let p = loopPeriod(content);
  if (p) return { where: "answer", chars: content.length, period: p };
  p = loopPeriod(reasoning);
  if (p) return { where: "thinking", chars: reasoning.length, period: p };
  return null;
}

/** What the model is told when one of its actions was stopped (nothing ran). */
export function runawayMessage(r, path = "", part = writePart(0)) {
  const what = path ? ` and ${path} was not written` : "";
  if (r.period) {
    return `Not done yet: this action was paused after about ${r.chars} characters because you were typing the same `
      + `${r.period === 1 ? "character" : `${r.period}-character piece`} over and over, and you can't count runs that long, `
      + `so it would never end at the right length. Nothing was written yet${what}. Still do what the user asked, the right way: `
      + "if they want the same text many times (for example 17000 x's), call write_file once with that piece as content "
      + "and repeat set to the exact count; it writes exactly that many. For patterned text (numbered lines and the like) "
      + "use a short command or script if you have one. If it wasn't meant to repeat, write the real content in parts of "
      + `${partText(part)}.`;
  }
  return `Error: this action was stopped after about ${r.chars} characters because one action may be at most `
    + `${part.max} characters (a limit on one call, not on files: a file may be as long as it needs to be). `
    + `Nothing was done${what}. Split it up: ${partText(part)} per call, `
    + "the first part with write_file and each next part with append_file.";
}

/* ---- the app's own note written as text (seen 2026-12-24: 68 times in one answer, 53 on one file) ---- */

/** The start of the note that stands in for long text already written (bodyStub in chat.js). tools.py NOTE_RE is the same. */
export const NOTE_RE = /^[ \t]*\[\d+ characters, \d+ lines: done, not repeated here to save room;/m;
const NOTE_KEYS = ["content", "text", "old_text", "new_text"];

/** Whether an action's text is that note, copied by the model, instead of the real text. */
export function noteAsText(args) {
  const has = (o) => !!o && typeof o === "object" && NOTE_KEYS.some((k) => typeof o[k] === "string" && NOTE_RE.test(o[k]));
  return has(args) || (Array.isArray(args?.edits) && args.edits.some(has));
}

/** What the model is told then. tools.py NOTE_MSG says the same. */
export const NOTE_MSG = "Not run, nothing changed: the text you sent has the app's own note in it (\"[... characters, ... lines: done, "
  + "not repeated here ...]\") instead of the real text. The app shows that note in place of long text you wrote earlier, only to "
  + "save room; the file itself has the whole text (read_file shows it). Write out the real, complete text yourself. If it is "
  + "long, write a first part of about 60 lines with write_file and add each next part with append_file.";

/**
 * A result as the loop checks compare it: the name of the backup copy has the time in it, so without this the same
 * write again and again never looked the same.
 */
export const sameOutput = (o) => String(o ?? "").replace(/([\\/]tool-backups[\\/])\d{8}-\d{6}(-\d+(?=-))?/g, "$1");

/** A short key for an action, to notice the same action with the same result again and again. */
export const callKey = (c) => `${c.name}\u0000${c.arguments || ""}`;

/**
 * Whether this action should be skipped as a loop: the two rounds just before it each did exactly this
 * one action and got exactly the same result. (Running a build again after changing something is fine:
 * a change in between is a different round.)
 */
export function repeatsLoop(rounds, c) {
  if (rounds.length < 2) return false;
  const [a, b] = rounds.slice(-2);
  const same = (r) => r.calls.length === 1 && callKey(r.calls[0]) === callKey(c);
  return same(a) && same(b) && sameOutput(a.calls[0].output) === sameOutput(b.calls[0].output);
}

/* ---- stuck across rounds: an answer may run up to 1000 rounds, so a mindless loop has to be noticed long before ---- */

export const STUCK_CYCLE_REPEATS = 3;   // the same round pattern (1 to 4 rounds long) three times in a row
export const STUCK_CYCLE_MAX = 4;
export const STUCK_FAILS = 3;           // the same action failing with the same output this often ...
export const STUCK_FAIL_WINDOW = 12;    // ... within this many rounds
export const STUCK_IDLE_ROUNDS = 25;    // this many rounds in a row that only redid things already done, with the same results

const sig = (r) => (r.calls || []).map((c) => `${callKey(c)}\u0001${c.status || ""}\u0001${sameOutput(c.output)}`).sort().join("\u0002");
const failed = (c) => c.status === "error" || (c.exit_code !== undefined && c.exit_code !== 0);

/**
 * Whether the answer looks stuck, judging only rounds[from..] (rounds before an earlier warning don't count again).
 * Returns null, or { kind: "cycle" | "failing" | "idle", detail } where detail says what repeats.
 * - cycle: the newest rounds are one pattern of 1-4 rounds repeated three times, with the same results (A B A B A B).
 * - failing: one action failed with exactly the same output three times in the last 12 rounds, whatever happened between.
 * - idle: 25 rounds in a row where every action and its result had already happened earlier in this answer.
 * Real work keeps changing something (new files, new contents, new output), so none of these trip on it.
 */
export function stuckCheck(rounds, from = 0) {
  const rs = rounds.slice(from).filter((r) => r.calls?.length);
  if (rs.length < 3) return null;
  const sigs = rs.map(sig);
  for (let len = 1; len <= STUCK_CYCLE_MAX; len++) {
    const need = len * STUCK_CYCLE_REPEATS;
    if (sigs.length < need) break;
    const tail = sigs.slice(-need);
    if (tail.every((s, i) => s === tail[i % len])) {
      const names = rs.slice(-len).flatMap((r) => r.calls.map((c) => c.name));
      return { kind: "cycle", detail: { len, names } };
    }
  }
  const counts = new Map();
  for (const r of rs.slice(-STUCK_FAIL_WINDOW)) {
    for (const c of r.calls) {
      if (!failed(c)) continue;
      const k = `${callKey(c)}\u0001${sameOutput(c.output)}`;
      const n = (counts.get(k) || 0) + 1;
      counts.set(k, n);
      if (n >= STUCK_FAILS) return { kind: "failing", detail: { name: c.name, times: n } };
    }
  }
  if (rs.length >= STUCK_IDLE_ROUNDS) {
    const seen = new Set();
    let idle = 0;
    for (const r of rs) {
      const keys = r.calls.map((c) => `${callKey(c)}\u0001${sameOutput(c.output)}`);
      idle = keys.every((k) => seen.has(k)) ? idle + 1 : 0;
      keys.forEach((k) => seen.add(k));
    }
    if (idle >= STUCK_IDLE_ROUNDS) return { kind: "idle", detail: { rounds: idle } };
  }
  return null;
}

/** What the model is told the first time (it then gets the chance to change course). */
export function stuckMessage(s) {
  const why = s.kind === "cycle"
    ? `the last ${s.detail.len * STUCK_CYCLE_REPEATS} rounds repeated the same ${s.detail.len === 1 ? "action" : `${s.detail.len} rounds`} `
      + `(${[...new Set(s.detail.names)].join(", ")}) with the same results`
    : s.kind === "failing"
      ? `${s.detail.name} failed ${s.detail.times} times with exactly the same output`
      : `the last ${s.detail.rounds} rounds only redid things you had already done, with the same results`;
  return `Note from the app: you look stuck, because ${why}. Doing the same again won't help. Stop and think about why `
    + "it isn't working: read the error carefully, try a clearly different approach, or stop and tell the user what is "
    + "going wrong and what you need from them. If this keeps happening, the answer will be stopped.";
}

/** The notice shown under the answer when it was stopped the second time. */
export function stuckNotice(s) {
  const what = s.kind === "cycle" ? "kept going round in the same circle of actions"
    : s.kind === "failing" ? `kept running ${s.detail.name} into the same failure`
      : "kept redoing things it had already done without getting anywhere";
  return `The model ${what}, even after being told it looked stuck, so it was stopped. `
    + "Tell it what to change, or ask it to explain what's going wrong.";
}
