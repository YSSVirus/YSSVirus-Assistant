// Reading 3D files: STL, OBJ, PLY, glTF/GLB and 3MF become plain triangles. No drawing here (model.js draws them).
// Tested by tests/show_cases.mjs.

const MAX_TRIS = 3_000_000;
const text = (buf) => new TextDecoder().decode(buf);

/** Collects triangles. Points that aren't numbers are left out, so one bad line can't spoil the picture. */
class Soup {
  constructor() { this.pos = []; this.col = []; this.coloured = false; }
  tri(a, b, c, ca = null, cb = ca, cc = ca) {
    if (this.pos.length >= MAX_TRIS * 9) throw new Error("This model has too many triangles to draw here.");
    for (const p of [a, b, c]) if (!p || !(Number.isFinite(p[0]) && Number.isFinite(p[1]) && Number.isFinite(p[2]))) return;
    this.pos.push(a[0], a[1], a[2], b[0], b[1], b[2], c[0], c[1], c[2]);
    if (ca) this.coloured = true;
    for (const x of [ca, cb, cc]) { const k = x || [-1, -1, -1]; this.col.push(k[0], k[1], k[2]); }
  }
  done(up = "z") { return finish(new Float32Array(this.pos), this.coloured ? new Float32Array(this.col) : null, up); }
}

function finish(pos, col, up) {
  if (!pos.length) throw new Error("There is no shape in this file.");
  const min = [Infinity, Infinity, Infinity], max = [-Infinity, -Infinity, -Infinity];
  for (let i = 0; i < pos.length; i += 3) for (let k = 0; k < 3; k++) { const v = pos[i + k]; if (v < min[k]) min[k] = v; if (v > max[k]) max[k] = v; }
  return { pos, col, up, tris: pos.length / 9, min, max, size: max.map((v, k) => v - min[k]) };
}

/** {pos, col, up, tris, min, max, size}. `near(name)`: the bytes of another file next to it (glTF, the colours of an OBJ). */
export async function parseMesh(name, buf, near = null) {
  const ext = name.toLowerCase().split(".").pop();
  if (ext === "stl") return stl(buf);
  if (ext === "obj") return obj(text(buf), near);
  if (ext === "ply") return ply(buf);
  if (ext === "glb" || ext === "gltf") return gltf(ext, buf, near);
  if (ext === "3mf") return threeMf(buf);
  throw new Error("This kind of 3D file can't be drawn here.");
}

function stl(buf) {
  const v = new DataView(buf), n = buf.byteLength >= 84 ? v.getUint32(80, true) : -1;
  // a binary file may begin with "solid" too: its length tells
  if (n >= 0 && buf.byteLength >= 84 + n * 50 && (buf.byteLength === 84 + n * 50 || !/^\s*solid[\s\S]*facet/.test(text(buf.slice(0, 2000))))) {
    if (n > MAX_TRIS) throw new Error("This model has too many triangles to draw here.");
    const pos = new Float32Array(n * 9);
    let k = 0;
    for (let i = 0; i < n; i++) {
      const at = 84 + i * 50 + 12;
      let good = true;
      for (let j = 0; j < 9; j++) { const x = v.getFloat32(at + j * 4, true); pos[k + j] = x; good &&= Number.isFinite(x); }
      if (good) k += 9;
    }
    return finish(pos.subarray(0, k), null, "z");
  }
  const s = new Soup(), pts = [];
  for (const m of text(buf).matchAll(/vertex\s+(\S+)\s+(\S+)\s+(\S+)/gi)) {
    pts.push([+m[1], +m[2], +m[3]]);
    if (pts.length === 3) { s.tri(...pts); pts.length = 0; }
  }
  return s.done();
}

/** Colours by name from an OBJ's .mtl file. */
function paints(src) {
  const out = new Map();
  let name = null;
  for (const raw of src.split("\n")) {
    const p = raw.trim().split(/\s+/);
    if (p[0] === "newmtl") name = p.slice(1).join(" ");
    else if (p[0] === "Kd" && name !== null) { const k = p.slice(1, 4).map(Number); if (k.length === 3 && k.every(Number.isFinite)) out.set(name, k); }
  }
  return out;
}

async function obj(src, near) {
  const s = new Soup(), v = [], c = [], named = new Map();
  let paint = null;
  const lib = near && /^\s*mtllib\s+(.+?)\s*$/m.exec(src);
  if (lib) for (const [k, x] of paints(await near(lib[1]).then(text, () => ""))) named.set(k, x); // without its colours it is still a shape
  for (const raw of src.replace(/\\\r?\n/g, " ").split("\n")) {
    const p = raw.trim().split(/\s+/);
    if (p[0] === "v") { v.push([+p[1], +p[2], +p[3]]); c.push(p.length >= 7 ? [+p[4], +p[5], +p[6]] : null); }
    else if (p[0] === "usemtl") paint = named.get(p.slice(1).join(" ")) || null;
    else if (p[0] === "f") {
      const at = p.slice(1).map((x) => { const i = parseInt(x, 10); return i < 0 ? v.length + i : i - 1; });
      for (let i = 1; i + 1 < at.length; i++) s.tri(v[at[0]], v[at[i]], v[at[i + 1]], c[at[0]] || paint, c[at[i]] || paint, c[at[i + 1]] || paint);
    }
  }
  return s.done("y"); // nearly every program writes OBJ with y up
}

