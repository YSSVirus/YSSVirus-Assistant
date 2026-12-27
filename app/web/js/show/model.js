// Drawing a 3D model with WebGL: a view to turn, zoom and move (modelView), and a small still picture (modelThumb).
// Nothing is drawn unless something changed, so an open model costs nothing.

import { h } from "../ui.js";
import { mul, parseMesh } from "./mesh.js";

const VS = `attribute vec3 p,n,c;uniform mat4 m;uniform vec3 base;varying vec3 vn,vc;
void main(){gl_Position=m*vec4(p,1.);vn=n;vc=c.x<0.?base:c;}`;
const FS = `precision mediump float;varying vec3 vn,vc;uniform vec3 eye;uniform float flat_;
void main(){if(flat_>.5){gl_FragColor=vec4(vc,1.);return;}vec3 n=normalize(vn);if(dot(n,eye)<0.)n=-n;
float a=max(dot(n,normalize(eye+vec3(.25,-.35,.55))),0.),b=max(dot(n,vec3(0.,0.,1.)),0.);gl_FragColor=vec4(vc*(.34+.56*a+.16*b),1.);}`;
export const START = { yaw: -0.65, pitch: 0.5, zoom: 1, x: 0, y: 0 };

const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const norm = (a) => { const l = Math.hypot(...a) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };

/** Standing up (z), in the middle, and one unit big, so every model is drawn the same way. Pure. */
export function place(mesh) {
  const { pos, min, max, up } = mesh, mid = min.map((v, k) => (v + max[k]) / 2), r = Math.hypot(...mesh.size) / 2 || 1, out = new Float32Array(pos.length), nor = new Float32Array(pos.length);
  for (let i = 0; i < pos.length; i += 3) {
    const x = (pos[i] - mid[0]) / r, y = (pos[i + 1] - mid[1]) / r, z = (pos[i + 2] - mid[2]) / r;
    out[i] = x; out[i + 1] = up === "y" ? -z : y; out[i + 2] = up === "y" ? y : z;
  }
  for (let i = 0; i < out.length; i += 9) {
    const n = norm(cross(sub(out.subarray(i + 3, i + 6), out.subarray(i, i + 3)), sub(out.subarray(i + 6, i + 9), out.subarray(i, i + 3))));
    for (let k = 0; k < 9; k++) nor[i + k] = n[k % 3];
  }
  return { pos: out, nor };
}

/** The lines where the surface bends sharply or ends: what makes a plain grey part readable. Pure. */
export function edges(pos, nor) {
  if (pos.length / 9 > 150_000) return new Float32Array(0);
  const seen = new Map(), out = [], id = (i) => `${Math.round(pos[i] * 1e4)},${Math.round(pos[i + 1] * 1e4)},${Math.round(pos[i + 2] * 1e4)}`;
  for (let t = 0; t < pos.length; t += 9) {
    const ids = [id(t), id(t + 3), id(t + 6)];
    for (let e = 0; e < 3; e++) {
      const a = ids[e], b = ids[(e + 1) % 3];
      if (a === b) continue;
      const k = a < b ? `${a}|${b}` : `${b}|${a}`, other = seen.get(k);
      if (other === undefined) seen.set(k, [t, e]);
      else if (other) {
        if (nor[t] * nor[other[0]] + nor[t + 1] * nor[other[0] + 1] + nor[t + 2] * nor[other[0] + 2] > 0.88) seen.set(k, null); // flat enough: no line
        else { line(t, e); seen.set(k, null); }
      }
    }
  }
  function line(t, e) { for (const i of [t + e * 3, t + ((e + 1) % 3) * 3]) out.push(pos[i], pos[i + 1], pos[i + 2]); }
  for (const v of seen.values()) if (v) line(...v);
  return new Float32Array(out);
}

