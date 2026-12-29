// The work overview drawn (v92): a board of tiles at the top of an answer, one for each sub-agent, chain step, plan phase
// and longer action. It redraws itself every second while the answer runs, so the clocks and estimates move even when
// the model is quiet, and stops by itself when the answer ends or the chat is closed. tiles.js has the rules.
import { h } from "./ui.js";
import { tilesFor, callItems, inView, tileWords, headWords, learn, dur } from "./tiles.js";

const HIST_KEY = "tileTimes";
const readHist = () => { try { return JSON.parse(localStorage.getItem(HIST_KEY) || "{}") || {}; } catch { return {}; } };
const saveHist = (x) => { try { localStorage.setItem(HIST_KEY, JSON.stringify(x)); } catch { /* private mode */ } };

const KIND = { agent: "Sub-agent", step: "Step", check: "Check", tool: "Action" };

/**
 * A board for one answer. source() → {steps, rounds, live, liveId, liveNow}; label(call) names an action;
 * open(tile) shows that step or action in the answer. off() → true when the person switched the overview off.
 * Returns {el, draw, stop}.
 */
export function tileBoard({ source, label, open, off = () => false }) {
  const grid = h("div.tiles-grid", { role: "list" });
  const head = h("span.tiles-head-words", { role: "status", "aria-live": "off" });
  const more = h("button.btn.small.tiles-more", { type: "button", hidden: true });
  const fold = h("button.btn.small.tiles-fold", { type: "button", "aria-expanded": "true" }, "Hide");
  const el = h("section.tiles", { "aria-label": "Work overview", hidden: true },
    h("div.tiles-head", {}, h("b", {}, "Work overview"), head, more, fold), grid);
  const cells = new Map();
  const before = new Map(); // id → state at the last draw: an end seen here is learnt from
  const seen = {};          // id → when this page first saw it finished (actions and steps without their own end)
  let all = false, folded = false, timer = 0, gone = 0;

  more.addEventListener("click", () => { all = !all; draw(); });
  fold.addEventListener("click", () => { folded = !folded; draw(); });

  const set = (e, t) => { if (e.textContent !== t) e.textContent = t; };
  function cell(t) {
    let c = cells.get(t.id);
    if (c) return c;
    const name = h("b.tile-name"), who = h("span.tile-who"), words = h("span.tile-words"), bar = h("span.tile-bar", {}, h("i"));
    const btn = h("button.tile", { type: "button", role: "listitem" }, h("span.tile-top", {}, h("span.tile-dot"), h("span.tile-kind"), who), name, words, bar);
    btn.addEventListener("click", () => open?.(c.t));
    c = { btn, name, who, words, bar, t };
    cells.set(t.id, c);
    return c;
  }

  function draw() {
    const src = source() || {};
    const live = !!src.live, now = Date.now();
    let hist = readHist();
    const calls = callItems(src.rounds, label);
    const sum = tilesFor({ steps: src.steps || [], calls, hist, now, live, liveId: src.liveId, liveNow: src.liveNow });
    // learn from what finished while this page watched it: the next estimate of the same kind gets better
    let learnt = false;
    for (const t of sum.tiles) {
      const was = before.get(t.id);
      if ((was === "running" || was === "switching") && t.state === "done" && t.ms > 0) { hist = learn(hist, t.key, t.ms, now); learnt = true; }
      if (live && !["running", "switching", "waiting"].includes(t.state) && !seen[t.id]) seen[t.id] = now;
      before.set(t.id, t.state);
    }
    if (learnt) saveHist(hist);
    el.hidden = !sum.show || off();
    if (!el.hidden) {
      set(head, headWords(sum));
      const view = inView(sum.tiles, { now, all, seen });
      more.hidden = !view.folded.length && !all;
      set(more, all ? "Hide finished" : `Show finished (${view.folded.length})`);
      fold.setAttribute("aria-expanded", String(!folded));
      set(fold, folded ? "Show" : "Hide");
      grid.hidden = folded;
      const want = view.shown.map((t) => {
        const c = cell(t);
        c.t = t;
        c.btn.dataset.state = t.state;
        c.btn.dataset.kind = t.kind;
        if (t.late) c.btn.dataset.late = ""; else delete c.btn.dataset.late;
        set(c.btn.querySelector(".tile-kind"), KIND[t.kind] || "");
        set(c.name, t.name);
        set(c.who, t.who);
        const w = tileWords(t);
        set(c.words, w);
        c.btn.title = `${t.name}${t.who ? ` (${t.who})` : ""}: ${w}${t.est && t.state !== "done" ? `. Usually about ${dur(t.est)} on this device.` : ""}`;
        const known = t.share > 0 || t.state !== "running";
        c.bar.dataset.unknown = known ? "" : "1";
        c.bar.firstChild.style.width = `${Math.round((t.state === "done" ? 1 : t.share) * 100)}%`;
        return c.btn;
      });
      // in order, reusing the tiles already there so nothing jumps or flickers
      want.forEach((b, i) => { if (grid.children[i] !== b) grid.insertBefore(b, grid.children[i] || null); });
      while (grid.children.length > want.length) grid.lastChild.remove();
    }
    // the clock: every second while it runs; when the board has left the page for a while, it stops
    if (!el.isConnected) gone ||= now; else gone = 0;
    if (live && !(gone && now - gone > 5000)) { if (!timer) timer = setInterval(draw, 1000); } else stop();
  }
  function stop() { clearInterval(timer); timer = 0; }
  return { el, draw, stop };
}
