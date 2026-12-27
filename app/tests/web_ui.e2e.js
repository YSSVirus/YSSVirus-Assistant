// Browser tests for the web app, run by test_web_ui.py against a live gateway + the stand-in engine.
//   node web_ui.e2e.js main  <gateway-url> <fake-log>
//   node web_ui.e2e.js login <gateway-url> <token>
// Prints one line per check and exits non-zero if any failed. The stand-in proves the plumbing only.
const { chromium } = require("playwright");
const fs = require("fs");

const [mode, BASE, ARG] = process.argv.slice(2);
const results = [];
const errors = [];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const assert = (cond, msg) => { if (!cond) throw new Error(msg); };

async function check(name, fn) {
  try { await fn(); results.push(["ok", name]); console.log(`ok    ${name}`); }
  catch (e) { results.push(["FAIL", name]); console.log(`FAIL  ${name}: ${e.message.split("\n")[0]}`); }
}

function fakeBodies() {
  if (!fs.existsSync(ARG)) return [];
  return fs.readFileSync(ARG, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l));
}
const chatReqs = () => fakeBodies().filter((x) => x.path === "/v1/chat/completions" && x.body.stream);

async function waitIdle(p, timeout = 15000) {
  await p.waitForFunction(() => document.querySelector("#send").dataset.mode !== "stop", null, { timeout });
  await sleep(150);
}

/** Send, then return the new chat request the engine received (it may log it just after the reply ends). */
async function sendAndCapture(p, text) {
  const before = chatReqs().length;
  await sendMsg(p, text);
  for (let i = 0; i < 50 && chatReqs().length <= before; i++) await sleep(100);
  if (chatReqs().length <= before) {
    const info = await p.evaluate(() => ({ send: document.querySelector("#send").outerHTML, input: document.querySelector("#input").value, banner: document.querySelector("#banner").textContent, toast: [...document.querySelectorAll(".toast")].map(t=>t.textContent), active: document.activeElement.id, dialog: !!document.querySelector("#dialog[open]"), atts: document.querySelector("#att-row").textContent, msgs: [...document.querySelectorAll(".msg")].map(m=>m.textContent.slice(0,60)) }));
    throw new Error(`no chat request was sent for "${text}"; page: ${JSON.stringify(info)}`);
  }
  return chatReqs().at(-1);
}

async function sendMsg(p, text) {
  await p.fill("#input", text);
  await p.keyboard.press("Enter");
  await p.waitForSelector("#send[data-mode=stop]", { timeout: 5000 }).catch(() => {});
  await waitIdle(p);
}

function watch(p) {
  p.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  p.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
}

