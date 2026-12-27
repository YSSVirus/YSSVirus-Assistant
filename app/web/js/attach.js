// Attachments are read in the browser: text and code files as text, PDFs as extracted text
// (pdf.js, in a worker), images downscaled to ≤1536 px JPEG for the vision model.

export const TEXT_MAX = 200 * 1024;
const IMG_MAX_EDGE = 1536;
const LANG = { py: "python", js: "javascript", mjs: "javascript", ts: "typescript", tsx: "tsx", jsx: "jsx",
  json: "json", yaml: "yaml", yml: "yaml", toml: "toml", md: "markdown", html: "html", htm: "html", css: "css",
  sh: "bash", bash: "bash", ps1: "powershell", java: "java", c: "c", h: "c", cpp: "cpp", hpp: "cpp", cc: "cpp",
  go: "go", rs: "rust", sql: "sql", rb: "ruby", php: "php", kt: "kotlin", swift: "swift", cs: "csharp",
  xml: "xml", csv: "csv", log: "text", txt: "text", ini: "ini", conf: "ini", env: "text", dockerfile: "dockerfile" };

export const ext = (name) => (name.includes(".") ? name.split(".").pop().toLowerCase() : name.toLowerCase());
export const langOf = (name) => LANG[ext(name)] || "text";
export const isImage = (f) => /^image\/(png|jpe?g|webp|gif)$/.test(f.type);
export const isPdf = (f) => f.type === "application/pdf" || ext(f.name) === "pdf";

export function fmtBytes(n) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB`;
  return `${(n / 1024 ** 2).toFixed(1)} MB`;
}

let pdfjs;
async function loadPdfJs() {
  if (!pdfjs) {
    pdfjs = await import("../vendor/pdf.min.mjs");
    pdfjs.GlobalWorkerOptions.workerSrc = new URL("../vendor/pdf.worker.min.mjs", import.meta.url).href;
  }
  return pdfjs;
}

async function readText(file) {
  const slice = file.size > TEXT_MAX ? file.slice(0, TEXT_MAX) : file;
  const buf = await slice.arrayBuffer();
  let text;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(buf);
  } catch {
    if (file.size > TEXT_MAX) text = new TextDecoder("utf-8").decode(buf); // cut mid-character
    else throw new Error("not a text file");
  }
  if (/\u0000/.test(text.slice(0, 4096))) throw new Error("not a text file");
  return { kind: "text", name: file.name, size: file.size, text, lang: langOf(file.name),
    truncated: file.size > TEXT_MAX };
}

async function readPdf(file, onProgress) {
  const lib = await loadPdfJs();
  const task = lib.getDocument({ data: new Uint8Array(await file.arrayBuffer()), isEvalSupported: false });
  const doc = await task.promise;
  const numPages = doc.numPages;
  const pages = [];
  let total = 0;
  for (let i = 1; i <= numPages; i++) {
    const tc = await (await doc.getPage(i)).getTextContent();
    let line = "", out = "";
    for (const it of tc.items) {
      line += it.str;
      if (it.hasEOL) { out += line + "\n"; line = ""; }
    }
    out += line;
    pages.push(out.trim());
    total += out.length;
    onProgress?.(i, numPages);
    if (total > TEXT_MAX * 2) break;
  }
  await task.destroy();
  const text = pages.map((p, i) => `--- page ${i + 1} ---\n${p}`).join("\n\n");
  if (!pages.join("").trim()) throw new Error("no text found (scanned PDF?)");
  const truncated = text.length > TEXT_MAX * 2 || pages.length < numPages;
  return { kind: "pdf", name: file.name, size: file.size, pages: numPages,
    text: text.slice(0, TEXT_MAX * 2), truncated };
}

async function readImage(file) {
  const bmp = await createImageBitmap(file);
  const scale = Math.min(1, IMG_MAX_EDGE / Math.max(bmp.width, bmp.height));
  const w = Math.round(bmp.width * scale), h = Math.round(bmp.height * scale);
  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#fff";
  ctx.fillRect(0, 0, w, h);
  ctx.drawImage(bmp, 0, 0, w, h);
  bmp.close?.();
  const dataUrl = canvas.toDataURL("image/jpeg", 0.85);
  return { kind: "image", name: file.name, size: Math.round(dataUrl.length * 0.75), width: w, height: h, dataUrl };
}

/** Read one File into an attachment object. Throws with a short reason. */
export async function readAttachment(file, { vision, onProgress } = {}) {
  if (isImage(file)) {
    if (!vision) throw new Error("this model can't see images");
    return readImage(file);
  }
  if (isPdf(file)) return readPdf(file, onProgress);
  return readText(file);
}

/** The text the model sees for a user message's non-image attachments. */
export function attachmentText(atts) {
  return (atts || []).filter((a) => a.kind !== "image").map((a) => {
    const note = a.truncated ? " (truncated)" : "";
    if (a.kind === "pdf") return `PDF "${a.name}"${note}, ${a.pages} pages:\n\`\`\`text\n${a.text}\n\`\`\``;
    return `File "${a.name}"${note}:\n\`\`\`${a.lang || "text"}\n${a.text}\n\`\`\``;
  }).join("\n\n");
}
