// Showing files an AI made: 3D models, pictures, videos, sound, pages to play, tables, text and code. One file at a time in
// a stage, with the list of all files under it. The addresses come from the gateway (showfiles.py): a ticket for one folder.
// A page a model wrote only runs after a click, in a sandbox without internet, sign-in or anything of this app.

import { $, h, icon, copyText, toast } from "../ui.js";
import { renderMarkdown } from "../render.js";
import { modelView, modelThumb } from "./model.js";

const EXTS = { model: "stl obj ply glb gltf 3mf", cad: "step stp iges igs brep brp dxf", page: "html htm", picture: "png jpg jpeg gif webp svg bmp avif ico", video: "mp4 webm m4v mov ogv",
  audio: "mp3 wav ogg oga m4a flac opus aac", table: "csv tsv" };
const KIND = new Map(Object.entries(EXTS).flatMap(([k, list]) => list.split(" ").map((x) => [x, k])));
export const extOf = (path) => (/\.([a-z0-9]+)$/i.exec(path)?.[1] || "").toLowerCase();
export const kindOf = (path) => KIND.get(extOf(path)) || null;
export const WORDS = { model: "3D model", cad: "CAD file", page: "Page", picture: "Picture", video: "Video", audio: "Sound", table: "Table", text: "Text", other: "File" };
const ORDER = ["model", "cad", "page", "picture", "video", "audio", "table", "text", "other"];
const TEXT_MAX = 200_000;

export const fileUrl = (base, path) => base + path.split("/").map(encodeURIComponent).join("/");
export function bytes(n) { return n < 1000 ? `${n} bytes` : n < 1e6 ? `${(n / 1000).toFixed(n < 1e4 ? 1 : 0)} KB` : `${(n / 1e6).toFixed(1)} MB`; }

/** The files as they are listed: what the model made first, the best to look at on top, then what the check and the test left. */
export function sorted(files) {
  const by = { check: 1, test: 2 }, rank = (f) => ORDER.indexOf(f.kind) + (/(^|\/)(__pycache__|node_modules)\//.test(f.path) ? 50 : 0);
  return [...files].sort((a, b) => (by[a.by] || 0) - (by[b.by] || 0) || rank(a) - rank(b) || (/\.svg$/i.test(b.path) - /\.svg$/i.test(a.path)) || a.path.localeCompare(b.path));
}

/** Rows of a CSV or TSV, quotes included. */
export function rowsOf(text, max = 200) {
  const first = text.split("\n", 1)[0], sep = ["\t", ";", ","].sort((a, b) => first.split(b).length - first.split(a).length)[0], rows = [[]];
  let cell = "", quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) { if (c === '"' && text[i + 1] === '"') { cell += '"'; i++; } else if (c === '"') quoted = false; else cell += c; }
    else if (c === '"' && cell === "") quoted = true;
    else if (c === sep) { rows.at(-1).push(cell); cell = ""; }
    else if (c === "\n") { rows.at(-1).push(cell.replace(/\r$/, "")); cell = ""; if (rows.length >= max) return { rows, more: i < text.length - 1 }; rows.push([]); }
    else cell += c;
  }
  if (cell !== "" || rows.at(-1).length) rows.at(-1).push(cell); else rows.pop();
  return { rows, more: false };
}

const LANG = { mjs: "js", jsx: "js", tsx: "ts", htm: "html", yml: "yaml", ps1: "powershell", sh: "bash", h: "c", hpp: "cpp", jsonl: "json", svg: "xml", gltf: "json" };

/** Code with colours. The fence is longer than any in the text, so the text can't get out of it. */
export function codeEl(text, ext = "") {
  const longest = Math.max(2, ...[...text.matchAll(/`+/g)].map((m) => m[0].length)), fence = "`".repeat(longest + 1);
  return h("div.md.show-code", { html: renderMarkdown(`${fence}${(LANG[ext] || ext).replace(/[^a-z0-9]/g, "")}\n${text}\n${fence}`) });
}

/** The Copy and wrap buttons of code (render.js), for a page that isn't the chat. */
export function codeClicks(root) {
  root.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-act]"), code = b?.closest(".code");
    if (!code) return;
    if (b.dataset.act === "wrap") code.classList.toggle("wrap");
    else if (b.dataset.act === "copy-code" && await copyText(code.querySelector("code").textContent)) toast("Copied");
  });
}

/** Text that shows its first lines, and all of it after a click. What is left out is always said. */
export function clamp(el, lines, max = 12) {
  if (lines <= max + 3) return el;
  const box = h("div.show-clamp", { style: `--lines:${max}` }, el);
  const more = h("button.show-more", { type: "button", "aria-expanded": "false", onclick: () => {
    const open = box.classList.toggle("open");
    more.textContent = open ? "Show less" : `Show all ${lines} lines`;
    more.setAttribute("aria-expanded", String(open));
    if (!open) box.scrollIntoView({ block: "nearest" });
  } }, `Show all ${lines} lines`);
  return h("div", {}, box, more);
}

