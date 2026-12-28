// Translating, for any language: one skill, no list of languages and nothing to install per language. The model translates;
// what was settled about a word is kept (wordstore.py), and only the kept words that occur in a text go with the question.
// It works with every model: they are plain words in the question, and a new word comes back as a ```words block.
import { h, icon, toast, ask, askForm, download } from "./ui.js";

let app = null, info = null, busy = false, error = "", query = "", timer = 0;
let refresh = () => {};
export function initWords(a, rerender) { app = a; refresh = rerender; }

const F = "`".repeat(3);
export const HOW = `Translating, for any language, dialect or older form of one. Work out the language it is in. If it isn't clear which one they want, ask. Give the translation first, ready to copy: same layout, with names, numbers, links, code and placeholders like {name} or %s unchanged. Translate the meaning and the tone, never word by word; a saying becomes a saying people really use there. After it, only when it helps, one short line about a choice you made (formal or informal, a region, a word with two meanings), and how to read it when the script is another one and they are learning or want to say it. Be honest: in a language you know less well say so, put (?) behind each word you aren't sure of, and look those up on the web if you have a tool for it. Never make up a word. When the person corrects a translation or settles how something must be said, give the corrected text, and after it a block the app can remember for next time, with language names in English:
${F}words English > Spanish (Mexico)
car = carro | everyday word
! Say usted to customers
${F}
One "word = translation | note" per line; a line with ! is a rule for that language. Also do this once after a long translation, for at most ten special terms that must stay the same. Not for everyday words nobody corrected.`;

// ---------------------------------------------------------------- is this about a translation?

const ASKS_ANY = /translat|transliterat|traduc|traduz|tradui|traduz|übersetz|uebersetz|vertaal|vertal(?:en|ing)|перев[ео]д|переклад|przetłum|tłumacz|p[řr]elo[žz]|prevedi|prevod|översätt|overs[æe]t|oversett|käänn|suomen(?:na|nos)|fordít|çevir|terc[üu]me|terjemah|tafsiri|dịch (?:sang|ra|câu|giúp|đoạn)|μετ[αά]φρα|μεταφράσ|แปล|ترجم|תרג|अनुवाद|অনুবাদ|மொழிபெயர்|翻译|翻譯|翻訳|訳し|번역|how (?:do|would|can) (?:you|i|we|they) say|what does .{1,80} mean in/iu;
const ASKS = { test: (t) => ASKS_ANY.test(t) || /\b[Ss]ay\b.{1,200}\bin \p{Lu}/su.test(t) };

let names = null; // lower case → English name: the browser's own list, so none is kept here. Others are read from how it is asked: "into Navajo"
function languages() {
  if (names) return names;
  names = new Map();
  try {
    const en = new Intl.DisplayNames(["en"], { type: "language", fallback: "none" }), own = new Intl.DisplayNames([navigator.language || "en"], { type: "language", fallback: "none" });
    const abc = "abcdefghijklmnopqrstuvwxyz";
    const put = (code, main) => {
      const n = en.of(code);
      if (!n) return;
      for (const x of [n, own.of(code)]) if (x && x.length > 3 && !names.has(x.toLowerCase())) names.set(x.toLowerCase(), { name: n, main });
    };
    for (const a of abc) for (const b of abc) put(a + b, true);
    for (const a of abc) for (const b of abc) for (const c of abc) put(a + b + c, false);
  } catch { /* an old browser: the words of ASKS still work */ }
  return names;
}
export const languageNames = () => [...new Set([...languages().values()].map((x) => x.name))].sort();

