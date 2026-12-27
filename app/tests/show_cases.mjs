// Cases for looking at what an AI made (web/js/show/, web/js/lab/steps.js). Browser only: open the app (/?demo), import this
// file and call `await runCases()` ([] = all passed). Files are blob: addresses, so no server is needed.

const js = (n) => import(new URL(`js/${n}.js`, document.baseURI));

/** A box of 2 x 3 x 4 as a binary STL. */
function boxStl() {
  const p = [[0, 0, 0], [2, 0, 0], [2, 3, 0], [0, 3, 0], [0, 0, 4], [2, 0, 4], [2, 3, 4], [0, 3, 4]];
  const f = [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]];
  const v = new DataView(new ArrayBuffer(84 + 50 * f.length));
  v.setUint32(80, f.length, true);
  f.forEach((t, i) => t.forEach((n, k) => p[n].forEach((x, a) => v.setFloat32(84 + 50 * i + 12 + 12 * k + 4 * a, x, true))));
  return v.buffer;
}

export async function runCases() {
  const [mesh, show, steps, tools, lab] = await Promise.all(["show/mesh", "show/show", "lab/steps", "tools", "lab/lab"].map(js));
  const fails = [], ok = (name, good, got) => { if (!good) fails.push(`${name}: ${JSON.stringify(got)}`); };
  const txt = (s) => new TextEncoder().encode(s).buffer;
  const size = async (name, buf, near) => { const m = await mesh.parseMesh(name, buf, near); return [m.tris, ...m.size.map((x) => Math.round(x * 100) / 100)].join(" "); };

  // 3D files
  ok("binary STL", await size("a.stl", boxStl()) === "12 2 3 4", await size("a.stl", boxStl()));
  const ascii = "solid x\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 2 1\nendloop\nendfacet\nendsolid";
  ok("text STL", await size("a.stl", txt(ascii)) === "1 1 2 1", await size("a.stl", txt(ascii)));
  const obj = "v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1/1/1 2//2 3 4\nf -4 -3 -2";
  ok("OBJ, four corners and counting back", (await size("a.obj", txt(obj))).startsWith("3 "), await size("a.obj", txt(obj)));
  const painted = await mesh.parseMesh("a.obj", txt("mtllib my house.mtl\nv 0 0 0\nv 1 0 0\nv 0 5 0\nusemtl red\nf 1 2 3\nusemtl none\nf 1 3 2"), async (n) => { if (n !== "my house.mtl") throw new Error(n); return txt("newmtl red\nKd 1 0 .5"); });
  ok("OBJ: colours from its other file, standing on y", painted.up === "y" && painted.col?.[0] === 1 && painted.col[2] === 0.5 && painted.col[9] === -1, [...painted.col || []]);
  ok("OBJ without that file is still a shape", (await mesh.parseMesh("a.obj", txt("mtllib x.mtl\nv 0 0 0\nv 1 0 0\nv 0 5 0\nusemtl r\nf 1 2 3"), async () => { throw new Error("404"); })).tris === 1, null);
  const ply = "ply\nformat ascii 1.0\nelement vertex 3\nproperty float x\nproperty float y\nproperty float z\nelement face 1\nproperty list uchar int vertex_indices\nend_header\n0 0 0\n5 0 0\n0 6 0\n3 0 1 2\n";
  ok("PLY", (await size("a.ply", txt(ply))).startsWith("1 5 6"), await size("a.ply", txt(ply)));
  for (const [name, buf] of [["a.stl", txt("nonsense")], ["a.obj", txt("v 1 2")], ["a.glb", txt("glTFxxxx")], ["a.3mf", txt("PK")], ["a.stl", new ArrayBuffer(0)]]) {
    const e = await mesh.parseMesh(name, buf).then(() => null, (x) => x);
    ok(`a broken ${name} says so`, e instanceof Error && e.message, String(e));
  }

  // tables and the order of files
  const { rows } = show.rowsOf('a,b\n"x, ""y""",2\r\n3,\n');
  ok("CSV with quotes", JSON.stringify(rows) === '[["a","b"],["x, \\"y\\"","2"],["3",""]]', rows);
  ok("semicolons", show.rowsOf("a;b\n1,5;2").rows[1][0] === "1,5", show.rowsOf("a;b\n1,5;2").rows);
  ok("no more than asked", show.rowsOf("a\nb\nc\nd", 2).more === true, null);
  const F = (path, kind, by) => ({ path, kind, size: 3, ...(by ? { by } : {}) });
  const order = show.sorted([F("in.csv", "table", "test"), F("_picture.png", "picture", "check"), F("a.py", "text"), F("b.png", "picture"), F("b.svg", "picture"), F("g.html", "page")]).map((f) => f.path).join(" ");
  ok("made first, best on top", order === "g.html b.svg b.png a.py _picture.png in.csv", order);

  // the stage: a page runs only after a click, and only locked in
  const host = document.body.appendChild(document.createElement("div"));
  const page = show.showFiles({ base: "about:blank#", files: [F("g.html", "page"), F("x.bin", "other"), ...Array.from({ length: 14 }, (_, i) => F(`f${i}.zip`, "other"))], count: 30 });
  host.append(page);
  ok("nothing runs by itself", !host.querySelector("iframe") && host.querySelector(".show-play"), null);
  host.querySelector(".show-play").click();
  const frame = host.querySelector("iframe");
  ok("locked in", frame?.getAttribute("sandbox") === "allow-scripts allow-pointer-lock", frame?.outerHTML);
  ok("a long list says how long", /Show all 16 files/.test(host.textContent), null);
  [...host.querySelectorAll(".show-more")].at(-1).click();
  ok("then all, and what isn't listed", host.querySelectorAll(".show-file").length === 16 && /14 more aren't listed/.test(host.textContent), host.querySelectorAll(".show-file").length);
  [...host.querySelectorAll(".show-file")].find((b) => b.textContent.includes("x.bin")).click();
  ok("another file ends the game", !host.querySelector("iframe") && /can't be shown here/.test(host.textContent), null);

  // text can't get out of its block, and long text says how much there is
  const evil = "```\n<img src=x onerror=window.__bad=1>\n````\n# big";
  const code = show.codeEl(evil, "md");
  ok("text stays text", !code.querySelector("img, h1") && code.querySelector("code").textContent.trim() === evil, code.innerHTML);
  const long = show.clamp(document.createElement("p"), 50);
  ok("says how much more", /Show all 50 lines/.test(long.textContent), long.textContent);

  // steps
  const ev = [{ kind: "box" }, { kind: "user", content: "do" }, { kind: "response", reasoning: "hm", content: "First", calls: 1, ms: 5 },
    { kind: "tool", name: "write_file", arguments: '{"path":"/work/a.py","content":"x=1"}', status: "ok", output: "Wrote", ms: 3 },
    { kind: "tool", name: "run_command", arguments: '{"command":"python3 a.py"}', status: "ok", output: "boom", exit_code: 1 },
    { kind: "tool", name: "edit_file", arguments: '{"path":"/work/a.py","edits":[{"old_text":"1","new_text":"2"},{"old_text":"3","new_text":""}]}', status: "error", output: "not found" },
    { kind: "cut", output: "too long" }, { kind: "error", message: "engine gone" }, { kind: "response", content: "Done.", calls: [], ms: 2 }, { kind: "done" }];
  const st = steps.stepsOf(ev);
  ok("every step, in order", st.map((s) => s.kind).join(" ") === "think say do do do note note answer", st.map((s) => s.kind));
  const el = steps.stepsEl("k", st), said = el.textContent;
  ok("thinking and results in plain sight", ["hm", "First", "Wrote a.py", "x=1", "python3 a.py", "boom", "failed (exit 1)", "Changed a.py", "too long", "engine gone", "Done."].every((x) => said.includes(x)), said);
  ok("nothing folded away", !el.querySelector("details, [hidden]"), null);
  ok("half an action (still running)", steps.actionOf({ name: "write_file", args: '{"path": "a' }).title === "Wrote", null);
  const v81 = steps.stepsEl("v81", steps.stepsOf([{ kind: "sandbox", network: true, sites: ["a.org"], memory: "1g", ms: 600 }, { kind: "memory", how: "summary", text: "It summed up", summary: "- found **x**" },
    { kind: "tool", name: "working_notes", arguments: '{"mode":"append","section":"findings","content":"seen"}', status: "ok", output: "Saved" }])).textContent;
  ok("the box, the memory and its notes in plain sight", ["only a.org", "1 GB", "It summed up", "found x", "Wrote in its notes", "seen"].every((x) => v81.includes(x)), v81);
  const old = steps.stepsOf(null, { rounds: [{ reasoning: "r", content: "", calls: [{ name: "list_dir", arguments: "{}", output: "a" }] }], answer: "A" });
  ok("runs from before", old.map((s) => s.kind).join(" ") === "think do answer", old);
  const many = steps.stepsEl("m", Array.from({ length: 100 }, (_, i) => ({ kind: "note", text: `n${i}` })));
  ok("a very long one says what is in between", /Show the 60 steps in between/.test(many.textContent), null);
  [...many.querySelectorAll(".show-more")].at(-1).click();
  ok("and shows them", many.querySelectorAll("li").length === 100, many.querySelectorAll("li").length);

  // the list of a run, and "Look at" in a chat
  const g = lab.glanceText("## Done\n**Saved** `my_file.py`: 2 * 3 * 4\n\n| a | b |\n|---|---|\n| 1 | 2 |\n```\ncode\n```");
  ok("beginning of an answer", g === "Done Saved my_file.py: 2 * 3 * 4 a, b 1, 2 code", g);
  const C = (name, args, output = "") => tools.madeBy({ name, status: "ok", arguments: JSON.stringify(args), output });
  ok("a picture", C("write_file", { path: "C:\\a\\b.svg" })?.name === "b.svg", null);
  ok("code has its own card", C("write_file", { path: "a.py" }) === null, null);
  ok("files from the sandbox", C("run_sandboxed", { save_to: "C:\\o" }, "ok\n[saved 3 new files to C:\\o\\run 1]")?.path === "C:\\o\\run 1", null);
  ok("a script that only prints that", C("run_sandboxed", {}, "[saved 3 new files to C:\\Windows]") === null, null);
  ok("not while it runs", tools.madeBy({ name: "write_file", status: "running", arguments: '{"path":"a.svg"}' }) === null, null);
  host.remove();
  return fails;
}
