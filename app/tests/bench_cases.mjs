// Cases for the Lab's Benchmark page (web/js/lab/bench.js) and the points per category (lab.js, v74). Browser only: open the
// app (/?demo) and call `await runCases()` ([] = all passed). The server is a stand-in here; test_labpack.py has the real one.

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const cat = (id, name, a, b, c, need = []) => ({ id, name, about: `About ${name}`, counts: { 1: a, 2: b, 3: c }, added: 0, public: 0, needs: { 1: [], 2: need, 3: need } });
const SHA = "ab".repeat(32);

export async function runCases() {
  const { L } = await import(new URL("js/lab/common.js", document.baseURI)), { benchTab } = await import(new URL("js/lab/bench.js", document.baseURI));
  const fails = [], sent = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}${got === undefined ? "" : `: got ${JSON.stringify(got)?.slice(0, 300)}`}`); };
  const was = { app: L.app, data: L.data, view: L.view, draw: L.draw };
  const box = document.createElement("div");
  document.body.append(box);
  const info = { total: 30, levels: { 1: "Quick mix", 2: "Standard", 3: "Everything" }, sources: [{ name: "<b>Set</b>", by: "Someone", license: "MIT", url: "https://x.example" }],
    categories: [cat("maths", "Maths", 1, 4, 10), cat("video", "Video <i>and</i> sound", 1, 2, 5, ["media"])],
    kits: { browser: { installed: true }, media: { installed: false, busy: false, error: "", parts: [{ name: "ffmpeg 1", by: "them", source: "pypi.org", size: "68 MB", sha256: SHA }] } } };
  L.app = { api: { req: async (m, p, body) => { sent.push([m, p, body]); return m === "GET" && p.endsWith("/bench") ? JSON.parse(JSON.stringify(info)) : m === "GET" ? L.data : { suite: { id: "s1" } }; },
    liveSettingsSave: async (b) => { sent.push(["install", b]); return {}; } } };
  L.data = { profiles: { chat: {}, code: {} }, tests: [], suites: [], runs: [], can_run: false };
  L.view = { tab: "bench" };
  L.draw = () => { box.replaceChildren(...[benchTab()].flat().filter(Boolean)); };
  const press = (words) => { const b = [...box.querySelectorAll("button")].find((x) => x.textContent.includes(words)); b?.click(); return !!b; };
  const tick = (words) => [...box.querySelectorAll("label")].find((x) => x.textContent.includes(words)).querySelector("input").click();
  const main = () => [...box.querySelectorAll("button")].find((x) => /^Continue with/.test(x.textContent))?.textContent;
  try {
    L.draw();
    for (let i = 0; i < 50 && !main(); i++) await sleep(20);
    ok("starts with the quick mix of everything", /2 tests × 1 profile$/.test(main()), main());
    ok("nothing to install for it", !/not installed yet/.test(box.textContent));
    press("Standard");
    ok("another size counts again", /6 tests/.test(main()), main());
    ok("what is missing is named with its source and checksum", /need the video tools, not installed yet/.test(box.textContent) && box.textContent.includes("pypi.org") && box.textContent.includes(SHA));
    tick("Maths");
    ok("only the ticked category", /4 tests/.test(main()) && !/not installed yet/.test(box.textContent), main());
    tick("code");
    ok("two profiles", /4 tests × 2 profiles/.test(main()), main());
    ok("names are text, never HTML", !box.querySelector("b b, i") && box.textContent.includes("<i>and</i>") && box.textContent.includes("<b>Set</b>"));
    press("Continue with");
    for (let i = 0; i < 50 && !sent.some((x) => x[0] === "POST"); i++) await sleep(20);
    const post = sent.find((x) => x[0] === "POST");
    ok("sends just that", JSON.stringify(post?.[2]) === JSON.stringify({ level: 2, categories: ["maths"], profiles: ["chat", "code"] }), post);
    await sleep(100);
    L.draw();
    for (let i = 0; i < 50 && !main(); i++) await sleep(20);
    tick("Maths"); tick("Video");
    ok("nothing was installed by itself", !sent.some((x) => x[0] === "install"));
    press("Install the video tools");
    ok("only after the button", JSON.stringify(sent.find((x) => x[0] === "install")?.[1]) === '{"install":"media"}');
    tick("chat"); tick("code");
    const n = sent.filter((x) => x[0] === "POST").length;
    press("Continue with");
    ok("no profile: nothing is made, and it says why", sent.filter((x) => x[0] === "POST").length === n && /at least one test and one profile/.test(box.textContent));
  } finally {
    box.remove();
    Object.assign(L, was);
  }
  return fails;
}
