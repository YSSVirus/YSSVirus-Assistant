// Markdown → safe HTML, with highlighted code blocks. Model output is never trusted: everything
// goes through DOMPurify, links open in a new tab, and raw HTML in answers is shown as text.
import { Marked } from "../vendor/marked.esm.js";
import DOMPurify from "../vendor/purify.es.mjs";
import hljs from "../vendor/hljs/highlight.min.js";

export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const ALIASES = { js: "javascript", ts: "typescript", py: "python", sh: "bash", shell: "bash", zsh: "bash",
  ps: "powershell", ps1: "powershell", yml: "yaml", md: "markdown", html: "xml", htm: "xml", rs: "rust",
  golang: "go", "c++": "cpp", "c#": "csharp", cs: "csharp", kt: "kotlin", rb: "ruby", jsonc: "json", toml: "ini" };

const cache = new Map(); // highlighted code, so finished blocks aren't redone on every streamed frame

function highlight(code, lang) {
  const key = lang + "\u0000" + code;
  const hit = cache.get(key);
  if (hit) return hit;
  let out;
  const l = ALIASES[lang] || lang;
  try {
    out = l && hljs.getLanguage(l) ? hljs.highlight(code, { language: l, ignoreIllegals: true }).value
      : code.length < 20000 ? hljs.highlightAuto(code).value : esc(code);
  } catch {
    out = esc(code);
  }
  if (cache.size > 300) cache.delete(cache.keys().next().value);
  cache.set(key, out);
  return out;
}

/** What the app makes of a block instead of showing its code (makes.js): a drawn diagram, a file to download. */
export const MADE = { mermaid: "a diagram", diagram: "a diagram", yssfile: "a file" };
const WORDS = /^words\s+(.{2,60}(?:>|→).{2,60})$/u; // ```words English > Spanish (words.js)
let writing = false; // the answer is still being written: blocks that become something else show how far they are

const md = new Marked({ gfm: true, breaks: false });
md.use({
  renderer: {
    code({ text, lang }) {
      const l = (lang || "").trim().split(/\s+/)[0].toLowerCase();
      const label = l || "text";
      const pair = WORDS.exec((lang || "").trim())?.[1];
      if (pair) return `<div class="code" data-lang="words" data-name="${esc(pair)}"><pre><code class="hljs">${esc(text)}</code></pre></div>`;
      if (Object.hasOwn(MADE, l)) {
        const [, name = "", cut = ""] = (lang || "").trim().split(/\s+/), file = l === "yssfile" ? decodeURIComponent(name) : "";
        if (writing) return `<div class="make-wait" role="status"><svg><use href="#${file ? "i-file" : "i-image"}"/></svg><span>Writing ${esc(file || "a diagram")} · ${text.split("\n").length} lines</span></div>`;
        return `<div class="code" data-lang="${l}" data-name="${esc(file)}" data-cut="${cut ? 1 : ""}"><div class="code-h"><span class="lang">${esc(file || label)}</span>`
          + `<button type="button" data-act="copy-code"><svg><use href="#i-copy"/></svg><span>Copy</span></button></div><pre><code class="hljs">${esc(text)}</code></pre></div>`;
      }
      return `<div class="code" data-lang="${esc(label)}"><div class="code-h"><span class="lang">${esc(label)}</span>`
        + `<button type="button" data-act="wrap" title="Wrap long lines"><svg><use href="#i-wrap"/></svg></button>`
        + `<button type="button" data-act="copy-code"><svg><use href="#i-copy"/></svg><span>Copy</span></button></div>`
        + `<pre><code class="hljs">${highlight(text, l)}</code></pre></div>`;
    },
    html({ text }) { return esc(text); }, // raw HTML from the model is shown, never run
    table(token) {
      return `<div class="tw">${this.constructor.prototype.table.call(this, token)}</div>`;
    },
  },
});

