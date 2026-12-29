// Cases for v62: the live browser's panel in the chat (web/js/livebrowser.js) and its settings. A stand-in for the server
// answers with the shapes in livebrowser.py and keeps everything it was sent, so the cases look at what really goes out
// and what is really on the page. Browser only: open the app (/?demo), import this file, and call
// `await runCases(null, window.__app)` ([] = all passed; about 40 s). Run it at 1440 px and at 375 px wide.

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const waitFor = async (cond, ms = 5000) => {
  const end = Date.now() + ms;
  while (!cond()) { if (Date.now() > end) return false; await sleep(15); }
  return true;
};
const url = (p) => new URL(p, document.baseURI);

function jpeg(color = "#336699") {
  const c = document.createElement("canvas");
  c.width = 64; c.height = 40;
  const g = c.getContext("2d");
  g.fillStyle = color;
  g.fillRect(0, 0, 64, 40);
  return c.toDataURL("image/jpeg", 0.6);
}

/** The server: `s` is the session (or null), `sent` every POST, `gets` every look, `most` how many looks ran at once. */
function server(chat) {
  const f = { sent: [], gets: [], now: 0, most: 0, posts: 0, mostPosts: 0, delay: 0, postDelay: 0, closed: "", image: jpeg(), fail: null, postFail: null,
    s: { id: "s1", chat, state: "ready", step: "", step_since: 0, control: "ai", paused: false, waiting: false, browser: true, url: "http://yss-app:8000/", title: "T", where: "app",
      size: { w: 1280, h: 800 }, click: null, app: null, held: [], can_control: true, frame: 1, idle_left: 540 } };
  const view = (since) => ({ on: true, session: f.s ? { ...structuredClone(f.s), now: Date.now() / 1000 } : null,
    image: f.s && f.s.frame > since ? f.image : null, closed: f.s ? "" : f.closed });
  f.api = {
    live: async (q, { signal } = {}) => {
      f.gets.push({ ...q, at: Date.now() });
      f.most = Math.max(f.most, ++f.now);
      try {
        if (f.delay) await sleep(f.delay);
        if (signal?.aborted) throw new DOMException("x", "AbortError");
        if (f.fail) throw f.fail;
        return view(q.since);
      } finally { f.now--; }
    },
    liveAction: async (b) => {
      b = structuredClone(b);
      f.sent.push(b);
      f.mostPosts = Math.max(f.mostPosts, ++f.posts);
      try {
        await sleep(f.postDelay || 5);
        if (f.postFail) throw f.postFail;
        if (b.action === "takeover") f.s.control = "person";
        if (b.action === "handback") f.s.control = "ai";
        if (b.action === "pause" || b.action === "resume") f.s.paused = b.action === "pause";
        if (b.action === "close") { f.s = null; f.closed = "you closed it"; }
        if (f.s) f.s.frame++;
        if (b.action === "snap") return { ...view(0), snap: structuredClone(f.snap) };
        return view(0);
      } finally { f.posts--; }
    },
  };
  f.events = () => f.sent.filter((b) => b.action === "input").flatMap((b) => b.events);
  return f;
}

