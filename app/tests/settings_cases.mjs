// Settings as pages with tabs, the "i" beside each name, and the software library. Above all: every control there was before
// the v82 redesign (settings_baseline.json) is still there. Run by run_browser_cases.mjs in the open app (/web/?demo).
import { inventory, IDS } from "./settings_inventory.mjs";

const wait = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(f, ms = 3000) {
  for (const t0 = Date.now(); Date.now() - t0 < ms; await wait(20)) { const v = f(); if (v) return v; }
  return null;
}
const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const shown = (e) => !!e && e.getClientRects().length > 0;

export async function runCases() {
  const fails = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}${got === undefined ? "" : `: got ${JSON.stringify(got)}`}`); };
  const S = await import("/web/js/settings.js");
  const H = await import("/web/js/help.js");
  const T = await import("/web/js/helptexts.js");
  const L = await import("/web/js/modelpage/software.js");

  // ---- nothing lost (from a new chat: one with condensing off rightly hides its options)
  document.getElementById("new-chat").click();
  await wait(100);
  const before = await (await fetch("/tests/settings_baseline.json", { cache: "no-store" })).json();
  const now = await inventory(S);
  const all = Object.values(now).flat();
  for (const [id, names] of Object.entries(before)) for (const name of names) {
    // the page it was on, or (when it moved) any other
    if (!now[id].some((x) => x.startsWith(name)) && !all.some((x) => x.startsWith(name))) ok(`lost from ${id}`, false, name);
  }

  // ---- overview, page, tabs, back
  S.toggleDrawer(true);
  await wait(100);
  const heads = $$("#drawer-body .sg-over .sg-head");
  ok("the overview lists every page", heads.length === IDS.length + 1, heads.length);
  $("#sg-h-chat").click();
  ok("a click opens the page", $(".sg-name")?.textContent.startsWith("This chat") && !$(".sg-over"));
  const tabs = $$(".sg-tabs button");
  ok("its parts are tabs", tabs.length === 3, tabs.map((t) => t.textContent));
  tabs[2].click();
  ok("one part shows at a time", $$("#sg-chat .sect").filter(shown).length === 1 && shown($("#sg-chat [data-condense]")));
  S.refreshDrawer();
  ok("the tab stays through a redraw", $$(".sg-tabs button")[2].getAttribute("aria-selected") === "true");
  ok("Escape goes back one step", S.settingsEsc() === true && !!$(".sg-over"));
  ok("the focus is back on that line", document.activeElement?.id === "sg-h-chat", document.activeElement?.id);

  // ---- search still looks through all pages
  const box = $("#sg-search");
  box.value = "temperature";
  box.dispatchEvent(new Event("input", { bubbles: true }));
  await wait(250);
  ok("search finds it on another page", $$("#drawer-body input[type=range]").some((x) => /Temperature/.test(x.getAttribute("aria-label") || x.closest(".field").textContent) && shown(x)) && $$("#drawer-body .sg-group").filter(shown).length < 6);
  $$("#drawer-body .sg-group").filter(shown)[0]?.querySelector(".sg-head").click();
  ok("a result's heading opens its page", !!$(".sg-page") && box.value === "");

  // ---- the "i"
  S.openSettingsGroup("chat");
  $(".sg-tabs button").click();
  const i = await until(() => $$("#sg-chat .help").find((b) => /Temperature/.test(b.getAttribute("aria-label"))));
  ok("Temperature has an i", !!i);
  if (i) {
    i.click();
    const pop = $("#help-pop");
    ok("a tap opens it", shown(pop) && /Example/.test(pop.textContent) && i.getAttribute("aria-expanded") === "true");
    const r = pop.getBoundingClientRect();
    ok("it stays on the screen", r.left >= 0 && r.right <= innerWidth && r.bottom <= innerHeight + 1, [r.left, r.right, r.bottom]);
    S.refreshDrawer();
    await wait(60);
    ok("it survives a redraw", shown(pop));
    ok("Escape closes only the help", S.settingsEsc() === true && !shown(pop) && !!$(".sg-page"));
  }
  // every name of a setting is explained
  const missing = new Set();
  for (const id of ["software", ...IDS]) {
    S.openSettingsGroup(id);
    await wait(500);
    for (const el of $$(`#sg-${id} .field > label, #sg-${id} .field > .lab`)) {
      if (/\.gguf/.test(el.textContent)) continue; // a file's own name
      const words = [...el.childNodes].filter((n) => !n.matches?.(".help,output,small,button")).map((n) => n.textContent).join(" ").trim();
      if (words && !el.querySelector(".help")) missing.add(`${id}: ${words}`);
    }
    ok(`${id} hides no warning`, !$$(`#sg-${id} .folded`).some((p) => p.matches("[role],.bad,.warn,.err")));
  }
  ok("every setting is explained", missing.size === 0, [...missing]);
  ok("no empty explanation", Object.entries(T.HELP).every(([k, v]) => v.length === 2 && (v[0].length > 15 || v[0] === "") && k === k.toLowerCase()));
  const p = (cls, text, kid) => { const e = document.createElement("p"); e.className = `hint ${cls}`; e.textContent = text; if (kid) e.append(document.createElement(kid)); return e; };
  const long = "This is a plain explanation that goes on for long enough to be put behind the little button beside the name. ";
  ok("a long explanation folds", H.foldable(p("", long)));
  ok("a short one, a warning or one with a button doesn't", !H.foldable(p("", "Short.")) && !H.foldable(p("bad", long)) && !H.foldable(p("", long, "button")));

  // ---- the software library
  S.openSettingsGroup("software");
  await until(() => $(".sw-item"));
  const cad = $$(".sw-fn").find((x) => /CAD/.test(x.textContent));
  cad.querySelector(".sw-main").click();
  await wait(60);
  const need = $$(".sw-item[data-need=true]").map((x) => $("b", x).textContent);
  ok("a function marks what it needs", ["Docker Desktop", "Isolated browser", "CAD tools"].every((n) => need.includes(n)), need);
  const pieces = [{ name: "docker", needs: [], installed: false }, { name: "browser", needs: ["docker"], installed: true }, { name: "cad", needs: ["docker", "browser"], installed: false }];
  ok("what a piece needs comes along, once and only if missing", L.withNeeds(["cad"], pieces).join() === "docker,cad", L.withNeeds(["cad"], pieces));
  S.toggleDrawer(false);
  return fails;
}
