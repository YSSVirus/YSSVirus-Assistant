// The network view: chats and what they have in common, as a network in space (brainmap.py finds the connections).
// Colour says which family a point is in, its shape says which kind: chats, AIs and tools, files and projects, subjects.
// It is drawn only while something moves, so an open page doesn't keep the PC busy while the AI works.

import { $, h, icon } from "./ui.js";

const KINDS = {
  chat: { name: "Chats", one: "Chat", color: "--net-chat", size: 5.5, help: "A bigger point is a longer chat." },
  ai: { name: "AIs", one: "AI model", color: "--net-who", size: 9, help: "The models that answered." },
  tool: { name: "Tools", one: "Tool", color: "--net-who", size: 5, help: "What the AI used in a chat." },
  project: { name: "Projects", one: "Project folder", color: "--net-what", size: 7, help: "Folders the files are in." },
  file: { name: "Files", one: "File", color: "--net-what", size: 3.4, help: "Files that were read, changed or attached." },
  topic: { name: "Subjects", one: "Subject", color: "--net-topic", size: 3.6, help: "Words that come up in more than one chat." },
};
const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
let app, V = null;

// ---------------------------------------------------------------- where everything goes

/** The same network always gets the same shape. */
function seeded(seed) { let s = seed; return () => { s = (s * 1664525 + 1013904223) >>> 0; return s / 4294967296; }; }

/** Points with x, y, z and what they are linked to. Pure: used by the tests as well. */
export function graphOf(data) {
  const rnd = seeded(7), nodes = (data.nodes || []).map((n, i) => {
    const u = rnd() * 2 - 1, a = rnd() * Math.PI * 2, r = 160 * Math.cbrt(rnd()) + 40, s = Math.sqrt(1 - u * u);
    return { ...n, i, x: r * s * Math.cos(a), y: r * s * Math.sin(a), z: r * u, vx: 0, vy: 0, vz: 0, near: [],
      r: (KINDS[n.k]?.size || 4) * (1 + Math.min(1.3, Math.log2(1 + (n.w || 0)) / 9)) };
  });
  const links = (data.links || []).filter(([a, b]) => nodes[a] && nodes[b] && a !== b).map(([a, b, w]) => {
    nodes[a].near.push([b, w]);
    nodes[b].near.push([a, w]);
    return { a, b, w };
  });
  return { nodes, links };
}

/** One step of the points pushing each other away and the links pulling them together. */
export function settle(g, heat) {
  const { nodes, links } = g, n = nodes.length;
  for (let i = 0; i < n; i++) {
    const p = nodes[i];
    for (let j = i + 1; j < n; j++) {
      const q = nodes[j], dx = p.x - q.x, dy = p.y - q.y, dz = p.z - q.z, d2 = dx * dx + dy * dy + dz * dz + 30;
      if (d2 > 160000) continue;
      const f = 900 * heat / (d2 * Math.sqrt(d2)) * 8;
      p.vx += dx * f; p.vy += dy * f; p.vz += dz * f;
      q.vx -= dx * f; q.vy -= dy * f; q.vz -= dz * f;
    }
  }
  for (const l of links) {
    const p = nodes[l.a], q = nodes[l.b], dx = q.x - p.x, dy = q.y - p.y, dz = q.z - p.z, d = Math.sqrt(dx * dx + dy * dy + dz * dz) || 1;
    const rest = p.k === "file" || q.k === "file" ? 38 : 74;
    const f = (d - rest) / d * heat * .16 / Math.sqrt(Math.min(p.near.length, q.near.length) || 1);
    const pw = q.near.length / (p.near.length + q.near.length), qw = 1 - pw; // a busy point hardly moves for a quiet one
    p.vx += dx * f * pw; p.vy += dy * f * pw; p.vz += dz * f * pw;
    q.vx -= dx * f * qw; q.vy -= dy * f * qw; q.vz -= dz * f * qw;
  }
  for (const p of nodes) {
    const pull = .012 * heat;
    p.vx = (p.vx - p.x * pull) * .6; p.vy = (p.vy - p.y * pull) * .6; p.vz = (p.vz - p.z * pull) * .6;
    p.x += p.vx; p.y += p.vy; p.z += p.vz;
  }
}

// ---------------------------------------------------------------- the page

export function initNetwork(a) {
  app = a;
  $("#net-close").onclick = closeNetwork;
  document.addEventListener("keydown", (e) => {
    if ($("#net").hidden || document.querySelector("dialog[open]")) return;
    if (e.key === "Escape") { if (V?.pick != null) choose(null); else closeNetwork(); }
  });
  addEventListener("resize", () => { if (V) { fit(); wake(); } });
}