class Painter {
  constructor(canvas) {
    this.canvas = canvas;
    const gl = this.gl = canvas.getContext("webgl", { antialias: true, alpha: true, premultipliedAlpha: false });
    if (!gl) throw new Error("This device can't draw 3D here.");
    const prog = gl.createProgram();
    for (const [type, src] of [[gl.VERTEX_SHADER, VS], [gl.FRAGMENT_SHADER, FS]]) { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); gl.attachShader(prog, s); }
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS) && !gl.isContextLost()) throw new Error("This device can't draw 3D here.");
    gl.useProgram(prog);
    this.at = Object.fromEntries(["p", "n", "c"].map((k) => [k, gl.getAttribLocation(prog, k)]));
    this.un = Object.fromEntries(["m", "base", "eye", "flat_"].map((k) => [k, gl.getUniformLocation(prog, k)]));
    gl.enable(gl.DEPTH_TEST);
    gl.enable(gl.POLYGON_OFFSET_FILL);
    gl.polygonOffset(1, 1);
    this.bufs = [];
  }

  load(mesh) {
    const gl = this.gl, { pos, nor } = mesh.placed ||= place(mesh), lines = mesh.lines ||= edges(pos, nor);
    this.bufs.forEach((b) => gl.deleteBuffer(b));
    this.bufs = [pos, nor, mesh.col, lines].map((data) => { if (!data) return null; const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW); return b; });
    this.count = pos.length / 3;
    this.lines = lines.length / 3;
  }

  attr(k, buf, fixed) {
    const gl = this.gl, i = this.at[k];
    if (i < 0) return;
    if (!buf) { gl.disableVertexAttribArray(i); gl.vertexAttrib3f(i, ...fixed); return; }
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.enableVertexAttribArray(i);
    gl.vertexAttribPointer(i, 3, gl.FLOAT, false, 0, 0);
  }

  draw(view, light) {
    const gl = this.gl, { width: w, height: ht } = this.canvas, cy = Math.cos(view.yaw), sy = Math.sin(view.yaw), cp = Math.cos(view.pitch), sp = Math.sin(view.pitch);
    const eye = [cp * sy, -cp * cy, sp], right = [cy, sy, 0], up = cross(eye, right), far = 3.6 / view.zoom, f = 3.4, asp = w / ht, fit = Math.min(1, asp);
    // the model turned towards us, moved, then seen from `far` away
    const turn = [right[0], up[0], eye[0], 0, right[1], up[1], eye[1], 0, right[2], up[2], eye[2], 0, view.x, view.y, -far, 1];
    const near = Math.max(0.01, far - 1.8), end = far + 1.8, lens = [f * fit / asp, 0, 0, 0, 0, f * fit, 0, 0, 0, 0, (end + near) / (near - end), -1, 0, 0, 2 * end * near / (near - end), 0];
    gl.viewport(0, 0, w, ht);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.uniformMatrix4fv(this.un.m, false, mul(lens, turn));
    gl.uniform3f(this.un.eye, ...eye);
    gl.uniform3f(this.un.base, ...(light ? [0.6, 0.68, 0.75] : [0.68, 0.75, 0.81]));
    gl.uniform1f(this.un.flat_, 0);
    this.attr("p", this.bufs[0]); this.attr("n", this.bufs[1]); this.attr("c", this.bufs[2], [-1, -1, -1]);
    gl.drawArrays(gl.TRIANGLES, 0, this.count);
    if (!this.lines) return;
    gl.uniform1f(this.un.flat_, 1);
    this.attr("p", this.bufs[3]); this.attr("n", null, [0, 0, 1]); this.attr("c", null, light ? [0.16, 0.2, 0.25] : [0.07, 0.09, 0.11]);
    gl.drawArrays(gl.LINES, 0, this.lines);
  }
}

const isLight = () => document.documentElement.dataset.theme === "light";
const meshes = new Map(); // address -> the triangles (a promise); the newest few

export function loadMesh(url, name) {
  if (!meshes.has(url)) {
    const get = async (u) => { const r = await fetch(u); if (!r.ok) throw new Error("The file can't be loaded."); return r.arrayBuffer(); };
    meshes.set(url, get(url).then((b) => parseMesh(name, b, (other) => get(new URL(other, new URL(url, location.href)).href))));
    meshes.get(url).catch(() => meshes.delete(url));
    if (meshes.size > 12) meshes.delete(meshes.keys().next().value);
  }
  return meshes.get(url);
}

const nice = (v) => (v >= 100 ? v.toFixed(0) : v >= 1 ? String(+v.toFixed(1)) : String(+v.toPrecision(2)));
export const sizeWords = (m) => `${m.size.map(nice).join(" × ")} · ${m.tris.toLocaleString("en-US")} triangle${m.tris === 1 ? "" : "s"}`;

