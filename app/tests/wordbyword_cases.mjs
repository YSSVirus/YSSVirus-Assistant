// Word by word (web/js/lab/words.js): the numbers behind each piece, the tool it picked, and "what if".
// In the browser at /web/?demo: (await import("/tests/run_browser_cases.mjs")).runAll(["wordbyword"]) → [] = passed.
const until = async (fn, ms = 6000) => { for (const t = Date.now(); Date.now() - t < ms; await new Promise((r) => setTimeout(r, 20))) { const v = fn(); if (v) return v; } return null; };
const utf = (t) => [...new TextEncoder().encode(t)];
const one = (t, p, alts = [], bytes = utf(t)) => ({ token: t, bytes, logprob: Math.log(p), top_logprobs: [[t, p], ...alts].map(([a, q]) => ({ token: a, bytes: a === t ? bytes : utf(a), logprob: Math.log(q) })) });

export async function runCases(W, app) {
  const fails = [], $ = (s) => document.querySelector(s), all = (s) => [...document.querySelectorAll(s)];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}: got ${JSON.stringify(got)?.slice(0, 300)}`); };
  const near = (a, b) => Math.abs(a - b) < 1e-6;

  // ---- the numbers
  const p = W.pieces([one("The", .6, [["A", .3]]), one(" sky", .2, [[" sea", .7]])]);
  ok("chances", near(p[0].p, .6) && p[0].alts.length === 2 && near(p[1].alts[0].p, .7) && p[1].alts[0].t === " sea", p);
  const e = utf("é"), smile = utf("😀");
  const s = W.pieces([one("caf", 1), one("?", .5, [], e.slice(0, 1)), one("?", .5, [], e.slice(1)), one("?", 1, [], smile.slice(0, 2)), one("?", 1, [], smile.slice(2)), one("!", 1)]);
  ok("a sign in several pieces is one", s.map((x) => x.t).join("|") === "caf|é|😀|!" && near(s[1].p, .25), s.map((x) => x.t));
  ok("odd data", W.pieces(null).length === 0 && W.pieces([null, 3, { token: "x" }]).length === 1);
  const sum = W.summary(p);
  ok("in short", sum.words === 2 && sum.pieces === 2 && sum.other === 1 && sum.sure === 0 && sum.hard.length === 2 && sum.hard[0] === 0, sum);
  ok("nothing written", W.summary([]).sure === 0);
  ok("percent", W.percent(1) === "100%" && W.percent(.994) === "99%" && W.percent(.034) === "3.4%" && W.percent(.00001) === "<0.1%", [W.percent(1), W.percent(.994), W.percent(.034)]);

  // ---- which tool, when names share their start
  const names = ["read_file", "read_url", "list_dir", "search_files"];
  const call = W.pieces([one("I read_ ", 1), one("<function", 1), one("=read", .8, [["=list", .15], ["=search", .04], ["=x", .01]]), one("_file", .75, [["_url", .25]]), one(">", 1)]);
  const c = W.toolChances(call, "read_file", names), at = (n) => c.list.find((x) => x.tools.join() === n)?.p;
  ok("each tool's chance", near(at("read_file"), .6 / .99) && near(at("read_url"), .2 / .99) && near(at("list_dir"), .15 / .99) && near(at("search_files"), .04 / .99) && c.list[0].tools[0] === "read_file" && c.list.length === 4, c);
  ok("whole name in one piece", near(W.toolChances(W.pieces([one("list_dir", .9, [["read", .1]])]), "list_dir", names).list[1].p, .1));
  ok("a shared start names both", W.toolChances(W.pieces([one("list_dir", .9, [["read", .1]])]), "list_dir", names).list[1].tools.length === 2);
  // it wanted "search_file", which doesn't exist: the engine then allows only the s
  const forced = W.toolChances(W.pieces([one("=search", 1), one("_file", .2, [["_memory", .8]]), one("s", .0001, [[">", .99]])]), "search_files", ["search_files", "search_memory"]);
  ok("a letter the engine forced doesn't count against it", near(forced.list[1].p, .2) && near(forced.list[0].p, .8), forced);
  ok("no such name", W.toolChances(call, "browser", names) === null);

  // ---- the page
  const keep = app.prefs.wordButton;
  app.setPref("wordButton", undefined);
  const req = app.api.req; // the demo has no Lab of its own
  app.api.req = function (m, path, ...rest) { return path.startsWith("/api/lab") ? Promise.resolve({ profiles: {}, tests: [], suites: [], runs: [], datasets: [], docker: { ok: true }, job: null }) : req.call(this, m, path, ...rest); };
  $("#lab-btn").click();
  const tab = await until(() => all("#lab-tabs button").find((x) => x.textContent === "Word by word"));
  ok("a tab", !!tab);
  tab?.click();
  const box = await until(() => $("#wb-ask"));
  box.value = "Name a colour"; box.dispatchEvent(new Event("input"));
  const press = (t, root = ".wb") => all(`${root} button`).find((x) => x.textContent === t)?.click();
  press("Ask");
  await until(() => $(".wb-facts") && all(".wb button").some((x) => x.textContent === "Ask"));
  const word = all(".wb-text [data-i]").find((x) => x.textContent === " blue");
  ok("an answer in pieces", !!word && all(".wb-text [data-i]").length > 4, $(".wb-out")?.textContent);
  ok("unsure ones stand out", word?.dataset.s === "3" && all(".wb-text [data-i]")[0].dataset.s === "0", word?.dataset.s);
  word?.click();
  ok("what it almost wrote", /green/.test($(".wb-card")?.textContent) && /45%/.test($(".wb-card")?.textContent), $(".wb-card")?.textContent);
  $(".wb-text [data-i][aria-pressed=true]").dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }));
  ok("arrow keys", document.activeElement?.closest(".wb-text") && document.activeElement.getAttribute("aria-pressed") === "true" && document.activeElement.textContent !== " blue", document.activeElement?.textContent);
  all(".wb-text [data-i]").find((x) => x.textContent === " blue").click();
  press("What if?", ".wb-card");
  await until(() => $(".wb-branch .wb-text") && all(".wb button").some((x) => x.textContent === "Ask"));
  ok("another way", /green/.test($(".wb-branch")?.textContent) && $(".wb-start")?.textContent === "The sky is green", $(".wb-branch")?.textContent);
  const see = $(".wb select");
  see.value = "actions"; see.dispatchEvent(new Event("change"));
  press("Ask");
  await until(() => /Nothing was carried out/.test($(".wb-out")?.textContent));
  ok("the action it picked", /The action it picked/.test($(".wb-out")?.textContent) && all(".wb-bar").length > 1, $(".wb-out")?.textContent);
  ok("no word null", !/null|undefined|NaN/.test($(".wb").textContent), $(".wb").textContent);
  ok("fits", $("#lab-body").scrollWidth <= $("#lab-body").clientWidth + 1, [$("#lab-body").scrollWidth, $("#lab-body").clientWidth]);

  // ---- the button in chats: off unless wanted
  const chat = { messages: [{ role: "user", content: "One" }, { role: "assistant", content: "Two" }, { role: "user", content: "Three" }, { role: "assistant", content: "Four", id: "z" }] };
  ok("from a chat", W.wordsFrom(chat, chat.messages[3]) && !W.wordsFrom({ messages: [chat.messages[1]] }, chat.messages[1]));
  document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
  const had = app.chat.messages;
  app.chat.messages = [{ id: "wa", role: "user", content: "What is a tomato?" }, { id: "wb", role: "assistant", content: "A fruit.", variants: [], vi: 0 }];
  app.rerender();
  ok("the answer is there", !!$("[data-act=dataset]"));
  ok("not there by default", !$("[data-act=words]"));
  app.setPref("wordButton", true); app.rerender();
  ok("there when switched on", !!$("[data-act=words]"));
  $("[data-act=words]")?.click();
  await until(() => !$("#lab").hidden && $("#wb-ask"));
  ok("it brings the question along", $("#wb-ask")?.value === "What is a tomato?", $("#wb-ask")?.value);
  document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
  app.chat.messages = had;
  app.setPref("wordButton", keep); app.rerender();
  app.api.req = req;
  return fails;
}
