// How far something slow is, in words (v59): condensing, the answer being read or written, a model load. Pure functions,
// so the tests can check them. The rule: always say what it is doing, how far, for how long, and when there was no sign
// of life for a while. Never only a spinner.
import { fmtNum, fmtTook, fmtDur } from "./ui.js";

// The engine reports reading in big pieces (a slow PC can take minutes for one), and writing word by word.
const QUIET_AFTER = { reading: 60000, writing: 15000 };
const STUCK_AFTER = { reading: 5 * 60000, writing: 90000 };

/** " · no news for 45 s", and after long enough that it may be stuck; "" while news keeps coming. */
export function quietText(ms, phase = "reading") {
  const p = phase === "reading" || phase === "waiting" ? "reading" : "writing";
  if (!(ms >= QUIET_AFTER[p])) return "";
  return ms >= STUCK_AFTER[p] ? ` · no news for ${fmtTook(ms)}, it may be stuck` : ` · no news for ${fmtTook(ms)}`;
}

/** Condensing that starts now; sizes = the estimated tokens of each piece it will condense. */
export function newCompact(sizes, now = Date.now()) {
  return { n: sizes.length, sizes, i: 0, t0: now, stepAt: now, newsAt: now, phase: "waiting", read: 0, total: 0, gen: 0, pieces: 0, max: 1,
    answers: 0, mine: 0, files: 0, steps: 0, groups: 0, rounds: 0, what: "Condensing older parts of the chat", same: 0, before: 0, after: 0, failed: "", stopped: "", ended: false };
}

/** The next message (0-based) starts; max = the most tokens its short version may have. */
export function compactStep(c, i, max, now = Date.now()) {
  Object.assign(c, { i, max, stepAt: now, newsAt: now, phase: "waiting", read: 0, total: 0, gen: 0, pieces: 0 });
}

/** News from the engine: {reading}, {timings} (api.js onProgress) or {piece} (some text came). */
export function compactNews(c, { reading, timings, piece }, now = Date.now()) {
  c.newsAt = now;
  if (reading) {
    Object.assign(c, { phase: "reading", total: Math.max(0, reading.total - reading.cache), read: Math.max(0, reading.processed - reading.cache) });
  }
  if (piece) { c.phase = "writing"; c.pieces++; c.gen = Math.max(c.gen, c.pieces); }
  if (timings?.predicted_n) { c.phase = "writing"; c.gen = timings.predicted_n; }
}

/** 0..1: messages done by their size, plus how far the current one is (half reading, half writing). */
export function compactShare(c) {
  const all = c.sizes.reduce((a, b) => a + b, 0) || 1;
  const before = c.sizes.slice(0, c.i).reduce((a, b) => a + b, 0);
  const cur = c.phase === "writing" ? 0.5 + 0.5 * Math.min(1, c.gen / c.max) : c.total ? 0.5 * Math.min(1, c.read / c.total) : 0;
  return Math.min(1, (before + (c.sizes[c.i] || 0) * cur) / all);
}

/** {title, detail, share} for the line in the chat and the memory panel. */
export function compactText(c, now = Date.now()) {
  const doing = c.phase === "writing" ? `writing the short version, ${fmtNum(c.gen)} tokens`
    : c.phase === "reading" ? `reading it, ${fmtNum(c.read)} of ${fmtNum(c.total)} tokens` : "waiting for the model to start";
  const share = compactShare(c);
  const ran = now - c.t0;
  // a guess is only worth showing once a whole message has been timed
  const left = c.i > 0 && share > 0 && share < 1 ? ` · about ${fmtDur((ran * (1 - share)) / share / 1000)} left` : "";
  return {
    title: `${c.what}${c.running ? "" : ` · ${c.i + 1} of ${c.n}`}`,
    detail: `${doing[0].toUpperCase()}${doing.slice(1)} · ${fmtTook(ran)} so far${left}${quietText(now - c.newsAt, c.phase)}`,
    share,
  };
}

/** What an answer running on the AI PC is doing, from what the PC last reported ({phase, secs, quiet, reading, gen, title}). */
export function workText(w) {
  const t = w.secs >= 1 ? ` · ${fmtTook(w.secs * 1000)}` : "";
  const q = w.phase === "running" ? "" : quietText((w.quiet || 0) * 1000, w.phase);
  const gen = w.gen ? ` · ${fmtNum(w.gen)} tokens` : "";
  const r = w.reading;
  if (w.phase === "condensing") return w.doing || `Condensing earlier actions${t}`;
  if (w.phase === "running") return `Running an action${t}`;
  if (w.phase === "reading" && r?.total) {
    return `Reading the chat · ${fmtNum(Math.max(0, r.processed - r.cache))} of ${fmtNum(Math.max(0, r.total - r.cache))} tokens${t}${q}`;
  }
  if (w.phase === "thinking") return `Thinking${gen}${t}${q}`;
  if (w.phase === "writing") return `${w.title || "Writing"}${gen}${t}${q}`;
  return `Waiting for the model${t}${q}`;
}

/** The line while a model loads: how long so far, and how long it usually takes on this PC (ms, 0 = not known yet). */
export function loadText(model, ms, usual = 0) {
  return `Loading ${model || "the model"}${ms >= 1000 ? ` · ${fmtTook(ms)}` : ""}`
    + (!usual ? "" : ms > usual * 1.5 ? ` (longer than the usual ${fmtTook(usual)})` : ms >= 1000 ? ` of about ${fmtTook(usual)}` : ` · about ${fmtTook(usual)}`);
}

/**
 * The memory panel's rows, which always add up to `used` (v59: the rows and the total used to come from different
 * counts). parts = [[key, label, estimated tokens]]. With an exact count from the engine (live) the estimates are scaled
 * to it when they roughly agree; when they don't, the difference is its own row instead of being hidden.
 */
export function memoryRows(parts, used, { restLabel = "Not itemised" } = {}) {
  used = Math.max(0, Math.round(used));
  const est = parts.reduce((s, p) => s + p[2], 0);
  const ratio = est ? used / est : 1;
  const k = ratio < 1.6 ? ratio : 1;
  const rows = parts.map(([key, label, n]) => [key, label, Math.round(n * k)]).filter((p) => p[2] > 0);
  const diff = used - rows.reduce((s, p) => s + p[2], 0);
  if (!diff) return rows;
  if (ratio >= 1.6 || !rows.length) return diff > 0 ? [...rows, ["rest", restLabel, diff]] : rows;
  rows.reduce((a, b) => (b[2] > a[2] ? b : a))[2] += diff;     // a few tokens of rounding go to the biggest row
  return rows;
}
