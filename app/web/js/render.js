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

const md = new Marked({ gfm: true, breaks: false });
md.use({
  renderer: {
    code({ text, lang }) {
      const l = (lang || "").trim().split(/\s+/)[0].toLowerCase();
      const label = l || "text";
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

export function renderMarkdown(text, { streaming = false } = {}) {
  const src = streaming ? closeFences(text) : text;
  let html;
  try {
    html = md.parse(src);
  } catch {
    html = `<p>${esc(src)}</p>`;
  }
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