const PLY = { char: ["getInt8", 1], int8: ["getInt8", 1], uchar: ["getUint8", 1], uint8: ["getUint8", 1], short: ["getInt16", 2], int16: ["getInt16", 2],
  ushort: ["getUint16", 2], uint16: ["getUint16", 2], int: ["getInt32", 4], int32: ["getInt32", 4], uint: ["getUint32", 4], uint32: ["getUint32", 4],
  float: ["getFloat32", 4], float32: ["getFloat32", 4], double: ["getFloat64", 8], float64: ["getFloat64", 8] };

function ply(buf) {
  const top = text(buf.slice(0, 20000)), end = /end_header\r?\n/.exec(top);
  if (!top.startsWith("ply") || !end) throw new Error("This PLY file has no proper beginning.");
  const at0 = end.index + end[0].length, els = [];
  let format = "ascii";
  for (const line of top.slice(0, end.index).split(/\r?\n/)) {
    const p = line.trim().split(/\s+/);
    if (p[0] === "format") format = p[1];
    else if (p[0] === "element") els.push({ name: p[1], n: +p[2], props: [] });
    else if (p[0] === "property") els.at(-1)?.props.push(p[1] === "list" ? { name: p[4], list: p[2], type: p[3] } : { name: p[2], type: p[1] });
  }
  let next;
  if (format === "ascii") {
    const words = text(buf.slice(at0)).split(/\s+/).filter(Boolean);
    let i = 0;
    next = () => { if (i >= words.length) throw new Error("This PLY file ends too early."); return +words[i++]; };
  } else {
    const v = new DataView(buf), little = format.includes("little");
    let at = at0;
    next = (type) => { const [fn, n] = PLY[type] || PLY.float; const x = v[fn](at, little); at += n; return x; };
  }
  const s = new Soup(), pts = [], cols = [];
  for (const el of els) for (let i = 0; i < el.n; i++) {
    const row = {};
    for (const p of el.props) {
      if (p.list) { const n = next(p.list), xs = []; for (let j = 0; j < n; j++) xs.push(next(p.type)); row[p.name] = xs; }
      else row[p.name] = next(p.type);
    }
    if (el.name === "vertex") { pts.push([row.x, row.y, row.z]); cols.push(row.red === undefined ? null : [row.red / 255, row.green / 255, row.blue / 255]); }
    else if (el.name === "face") {
      const f = row.vertex_indices || row.vertex_index || [];
      for (let j = 1; j + 1 < f.length; j++) s.tri(pts[f[0]], pts[f[j]], pts[f[j + 1]], cols[f[0]], cols[f[j]], cols[f[j + 1]]);
    }
  }
  return s.done();
}

// 4 x 4 matrices, column by column (as glTF writes them)
const ONE = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1];
export function mul(a, b) {
  const o = new Array(16);
  for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) o[c * 4 + r] = a[r] * b[c * 4] + a[4 + r] * b[c * 4 + 1] + a[8 + r] * b[c * 4 + 2] + a[12 + r] * b[c * 4 + 3];
  return o;
}
const move = (m, p) => p && [0, 1, 2].map((r) => m[r] * p[0] + m[4 + r] * p[1] + m[8 + r] * p[2] + m[12 + r]);
function local(n) {
  if (n.matrix) return n.matrix;
  const [x, y, z, w] = n.rotation || [0, 0, 0, 1], s = n.scale || [1, 1, 1], t = n.translation || [0, 0, 0];
  return [(1 - 2 * (y * y + z * z)) * s[0], 2 * (x * y + z * w) * s[0], 2 * (x * z - y * w) * s[0], 0,
    2 * (x * y - z * w) * s[1], (1 - 2 * (x * x + z * z)) * s[1], 2 * (y * z + x * w) * s[1], 0,
    2 * (x * z + y * w) * s[2], 2 * (y * z - x * w) * s[2], (1 - 2 * (x * x + y * y)) * s[2], 0, t[0], t[1], t[2], 1];
}

