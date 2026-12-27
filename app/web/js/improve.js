// "Improve my prompt": before a message is sent, an AI rewrites it into a detailed prompt. The person's own words
// always stay in the chat; the model is given the improved ones only when that's what was sent. Nothing is ever lost: when
// it fails or is stopped, the message is still in the box. It runs on the device in use, before the answer starts.
import { $, h, icon, uid, fmtTook, fmtNum, toast } from "./ui.js";
import { ensureModel, loadedFor, backTo, goesBack } from "./steps.js";
import { answering } from "./answering.js";
import { quietText } from "./progress.js";

// The owner wants a real expansion, not the same words in a neater layout (2026-12-22).
export const IMPROVE_RULES = "You are an expert prompt writer. You turn a person's short or rough message to an AI assistant into a detailed, "
  + "well written prompt that gets a much better result. You never answer the message, carry it out or comment on it.\n"
  + "Repeating the person's words in a neater layout is a failure. Think about what they are really after and what an expert in "
  + "that field would ask for, then write it out in new, precise words, usually several times as long as the message. Cover what fits:\n"
  + "- The goal, and what it is for.\n"
  + "- What is given: files, tools, limits, what happens now and what should happen instead.\n"
  + "- Every part of the work in concrete detail: features, behavior, content, look and feel, order of steps.\n"
  + "- What is easily forgotten: special cases, errors, empty or wrong input, small screens, safety, speed.\n"
  + "- The quality wanted, and what to avoid.\n"
  + "- What the finished result must contain, and how to check that it works.\n"
  + "Use short headings and lists when there is a lot to say. Every line must add something; no filler and no repeating.\n"
  + "Limits:\n"
  + "- Keep everything the person asked for, and don't turn it into a different task.\n"
  + "- Keep file names, paths, code, commands, numbers, quotes and limits word for word.\n"
  + "- Never make up facts: no file names, addresses, versions, data or earlier events the person didn't mention. When the message "
  + "points at something you can't see (\"it\", \"that error\"), keep pointing at it and ask the assistant to look at it first.\n"
  + "- List under assumed each choice you made for the person that they may want to change.\n"
  + "- Write in the person's language and as the person (I, my).\n"
  + "- Only a greeting, a thank you or a short reply such as \"yes, do it\" stays as it is. A simple question stays a question, "
  + "with what a good answer should cover.";
const FORM = "Reply in exactly this form and nothing else:\n<improved>\nthe rewritten message\n</improved>\n<assumed>\n- one assumption a line, or nothing\n</assumed>";

/** {text, assumed} from the reply, or null when it isn't in the form (then nothing is sent on a guess). */
export function parseImproved(reply) {
  const text = /<improved>\s*([\s\S]*?)\s*<\/improved>/i.exec(reply || "")?.[1]?.trim();
  if (!text) return null;
  const assumed = (/<assumed>([\s\S]*?)(?:<\/assumed>|$)/i.exec(reply)?.[1] || "").split("\n").map((l) => l.replace(/^\s*[-*•]\s*/, "").trim())
    .filter((l) => l && !/^(none|nothing|no assumptions)\.?$/i.test(l)).slice(0, 12);
  return { text, assumed };
}