/** A model to look at from all sides. Drag, wheel, two fingers, or the arrow keys and + and -. */
export function modelView(url, name, label = name) {
  const canvas = h("canvas.show-canvas", { tabindex: 0, role: "img", "aria-label": `3D model ${label}. Arrow keys turn it, plus and minus zoom.` });
  const note = h("span.hint", {}, "Loading…");
  const view = { ...START }, box = h("div.show-model", {}, canvas);
  let paint = null, asked = 0;
  const draw = () => {
    if (asked) return;
    asked = requestAnimationFrame(() => {
      asked = 0;
      if (!paint || !canvas.clientWidth) return;
      const dpr = Math.min(2, devicePixelRatio || 1), w = Math.round(canvas.clientWidth * dpr), ht = Math.round(canvas.clientHeight * dpr);
      if (canvas.width !== w || canvas.height !== ht) { canvas.width = w; canvas.height = ht; }
      paint.draw(view, isLight());
    });
  };
  const zoom = (k) => { view.zoom = Math.min(20, Math.max(0.3, view.zoom * k)); draw(); };
  const turn = (dx, dy) => { view.yaw -= dx; view.pitch = Math.max(-1.55, Math.min(1.55, view.pitch + dy)); draw(); };
  const shift = (dx, dy) => { const k = 2.1 / view.zoom / canvas.clientHeight; view.x += dx * k; view.y -= dy * k; draw(); };
  const fingers = new Map();
  canvas.onpointerdown = (e) => { canvas.setPointerCapture(e.pointerId); fingers.set(e.pointerId, [e.clientX, e.clientY]); };
  canvas.onpointerup = canvas.onpointercancel = (e) => fingers.delete(e.pointerId);
  canvas.onpointermove = (e) => {
    const was = fingers.get(e.pointerId);
    if (!was) return;
    const dx = e.clientX - was[0], dy = e.clientY - was[1];
    if (fingers.size === 1) { if (e.buttons === 2 || e.shiftKey) shift(dx, dy); else turn(dx * 0.01, dy * 0.01); }
    else {
      const other = [...fingers].find(([k]) => k !== e.pointerId)[1], far = (p) => Math.hypot(p[0] - other[0], p[1] - other[1]) || 1;
      shift(dx / 2, dy / 2);
      zoom(far([e.clientX, e.clientY]) / far(was));
    }
    fingers.set(e.pointerId, [e.clientX, e.clientY]);
  };
  canvas.oncontextmenu = (e) => e.preventDefault();
  // the wheel scrolls the page until the model was clicked, or it would be a trap on the way down
  canvas.addEventListener("wheel", (e) => { if (document.activeElement !== canvas) return; e.preventDefault(); zoom(Math.exp(-e.deltaY * 0.0015)); }, { passive: false });
  canvas.onkeydown = (e) => {
    const go = { ArrowLeft: () => turn(-0.15, 0), ArrowRight: () => turn(0.15, 0), ArrowUp: () => turn(0, -0.15), ArrowDown: () => turn(0, 0.15), "+": () => zoom(1.2), "=": () => zoom(1.2), "-": () => zoom(1 / 1.2) }[e.key];
    if (go) { e.preventDefault(); go(); }
  };
  const look = (label, to) => h("button.btn.small", { type: "button", onclick: () => { Object.assign(view, START, to); draw(); } }, label);
  const bar = h("div.show-bar", {}, note, h("div.row", {}, look("Start view", {}), look("Top", { yaw: 0, pitch: 1.55 }), look("Front", { yaw: 0, pitch: 0 }), look("Side", { yaw: Math.PI / 2, pitch: 0 }),
    h("button.btn.small", { type: "button", title: "For a model that lies on its side", onclick: () => { if (!mesh || !paint) return; mesh = { ...mesh, up: mesh.up === "y" ? "z" : "y" }; paint.load(mesh); draw(); } }, "Tip over"),
    h("button.btn.small", { type: "button", "aria-label": "Zoom in", onclick: () => zoom(1.25) }, "+"), h("button.btn.small", { type: "button", "aria-label": "Zoom out", onclick: () => zoom(0.8) }, "−")));
  const el = h("div", {}, box, bar);
  let mesh = null;
  const start = () => { paint = new Painter(canvas); paint.load(mesh); draw(); };
  canvas.addEventListener("webglcontextlost", (e) => { e.preventDefault(); paint = null; });
  canvas.addEventListener("webglcontextrestored", () => { try { start(); } catch { /* drawn again when opened again */ } });
  new ResizeObserver(draw).observe(canvas);
  const theme = new MutationObserver(() => { if (canvas.isConnected) draw(); });
  theme.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  loadMesh(url, name).then((m) => { mesh = m; start(); note.textContent = sizeWords(m); note.title = "x × y × z as the file has them, usually millimetres"; })
    .catch((e) => { box.replaceChildren(h("p.show-none", { role: "alert" }, e.message || String(e))); note.textContent = ""; });
  el.end = () => { theme.disconnect(); paint?.gl.getExtension("WEBGL_lose_context")?.loseContext(); paint = null; }; // a browser keeps only 16 of these
  return el;
}

let small = null;
/** A still picture of a model as an address for an <img>. All thumbnails share one drawing surface. */
export async function modelThumb(url, name) {
  const mesh = await loadMesh(url, name);
  if (!small || small.gl.isContextLost()) { const c = document.createElement("canvas"); c.width = 320; c.height = 240; small = new Painter(c); }
  small.load(mesh);
  small.draw({ ...START, zoom: 1.12 }, isLight());
  return small.canvas.toDataURL("image/png");
}