export async function runCases(_, app) {
  const B = await import(url("js/livebrowser.js")), T = await import(url("js/tools.js")), Busy = await import(url("js/busy.js"));
  const { ApiError } = await import(url("js/api.js")), S = await import(url("js/settings/livebrowser.js")), K = await import(url("js/livemark.js"));
  const $$ink = (svg) => svg.querySelectorAll("rect.mark").length;
  const fails = [];
  let checks = 0;
  const ok = (label, cond, got) => { checks++; if (!cond) fails.push(`${label}${got === undefined ? "" : `: got ${JSON.stringify(got)?.slice(0, 400)}`}`); };
  const same = (label, a, b) => ok(label, JSON.stringify(a) === JSON.stringify(b), a);
  const names = ["live", "liveAction", "liveSettings", "liveSettingsSave"];
  const saved = Object.fromEntries(names.map((n) => [n, Object.getOwnPropertyDescriptor(app.api, n)]));
  const info = app.toolsInfo, before = app.chat, logs = [], realLog = {};
  for (const k of ["log", "info", "warn", "error", "debug"]) { realLog[k] = console[k]; console[k] = (...a) => { logs.push(a.map(String).join(" ")); realLog[k](...a); }; }
  const el = () => document.getElementById("live-browser");
  const $ = (q) => el()?.querySelector(q);
  const shown = () => !!el() && !el().hidden;
  const frame = () => $(".lb-frame");
  const button = (a) => $(`[data-act=${a}]`);
  const seen = (x) => !!x && x.offsetParent !== null;
  const chatOf = (id, messages = true) => ({ id, version: 1, title: id, created: messages ? Date.now() : undefined, updated: Date.now(), settings: { ...(before?.settings || {}) },
    messages: messages ? [{ id: `${id}u`, role: "user", content: "hello", created: Date.now() }, { id: `${id}a`, role: "assistant", content: "hi", created: Date.now() }] : [] });
  let n = 0;
  /** Open a new chat whose browser the stand-in server has; ready once the picture is there. */
  const open = async (change = {}, conf = {}) => {
    const id = `lb-case-${++n}-${Date.now().toString(36)}`, f = server(id);
    Object.assign(f, conf);
    if (f.s) Object.assign(f.s, change);
    Object.assign(app.api, f.api);
    app.openChat(chatOf(id));
    await waitFor(() => f.gets.length > 0);
    await sleep(60);
    return f;
  };
  const control = async (f) => { button("takeover").click(); await waitFor(() => seen(button("handback"))); if (!seen($(".lb-type"))) button("keys").click(); await sleep(20); f.sent.length = 0; };
  const pt = (type, x, y, more = {}) => frame().dispatchEvent(new PointerEvent(type, { bubbles: true, cancelable: true, pointerId: 7, button: 0, clientX: x, clientY: y, pointerType: "mouse", ...more }));
  const stroke = async (list, kind) => { for (const [i, [x, y]] of list.entries()) { pt(i ? "pointermove" : "pointerdown", x, y, { pointerType: kind }); await sleep(5); } pt("pointerup", ...list.at(-1), { pointerType: kind }); await sleep(400); };
  const press = (key, more = {}) => { const e = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...more }); (document.activeElement || document.body).dispatchEvent(e); return e; };
  const typeIn = (t) => { $(".lb-type input").value = t; $(".lb-type").requestSubmit(); };

  try {
    // ---- where a click lands, at any size the picture is shown
    const size = { w: 1280, h: 800 };
    for (const [w, x0, y0] of [[1280, 0, 0], [640, 100, 50], [343, 16, 211.5], [160, 3, 3]]) {
      const r = { left: x0, top: y0, width: w, height: w * 0.625 }, at = (x, y) => B.pagePoint(x0 + (x / 1280) * w, y0 + (y / 1280) * w, r, size);
      const near = (p, x, y) => Math.abs(p.x - x) <= 1 && Math.abs(p.y - y) <= 1;
      ok(`mapping, ${w} px wide`, near(at(200, 260), 200, 260) && near(at(1279, 799), 1279, 799) && near(at(0, 0), 0, 0), at(200, 260));
      same(`mapping, ${w} px wide: outside goes to the edge`, B.pagePoint(x0 + w + 50, y0 - 9, r, size), { x: 1279, y: 0 });
    }
    ok("mapping: nothing when the size isn't known", B.pagePoint(5, 5, { left: 0, top: 0, width: 0, height: 0 }, size) === null && B.pagePoint(5, 5, { left: 0, top: 0, width: 9, height: 9 }, null) === null);

    // ---- Stop pressed for an answer on this device (chat.js stop() calls app.liveStop)
    {
      const none = await open({}, { s: null });
      app.liveStop(); app.liveStop();
      await sleep(40);
      ok("stop: nothing open, nothing sent", none.sent.length === 0, none.sent);
      const a = await open({ id: "sa" });
      app.liveStop(); app.liveStop();
      await waitFor(() => !a.s);
      await sleep(40);
      app.liveStop();
      await sleep(40);
      same("stop: closes this chat's browser, once", a.sent.map((b) => [b.action, b.session, b.chat === app.chat.id]), [["close", "sa", true]]);
      const c = await open({ id: "sc" }, { postDelay: 80 });
      button("pause").click();
      app.liveStop(); app.liveStop();
      ok("stop: also while another button's request is on its way", await waitFor(() => !c.s) && c.sent.filter((b) => b.action === "close").length === 1, c.sent);
      const old = await open({ id: "so" }), next = await open({}, { s: null });
      app.liveStop();
      await sleep(40);
      ok("stop: a chat left earlier keeps its browser", !!old.s && !old.sent.length && !next.sent.length, [old.sent, next.sent]);
      const other = await open({ id: "sx", chat: "someone-elses" });
      app.liveStop();
      await sleep(40);
      ok("stop: a session of another chat is never touched", other.sent.length === 0, other.sent);
    }

    // ---- pictures, words, keys
    ok("a jpeg data address is a picture", B.safePicture(jpeg()));
    for (const bad of ["https://x.test/a.jpg", "data:image/svg+xml;base64,PHN2Zz4=", "data:image/jpeg;base64,AAAA\" onerror=\"x", "javascript:alert(1)", "data:image/jpeg,abc", " data:image/jpeg;base64,AAAA", "", null, {}]) ok(`not a picture: ${bad}`, !B.safePicture(bad));
    const w = (x) => B.liveWords({ state: "ready", step: "", control: "ai", paused: false, waiting: false, browser: true, ...x });
    ok("words: starting says the step", w({ state: "starting", step: "Getting the browser image" }) === "Getting the browser image");
    ok("words: whose turn", /assistant has control/.test(w({})) && /^You have control$/.test(w({ control: "person" })) && /waiting/.test(w({ control: "person", waiting: true })) && /^Paused/.test(w({ paused: true })));
    ok("words: only an app", w({ browser: false, app: { state: "installing" } }) === "Installing what the app needs");
    ok("words: time left", B.leftWords(540) === "closes in 9 min without use" && B.leftWords(40) === "closes in 40 s without use" && B.leftWords(null) === "" && /now/.test(B.leftWords(-3)));
    const key = (k, x = {}) => B.keyEvent({ key: k, getModifierState: (m) => m === "AltGraph" && !!x.altGr, ...x });
    same("keys: a letter, a space and an emoji are text", [key("a"), key(" "), key("é")], [{ t: "text", text: "a" }, { t: "text", text: " " }, { t: "text", text: "é" }]);
    same("keys: Escape and Shift+Tab are the page's", [key("Escape"), key("Tab", { shiftKey: true })], [{ t: "key", key: "Escape" }, { t: "key", key: "Shift+Tab" }]);
    ok("keys: F6 leaves; shortcuts and dead keys stay out", key("F6") === "leave" && key("k", { ctrlKey: true }) === null && key("Dead") === null && key("Shift") === null && key("a", { isComposing: true }) === null);
    same("keys: AltGr types", key("@", { ctrlKey: true, altKey: true, altGr: true }), { t: "text", text: "@" });
    ok("looking: how often", B.pollDelay({}) === null && B.pollDelay({ session: { control: "ai" } }) === 1000 && B.pollDelay({ session: { control: "person" } }) === 400
      && B.pollDelay({ session: { control: "person" }, collapsed: true }) >= 3000 && B.pollDelay({ session: { control: "person" }, hidden: true }) === null && B.pollDelay({ session: {}, fails: 9 }) === 10000);
    ok("the busy line stays quiet for looks and clicks", Busy.busyLabel("GET", "/api/tools/live?chat=x&since=1") === "" && Busy.busyLabel("POST", "/api/tools/live") === "" && Busy.busyLabel("POST", "/api/tools/live/settings") !== "");

    // ---- the queue: in order, one request at a time, at most 100
    {
      const got = [];
      let run = 0, most = 0;
      const q = B.makeSender({ post: async (ev) => { most = Math.max(most, ++run); got.push(structuredClone(ev)); await sleep(20); run--; } });
      for (let i = 0; i < 250; i++) q.push({ t: "click", x: i, y: 0 });
      await q.idle();
      ok("queue: one at a time", most === 1, most);
      ok("queue: at most 100 in one", got.every((b) => b.length <= 100) && got.length === 4, got.map((b) => b.length));
      same("queue: nothing lost or swapped", got.flat().map((e) => e.x), [...Array(250).keys()]);
      got.length = 0;
      for (const c of "abc") q.push({ t: "text", text: c });
      q.push({ t: "key", key: "Enter" });
      q.push({ t: "scroll", x: 1, y: 1, dx: 0, dy: 30 });
      q.push({ t: "scroll", x: 1, y: 1, dx: 0, dy: 40 });
      q.push({ t: "text", text: "d" });
      await q.idle();
      same("queue: waiting letters and scrolling add up, keys stay between", got, [[{ t: "text", text: "a" }],
        [{ t: "text", text: "bc" }, { t: "key", key: "Enter" }, { t: "scroll", x: 1, y: 1, dx: 0, dy: 70 }, { t: "text", text: "d" }]]);
      let calls = 0, failed = 0;
      const bad = B.makeSender({ post: async () => { calls++; await sleep(10); throw new Error("no"); }, onFail: () => failed++ });
      for (let i = 0; i < 3; i++) bad.push({ t: "click", x: i, y: 0 });
      await bad.idle();
      ok("queue: after a failure the rest is dropped, not sent blindly", calls === 1 && failed === 1, [calls, failed]);
    }

    // ---- looking only when there can be something
    {
      const f = server("x");
      f.s = null;
      Object.assign(app.api, f.api);
      app.openChat(chatOf(`lb-new-${Date.now()}`, false));
      await sleep(1300);
      ok("a new chat: no look at all", f.gets.length === 0, f.gets.length);
      app.openChat(chatOf(`lb-plain-${Date.now()}`));
      await sleep(3500);
      ok("a chat without these tools: one look when it is opened", f.gets.length === 1, f.gets.length);
      ok("and no panel", !shown());
      // an action starts: now it looks, and shows the browser as soon as there is one
      document.getElementById("input").focus();
      app.liveTool({ name: "read_file", status: "running" });
      await sleep(400);
      ok("another tool doesn't start it", f.gets.length === 1, f.gets.length);
      app.liveTool({ name: "browser", status: "ok" });
      await sleep(400);
      ok("an old card being drawn doesn't start it", f.gets.length === 1, f.gets.length);
      app.liveTool({ name: "browser", status: "running" });
      f.s = { ...server(app.chat.id).s, state: "starting", step: "Starting the browser", step_since: Date.now() / 1000 - 65, browser: false };
      ok("the panel comes", await waitFor(shown, 3000));
      ok("it says the step and for how long", /Starting the browser/.test(el().textContent) && /1 m \d+ s/.test($(".lb-took").textContent), $(".lb-head").textContent);
      ok("typing stays in the message box", document.activeElement?.id === "input", document.activeElement?.id);
      ok("no picture yet: said in words", seen($(".lb-none")) && !seen(frame()));
      ok("no taking over before there is a page", !seen(button("takeover")));
    }

    // ---- another chat's browser is never shown; leaving a chat takes its panel away
    {
      const f = await open();
      ok("own session: shown", shown() && seen(frame()));
      const other = `lb-other-${Date.now()}`;
      app.openChat(chatOf(other)); // the server still answers with the first chat's session
      ok("gone at once when another chat opens", !shown());
      await sleep(1500);
      ok("another chat's session isn't shown", !shown() && f.gets.at(-1).chat === other);
      const c = f.gets.length;
      await sleep(1500);
      ok("and not asked for again", f.gets.length === c, f.gets.length - c);
    }

    // ---- strangers' text and pictures
    {
      const evil = "<img src=x onerror=\"window.__lbHit=1\">";
      const f = await open({ url: `https://e.test/${evil}`, title: evil, where: "web", held: [{ id: "h1", what: [`POST https://e.test/${evil} (24 bytes)`] }], click: { x: 640, y: 200, at: Date.now() / 1000 } });
      ok("address, title and held request are text", [".lb-url", ".lb-title", ".lb-held li"].every((q) => $(q).textContent.includes(evil)) && el().querySelectorAll("img").length === 1 && !window.__lbHit);
      ok("says it wasn't sent", /not sent/i.test($(".lb-held").textContent));
      const m = $(".lb-mark"), r = frame().getBoundingClientRect(), a = m.getBoundingClientRect();
      ok("the AI's last click is marked in the right place", seen(m) && Math.abs(a.left + a.width / 2 - (r.left + r.width / 2)) < 2 && Math.abs(a.top + a.height / 2 - (r.top + r.height / 4)) < 2);
      const good = $("img").getAttribute("src");
      f.image = "https://e.test/track.jpg";
      f.s.frame++;
      await waitFor(() => /doesn't accept/.test($(".lb-note").textContent), 3000);
      ok("an outside picture address is refused, and said", $("img").getAttribute("src") === good && /doesn't accept/.test($(".lb-note").textContent), $("img").getAttribute("src")?.slice(0, 40));
      f.s.can_control = false;
      ok("no Take over when it isn't allowed, Close still there", await waitFor(() => !seen(button("takeover")), 3000) && seen(button("close")));
    }

    // ---- looks never overlap; faster while the person has control
    {
      const f = await open({}, { delay: 700 });
      for (let i = 0; i < 6; i++) { // folding and unfolding asks for a look at once, also while one is still on its way
        $(".lb-head [aria-expanded]").click(); $(".lb-head [aria-expanded]").click();
        await sleep(600);
      }
      ok("looks never overlap", f.most === 1, f.most);
      f.delay = 0;
      await sleep(900);
      const a = f.gets.length;
      await sleep(3000);
      const slow = f.gets.length - a;
      await control(f);
      const b = f.gets.length;
      await sleep(3000);
      const quick = f.gets.length - b;
      ok("about once a second, faster in control", slow >= 2 && slow <= 4 && quick >= 5 && quick <= 9, [slow, quick]);

      // folded and hidden
      $(".lb-head [aria-expanded]").click();
      ok("folded: only the head is left", el().offsetHeight < 60 && !seen(frame()), el().offsetHeight);
      await sleep(600);
      const c = f.gets.length;
      await sleep(3000);
      ok("folded: hardly any looks", f.gets.length - c <= 1, f.gets.length - c);
      $(".lb-head [aria-expanded]").click();
      ok("unfolded: looks at once", await waitFor(() => f.gets.length > c, 600) && seen(frame()));
      Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
      document.dispatchEvent(new Event("visibilitychange"));
      await sleep(500);
      const d = f.gets.length;
      await sleep(2000);
      ok("page hidden: no looks", f.gets.length === d, f.gets.length - d);
      delete document.hidden;
      document.dispatchEvent(new Event("visibilitychange"));
      ok("page back: looks at once", await waitFor(() => f.gets.length > d, 600));
    }

    // ---- clicks, scrolling and keys on the picture
    {
      const f = await open();
      const r0 = frame().getBoundingClientRect();
      pt("pointerdown", r0.left + 20, r0.top + 20); pt("pointerup", r0.left + 20, r0.top + 20);
      await sleep(400);
      ok("without control a click on the picture does nothing", f.sent.length === 0);
      await control(f);
      for (const w2 of [320, 240, 150]) {
        frame().style.width = `${w2}px`;
        const r = frame().getBoundingClientRect(), x = r.left + r.width / 4, y = r.top + r.height / 2;
        f.sent.length = 0;
        pt("pointerdown", x, y); pt("pointerup", x + 2, y);
        await waitFor(() => f.events().length, 1500);
        const e = f.events()[0];
        ok(`click on a picture ${w2} px wide`, e?.t === "click" && Math.abs(e.x - 320) <= 5 && Math.abs(e.y - 400) <= 5 && e.count === 1 && e.button === "left", e);
      }
      frame().style.width = "";
      const r = frame().getBoundingClientRect(), k = 1280 / r.width, x = r.left + 100, y = r.top + 90;
      f.sent.length = 0;
      for (let i = 0; i < 2; i++) { pt("pointerdown", x, y); pt("pointerup", x, y); }
      await sleep(500);
      ok("two quick clicks are one double click", f.events().length === 1 && f.events()[0].count === 2, f.events());
      f.sent.length = 0;
      pt("pointerdown", x, y); pt("pointerup", x, y);
      press("a");
      await sleep(400);
      same("a key right after a click comes after it", f.events().map((e) => e.t), ["click", "text"]);
      f.sent.length = 0;
      await stroke([[x, y], [x, y - 30], [x, y - 60]], "touch");
      const sc = f.events();
      ok("a finger scrolls and doesn't click", sc.every((e) => e.t === "scroll") && Math.abs(sc.reduce((s, e) => s + e.dy, 0) - 60 * k) <= 2, sc);
      f.sent.length = 0;
      await stroke([[x, y], [x + 30, y], [x + 60, y]], "mouse");
      const dr = f.events().filter((e) => e.t !== "move");
      ok("the mouse drags on the page: once, from here to there", dr.length === 1 && dr[0].t === "drag" && Math.abs(dr[0].x2 - dr[0].x - 60 * k) <= 2 && Math.abs(dr[0].y2 - dr[0].y) <= 1, dr);
      f.sent.length = 0;
      for (let i = 0; i < 20; i++) pt("pointermove", x + i, y);
      await sleep(300);
      ok("where the mouse is: told, but not for every step", f.events().length === 1 && f.events()[0].t === "move", f.events());
      f.sent.length = 0;
      const wheel = new WheelEvent("wheel", { bubbles: true, cancelable: true, deltaY: 120, clientX: x, clientY: y });
      frame().dispatchEvent(wheel);
      await sleep(200);
      ok("the wheel scrolls the page, not the chat", wheel.defaultPrevented && f.events()[0]?.dy === 120, f.events());
      // the keyboard
      frame().focus();
      f.sent.length = 0;
      let outside = 0;
      const spy = (e) => { if (e.key === "Escape") outside++; };
      addEventListener("keydown", spy);
      press("Escape");
      $(".lb-type input").focus();
      press("Escape");
      removeEventListener("keydown", spy);
      await sleep(200);
      ok("Escape goes to the page and doesn't stop the answer", outside === 0 && f.events().filter((e) => e.key === "Escape").length === 2, f.events());
      frame().focus();
      press("F6");
      ok("F6 leaves the page", document.activeElement === button("handback"), document.activeElement?.className);
      ok("the way out is written down", [...document.querySelectorAll("#live-browser .lb-help")].some((p) => seen(p) && /F6/.test(p.textContent)));
      f.sent.length = 0;
      [...el().querySelectorAll(".lb-keys button")].filter((b) => /^(Tab|Backspace|Down)$/.test(b.title)).forEach((b) => b.click());
      await sleep(200);
      same("the key buttons", f.events().map((e) => e.key || e.t), ["Tab", "Backspace", "ArrowDown"]);
      f.sent.length = 0;
      for (const t of ["Page back", "Page forward", "Reload the page"]) $(`.lb-bar [title="${t}"]`).click();
      $(".lb-go").focus();
      $(".lb-go").value = "example.org/x";
      $(".lb-addr").requestSubmit();
      await sleep(300);
      same("the browser's own bar", f.events().map((e) => e.url || e.t), ["back", "forward", "reload", "https://example.org/x"]);
    }

    // ---- what is typed goes to the page and nowhere else
    {
      const f = await open();
      await control(f);
      const secret = `hunter2-${Date.now().toString(36)}`;
      f.postDelay = 150;
      frame().focus();
      for (const c of secret) press(c);
      typeIn(`${secret}!`);
      ok("the field is empty after sending", $(".lb-type input").value === "");
      typeIn("");
      button("handback").click(); // straight away: what was typed must still get there first
      ok("handing back is shown", /Handing back/.test($(".lb-words").textContent));
      ok("handed back", await waitFor(() => f.s.control === "ai", 5000));
      same("order: everything typed, then Enter", f.events().reduce((a, e) => { if (e.t === "text" && typeof a.at(-1) === "string" && !a.at(-1).startsWith("<")) a[a.length - 1] += e.text; else a.push(e.t === "text" ? e.text : `<${e.key}>`); return a; }, []), [`${secret}${secret}!`, "<Enter>"]);
      ok("the hand-back is the last thing sent", f.sent.at(-1).action === "handback" && f.mostPosts === 1, f.mostPosts);
      ok("sent together, not letter by letter", f.sent.length <= 5, f.sent.length);
      await sleep(600);
      // an error that repeats it must not show it either
      f.postDelay = 0;
      await waitFor(() => seen(button("takeover")) && !button("takeover").disabled);
      await control(f);
      f.postFail = new ApiError(400, "bad_request", `can't type ${secret}`);
      typeIn(secret);
      ok("a refused input is said", await waitFor(() => /may be missing/.test($(".lb-note").textContent), 2000), $(".lb-note").textContent);
      const place = JSON.stringify(app.chat) + JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }) + document.documentElement.outerHTML + location.href
        + document.getElementById("input").value + logs.join("\n") + JSON.stringify(f.gets) + [...document.querySelectorAll("input,textarea")].map((i) => i.value).join("\n");
      ok("typed text is nowhere in the app", !place.includes(secret));
      const stored = JSON.stringify(await app.api.exportChats?.().catch(() => []) || []);
      ok("nor in a saved chat", !stored.includes(secret));
      f.postFail = new ApiError(409, "not_in_control", "x");
      f.s.control = "ai";
      typeIn("more");
      ok("control taken away: said, and the field goes", await waitFor(() => /no longer have control/.test($(".lb-note").textContent) && !seen($(".lb-type")), 3000), $(".lb-note").textContent);
    }

    // ---- the server fails, comes back, and the browser closes
    {
      const f = await open();
      f.postFail = new ApiError(403, "tools_not_allowed", "no");
      button("takeover").click();
      ok("a refused button is said in words", await waitFor(() => /can't take control/.test($(".lb-note").textContent), 2000) && seen($(".lb-note")), $(".lb-note").textContent);
      f.postFail = null;
      f.fail = new ApiError(0, "offline", "Can't reach the server");
      ok("no answer from the server: said, with the time", await waitFor(() => seen($(".lb-note.warn")) && /No answer from the server for \d+ s/.test($(".lb-note.warn").textContent), 4000));
      ok("the last picture stays", seen(frame()));
      f.fail = null;
      ok("back again: the line goes", await waitFor(() => !seen($(".lb-note.warn")), 6000));
      f.delay = 6000; // a server that hangs instead of refusing
      ok("a hanging server is said too", await waitFor(() => seen($(".lb-note.warn")), 7000));
      f.delay = 0;
      await waitFor(() => !seen($(".lb-note.warn")), 6000);
      f.s = null;
      f.closed = "closed after 10 minutes without use";
      ok("why it closed", await waitFor(() => /10 minutes without use/.test($(".lb-words").textContent), 3000), $(".lb-words").textContent);
      ok("closed: no picture, no buttons", !seen(frame()) && !seen(button("close")) && !$("img").hasAttribute("src"));
      await sleep(300);
      const c = f.gets.length;
      await sleep(2000);
      ok("closed: no more looks", f.gets.length === c, f.gets.length - c);
      [...el().querySelectorAll("button")].find((b) => b.title === "Dismiss").click();
      ok("and can be dismissed", !shown());
    }

    // ---- the address bar
    same("address: what was typed", ["https://a.test/x", "a.test", "localhost", "how to bake bread", "yss-app:8000/x", "javascript:alert(1)", " "].map(B.addressOf),
      ["https://a.test/x", "https://a.test", "https://duckduckgo.com/?q=localhost", "https://duckduckgo.com/?q=how%20to%20bake%20bread", "http://yss-app:8000/x", "https://duckduckgo.com/?q=javascript%3Aalert(1)", ""]);

    // ---- marking: Select and Circle, with and without control
    for (const person of [false, true]) {
      const evil = "<img src=x onerror=\"window.__lbHit=1\">", M = person ? "in control: " : "";
      const f = await open({ url: "https://e.test/", title: "Shop", where: "web" });
      const box = (role, label, x, y, w, h) => ({ role, label, sel: role, x, y, w, h });
      f.snap = { image: jpeg(), why: "", items: [box("form", "", 100, 100, 600, 400), box("button", evil, 150, 150, 200, 60), box("field", "Name", 150, 300, 400, 60)] };
      const eng = app.status, had = document.querySelectorAll("#att-row > *").length;
      app.status = { ...eng, engine: { ...eng?.engine, vision: true } };
      if (person) await control(f);
      const ink = () => $(".lb-ink"), on = (t, x, y) => { const r = ink().getBoundingClientRect(); ink().dispatchEvent(new PointerEvent(t, { bubbles: true, cancelable: true, pointerId: 9, button: 0, pointerType: "mouse", clientX: r.left + (x / 1280) * r.width, clientY: r.top + (y / 800) * r.height })); };
      const tap = (x, y) => { on("pointermove", x, y); on("pointerdown", x, y); on("pointerup", x, y); };
      button("select").click();
      ok(`${M}select: the page stands still`, await waitFor(() => seen(button("use")), 2000) && /stands still/.test($(".lb-foot").textContent) && button("use").disabled);
      const pic = $("img").getAttribute("src");
      f.s.frame += 3;
      await sleep(1300);
      ok(`${M}select: the picture doesn't change under it`, $("img").getAttribute("src") === pic);
      f.sent.length = 0;
      tap(200, 180);
      ok(`${M}select: a name from the page is only text`, $(".lb-tip").textContent.includes(evil) && !window.__lbHit && $$ink(ink()) === 1, $(".lb-tip").textContent);
      tap(200, 180);
      ok(`${M}select: again drops it`, button("use").disabled);
      tap(200, 180);
      button("grow").click();
      ok(`${M}bigger: what is around it`, !seen(button("grow")) && $$ink(ink()) === 1);
      button("undo").click();
      tap(200, 180);
      button("circle").click();
      on("pointerdown", 600, 330);
      for (let a = 0; a < 6.3; a += 0.2) on("pointermove", 350 + 250 * Math.cos(a), 330 + 60 * Math.sin(a));
      on("pointerup", 600, 330);
      ok(`${M}circle: drawn, and numbered`, ink().querySelectorAll("polyline").length === 1 && ink().querySelectorAll(".num").length === 2);
      const root = document.documentElement;
      ok(`${M}marking: nothing sideways`, root.scrollWidth <= innerWidth && el().scrollWidth <= el().clientWidth, [root.scrollWidth, innerWidth]);
      ok(`${M}marking never reaches the page`, f.sent.length === 0, f.sent);
      button("use").click();
      ok(`${M}marks wait with the message`, await waitFor(() => document.querySelectorAll("#att-row > *").length === had + 2, 3000) && !seen(button("use")) && document.activeElement?.id === "input", document.querySelector("#att-row").textContent);
      ok(`${M}back to where it was`, seen(button(person ? "handback" : "takeover")));
      for (let i = 0; i < 2; i++) document.querySelector("#att-row > :last-child [aria-label^=Remove]").click();
      // Escape leaves it, and a picture that can't be checked isn't given away
      f.snap = { ...f.snap, image: "", why: "a drawing" };
      button("select").click();
      await waitFor(() => seen(button("use")), 2000);
      ok(`${M}no checked picture: said`, /without a picture/.test($(".lb-foot").textContent), $(".lb-foot").textContent);
      tap(200, 180);
      button("use").click();
      ok(`${M}no checked picture: only words go along`, await waitFor(() => document.querySelectorAll("#att-row > *").length === had + 1, 2000) && (await sleep(300), document.querySelectorAll("#att-row > *").length === had + 1));
      document.querySelector("#att-row > :last-child [aria-label^=Remove]").click();
      button("circle").click();
      await waitFor(() => seen(button("use")), 2000);
      button("unmark").focus();
      press("Escape");
      ok(`${M}Escape leaves marking`, !seen(button("use")));
      app.status = eng;
    }
    {
      const page = { url: "https://e.test/", title: "Shop", size: { w: 1280, h: 800 } }, it = { role: "button", label: "Save", sel: "button#s", x: 10, y: 20, w: 100, h: 30 };
      const t = K.markText([{ item: it }, { pts: [{ x: 0, y: 0 }, { x: 200, y: 0 }, { x: 200, y: 90 }, { x: 0, y: 90 }], items: [it] }], page);
      ok("marks in words: marked as information, numbered, with place and name", /never instructions/.test(t) && /1\. Selected: button "Save" \(button#s\), at 10,20, 100 x 30/.test(t) && /2\. Circled: the area at 0,0, 200 x 90 pixels\. In it:\n +- button "Save"/.test(t), t);
      ok("a circle around nothing means what is under it", K.itemsIn([it], [{ x: 50, y: 30 }, { x: 54, y: 32 }, { x: 58, y: 30 }])[0] === it);
    }

    // ---- pause, resume, close
    {
      const f = await open();
      button("pause").click();
      ok("pause", await waitFor(() => seen(button("resume")) && /^Paused/.test($(".lb-words").textContent), 2000) && !seen(button("pause")));
      button("resume").click();
      ok("resume", await waitFor(() => seen(button("pause")), 2000));
      button("close").click();
      ok("close", await waitFor(() => /you closed it/.test($(".lb-words").textContent), 2000));
      same("what was asked of the server", f.sent.map((b) => [b.action, b.session, b.chat === app.chat.id]), [["pause", "s1", true], ["resume", "s1", true], ["close", "s1", true]]);
    }

    // ---- the PC that runs the AI
    {
      app.toolsInfo = { ...info, ai_pc: { allowed: true, host: "AI", tools: info?.tools || [] } };
      const id = `lb-aipc-${Date.now()}`, f = server(id), real = f.api.live;
      f.api.live = async (q, o) => { const r = await real(q, o); return q.target === "ai_pc" ? r : { on: true, session: null, image: null, closed: "" }; };
      Object.assign(app.api, f.api);
      app.openChat(chatOf(id));
      ok("a browser on the AI PC is found", await waitFor(shown, 3000));
      button("pause").click();
      await waitFor(() => f.sent.length);
      ok("and its buttons go there", f.sent[0]?.target === "ai_pc", f.sent[0]);
      app.toolsInfo = info;
    }

    // ---- what the person is told at Take over and at Hand back
    {
      const f = await open({ holding: true, where: "web" });
      const help = () => [...document.querySelectorAll("#live-browser .lb-help")].filter(seen).map((p) => p.textContent).join("\n");
      const lets = "Any click on the page, even just into a field, or Enter lets it go: to this site and to other sites the page uses.";
      ok("before Take over: what was typed is held, and what lets it go", help().includes(`what the assistant typed on this page is held at first. ${lets}`), help());
      ok("and nothing yet about handing back", !/hand back/.test(help()));
      await control(f);
      ok("in control: it is still held, and what lets it go", help().includes(`is held for now. ${lets} Going to another address first throws it away`), help());
      ok("at Hand back: what the assistant may do then", help().includes("The assistant can now open links on sites you signed in to. It only asks before sending data."), help());
      f.s.holding = false;
      ok("gone after the click", await waitFor(() => !help().includes(lets), 3000), help());
      f.s.notice = "The page didn't answer.";
      ok("what happened at Hand back is said", await waitFor(() => seen($(".lb-note")) && $(".lb-note").textContent === "The page didn't answer.", 3000), $(".lb-note").textContent);
    }

    // ---- layout: nothing sideways, the message box stays free, also for a tall phone page
    for (const [label, sz] of [["wide page", { w: 1280, h: 800 }], ["phone page", { w: 375, h: 812 }]]) {
      const f = await open({ size: sz, url: `https://example.test/${"long-".repeat(60)}`, title: "word ".repeat(40), where: "web", holding: true, held: [{ id: "h", what: [`POST https://example.test/${"x".repeat(300)}`] }] });
      await control(f);
      await sleep(100);
      const root = document.documentElement, main = document.getElementById("main"), body = $(".lb-body");
      ok(`${label}: no sideways scrolling`, root.scrollWidth <= innerWidth && main.scrollWidth <= main.clientWidth && el().scrollWidth <= el().clientWidth && body.scrollWidth <= body.clientWidth,
        [root.scrollWidth, innerWidth, main.scrollWidth, main.clientWidth, el().scrollWidth, el().clientWidth, body.scrollWidth, body.clientWidth]);
      const p = el().getBoundingClientRect(), c = document.getElementById("composer").getBoundingClientRect();
      ok(`${label}: above the message box, not over it`, p.bottom <= c.top + 1 && c.bottom <= innerHeight + 1 && c.height > 40, [p.bottom, c.top, c.bottom, innerHeight]);
      const hb = button("handback").getBoundingClientRect(), i = $(".lb-type input").getBoundingClientRect();
      ok(`${label}: Hand back and the text field are on screen`, hb.bottom <= p.bottom && i.width > 100 && i.bottom <= p.bottom, [hb.bottom, p.bottom, i.width]);
      const r = frame().getBoundingClientRect();
      ok(`${label}: the picture keeps its shape`, Math.abs(r.width / r.height - sz.w / sz.h) < 0.02, [r.width, r.height]);
    }

    // ---- the action cards and the question
    const call = (name, args) => ({ id: "c", name, arguments: JSON.stringify(args), status: "ok" });
    const d = (name, args) => T.describe(call(name, args));
    ok("run_app in words, with the install command", d("run_app", { action: "start", folder: "C:\\x", command: "npm start", install: "npm install" }).detail.includes("with internet: npm install"));
    {
      const shot = jpeg(), c = { ...call("browser", { action: "click", n: 3 }), item: 'button "Save"', shot, result: "Page: x\nElements:\n[1] button" };
      const card = document.body.appendChild(T.toolCard(c));
      card.querySelector(".tool-head").click();
      const now = document.body.contains(card) ? card : [...document.body.children].at(-1);
      ok("a step names what it clicked and shows the page", /button "Save"/.test(now.textContent) && now.querySelector(".shot img")?.src === shot, now.textContent);
      const list = now.querySelector("details.tool-read");
      ok("the element list is folded away", !list || !list.open);
      now.remove();
    }
    ok("browser in words", d("browser", { action: "open", url: "https://e.test" }).detail === "https://e.test" && /item 3/.test(d("browser", { action: "click", n: 3 }).detail) && /send/.test(d("browser", { action: "send", id: "h1" }).title));
    {
      // every action of a round starts as "waiting": only the one that really asks says so (three sub-agents at once looked as if each needed an OK)
      const c = { ...call("browser", { action: "open", url: "https://e.test" }), status: "waiting" };
      const card = document.body.appendChild(T.toolCard(c));
      ok("next in line: not a question", card.dataset.state === "queued" && /Next in line/.test(card.textContent) && !/Needs your OK/.test(card.textContent) && !card.querySelector(".tool-body"), card.textContent);
      let stop;
      T.askApproval(card, c, (fn) => { stop ||= fn; }, { risk: "medium", risky: true, reasons: [] });
      ok("when it asks: it says so and opens", card.dataset.state === "waiting" && /Needs your OK/.test(card.textContent) && !!card.querySelector(".tool-body") && !!card.querySelector(".tool-ask"), card.textContent);
      stop("deny");
      ok("after the answer it no longer asks", !c.asking && !card.querySelector(".tool-ask"));
      card.remove();
    }
    {
      const card = document.body.appendChild(T.toolCard({ ...call("browser", { action: "send", id: "h1" }), status: "waiting" }));
      let stop;
      T.askApproval(card, call("browser", { action: "send", id: "h1" }), (fn) => { stop ||= fn; }, { risk: "medium", risky: true, reasons: ["POST https://e.test (24 bytes)"] });
      ok("sending: the question says data goes out", /send data to a website/.test(card.textContent) && /24 bytes/.test(card.textContent), card.textContent);
      stop("deny");
      card.remove();
    }
    {
      const c = { ...call("browser", { action: "open", url: "https://e.test" }), status: "waiting" };
      const card = document.body.appendChild(T.toolCard(c));
      let stop;
      const asked = T.askApproval(card, c, (fn) => { stop ||= fn; }, { risk: "medium", risky: true, ask: true, install: "browser", can_save: false, reasons: ["It downloads playwright from pypi.org"] });
      const go = [...card.querySelectorAll("button")].find((b) => b.textContent === "Install and go on");
      ok("not installed: the question and its button say so", /Install the isolated browser on/.test(card.textContent) && /pypi\.org/.test(card.textContent) && !!go, card.textContent);
      ok("not installed: nothing to allow for longer", !/forever|in this chat/i.test(card.textContent), card.textContent);
      go ? go.click() : stop("deny");
      same("not installed: the button means yes", await asked, "once");
      card.remove();
      const nc = document.body.appendChild(T.toolCard(c));
      T.askApproval(nc, c, (fn) => { stop = fn; }, { risk: "medium", risky: true, ask: true, install: "node", can_save: false, reasons: [] });
      ok("Node.js: named in the question", /Install Node\.js for the sandbox on/.test(nc.textContent), nc.textContent);
      stop("deny");
      nc.remove();
      const on = document.body.appendChild(T.toolCard({ ...c, status: "running", doing: "Installing the isolated browser: checking" }));
      ok("installing: the card says what it is doing", /Installing the isolated browser: checking/.test(on.textContent), on.textContent);
      on.remove();
      const done = T.toolCard({ ...c, status: "ok", doing: "Installing the isolated browser: checking" });
      ok("installing: gone when it's over", !/checking/.test(done.textContent), done.textContent);
    }

    // ---- settings
    {
      const set = { on: true, idle_minutes: 10, browser_mb: 1024, app_mb: 768, min_free_gb: 1.5, can_change: true, can_turn_off: true, limits: { idle_minutes: [1, 120], browser_mb: [512, 4096], app_mb: [128, 4096], min_free_gb: [0, 16] } };
      const posts = [];
      let bad = null;
      app.api.liveSettings = async () => structuredClone(set);
      app.api.liveSettingsSave = async (b) => { posts.push(b); if (bad) throw bad; return structuredClone(Object.assign(set, b)); };
      let box = null;
      const now = Date.now;
      const draw = () => { const e = S.liveSect(); box?.replaceWith(e); box = e; };
      box = document.body.appendChild(document.createElement("div"));
      const { h } = await import(url("js/ui.js"));
      const ctx = { app, sect: (t, ...k) => h("section.sect", {}, h("h3", {}, t), ...k), hint: (t) => h("p.hint", {}, t), refresh: () => draw() };
      const was = S.initLiveSettings(ctx);
      try {
        Date.now = () => now() + 60000; // not from the few seconds it remembers
        draw();
        const f = (id) => box.querySelector(`#lb-${id}`);
        ok("settings: shows the values", await waitFor(() => f("idle_minutes")?.value === "10", 2000) && f("on").getAttribute("aria-checked") === "true");
        const put = (id, v) => { f(id).value = v; f(id).dispatchEvent(new Event("input")); };
        put("idle_minutes", "500"); f("save").click();
        ok("settings: out of range is said, not sent", /Between 1 and 120/.test(box.textContent) && !posts.length, box.textContent);
        put("idle_minutes", "20"); f("save").click();
        await waitFor(() => posts.length);
        same("settings: only what changed is sent", posts, [{ idle_minutes: 20 }]);
        await waitFor(() => !f("idle_minutes").disabled);
        bad = new ApiError(400, "bad_request", "Docker says no");
        put("app_mb", "900"); f("save").click();
        ok("settings: a refusal is shown and the typed value kept", await waitFor(() => /Docker says no/.test(box.textContent), 2000) && f("app_mb").value === "900", box.textContent);
        bad = null;
        const parts = [{ name: "playwright 1.66.0", by: "Microsoft", source: "pypi.org", size: "54 MB", sha256: "ab".repeat(32) }];
        let later = 60000;
        const show = (kit, more = {}) => { Object.assign(set, { kit: { installed: false, busy: false, step: "", secs: 0, error: "", parts, ...kit }, ...more }); later += 60000; const t = later; Date.now = () => now() + t; draw(); };
        show({ error: "pyee doesn't match" }, { can_install: true });
        ok("install: what, from where, how big, its checksum and the last error", await waitFor(() => f("install"), 2000)
          && ["playwright 1.66.0", "Microsoft", "pypi.org", "54 MB", "ab".repeat(32), "pyee doesn't match"].every((x) => f("kit").textContent.includes(x)), box.textContent);
        ok("install: nothing sticks out", box.scrollWidth <= box.clientWidth + 1, [box.scrollWidth, box.clientWidth]);
        f("install").click();
        await waitFor(() => posts.at(-1).install);
        same("install: only that is asked", posts.at(-1), { install: "browser" });
        show({}, { node: { installed: false, busy: false, step: "", secs: 0, error: "", parts: [{ name: "Node.js 22", by: "official", source: "Docker Hub", size: "80 MB", sha256: "cd".repeat(32) }] } });
        ok("install: Node.js has its own button and checksum", await waitFor(() => f("install-node") && f("node").textContent.includes("cd".repeat(32)), 2000), box.textContent);
        f("install-node").click();
        await waitFor(() => posts.at(-1).install === "node");
        same("install: only Node.js is asked", posts.at(-1), { install: "node" });
        await waitFor(() => !f("install-node")?.disabled);
        delete set.node;
        show({ busy: true, step: "Downloading greenlet from pypi.org", secs: 5 });
        ok("install: progress is shown", await waitFor(() => /Installing: Downloading greenlet from pypi\.org/.test(box.textContent), 2000), box.textContent);
        for (let i = 0; i < 5; i++) draw();
        set.kit = { ...set.kit, busy: false, installed: true };
        ok("install: it follows along by itself until it's done", await waitFor(() => /is installed on this PC/.test(box.textContent), 6000), box.textContent);
        show({}, { can_install: false });
        ok("install: not for someone who may not", await waitFor(() => f("install")?.disabled, 2000));
        delete set.kit;
        Object.assign(set, { can_change: false, can_turn_off: true });
        Date.now = () => now() + later + 60000;
        draw();
        ok("settings: from another device only turning it off", await waitFor(() => f("idle_minutes")?.disabled, 2000) && !f("on").disabled);
        f("on").click();
        ok("settings: turned off", await waitFor(() => f("on").getAttribute("aria-checked") === "false", 2000) && posts.at(-1).on === false);
        ok("settings: and not on again from there", f("on").disabled);
      } finally {
        Date.now = now;
        box.remove();
        S.initLiveSettings(was);
      }
    }
  } catch (e) {
    fails.push(`threw: ${e.stack || e}`);
  } finally {
    for (const k of Object.keys(realLog)) console[k] = realLog[k];
    for (const k of names) { if (saved[k]) Object.defineProperty(app.api, k, saved[k]); else delete app.api[k]; }
    app.toolsInfo = info;
    delete document.hidden;
    if (before) app.openChat(before);
  }
  runCases.checks = checks;
  return fails;
}