const PLAIN = /`[^`\n]{2,}`|https?:\/\/[^\s"'<>)]+|[A-Za-z]:\\[^\s"'<>|]+|(?:[\w.-]+[\\/])+[\w.-]+|\b[\w-]+\.[A-Za-z]\w{0,7}\b|\b\d+(?:[.,]\d+)*\b/g;
/** Names, paths, code, addresses and numbers of the original that the improved version lost (shown as a warning). */
export function lostParts(original, improved) {
  const seen = new Set((original.match(PLAIN) || []).map((x) => x.replace(/^`|`$/g, "").replace(/[.,;:]+$/, "")));
  return [...seen].filter((x) => x && !improved.includes(x)).slice(0, 12);
}

/** The request for one rewrite. `files`: names of what is attached (its text stays out). */
export function improveRequest(text, { instructions = "", files = [], profile = null } = {}) {
  return { messages: [{ role: "system", content: `${instructions.trim() || IMPROVE_RULES}\n\n${FORM}` },
    { role: "user", content: `Rewrite the message between the marks into a detailed prompt.${files.length ? ` The person attached: ${files.join(", ")}.` : ""}\n<message>\n${text}\n</message>` }],
  temperature: Math.min(0.7, profile?.temperature ?? 0.6), top_p: profile?.top_p ?? 0.9,
  max_tokens: Math.min(6000, Math.ceil(text.length / 3.6) * 2 + 2500), chat_template_kwargs: { enable_thinking: false } };
}

/** The chain this chat uses decides, when it says always ("on") or never ("off"): that word, else "". */
export function chainSays(app, chat = app.chat) {
  const id = chat?.settings?.chain, c = id && app.chainsInfo?.chains?.find((x) => x.id === id && x.on !== false);
  return c && (c.improve === "on" || c.improve === "off") ? c.improve : "";
}
/** Is it on for this chat? What its chain says, else its own choice, else what new chats start with. */
export const improveOn = (app, chat = app.chat) => {
  const says = chainSays(app, chat);
  return says ? says === "on" : chat?.settings?.improve ?? !!app.chainsInfo?.improve?.new_chats;
};

let busy = null;                // {ctrl} while a prompt is being improved or shown
export const improving = () => !!busy;
export const stopImproving = () => busy?.ctrl.abort();

/**
 * Improve `text`. Resolves to {send: "improved", improved: {text, assumed}} | {send: "original"} | null (nothing is sent; the
 * message stays in the box). Never throws.
 */
export async function improve(app, text, { files = [], box = $("#improve-box") } = {}) {
  if (busy) return null;
  const set = { mode: "show", profile: "", instructions: "", ...(app.chainsInfo?.improve || {}) };
  let start = app.status?.engine?.profile || "", want = set.profile || start;
  const ctrl = new AbortController();
  const me = busy = { ctrl };
  let over = null, moved = false;
  const t0 = Date.now();
  const line = h("span", { role: "status" });
  const say = (t) => { line.textContent = `${t} · ${fmtTook(Date.now() - t0)}`; };
  const show = (...kids) => { box.replaceChildren(...kids.filter(Boolean)); box.hidden = false; };
  const ask = (q) => { // while it waits for another model
    let end;
    const row = h("div.improve-btns", {}, q.options.map((o) => h("button.btn.small", { type: "button", onclick: () => end(o.value) }, o.label)));
    const answer = new Promise((r) => { end = (v) => { row.remove(); r(v); }; });
    box.append(row);
    return { answer, close: () => end("__gone") };
  };
  const host = { app, ctrl, ask, switched: () => { moved = true; } };
  const working = () => show(h("div.improve-line", {}, h("i.improve-dot"), line, h("button.btn.small", { type: "button", onclick: () => ctrl.abort() }, "Stop")));

  /** One rewrite; throws with a sentence for the person when there is no usable result. */
  const once = async () => {
    working();
    say("Improving your message");
    if (!loadedFor(app, want)) {
      const r = await ensureModel(host, want, (t) => { if (t) line.textContent = t; });
      if (r.error) throw new Error(r.error);
    }
    let out = "", news = Date.now(), n = 0;
    const tick = setInterval(() => say(`Improving your message${n ? ` · ${fmtNum(n)} tokens` : ""}${quietText(Date.now() - news, n ? "writing" : "reading")}`), 1000);
    try {
      const profile = app.profiles?.profiles?.[want];
      const res = await app.api.chatStream(improveRequest(text, { instructions: set.instructions, files, profile }), { signal: ctrl.signal,
        onDelta: ({ content }) => { news = Date.now(); if (content) { out += content; n++; } }, onProgress: () => { news = Date.now(); } });
      const r = res.finish === "length" ? null : parseImproved(out);
      if (!r) throw new Error(res.finish === "length" ? "the improved version got too long" : "the AI didn't give an improved version");
      return r;
    } finally { clearInterval(tick); }
  };

  /** Show both versions and let the person choose. */
  const choose = (r) => new Promise((resolve) => {
    const stop = () => resolve("stop");
    ctrl.signal.addEventListener("abort", stop, { once: true });
    const id = uid("imp");
    const area = h("textarea.improve-text", { id, rows: Math.min(12, Math.max(3, r.text.split("\n").reduce((n, l) => n + Math.max(1, Math.ceil(l.length / (innerWidth < 600 ? 40 : 95))), 1))), spellcheck: "false" });
    area.value = r.text; // a textarea ignores a value attribute
    const lost = lostParts(text, r.text);
    const pick = (v) => () => resolve(v === "improved" ? { ...r, text: area.value.trim() } : v);
    area.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && !e.isComposing) { e.preventDefault(); pick("improved")(); } });
    show(h("div.improve-head", {}, h("label", { for: id }, h("b", {}, "Improved"), " · change anything you like, the AI gets this"), h("button.icon-btn", { type: "button", "aria-label": "Close, keep my message in the box", onclick: pick("stop") }, icon("i-x"))),
      area,
      lost.length ? h("p.improve-warn", {}, `Missing from the improved version: ${lost.join(", ")}`) : null,
      r.assumed.length ? h("div.improve-assumed", {}, h("b", {}, "It assumed:"), h("ul", {}, r.assumed.map((a) => h("li", {}, a)))) : null,
      h("div.improve-orig", {}, h("div.which", {}, h("b", {}, "Original"), " · what you wrote"), h("div.improved-text", {}, text)),
      h("div.improve-btns.stay", {}, h("button.btn.small", { type: "button", onclick: pick("again") }, "Try again"),
        h("button.btn.small", { type: "button", onclick: pick("original") }, "Send original"),
        h("button.btn.small.primary", { type: "button", onclick: pick("improved") }, "Send improved")));
    // the box can't be typed in meanwhile, so the cursor goes here; not on a phone, where a keyboard would cover it
    if (!matchMedia("(hover:none)").matches && [document.body, $("#input"), null].includes(document.activeElement)) {
      area.focus({ preventScroll: true });
      area.setSelectionRange(0, 0);
    }
  });

  /** The model the person started with goes back in place before the answer, or the answer would run on another one. */
  const back = async () => {
    if (!moved || !start) return;
    working();
    const r = await ensureModel(host, start, (t) => { if (t) line.textContent = t; });
    if (r.error) throw new Error(r.error);
    moved = false;
  };
  try {
    over = answering(app.api);
    const first = await backTo(app); // right after a chain: the person's own profile, not the one the chain left
    if (first) { start = first; want = set.profile || first; }
    for (;;) {
      let r = null, why = "";
      try { r = await once(); } catch (e) {
        if (ctrl.signal.aborted) return null;
        why = e.message;
      }
      if (!r) { // never sent on its own after a failure: the person decides
        const v = await new Promise((resolve) => {
          ctrl.signal.addEventListener("abort", () => resolve("stop"), { once: true });
          show(h("p.improve-warn", {}, `Your message couldn't be improved: ${why}. It is still in the box.`),
            h("div.improve-btns", {}, h("button.btn.small", { type: "button", onclick: () => resolve("stop") }, "Close"),
              h("button.btn.small", { type: "button", onclick: () => resolve("again") }, "Try again"),
              h("button.btn.small.primary", { type: "button", onclick: () => resolve("original") }, "Send original")));
        });
        if (v === "again") continue;
        if (v === "stop") return null;
        await back();
        return { send: "original" };
      }
      const v = set.mode === "straight" ? r : await choose(r);
      if (v === "again") continue;
      if (v === "stop") return null;
      await back();
      if (v === "original" || !v.text || v.text === text.trim()) return { send: "original" };
      return { send: "improved", improved: { text: v.text, assumed: v.assumed } };
    }
  } catch (e) {
    if (!ctrl.signal.aborted) toast(`Your message is still in the box: ${e.message}`, { error: true });
    return null;
  } finally {
    if (moved && start) goesBack(app, start, app.api.switchProfile(start, { wait: true, restore: true }));
    over?.();
    box.hidden = true;
    box.replaceChildren();
    if (busy === me) busy = null;
  }
}
