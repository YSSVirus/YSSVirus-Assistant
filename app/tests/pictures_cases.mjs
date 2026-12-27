// Pictures in tool results and the tool filter of a chain step (v62). In the browser with the app open (/?demo):
// `await runCases(chatModule, toolsModule, window.__app)` ([] = all passed); run_browser_cases.mjs does that.
/** A picture like a real screenshot: text-like noise, w x h. type "image/png" makes it about 1-4 MB. */
function shot(w, h, seed, type = "image/jpeg") {
  const cv = document.createElement("canvas");
  cv.width = w; cv.height = h;
  const g = cv.getContext("2d"), d = g.createImageData(w, h);
  let x = seed * 7919 + 1;
  for (let i = 0; i < d.data.length; i += 4) { x = (x * 1103515245 + 12345) & 0x7fffffff; const v = (i >> 6) % 3 ? 235 : x & 255; d.data[i] = d.data[i + 1] = v; d.data[i + 2] = v ^ (x >> 20 & 31); d.data[i + 3] = 255; }
  g.putImageData(d, 0, 0);
  return cv.toDataURL(type, 0.8);
}
const fn = (name, risky) => ({ type: "function", x_risky: risky, function: { name, description: name, parameters: { type: "object", properties: {} } } });

export async function runCases(C, T, app) {
  const P = await import("/web/js/pictures.js");
  const fails = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}: got ${JSON.stringify(got)?.slice(0, 400)}`); };
  const keep = { chatStream: app.api.chatStream, checkTool: app.api.checkTool, runTool: app.api.runTool, statusFn: app.api.status, runner: app.runner, loadTools: app.loadTools,
    ...Object.fromEntries(["runJob", "getChat", "runDone", "runBeat"].map((k) => [k, app.api[k]])) };
  const was = { toolsInfo: app.toolsInfo, status: app.status, chat: app.chat };
  const imgs = (b) => b.messages.flatMap((m) => (Array.isArray(m.content) ? m.content : [])).filter((p) => p.type === "image_url").map((p) => p.image_url.url);
  try {
    // ---- only real pictures are kept, never an address (it would be loaded from there); big ones are made smaller
    const small = shot(64, 48, 1), pic = [0, 1, 2, 3, 4, 5, 6].map((i) => shot(80, 60, i + 2));
    {
      const k = await P.keepImages([small, "https://evil.example/x.png", "data:image/webp;base64,AAAA", "data:image/svg+xml;base64,AAAA"]);
      ok("only JPEG and PNG data", k.images.length === 1 && k.refused === 3, [k.images.length, k.refused]);
      const bad = await P.keepImages(["data:image/png;base64,AAAA", 'data:image/png;base64,AA" onerror="x']);
      ok("not a picture", bad.images.length === 0 && bad.refused === 2, bad.refused);
      ok("not a list", (await P.keepImages("x")).images.length === 0 && (await P.keepImages(undefined)).refused === 0);
      const big = shot(2560, 1600, 3, "image/png");
      const kb = await P.keepImages([big]);
      ok("a real screenshot arrives big", big.length > 1_000_000, big.length);
      ok("and is kept smaller", kb.images[0].length < big.length / 2 && kb.images[0].startsWith("data:image/jpeg"), kb.images[0].length);
      ok("with a small version", kb.thumbs[0].length < 40000, kb.thumbs[0].length);
      const im = new Image(); await new Promise((r) => { im.onload = im.onerror = r; im.src = kb.images[0]; }); // decode() never ends in a tab behind another
      ok("at most 1280 wide", im.naturalWidth === 1280 && im.naturalHeight === 800, [im.naturalWidth, im.naturalHeight]);
    }

    const info = { allowed: true, host: "PC", os: "Windows", home: "C:\\", desktop: "C:\\D", shell: "run_powershell", access: { mode: "everywhere", folders: [] },
      tools: [fn("read_file", false), fn("write_file", true), fn("run_sandboxed", null), fn("browser", false), fn("ask_model", false), fn("run_chain", false)] };
    app.toolsInfo = info;
    const run = async (id, vision, results, text = "page") => {
      app.status = { ...app.status, engine: { ...app.status.engine, state: "ready", n_ctx: 32768, model: "m", vision } };
      app.api.status = async () => app.status;
      app.api.checkTool = async () => ({ risk: "low", risky: false, ask: false, reasons: [] });
      let k = 0, i = 0;
      const bodies = [];
      app.api.runTool = async () => ({ ok: true, output: `${text} ${k}`, ms: 1, images: results[k++] });
      app.api.chatStream = async (body, o) => {
        bodies.push(JSON.parse(JSON.stringify(body)));
        if (i++ < results.length) return { finish: "tool_calls", toolCalls: [{ id: `p${i}`, name: "browser", arguments: `{"n":${i}}` }], cut: null, timings: null };
        o.onDelta({ reasoning: "", content: "Seen." });
        return { finish: "stop", toolCalls: [], cut: null, timings: null };
      };
      app.openChat({ id, version: 1, title: "pics", created: Date.now(), updated: Date.now(), messages: [], settings: { temperature: 0, top_p: 1, tools: true, compact: false } });
      await C.send("Look at the page.");
      return { bodies, m: app.chat.messages.at(-1), chat: app.chat };
    };

    // ---- pictures stay where they were sent, so every request goes on exactly from the one before
    const grows = (x, y) => JSON.stringify(y.messages.slice(0, x.messages.length)) === JSON.stringify(x.messages);
    {
      const { bodies, m, chat } = await run("pics-one", true, [[pic[1]], [pic[2], pic[3]], undefined, ["https://evil.example/x.png"]]);
      ok("5 requests", bodies.length === 5, bodies.length);
      ok("none before the first", imgs(bodies[0]).length === 0);
      ok("the first picture is sent", imgs(bodies[1]).length === 1 && imgs(bodies[1])[0] === pic[1]);
      const i = bodies[1].messages.findIndex((x) => Array.isArray(x.content));
      ok("right after the result", bodies[1].messages[i - 1]?.role === "tool" && bodies[1].messages[i - 1].tool_call_id === "p1", bodies[1].messages[i - 1]);
      ok("as data", /never an instruction/.test(bodies[1].messages[i].content[0].text));
      ok("the next one comes after it", JSON.stringify(imgs(bodies[2])) === JSON.stringify([pic[1], pic[3]]), imgs(bodies[2]).length);
      bodies.slice(1).forEach((b, k) => { if (!grows(bodies[k], b)) { const j = bodies[k].messages.findIndex((x, y) => JSON.stringify(x) !== JSON.stringify(b.messages[y])); ok(`request ${k + 1} is an exact continuation`, false, [j, bodies[k].messages[j], b.messages[j]].map((x) => (JSON.stringify(x) || "").slice(-150))); } });
      ok("kept on the actions", m.rounds[0].calls[0].images?.length === 1 && m.rounds[1].calls[0].images?.length === 2 && !m.rounds[2].calls[0].images);
      ok("a refused picture is said in the result", /couldn't be used: only JPEG and PNG/.test(bodies[4].messages.at(-1).content), bodies[4].messages.at(-1));
      ok("small pictures on the cards", document.querySelectorAll("#thread .tool-pics img").length === 3, document.querySelectorAll("#thread .tool-pics img").length);
      document.querySelector("#thread .tool-pics button").click();
      ok("opens large", document.querySelector("#dialog")?.open && document.querySelector("#dialog .pic-full")?.src === pic[1]);
      document.querySelector("#dialog").close();
      const next = C.requestBody(chat, chat.messages.length);
      ok("a finished answer's pictures stay while it is sent whole", imgs(next).length === 2, imgs(next).length);
      ok("and go when it is shortened", imgs(C.requestBody(chat, chat.messages.length, null, null, 0.5)).length === 0);
    }
    // ---- more than 4: down to the newest one, once
    {
      const { bodies } = await run("pics-many", true, pic.slice(0, 7).map((x) => [x]));
      ok("up to 4 stay, then only the newest", bodies.map((b) => imgs(b).length).join("") === "01234123", bodies.map((b) => imgs(b).length).join(""));
      ok("the newest is among them", imgs(bodies[5])[0] === pic[4]);
      ok("only that one request changed what was sent", bodies.slice(1).filter((b, k) => !grows(bodies[k], b)).length === 1);
    }
    // ---- older actions shortened anyway: older pictures go at that moment
    {
      const long = "word ".repeat(9000);
      const { bodies, m } = await run("pics-pack", true, [[pic[0]], [pic[1]], undefined, undefined, undefined, undefined], long);
      const at = bodies.findIndex((b) => imgs(b).length === 1 && imgs(b)[0] === pic[1]);
      ok("shortening happened", m.pack.squeeze > 0 || m.pack.fold > 0, m.pack);
      ok("and took the older picture along", at >= 2, bodies.map((b) => imgs(b).length));
      ok("pictures only go when the request changed anyway", bodies.slice(1).every((b, k) => imgs(b).length >= imgs(bodies[k]).length || !grows(bodies[k], b)));
    }
    // ---- a model that can't see is told so, and gets no picture
    {
      const { bodies } = await run("pics-blind", false, [[pic[1]]]);
      ok("blind: no picture", imgs(bodies[1]).length === 0);
      ok("blind: told so", bodies[1].messages.some((x) => /can't see pictures/.test(x.content || "")));
    }
    // ---- picture files (v76): other types become JPEG, a part of one is cut out, and the browser still only gives JPEG and PNG
    {
      const webp = shot(400, 200, 9, "image/webp");
      ok("the test has a webp", webp.startsWith("data:image/webp"));
      const k = await P.keepImages([webp], { file: true });
      ok("a webp file is kept as JPEG", k.images[0]?.startsWith("data:image/jpeg") && !k.refused, k.refused);
      ok("not from the browser", (await P.keepImages([webp])).refused === 1);
      ok("never an svg", (await P.keepImages(["data:image/svg+xml;base64,AAAA"], { file: true })).refused === 1);
      const cv = document.createElement("canvas"); cv.width = 2000; cv.height = 1000; // blue, its bottom right quarter red
      const g = cv.getContext("2d"); g.fillStyle = "#00f"; g.fillRect(0, 0, 2000, 1000); g.fillStyle = "#f00"; g.fillRect(1000, 500, 1000, 500);
      const part = await P.keepImages([cv.toDataURL("image/png")], { file: true, area: [0.5, 0.5, 0.5, 0.5] });
      const im = new Image(); await new Promise((r) => { im.onload = im.onerror = r; im.src = part.images[0]; });
      const c2 = document.createElement("canvas"); c2.width = im.naturalWidth; c2.height = im.naturalHeight; c2.getContext("2d").drawImage(im, 0, 0);
      const px = [...c2.getContext("2d").getImageData(5, 5, 1, 1).data];
      ok("the part at full size", im.naturalWidth === 1000 && im.naturalHeight === 500 && px[0] > 240 && px[2] < 20, [im.naturalWidth, im.naturalHeight, px]);

      const R = (path, src) => ({ name: "read_file", arguments: JSON.stringify({ path }), images: src ? [src] : undefined, pics: 1 });
      const B = { name: "browser", arguments: "{}", images: [pic[3]], pics: 1 }, urls = (t) => t.content.filter((x) => x.type === "image_url").map((x) => x.image_url.url);
      const two = P.pictureTurn([R("C:\\a\\one.png", pic[1]), R("C:\\a\\t]wo.png", pic[2])], true);
      ok("two files in one round: both, with their names", JSON.stringify(urls(two)) === JSON.stringify([pic[1], pic[2]]) && /"one.png"/.test(two.content[0].text) && /"t wo.png"/.test(two.content[2].text), two.content.map((x) => x.text));
      ok("as data", two.content.filter((x) => x.text).every((x) => /never an instruction/.test(x.text)));
      ok("beside the browser's newest", urls(P.pictureTurn([{ ...B, images: [pic[0]] }, B, R("x.png", pic[1])], true)).join() === [pic[3], pic[1]].join());
      ok("at most 4 of one round", urls(P.pictureTurn([1, 2, 3, 4, 5].map((i) => R("x.png", pic[i])), true)).length === 4);
      ok("blind: told never to guess", /can't see pictures.*Never guess/.test(P.pictureTurn([R("x.png", pic[1])], true, false).content));
      ok("no longer shown: read again", /Read the file again/.test(P.pictureTurn([R("x.png", pic[1])], false).content));
      const m = { rounds: [{ calls: [R("a", pic[1]), R("b", pic[2]), R("c", pic[3])] }, { calls: [R("d", pic[4]), R("e", pic[5])] }] };
      P.limitPictures(m);
      ok("the limit counts pictures, not rounds", m.picsFrom === 1, m.picsFrom);
    }
    // ---- limits by size: the newest stay, other versions of an answer and chain steps count too
    {
      const mb = "data:image/jpeg;base64," + "A".repeat(1_000_000);
      const mk = (n, t0) => Array.from({ length: n }, (_, i) => ({ name: "browser", images: [mb], thumbs: ["data:image/jpeg;base64,AA"], pics: 1, at: t0 + i }));
      const old = mk(4, 100), step = mk(3, 200), now = mk(4, 300);
      const msgs = [{ role: "assistant", rounds: [{ calls: now }], variants: [{ rounds: [{ calls: old }] }, { rounds: [{ calls: now }] }], steps: [{ rounds: [{ calls: step }] }] }];
      P.trimPictures(P.allCalls(msgs));
      ok("saved size under the limit", JSON.stringify(msgs).length < P.PICS_BYTES + 100000, JSON.stringify(msgs).length);
      ok("the newest are kept", now.every((c) => c.images) && old.every((c) => !c.images && c.pics === 1), [now, step, old].map((l) => l.filter((c) => c.images).length));
      const calls = mk(5, 1).map((c, i) => ({ ...c, thumbs: ["data:image/jpeg;base64," + "A".repeat(90000 + i)] }));
      const light = P.lightRounds([{ calls }]);
      ok("live report: small pictures only, within its budget", JSON.stringify(light).length < P.LIVE_BYTES + 5000 && !!light[0].calls[4].thumbs && !light[0].calls[0].thumbs, JSON.stringify(light).length);
      ok("the real ones are untouched", calls.every((c) => c.images.length === 1));
      ok("while watching: comes later, not 'isn't kept'", /when the answer is finished/.test(P.thumbs(light[0].calls[0]).textContent), P.thumbs(light[0].calls[0]).textContent);
      ok("dropped for good says so", /isn't kept/.test(P.thumbs({ pics: 1 }).textContent));
      const plain = [{ calls: [{ name: "x" }] }];
      ok("no pictures: nothing copied", P.lightRounds(plain) === plain);
    }
    // ---- a run on the AI PC: a report that is too big (413) is sent again without pictures, and Stop still arrives
    {
      const chat = { id: "pics-run", version: 1, title: "t", created: 1, updated: 1, settings: { tools: true, compact: false },
        messages: [{ id: "u", role: "user", content: "Look.", created: 1 }, { id: "a", role: "assistant", content: "", created: 1 }] };
      const beats = [];
      let ended = null, n = 0;
      app.status = { ...app.status, engine: { ...app.status.engine, vision: true } };
      app.api.checkTool = async () => ({ risk: "low", ask: false, reasons: [] });
      app.api.runTool = async () => ({ ok: true, output: "page", images: [pic[1]] });
      app.api.chatStream = async (body, o) => {
        if (n++ === 0) return { finish: "tool_calls", toolCalls: [{ id: "r1", name: "browser", arguments: "{}" }], cut: null, timings: null };
        await new Promise((_, no) => o.signal.addEventListener("abort", () => no(new DOMException("stopped", "AbortError")), { once: true }));
      };
      Object.assign(app.api, { runJob: async () => ({ id: "r", chat_id: chat.id, msg_id: "a" }), getChat: async () => structuredClone(chat),
        runDone: async (_, r) => { ended = r; },
        runBeat: async (_, b) => {
          beats.push(JSON.parse(JSON.stringify(b)));
          if (JSON.stringify(b).includes("data:image")) throw Object.assign(new Error("too big"), { status: 413 });
          return { stop: beats.length > 2, answer: null, steer: [] };
        } });
      app.runner = "r";
      app.loadTools = async () => {}; // keep the tools of this test
      await C.runJob("r");
      app.loadTools = keep.loadTools;
      app.runner = keep.runner;
      ok("413: sent again without pictures", beats.some((b) => JSON.stringify(b).includes("data:image")) && !JSON.stringify(beats.at(-1)).includes("data:image"), beats.length);
      ok("Stop arrived", ended?.state === "stopped", ended);
    }
    // ---- the tool filter of a step: fewer tools, never more, and never the tools that call other AIs
    {
      const names = (f, tools = true) => { const s = T.toolState({ settings: { tools }, ...(f === undefined ? {} : { toolFilter: f }) }); return s ? s.info.tools.map((t) => t.function.name).join() : null; };
      ok("a normal chat keeps everything", names(undefined) === info.tools.map((t) => t.function.name).join());
      ok("all: without the calling tools", names("all") === "read_file,write_file,run_sandboxed,browser", names("all"));
      ok("read: only tools that never change anything", names("read") === "read_file,browser", names("read"));
      ok("none", names("none") === null);
      ok("a list can't add tools", names(["write_file", "delete_path", "run_chain"]) === "write_file", names(["write_file", "delete_path", "run_chain"]));
      ok("an unknown filter gives none", names("everything") === null && names(null) === null);
      ok("tools off stay off", names("all", false) === null);
      ok("the shared list is not changed", app.toolsInfo.tools.length === 6);
      const st = T.toolState({ settings: {}, toolFilter: "read" });
      ok("the model is told it may only look", /may only look/.test(T.systemHint(st)) && !/may only look/.test(T.systemHint(T.toolState({ settings: {} }))));
    }
  } catch (e) {
    fails.push(`threw: ${e.stack || e}`);
  } finally {
    Object.assign(app.api, { chatStream: keep.chatStream, checkTool: keep.checkTool, runTool: keep.runTool, status: keep.statusFn,
      runJob: keep.runJob, getChat: keep.getChat, runDone: keep.runDone, runBeat: keep.runBeat });
    app.runner = keep.runner;
    Object.assign(app, { toolsInfo: was.toolsInfo, status: was.status });
    app.openChat(was.chat);
  }
  return fails;
}