async function gltf(ext, buf, near) {
  let j, bin = null;
  if (ext === "glb") {
    const v = new DataView(buf);
    if (v.getUint32(0, true) !== 0x46546c67) throw new Error("This isn't a proper GLB file.");
    for (let at = 12; at + 8 <= buf.byteLength;) {
      const n = v.getUint32(at, true), kind = v.getUint32(at + 4, true), part = buf.slice(at + 8, at + 8 + n);
      if (kind === 0x4e4f534a) j = JSON.parse(text(part)); else if (kind === 0x004e4942) bin = part;
      at += 8 + n + ((4 - (n % 4)) % 4);
    }
  } else j = JSON.parse(text(buf));
  const bufs = await Promise.all((j.buffers || []).map(async (b) => {
    if (!b.uri) return bin;
    const m = /^data:[^,]*;base64,(.*)$/s.exec(b.uri);
    if (m) return Uint8Array.from(atob(m[1]), (c) => c.charCodeAt(0)).buffer;
    return near ? near(decodeURIComponent(b.uri)) : null;
  }));
  const get = { 5120: ["getInt8", 1], 5121: ["getUint8", 1], 5122: ["getInt16", 2], 5123: ["getUint16", 2], 5125: ["getUint32", 4], 5126: ["getFloat32", 4] };
  const read = (i, width) => {
    const a = j.accessors[i], bv = j.bufferViews?.[a.bufferView], b = bufs[bv?.buffer];
    if (!b) throw new Error("A part of this model is missing.");
    const [fn, n] = get[a.componentType], v = new DataView(b), step = bv.byteStride || n * width, at = (bv.byteOffset || 0) + (a.byteOffset || 0);
    return Array.from({ length: a.count }, (_, k) => (width === 1 ? v[fn](at + k * step, true) : Array.from({ length: width }, (__, w) => v[fn](at + k * step + w * n, true))));
  };
  const s = new Soup();
  const walk = (i, m, deep) => {
    const n = j.nodes[i], here = mul(m, local(n));
    for (const p of n.mesh === undefined ? [] : j.meshes[n.mesh].primitives) {
      if ((p.mode ?? 4) !== 4 || p.attributes.POSITION === undefined) continue;
      const pts = read(p.attributes.POSITION, 3).map((x) => move(here, x)), at = p.indices === undefined ? pts.map((_, k) => k) : read(p.indices, 1);
      const col = j.materials?.[p.material]?.pbrMetallicRoughness?.baseColorFactor?.slice(0, 3).map((x) => x ** (1 / 2.2)) || null;
      for (let k = 0; k + 2 < at.length; k += 3) s.tri(pts[at[k]], pts[at[k + 1]], pts[at[k + 2]], col);
    }
    if (deep < 64) for (const c of n.children || []) walk(c, here, deep + 1);
  };
  const kids = new Set((j.nodes || []).flatMap((n) => n.children || []));
  for (const i of j.scenes?.[j.scene || 0]?.nodes || (j.nodes || []).map((_, k) => k).filter((k) => !kids.has(k))) walk(i, ONE, 0);
  return s.done("y");
}

/** One file out of a zip, by its name. */
async function unzip(buf, want) {
  const v = new DataView(buf);
  let end = buf.byteLength - 22;
  while (end >= 0 && v.getUint32(end, true) !== 0x06054b50) end--;
  if (end < 0) throw new Error("This 3MF file is damaged.");
  let at = v.getUint32(end + 16, true);
  for (let n = v.getUint16(end + 10, true); n > 0; n--) {
    const how = v.getUint16(at + 10, true), size = v.getUint32(at + 20, true), len = v.getUint16(at + 28, true), from = v.getUint32(at + 42, true);
    if (want.test(text(buf.slice(at + 46, at + 46 + len)))) {
      const start = from + 30 + v.getUint16(from + 26, true) + v.getUint16(from + 28, true), part = buf.slice(start, start + size);
      return how === 0 ? part : new Response(new Blob([part]).stream().pipeThrough(new DecompressionStream("deflate-raw"))).arrayBuffer();
    }
    at += 46 + len + v.getUint16(at + 30, true) + v.getUint16(at + 32, true);
  }
  throw new Error("There is no model in this 3MF file.");
}

async function threeMf(buf) {
  const doc = new DOMParser().parseFromString(text(await unzip(buf, /^\/?3D\/[^/]*\.model$/i)), "application/xml");
  const tags = (el, name) => [...el.getElementsByTagNameNS("*", name)], things = new Map(tags(doc, "object").map((o) => [o.getAttribute("id"), o])), s = new Soup();
  const matrix = (t) => { const n = (t || "").trim().split(/\s+/).map(Number); return n.length === 12 ? [n[0], n[1], n[2], 0, n[3], n[4], n[5], 0, n[6], n[7], n[8], 0, n[9], n[10], n[11], 1] : ONE; };
  const put = (id, m, deep) => {
    const o = things.get(id);
    if (!o || deep > 32) return;
    const pts = tags(o, "vertex").map((p) => move(m, ["x", "y", "z"].map((k) => +p.getAttribute(k))));
    for (const t of tags(o, "triangle")) s.tri(pts[t.getAttribute("v1")], pts[t.getAttribute("v2")], pts[t.getAttribute("v3")]);
    for (const c of tags(o, "component")) put(c.getAttribute("objectid"), mul(m, matrix(c.getAttribute("transform"))), deep + 1);
  };
  const items = tags(doc, "item");
  if (items.length) for (const i of items) put(i.getAttribute("objectid"), matrix(i.getAttribute("transform")), 0);
  else for (const id of things.keys()) put(id, ONE, 0);
  return s.done();
}
