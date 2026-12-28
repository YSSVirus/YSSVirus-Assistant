// The network view (web/js/netview.js) and the chat's own look.
// In the browser at /web/?demo: (await import("/tests/run_browser_cases.mjs")).runAll(["netview"]) → [] = passed.
const until = async (fn, ms = 6000) => { for (const t = Date.now(); Date.now() - t < ms; await new Promise((r) => setTimeout(r, 20))) { const v = fn(); if (v) return v; } return null; };

export async function runCases(N, app) {
  const fails = [], $ = (s) => document.querySelector(s);
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}: got ${JSON.stringify(got)?.slice(0, 300)}`); };
  const data = await app.api.network();

  // ---- where the points go
  const a = N.graphOf(data), b = N.graphOf(data);
  for (let i = 0; i < 200; i++) { const heat = 1 - i / 210; N.settle(a, heat); N.settle(b, heat); }
  ok("numbers stay numbers", a.nodes.every((n) => [n.x, n.y, n.z].every(Number.isFinite)));
  ok("the same network looks the same", a.nodes.every((n, i) => n.x === b.nodes[i].x));
  const far = (i, j) => Math.hypot(a.nodes[i].x - a.nodes[j].x, a.nodes[i].y - a.nodes[j].y, a.nodes[i].z - a.nodes[j].z), avg = (l) => l.reduce((x, y) => x + y, 0) / l.length;
  ok("linked points are closer than others", avg(a.links.map((l) => far(l.a, l.b))) < avg(a.nodes.flatMap((_, i) => a.nodes.slice(0, i).map((__, j) => far(i, j)))) * .85);
  ok("odd data", N.graphOf({ nodes: [{ k: "x", n: "?" }], links: [[0, 9, 1], [0, 0, 1]] }).links.length === 0 && N.graphOf({}).nodes.length === 0);

  // ---- the page
  await N.openNetwork();
  ok("it opens", !$("#net").hidden && !!$(".net-canvas") && $(".net-canvas").width > 200, $("#net-body").innerHTML);
  await until(() => { const c = $(".net-canvas"), d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data; for (let i = 3; i < d.length; i += 40) if (d[i]) return true; return false; });
  ok("no word null", !/null|undefined|NaN/.test($("#net").textContent), $("#net").textContent);
  const kinds = document.querySelectorAll(".net-kind");
  ok("a button for each kind that is there", kinds.length === new Set(data.nodes.map((n) => n.k)).size, kinds.length);
  const find = $("#net-find");
  find.value = "garden"; find.dispatchEvent(new Event("input"));
  const rows = [...document.querySelectorAll(".net-row")];
  ok("finding", rows.length > 0 && rows.every((r) => /garden/i.test(r.textContent)) && document.activeElement !== null && $("#net-find") === find, rows.map((r) => r.textContent));
  rows.find((r) => /Plan the garden/.test(r.textContent)).click();
  ok("a point picked: what it is connected to", /Plan the garden/.test($(".net-side h3").textContent) && /AIs \(1\)/.test($(".net-side").textContent) && !/null/.test($(".net-side").textContent), $(".net-side").textContent);
  let opened = null;
  const was = app.openById;
  app.openById = (id) => { opened = id; };
  [...document.querySelectorAll(".net-side .btn")].find((x) => /Open this chat/.test(x.textContent)).click();
  app.openById = was;
  ok("a chat opens from here, and the page closes", /^demo\d+$/.test(opened) && $("#net").hidden && !$(".net-canvas"), opened);
  await N.openNetwork("demo3");
  ok("the open chat is picked", !!$(".net-side h3") && $(".net-side").dataset.pick === "1");
  dispatchEvent(new KeyboardEvent("keydown")); document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
  ok("Esc lets go of the point first", !$("#net").hidden && !$(".net-side h3"));
  $("#net-time").value = "300"; $("#net-time").dispatchEvent(new Event("input"));
  ok("an earlier day", $("#net-date").textContent !== "Now", $("#net-date").textContent);
  document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
  ok("Esc closes", $("#net").hidden);
  const api = app.api.network;
  app.api.network = async () => ({ nodes: [], links: [] });
  await N.openNetwork(); ok("nothing yet", /nothing to show yet/.test($("#net-body").textContent), $("#net-body").textContent);
  app.api.network = async () => { throw new Error("away"); };
  await N.openNetwork(); ok("it can't be loaded", /couldn't be loaded: away/.test($("#net-body").textContent), $("#net-body").textContent);
  app.api.network = api; N.closeNetwork();

  // ---- the look
  const chatWas = app.chat, pref = app.prefs.chat;
  app.openChat({ ...app.chat, id: "clook", title: "Look", created: 1, messages: [{ id: "a", role: "user", content: "Short one" }, { id: "b", role: "assistant", content: "Yes" }, { id: "c", role: "user", content: "word ".repeat(80) }] });
  app.setPref("chat", undefined);
  const msg = $("#thread .msg.user"), bubble = msg.querySelector(".bubble"), css = getComputedStyle(bubble);
  ok("signal line: no bubble, on the left", css.borderTopWidth === "0px" && /start$/.test(getComputedStyle(msg).alignItems) && getComputedStyle(msg, "::before").width === "1.5px", [css.borderTopWidth, getComputedStyle(msg).alignItems, getComputedStyle(msg, "::before").width]);
  const all = document.querySelectorAll("#thread .msg.user .bubble");
  ok("a long message isn't a headline", parseFloat(getComputedStyle(all[1]).fontSize) < parseFloat(css.fontSize));
  app.setPref("chat", "bubbles");
  ok("bubbles as before", getComputedStyle(bubble).borderTopWidth === "1px" && /end$/.test(getComputedStyle(msg).alignItems) && document.documentElement.dataset.chat === "bubbles");
  app.setPref("chat", pref);
  app.openChat(chatWas);
  return fails;
}
