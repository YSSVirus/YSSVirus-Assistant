// Project memory in a chat (web/js/projects.js, v73): which files a question is about, that the overview goes with the
// question once, and that everything before it in the request stays as it was.
const BS = String.fromCharCode(92), P = ["C:", "work", "shop", "main.py"].join(BS);
const def = (name) => ({ type: "function", x_risky: false, function: { name, description: name, parameters: { type: "object", properties: {} } } });
const st = { target: "here", info: { host: "PC", os: "Windows", home: "C:/Users/me", desktop: "C:/Users/me/Desktop", shell: "powershell", tools: [def("read_file")] } };
const read = (path, status = "ok") => ({ role: "assistant", content: "x", rounds: [{ content: "", calls: [{ id: "1", name: "read_file", status, arguments: JSON.stringify({ path }), output: "a" }] }] });

export async function runCases(J, T, C) {
  const fails = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}${got === undefined ? "" : `: got ${JSON.stringify(got)}`}`); };

  ok("a path in the question", J.pathsOf([], `Look at ${P}, please.`)[0] === P, J.pathsOf([], `Look at ${P}, please.`));
  const spaced = ["C:", "my work", "a.py"].join(BS);
  ok("a quoted path with spaces", J.pathsOf([], `Fix "${spaced}" now`)[0] === spaced, J.pathsOf([], `Fix "${spaced}" now`));
  ok("else the newest file used", J.pathsOf([read("C:/a/1.py"), read("C:/b/2.py")], "go on")[0] === "C:/b/2.py");
  ok("a refused read is no sign", J.pathsOf([read("C:/a/1.py", "error")], "go on").length === 0);
  ok("no paths at all", J.pathsOf([], "how are you / what's up?").length === 0, J.pathsOf([], "how are you / what's up?"));

  let asked = null;
  const app = { api: { projectFor: async (b) => { asked = b; return { project: { root: "C:/work/shop", text: "Project folder C:/work/shop: main.py: draw()", more: 1 } }; } } };
  const got = await J.projectFor(app, {}, [read(P)], "go on", st);
  ok("it asks about that file", asked?.paths[0] === P && got.root === "C:/work/shop" && got.more === undefined, { asked, got });
  asked = null;
  ok("not without file tools", await J.projectFor(app, {}, [read(P)], "go on", null) === null && await J.projectFor(app, {}, [read(P)], "go on", { ...st, memoryOnly: true }) === null && !asked);
  ok("no path, no question to the server", await J.projectFor(app, {}, [], "hello", st) === null && !asked);
  ok("a failure never stops the answer", await J.projectFor({ api: { projectFor: async () => { throw new Error("x"); } } }, {}, [read(P)], "", st) === null);
  const before = [{ role: "user", content: "a" }, { ...read(P), project: { text: got.text }, qNote: `[Note ${got.text}]` }];
  ok("the same text isn't sent twice", await J.projectFor(app, {}, before, "go on", st) === null);
  ok("again once that one was shortened", !!(await J.projectFor(app, {}, [before[0], { ...before[1], qNote: undefined }], "go on", st)));

  const chat = (project) => ({ id: "pj", settings: { system: "" }, messages: [{ id: "u", role: "user", content: "fix it" }, { id: "a", role: "assistant", content: "", ...(project ? { project } : {}) }] });
  const a = ((c) => C.requestBody(c, 1, c.messages[1], st))(chat(got)), b = ((c) => C.requestBody(c, 1, c.messages[1], st))(chat(null));
  ok("it goes with the question", a.messages.at(-1).role === "user" && a.messages.at(-1).content.includes(got.text), a.messages.at(-1));
  ok("nothing else changes", JSON.stringify(a.messages.slice(0, -1)) === JSON.stringify(b.messages.slice(0, -1)) && JSON.stringify(a.tools) === JSON.stringify(b.tools));
  ok("without one, as before", !b.messages.at(-1).content.includes("Project folder"));
  // how much to think: words with the question, fixed for the whole answer, and nothing at all unless chosen
  const think = (set, own) => { const c = chat(null); c.settings.think = set; if (own) c.messages[1].think = own; return C.requestBody(c, 1, c.messages[1], st); };
  ok("full: nothing changes", JSON.stringify(think(undefined)) === JSON.stringify(b));
  const t = think("short", "auto");
  ok("the choice as the answer started", t.messages.at(-1).content.includes("How much to think") && !t.messages.at(-1).content.includes("Think briefly"), t.messages.at(-1));
  ok("the start stays the same", JSON.stringify(t.messages.slice(0, -1)) === JSON.stringify(b.messages.slice(0, -1)));
  ok("file names count as things from the PC", T.sawLocal({ messages: [{ project: got }] }));
  ok("a chip only when there is one", !!J.projectChip({ project: got }) && J.projectChip({}) === null);
  return fails;
}
