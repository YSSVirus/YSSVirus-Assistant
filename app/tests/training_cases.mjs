// Train a model (web/js/lab/train.js): Fast or Simple picked first (one greyed when it doesn't fit), the switch when both
// are there, a new model, the live curve and samples, stop / carry on / use in chats. /api/training is a stand-in here.
// In the browser at /web/?demo: (await import("/tests/run_browser_cases.mjs")).runAll(["training"]) → [] = passed.
const until = async (fn, ms = 6000) => { for (const t = Date.now(); Date.now() - t < ms; await new Promise((r) => setTimeout(r, 20))) { const v = fn(); if (v) return v; } return null; };

const way = (w, o = {}) => ({ name: `train_${w}`, way: w, title: w === "fast" ? "Training: Fast" : "Training: Simple", what: w === "fast" ? "Trains on the graphics card (GTX 1060). Much quicker." : "Trains on the processor.",
  can: true, why: "", build: w === "fast" ? "cu126" : "cpu", build_label: w === "fast" ? "CUDA 12.6" : "processor", mb: w === "fast" ? 2634 : 137, installed: false, installed_build: "", better: false, parts: [], busy: false, step: "", ...o });
const SIZES = { tiny: { label: "Tiny", what: "About 1 million parameters.", params: 1300000, steps: 2000, layers: 4, context: 256 },
  small: { label: "Small", what: "About 6 million.", params: 6500000, steps: 5000, layers: 6, context: 512 }, medium: { label: "Medium", what: "About 30 million.", params: 30000000, steps: 20000, layers: 8, context: 512 } };