async function textStage(url, f) {
  const r = await fetch(url, { headers: { Range: `bytes=0-${TEXT_MAX - 1}` } });
  if (r.status === 416) return h("p.show-none", {}, "This file is empty.");
  if (!r.ok) throw new Error("The file can't be loaded any more. Open the result again.");
  const text = await r.text(), ext = extOf(f.path), cut = f.size > TEXT_MAX ? h("p.hint", {}, `The first ${bytes(TEXT_MAX)} of ${bytes(f.size)}. Download it for the rest.`) : null;
  if (!text) return h("p.show-none", {}, "This file is empty.");
  if (/\0/.test(text.slice(0, 2000))) return other(f);
  if (f.kind === "table") {
    const { rows, more } = rowsOf(text), [head, ...body] = rows;
    return h("div", {}, h("div.show-scroll", {}, h("table.lab-table", {}, h("thead", {}, h("tr", {}, head.map((c) => h("th", {}, c)))), h("tbody", {}, body.map((r2) => h("tr", {}, r2.map((c) => h("td", {}, c))))))),
      more || cut ? h("p.hint", {}, `The first ${body.length} rows. Download it for the rest.`) : null);
  }
  const el = ext === "md" ? h("div.md.show-text", { html: renderMarkdown(text) }) : codeEl(text, ext);
  return h("div", {}, h("div.show-scroll", {}, el), cut);
}

const other = (f) => h("p.show-none", {}, `${f.path.split("/").pop()} can't be shown here. Download it to open it with a program.`);

/** A page or game: its picture and a Play button; then it runs in its sandbox. */
function pageStage(url, f, shot) {
  const box = h("div.show-page"), bar = h("div.show-bar");
  let frame = null;
  const code = () => { frame = null; box.replaceChildren(h("p.hint", {}, "Loading…")); textStage(url, { ...f, kind: "text" }).then((el) => { if (!frame) box.replaceChildren(el); }).catch((e) => box.replaceChildren(fault(e))); buttons("code"); };
  const play = () => {
    frame = h("iframe.show-frame", { src: url, sandbox: "allow-scripts allow-pointer-lock", referrerpolicy: "no-referrer", title: `${f.path}, made by the model` });
    frame.onload = () => frame?.focus();
    box.replaceChildren(frame);
    buttons("play");
  };
  const stop = () => {
    frame = null;
    box.replaceChildren(h("button.show-play", { type: "button", onclick: play, "aria-label": `Run ${f.path}` }, shot ? h("img", { src: shot, alt: "How it looked when it was checked" }) : null, h("span", {}, "▶ Run it")));
    buttons("");
  };
  const b = (label, fn) => h("button.btn.small", { type: "button", onclick: fn }, label);
  const buttons = (now) => bar.replaceChildren(h("span.hint", {}, now === "play" ? "Running in a sandbox: no internet, nothing from this PC. Click it to use the keyboard." : "Made by the model. It runs in a sandbox, without internet."),
    h("div.row", {}, ...[now === "play" ? b("Full screen", () => frame?.requestFullscreen?.().catch(() => {})) : null, now === "play" ? b("Restart", play) : null,
      now ? b(now === "play" ? "Stop" : "Back", stop) : null, now === "code" ? null : b("Code", code)].filter(Boolean)));
  stop();
  return h("div", {}, box, bar);
}

const fault = (e) => h("p.show-none", { role: "alert" }, e.message || String(e));

function pictureStage(url, f) {
  const img = h("img.show-picture", { src: url, alt: f.path, onerror: () => box.replaceChildren(fault(new Error("This picture is damaged or can't be loaded."))) });
  const box = h("button.show-picbox", { type: "button", title: "Click for the real size", "aria-label": `${f.path}: switch between fitted and real size`, onclick: () => box.classList.toggle("full") }, img);
  return box;
}

/** A STEP, IGES, BREP or DXF file: the PC turns it into something to draw first, which takes a few seconds the first time. */
function cadStage(url, f) {
  const at = `${url}?as=view`, box = h("div", {}, h("p.show-none", { role: "status" }, "Getting this CAD file ready to look at. The first time takes a few seconds…"));
  let view = null, gone = false;
  fetch(at).then(async (r) => {
    if (!r.ok) throw new Error((await r.json().catch(() => null))?.error?.message || "This CAD file can't be shown.");
    const blob = await r.blob();
    if (gone) return;
    if (extOf(f.path) === "dxf") {
      const src = await new Promise((ok) => { const d = new FileReader(); d.onload = () => ok(d.result); d.readAsDataURL(blob); });
      view = pictureStage(src, f);
    } else view = modelView(at, "cad.ply", f.path);
    box.replaceChildren(view);
  }).catch((e) => { if (!gone) box.replaceChildren(fault(e)); });
  box.end = () => { gone = true; view?.end?.(); };
  return box;
}