export function closeNetwork() {
  $("#net").hidden = true;
  if (V) cancelAnimationFrame(V.frame);
  V = null;
  $("#net-body").replaceChildren();
}

export async function openNetwork(focus) {
  $("#net").hidden = false;
  const body = $("#net-body");
  body.replaceChildren(h("p.hint.lab-loading", {}, "Looking at how your chats connect…"));
  let data;
  try { data = await app.api.network(); } catch (e) {
    return body.replaceChildren(h("p.lab-empty", {}, `The network couldn't be loaded: ${e.message || e}`));
  }
  if ($("#net").hidden) return;
  if (!data.nodes.some((n) => n.k === "chat")) {
    return body.replaceChildren(h("div.lab-empty", {}, h("p", {}, "There is nothing to show yet."), h("p.hint", {}, "Every chat becomes a point here, joined to the AIs, tools, files and subjects it shares with others.")));
  }
  const canvas = h("canvas.net-canvas", { tabIndex: 0, role: "img", "aria-label": "Your chats as a network. The list beside it has the same information." });
  V = { g: graphOf(data), canvas, ctx: canvas.getContext("2d"), off: new Set(), find: "", pick: null, over: null, until: Infinity,
    rx: -.25, ry: .4, zoom: 1, px: 0, py: 0, heat: 1, spin: !calm(), flat: 0, wantFlat: false, frame: 0, sparks: [], last: 0, moved: performance.now(), first: true };
  const times = V.g.nodes.map((n) => n.at).filter(Boolean);
  V.from = Math.min(...times); V.to = Math.max(...times);
  body.replaceChildren(h("div.net-wrap", {}, h("div.net-stage", {}, canvas, h("div.net-tip", { id: "net-tip", hidden: true }), tools()), h("aside.net-side", { id: "net-side", "aria-label": "About this point" })));
  if (calm()) { for (let i = 0; i < 160; i++) settle(V.g, 1 - i / 170); V.heat = 0; }
  gestures(canvas);
  side();
  fit();
  colours();
  if (focus) { const n = V.g.nodes.find((x) => x.chat === focus); if (n) choose(n.i); }
  wake();
}

function tools() {
  const count = (k) => V.g.nodes.filter((n) => n.k === k).length;
  const kinds = Object.entries(KINDS).filter(([k]) => count(k)).map(([k, d]) => h("button.net-kind", { type: "button", "aria-pressed": "true", title: `${d.help} Click to hide or show.`, onclick: (e) => {
    const off = V.off.has(k);
    V.off[off ? "delete" : "add"](k);
    e.currentTarget.setAttribute("aria-pressed", String(off));
    if (V.pick != null && V.off.has(V.g.nodes[V.pick].k)) V.pick = null;
    side(); wake();
  } }, h("canvas.net-key", { width: 32, height: 32, dataset: { k } }), d.name, h("span", {}, String(count(k)))));
  const play = h("button.btn.small", { type: "button", id: "net-play", title: "See how it grew, from your first chat until now", onclick: replay }, "Replay how it grew");
  const slider = h("input", { type: "range", id: "net-time", min: 0, max: 1000, value: 1000, "aria-label": "Show it as it was at an earlier time", oninput: (e) => { V.playing = false; until(+e.target.value / 1000); } });
  return [h("div.net-kinds", {}, kinds),
    h("div.net-bar", {}, play, slider, h("span.net-date", { id: "net-date" }, "Now"),
      h("button.btn.small", { type: "button", "aria-pressed": "false", title: "Lay it flat, easier to read", onclick: (e) => { V.wantFlat = !V.wantFlat; e.currentTarget.setAttribute("aria-pressed", String(V.wantFlat)); V.spin = false; if (V.wantFlat) V.rx = V.ry = 0; wake(); } }, "Flat"),
      h("button.btn.small", { type: "button", title: "Back to the start", onclick: () => { Object.assign(V, { zoom: 1, px: 0, py: 0, rx: V.wantFlat ? 0 : -.25, ry: V.wantFlat ? 0 : .4 }); choose(null); } }, "Reset"))];
}

function until(share) {
  V.until = share >= 1 ? Infinity : V.from + (V.to - V.from) * share;
  $("#net-date").textContent = share >= 1 ? "Now" : new Date(V.until).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });
  $("#net-time").value = String(Math.round(share * 1000));
  wake();
}

