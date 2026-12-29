// Diagrams and files in an answer. The model writes them as text in a marked block (```mermaid, ```file report.docx), so every
// model can make them, also one without tools, and nothing is written on the PC: the app draws the diagram, and holds the file
// in the chat until the person downloads it. Diagrams are drawn in a box of their own (draw.html) and shown as an image.
import { $, h, icon, copyText, toast, download } from "./ui.js";
import { renderMarkdown, finishCode } from "./render.js";
import { wordsCard } from "./words.js";
import { rowsOf, codeEl } from "./show/show.js";

let app = null;
export function initMakes(ctx) { app = ctx; }

/** Told to every model, with or without tools. The same words in every chat: the start of a request must not change. */
export const MAKES_HINT = `You can always draw diagrams and make files in your answer, also when you have no tools. It needs no permission: nothing is written on the person's computer, the app shows the result with a Download button. Never say you can't make them.
Diagram: a \`\`\`mermaid block. Use it when they ask for one, or when a picture explains better than words. It knows flowchart, sequenceDiagram, mindmap, timeline, gantt, classDiagram, stateDiagram-v2, erDiagram, pie, xychart-beta, quadrantChart, sankey-beta, journey, kanban, gitGraph and venn. Put labels in quotes, like A["Cost (yearly)"]. A Venn diagram is written like this, one part per line, with short labels and at most four items each:
\`\`\`mermaid
venn
  set A["Cats"]
    text a1["Litter box"]
  set B["Dogs"]
    text b1["Need walks"]
  union A,B["Both"]
    text c1["Good company"]
\`\`\`
File: a block that starts with \`\`\`file and the name, and holds the whole content. Decide only its parts beforehand, a few words each. Never draft its rows or text in your thoughts: write them once, straight in the block, as simple as the job:
\`\`\`file budget.xlsx
# Sheet: Costs
Item,Price,Amount,Total
Paint,$12.50,4,=B2*C2
\`\`\`
.xlsx: rows with commas, headings first, "# Sheet: Name" before each sheet; every Excel formula works, also SUMIF; $12.50, 15% and dates count as numbers; leave no empty rows between the lines, or every row number after them is wrong; put text with a comma in "quotes"; the app works out the formulas and shows the results, so don't calculate them yourself. .pdf and .docx: write Markdown, mermaid blocks in it are drawn. .pptx: Markdown, every slide starts with "# Title". .csv, .txt, .md, .html, .json and others: the text itself. When the content holds blocks of its own, use four backticks around it. The person sees the file in the chat: after it, one or two sentences are enough, never its content again. Never convert a file to base64 or write a script to make one of these. Only when they want a file in a folder on the computer, use your file tools, if you have them.`;

// ---------------------------------------------------------------- drawing

let frame = null, ready = null, count = 0;
const waiting = new Map(), drawn = new Map(); // drawn: "d|code" → {svg, w, h, type} so a redraw of the chat costs nothing

addEventListener("message", (e) => {
  if (!frame || e.source !== frame.contentWindow || !e.data) return;
  if (e.data.ready) { ready?.(); return; }
  const w = waiting.get(e.data.id);
  if (!w) return;
  waiting.delete(e.data.id);
  clearTimeout(w.timer);
  if (typeof e.data.svg === "string") w.ok(e.data); else w.no(new Error(e.data.error || "It can't be drawn"));
});

let opening = null;
export const DRAW = { wait: 20000 }; // how long the drawing box may take to start (the cases make it shorter)
function box() {
  opening ||= new Promise((ok, no) => {
    frame = h("iframe.draw-box", { src: "draw.html", sandbox: "allow-scripts", "aria-hidden": "true", tabindex: -1, title: "Draws diagrams" });
    ready = ok;
    setTimeout(() => no(Object.assign(new Error("The part that draws diagrams didn't load"), { box: true })), DRAW.wait);
    document.body.append(frame);
  }).catch((e) => { closeBox(); throw e; });
  return opening;
}
function closeBox() { frame?.remove(); frame = null; opening = null; }

/** Whether this browser runs the drawing box at all (some built-in browsers block scripts in a sandboxed frame). */
export const canDraw = () => box().then(() => true, () => false);

