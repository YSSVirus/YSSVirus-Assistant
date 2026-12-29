// Cases for the Models page (v78, web/js/modelpage/models.js): Pick for me, makers and tags, the safety check. Browser only:
// open the app (/?demo) and call `await runCases()` ([] = all passed). The server is a stand-in; test_models_safety.py has the real one.

const fit = (level) => ({ level, reason: `reason ${level}` });
const org = (vendor, by, trust, changed = false) => ({ vendor, by, org: by, trust, changed, verified: false });

export async function runCases() {
  const { openModelsPage, closeModelsPage } = await import(new URL("js/modelpage/models.js", document.baseURI));
  const app = window.__app, was = app.api.req, sent = [], fails = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}${got === undefined ? "" : `: got ${JSON.stringify(got)?.slice(0, 300)}`}`); };
  const row = (name, more) => ({ name, label: name, folder: "models", source: "hf", bytes: 1e9, profiles: [], have: true, loaded: false, context: 8192, fit: fit("good"), note: "", ...more });
  const lib = (id, maker, more) => ({ id, name: id, maker, about: "", license: "mit", source: { hf: `x/${id}` }, size_gb: 5, tags: [], fit: fit("good"), origin: org(maker, maker, "official"), ...more });
  const data = { can_edit: true, checked: "2026-12-26", queue: [], setup: null, check: null, loaded: "slowone", orphans: [], machine: { ram_gb: 32, vram_gb: 6, disk_free_gb: 100, models_dir: "m" },
    models: [row("fine", { origin: org("Google", "Google", "official"), check: { at: 1, level: "ok", checks: [{ what: "format", ok: true, text: "<b>ok</b>" }] } }),
      row("slowone", { loaded: true, fit: fit("slow"), origin: org("Qwen", "Someone", "other", true), check: null }),
      row("evil", { origin: org("", "nobody", "other"), check: { at: 1, level: "bad", checks: [{ what: "defender", ok: false, text: "Defender found X" }] } })],
    library: [lib("g1", "Google", { vision: true, moe: true, total_b: 25.2, active_b: 4 }), lib("g2", "Google", { fit: fit("too_big") }), lib("m1", "Meta", { tags: ["code"], license: "llama4" }), lib("o1", "Meta", { source: { ollama: "o:1" } }),
      lib("p1", "Stability", { type: "picture", runs: "Needs a picture engine, which YSSLabs doesn't have yet.", gated: true, source: { hf: "x/p1", file: "a.safetensors" } }),
      lib("w1", "OpenAI", { type: "speech", with: "voice", runs: "Used by Voice: Settings → Voice installs it and checks it.", size_gb: 0.15 })],
    kinds: { text: "Text and chat", picture: "Pictures", video: "Video", speech: "Speech to text" },
    auto: { mode: "offer", advice: null, picks: { everyday: { label: "Everyday", id: "g1", name: "Gee One", size_gb: 5, why: "It fits", have: false, loaded: false, listed_as: null, origin: org("Google", "Google", "official") },
      code: { label: "Coding" } } } };
  app.api.req = async (m, p, b, o) => { if (p !== "/api/models") return was.call(app.api, m, p, b, o); if (m === "GET") return structuredClone(data); sent.push(b); return { ok: true }; };
  const box = document.querySelector("#models-body"), text = () => box.textContent;
  const press = (words, all = box) => { const b = [...all.querySelectorAll("button")].find((x) => x.textContent.trim().startsWith(words)); b?.click(); return !!b; };
  const tab = (words) => press(words, document.querySelector("#models-tabs"));
  const wait = () => new Promise((r) => setTimeout(r, 30));
  try {
    await openModelsPage("auto");
    ok("the pick, who made it and what it costs", /Gee One/.test(text()) && /From the maker/.test(text()) && /5 GB to download/.test(text()), text().slice(0, 400));
    ok("says that the model in use runs badly here", /In use now: slowone\. *reason slow/.test(text()), text().slice(0, 700));
    box.querySelectorAll("input[name=mp-auto]")[1].click();
    await wait();
    ok("the Auto choice is sent", sent.some((b) => b.action === "auto" && b.mode === "switch"), sent);
    press("Coding");
    ok("nothing suits: says so, no button", /Nothing in the library suits/.test(text()) && !/Download and use it/.test(text()));

    tab("More models");
    const cards = () => [...box.querySelectorAll(".mp-lib > b")].map((x) => x.firstChild.textContent);
    ok("grouped by maker, Hugging Face first", cards().join() === "g1,g2,m1", cards());
    const kindChips = () => [...box.querySelectorAll(".mp-kinds button")];
    ok("a chip per kind, with counts; one with none can't be picked", /Text and chat4/.test(kindChips().map((b) => b.textContent).join()) && kindChips().find((b) => /^Video/.test(b.textContent))?.disabled, kindChips().map((b) => b.textContent));
    press("Pictures", box.querySelector(".mp-kinds"));
    ok("a picture model: greyed, what it needs, its terms, no Install", cards().join() === "p1" && box.querySelector(".mp-lib.mp-off") && /picture engine/.test(text())
      && /accept the maker's terms/.test(text()) && !box.querySelector(".mp-lib button"), [cards(), text().slice(0, 300)]);
    press("Speech to text", box.querySelector(".mp-kinds"));
    ok("speech: not greyed, Voice runs it, 150 MB", cards().join() === "w1" && !box.querySelector(".mp-lib.mp-off") && /Used by Voice/.test(text()) && /150 MB/.test(text()), text().slice(0, 300));
    press("Text and chat", box.querySelector(".mp-kinds"));
    press("Meta");
    ok("a maker's own", cards().join() === "m1", cards());
    ok("its licence and what it is good for", /Coding/.test(text()) && /Own terms/.test(text()));
    press("All makers");
    const experts = () => [...box.querySelectorAll(".mp-filters label")].find((x) => /experts/.test(x.textContent)).querySelector("input");
    experts().click();
    ok("only mixture-of-experts models, and what that means", cards().join() === "g1" && /25B in all, 4B at work per word/.test(text()) && /only a few of its parts/.test(text()), cards());
    experts().click();
    const sel = box.querySelector("select[aria-label='Good for']");
    sel.value = "vision"; sel.dispatchEvent(new Event("change"));
    ok("only what reads pictures", cards().join() === "g1", cards());
    press("Google");
    const s2 = box.querySelector("select[aria-label='Good for']");
    s2.value = "medical"; s2.dispatchEvent(new Event("change"));
    ok("nothing left: a way back", /Nothing matches/.test(text()) && press("Show everything") && cards().length === 5, cards());

    tab("My models");
    const card = (n) => [...box.querySelectorAll(".mp-inst")].find((x) => x.querySelector("b").textContent === n);
    ok("the one in use comes first", box.querySelector(".mp-inst b").textContent === "slowone");
    ok("a changed copy is marked", /Changed version/.test(card("slowone").textContent) && /packed by Someone/.test(card("slowone").textContent));
    ok("not checked yet, with a button", /Not checked for malware yet/.test(card("slowone").textContent) && press("Check now", card("slowone")));
    await wait();
    ok("the check is asked for", sent.some((b) => b.action === "check" && b.name === "slowone"), sent);
    ok("what was found, as text", /Problem found/.test(card("evil").textContent) && /Defender found X/.test(card("evil").textContent) && !card("fine").querySelector("li b"));
    ok("only a bad one offers to go on anyway", /Load it anyway/.test(card("evil").textContent) && !/anyway/.test(card("fine").textContent));
    ok("never says that a file is safe", /No check can prove/.test(card("fine").textContent));
    ok("nothing odd in the text", !/undefined|null|\[object/.test(text()), text().match(/.{30}(undefined|null|\[object).{20}/)?.[0]);
  } finally {
    app.api.req = was;
    closeModelsPage();
  }
  return fails;
}