function replay() {
  if (V.playing) { V.playing = false; until(1); $("#net-play").textContent = "Replay how it grew"; return; }
  // by order, not by date: weeks without a chat would be a pause with nothing to see
  V.order = V.g.nodes.map((n) => n.at).filter(Boolean).sort((a, b) => a - b);
  V.playing = performance.now();
  $("#net-play").textContent = "Stop";
  choose(null);
}

// ---------------------------------------------------------------- drawing

function colours() {
  const css = getComputedStyle(document.documentElement), get = (n) => css.getPropertyValue(n).trim();
  V.col = Object.fromEntries(Object.entries(KINDS).map(([k, d]) => [k, get(d.color)]));
  V.ink = get("--ink"); V.muted = get("--muted"); V.bg = get("--bg"); V.line = get("--faint");
  V.theme = document.documentElement.dataset.theme;
  for (const c of document.querySelectorAll(".net-key")) {
    const x = c.getContext("2d");
    x.clearRect(0, 0, 32, 32);
    shape(x, c.dataset.k, 16, 16, 10, V.col[c.dataset.k]);
  }
}

function fit() {
  const box = V.canvas.parentElement.getBoundingClientRect(), dpr = Math.min(2, devicePixelRatio || 1);
  V.w = box.width; V.h = box.height;
  V.canvas.width = Math.round(V.w * dpr); V.canvas.height = Math.round(V.h * dpr);
  V.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
}

function shape(x, k, cx, cy, r, color) {
  x.beginPath();
  if (k === "chat") { for (let i = 0; i < 6; i++) { const a = Math.PI / 3 * i + Math.PI / 6; x.lineTo(cx + r * Math.cos(a), cy + r * Math.sin(a)); } x.closePath(); }
  else if (k === "tool") x.rect(cx - r * .8, cy - r * .8, r * 1.6, r * 1.6);
  else if (k === "project") { x.moveTo(cx, cy - r * 1.15); x.lineTo(cx + r * 1.15, cy); x.lineTo(cx, cy + r * 1.15); x.lineTo(cx - r * 1.15, cy); x.closePath(); }
  else x.arc(cx, cy, k === "ai" ? r * .85 : r * .9, 0, 7);
  if (k === "ai" || k === "topic") { x.lineWidth = k === "ai" ? Math.max(2, r * .34) : Math.max(1.2, r * .3); x.strokeStyle = color; x.stroke(); } else { x.fillStyle = color; x.fill(); }
}

const shown = (n) => !V.off.has(n.k) && n.at <= V.until;
const hit = (n) => !V.find || n.n.toLowerCase().includes(V.find) || (n.path || "").toLowerCase().includes(V.find);

function place() {
  const { nodes } = V.g, cy = Math.cos(V.ry), sy = Math.sin(V.ry), cx = Math.cos(V.rx), sx = Math.sin(V.rx);
  if (V.first || V.heat > 0) { // the whole network in view, whatever its size
    const rs = nodes.map((n) => Math.hypot(n.x, n.y, n.z)).sort((a, b) => a - b), want = Math.max(60, rs[Math.floor(rs.length * .96)] || 60);
    V.size = V.size ? V.size + (want - V.size) * .12 : want;
  }
  const top = 60, low = 64, scale = Math.min(V.w, V.h - top - low) / (2.2 * V.size) * V.zoom, far = V.size * 3.2; // clear of the buttons above and below
  for (const n of nodes) {
    const z0 = n.z * (1 - V.flat), x1 = n.x * cy + z0 * sy, z1 = z0 * cy - n.x * sy, y1 = n.y * cx - z1 * sx, z2 = z1 * cx + n.y * sx;
    const p = far / (far + z2);
    n.sx = V.w / 2 + V.px + x1 * scale * p; n.sy = (V.h + top - low) / 2 + V.py + y1 * scale * p;
    n.near1 = Math.max(0, Math.min(1, .5 - z2 / (2 * V.size))); // 1 = in front
    n.sr = Math.max(1.6, n.r * p * Math.min(1.6, Math.max(.55, Math.sqrt(scale))));
  }
}