/** Labels with brackets in them are what models get wrong most: A[Cost (yearly)] → A["Cost (yearly)"]. */
export const mended = (code) => (/^\s*(---[\s\S]*?---\s*)?(%%.*\n\s*)*(flowchart|graph)\b/.test(code)
  ? code.replace(/(\b[\w-]+)(\[|\{)(?![[({/\\"|])([^\]}"\n]*[()&<>;:#,'][^\]}"\n]*)(\]|\})(?![\]})])/g, (all, id, a, text, z) => ((a === "[") === (z === "]") ? `${id}${a}"${text.trim()}"${z}` : all))
    .replace(/\|(?!")([^|"\n]*[()[\]{}][^|"\n]*)\|/g, "|\"$1\"|") : code);

/** A Venn circle with a whole sentence as its label ("Cats: quiet, climb, …") runs over the others: its parts go below its name. */
export function vennLists(code) {
  if (!/^\s*venn\b/.test(code) || /^\s*text\s/m.test(code)) return code;
  let n = 0;
  return code.split("\n").map((line) => {
    const m = /^(\s*)((?:set|union)\s[^["]*)\["([^":]{1,40}):\s*([^"]{16,})"\](.*)$/.exec(line);
    if (!m) return line;
    const items = m[4].split(/\s*[,;]\s*/).filter(Boolean), few = items.length > 5 ? [...items.slice(0, 4), `and ${items.length - 4} more`] : items;
    return [`${m[1]}${m[2]}["${m[3].trim()}"]${m[5]}`, ...few.map((x) => `${m[1]}  text t${++n}["${x}"]`)].join("\n");
  }).join("\n");
}

function drawOnce(code, dark) {
  return box().then(() => new Promise((ok, no) => {
    const id = ++count;
    waiting.set(id, { ok, no, timer: setTimeout(() => { // stuck in the drawing: a new box, the page itself never hangs
      waiting.delete(id);
      closeBox();
      no(Object.assign(new Error("Drawing it took too long"), { box: true }));
    }, 20000) });
    frame.contentWindow.postMessage({ id, code, dark }, "*");
  }));
}

/** A diagram as {svg, w, h, type}. Its text comes from a model: tried as it is, then with the usual slips mended. */
export async function drawDiagram(code, dark = isDark()) {
  const text = vennLists(String(code).trim().replace(/^venn-beta\b/, "venn")), key = `${dark ? "d" : "l"}|${text}`;
  if (drawn.has(key)) return drawn.get(key);
  let got;
  try { got = await drawOnce(text, dark); } catch (e) {
    if (e.box) throw e; // the box itself failed: mending the text won't help
    const again = mended(text);
    if (again === text) throw e;
    try { got = await drawOnce(again, dark); } catch { throw e; }
  }
  if (drawn.size > 120) drawn.delete(drawn.keys().next().value);
  drawn.set(key, got);
  return got;
}
const isDark = () => document.documentElement.dataset.theme !== "light";
const svgUrl = (svg) => `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;

/** The picture as PNG bytes on white, twice its size: for a download and for documents. */
export async function pngOf(d, scale = 2) {
  const img = new Image();
  img.src = svgUrl(d.svg);
  await img.decode();
  const k = Math.min(scale, 8000 / Math.max(d.w, d.h)), c = h("canvas", { width: Math.round(d.w * k), height: Math.round(d.h * k) }), g = c.getContext("2d");
  g.fillStyle = "#fff";
  g.fillRect(0, 0, c.width, c.height);
  g.drawImage(img, 0, 0, c.width, c.height);
  return new Promise((ok, no) => c.toBlob((b) => (b ? ok(b) : no(new Error("The picture is too large"))), "image/png"));
}

const NAMES = [[/^flowchart|^graph/, "Flowchart"], [/^sequence/i, "Sequence diagram"], [/^mindmap/, "Mind map"], [/^timeline/, "Timeline"], [/^gantt/, "Gantt chart"], [/^class/, "Class diagram"],
  [/^state/, "State diagram"], [/^er/, "Data model"], [/^pie/, "Pie chart"], [/^xychart/, "Chart"], [/^quadrant/, "Quadrant chart"], [/^sankey/, "Sankey diagram"], [/^journey/, "Journey"],
  [/^kanban/, "Board"], [/^git/, "Git graph"], [/^venn/, "Venn diagram"], [/^radar/, "Radar chart"], [/^treemap/, "Treemap"], [/^c4/i, "C4 diagram"], [/^org/, "Org chart"]];
const nameOf = (code) => { const t = code.replace(/^\s*---[\s\S]*?\n---\s*/, "").replace(/^(\s*%%.*\n)+/, "").trim(); return NAMES.find(([re]) => re.test(t))?.[1] || "Diagram"; };
const btn = (label, onclick, ic = null, cls = "") => h(`button.btn.small${cls}`, { type: "button", onclick }, ic ? icon(ic) : null, label);
const slug = (s) => s.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-|-$/g, "").slice(0, 50) || "diagram";

/** A window with the picture as large as it goes; scroll inside for the rest. */
function enlarge(d, name) {
  const dlg = $("#dialog"), form = $("#dialog-form"), pic = h("button.make-big", { type: "button", title: "Click for the real size", onclick: () => pic.classList.toggle("full") }, h("img", { src: svgUrl(d.svg), alt: name }));
  form.replaceChildren(h("h2", {}, name), pic, h("div.row", {}, h("button.btn.primary", { type: "submit", value: "ok" }, "Close")));
  form.onsubmit = (e) => { e.preventDefault(); dlg.close("ok"); };
  dlg.classList.add("wide");
  dlg.addEventListener("close", () => { dlg.classList.remove("wide"); form.replaceChildren(); }, { once: true });
  dlg.showModal();
}

/** `last`: it stands in the newest answer, so the model can be asked to put a faulty one right. */
export function diagramCard(code, { last = false, plain = false } = {}) {
  const name = nameOf(code), pic = h("div.make-pic", {}, h("p.hint", { role: "status" }, "Drawing…")), bar = h("div.make-btns");
  const src = h("div", { hidden: true }, codeEl(code, ""));
  const see = () => { src.hidden = !src.hidden; };
  const save = async (kind) => {
    try {
      const d = await drawDiagram(code, false); // light, so it can be used anywhere
      const file = `${slug(d.title || name)}.${kind}`;
      if (kind === "svg") download(file, d.svg, "image/svg+xml"); else download(file, await pngOf(d), "image/png");
    } catch (e) { toast(e.message, { error: true }); }
  };
  const show = () => drawDiagram(code).then((d) => {
    pic.replaceChildren(h("button.make-open", { type: "button", title: "Larger", "aria-label": `${name}: larger`, onclick: () => enlarge(d, name) }, h("img", { src: svgUrl(d.svg), alt: `${name}: ${code.replace(/\s+/g, " ").slice(0, 300)}`, width: d.w, height: d.h })));
    bar.replaceChildren(btn("Picture", () => save("png"), "i-download"), btn("SVG", () => save("svg"), "i-download"), btn("Text", see));
  }, (e) => {
    src.hidden = false;
    if (e.box) { // the browser, not the diagram: the model can't put that right, and saying it made a mistake would be wrong
      pic.replaceChildren(h("p.plan-note.draw-box-failed", {}, icon("i-warn"), h("span", {}, "This browser didn't start the part that draws diagrams, so it isn't drawn here. Its text is below; it shows as a picture in a normal browser such as Chrome or Edge.")));
      bar.replaceChildren(btn("Try again", () => { pic.replaceChildren(h("p.hint", { role: "status" }, "Drawing…")); show(); }), btn("Text", see));
      return;
    }
    pic.replaceChildren(h("p.plan-note", {}, icon("i-warn"), h("span", {}, "This diagram has a mistake in it, so it can't be drawn.")));
    bar.replaceChildren(...[last && app?.sendWords ? btn("Ask it to fix this", () => app.sendWords(`The diagram can't be drawn. The error is:\n\n${e.message}\n\nSend the whole diagram again without that mistake.`), null, ".primary") : null].filter(Boolean));
  });
  show();
  const el = h(`div.make-card${plain ? ".plain" : ""}`, {}, plain ? null : h("div.make-head", {}, icon("i-image"), h("b", {}, name), bar), pic, src);
  el.redraw = show; // the theme changed
  return el;
}

// ---------------------------------------------------------------- files

const KIND = { pdf: "PDF", docx: "Word document", xlsx: "Excel workbook", pptx: "PowerPoint slides", csv: "Table", tsv: "Table", md: "Text", txt: "Text", html: "Web page", htm: "Web page", json: "Data", svg: "Picture", ics: "Calendar entry" };
const TEXT_TYPES = { csv: "text/csv", html: "text/html", htm: "text/html", json: "application/json", svg: "image/svg+xml", ics: "text/calendar", md: "text/markdown", xml: "application/xml" };
const MADE_HERE = ["pdf", "docx", "xlsx", "pptx"]; // by the gateway; everything else is the text itself
/** Files that start something when they are opened get .txt at the end: a file from an answer is only ever read. */
const STARTS = /\.(exe|com|scr|msi|msix|bat|cmd|ps1|psm1|vbs|vbe|js|jse|wsf|wsh|hta|lnk|url|reg|jar|cpl|inf|scf|desktop|appref-ms|iso|dll|sys|chm|library-ms|settingcontent-ms)$/i;

export function safeName(name) {
  let s = String(name).split(/[\\/]/).pop().replace(/[\u0000-\u001f<>:"|?*\u200e\u200f\u202a-\u202e\u2066-\u2069]/g, "").replace(/[. ]+$/, "").replace(/^\.+/, "").trim().slice(-120) || "file.txt";
  if (/^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i.test(s)) s = `_${s}`;
  return STARTS.test(s) ? `${s}.txt` : s;
}
const extOf = (name) => (/\.([a-z0-9]+)$/i.exec(name)?.[1] || "").toLowerCase();

/** The diagrams in a document's text, in order: what makefile.py's blocks() finds too. */
export function diagramsIn(text) {
  const out = [];
  let open = null;
  for (const line of text.split("\n")) {
    const f = /^ {0,3}(`{3,}|~{3,})[ \t]*([\w+#.-]*)/.exec(line);
    if (open) {
      if (f && f[1][0] === open.ch && f[1].length >= open.n && !line.slice(f[0].length).trim() && !f[2]) { if (open.is) out.push(open.lines.join("\n")); open = null; } else open.lines.push(line);
    } else if (f) open = { ch: f[1][0], n: f[1].length, is: ["mermaid", "diagram"].includes(f[2].toLowerCase()), lines: [] };
  }
  if (open?.is) out.push(open.lines.join("\n"));
  return out;
}

const b64 = (blob) => new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(",")[1]); r.onerror = () => no(r.error); r.readAsDataURL(blob); });

/** Make the file and hand it over. `as`: another ending than the one it was written for. */
export async function getFile(name, text, as = extOf(name)) {
  const file = safeName(as === extOf(name) ? name : name.replace(/\.[^.]*$/, "") + `.${as}`);
  if (!MADE_HERE.includes(as)) {
    const bom = as === "csv" ? "\ufeff" : ""; // or Excel reads é as Ã©
    return { file, data: bom + text, type: TEXT_TYPES[as] || "text/plain" };
  }
  const pictures = [];
  if (as !== "xlsx") for (const code of diagramsIn(text)) pictures.push(await drawDiagram(code, false).then(pngOf).then(b64).catch(() => null));
  const paper = /-(US|CA|MX|PH|CL|CO|VE)\b/i.test(navigator.language) ? "letter" : "a4";
  return { file, data: await app.api.makeFile({ name: file, text, pictures, paper }), type: "application/octet-stream" };
}

/** The slides of a presentation as Markdown, cut where makefile.py cuts them. */
export function slidesOf(text) {
  const out = [""], ones = text.match(/^# /gm)?.length || 0, top = ones > 1 ? /^# / : /^## /m.test(text) ? /^##? / : /^# /;
  let fence = false;
  for (const line of text.split("\n")) {
    if (/^ {0,3}(```|~~~)/.test(line)) fence = !fence;
    if (!fence && top.test(line)) { if (out.at(-1).trim()) out.push(line); else out[out.length - 1] = line; continue; }
    if (!fence && /^\s*(---+|\*\*\*+|___+)\s*$/.test(line)) { if (out.at(-1).trim()) out.push(""); continue; }
    out[out.length - 1] += `\n${line}`;
  }
  return out.filter((s) => s.trim());
}

const mdEl = (text) => { const el = h("div.md", { html: renderMarkdown(text) }); finishCode(el); drawMakes(el, { plain: true }); return el; };
const table = (rows) => h("div.make-sheet", {}, h("table", {}, h("tbody", {}, rows.map((r, i) => h("tr", {}, r.map((c) => h(i ? "td" : "th", { class: c.n ? "n" : null, title: c.f || null }, c.v)))))));

async function preview(name, text) {
  const ext = extOf(name);
  if (ext === "xlsx") {
    const sheets = await app.api.sheetView(text), body = h("div");
    const tabs = sheets.map((s, i) => h("button.make-tab", { type: "button", "aria-pressed": "false", onclick: () => open(i) }, s.name));
    const open = (i) => {
      tabs.forEach((t, k) => t.setAttribute("aria-pressed", String(k === i)));
      body.replaceChildren(table(sheets[i].rows), ...(sheets[i].count > sheets[i].rows.length ? [h("p.hint", {}, `The first ${sheets[i].rows.length} of ${sheets[i].count} rows. The file has them all.`)] : []));
    };
    open(0);
    return { el: h("div", {}, sheets.length > 1 ? h("div.make-tabs", {}, tabs) : null, body), says: `${sheets.length > 1 ? `${sheets.length} sheets · ` : ""}${sheets.reduce((n, s) => n + s.count, 0)} rows` };
  }
  if (ext === "csv" || ext === "tsv") { const { rows } = rowsOf(text); return { el: table(rows.map((r) => r.map((v) => ({ v })))), says: `${text.trim().split("\n").length} rows` }; }
  if (ext === "pptx") { const s = slidesOf(text); return { el: h("div.make-slides", {}, s.map((x) => h("div.make-slide", {}, mdEl(x)))), says: `${s.length} slide${s.length === 1 ? "" : "s"}` }; }
  if (["pdf", "docx", "md"].includes(ext)) return { el: h("div.make-paper", {}, mdEl(text)), says: `${text.split(/\s+/).filter(Boolean).length} words` };
  return { el: codeEl(text, ext), says: `${text.split("\n").length} lines` };
}

const ALSO = { pdf: ["docx"], docx: ["pdf"], md: ["pdf", "docx"], xlsx: [], csv: ["xlsx"], tsv: ["xlsx"], pptx: ["pdf"] };
const AS = { pdf: "As PDF", docx: "As Word", xlsx: "As Excel" };

export function fileCard(name, text, { cut = false } = {}) {
  const shown = safeName(name), ext = extOf(name), body = h("div.make-body"), says = h("small", {}, KIND[ext] || "File");
  const get = async (e, as) => {
    const b = e.currentTarget;
    b.disabled = true;
    try { const f = await getFile(name, text, as); download(f.file, f.data, f.type); } catch (err) { toast(err.message, { error: true }); } finally { b.disabled = false; }
  };
  preview(name, text).then((p) => {
    says.textContent = `${KIND[ext] || "File"} · ${p.says}`;
    body.replaceChildren(p.el);
    requestAnimationFrame(() => {
      if (body.scrollHeight <= body.clientHeight + 40) { body.classList.add("open"); return; }
      const more = btn("Show all of it", () => { const on = body.classList.toggle("open"); more.textContent = on ? "Show less" : "Show all of it"; });
      body.after(h("div.make-more", {}, more));
    });
  }).catch((e) => body.replaceChildren(h("p.hint", {}, e.message)));
  return h("div.make-card", {}, h("div.make-head", {}, icon(ext === "pdf" ? "i-pdf" : "i-file"), h("div.make-name", {}, h("b", {}, shown), says),
    h("div.make-btns", {}, (ALSO[ext] || []).map((x) => btn(AS[x], (e) => get(e, x))), btn("Download", (e) => get(e, ext), "i-download", ".primary"))),
  cut ? h("p.plan-note", {}, icon("i-warn"), h("span", {}, "The answer ended before this file was finished, so its end is missing.")) : null, body);
}

/** Put diagrams and files in the place of their blocks. After the answer is written, never while. */
export function drawMakes(root, opts = {}) {
  for (const b of root.querySelectorAll(".code[data-lang]")) {
    const l = b.dataset.lang, text = b.querySelector("code")?.textContent.replace(/\n$/, "") ?? "";
    if (l === "yssfile") b.replaceWith(fileCard(b.dataset.name || "file.txt", text, { cut: !!b.dataset.cut }));
    else if (l === "mermaid" || l === "diagram") b.replaceWith(diagramCard(text, opts));
    else if (l === "words" && b.dataset.name) { const c = wordsCard(b.dataset.name, text); if (c) b.replaceWith(c); }
  }
}

/** Light or dark changed: pictures are drawn for one of them. */
export function redrawMakes() { for (const c of document.querySelectorAll(".make-card")) c.redraw?.(); }

/** What a person hears or a list shows in place of a block. */
export const spokenMakes = (text) => String(text || "").replace(/^ {0,3}(`{3,})[ \t]*file[ \t:]+([^\n]+)\n[\s\S]*?^ {0,3}\1`*[ \t]*$/gm, "\n(The file $2 is in the chat.)\n");
