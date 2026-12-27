// What the AI already has of a file: the plain rules, with no page or app state, so tests/reads_cases.mjs can check
// them. chat.js uses them for read_file results: lines that stand unchanged further up in the same request are not sent
// again (slimRead), and a read that must be shortened keeps the names of what it held (readStub).

export const MIN_LINES = 8, MIN_CHARS = 400;  // a stretch shorter than this is simply sent again
export const MIN_SAVED = 1500;                // ...and so is a whole read when leaving lines out saves less than this
const SEEDS = 30;                             // places looked at for one line that occurs often

const num = (s) => Number(String(s).replace(/,/g, ""));
const HEAD = /^(\S.*?) \((?:at least )?([\d,]+) lines(?:, [\d.,]+ [A-Za-z]+)?(?:, showing ([\d,]+)-([\d,]+))?\)(?:\. More: .*| = .*)?$/;
const LEFT = /^\[Lines ([\d,]+)-([\d,]+): unchanged/;
const CUT = /^\[\.\.\. [\d,]+ characters of this /;
const MAP_END = "[End of the map. The file's lines:]";

/** The places a read_file result shows, from its own headers: [{path, a, b, at (index of its first line of text), lines}].
 *  `lines` holds {n: line number, t: text}. A piece of one very long line is no place. */
export function readBlocks(text) {
  const all = String(text || "").split("\n"), out = [];
  let i = 0;
  while (i < all.length) {
    const m = HEAD.exec(all[i]);
    if (!m) { if (all[i] === "" || /^Error: /.test(all[i])) { i++; continue; } break; }
    const a = m[3] ? num(m[3]) : 1, b = m[4] ? num(m[4]) : num(m[2]);
    i++;
    if (all[i]?.startsWith("[Map of the file")) {
      const end = all.indexOf(MAP_END, i);
      if (end < 0) break;
      i = end + 1;
    }
    const lines = [], at = i;
    let n = a;
    while (i < all.length && n <= b) {
      if (CUT.test(all[i])) return [...out, { path: m[1].toLowerCase(), a, b, at, lines }]; // the rest was cut out: numbers no longer hold
      const left = LEFT.exec(all[i]);
      if (left && num(left[1]) === n && num(left[2]) <= b) n = num(left[2]) + 1;
      else lines.push({ n: n++, t: all[i] });
      i++;
    }
    out.push({ path: m[1].toLowerCase(), a, b, at, lines });
  }
  return out;
}

/**
 * A read_file result without the lines the model can still see. `seen`: the results it has in front of it, as they were
 * really sent: [{text, round}]. Only real text counts, so a changed line is always sent.
 * Returns null (send it as it is) or {text, left: [{path, a, b}], from: the earliest round leaned on}.
 */
export function slimRead(output, seen) {
  const text = String(output || ""), blocks = readBlocks(text);
  if (!blocks.length || text.length < MIN_SAVED) return null;
  const all = text.split("\n");
  const had = seen.flatMap((s) => readBlocks(s.text).map((b) => ({ ...b, round: s.round })));
  const drop = [];
  let saved = 0, from = Infinity;
  for (const b of blocks) {
    const src = had.filter((h) => h.path === b.path);
    if (!src.length) continue;
    const seeds = new Map();
    src.forEach((s, k) => s.lines.forEach((l, j) => {
      if (l.t.trim().length < 4) return;
      const list = seeds.get(l.t) || seeds.set(l.t, []).get(l.t);
      if (list.length < SEEDS) list.push([k, j]);
    }));
    for (let i = 0; i < b.lines.length;) {
      let best = null;
      for (const [k, j] of seeds.get(b.lines[i].t) || []) {
        const s = src[k].lines;
        let n = 0, chars = 0;
        // in one piece on both sides: a gap in the older read (lines left out there too) ends the stretch
        while (i + n < b.lines.length && j + n < s.length && s[j + n].t === b.lines[i + n].t && s[j + n].n === s[j].n + n) chars += s[j + n++].t.length + 1;
        if (!best || n > best.n || (n === best.n && s[j].n === b.lines[i].n)) best = { n, chars, there: s[j].n, round: src[k].round };
      }
      if (!best || best.n < MIN_LINES || best.chars < MIN_CHARS) { i++; continue; }
      drop.push({ at: b.at + i, n: best.n, path: b.path, a: b.lines[i].n, b: b.lines[i].n + best.n - 1, there: best.there });
      saved += best.chars;
      if (best.round != null) from = Math.min(from, best.round);
      i += best.n;
    }
  }
  if (saved < MIN_SAVED) return null;
  const out = [];
  let i = 0;
  for (const d of drop) {
    out.push(...all.slice(i, d.at), `[Lines ${d.a}-${d.b}: unchanged, you already have them above${d.there === d.a ? "" : ` (there as lines ${d.there}-${d.there + d.n - 1})`}]`);
    i = d.at + d.n;
  }
  out.push(...all.slice(i), "[Lines you already have were left out to save your memory. If you can't find them above any more, read them again: then they come in full.]");
  return { text: out.join("\n"), left: drop.map(({ path, a, b }) => ({ path, a, b })), from: Number.isFinite(from) ? from : null };
}

const over = (x, y) => x.path === y.path && x.a <= y.b && y.a <= x.b;

/** Was the model's last look at any of these lines one where they were left out? Then this time it gets them in full. */
export function askedAgain(output, calls) {
  const now = readBlocks(output);
  for (const b of now) {
    const last = calls.findLast((c) => c.name === "read_file" && c.status === "ok" && readBlocks(c.output).some((x) => over(x, b)));
    if (last?.left?.some((x) => over(x, b))) return true;
  }
  return false;
}

const DEF = /^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:(?:function\s*\*?|class|def|fn|func|struct|interface)\s+([\w$.-]+)|(?:const|let|var)\s+([\w$]+)\s*=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*=>|[\w$]+\s*=>)|(#{1,4} .{1,80}))/;

/** A read shortened to about `n` characters: which lines it held and the names in them, or null when there are none. */
export function readStub(text, n) {
  const blocks = readBlocks(text);
  if (n < 300 || !blocks.length || text.length <= n) return null;
  const heads = String(text).split("\n");
  let out = "", names = 0;
  for (const b of blocks) {
    const found = b.lines.flatMap((l) => { const m = DEF.exec(l.t.slice(0, 300)); return m ? [`${l.n} ${m[1] || m[2] || m[3]}`] : []; });
    names += found.length;
    let list = found.join(", ");
    const room = Math.max(80, Math.floor((n - 260) / blocks.length) - heads[0].length);
    if (list.length > room) list = `${list.slice(0, list.lastIndexOf(", ", room))}, ...`;
    out += `${b.path}, lines ${b.a}-${b.b}${list ? `: ${list}` : ""}\n`;
  }
  if (!names) return null;
  return `[You read these lines earlier; their text is left out now to save room. Line numbers and names in them:]\n${out}`
    + "[Read again only the one part you need, by name or start_line. Don't start over.]";
}