// A one-page PDF with real text, built by hand so the test needs no files.
function tinyPdf(text) {
  const objs = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
    null,
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
  ];
  const stream = `BT /F1 18 Tf 20 100 Td (${text}) Tj ET`;
  objs[3] = `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`;
  let out = "%PDF-1.4\n";
  const offs = [];
  objs.forEach((o, i) => { offs.push(out.length); out += `${i + 1} 0 obj\n${o}\nendobj\n`; });
  const xref = out.length;
  out += `xref\n0 ${objs.length + 1}\n0000000000 65535 f \n` + offs.map((o) => `${String(o).padStart(10, "0")} 00000 n \n`).join("");
  out += `trailer\n<< /Size ${objs.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(out, "latin1");
}
// A valid 16x16 red PNG, built with zlib so the test needs no image files.
function tinyPng() {
  const zlib = require("zlib");
  const crcTable = Array.from({ length: 256 }, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
  const crc = (buf) => { let c = 0xffffffff; for (const b of buf) c = crcTable[(c ^ b) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
  const chunk = (type, data) => {
    const len = Buffer.alloc(4); len.writeUInt32BE(data.length);
    const td = Buffer.concat([Buffer.from(type), data]);
    const c = Buffer.alloc(4); c.writeUInt32BE(crc(td));
    return Buffer.concat([len, td, c]);
  };
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(16, 0); ihdr.writeUInt32BE(16, 4); ihdr[8] = 8; ihdr[9] = 2;
  const row = Buffer.concat([Buffer.from([0]), Buffer.alloc(48, Buffer.from([255, 0, 0]))]);
  const raw = Buffer.concat(Array(16).fill(row));
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk("IHDR", ihdr), chunk("IDAT", zlib.deflateSync(raw)), chunk("IEND", Buffer.alloc(0))]);
}
const PNG = tinyPng();

function contrast(a, b) {
  const lum = (hex) => {
    const c = hex.replace("#", "").match(/../g).map((x) => parseInt(x, 16) / 255)
      .map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
  };
  const [x, y] = [lum(a), lum(b)].sort((m, n) => n - m);
  return (x + 0.05) / (y + 0.05);
}

async function mainSuite(browser) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 }, permissions: ["clipboard-read", "clipboard-write"] });
  const p = await ctx.newPage();
  watch(p);
  await p.goto(BASE + "/");
  await p.waitForFunction(() => document.querySelector("#app").dataset.view === "chat");

  await check("boots to the chat view with the profile pill", async () => {
    await p.waitForFunction(() => document.querySelector("#status-dot").dataset.state === "ready", null, { timeout: 10000 });
    assert((await p.textContent("#pill-profile")) === "chat", "pill profile");
  });

  await check("streams markdown: table, highlighted code, thinking collapses", async () => {
    await sendMsg(p, "show me markdown please");
    const ai = p.locator(".msg.ai").last();
    assert(await ai.locator(".tw table").count() === 1, "no table");
    assert(await ai.locator(".code .hljs-keyword").count() > 0, "code not highlighted");
    assert(await ai.locator("details.think").count() === 1, "no thinking block");
    assert(!(await ai.locator("details.think").evaluate((d) => d.open)), "thinking still open");
    assert(/tok\/s/.test(await ai.locator(".meta").textContent()), "no speed in meta");
  });

  await check("copy button puts the code on the clipboard", async () => {
    await p.locator(".msg.ai").last().locator("[data-act=copy-code]").click();
    const clip = await p.evaluate(() => navigator.clipboard.readText());
    assert(clip.includes("def add"), `clipboard: ${clip}`);
  });

  await check("chat gets a title and is saved on the server", async () => {
    await p.waitForFunction(() => document.querySelector("#chat-title").textContent === "Fake chat title", null, { timeout: 5000 });
    await sleep(800);
    const list = await (await p.request.get(BASE + "/api/chats")).json();
    assert(list.some((c) => c.title === "Fake chat title"), "not on server");
  });

  await check("stop halts streaming and the engine sees the cancel", async () => {
    await p.fill("#input", "please write something long");
    await p.keyboard.press("Enter");
    await p.waitForSelector(".msg.ai .body .caret", { timeout: 5000 });
    await p.click("#send");
    await waitIdle(p);
    assert(await p.locator(".msg.ai").last().locator(".stopped").count() === 1, "no Stopped note");
    await sleep(800);
    assert(fakeBodies().some((x) => x.cancelled), "engine did not see a cancel");
  });

  await check("regenerate keeps both versions (2/2)", async () => {
    await p.locator(".msg.ai").last().locator("[data-act=regen]").click();
    await p.waitForSelector("#send[data-mode=stop]", { timeout: 5000 }).catch(() => {});
    await waitIdle(p, 30000);
    assert((await p.locator(".variants").last().textContent()).includes("2/2"), "no 2/2");
  });

  await check("editing a message drops the later ones", async () => {
    const first = p.locator(".msg.user").first();
    await first.hover();
    await first.locator("[data-act=edit]").click();
    await p.fill(".edit-box textarea", "edited hello");
    await p.click(".edit-box .btn.primary");
    if (await p.locator("#dialog[open]").count()) await p.click("#dialog .btn.danger");
    await p.waitForFunction(() => document.querySelector(".msg.ai .body")?.textContent.includes("echo: edited hello")
      && document.querySelector("#send").dataset.mode !== "stop", null, { timeout: 10000 });
    assert(await p.locator(".msg").count() === 2, `messages: ${await p.locator(".msg").count()}`);
  });

  await check("history survives a reload (server)", async () => {
    await sleep(800);
    await p.reload();
    await p.waitForFunction(() => document.querySelectorAll(".msg").length === 2, null, { timeout: 8000 });
  });

  await check("new chat, rename, pin, search, delete with undo", async () => {
    await p.keyboard.press("Control+Shift+O");
    await sendMsg(p, "second chat");
    await sleep(900);
    await p.click("#chat-title");
    await p.fill("#dialog-input", "Renamed chat");
    await p.click("#dialog .btn.primary");
    await sleep(900);
    const row = p.locator(".chat-row", { hasText: "Renamed chat" });
    assert(await row.count() === 1, "rename not in list");
    await row.hover();
    await row.locator(".row-more").click();
    await p.click(".menu button:has-text('Pin')");
    await p.waitForSelector(".group:has(h3:text('Pinned')) .chat-row:has-text('Renamed chat')", { timeout: 4000 });
    await p.fill("#search", "Renamed");
    await p.waitForFunction(() => document.querySelectorAll(".chat-row").length === 1, null, { timeout: 4000 });
    await p.fill("#search", "");
    await p.waitForFunction(() => document.querySelectorAll(".chat-row").length === 2, null, { timeout: 4000 });
    const r2 = p.locator(".chat-row", { hasText: "Renamed chat" });
    await r2.hover();
    await r2.locator(".row-more").click();
    await p.click(".menu button:has-text('Delete')");
    await p.waitForFunction(() => document.querySelectorAll(".chat-row").length === 1, null, { timeout: 4000 });
    await p.click(".toast button:has-text('Undo')");
    await p.waitForFunction(() => document.querySelectorAll(".chat-row").length === 2, null, { timeout: 4000 });
  });

  await check("a .py file goes into the request as a code block", async () => {
    await p.keyboard.press("Control+Shift+O");
    await p.setInputFiles("#file-any", { name: "hello.py", mimeType: "text/x-python", buffer: Buffer.from("print('hi from file')\n") });
    await p.waitForSelector("#att-row .chip:has-text('hello.py')");
    const last = (await sendAndCapture(p, "what does this do")).body.messages.at(-1).content;
    assert(typeof last === "string" && last.includes("```python") && last.includes("hi from file"), `request: ${String(last).slice(0, 120)}`);
  });

  await check("PDF text is extracted in the browser", async () => {
    await p.setInputFiles("#file-any", { name: "doc.pdf", mimeType: "application/pdf", buffer: tinyPdf("Hello PDF world") });
    await p.waitForSelector("#att-row .chip:has-text('1 pages')", { timeout: 15000 });
    const last = (await sendAndCapture(p, "summarise")).body.messages.at(-1).content;
    assert(last.includes("Hello PDF world") && last.includes("--- page 1 ---"), `request: ${last.slice(0, 160)}`);
  });

  await check("an image is sent as image_url when the model has vision", async () => {
    await p.setInputFiles("#file-img", { name: "dot.png", mimeType: "image/png", buffer: PNG });
    await p.waitForSelector("#att-row .chip img");
    const last = (await sendAndCapture(p, "what colour")).body.messages.at(-1).content;
    assert(Array.isArray(last) && last.some((x) => x.type === "image_url" && x.image_url.url.startsWith("data:image/jpeg")), "no image part");
  });

  await check("profile switch shows loading, then the new model", async () => {
    await p.click("#profile-pill");
    await p.click(".menu button:has-text('tuned')");
    await p.click("#dialog .btn.primary");
    await p.waitForFunction(() => ["loading", "ready"].includes(document.querySelector("#status-dot").dataset.state)
      && document.querySelector("#pill-profile").textContent === "tuned", null, { timeout: 8000 });
    await p.waitForFunction(() => document.querySelector("#pill-model").textContent === "small"
      && document.querySelector("#status-dot").dataset.state === "ready", null, { timeout: 20000 });
  });

  await check("image button is disabled when the model has no vision", async () => {
    await p.click("#attach-btn");
    assert(await p.locator(".menu button:has-text('Images')").isDisabled(), "not disabled");
    await p.keyboard.press("Escape");
  });

  await check("a LoRA slider value reaches the request", async () => {
    await p.keyboard.press("Control+Shift+O");
    await p.keyboard.press("Control+,");
    const slider = p.locator("#drawer input[type=range][id*=style]");
    await slider.waitFor({ timeout: 8000 });
    await slider.fill("0.35");
    await p.keyboard.press("Escape");
    await sendMsg(p, "styled answer");
    const lora = chatReqs().at(-1).body.lora;
    assert(Array.isArray(lora) && Math.abs(lora[0].scale - 0.35) < 1e-6, `lora: ${JSON.stringify(lora)}`);
  });

  await check("a long chat shows the 'no longer in memory' divider and trims the request", async () => {
    const big = "lorem ipsum dolor sit amet ".repeat(110);
    const now = Date.now();
    const messages = [];
    for (let i = 0; i < 16; i++) messages.push({ id: `m${i}`, role: i % 2 ? "assistant" : "user", content: `${i} ${big}`, created: now });
    const chat = { id: "longchat-0001", version: 1, title: "Long chat", created: now, updated: now, pinned: false, profile: "tuned",
      settings: { system: "", temperature: 0.7, top_p: 0.9 }, messages };
    await p.request.put(BASE + "/api/chats/longchat-0001", { data: chat });
    await p.evaluate(() => { location.hash = "#/c/longchat-0001"; });
    await p.waitForSelector(".trimmed", { timeout: 6000 });
    await sendMsg(p, "and now?");
    const sent = chatReqs().at(-1).body.messages.length;
    assert(sent < 17, `sent ${sent} messages`);
  });

  await check("a long chat condenses the model's older answers but never the user's messages", async () => {
    // the answer above filled the chat past 75%, so older answers condense in the background
    await p.waitForSelector(".chip-btn[data-act=condensed]", { timeout: 10000 });
    const saved = await (await p.request.get(BASE + "/api/chats/longchat-0001")).json();
    const cond = saved.messages.filter((m) => m.condensed?.text);
    assert(cond.length && cond.every((m) => m.role === "assistant"), `condensed: ${JSON.stringify(cond.map((m) => m.role))}`);
    assert(saved.messages.every((m) => m.role !== "user" || !m.condensed), "a user message was condensed");
    await sendMsg(p, "still with me?");
    const msgs = chatReqs().at(-1).body.messages;
    assert(msgs.some((m) => m.role === "assistant" && m.content === "- fake condensed answer"), "condensed answer not sent");
    assert(msgs.filter((m) => m.role === "user").every((m) => typeof m.content !== "string" || !m.content.includes("fake condensed")), "user text changed");
    await p.click(".chip-btn[data-act=condensed] >> nth=0");
    assert((await p.inputValue("#condensed-text")).includes("fake condensed answer"), "dialog");
    const before = await p.locator(".chip-btn[data-act=condensed]").count();
    await p.click("#dialog .btn.danger");
    await p.waitForFunction((n) => document.querySelectorAll(".chip-btn[data-act=condensed]").length === n - 1, before, { timeout: 4000 });
  });

  await check("a full chat that is mostly the user's text offers to condense theirs, and only on yes", async () => {
    const mineText = "my notes on the rack layout and the switch ports ".repeat(25);   // ~340 tokens each
    const now = Date.now();
    const messages = [];
    for (let i = 0; i < 14; i++) messages.push({ id: `u${i}`, role: i % 2 ? "assistant" : "user", content: i % 2 ? "Noted." : `${i} ${mineText}`, created: now });
    const chat = { id: "minechat-0001", version: 1, title: "Mostly mine", created: now, updated: now, pinned: false, profile: "tuned",
      settings: { system: "", temperature: 0.7, top_p: 0.9 }, messages };
    await p.request.put(BASE + "/api/chats/minechat-0001", { data: chat });
    await p.evaluate(() => { location.hash = "#/c/minechat-0001"; });
    await p.waitForSelector("#mine-offer", { timeout: 6000 });
    let saved = await (await p.request.get(BASE + "/api/chats/minechat-0001")).json();
    assert(saved.messages.every((m) => !m.condensed?.text), "condensed before the user agreed");
    await p.click("#mine-offer [data-act=mine-yes]");
    await p.waitForSelector(".msg.user .chip-btn[data-act=condensed]", { timeout: 10000 });
    assert(await p.locator("#mine-offer").count() === 0, "offer still shown");
    saved = await (await p.request.get(BASE + "/api/chats/minechat-0001")).json();
    assert(saved.settings.condenseMine === true, "choice not saved");
    const cond = saved.messages.filter((m) => m.condensed?.text);
    assert(cond.length && cond.every((m) => m.role === "user"), `condensed: ${JSON.stringify(cond.map((m) => m.role))}`);
    assert(saved.messages.slice(-4).every((m) => !m.condensed?.text), "a recent message was condensed");
    assert(saved.messages.every((m) => m.role !== "user" || m.content.includes("rack layout")), "original text changed");
    await sendMsg(p, "what did I say about the rack?");
    const msgs = chatReqs().at(-1).body.messages;
    assert(msgs.some((m) => m.role === "user" && m.content === "- fake condensed message"), "condensed message not sent");
    await p.click(".msg.user .chip-btn[data-act=condensed] >> nth=0");
    assert((await p.inputValue("#condensed-text")).includes("fake condensed message"), "dialog");
    await p.click("#dialog .btn.danger");
  });

  await check("device-only history: survives reload, copies to the server", async () => {
    await p.keyboard.press("Control+,");
    await p.click("#drawer .seg button:has-text('This device only')");
    await p.click("#dialog .btn.primary");
    await p.waitForFunction(() => document.querySelector("#store-badge span").textContent.includes("device"));
    await sendMsg(p, "device chat");
    await sleep(900);
    await p.reload();
    await p.waitForFunction(() => document.querySelectorAll(".chat-row").length === 1, null, { timeout: 8000 })
      .catch(async (e) => { throw new Error(`rows: ${await p.locator("#chat-list").textContent()} badge: ${await p.textContent("#store-badge")}`); });
    assert((await p.textContent(".chat-row")).includes("Fake chat title"), "device chat missing");
    await p.keyboard.press("Control+,");
    await p.click("#drawer button:has-text('Copy device chats to server')");
    await sleep(800);
    const list = await (await p.request.get(BASE + "/api/chats")).json();
    assert(list.length >= 4, `server has ${list.length}`);
    await p.click("#drawer .seg button:has-text('On the server')");
    await p.waitForFunction(() => document.querySelector("#store-badge span").textContent.includes("server"));
    await p.keyboard.press("Escape");
  });

  await check("keyboard: Ctrl+, opens settings, Esc closes, / focuses the composer", async () => {
    await p.keyboard.press("Control+,");
    assert(await p.locator("#app[data-drawer=open]").count() === 1, "not open");
    await p.keyboard.press("Escape");
    assert(await p.locator("#app[data-drawer=open]").count() === 0, "not closed");
    await p.locator("#chat-title").focus();
    await p.keyboard.press("/");
    assert(await p.evaluate(() => document.activeElement.id === "input"), "composer not focused");
  });

  await check("Settings → Server: Free memory unloads, sending loads the model again and answers", async () => {
    await p.click("#settings-btn");
    await p.waitForSelector("text=Free memory when idle");
    await p.click("#free-mem");
    await p.waitForSelector("#load-model", { timeout: 8000 });
    await p.waitForFunction(() => document.querySelector("#banner")?.textContent.includes("unloaded"));
    assert((await p.textContent("#pill-model")).includes("unloaded"), "pill doesn't say unloaded");
    await p.keyboard.press("Escape");
    await p.fill("#input", "after unload");
    await p.keyboard.press("Enter");
    await p.waitForFunction(() => [...document.querySelectorAll(".msg.ai .body")].some((b) => b.textContent.includes("echo: after unload")),
      null, { timeout: 30000 });
    await waitIdle(p);
    assert(await p.locator("#banner:not([hidden])").count() === 0, "banner still shown");
  });

  await check("Settings → Server: idle setting is saved to the server", async () => {
    await p.click("#settings-btn");
    await p.waitForSelector("text=Free memory when idle");
    await p.click("[aria-label='Free memory when idle'] >> text=15 min");
    await p.waitForFunction(() => document.querySelector("[aria-label='Free memory when idle'] [aria-pressed=true]")?.textContent === "15 min");
    const st = await p.evaluate(() => fetch("/api/server").then((r) => r.json()));
    assert(st.idle_minutes === 15, `idle_minutes = ${st.idle_minutes}`);
    assert(st.local === true && st.sharing === false, "expected a local, unshared server");
    await p.keyboard.press("Escape");
  });

  await check("no horizontal scroll at 360-1440 px", async () => {
    for (const w of [360, 400, 720, 1024, 1440]) {
      await p.setViewportSize({ width: w, height: 800 });
      await sleep(250);
      const [sw, cw] = await p.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]);
      assert(sw <= cw, `${w}px: ${sw} > ${cw}`);
    }
    await p.setViewportSize({ width: 1280, height: 860 });
  });

  await check("text colours meet WCAG AA in both themes", async () => {
    for (const theme of ["dark", "light"]) {
      const v = await p.evaluate((t) => {
        document.documentElement.dataset.theme = t;
        const s = getComputedStyle(document.documentElement);
        return Object.fromEntries(["--bg", "--surface", "--raised", "--ink", "--muted", "--accent", "--accent-ink"].map((k) => [k, s.getPropertyValue(k).trim()]));
      }, theme);
      for (const [fg, bg] of [["--ink", "--bg"], ["--ink", "--surface"], ["--muted", "--bg"], ["--muted", "--surface"], ["--muted", "--raised"], ["--accent", "--bg"], ["--accent-ink", "--accent"]]) {
        const r = contrast(v[fg], v[bg]);
        assert(r >= 4.5, `${theme}: ${fg} on ${bg} = ${r.toFixed(2)}`);
      }
    }
  });

  await ctx.close();
}