export async function runCases(app) {
  const fails = [], $ = (s) => document.querySelector(s), all = (s) => [...document.querySelectorAll(s)];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}: got ${JSON.stringify(got)?.slice(0, 300)}`); };
  const S = { ways: [way("fast", { can: false, why: "The GT 730 is too old for PyTorch." }), way("simple")], active: null, job: null, runs: [], running: null, run: null, posts: [], lib: [] };
  const view = () => ({ kit: { ways: S.ways, active: S.active, job: S.job }, sizes: SIZES, runs: S.runs, running: S.running, can_edit: true });
  const req = app.api.req, lib = app.api.libraryAct;
  app.api.req = function (m, path, body, ...rest) {
    if (path.startsWith("/api/lab")) return Promise.resolve({ profiles: {}, tests: [], suites: [], runs: [], datasets: [{ name: "good", rows: 12 }], docker: { ok: true }, job: null });
    if (path === "/api/training" && m === "GET") return Promise.resolve(view());
    if (path.startsWith("/api/training/")) return Promise.resolve(S.run);
    if (path === "/api/training") {
      S.posts.push(body);
      if (body.action === "way") { S.active = body.way; return Promise.resolve(view()); }
      if (body.action === "start") {
        if (!body.name) return Promise.reject(new Error("give it a short name: small letters, digits, dots and dashes"));
        S.running = "aaaaaaaaaaaa";
        S.run = { id: S.running, job: { name: body.name, size: body.size, way: S.active, sources: ["3 of your chats"] }, running: true, state: "training", text: "Training", step: 120, steps: body.steps,
          loss: 4.21, val: 4.4, best: 4.4, params: 1300000, tok_s: 5200, eta_s: 400, curve: [[10, 7.6], [60, 5.9], [120, 4.21]], evals: [[100, 4.4]],
          samples: [{ step: 100, text: "The cat sat on teh mat" }], has_model: false, can_resume: false };
        S.runs = [{ id: S.running, name: body.name, size: body.size, way: S.active, created: 1, state: "training", running: true, step: 120, steps: body.steps, loss: 4.21 }];
        return Promise.resolve(S.run);
      }
      if (body.action === "stop") { Object.assign(S.run, { running: false, state: "stopped", text: "Stopped; it can carry on later", has_model: true, can_resume: true, val: 7.66, best: 4.73, pieces: 16785, evals: [[100, 4.73], [200, 6.1], [300, 7.66]] }); Object.assign(S.run.job, { batch: 8, config: { context: 512 } }); S.running = null; S.runs[0].running = false; S.runs[0].state = "stopped"; return Promise.resolve(S.run); }
      if (body.action === "use") { S.run.job.model = S.run.job.name; return Promise.resolve({ model: S.run.job.name, profile: S.run.job.name }); }
      return Promise.resolve(view());
    }
    return req.call(this, m, path, body, ...rest);
  };
  app.api.libraryAct = (body) => { S.lib.push(body); S.job = { state: "running", way: "simple", step: "Downloading PyTorch 2.14.1 (processor)", done: 40e6, total: 137e6 }; return Promise.resolve({}); };
  const press = (t, root = ".tr") => all(`${root} button`).find((x) => x.textContent.trim() === t || x.textContent.trim().startsWith(t));
  const answer = async (yes) => { const d = await until(() => $("#dialog[open]")); d?.querySelector(yes ? "button[value=ok]" : "button[value=cancel]")?.click(); await until(() => !$("#dialog[open]")); };
  try {
    $("#lab-btn").click();
    const tab = await until(() => all("#lab-tabs button").find((x) => x.textContent === "Train a model"));
    ok("a tab", !!tab);
    tab?.click();
    await until(() => $(".tr-way"));
    const cards = all(".tr-way");
    ok("both ways listed", cards.length === 2, cards.map((c) => c.textContent));
    ok("the one that doesn't fit is greyed, with why", cards[0].dataset.off === "true" && /too old/.test(cards[0].textContent) && /Doesn't fit this PC/.test(cards[0].textContent) && !$("#tr-get-fast"), cards[0].textContent);
    ok("a clear first choice", /First pick how it trains/.test($(".tr-ways").textContent));
    ok("nothing to fill in before one is there", !$("#tr-name"));
    ok("its size on the button", /137 MB/.test($("#tr-get-simple")?.textContent), $("#tr-get-simple")?.textContent);
    $("#tr-get-simple").click();
    await answer(false);
    ok("asks before downloading", S.lib.length === 0);
    $("#tr-get-simple").click();
    const text = (await until(() => $("#dialog[open]")))?.textContent || "";
    ok("says what and from where", /download\.pytorch\.org/.test(text) && /checksum/.test(text) && /137 MB/.test(text), text);
    await answer(true);
    await until(() => S.lib.length);
    ok("installed through the Repo", S.lib[0]?.action === "install" && S.lib[0].names.join() === "train_simple", S.lib);
    await until(() => /Downloading PyTorch/.test($(".tr")?.textContent), 4000);
    ok("progress shows", /Downloading PyTorch/.test($(".tr").textContent) && !!$(".tr-way progress"), $(".tr-ways")?.textContent);

    // installed: Simple, then both
    S.job = { state: "done", way: "simple" };
    S.ways = [way("fast"), way("simple", { installed: true })];
    S.active = "simple";
    tab.click(); // drawn afresh with the new answer
    await until(() => $("#tr-name"));
    ok("the form is there now", !!$("#tr-name") && !$(".tr-ways .seg"));
    S.ways = [way("fast", { installed: true }), way("simple", { installed: true })];
    tab.click();
    const seg = await until(() => $(".tr-ways .seg"));
    ok("a switch when both are there", !!seg && seg.querySelector("[aria-pressed=true]")?.textContent.startsWith("Simple"), seg?.textContent);
    [...seg.querySelectorAll("button")].find((b) => b.textContent.startsWith("Fast")).click();
    await until(() => $(".tr-ways .seg [aria-pressed=true]")?.textContent.startsWith("Fast"));
    ok("switched on the fly", S.posts.at(-1)?.action === "way" && S.posts.at(-1).way === "fast" && $(".tr-ways .seg [aria-pressed=true]")?.textContent.startsWith("Fast"));
    ok("Fast offers to free the card", /Unload the chat model/.test($(".tr-new")?.textContent));

    // a new model
    press("Start training", ".tr-new").click();
    await until(() => S.posts.some((p) => p.action === "start"));
    ok("a name is needed", !S.running && S.posts.at(-1).name === "");
    const name = $("#tr-name");
    name.value = "My-Fox"; name.dispatchEvent(new Event("input"));
    [...document.querySelectorAll(".tr-new .seg button")].find((b) => b.textContent === "Small").click();
    await until(() => /6\.5 million/.test($(".tr-new").textContent));
    ok("sizes say what they are", /6\.5 million parameters/.test($(".tr-new").textContent));
    const t = $("#tr-text"); t.value = "Some text to learn"; t.dispatchEvent(new Event("input"));
    ok("lab training data offered", !!$("#tr-dataset") && /good \(12 examples\)/.test($("#tr-dataset").textContent));
    press("Start training", ".tr-new").click();
    await until(() => $(".tr-run"));
    const st = S.posts.find((p) => p.action === "start" && p.name);
    ok("what it starts with", st?.name === "my-fox" && st.size === "small" && st.steps === 5000 && st.free_card === true
      && st.sources.map((x) => x.kind).join() === "chats,text", st);
    ok("live numbers", /4\.210/.test($(".tr-nums").textContent) && /120 of 5,000 steps/.test($(".tr-prog").textContent) && /7 min left/.test($(".tr-prog").textContent), $(".tr-run")?.textContent);
    ok("a curve with a legend", !!$(".tr-chart path.tr-line") && all(".tr-chart .tr-dot").length === 1 && /Loss while training/.test($(".tr-legend").textContent), $(".tr-fig")?.innerHTML?.slice(0, 200));
    ok("the curve as a table", all(".tr-table tbody tr").length === 3);
    const hit = $(".tr-chart rect"), box = hit.getBoundingClientRect();
    hit.dispatchEvent(new PointerEvent("pointermove", { clientX: box.right - 2, clientY: box.top + 5, bubbles: true }));
    ok("hover shows the values", !$(".tr-tip").hidden && /Step 120/.test($(".tr-tip").textContent) && /4\.210/.test($(".tr-tip").textContent), $(".tr-tip")?.textContent);
    ok("what it writes", /teh mat/.test($(".tr-samples").textContent));
    ok("no by-heart note while it still learns", !$(".tr-warn"));
    ok("listed", /my-fox/.test($(".tr-list").textContent));
    press("Stop and save").click();
    await until(() => press("Carry on"));
    ok("stopped: carry on, use in chats", !!press("Carry on") && !!press("Use in chats") && !press("Stop and save"));
    ok("says when it learns the text by heart", /by heart/.test($(".tr-warn")?.textContent) && /4\.73/.test($(".tr-warn").textContent) && /7\.66/.test($(".tr-warn").textContent) && /about 29 times/.test($(".tr-warn").textContent), $(".tr-warn")?.textContent);
    press("Use in chats").click();
    await until(() => /profile "my-fox"/.test($(".tr-run").textContent));
    ok("in chats", /profile "my-fox"/.test($(".tr-run").textContent) && !!press("Update it in chats"));
    press("Train a copy on new text").click();
    await until(() => /Train "my-fox" further/.test($(".tr").textContent));
    ok("training further keeps its size", !$("#tr-name") && /Train "my-fox" further/.test($(".tr-new").textContent));
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
  } finally {
    app.api.req = req;
    app.api.libraryAct = lib;
  }
  return fails;
}
