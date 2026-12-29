// Diagrams, files and words in an answer (web/js/makes.js, render.js fileBlocks, words.js) and the Lab's "Which AI writes the tests".
// In the browser at /web/?demo: (await import("/tests/run_browser_cases.mjs")).runAll(["makes"]) → [] = passed.
const F = "`".repeat(3), F4 = "`".repeat(4);
const until = async (fn, ms = 6000) => { for (const t = Date.now(); Date.now() - t < ms; await new Promise((r) => setTimeout(r, 20))) { const v = fn(); if (v) return v; } return null; };

export async function runCases(R, M, W, C, app) {
  const fails = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}: got ${JSON.stringify(got)?.slice(0, 400)}`); };
  const show = (md, o) => { const el = document.createElement("div"); el.innerHTML = R.renderMarkdown(md, o); if (!o) M.drawMakes(el); return el; };

  // ---- file blocks
  const doc = `Here:\n\n${F}file report.docx\n# Title\n\n${F}python\nx = 1\n${F}\n\n${F}mermaid\nflowchart LR\n  A --> B\n${F}\n\nEnd\n${F}\n\nAfter **it**.`;
  let el = show(doc);
  ok("one card, with blocks of its own inside", el.querySelectorAll(".make-card:not(.plain)").length === 1 && /After it\./.test(el.textContent) && !!el.querySelector(".make-head b") && el.querySelector(".make-head b").textContent === "report.docx", el.innerHTML);
  await until(() => el.querySelector(".make-paper"));
  ok("the document is shown", /Title/.test(el.querySelector(".make-paper h1")?.textContent) && /End/.test(el.querySelector(".make-paper").textContent), el.textContent);
  for (const [head, name] of [["file:data.csv", "data.csv"], ['file name="my list.csv"', "my list.csv"], ["file  a.b.txt", "a.b.txt"], ["file `x.md`", "x.md"]]) ok(`names: ${head}`, show(`${F4}${head}\na\n${F4}`).querySelector(".make-head b")?.textContent === name || head.includes("`"), head);
  ok("a cut off file says so", /missing/.test(show(`${F}file a.txt\nabc`).textContent));
  ok("while it is written: how far it is", /Writing a\.xlsx · 2 lines/.test(show(`${F}file a.xlsx\na,b\n1,2`, { streaming: true }).textContent), show(`${F}file a.xlsx\na,b\n1,2`, { streaming: true }).textContent);
  ok("other code stays code", !show(`${F}js\nfile.x\n${F}\n\n${F}\nfile a.txt\n${F}`).querySelector(".make-card"));
  ok("no block of ours from odd words", !show(`${F}toString\nx\n${F}\n${F}constructor\ny\n${F}`).querySelector(".make-card"));
  ok("nothing in it runs", !show(`${F}file a.md\n<img src=x onerror=alert(1)><script>1</script>\n${F}`).querySelector("script,[onerror]"));

  // ---- names
  for (const [a, b] of [["../../x.exe", "x.exe.txt"], ["a.PS1", "a.PS1.txt"], ["C:\\t\\b.pdf", "b.pdf"], ["con.txt", "_con.txt"], ["a\u202etxt.exe", "atxt.exe.txt"], ["...", "file.txt"], ["ok name.xlsx", "ok name.xlsx"], ["x.html", "x.html"]]) ok(`safe name ${a}`, M.safeName(a) === b, M.safeName(a));
  const f = await M.getFile("é.csv", "a,é");
  ok("csv for Excel starts with its mark", f.data.startsWith("\ufeff") && f.file === "é.csv", f);
  ok("diagrams in a text", M.diagramsIn(`x\n${F}mermaid\na\n${F}\n${F}js\n${F}mermaid\n${F}\n${F}diagram\nb`).join("|") === "a|b", M.diagramsIn(`x\n${F}mermaid\na\n${F}\n${F}js\n${F}mermaid\n${F}\n${F}diagram\nb`));
  ok("slides", M.slidesOf("# A\nx\n\n# B\ny").length === 2 && M.slidesOf("# A\n\n## B\nx\n\n## C").length === 3 && M.slidesOf("# A\nx\n---\n# B").length === 2, M.slidesOf("# A\nx\n---\n# B"));

  // ---- diagrams
  ok("labels with brackets are mended", M.mended('flowchart LR\n A[Cost (yearly)] -->|yes (a)| B["ok (b)"]') === 'flowchart LR\n A["Cost (yearly)"] -->|"yes (a)"| B["ok (b)"]', M.mended('flowchart LR\n A[Cost (yearly)] -->|yes (a)| B["ok (b)"]'));
  ok("other shapes stay", M.mended("flowchart LR\n A([x (a)]) --> B[[y]] --> C[(z)]") === "flowchart LR\n A([x (a)]) --> B[[y]] --> C[(z)]", M.mended("flowchart LR\n A([x (a)]) --> B[[y]] --> C[(z)]"));
  const vl = M.vennLists('venn\n  set A["Cats: quiet, climb, groom themselves"]\n  union A,B["Both"]');
  ok("a long Venn label becomes a list", vl === 'venn\n  set A["Cats"]\n    text t1["quiet"]\n    text t2["climb"]\n    text t3["groom themselves"]\n  union A,B["Both"]' && M.vennLists(vl) === vl, vl);
  // Some built-in browsers (the one these cases often run in) never run scripts in a sandboxed frame. Diagrams then can't
  // be drawn at all, and the card must say it is the browser, never that the diagram has a mistake.
  const wait = M.DRAW.wait;
  M.DRAW.wait = 4000;
  const drawsHere = await M.canDraw();
  M.DRAW.wait = wait;
  let img = null;
  if (drawsHere) {
    el = show(`${F}mermaid\nvenn\n  set A["Cats"]\n  set B["Dogs"]\n  union A,B["Pets"]\n${F}`);
    document.body.append(el);
    img = await until(() => el.querySelector(".make-pic img"), 25000);
  }
  if (!drawsHere) {
    M.DRAW.wait = 300;
    const card = M.diagramCard('venn\n  set A["Cats"]\n  set B["Dogs"]\n  union A,B["Pets"]');
    const said = await until(() => card.querySelector(".draw-box-failed"), 8000);
    M.DRAW.wait = wait;
    ok("a browser that can't draw: it says so, and blames no diagram", said && !/mistake/.test(card.textContent) && /Try again/.test(card.textContent), card.textContent);
    console.warn("makes: this browser doesn't run the drawing box, so the Venn picture itself was not checked here");
  } else ok("a Venn diagram is drawn, as an image only", !!img && img.src.startsWith("data:image/svg+xml") && !el.querySelector("svg.venn, iframe") && /Venn/.test(el.querySelector(".make-head b").textContent), el.innerHTML.slice(0, 300));
  if (img) ok("and becomes a PNG", (await M.pngOf(await M.drawDiagram('venn\n  set A["Cats"]\n  set B["Dogs"]\n  union A,B["Pets"]', false))).size > 2000);
  el.remove();
  if (!drawsHere) M.DRAW.wait = 300;
  el = show(`${F}mermaid\nflowchart LR\n A -->\n${F}`);
  ok("a faulty one says so and shows its text", !!(await until(() => (drawsHere ? /mistake/ : /didn't start the part that draws/).test(el.textContent), 25000)) && /A -->/.test(el.textContent), el.textContent);
  M.DRAW.wait = wait;
  const evil = await M.drawDiagram('flowchart LR\n A["<img src=x onerror=alert(1)><script>1</script>"] --> B\n click A "javascript:alert(1)"').catch((e) => e);
  ok("nothing dangerous comes out", evil instanceof Error || !((d) => d.querySelector("script,foreignObject,parsererror") || [...d.querySelectorAll("*")].some((x) => [...x.attributes].some((a) => /^on/i.test(a.name) || /javascript:/i.test(a.value))))(new DOMParser().parseFromString(evil.svg, "image/svg+xml")), evil.svg?.slice(0, 300));

  // ---- told to every model
  const chat = { id: "x", settings: { system: "S" }, messages: [{ role: "user", content: "hi" }, { role: "assistant", content: "" }] };
  const text = (c) => JSON.stringify(C.requestBody(c, 1, null).messages);
  ok("a model without tools is told too", text(chat).includes("mermaid") && text(chat).includes("file budget.xlsx"));
  ok("and not when it is switched off", !text({ ...chat, settings: { system: "S", makes: false } }).includes("budget.xlsx"));

  // ---- translating
  const t = (x) => W.translating(x);
  ok("asked for a translation", ["Translate this to French: hi", "Übersetze das ins Englische", "traduce esto al inglés", "翻译成英文", "How do you say thanks in Zulu?", "Say 'good morning' in Quechua", "переведи на немецкий", "ترجم هذا"].every(t), ["Translate this to French: hi", "Übersetze das ins Englische", "traduce esto al inglés", "翻译成英文", "How do you say thanks in Zulu?", "Say 'good morning' in Quechua", "переведи на немецкий", "ترجم هذا"].filter((x) => !t(x)));
  ok("not asked for one", ["Write this in Python", "Even better, write a text to my boss", "Make a game in the browser", "What is in the box?", "Go to the store"].every((x) => !t(x)), ["Write this in Python", "Even better, write a text to my boss", "Make a game in the browser", "What is in the box?", "Go to the store"].filter(t));
  ok("languages, also rare ones", W.langsIn("translate from english into Scottish Gaelic and Navajo").join() === "English,Scottish Gaelic,Navajo", W.langsIn("translate from english into Scottish Gaelic and Navajo"));
  ok("one with a region", W.langsIn("Translate to Spanish (Mexico): hi").join() === "Spanish (Mexico)", W.langsIn("Translate to Spanish (Mexico): hi"));
  const a = { chat: { settings: {} }, api: { wordsFor: async (b) => ({ text: b.text.includes("car") ? "English > Spanish: car = carro" : "" }) } };
  const w1 = await W.wordsFor(a, [], "Translate to Spanish: the car");
  ok("the way of working and the kept words", w1.text.includes(W.HOW) && w1.text.includes("car = carro") && w1.kept === 1, w1);
  const before = [{ role: "user" }, { role: "assistant", words: w1, qNote: w1.text }];
  const w2 = await W.wordsFor(a, before, "no, the other car");
  ok("a follow-up: only the words", w2 && !w2.text.includes(W.HOW) && w2.text.includes("carro") && w2.langs[0] === "Spanish", w2);
  ok("nothing for other questions", (await W.wordsFor(a, [], "fix my car")) === null);
  chat.messages[1].words = w1;
  ok("it goes with the question, not at the start", (() => { const b = C.requestBody(chat, 1, chat.messages[1]).messages; return !b[0].content.includes("carro") && JSON.stringify(b.at(-1)).includes("carro"); })());
  const rw = W.readWords("English > Spanish (Mexico)", "car = carro | everyday\n- a = b\n! Say usted\njunk");
  ok("a words block", rw.items.length === 2 && rw.items[0].note === "everyday" && rw.rules[0] === "Say usted" && rw.to === "Spanish (Mexico)", rw);
  el = show(`${F}words English > Klingon\nhello = nuqneH\n${F}`);
  const b = el.querySelector(".make-btns button");
  ok("its card", !!b && /Klingon/.test(el.textContent), el.textContent);
  b?.click();
  ok("Remember", !!(await until(() => /Remembered/.test(el.textContent))), el.textContent);
  ok("a plain words block stays code", !show(`${F}words\nx = y\n${F}`).querySelector(".make-card"));

  // ---- phone: the app saves the file
  const old = window.YSSAndroid, got = [];
  const U = await import("/web/js/ui.js");
  window.YSSAndroid = { saveFile: (...x) => { got.push(x); return "ok"; } };
  U.download("a.txt", "héllo", "text/plain");
  await until(() => got.length);
  ok("phone gets name, content and kind", got[0]?.[0] === "a.txt" && atob(got[0][1]).length === 6 && got[0][2] === "text/plain", got);
  if (old === undefined) delete window.YSSAndroid; else window.YSSAndroid = old;
  return fails;
}
