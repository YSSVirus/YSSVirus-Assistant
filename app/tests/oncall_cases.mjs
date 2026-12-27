// Tools on call (web/js/oncall.js, v72): nothing is taken away, the real tool is what runs, the request keeps the
// model's own words. Also the notes tool's single lines and the facts the app adds (notes.js).
const fn = (name, description, properties = {}, required = [], more = {}) => ({ type: "function", x_risky: false, ...more,
  function: { name, description, parameters: { type: "object", properties, required } } });
const S = { type: "string", description: "x" };
const tools = [fn("read_file", "Read a file. More."), fn("open_item", "Open a file on screen. Never starts programs.", { path: S }, ["path"], { x_call: true, x_risky: true }),
  fn("installed_apps", "List installed programs.", {}, [], { x_call: true }), fn("clipboard_write", "Put text on the clipboard.", { text: S, name: S }, ["text"], { x_call: true })];
const st = { info: { host: "PC", os: "Windows", home: "C:/Users/me", desktop: "C:/Users/me/Desktop", shell: "powershell", tools } };

export function runCases(O, T, N, C) {
  const fails = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}${got === undefined ? "" : `: got ${JSON.stringify(got)}`}`); };
  const use = (o) => O.readUse(typeof o === "string" ? o : JSON.stringify(o), tools);

  // ---- the list
  const defs = T.toolDefs(st), names = defs.map((d) => d.function.name);
  ok("everyday tools stay described", names.includes("read_file") && names.includes("working_notes"), names);
  ok("tools on call are not described in full", !names.includes("open_item") && names.at(-1) === "use_tool", names);
  const text = defs.at(-1).function.description;
  ok("every one of them is listed", ["open_item", "installed_apps", "clipboard_write"].every((n) => text.includes(`- ${n}: `)), text);
  ok("only the first sentence", text.includes("Open a file on screen") && !text.includes("Never starts"), text);
  ok("nothing is lost", tools.every((t) => names.includes(t.function.name) || defs.at(-1).function.parameters.properties.name.enum.includes(t.function.name)));
  ok("none on call: as before", !T.toolDefs({ info: { tools: [tools[0]] } }).some((d) => d.function.name === "use_tool"));
  ok("no app flags in the request", !JSON.stringify(defs).includes("x_"), JSON.stringify(defs).slice(0, 200));
  ok("a planning step only sees what looks", !T.toolDefs(T.filterTools(st, "read")).at(-1).function.description.includes("open_item"));

  // ---- the call
  let r = use({ name: "open_item" });
  ok("no arguments: the description", r.ok && !r.name && /Never starts programs/.test(r.say) && /"path"/.test(r.say) && /Nothing ran/.test(r.say), r);
  r = use({ name: "open_item", arguments: { path: "C:/a.txt" } });
  ok("arguments: the real tool", r.name === "open_item" && r.args.path === "C:/a.txt", r);
  ok("arguments as text", use({ name: "open_item", arguments: '{"path":"C:/a.txt"}' }).args?.path === "C:/a.txt");
  ok("arguments beside the name", use({ name: "open_item", path: "C:/a.txt" }).args?.path === "C:/a.txt");
  ok("nothing to fill in: it runs", use({ name: "installed_apps" }).name === "installed_apps");
  r = use({ name: "open_item", arguments: {} });
  ok("missing ones are named", !r.ok && /path missing/.test(r.say), r);
  ok("unknown name lists what there is", /installed_apps/.test(use({ name: "nope" }).say) && !use({ name: "nope" }).ok);
  ok("broken arguments", !use("{").ok && !use("[1]").ok && !use({ name: "open_item", arguments: [1] }).ok);
  ok("an everyday tool works through it too", use({ name: "read_file", arguments: {} }).name === "read_file");

  // ---- in place, and in the request
  const raw = '{"name": "open_item", "arguments": {"path": "C:/a.txt"}}';
  const c = O.realCall({ id: "1", name: "use_tool", arguments: raw }, tools);
  ok("it becomes the real call", c.name === "open_item" && c.arguments === '{"path":"C:/a.txt"}' && c.via === raw, c);
  ok("the request keeps the model's words", C.sentArgs(c) === raw, C.sentArgs(c));
  const q = O.realCall({ id: "2", name: "use_tool", arguments: '{"name":"open_item"}' }, tools);
  ok("a question stays use_tool", q.name === "use_tool" && q.said.ok, q);
  ok("other calls stay as they are", O.realCall({ name: "read_file", arguments: "{}" }, tools).via === undefined);
  ok("looking a tool up brings in nothing from the PC", !T.sawLocal({ messages: [{ rounds: [{ calls: [{ name: "use_tool", status: "ok" }] }] }] }));
  const chat = { id: "c", settings: { system: "" }, messages: [{ id: "u", role: "user", content: "open it" }, { id: "a", role: "assistant", content: "Done.", rounds: [{ content: "", calls: [{ ...c, status: "ok", output: "opened" }] }] },
    { id: "u2", role: "user", content: "thanks" }, { id: "a2", role: "assistant", content: "" }] };
  const sent = C.requestBody(chat, 3, chat.messages[3], st).messages.find((x) => x.tool_calls)?.tool_calls[0].function;
  ok("also for the next message", sent?.name === "use_tool" && sent.arguments === raw, sent);

  // ---- notes: one line at a time
  const old = "goal: fix prices\nfound: tax twice\nleft: test";
  let n = N.applyNotes(old, { mode: "change", line: "left:", content: "left: nothing" }, 2000);
  ok("change one line", n.ok && n.text === "goal: fix prices\nfound: tax twice\nleft: nothing", n);
  n = N.applyNotes(old, { mode: "remove", line: "FOUND: tax" }, 2000);
  ok("remove one line", n.ok && n.text === "goal: fix prices\nleft: test", n);
  ok("two lines fit: refused", !N.applyNotes(old, { mode: "remove", line: "t" }, 2000).ok);
  ok("the whole line wins", N.applyNotes("a b\na", { mode: "remove", line: "a" }, 2000).text === "a b");
  ok("none fits: refused", !N.applyNotes(old, { mode: "change", line: "zebra", content: "x" }, 2000).ok);
  ok("line is needed", !N.applyNotes(old, { mode: "remove" }, 2000).ok && !N.applyNotes(old, { mode: "change", line: "left:" }, 2000).ok);
  ok("the last line stays", !N.applyNotes("only", { mode: "remove", line: "only" }, 2000).ok);

  // ---- what the app knows itself
  const call = (name, args, more = {}) => ({ name, arguments: JSON.stringify(args), status: "ok", output: "x", ...more });
  const f = N.factsOf([{ calls: [call("edit_file", { path: "a.py" }), call("run_sandboxed", { script: "t.py", code: "x" }, { exit_code: 1, output: "[exit code 1: ValueError: bad price]\nmore" })] }]);
  ok("files and the failed run", /files changed: a.py/.test(f) && /t\.py failed \(exit code 1: ValueError: bad price\)/.test(f), f);
  ok("a change after the run says so", /before the last change/.test(N.factsOf([{ calls: [call("run_sandboxed", { script: "t.py" })] }, { calls: [call("write_file", { path: "b.py" })] }])));
  ok("a refused change is no change", N.factsOf([{ calls: [call("write_file", { path: "b.py" }, { status: "denied" })] }]) === "");
  ok("facts go with the notes", /Kept by the app: files changed: a.py/.test(N.notesBlockFor("goal", 2000, "files changed: a.py")) && N.notesBlockFor("", 2000, "x") === "");
  ok("without facts as before", N.notesBlockFor("goal", 2000) === N.notesBlockFor("goal", 2000, ""));
  return fails;
}