DOMPurify.addHook("afterSanitizeAttributes", (node) => {
  if (node.tagName === "A") {
    node.setAttribute("target", "_blank");
    node.setAttribute("rel", "noopener noreferrer");
  }
  if (node.tagName === "INPUT") node.setAttribute("disabled", "");
});

const PURIFY = { ADD_TAGS: ["use"], ADD_ATTR: ["target", "data-act", "data-lang", "href"],
  FORBID_TAGS: ["style", "form", "iframe"], FORBID_ATTR: ["style"] };

/** Close an unfinished ``` fence so a half-streamed code block renders as code, not prose. */
function closeFences(text) {
  const fences = text.match(/^ {0,3}(```|~~~)/gm);
  return fences && fences.length % 2 ? text + "\n```" : text;
}

/**
 * ```file report.docx … ``` holds a whole document, often with code blocks or diagrams of its own. Its fence is made longer
 * than any inside, so Markdown reads it as one block (called yssfile). A block inside opens with a word and closes without.
 */
export function fileBlocks(text, streaming = false) {
  if (!/^ {0,3}(`{3,}|~{3,})[ \t]*file\b/im.test(text)) return streaming ? closeFences(text) : text;
  const out = [];
  let plain = [], other = null, file = null;
  const flush = (last) => { if (plain.length) out.push(last && streaming ? closeFences(plain.join("\n")) : plain.join("\n")); plain = []; };
  const end = (cut) => {
    const body = file.lines.join("\n"), fence = "`".repeat(Math.max(3, ...[...body.matchAll(/`+/g)].map((m) => m[0].length + 1)));
    out.push(`${fence}yssfile ${encodeURIComponent(file.name)}${cut ? " cut" : ""}\n${body}\n${fence}`);
    file = null;
  };
  for (const line of text.split("\n")) {
    const f = /^ {0,3}(`{3,}|~{3,})[ \t]*(.*?)[ \t\r]*$/.exec(line), closes = (o) => f && !f[2] && f[1][0] === o.ch && f[1].length >= o.n;
    if (file) {
      if (file.inner) { if (closes(file.inner)) file.inner = null; }
      else if (closes(file)) { end(false); continue; }
      else if (f && f[2]) file.inner = { ch: f[1][0], n: f[1].length };
      file.lines.push(line);
      continue;
    }
    const name = f && !other && /^file\b[ \t:=]*(?:name[ \t]*=)?[ \t]*["'“]?([^"'”`]+\.[A-Za-z0-9]{1,8})\b/i.exec(f[2])?.[1];
    if (name) { flush(false); file = { name: name.trim(), ch: f[1][0], n: f[1].length, lines: [], inner: null }; continue; }
    if (other) { if (closes(other)) other = null; } else if (f) other = { ch: f[1][0], n: f[1].length };
    plain.push(line);
  }
  if (file) end(true); else flush(true);
  return out.join("\n");
}

export function renderMarkdown(text, { streaming = false } = {}) {
  const src = fileBlocks(String(text ?? ""), streaming);
  let html;
  writing = streaming;
  try {
    html = md.parse(src);
  } catch {
    html = `<p>${esc(src)}</p>`;
  } finally { writing = false; }
  return DOMPurify.sanitize(html, PURIFY);
}

/** After a message finishes: fold very long code blocks behind "Show all". */
export function finishCode(root) {
  for (const block of root.querySelectorAll(".code")) {
    const lines = block.querySelector("code")?.textContent.split("\n").length || 0;
    if (lines > 30 && !block.dataset.done) {
      block.classList.add("clamp");
      const more = document.createElement("button");
      more.type = "button";
      more.className = "code-more";
      more.dataset.act = "code-more";
      more.textContent = `Show all ${lines} lines`;
      block.append(more);
    }
    block.dataset.done = "1";
  }
}

export function plainText(text) {
  return String(text || "").replace(/```[\s\S]*?```/g, " ").replace(/[#*_`>|-]+/g, " ").replace(/\s+/g, " ").trim();
}