async function loginSuite(browser) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 } });
  const p = await ctx.newPage();
  watch(p);
  await p.goto(BASE + "/");
  await check("token-protected server shows the login view", async () => {
    await p.waitForSelector("#login:not([hidden])", { timeout: 8000 });
  });
  await check("a wrong token shows an error", async () => {
    await p.fill("#token", "nope");
    await p.click("#login-btn");
    await p.waitForFunction(() => document.querySelector("#login-err").textContent.includes("isn't right"));
  });
  await check("the right token opens the chats, and stays after reload", async () => {
    await p.fill("#token", ARG);
    await p.click("#login-btn");
    await p.waitForFunction(() => document.querySelector("#app").dataset.view === "chat", null, { timeout: 8000 });
    await p.reload();
    await p.waitForFunction(() => document.querySelector("#app").dataset.view === "chat", null, { timeout: 8000 });
  });
  await ctx.close();

  const ctx2 = await browser.newContext({ viewport: { width: 390, height: 800 } });
  const p2 = await ctx2.newPage();
  watch(p2);
  await check("a QR link (#token=…) signs a new device in and the token leaves the address bar", async () => {
    await p2.goto(BASE + "/#token=" + encodeURIComponent(ARG));
    await p2.waitForFunction(() => document.querySelector("#app").dataset.view === "chat", null, { timeout: 8000 });
    assert(!p2.url().includes(ARG) && !p2.url().includes("token"), `token still in ${p2.url()}`);
    await p2.reload();
    await p2.waitForFunction(() => document.querySelector("#app").dataset.view === "chat", null, { timeout: 8000 });
  });
  await check("a wrong QR token falls back to the sign-in screen", async () => {
    const p3 = await (await browser.newContext()).newPage();
    await p3.goto(BASE + "/#token=wrong");
    await p3.waitForSelector("#login:not([hidden])", { timeout: 8000 });
    assert(!p3.url().includes("wrong"), "token left in the address bar");
  });
  await ctx2.close();
}

(async () => {
  const browser = await chromium.launch();
  try {
    if (mode === "login") await loginSuite(browser); else await mainSuite(browser);
  } finally {
    await browser.close();
  }
  const real = errors.filter((e) => !/401|Unauthorized|status of 4\d\d/.test(e));
  await check("no console errors", async () => assert(!real.length, real.join(" | ")));
  const failed = results.filter((r) => r[0] === "FAIL").length;
  console.log(`${results.length - failed}/${results.length} passed`);
  process.exit(failed ? 1 : 0);
})();