/** One file, shown the best way there is. */
export function stage(base, f, { shot = null } = {}) {
  const url = fileUrl(base, f.path);
  if (f.kind === "model") return modelView(url, f.path);
  if (f.kind === "cad") return cadStage(url, f);
  if (f.kind === "picture") return pictureStage(url, f);
  if (f.kind === "page") return pageStage(url, f, shot ? fileUrl(base, shot) : null);
  if (f.kind === "video") return h("video.show-video", { src: url, controls: true, preload: "metadata", playsinline: true, onerror: (e) => e.target.replaceWith(fault(new Error("This video can't be played here. It may be damaged; download it to try another player."))) });
  if (f.kind === "audio") return h("audio.show-audio", { src: url, controls: true, preload: "metadata" });
  if (f.kind === "text" || f.kind === "table") {
    const el = h("div", {}, h("p.hint", {}, "Loading…"));
    textStage(url, f).then((x) => el.replaceChildren(x)).catch((e) => el.replaceChildren(fault(e)));
    return el;
  }
  return other(f);
}

const BY = { test: "given by the test", check: "made by the check" };

/** A stage and the list of all files. {base, files, count, folder}: as the gateway gives them; `folder` only on this PC. */
export function showFiles({ base, files, count = files.length, folder = null }) {
  const list = sorted(files), shot = files.find((f) => f.by === "check" && f.kind === "picture")?.path;
  const view = h("div.show-stage"), rows = h("ul.show-files");
  let now = null, all = list.length <= 12;
  const open = (f) => {
    view.firstChild?.end?.();
    now = f;
    view.replaceChildren(stage(base, f, { shot }));
    draw();
  };
  const row = (f) => h("li", { dataset: { on: String(f === now) } },
    h("button.show-file", { type: "button", "aria-pressed": String(f === now), onclick: () => open(f) }, icon(f.kind === "picture" ? "i-image" : "i-file"), h("span", {}, f.path),
      h("small", {}, [WORDS[f.kind] || "File", bytes(f.size), BY[f.by]].filter(Boolean).join(" · "))),
    h("a.icon-btn", { href: `${fileUrl(base, f.path)}?download=1`, download: f.path.split("/").pop(), title: `Download ${f.path}`, "aria-label": `Download ${f.path}` }, icon("i-download")));
  const draw = () => rows.replaceChildren(...(all ? list : list.slice(0, 10)).map(row),
    ...(all ? [] : [h("li", {}, h("button.show-more", { type: "button", onclick: () => { all = true; draw(); } }, `Show all ${list.length} files`))]),
    ...(count > list.length && all ? [h("li.hint", {}, `${count - list.length}${count >= 10000 ? " or more" : ""} more aren't listed.`)] : []));
  if (list.length) open(list[0]);
  const el = h("div.show", {}, view, rows, folder ? h("p.show-where", {}, h("code", {}, folder), h("button.btn.small", { type: "button", onclick: async () => { if (await copyText(folder)) toast("Folder copied. Paste it in the Explorer's address bar."); } }, "Copy folder")) : null);
  el.end = () => view.firstChild?.end?.();
  return el;
}

/** The files in a window of their own (from a chat). */
export function showDialog(title, got) {
  const dlg = $("#dialog"), form = $("#dialog-form"), el = showFiles(got);
  codeClicks(el);
  form.replaceChildren(h("h2", {}, title), el, h("div.row", {}, h("button.btn.primary", { type: "submit", value: "ok" }, "Close")));
  form.onsubmit = (e) => { e.preventDefault(); dlg.close("ok"); };
  dlg.classList.add("wide");
  dlg.addEventListener("close", () => { el.end(); dlg.classList.remove("wide"); form.replaceChildren(); }, { once: true });
  dlg.showModal();
}

const thumbs = new Map();
/** A small picture of the best file, for a list. A word when there is nothing to draw. Kept, so a redraw doesn't flicker. */
export function thumb(base, best) {
  const key = `${fileUrl(base, best.path)}|${document.documentElement.dataset.theme}`;
  if (!thumbs.has(key)) {
    const box = h("span.show-thumb", { dataset: { kind: best.kind } }, h("small", {}, WORDS[best.kind] || "File"));
    const img = (src) => { const i = h("img", { src, alt: "", loading: "lazy" }); i.onload = () => { if (!i.isConnected) box.replaceChildren(i, h("small", {}, WORDS[best.kind])); }; i.loading = "eager"; };
    if (best.kind === "model") modelThumb(fileUrl(base, best.path), best.path).then(img).catch(() => {});
    else if (best.kind === "video") box.prepend(h("video", { src: `${fileUrl(base, best.path)}#t=0.5`, preload: "metadata", muted: true, playsinline: true, tabindex: -1 }));
    else if (best.kind === "picture" || best.shot) img(fileUrl(base, best.kind === "picture" ? best.path : best.shot));
    if (thumbs.size > 400) thumbs.clear();
    thumbs.set(key, box);
  }
  return thumbs.get(key);
}