function draw() {
  const { ctx: x, g } = V, focus = V.pick ?? V.over, sel = focus != null ? new Set([focus, ...g.nodes[focus].near.map(([i]) => i)]) : null;
  if (V.theme !== document.documentElement.dataset.theme) colours();
  place();
  x.clearRect(0, 0, V.w, V.h);
  const bands = [[], [], [], []], lit = [];
  for (const l of g.links) {
    const a = g.nodes[l.a], b = g.nodes[l.b];
    if (!shown(a) || !shown(b)) continue;
    if (sel && (l.a === focus || l.b === focus)) lit.push(l);
    else bands[Math.min(3, Math.floor((a.near1 + b.near1) * 2))].push(l);
  }
  const wire = (l) => { const a = g.nodes[l.a], b = g.nodes[l.b], mx = (a.sx + b.sx) / 2, my = (a.sy + b.sy) / 2; x.moveTo(a.sx, a.sy); x.quadraticCurveTo(mx + (b.sy - a.sy) * .1, my - (b.sx - a.sx) * .1, b.sx, b.sy); };
  x.strokeStyle = V.line;
  bands.forEach((ls, i) => { x.globalAlpha = (sel || V.find ? .06 : .16 + i * .13); x.lineWidth = .6 + i * .15; x.beginPath(); ls.forEach(wire); x.stroke(); });
  if (lit.length) { x.globalAlpha = .75; x.lineWidth = 1.3; x.strokeStyle = V.col[g.nodes[focus].k]; x.beginPath(); lit.forEach(wire); x.stroke(); }
  // signals on their way along a link
  for (const s of V.sparks) {
    const l = s.l, a = g.nodes[s.back ? l.b : l.a], b = g.nodes[s.back ? l.a : l.b], t = s.t, u = 1 - t, f = s.back ? -1 : 1;
    const mx = (a.sx + b.sx) / 2 + (b.sy - a.sy) * .1 * f, my = (a.sy + b.sy) / 2 - (b.sx - a.sx) * .1 * f;
    x.globalAlpha = Math.sin(t * Math.PI) * .9; x.fillStyle = V.col.chat;
    x.beginPath(); x.arc(u * u * a.sx + 2 * u * t * mx + t * t * b.sx, u * u * a.sy + 2 * u * t * my + t * t * b.sy, 1.9, 0, 7); x.fill();
  }
  const order = g.nodes.filter(shown).sort((a, b) => a.near1 - b.near1), busy = working();
  for (const n of order) {
    const on = sel ? sel.has(n.i) : hit(n);
    x.globalAlpha = on ? .45 + .55 * n.near1 : .1;
    if (on && (n.i === focus || n.chat === busy)) { // a halo, not a blur: blurs are slow without a graphics card
      x.globalAlpha = .18; x.fillStyle = V.col[n.k]; x.beginPath(); x.arc(n.sx, n.sy, n.sr * (n.chat === busy ? 2.4 + Math.sin(performance.now() / 260) * .6 : 2.3), 0, 7); x.fill(); x.globalAlpha = 1;
    }
    shape(x, n.k, n.sx, n.sy, n.sr, V.col[n.k]);
  }
  labels(order, sel);
  x.globalAlpha = 1;
}

/** Names: of what is picked, else of the best connected points, and never two on top of each other. */
function labels(order, sel) {
  const x = V.ctx, taken = [];
  const rank = (n) => (n.i === (V.pick ?? V.over) ? 1e6 : 0) + n.near.length * (.5 + n.near1) * (n.k === "ai" || n.k === "project" ? 2 : 1);
  const want = order.filter((n) => (sel ? sel.has(n.i) : hit(n))).sort((a, b) => rank(b) - rank(a)).slice(0, sel || V.find ? 40 : Math.min(60, Math.round((V.w < 600 ? 9 : 20) * V.zoom)));
  x.textBaseline = "middle"; x.lineJoin = "round";
  for (const n of want) {
    const big = n.i === (V.pick ?? V.over), text = n.n.length > 34 ? `${n.n.slice(0, 32)}…` : n.n;
    x.font = `${big ? 600 : 500} ${big ? 14 : 12}px Inter, system-ui, sans-serif`;
    const w = x.measureText(text).width, left = Math.max(6, n.sx + n.sr + 6 + w > V.w - 8 ? n.sx - n.sr - 6 - w : n.sx + n.sr + 6), box = [left - 3, n.sy - 9, left + w + 3, n.sy + 9];
    if (!big && taken.some((t) => box[0] < t[2] && box[2] > t[0] && box[1] < t[3] && box[3] > t[1])) continue;
    taken.push(box);
    x.globalAlpha = big ? 1 : .55 + .45 * n.near1;
    x.strokeStyle = V.bg; x.lineWidth = 4; x.strokeText(text, left, n.sy);
    x.fillStyle = big || sel ? V.ink : V.muted; x.fillText(text, left, n.sy);
  }
}