/** The languages a text names, in English. Only the first part of it: the rest is what is to be translated. */
export function langsIn(text) {
  const all = languages(), t = String(text).slice(0, 600), out = [];
  const words = t.match(/[\p{L}\p{M}'’-]+/gu) || [];
  for (let i = 0; i < words.length; i++) for (let n = 3; n > 0; n--) {
    const w = words.slice(i, i + n).join(" "), x = all.get(w.toLowerCase());
    // "even", "are" and "mono" are languages too: the rare ones only count with a capital, as in "into Even"
    if (x && (x.main || /^\p{Lu}/u.test(w)) && !(!x.main && /^\w+ing$/.test(w))) { out.push(x.name); i += n - 1; break; }
  }
  // any other language, dialect or region, as it is written: "into Navajo", "to Spanish (Mexico)"
  if (ASKS.test(t)) for (const m of t.matchAll(/\b(?:into|to|from|in|and)\s+(\p{Lu}[\p{L}\p{M}'’-]+(?:\s+\p{Lu}[\p{L}\p{M}'’-]+)?(?:\s*\([^)\n]{2,40}\))?)/gu)) {
    const at = out.indexOf(m[1].replace(/\s*\(.*/, ""));
    if (at >= 0) out[at] = m[1]; else if (!all.has(m[1].toLowerCase())) out.push(m[1]);
  }
  return [...new Set(out)];
}

/** {langs} when this message is about translating, else null. */
export function translating(text) {
  const t = String(text || "").slice(0, 2000);
  if (!t.trim()) return null;
  const langs = langsIn(t);
  if (ASKS.test(t)) return { langs };
  return langs.length && /\b(?:in|into|to|auf|ins|en|al|em|na|в|на)\s+[\p{L}(]/iu.test(t) && /\b(?:say|said|word|phrase|sentence|text|letter|email|message|write|reply|answer|speak|sag|wort|palabra|frase|mot|phrase)/iu.test(t) ? { langs } : null;
}

/** What goes with this question: {text, langs}, or null. Quick or nothing. A chat that translated keeps doing so. */
export async function wordsFor(a, before, text, signal) {
  if (a.chat?.settings?.translate === false) return null;
  const now = translating(text), last = before.findLast((m) => m.words?.langs);
  if (!now && !(last && before.slice(-4).includes(last))) return null; // "no, we say carro" follows on a translation
  const langs = [...new Set([...(now?.langs || []), ...(now?.langs.length ? [] : last?.words.langs || [])])];
  let kept = "";
  if (a.api.wordsFor) try { kept = (await a.api.wordsFor({ text: String(text).slice(0, 60000), langs }, signal)).text || ""; } catch { /* without them it is still a translation */ }
  // the way of working is in the chat already while an earlier question is still sent whole
  const said = before.some((m) => m.words?.text?.includes(HOW) && m.qNote?.includes("Translating, for any language"));
  const parts = [said ? null : HOW, kept ? `Words and rules this person settled earlier. Use them wherever the meaning fits:\n${kept}` : null].filter(Boolean);
  return parts.length || now ? { langs, kept: kept ? kept.split("\n").length : 0, text: parts.join("\n\n") } : null;
}

// ---------------------------------------------------------------- the ```words block

/** "English > Spanish" and its lines → {from, to, items, rules}, or null when it isn't one. */
export function readWords(pair, text) {
  const m = /^\s*([^>→]{2,60}?)\s*(?:>|→|->)\s*([^>→]{2,60}?)\s*$/u.exec(String(pair).replace(/-+>/, ">"));
  if (!m) return null;
  const items = [], rules = [];
  for (const line of String(text).split("\n").map((l) => l.trim()).filter(Boolean)) {
    if (/^!/.test(line)) { rules.push(line.replace(/^!\s*/, "")); continue; }
    const w = /^(?:[-*]\s+)?(.+?)\s*=\s*(.+?)(?:\s*\|\s*(.*))?$/.exec(line);
    if (w) items.push({ term: w[1], said: w[2], note: w[3] || "" });
  }
  return items.length || rules.length ? { from: m[1], to: m[2], items, rules } : null;
}

export function wordsCard(pair, text) {
  const w = readWords(pair, text);
  if (!w) return null;
  const b = h("button.btn.small.primary", { type: "button", onclick: async () => {
    b.disabled = true;
    try { await app.api.wordsAction({ action: "add", ...w }); done(); info = null; } catch (e) { b.disabled = false; toast(e.message, { error: true }); }
  } }, "Remember these");
  const done = () => { b.replaceChildren(icon("i-check"), "Remembered"); b.disabled = true; b.classList.remove("primary"); };
  if (app?.api?.wordsAction) app.api.wordsAction({ action: "known", ...w }).then((r) => { if (r.known) done(); }).catch(() => {}); else b.hidden = true;
  return h("div.make-card", {}, h("div.make-head", {}, icon("i-book"), h("div.make-name", {}, h("b", {}, `${w.from} to ${w.to}`), h("small", {}, "To use the same words next time")), h("div.make-btns", {}, b)),
    h("ul.word-list", {}, w.items.map((i) => h("li", {}, h("span", {}, i.term), h("b", {}, i.said), i.note ? h("small", {}, i.note) : null)), w.rules.map((r) => h("li.rule", {}, h("span", {}, "Rule"), h("b", {}, r)))));
}

// ---------------------------------------------------------------- Settings → Languages

async function load(again = false) {
  if (busy || (info && !again) || !app?.api.words) return;
  busy = true;
  try { info = await app.api.words(query); error = ""; } catch (e) { error = e.message; }
  busy = false;
  refresh();
}
async function act(body, said) {
  try { const r = await app.api.wordsAction(body); if (said) toast(typeof said === "function" ? said(r) : said); await load(true); return r; } catch (e) { toast(e.message, { error: true }); return null; }
}
export const wordsSummary = () => (info?.pairs.length ? `${((n) => `${n} word${n === 1 ? "" : "s"}`)(info.pairs.reduce((n, p) => n + p.count, 0))} in ${info.pairs.length} pair${info.pairs.length === 1 ? "" : "s"} of languages` : "Translate any language, and what it learned");

const pairFields = (from = "", to = "") => [{ id: "from", label: "From", value: from, placeholder: "English" }, { id: "to", label: "Into", value: to, placeholder: "Spanish (Mexico)" }];

export function wordsSect(sect, hint) {
  if (!app?.api.words) return null;
  if (!info) { if (!error) load(); return sect("Languages", hint(error || "Loading…")); }
  const top = info.pairs[0], file = h("input", { type: "file", accept: ".csv,.tsv,.txt", hidden: true, "aria-label": "List of words", onchange: async () => {
    const f = file.files[0];
    file.value = "";
    if (!f) return;
    const text = await f.text(), own = /^\ufeff?from[,;\t]to[,;\t]term/i.test(text);
    const p = own ? {} : await askForm({ title: "Which languages are in this list?", ok: "Import", fields: pairFields(top?.from, top?.to) });
    if (p) act({ action: "import", text, from: p.from, to: p.to }, (r) => `${r.added} words added`);
  } });
  const search = h("input", { type: "search", id: "f-words-q", "aria-label": "Search words", placeholder: "Search a word or a language", value: query, oninput: () => {
    query = search.value;
    clearTimeout(timer);
    timer = setTimeout(async () => { await load(true); const s = document.querySelector("#f-words-q"); s?.focus(); s?.setSelectionRange(query.length, query.length); }, 300);
  } });
  const del = (label, body) => h("button.icon-btn", { type: "button", "aria-label": label, onclick: () => act({ action: "remove", ...body }) }, icon("i-x"));
  return sect("Languages",
    hint("Ask for a translation in any chat, into any language or dialect. When you correct one, the AI offers to remember it. From then on it uses your words. Languages that few people write online are harder for every AI: your corrections and lists help most there."),
    h("div.row.wrap", {},
      h("button.btn.small", { type: "button", onclick: async () => {
        const f = await askForm({ title: "Add a word", ok: "Add", fields: [...pairFields(top?.from, top?.to), { id: "term", label: "Word or phrase", value: "" }, { id: "said", label: "How to say it", value: "" }, { id: "note", label: "Note (optional)", value: "" }] });
        if (f) act({ action: "add", from: f.from, to: f.to, items: [{ term: f.term, said: f.said, note: f.note }] }, "Added");
      } }, icon("i-plus"), "Add a word"),
      h("button.btn.small", { type: "button", onclick: async () => {
        const f = await askForm({ title: "Add a rule for a language", ok: "Add", fields: [{ id: "to", label: "Language", value: top?.to || "", placeholder: "German" }, { id: "rule", label: "Rule", value: "", placeholder: "Say du, never Sie" }] });
        if (f) act({ action: "add", from: "", to: f.to, items: [], rules: [f.rule] }, "Added");
      } }, icon("i-plus"), "Add a rule"),
      h("button.btn.small", { type: "button", onclick: () => file.click() }, "Import a list"), file,
      info.pairs.length ? h("button.btn.small", { type: "button", onclick: async () => { try { download("my-words.csv", "\ufeff" + (await app.api.wordsAction({ action: "export" })).text, "text/csv"); } catch (e) { toast(e.message, { error: true }); } } }, icon("i-download"), "Export") : null),
    info.rules.length ? h("ul.word-list", {}, info.rules.map((r) => h("li.rule", {}, h("span", {}, r.lang), h("b", {}, r.text), del(`Remove the rule: ${r.text}`, { rule: r.id })))) : null,
    info.pairs.length || query ? search : hint("No words yet. A list for import is a text file with a word and its translation on each line, like: car,carro"),
    info.pairs.length > 1 || (info.pairs[0]?.count || 0) > 20 ? h("div.row.wrap", {}, info.pairs.slice(0, 30).map((p) => h("button.btn.small", { type: "button", title: "Remove all of them", onclick: async () => {
      if (await ask({ title: `Remove all ${p.count} words?`, text: `${p.from} to ${p.to}. Export them first if you may want them back.`, ok: "Remove", danger: true })) act({ action: "remove", pair: [p.from, p.to] }, "Removed");
    } }, `${p.from} to ${p.to}: ${p.count}`, icon("i-trash")))) : null,
    info.words.length ? h("ul.word-list", {}, info.words.map((w) => h("li", {}, h("span", {}, w.term), h("b", {}, w.said), h("small", {}, [`${w.from} to ${w.to}`, w.note].filter(Boolean).join(" · ")), del(`Remove ${w.term}`, { word: w.id })))) : query ? hint("Nothing found.") : null,
    info.found > info.words.length ? hint(`The newest ${info.words.length} of ${info.found}. Search for the others.`) : null);
}

/** "Translated with your words" under an answer. */
export function wordsChip(m) {
  return m.words?.kept ? h("button.chip-btn", { type: "button", title: "Words and rules you settled earlier went with the question", onclick: () => app.openLanguages?.() }, icon("i-book"), "Your words") : null;
}
