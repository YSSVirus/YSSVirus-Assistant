// Did the AI try what it built? (v83) Pure functions, no page or app state; checked.py is the same for the Lab.
//
// 2026-12-26: a game came back as finished with a HUD that never showed. The browser had refused for lack of memory, syntax
// checks had passed, and nothing said that the last changes had never been run. So the app looks for itself: which code files
// changed, and was there a real try after the last change? A syntax check, reading the file or a page with errors is no try.

const WEB = /\.(html?|css|scss|less|svg|vue|svelte|jsx|tsx)$/i;
const JS = /\.(m?js|ts)$/i;
const SCRIPT = /\.(py|ps1|psm1|sh|bat|cmd|rb|php|go|rs|java|cs|c|cc|cpp|lua|pl|r|kt|swift)$/i;
const TEST_RUN = /\b(pytest|unittest|npm (?:run )?(?:test|start|build)|cargo (?:test|run)|go (?:test|run)|dotnet (?:test|run)|make)\b/i;
const SYNTAX = /\bnode\s+(?:--check|-c)\b[^\n;&|]*|\bpy_compile\b[^\n;&|]*|\bcompileall\b[^\n;&|]*|\bast\.parse\([^\n]*|\bbash\s+-n\b[^\n;&|]*/gi;
const RUNNER = /(?:^|[\s;&|(`'"\/\\])(?:node|python3?|py|bash|sh|pwsh|powershell|deno|bun|ruby|php|perl|lua|java|gcc|g\+\+|rustc|npx)(?:\.exe)?\s/i;
const WRITES = ["write_file", "append_file", "edit_file"];
const RUNS = ["run_sandboxed", "run_powershell", "run_shell", "run_command"];
const USES = ["click", "type", "key"];

const argsOf = (c) => { try { return JSON.parse(c.arguments || "{}") || {}; } catch { return {}; } };
const baseName = (p) => String(p || "").split(/[\\/]/).pop();
const escaped = (t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** Does this command run one of the files, and not just check or read it? */
function runsOne(c, a, files) {
  const text = [a.code, a.command, ...(Array.isArray(a.edits) ? a.edits.map((e) => e?.new_text) : []), a.script].filter((x) => typeof x === "string").join("\n").replace(SYNTAX, " ");
  if (TEST_RUN.test(text)) return true;
  const python = String(a.language || "").toLowerCase() === "python" || /\.py$/i.test(a.script || "");
  return files.some((f) => {
    const name = baseName(f), stem = name.replace(/\.[^.]+$/, "");
    if (a.script && baseName(a.script) === name) return true;
    if (new RegExp(`(?:^|\\n)\\s*(?:from\\s+[\\w.]*\\b${escaped(stem)}\\b[\\w.]*\\s+import|import\\s+[\\w., ]*\\b${escaped(stem)}\\b)`).test(text)) return true;
    if (!text.includes(name)) return false;
    if (python) return /\b(subprocess|runpy|os\.system|exec\()/.test(text);
    return text.split(/\n|&&|;|\|/).some((l) => l.includes(name) && (RUNNER.test(` ${l} `) || new RegExp(`(?:^|\\s)(?:\\./|\\.\\\\|& )\\S*${escaped(name)}`).test(l)));
  });
}

/** What was changed and not tried since: {files: [paths], web, why, error} or null when there is nothing to say. */
export function untried(rounds) {
  const open = new Map(); // path -> "web" | "js" | "script"
  let why = "", needsUse = false, used = false, seen = false;
  const fresh = () => { needsUse = used = seen = false; };
  for (const r of rounds || []) {
    for (const c of r.calls || []) {
      const a = argsOf(c), good = c.status === "ok", text = String(c.output || "");
      if (WRITES.includes(c.name)) {
        const kind = WEB.test(a.path) ? "web" : JS.test(a.path) ? "js" : SCRIPT.test(a.path) ? "script" : "";
        if (good && kind) { open.delete(a.path); open.set(a.path, kind); why = ""; fresh(); }
      } else if (c.name === "browser" && open.size) {
        if (!good) { why = text.split("\n")[0].slice(0, 300); continue; }
        if (!/^Address: (?!\(none\))/m.test(text)) continue; // network, har, close: no look at the page
        const bad = /^\s*page error: .*/m.exec(text) || /^The site answered HTTP \d+\./m.exec(text);
        if (bad) { why = bad[0].trim().slice(0, 300); fresh(); continue; }
        seen = true;
        if (/^\[1\] /m.test(text)) needsUse = true;
        if (USES.includes(a.action)) used = true;
        if (seen && (used || !needsUse)) { open.clear(); why = ""; } else why = "The page was opened, but nothing on it was used.";
      } else if (RUNS.includes(c.name) && open.size) {
        const mine = [...open].filter(([, k]) => k !== "web").map(([p]) => p);
        if (!mine.length || !runsOne(c, a, mine)) continue;
        if (good) { for (const p of mine) open.delete(p); why = ""; } else why = `The last try failed: ${(text.split("\n").find((l) => /error|exception|failed/i.test(l)) || text.split("\n")[0]).trim()}`.slice(0, 300);
      }
    }
  }
  return open.size ? { files: [...open.keys()], web: [...open.values()].some((k) => k !== "script"), why } : null;
}

/** The one note the app adds when the AI is about to finish, or "" when there is nothing (or nothing here to try it with). */
export function checkNote(left, tools) {
  if (!left) return "";
  const has = (n) => tools.includes(n), runs = RUNS.find(has);
  const web = left.web && has("browser") && has("run_app");
  if (!web && !(runs && left.files.some((f) => !WEB.test(f)))) return "";
  const names = [...new Set(left.files.map(baseName))];
  return `[Note from the app, not from the person: you are about to finish, but ${names.slice(0, 6).join(", ")}${names.length > 6 ? ` and ${names.length - 6} more` : ""} `
    + `changed and ${names.length === 1 ? "wasn't" : "weren't"} tried since. A syntax check or reading the code doesn't count.${left.why ? ` Last time: ${left.why}` : ""}\n`
    + (web ? "Try it now: run_app, then browser open. Do what the person would do first (click, type, press keys) and check that what should appear really appears. "
      : `Try it now with ${runs}: run it with a real example and compare the result with what it should be. `)
    + "Fix what is wrong and try again. If it can't be tried here, don't keep going: say so. Then write your final answer in full again (the person reads only "
    + "that one), and say what you tried and what is still untested.]";
}

/** The line above an answer whose code was never tried, or "". */
export function untriedText(left) {
  if (!left) return "";
  const names = [...new Set(left.files.map(baseName))];
  return `Not tested: ${names.slice(0, 5).join(", ")}${names.length > 5 ? ` and ${names.length - 5} more` : ""}. The AI changed ${names.length === 1 ? "this file" : "these files"} `
    + `and didn't run ${names.length === 1 ? "it" : "them"} successfully afterwards.${left.why ? ` ${left.why}` : ""}`;
}