/** The chat an answer is being written in right now. */
const working = () => (app.isBusy?.() ? app.chat?.id : null);

function wake() { if (V) { V.moved = performance.now(); if (!V.frame) V.frame = requestAnimationFrame(step); } }

function step(now) {
  if (!V) return;
  V.frame = 0;
  if (now - V.last < 30) { V.frame = requestAnimationFrame(step); return; } // about 30 pictures a second is enough
  V.last = now;
  if (V.heat > 0) { settle(V.g, V.heat); settle(V.g, V.heat); V.heat = V.heat < .02 ? 0 : V.heat * .982; }
  V.first = false;
  V.flat += ((V.wantFlat ? 1 : 0) - V.flat) * (calm() ? 1 : .14);
  if (V.spin && !V.drag) V.ry += .0022;
  if (V.playing) {
    const t = (now - V.playing) / 14000;
    if (t >= 1) { V.playing = false; $("#net-play").textContent = "Replay how it grew"; until(1); }
    else { V.until = V.order[Math.floor(t * V.order.length)]; $("#net-time").value = String(Math.round((V.until - V.from) / Math.max(1, V.to - V.from) * 1000)); $("#net-date").textContent = new Date(V.until).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" }); }
  }
  if (!calm() && V.g.links.length) {
    const from = V.pick ?? V.over;
    const pool = from != null ? V.g.links.filter((l) => l.a === from || l.b === from) : V.g.links;
    if (pool.length && V.sparks.length < (from != null ? 14 : 22) && Math.random() < .5) {
      const l = pool[Math.floor(Math.random() * pool.length)];
      if (shown(V.g.nodes[l.a]) && shown(V.g.nodes[l.b])) V.sparks.push({ l, t: 0, back: from != null ? l.b === from : Math.random() < .5 });
    }
    V.sparks = V.sparks.filter((s) => (s.t += .022) < 1);
  }
  draw();
  // it comes to rest after a while without anyone touching it, or the PC would keep drawing for nobody
  const moving = V.heat > 0 || V.playing || V.drag || Math.abs((V.wantFlat ? 1 : 0) - V.flat) > .01 || (!calm() && now - V.moved < 45000 && !document.hidden);
  if (moving) V.frame = requestAnimationFrame(step);
}

// ---------------------------------------------------------------- mouse, fingers, keys

function at(e) {
  const box = V.canvas.getBoundingClientRect(), x = e.clientX - box.left, y = e.clientY - box.top;
  let best = null, near = e.pointerType === "touch" ? 26 : 14;
  for (const n of V.g.nodes) {
    if (!shown(n)) continue;
    const d = Math.hypot(n.sx - x, n.sy - y) - n.sr * .6;
    if (d < near) { near = d; best = n.i; }
  }
  return best;
}

function gestures(c) {
  const down = new Map();
  let start = null, gap = 0;
  c.onpointerdown = (e) => { c.setPointerCapture(e.pointerId); down.set(e.pointerId, e); start = { x: e.clientX, y: e.clientY, far: false }; V.drag = true; gap = 0; wake(); };
  c.onpointermove = (e) => {
    const was = down.get(e.pointerId);
    if (!was) {
      const i = at(e), tip = $("#net-tip"), n = V.g.nodes[i];
      if (i !== V.over) { V.over = i; c.style.cursor = i == null ? "" : "pointer"; }
      tip.hidden = !n;
      if (n) { tip.replaceChildren(h("b", {}, n.n), h("span", {}, `${KINDS[n.k].one} · ${n.near.length} ${n.near.length === 1 ? "link" : "links"}`)); tip.style.left = `${Math.min(n.sx + 14, V.w - 230)}px`; tip.style.top = `${Math.min(n.sy + 14, V.h - 60)}px`; }
      return wake();
    }
    const dx = e.clientX - was.clientX, dy = e.clientY - was.clientY;
    down.set(e.pointerId, e);
    if (start && Math.hypot(e.clientX - start.x, e.clientY - start.y) > 5) { start.far = true; V.spin = false; $("#net-tip").hidden = true; }
    if (down.size === 2) {
      const [p, q] = [...down.values()], d = Math.hypot(p.clientX - q.clientX, p.clientY - q.clientY);
      if (gap) zoom(d / gap);
      gap = d; V.px += dx / 2; V.py += dy / 2; start.far = true;
    } else if (V.wantFlat || e.shiftKey || (e.buttons & 6)) { V.px += dx; V.py += dy; }
    else if (start?.far) { V.ry += dx * .006; V.rx = Math.max(-1.5, Math.min(1.5, V.rx - dy * .006)); }
    wake();
  };
  const up = (e) => { if (down.delete(e.pointerId) && !down.size) { V.drag = false; if (start && !start.far && e.type === "pointerup") choose(at(e)); start = null; } gap = 0; wake(); };
  c.onpointerup = up; c.onpointercancel = up;
  c.onpointerleave = () => { if (V && !down.size) { V.over = null; $("#net-tip").hidden = true; wake(); } };
  c.oncontextmenu = (e) => e.preventDefault();
  c.addEventListener("wheel", (e) => { e.preventDefault(); V.spin = false; zoom(Math.exp(-e.deltaY * .0014)); }, { passive: false });
  c.onkeydown = (e) => {
    const turn = { ArrowLeft: [0, -.12], ArrowRight: [0, .12], ArrowUp: [-.12, 0], ArrowDown: [.12, 0] }[e.key];
    if (turn) { V.rx += turn[0]; V.ry += turn[1]; } else if (e.key === "+" || e.key === "=") zoom(1.2); else if (e.key === "-") zoom(1 / 1.2); else return;
    e.preventDefault(); V.spin = false; wake();
  };
}

function zoom(by) { V.zoom = Math.max(.4, Math.min(8, V.zoom * by)); wake(); }

// ---------------------------------------------------------------- beside it: the same, to read

function choose(i) { if (!V) return; V.pick = i; V.over = null; if (i != null) V.spin = false; $("#net-tip").hidden = true; side(); wake(); }

const row = (n, more) => h("button.net-row", { type: "button", onclick: () => choose(n.i) }, h("span.net-name", {}, n.n), more ? h("span.hint", {}, more) : null);

function side() {
  const { nodes } = V.g, box = $("#net-side");
  if (!box) return;
  const n = nodes[V.pick];
  box.dataset.pick = n ? "1" : "";
  if (n) {
    const by = Object.keys(KINDS).map((k) => [k, n.near.filter(([i]) => nodes[i].k === k).sort((a, b) => b[1] - a[1])]).filter(([, l]) => l.length);
    return box.replaceChildren(...[
      h("button.net-back", { type: "button", onclick: () => choose(null) }, icon("i-left"), "Everything"),
      h("p.net-kindname", {}, KINDS[n.k].one), h("h3", {}, n.n),
      n.path && n.path !== n.n ? h("p.hint.net-path", {}, n.path) : null,
      n.k === "chat" ? h("p.hint", {}, `${n.w} ${n.w === 1 ? "message" : "messages"} from you · ${new Date(n.updated || n.at).toLocaleDateString([], { day: "numeric", month: "long", year: "numeric" })}`) : null,
      n.k === "chat" ? h("button.btn.small.primary", { type: "button", onclick: () => { closeNetwork(); app.openById(n.chat); } }, "Open this chat") : null,
      ...by.map(([k, l]) => h("section", {}, h("h4", {}, `${KINDS[k].name} (${l.length})`), l.slice(0, 40).map(([i, w]) => row(nodes[i], k === "tool" || n.k === "tool" ? `${w}×` : ""))))].filter(Boolean));
  }
  const list = nodes.filter((x) => !V.off.has(x.k) && (V.find ? hit(x) : true)).sort((a, b) => b.near.length - a.near.length);
  const input = h("input", { type: "search", id: "net-find", placeholder: "Find a chat, file, tool or subject", "aria-label": "Find in the network", value: V.find, autocomplete: "off", spellcheck: false,
    oninput: (e) => { V.find = e.target.value.trim().toLowerCase(); rows(); wake(); } });
  const out = h("div", {});
  const rows = () => {
    const l = V.find ? nodes.filter((x) => !V.off.has(x.k) && hit(x)).sort((a, b) => b.near.length - a.near.length) : list;
    out.replaceChildren(h("h4", {}, V.find ? `${l.length} found` : "Best connected"), ...l.slice(0, V.find ? 80 : 14).map((x) => row(x, `${KINDS[x.k].one} · ${x.near.length}`)));
  };
  rows();
  box.replaceChildren(input, out, h("p.hint.net-how", {}, "Drag to turn it, scroll or pinch to zoom, Shift and drag to move it. Click a point to see what it is connected to."));
}
