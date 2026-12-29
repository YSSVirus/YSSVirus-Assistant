// Settings drawer (profile, this chat, fine-tunes, server, history, connection, appearance, about)
// and the live stats popover.
import { $, h, icon, toast, ask, download, copyText, place, trapFocus, fmtNum, fmtDur } from "./ui.js";
import { initAccount, loadAccount, accountSect, peopleSect, linkMaker } from "./account.js";
import { modeOf } from "./perms.js";
import { initModels, profileSect, modelsSect, modelsSummary, loadConfig } from "./settings/models.js";
import { initToolsMgr, builtinSect, mySect, toolsSummary, loadToolsPage } from "./settings/toolsmgr.js";
import { initLiveSettings, liveSect, programSect } from "./settings/livebrowser.js";
import { initChains, chainSects, chainsSummary, loadChains } from "./settings/chains.js";
import { initMemory, memorySect } from "./memory.js";
import { initProjects, projectsSect } from "./projects.js";
import { initWords, wordsSect, wordsSummary } from "./words.js";
import { KINDS, START_AT, KEEPS, kindOn, startShare, keepOf } from "./condense.js";
import { initNotify, notifySect } from "./notify.js";
import { appSect, inApp } from "./native.js";
import { initCalendar, calendarSect, calendarSummary } from "./calendar.js";
import { initSchedules, schedulesSect, schedulesSummary } from "./schedules.js";
import { initGmail, gmailSect, gmailSummary } from "./gmail.js";
import { voiceSect, voiceSummary } from "./voice.js";
import { initResources, resourcesSect, idleNote } from "./settings/resources.js";
import { libraryView, librarySummary } from "./modelpage/software.js";
import { watchHelp, hideHelp } from "./help.js";
import { openTemplates } from "./templates.js";


let app;
let releaseTrap = null;
let statsTimer = 0;

export function initSettings(ctx) {
  app = ctx;
  initAccount(ctx, () => refreshDrawer());
  const sub = { app: ctx, sect, hint, refresh: () => refreshDrawer(), setupProgress: (job) => setupProgress(job) };
  initModels(sub);
  initToolsMgr(sub);
  initLiveSettings(sub);
  initChains(sub);
  initMemory(ctx, () => refreshDrawer());
  initProjects(ctx, () => refreshDrawer());
  initWords(ctx, () => refreshDrawer());
  app.openLanguages = () => openSettingsGroup("languages");
  initResources(ctx, () => refreshDrawer());
  initNotify(ctx, () => refreshDrawer());
  initCalendar(ctx, () => refreshDrawer());
  initSchedules(ctx, () => refreshDrawer());
  initGmail(ctx, () => refreshDrawer());
  app.openMemory = () => {
    openSettingsGroup("memory", "memory-sect");
  };
  $("#settings-btn").onclick = () => toggleDrawer();
  app.openToolsLog = async (withLog = true) => {
    const id = withLog ? "history" : "tools";
    openSettingsGroup(id);
    if (withLog) { Object.assign(actLog, { open: true, kind: "tool" }); await loadActivity(); }
    showPart(withLog ? "activity-sect" : "tools-sect");
  };
  $("#drawer-close").onclick = () => toggleDrawer(false);
  $("#drawer-size").onclick = () => setSize(SIZES[(SIZES.indexOf(size()) + 1) % SIZES.length]);
  const search = $("#sg-search");
  search.addEventListener("input", () => { query = search.value; renderDrawer(); });
  search.addEventListener("keydown", (e) => { if (e.key === "Escape" && query) { e.preventDefault(); e.stopPropagation(); settingsEsc(); } });
  watchHelp($("#drawer-body"), "settings");
  applySize();
  let rz = 0; // full page needs a wide window: redraw when it's resized across that line
  addEventListener("resize", () => { clearTimeout(rz); rz = setTimeout(refreshDrawer, 150); });
  $("#stats-btn").onclick = (e) => { e.stopPropagation(); toggleStats(); };
  document.addEventListener("pointerdown", (e) => {
    const st = $("#stats");
    if (!st.hidden && !st.contains(e.target) && !$("#stats-btn").contains(e.target)) toggleStats(false);
  });
}

// ---------------------------------------------------------------- drawer

export const drawerOpen = () => $("#app").dataset.drawer === "open";

/** Open Settings on one page (e.g. "voice" from the mic button's menu), at one part of it if wanted (an element's id). */
export function openSettingsGroup(id, part) {
  toggleDrawer(true);
  query = "";
  $("#sg-search").value = "";
  page = id;
  renderDrawer(true);
  if (part) showPart(part);
}

export function toggleDrawer(open = !drawerOpen()) {
  const d = $("#drawer");
  $("#app").dataset.drawer = open ? "open" : "closed";
  d.hidden = !open;
  if (open) {
    loadServer();
    loadAccount();
    loadConfig(true);
    loadToolsPage(true);
    loadChains(true);
    applySize();
    renderDrawer();
    if (innerWidth < 1280) { $("#scrim").hidden = false; }
    releaseTrap = innerWidth < 1280 ? trapFocus(d) : null;
    $("#drawer-close").focus();
  } else {
    page = ""; // every visit starts with the overview
    tabs = {};
    hideHelp();
    if (!$("#app").dataset.mobileSb || $("#app").dataset.mobileSb !== "open") $("#scrim").hidden = true;
    releaseTrap?.();
    releaseTrap = null;
  }
}

/** Re-render if open (cheap; called after status / chat changes). */
export function refreshDrawer() {
  if (drawerOpen()) renderDrawer();
}

export const sect = (title, ...kids) => h("section.sect", {}, h("h3", {}, title), ...kids);
const hint = (t) => h("p.hint", {}, t);

function seg(options, value, onPick, label) {
  return h("div.seg", { role: "group", "aria-label": label }, options.map(([v, text]) =>
    h("button", { type: "button", "aria-pressed": String(v === value), onclick: () => onPick(v) }, text)));
}

function slider({ label, min, max, step, value, onInput, fmt = (v) => v }) {
  const out = h("output", {}, fmt(value));
  const id = "f-" + label.replace(/\W+/g, "-").toLowerCase();
  const inp = h("input", { type: "range", id, min, max, step, value });
  inp.addEventListener("input", () => { out.textContent = fmt(+inp.value); onInput(+inp.value, false); });
  inp.addEventListener("change", () => onInput(+inp.value, true));
  return h("div.field", {}, h("label", { for: id }, label, out), inp);
}

// ---------------------------------------------------------------- pages, search, expand

// The search box filters rows across all pages; the expand button cycles the drawer between normal, wide and full page
// (prefs.settingsSize). Long explanations stand behind the "i" beside each name (help.js).
const GROUPS = [
  { id: "models", title: "Models & profiles", icon: "i-chip", keys: "model profile load gguf hugging face download context gpu quant lora fine-tune adapter reload",
    sects: () => [profileSect, modelsSect, loraSect], summary: () => modelsSummary() },
  { id: "chat", title: "This chat", icon: "i-sliders", keys: "system prompt temperature top-p length thinking condense long memory files actions word for word",
    sects: () => [() => chatSect(0), () => chatSect(1), () => chatSect(2)], summary: () => {
      const s = app.chat?.settings;
      return s ? `Temperature ${(s.temperature ?? 0.7).toFixed(2)} · Top-p ${(s.top_p ?? 0.9).toFixed(2)}${s.system ? " · own system prompt" : ""}` : "";
    } },
  { id: "tools", title: "Tools", icon: "i-tool", keys: "tool permission folder access shared web sandbox docker command powershell custom my tools never ask live browser",
    sects: () => [toolsSect, liveSect, programSect, builtinSect, mySect], summary: () => toolsSummary() },
  { id: "software", title: "Software library", icon: "i-download", keys: "software library install docker browser node cad ghidra video voice extra tools functions enable download models",
    sects: () => [softwareSect], summary: () => librarySummary() },
  { id: "chains", title: "Chains and helpers", icon: "i-wrap", keys: "chain steps plan code security check other ai call ask model improve prompt helper rewrite",
    sects: () => chainSects(), summary: () => chainsSummary() },
  { id: "schedules", title: "Schedules", icon: "i-refresh", keys: "schedule timer every daily repeat run later automatic pause cron",
    sects: () => [() => schedulesSect(sect, hint)], summary: () => schedulesSummary() },
  { id: "gmail", title: "Gmail", icon: "i-share", keys: "gmail email mail google inbox draft send connect",
    sects: () => [() => gmailSect(sect, hint)], summary: () => gmailSummary() },
  { id: "server", title: "Server & sharing", icon: "i-server", keys: "server memory unload idle share phone qr network runs on pc shortcuts shut down connection address resources full balanced light auto gpu graphics cores threads priority games",
    sects: () => [serverSect, shareSect, () => resourcesSect(sect, hint), connSect], summary: () => {
      const runs = serverInfo?.choices?.current && serverInfo.choices.current !== "local" ? "Another PC runs the AI" : "This PC runs the AI";
      return `${runs}${serverInfo?.sharing ? " · shared on the network" : ""}`;
    } },
  { id: "people", title: "People & account", icon: "i-lock", keys: "account password two-step people users sign-in link",
    sects: () => [() => accountSect(sect, hint), () => peopleSect(sect, hint)], summary: () => app.status?.auth?.user?.name || "" },
  { id: "history", title: "History & logs", icon: "i-download", keys: "history chats save export delete log activity conversation",
    sects: () => [historySect, activitySect], summary: () => (!app.store ? "" : app.store.mode === "server" ? "Chats saved on the server" : "Chats on this device only") },
  { id: "memory", title: "Memory", icon: "i-brain", keys: "memory remember forget past chats index long-term",
    sects: () => [() => memorySect(sect, hint), () => projectsSect(sect, hint)], summary: () => "What the assistant remembers from past chats" },
  { id: "languages", title: "Languages", icon: "i-book", keys: "language translate translation translator words glossary dictionary dialect import list rule",
    sects: () => [() => wordsSect(sect, hint)], summary: () => wordsSummary() },
  { id: "voice", title: "Voice", icon: "i-mic", keys: "voice talk speak speech microphone mic read aloud dictate whisper conversation hands-free listen",
    sects: () => [() => voiceSect(sect, hint)], summary: () => voiceSummary() },
  { id: "notify", title: "Phone notifications", icon: "i-bolt", keys: "phone notification notify ping push ntfy finished done answer ready alert",
    sects: () => [() => appSect(sect, hint), () => notifySect(sect, hint)],
    summary: () => (inApp() ? "This phone app · switch server · notifications" : "A ping on your phone when an answer is ready") },
  { id: "calendar", title: "Google Calendar", icon: "i-lock", keys: "google calendar events connect oauth schedule meeting",
    sects: () => [() => calendarSect(sect, hint)], summary: () => calendarSummary() },
  { id: "look", title: "Appearance", icon: "i-sun", keys: "theme dark light text size density compact chat look style bubbles signal line",
    sects: () => [lookSect], summary: () => `${app.prefs.theme || "system"} theme · ${{ s: "small", m: "medium", l: "large" }[app.prefs.size || "m"]} text` },
  { id: "about", title: "About", icon: "i-info", keys: "version engine keyboard shortcuts",
    sects: () => [aboutSect], summary: () => `${app.status?.version || ""}`.trim() },
];
// Settings opens on the overview: one line per page. A click opens that page; its sections are tabs, one shown at a time.
let page = "";          // the open page's id, "" = the overview
let tabs = {};          // page id -> the title of the section shown on it, for this visit
const SIZES = ["normal", "wide", "full"];
const SIZE_WORDS = { normal: "Widen settings", wide: "Settings full page", full: "Back to the side panel" };
let query = "";

function openPage(id, tab) {
  if (id && tab) tabs[id] = tab;
  if (page !== id) { page = id; renderDrawer(true); $(id ? ".sg-back" : `#sg-h-${last}`)?.focus({ preventScroll: true }); } else renderDrawer();
}
let last = "";          // the page left last: the overview puts the focus back there
/** Bring one element into view: its page is open already; the tab it is on becomes the one shown. */
function showPart(id) {
  const s = document.getElementById(id)?.closest(".sect");
  if (s && s.hidden) { tabs[page] = titleOf(s); renderDrawer(); }
  requestAnimationFrame(() => document.getElementById(id)?.scrollIntoView({ block: "nearest" }));
}
const titleOf = (s) => (s.querySelector("h3")?.textContent || "").trim();
const size = () => (SIZES.includes(app.prefs.settingsSize) ? app.prefs.settingsSize : "normal");

function applySize() {
  const s = size();
  $("#app").dataset.drawerSize = s;
  const b = $("#drawer-size");
  if (b) { b.title = SIZE_WORDS[s]; b.setAttribute("aria-label", SIZE_WORDS[s]); b.dataset.size = s; }
}
function setSize(s) { app.setPref("settingsSize", s); applySize(); renderDrawer(); }

/** Esc inside Settings: clear the search first, then step the size down; false = close the drawer. */
export function settingsEsc() {
  if (hideHelp()) return true;
  if (query) { query = ""; $("#sg-search").value = ""; renderDrawer(); return true; }
  if (page) { last = page; openPage(""); return true; }
  if (size() !== "normal") { setSize(size() === "full" ? "wide" : "normal"); return true; }
  return false;
}

export function focusSettingsSearch() { $("#sg-search")?.focus(); }

const norm = (s) => (s || "").toLowerCase();
const textOf = (el) => norm(el.textContent + " " + [...el.querySelectorAll("[aria-label],[placeholder],[title]")]
  .map((x) => `${x.getAttribute("aria-label") || ""} ${x.getAttribute("placeholder") || ""} ${x.getAttribute("title") || ""}`).join(" "));

/** Hide what doesn't match; returns how many rows matched. Whole sections stay when their title matches. */
function filterGroup(g, el, words) {
  const sects = [...el.querySelectorAll(".sg-body > .sect")];
  let hits = 0;
  for (const s of sects) {
    const title = norm(s.querySelector("h3")?.textContent);
    if (words.every((w) => title.includes(w))) { hits++; continue; }
    let any = false;
    for (const row of s.children) {
      if (row.tagName === "H3") continue;
      const hit = words.every((w) => textOf(row).includes(w));
      if (hit && row.tagName === "UL") { // a list: keep only the items that match
        for (const li of row.children) li.classList.toggle("sg-miss", !words.every((w) => textOf(li).includes(w)));
      }
      row.classList.toggle("sg-miss", !hit);
      row.classList.toggle("sg-hit", hit);
      any ||= hit;
      if (hit) hits++;
    }
    s.hidden = !any;
  }
  // nothing inside matched, but the group's name or keywords do ("gpu" → Models): show the whole group
  if (!hits && words.every((w) => norm(`${g.title} ${g.keys}`).includes(w))) {
    for (const s of sects) { s.hidden = false; for (const r of s.querySelectorAll(".sg-miss,.sg-hit")) r.classList.remove("sg-miss", "sg-hit"); }
    hits = sects.length;
  }
  return hits;
}

function renderDrawer(fresh = false) {
  const body = $("#drawer-body");
  const keep = fresh === true ? 0 : (body.querySelector(".sg-main") || body).scrollTop;
  const active = document.activeElement?.id;
  // one section that can't draw (e.g. no chat open while the chosen PC is off) must not blank the rest
  const safe = (f) => { try { return f(); } catch (x) { console.error(x); return null; } };
  const words = norm(query).split(/\s+/).filter(Boolean);
  const wide = size() !== "normal" && innerWidth >= 1024;
  const summary = (g) => safe(g.summary) || "";
  const g = GROUPS.find((x) => x.id === page);
  let list;
  if (words.length) {
    let total = 0;
    list = GROUPS.map((x) => {
      const el = h("section.sg-group", { id: `sg-${x.id}` },
        h("button.sg-head", { type: "button", id: `sg-h-${x.id}`, onclick: () => { query = ""; $("#sg-search").value = ""; openPage(x.id); } },
          icon(x.icon, "sg-ico"), h("span.sg-title", {}, x.title), icon("i-right", "sg-chev")),
        h("div.sg-body", {}, x.sects().map(safe).filter(Boolean)));
      const n = filterGroup(x, el, words);
      el.hidden = n === 0;
      total += n;
      return el;
    });
    if (!total) list.push(h("p.sg-none", { role: "status" }, `No settings match "${query}".`));
  } else if (g) {
    const sects = g.sects().map(safe).filter(Boolean);
    const titles = sects.map(titleOf);
    const now = Math.max(0, titles.indexOf(tabs[g.id]));
    sects.forEach((s, i) => { s.hidden = i !== now; });
    // a page with one part of the same name says it once
    if (titles.length === 1 && norm(titles[0]) === norm(g.title)) sects[0].querySelector("h3").hidden = true;
    list = [h("section.sg-page", { id: `sg-${g.id}`, dataset: { one: String(sects.length < 2) } },
      h("header.sg-frame.sg-top", {}, h("button.icon-btn.sg-back", { type: "button", "aria-label": "Back to all settings", title: "All settings", onclick: () => { last = page; openPage(""); } }, icon("i-left")),
        icon(g.icon, "sg-ico"), h("div", {}, h("h3.sg-name", {}, g.title), summary(g) ? h("p.sg-sum", {}, summary(g)) : null)),
      sects.length > 1 ? h("div.sg-frame.sg-tabs", { role: "tablist", "aria-label": g.title }, titles.map((x, i) => h("button", { type: "button", role: "tab", id: `sg-t-${g.id}-${i}`,
        "aria-selected": String(i === now), onclick: () => { tabs[g.id] = x; renderDrawer(true); } }, x))) : null,
      h("div.sg-body", {}, sects))];
  } else {
    list = [h("div.sg-over", {}, GROUPS.map((x) => h("button.sg-head", { type: "button", id: `sg-h-${x.id}`, onclick: () => openPage(x.id) },
      icon(x.icon, "sg-ico"), h("span.sg-title", {}, x.title), h("span.sg-sum", {}, summary(x)), icon("i-right", "sg-chev"))))];
  }
  if (wide && (g || words.length)) {
    const nav = h("nav.sg-frame.sg-index", { "aria-label": "Settings pages" }, GROUPS.map((x) => h("button", { type: "button", "aria-current": String(!words.length && x.id === page),
      onclick: () => { query = ""; $("#sg-search").value = ""; openPage(x.id); } }, icon(x.icon), h("span", {}, x.title))));
    body.replaceChildren(nav, h("div.sg-main", {}, h("div.sg-inner", {}, list)));
  } else body.replaceChildren(...list);
  body.dataset.split = String(wide && !!(g || words.length));
  (body.querySelector(".sg-main") || body).scrollTop = keep;
  if (active && body.querySelector("#" + CSS.escape(active))) body.querySelector("#" + CSS.escape(active)).focus({ preventScroll: true });
}

const softwareSect = () => (app.status?.auth?.user && app.status.auth.user.role !== "admin" ? null
  : sect("Software library", libraryView(app, refreshDrawer, size() !== "normal" && innerWidth >= 1024)));

/** This chat, in three parts: how it answers, how it thinks, what happens when it gets long. */
function chatSect(part) {
  const c = app.chat;
  if (!c) return null; // no chat open yet (e.g. the chosen PC is offline): the rest of Settings still works
  const s = c.settings;
  const prof = app.profiles?.profiles?.[c.profile || app.status?.engine?.profile] || {};
  const sys = h("textarea", { id: "f-system", "aria-label": "System prompt", spellcheck: "false" });
  sys.value = s.system || "";
  sys.addEventListener("input", () => { s.system = sys.value; app.chatSettingsChanged(false); });
  sys.addEventListener("change", () => app.chatSettingsChanged(true));
  const maxOpts = [[0, "Auto"], [512, "512"], [2048, "2k"], [8192, "8k"]];
  const own = "These settings belong to this chat. New chats start from the profile's defaults, and from your choice for long chats (kept on this device).";
  if (part === 0) return sect("How it answers",
    h("div.field", {}, h("div.lab", {}, h("label", { for: "f-system" }, "System prompt"),
      h("button.btn.small", { type: "button", id: "f-system-tpl", onclick: () => openTemplates(app, { pick: (text) => { s.system = text; app.chatSettingsChanged(true); renderDrawer(); } }) }, "Templates"),
      h("button.btn.small", { type: "button", onclick: () => { s.system = prof.system || ""; app.chatSettingsChanged(true); renderDrawer(); } }, "Reset")), sys),
    slider({ label: "Temperature", min: 0, max: 1.5, step: 0.05, value: s.temperature ?? 0.7, fmt: (v) => v.toFixed(2),
      onInput: (v, done) => { s.temperature = v; app.chatSettingsChanged(done); } }),
    slider({ label: "Top-p", min: 0.05, max: 1, step: 0.05, value: s.top_p ?? 0.9, fmt: (v) => v.toFixed(2),
      onInput: (v, done) => { s.top_p = v; app.chatSettingsChanged(done); } }),
    h("div.field", {}, h("div.lab", {}, "Max answer length"),
      seg(maxOpts, s.max_tokens || 0, (v) => { s.max_tokens = v || undefined; app.chatSettingsChanged(true); renderDrawer(); }, "Max answer length")),
    hint(own));
  if (part === 1) return sect("Thinking",
    h("div.field", {}, h("div.lab", {}, "Thinking"),
      seg([["show", "Show"], ["collapse", "Collapse"], ["hide", "Hide"]], s.reasoning || "collapse",
        (v) => { s.reasoning = v; app.chatSettingsChanged(true); app.rerender(); renderDrawer(); }, "Thinking display")),
    h("div.field", {}, h("div.lab", {}, "How much it thinks"),
      seg([["full", "Always full"], ["auto", "Auto"], ["short", "Short"]], s.think || "full",
        (v) => { s.think = v === "full" ? undefined : v; app.chatSettingsChanged(true); renderDrawer(); }, "How much it thinks"),
      hint("Auto asks it to think briefly before plain reading and searching, and carefully when planning, reviewing or fixing. It is a request to the AI, not a hard limit. Applies from the next message.")),
    h("div.field", {}, h("div.lab", {}, "Try its work before finishing"),
      seg([["on", "On"], ["off", "Off"]], s.check === "off" ? "off" : "on",
        (v) => { s.check = v === "off" ? "off" : undefined; app.chatSettingsChanged(true); renderDrawer(); }, "Try its work before finishing"),
      hint("When it changed code and is about to finish without running it, the app asks it once to try it first.")));
  return sect("Long chats and memory",
    h("div.field", {}, h("div.lab", {}, "When the chat gets long"),
      seg([["on", "Condense"], ["off", "Drop oldest"]], s.compact === false ? "off" : "on",
        (v) => { s.compact = v === "on"; app.chatSettingsChanged(true); app.updateCtx(); renderDrawer(); }, "When the chat gets long"),
      ...(s.compact === false ? [] : [
        h("p.hint", {}, "Near the model's memory limit these are shortened for the model, oldest first. The originals always stay in the chat, and you can open, correct or restore each one."),
        KINDS.map((k) => h("label.check", {}, h("input", { type: "checkbox", checked: kindOn(s, k.id), dataset: { condense: k.id },
          onchange: (e) => { app.setCondenseKind(k.id, e.target.checked); renderDrawer(); } }),
        h("span", {}, k.label, h("small", {}, k.id !== "mine" ? k.hint || ""
          : kindOn(s, "mine") ? "Your older messages are shortened too. Notes you sent while it worked stay word for word." : "Off: goes to the model word for word, and so do notes you send while it works.")))),
        h("div.lab.condense-lab", {}, "Start when the chat is"),
        seg(START_AT.map((n) => [n, `${n}% full`]), Math.round(startShare(s) * 100), (v) => { s.condenseAt = v; app.chatSettingsChanged(true); renderDrawer(); }, "Start when the chat is"),
        h("div.lab.condense-lab", {}, "Newest work kept in full"),
        seg([["little", "A little"], ["normal", "Normal"], ["more", "More"]], KEEPS[s.condenseKeep] ? s.condenseKeep : "normal",
          (v) => { s.condenseKeep = v; app.chatSettingsChanged(true); renderDrawer(); }, "Newest work kept in full"),
        hint(`Now: the last ${keepOf(s).msgs} messages, and the last ${keepOf(s).rounds === 1 ? "round" : `${keepOf(s).rounds} rounds`} of actions of an answer.`)]),
      h("div.row.condense-btns", {},
        h("button.btn.small", { type: "button", disabled: !app.status?.engine || app.status.engine.state !== "ready" || app.isBusy?.(),
          onclick: () => app.compactNow() }, "Condense now"),
        h("button.btn.small", { type: "button", disabled: app.condenseIsDefault(), onclick: () => { app.setCondenseDefault(true); renderDrawer(); } },
          app.condenseIsDefault() ? "New chats start like this" : "Use this for new chats"),
        app.prefs.condense ? h("button.btn.small", { type: "button", onclick: () => { app.setCondenseDefault(false); renderDrawer(); } }, "Reset new chats") : null)),
    h("div.field", {}, h("div.lab", {}, "Recall from memory"),
      seg([["on", "On"], ["off", "Off"]], s.recall === false ? "off" : "on",
        (v) => { s.recall = v === "on"; app.chatSettingsChanged(true); renderDrawer(); }, "Recall from memory")));
}

function loraSect() {
  const list = app.loras;
  if (!list) return sect("Fine-tunes (LoRA)", hint(app.status?.engine?.state === "ready" ? "Loading…" : "Available once the model is loaded."));
  if (!list.length) return sect("Fine-tunes (LoRA)", hint("No fine-tunes loaded. Add adapters to a profile's loras list in config.toml (see README → Fine-tuning)."));
  if (!app.chat) return null;
  const s = app.chat.settings;
  return sect("Fine-tunes (LoRA)", ...list.map((a) => {
    const cur = s.loras?.find((x) => x.id === a.id)?.scale ?? a.scale;
    const name = (a.path || `adapter ${a.id}`).split(/[\\/]/).pop();
    return slider({ label: name, min: 0, max: 1, step: 0.05, value: cur, fmt: (v) => v.toFixed(2), onInput: (v, done) => {
      s.loras = list.map((x) => ({ id: x.id, scale: x.id === a.id ? v : (s.loras?.find((y) => y.id === x.id)?.scale ?? x.scale) }));
      app.chatSettingsChanged(done);
    } });
  }), hint("0 turns an adapter off. Applied to this chat's requests."));
}

// ---------------------------------------------------------------- server: memory, sharing, shut down

let serverInfo = null;
let serverBusy = false;

async function loadServer() {
  try { serverInfo = await app.api.server(); } catch (x) { serverInfo = { error: x.message }; }
  refreshDrawer();
}

const IDLE = [[0, "Never"], [15, "15 min"], [30, "30 min"], [60, "1 hour"]];

async function setShare(on) {
  if (serverBusy) return;
  const ok = await ask(on
    ? { title: "Use it from your phone and other devices?", ok: "Share on my network",
      text: "Devices on your home network can open the app after signing in with the server's password (one is created if there isn't one). If Windows asks about the firewall, allow Private networks only. Never forward the port on your router." }
    : { title: "Only this PC?", ok: "Stop sharing", text: "Phones and other PCs lose access straight away. Chats stay saved." });
  if (!ok) return;
  serverBusy = true;
  try {
    await app.api.serverAction({ action: "share", on });
    await new Promise((r) => setTimeout(r, 900)); // the server re-listens on the new address
    await app.pollStatus();
    await loadServer();
    toast(on ? "Shared on your network. Scan the code with your phone." : "Only this PC can use the assistant now.");
  } catch (x) {
    toast(`Couldn't change sharing: ${x.message}`, { error: true });
  } finally { serverBusy = false; refreshDrawer(); }
}

// "AI runs on": this PC, or a PC on the home network that shares the assistant
// (found by searching the network, or added by address). This PC's gateway relays to it.
let addingServer = false;
let pendingServer = null; // a found PC that needs its password before the first use
let lan = { found: null, scanning: false, at: 0 };
const drafts = {}; // what's typed survives the drawer re-rendering on every status poll
const draftInput = (props) => h("input", { ...props, value: drafts[props.id] || "", oninput: (e) => { drafts[props.id] = e.target.value; } });

async function scanLan(force = false) {
  if (lan.scanning || (!force && Date.now() - lan.at < 60000)) return;
  lan.scanning = true;
  refreshDrawer();
  try {
    const r = await app.api.serverAction({ action: "scan" });
    lan.found = r.found || [];
  } catch { lan.found = lan.found || []; }
  lan.scanning = false;
  lan.at = Date.now();
  refreshDrawer();
}

async function useServer(body, okText) {
  if (serverBusy) return false;
  serverBusy = true;
  refreshDrawer();
  try {
    await app.api.serverAction({ action: "use", ...body });
    await new Promise((r) => setTimeout(r, 400)); // sharing may have turned off: the server re-listens
    addingServer = false;
    pendingServer = null;
    for (const k of Object.keys(drafts)) delete drafts[k];
    await app.pollStatus();
    toast(okText);
    return true;
  } catch (x) {
    toast(x.message, { error: true });
    return false;
  } finally {
    serverBusy = false;
    await loadServer();
  }
}

const hostOf = (url) => { try { const u = new URL(url); return u.port === "8080" ? u.hostname : u.host; } catch { return url; } };

let remoteTicket = null; // that PC asked for its two-step code: {server, ticket}

/** Sign in to another PC with its username and password (and code). It hands this PC a sign-in token,
 * kept in data/servers.json, so switching later needs nothing typed. A pasted sign-in link works too. */
function signInFields(target, onCancel, extra = () => ({})) {
  if (remoteTicket && remoteTicket.server === target.url) {
    const code = draftInput({ type: "text", id: "f-server-code", inputmode: "numeric", autocomplete: "one-time-code", maxlength: 11, placeholder: "123456" });
    const go = async () => {
      if (!code.value.trim()) return code.focus();
      const ok = await connectTo({ server: target.url, name: target.name, ticket: remoteTicket.ticket, code: code.value.trim(), ...extra() });
      if (ok) remoteTicket = null;
    };
    code.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
    return [h("div.field", {}, h("label", { for: "f-server-code" }, `Code from your authenticator app for ${target.name}`), code),
      h("div.row", {}, h("button.btn.small.primary", { type: "button", id: "server-code-go", disabled: serverBusy, onclick: go }, "Verify"),
        h("button.btn.small", { type: "button", onclick: () => { remoteTicket = null; onCancel(); } }, "Cancel"))];
  }
  const user = draftInput({ type: "text", id: "f-server-user", autocomplete: "off", autocapitalize: "none", spellcheck: "false", placeholder: "Username on that PC" });
  const pw = draftInput({ type: "password", id: "f-server-pw", autocomplete: "off", placeholder: "Password" });
  const go = async () => {
    const link = (user.value.match(/#(?:.*&)?token=([^&]+)/) || pw.value.match(/#(?:.*&)?token=([^&]+)/));
    if (link) return connectTo({ server: target.url, name: target.name, token: decodeURIComponent(link[1]), ...extra() });
    if (/#(?:.*&)?token=/.test(extra().server || "")) return connectTo({ server: target.url, name: target.name, ...extra() }); // a pasted link
    if (!user.value.trim()) return user.focus();
    if (!pw.value) return pw.focus();
    await connectTo({ server: target.url, name: target.name, username: user.value.trim(), password: pw.value, ...extra() });
  };
  for (const el of [user, pw]) el.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
  return [h("div.field", {}, h("label", { for: "f-server-user" }, `Username on ${target.name}`), user),
    h("div.field", {}, h("label", { for: "f-server-pw" }, "Password"), pw),
    hint("The account on that PC. Only needed the first time: this PC remembers the sign-in."),
    h("div.row", {}, h("button.btn.small.primary", { type: "button", id: "server-pw-go", disabled: serverBusy, onclick: go }, "Connect"),
      h("button.btn.small", { type: "button", onclick: onCancel }, "Cancel"))];
}

async function connectTo(body) {
  if (serverBusy) return false;
  serverBusy = true;
  refreshDrawer();
  let r;
  try {
    r = await app.api.serverAction({ action: "use", ...body });
  } catch (x) {
    toast(x.message, { error: true });
    return false;
  } finally {
    serverBusy = false;
    refreshDrawer();
  }
  if (r?.mfa) { remoteTicket = { server: body.server, ticket: r.ticket }; delete drafts["f-server-code"]; refreshDrawer(); return false; }
  delete drafts["f-server-pw"];
  return useServerDone(body.name);
}

async function useServerDone(name) {
  await new Promise((res) => setTimeout(res, 400)); // sharing may have turned off: the server re-listens
  addingServer = false;
  pendingServer = null;
  for (const k of Object.keys(drafts)) delete drafts[k];
  await app.pollStatus();
  toast(`${name || "That PC"} runs the AI now.`);
  await loadServer();
  return true;
}

function passwordForm(target) {
  return signInFields(target, () => { pendingServer = null; refreshDrawer(); });
}

// ---------------------------------------------------------------- set up this PC to run the AI

const hostSetup = { open: false, report: null, loading: false, error: "", model: "", dismissed: 0 };
let setupTimer = 0;

async function loadHost() {
  hostSetup.loading = true;
  hostSetup.error = "";
  refreshDrawer();
  try {
    hostSetup.report = await app.api.serverAction({ action: "host", sizes: true });
    hostSetup.model = hostSetup.model || hostSetup.report.suggested || hostSetup.report.default_model;
  } catch (x) { hostSetup.error = x.message; }
  hostSetup.loading = false;
  refreshDrawer();
}

const gb = (n) => (n == null ? "?" : n >= 100 ? `${Math.round(n)} GB` : `${n.toFixed(1)} GB`);
const STEP_WORDS = { check: "Getting ready…", engine: "Downloading the engine (llama.cpp)", model: "Downloading the model", done: "Done" };

function setupProgress(job) {
  const pct = job.total ? Math.min(100, (100 * job.done) / job.total) : 0;
  const left = job.rate > 0 && job.total ? (job.total - job.done) / 1e6 / job.rate : 0;
  const eta = left > 90 ? `about ${Math.round(left / 60)} min left` : left > 0 ? "less than 2 min left" : "";
  const what = job.phase === "verify" ? `Checking ${job.file} (can take a minute)`
    : job.phase === "repair" ? `Mending ${job.file} from the earlier copies` : STEP_WORDS[job.step] || job.step;
  return [
    h("p.setup-step", {}, what),
    h("progress", { max: 100, value: job.phase === "verify" ? undefined : pct, "aria-label": what }),
    job.phase === "download" && job.total ? hint(`${job.file}: ${gb(job.done / 1e9)} of ${gb(job.total / 1e9)} · ${job.rate} MB/s${eta ? ` · ${eta}` : ""}`) : null,
  ];
}

/** The engine can't start without Microsoft's Visual C++ runtime (a fresh Windows lacks it): where to get it. */
function vcRuntimeHint(url, then = "") {
  return h("p.hint.bad", {}, "The engine needs Microsoft's Visual C++ runtime, which this PC doesn't have yet. Install it from Microsoft (asks for administrator rights once): ",
    h("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, "vc_redist.x64.exe"), then ? `. ${then}` : "");
}

function setupPanel(info) {
  const job = info.setup;
  const running = job?.state === "running";
  clearTimeout(setupTimer);
  if (running) setupTimer = setTimeout(loadServer, 1000);
  const freshPc = info.choices?.current === "local" && info.host_ready === false;
  const failed = job && (job.state === "error" || job.state === "stopped") && hostSetup.dismissed !== job.started;
  // set up, but the engine can't start until the Visual C++ runtime is installed: stays until it is (or OK)
  const vcLeft = job?.state === "done" && job.vc_runtime_missing?.length > 0 && hostSetup.dismissed !== job.started;
  if (!hostSetup.open && !running && !failed && !freshPc && !vcLeft) return null;
  const kids = [h("h4", {}, "Set up this PC to run the AI")];
  if (running) {
    kids.push(...setupProgress(job),
      hint(`You can close Settings${info.choices?.current !== "local" ? " and keep chatting with the other PC" : ""} meanwhile. Stopping keeps what's downloaded: starting again picks up where it left off.`),
      h("div.row", {}, h("button.btn.small", { type: "button", onclick: async () => {
        try { await app.api.serverAction({ action: "setup_cancel" }); } catch (x) { toast(x.message, { error: true }); }
        loadServer();
      } }, icon("i-x"), "Stop")));
    return h("div.setup", {}, ...kids.filter(Boolean));
  }
  if (job?.state === "done") {
    const vc = job.vc_runtime_missing?.length > 0; // the engine can't start until it's installed
    kids.push(hint(vc ? `${job.model} is downloaded. One step is left before this PC can run it:`
      : job.profile ? `Ready: ${job.model} is downloaded and this PC runs the AI now (loading the ${job.profile} profile).`
      : `Ready: ${job.model} is downloaded.`),
    vc ? vcRuntimeHint(job.vc_runtime_url, "Then press Load model.") : null,
    h("div.row", {}, h("button.btn.small", { type: "button", onclick: () => { hostSetup.open = false; hostSetup.dismissed = job.started; refreshDrawer(); } }, "OK")));
    return h("div.setup", {}, ...kids.filter(Boolean));
  }
  if (job && (job.state === "error" || job.state === "stopped")) {
    kids.push(h("p.hint", { role: "status" }, job.state === "stopped" ? "Stopped. What was downloaded is kept." : `It didn't finish: ${job.error}`));
  }
  if (!hostSetup.open) {
    kids.push(hint(freshPc ? "This PC doesn't have the AI yet. Download it here, or pick another PC above that runs it." : ""),
      h("div.row", {},
        failed && !freshPc ? h("button.btn.small", { type: "button", onclick: () => { hostSetup.dismissed = job.started; refreshDrawer(); } }, "Dismiss") : null,
        h("button.btn.small.primary", { type: "button", onclick: () => { hostSetup.open = true; loadHost(); } },
          icon("i-download"), job ? "Try again" : "Set up this PC")));
    return h("div.setup", {}, ...kids.filter((k) => k && k.textContent !== ""));
  }
  const r = hostSetup.report;
  if (hostSetup.loading || !r) {
    kids.push(hint(hostSetup.error || "Checking this PC…"));
    if (hostSetup.error) kids.push(h("div.row", {}, h("button.btn.small", { type: "button", onclick: loadHost }, icon("i-refresh"), "Check again")));
    return h("div.setup", {}, ...kids);
  }
  const m = r.models.find((x) => x.name === hostSetup.model) || r.models[0];
  const tight = m.size_gb && r.disk_free_gb != null && m.size_gb > r.disk_free_gb;
  kids.push(h("dl.kv", {},
    h("dt", {}, "Memory"), h("dd", {}, r.ram_gb ? `${gb(r.ram_gb)} (${gb(r.ram_free_gb)} free now)` : "unknown"),
    h("dt", {}, "Graphics"), h("dd", {}, r.gpu || "no NVIDIA card found: runs on the CPU (slower)"),
    h("dt", {}, "Disk free"), h("dd", {}, `${gb(r.disk_free_gb)}`),
    h("dt", {}, "Engine"), h("dd", {}, r.engine ? "ready" : "will be downloaded (llama.cpp)")));
  const sel = h("select", { id: "f-setup-model", onchange: (ev) => { hostSetup.model = ev.target.value; refreshDrawer(); } },
    r.models.map((x) => h("option", { value: x.name, selected: x.name === m.name },
      `${x.name}${x.have ? " · downloaded" : x.size_gb ? ` · ${gb(x.size_gb)}` : ""}${x.name === (r.suggested || r.default_model) ? " (recommended for this PC)" : ""}`)));
  kids.push(h("div.field", {}, h("label", { for: "f-setup-model" }, "Model"), sel));
  if (m.note) kids.push(hint(m.note));
  if (m.name !== r.default_model) kids.push(hint(`Every AI that uses ${r.default_model} then uses ${m.name}. You can change that later under Settings → Models.`));
  if (r.vc_runtime_missing?.length) kids.push(vcRuntimeHint(r.vc_runtime_url));
  if (tight) kids.push(h("p.hint.bad", {}, `Not enough disk space: it needs ${gb(m.size_gb)}, and ${gb(r.disk_free_gb)} is free.`));
  else if (m.size_gb && r.ram_gb && m.size_gb > r.ram_gb * 0.9) kids.push(h("p.hint.bad", {}, `This model (${gb(m.size_gb)}) is bigger than this PC's memory: it will be very slow or won't load. Pick a smaller one.`));
  kids.push(hint(m.have && r.engine ? "Everything is already here: this PC can run it straight away."
    : "Big downloads take a while (tens of GB). It runs in the background, survives closing Settings, and resumes if stopped."));
  kids.push(h("div.row", {},
    h("button.btn.small", { type: "button", onclick: () => { hostSetup.open = false; refreshDrawer(); } }, "Cancel"),
    h("button.btn.small.primary", { type: "button", disabled: tight, onclick: async () => {
      try { await app.api.serverAction({ action: "setup", model: m.name, use: true, ...(m.name !== r.default_model ? { adapt: true } : {}) }); } catch (x) { return toast(x.message, { error: true }); }
      loadServer();
    } }, icon("i-download"), m.have && r.engine ? "Use this PC" : "Download and set up")));
  return h("div.setup", {}, ...kids);
}

function runsOnField(choices) {
  if (lan.found === null && !lan.scanning) scanLan();
  const saved = new Map(choices.servers.map((s) => [s.url, s]));
  const found = new Map((lan.found || []).map((f) => [f.url, f]));
  const entries = [...new Set([...saved.keys(), ...found.keys()])].map((url) => {
    const s = saved.get(url), f = found.get(url);
    return { url, name: s?.name || f?.name || hostOf(url), saved: !!s, here: !!f, password: f?.password ?? true };
  });
  const byUrl = new Map(entries.map((e) => [e.url, e]));
  const sel = h("select", { id: "f-runs-on", disabled: serverBusy, onchange: async () => {
    const v = sel.value;
    addingServer = v === "+add";
    pendingServer = null;
    if (addingServer) { refreshDrawer(); return $("#f-add-link")?.focus(); }
    const e = byUrl.get(v);
    if (e && !e.saved && e.password) { pendingServer = e; refreshDrawer(); return $("#f-server-pw")?.focus(); }
    if (v === "local" && serverInfo?.host_ready === false) { hostSetup.open = true; loadHost(); return; } // nothing to run yet
    if (!(await useServer({ server: v, name: e?.name }, v === "local" ? "This PC runs the AI now." : `${e?.name || hostOf(v)} runs the AI now.`))) refreshDrawer();
  } },
  h("option", { value: "local" }, "This PC (local)"),
  entries.length || lan.scanning ? h("optgroup", { label: "On your network" },
    entries.map((e) => h("option", { value: e.url }, `${e.name} · ${hostOf(e.url)}${e.saved && lan.found && !e.here ? " (not found now)" : ""}`)),
    lan.scanning ? h("option", { disabled: true, value: "" }, "Searching your network…") : null) : null,
  h("option", { value: "+add" }, "Add by address…"));
  sel.value = addingServer ? "+add" : pendingServer ? pendingServer.url : hostSetup.open ? "local" : choices.current;
  const kids = [h("div.field", {}, h("label", { for: "f-runs-on" }, "AI runs on"),
    h("div.runs-on-row", {}, sel, h("button.btn.small", { type: "button", id: "lan-scan", disabled: lan.scanning || serverBusy,
      title: "Search the network again", onclick: () => scanLan(true) }, icon("i-refresh"), lan.scanning ? "Searching…" : "Search")))];
  if (lan.found && !lan.found.length && !entries.length && !lan.scanning) {
    kids.push(hint("No other PCs found. On the PC that runs the AI, choose Settings → Server → Phone & other devices, and check both are on the same network."));
  }
  if (pendingServer) kids.push(...passwordForm(pendingServer));
  else if (addingServer) {
    const link = draftInput({ type: "url", id: "f-add-link", placeholder: "192.168.1.20", spellcheck: "false", autocomplete: "off" });
    const name = draftInput({ type: "text", id: "f-add-name", placeholder: "e.g. Desktop PC", maxlength: 60 });
    const addr = () => link.value.trim();
    kids.push(h("div.field", {}, h("label", { for: "f-add-link" }, "Address"), link),
      hint("For a PC the search doesn't find (another network, a VPN): its address, e.g. 192.168.1.20."),
      h("div.field", {}, h("label", { for: "f-add-name" }, "Name (optional)"), name),
      ...signInFields({ url: addr() || "+add", name: name.value.trim() || "that PC" },
        () => { addingServer = false; refreshDrawer(); },
        () => ({ server: addr(), name: name.value.trim() })));
  } else if (choices.current !== "local") {
    kids.push(hint("This PC's own model stays unloaded, so its memory is free. Chats are saved on that PC."));
  } else if (choices.servers.length) {
    kids.push(h("div.row", {}, ...choices.servers.map((s) => h("button.btn.small", { type: "button", title: `Forget ${s.name} and its password`, onclick: async () => {
      if (!(await ask({ title: `Forget ${s.name}?`, text: "Its saved password is removed. If it's still on your network it stays in the list, and asks for the password again.", ok: "Forget", danger: true }))) return;
      try { await app.api.serverAction({ action: "forget", server: s.url }); } catch (x) { toast(x.message, { error: true }); }
      loadServer();
    } }, icon("i-trash"), `Forget ${s.name}`))));
  }
  return h("div.runs-on", {}, ...kids);
}

function serverSect() {
  const e = app.status?.engine || {};
  const s = app.online ? e.state || "stopped" : "offline";
  const info = serverInfo;
  const memText = { ready: ["Loaded ", h("b.nw", {}, e.model || "model")], loading: `Loading ${e.model || "the model"}…`,
    stopped: e.unloaded ? "Unloaded, memory is free" : "Not loaded", error: "Engine error", offline: "Not connected" }[s];
  const kids = [h("div.mem-row", {}, h("span.dot", { dataset: { state: s } }), h("span.t", {}, memText),
    s === "ready" ? h("button.btn.small", { type: "button", id: "free-mem", onclick: () => app.unloadModel() }, icon("i-power"), "Free memory")
      : s === "stopped" || s === "error" ? h("button.btn.small.primary", { type: "button", id: "load-model", onclick: () => app.loadModel() }, icon("i-bolt"), "Load model") : null)];
  const idle = info?.idle_minutes ?? e.idle_minutes ?? 0;
  const opts = IDLE.some(([v]) => v === idle) ? IDLE : [...IDLE, [idle, `${idle} min`]];
  kids.push(h("div.field", {}, h("div.lab", {}, "Free memory when idle"), seg(opts, idle, async (v) => {
    try {
      await app.api.serverAction({ action: "idle", minutes: v });
      if (serverInfo) serverInfo.idle_minutes = v;
      await app.pollStatus();
    } catch (x) { toast(`Couldn't save: ${x.message}`, { error: true }); }
    refreshDrawer();
  }, "Free memory when idle")));
  if (idleNote()) kids.push(hint(idleNote()));
  kids.push(hint("Unloading frees the server's RAM and graphics memory for games or other work. The app stays open and loads the model again (about 30 s) when you send a message."));
  if (app.status?.auth?.user?.role === "user") {
    return sect("Server", kids[0], hint("An admin manages the server: sharing, which PC runs the AI and the people who can use it."));
  }
  if (info?.choices) kids.unshift(...[runsOnField(info.choices), setupPanel(info)].filter(Boolean));
  kids.push(h("div.row", {}, h("button.btn.small", { type: "button", id: "pc-report", onclick: async () => {
    try {
      const { text } = await app.api.serverAction({ action: "report" });
      await copyText(text);
      toast("Copied. It says what this PC has, how fast the AI runs and what went wrong; nothing from your chats");
    } catch (x) { toast(x.message, { error: true }); }
  } }, icon("i-copy"), "Copy a report about this PC")));
  if (!info) return sect("Server", ...kids, hint("Loading…"));
  if (info.error) return sect("Server", ...kids, h("p.hint.bad", { role: "alert" }, info.error));
  if (info.local) {
    kids.push(h("div.row", { style: "margin-top:12px" },
      h("button.btn.small", { type: "button", onclick: async () => {
        try {
          const r = await app.api.serverAction({ action: "shortcuts" });
          toast(`Desktop shortcuts created (${r.files?.length || 0}): start and stop the assistant with a double-click.`);
        } catch (x) { toast(`Couldn't create shortcuts: ${x.message}`, { error: true }); }
      } }, icon("i-device"), "Add desktop shortcuts"),
      h("button.btn.small.danger", { type: "button", id: "shut-down", onclick: async () => {
        if (await ask({ title: "Shut down the assistant?", text: "This stops the model and the server and frees all their memory. Phones and other devices lose access until you start it again.", ok: "Shut down", danger: true })) app.shutDown();
      } }, icon("i-power"), "Shut down")));
  }
  return sect("Server", ...kids);
}

/** Phone and other devices: who can use it, the QR code, sign-in links. */
function shareSect() {
  const info = serverInfo;
  if (!info || info.error || app.status?.auth?.user?.role === "user") return null;
  const kids = [];
  if (info.local) {
    kids.push(h("div.field", {}, h("div.lab", {}, "Who can use it"),
      seg([[false, "Only this PC"], [true, "Phone & other devices"]], !!info.sharing, (v) => { if (v !== !!info.sharing) setShare(v); }, "Who can use it")));
  }
  if (info.sharing) {
    const box = [];
    if (info.qr_svg) {
      box.push(h("img.qr", { src: "data:image/svg+xml;base64," + btoa(info.qr_svg), alt: "QR code: opens the assistant on your phone and signs it in", width: 168, height: 168 }));
    }
    box.push(h("div.share-txt", {},
      h("b", {}, info.local ? "Use it on your phone" : "Shared on the network"),
      info.urls?.length ? h("p", {}, "Open ", h("code", {}, info.urls[0]), info.qr_svg ? " or scan the code with the phone's camera. It signs the phone in."
        : info.links ? " and sign in with your account, or make a QR code below that signs a device in." : "")
        : h("p", {}, "This PC doesn't seem to be on a network right now."),
      info.urls?.length > 1 ? h("p.hint", {}, "Other addresses: ", info.urls.slice(1).join(", ")) : null,
      info.qr_svg ? h("p.hint", {}, "The code contains the password. Don't post screenshots of it.") : null,
      info.link ? h("button.btn.small", { type: "button", id: "copy-link", style: "margin-top:8px", onclick: async () => {
        try {
          await navigator.clipboard.writeText(info.link);
          toast("Link copied. On the other PC, run the installer and paste it. It contains the password: keep it private.");
        } catch { toast("Couldn't copy. Run `ai share link` on this PC instead.", { error: true }); }
      } }, icon("i-copy"), "Copy link for another PC") : null));
    kids.push(h("div.share", {}, ...box));
    if (info.links && info.urls?.length) kids.push(linkMaker());
  }
  if (!info.local) kids.push(hint("Sharing, desktop shortcuts and shutting down are on the server PC itself."));
  return sect("Phone & other devices", ...kids);
}

// ---------------------------------------------------------------- tools

const actLog = { open: false, kind: "", on: "here", entries: null, error: "" };

async function loadActivity() {
  actLog.entries = null;
  refreshDrawer();
  try { actLog.entries = (await app.api.activity(actLog)).entries || []; actLog.error = ""; }
  catch (x) { actLog.entries = []; actLog.error = x.message; }
  refreshDrawer();
}

const KIND_LABELS = [["", "Everything"], ["tool", "The assistant's actions"], ["access", "Access and people"], ["signin", "Sign-ins"],
  ["connection", "Connections to other PCs"], ["adapter", "Adapters"], ["model", "Models"], ["chats", "Chats"], ["memory", "Memory"], ["lab", "Model comparison"], ["training", "Training"], ["system", "Other"]];

const ACT_WORDS = {
  signin: { "sign in": "signed in", "sign out": "signed out" },
  access: { add: "added a person", update: "changed a person", disable: "turned off an account", enable: "turned on an account",
    passwd: "set a password", password: "changed their password", "mfa-reset": "turned off two-step sign-in for someone",
    folders: "changed the shared folders", link: "made a sign-in link", setup: "created the owner account" },
  connection: { use: "switched which PC runs the AI", forget: "forgot a PC", share: "changed network sharing" },
  adapter: { set: "changed the adapters" },
  model: { load: "loaded a model", unload: "freed the memory", idle: "changed auto-unload", switch: "switched the model", "auto-unload": "unloaded the idle model" },
  chats: { delete: "deleted a chat", import: "imported chats" },
  memory: { forget: "forgot things from memory", "forget all": "forgot everything in memory", "forget chat": "forgot a chat from memory",
    settings: "changed memory settings", rebuild: "rebuilt memory", unforget: "allowed forgotten things back into memory" },
};

/** One activity entry in plain words: [what, detail]. Details are shown as text, never HTML. */
function actWords(e) {
  if (e.kind === "tool") return [TOOL_WORDS[e.tool || e.action] || e.action, e.args?.command || e.args?.path || ""];
  let what = ACT_WORDS[e.kind]?.[e.action] || `${e.kind}: ${e.action}`;
  if (e.kind === "signin" && e.action === "sign in" && !e.ok) what = "failed to sign in";
  if (e.kind === "connection" && e.action === "share") what = e.details?.on ? "shared on the network" : "stopped sharing on the network";
  if (e.kind === "memory" && e.count != null) {
    return [what, `${e.count} item${e.count === 1 ? "" : "s"}${e.chats_deleted ? ` · ${e.chats_deleted} chat(s) to the chat trash` : ""}${e.by === "assistant" ? " · asked of the assistant" : ""}`];
  }
  const d = e.details && typeof e.details === "object" ? e.details : {};
  const detail = Object.entries(d).filter(([, v]) => v !== "" && v != null && typeof v !== "object")
    .map(([k, v]) => `${k}: ${v}`).join(" · ") || (Array.isArray(d.adapters) ? d.adapters.map((a) => `#${a.id} × ${a.scale}`).join(", ") : "");
  return [what, detail];
}

function activitySect() {
  const kids = [hint("Sign-ins, account and access changes, connections to other PCs, adapters, models and everything the assistant ran. Passwords, codes and tokens are never logged. Kept in data/logs on the PC (older parts are zipped, never deleted).")];
  if (!actLog.open) {
    kids.push(h("div.row", {}, h("button.btn.small", { type: "button", onclick: () => { actLog.open = true; loadActivity(); } }, icon("i-info"), "Show activity log")));
  } else {
    const rows = (actLog.entries || []).slice(0, 80).map((e) => {
      const [what, detail] = actWords(e);
      return h("li", {}, h("span", {}, new Date(e.t * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" })),
        h("b", {}, e.user || "-"), h("span", {}, what), detail ? h("code", {}, String(detail).slice(0, 160)) : null,
        h(e.ok ? "span.good" : "span.bad", {}, e.ok ? "ok" : e.exit_code != null ? `exit ${e.exit_code}` : e.status ? `refused (${e.status})` : "failed"));
    });
    const sel = h("select", { "aria-label": "Show", onchange: (ev) => { actLog.kind = ev.target.value; loadActivity(); } },
      KIND_LABELS.map(([v, l]) => h("option", { value: v, selected: actLog.kind === v }, l)));
    kids.push(
      h("div.row.wrap", {}, sel,
        app.toolsInfo?.ai_pc ? h("div.seg", { role: "group", "aria-label": "Log of" },
          ...[["here", "This PC"], ["ai_pc", "AI PC"]].map(([v, l]) => h("button", { type: "button", "aria-pressed": String(actLog.on === v),
            onclick: () => { actLog.on = v; loadActivity(); } }, l))) : null),
      actLog.entries === null ? hint("Loading…") : actLog.error ? h("p.hint.bad", { role: "alert" }, actLog.error)
        : rows.length ? h("ul.plain-list.tool-log", {}, rows) : hint("Nothing logged yet."),
      h("div.row", {}, h("button.btn.small", { type: "button", onclick: loadActivity }, icon("i-refresh"), "Refresh"),
        h("button.btn.small", { type: "button", onclick: () => { actLog.open = false; refreshDrawer(); } }, "Hide log")));
  }
  const el = sect("Activity log", ...kids.filter(Boolean));
  el.id = "activity-sect";
  return el;
}

// ---------------------------------------------------------------- conversation log (in History)

let logInfo = null; // GET /api/logs, loaded when the drawer shows History
let logInfoAt = 0;

function loadLogInfo() {
  if (Date.now() - logInfoAt < 15000) return;
  logInfoAt = Date.now();
  app.api.logsInfo().then((x) => { logInfo = x; refreshDrawer(); }).catch(() => { logInfo = null; });
}

function chatLogBlock() {
  loadLogInfo();
  if (!logInfo?.history) return null;
  const on = logInfo.chat_log;
  const b = logInfo.chat_log_bytes || 0;
  const mb = b < 2 ** 20 ? `${Math.max(1, Math.round(b / 1024))} KB` : `${(b / 2 ** 20).toFixed(1)} MB`;
  const save = async (v) => {
    try { logInfo = await app.api.logSettings({ chat_log: v }); toast(v ? "Conversation log on" : "Conversation log off"); }
    catch (x) { toast(x.message, { error: true }); }
    refreshDrawer();
  };
  const get = async (all) => {
    try { download(`ysslabs-conversation-log${all ? "-everyone" : ""}.jsonl`, await app.api.chatLog(all), "application/x-ndjson"); }
    catch (x) { toast(x.message, { error: true }); }
  };
  return h("div.field", {}, h("div.lab", {}, "Conversation log"),
    logInfo.can_change ? seg([["on", "On"], ["off", "Off"]], on ? "on" : "off", (v) => save(v === "on"), "Conversation log") : null,
    hint(on ? `Every message saved on this server, with the model's thinking and the actions it took, is also kept in a compact, zipped log (data/logs, ${mb} so far). Deleting or regenerating a chat doesn't remove it from the log. Chats kept on this device only aren't logged.`
      : "Off: nothing more is added. What was logged before stays in data/logs."),
    on ? h("div.row.wrap", {},
      h("button.btn.small", { type: "button", onclick: () => get(false) }, icon("i-download"), "Download my log"),
      logInfo.can_change ? h("button.btn.small", { type: "button", onclick: () => get(true) }, icon("i-download"), "Everyone's") : null) : null);
}

const TOOL_WORDS = { list_dir: "listed", read_file: "read", search_files: "searched", system_info: "looked up system info",
  access: "changed folder access", write_file: "wrote", append_file: "added to", edit_file: "edited", delete_path: "recycled", run_powershell: "ran PowerShell", run_shell: "ran",
  search_memory: "looked in memory", forget_memory: "forgot from memory",
  gmail_search: "searched Gmail", gmail_read: "read an email", gmail_draft: "saved a Gmail draft", gmail_send: "sent an email" };

/** Which folders the assistant may use on this PC, or the whole PC. Changes only on the PC itself. */
function accessBlock(info) {
  const a = info.access || { mode: "folders", folders: [] };
  const can = info.can_change_access;
  const change = async (body, okMsg) => {
    try {
      const { access } = await app.api.toolsAccess(body);
      info.access = access;
      if (okMsg) toast(okMsg);
      await app.loadTools?.(); // the tool list changes too (commands need the whole PC)
    } catch (e) { toast(e.message, { error: true }); }
    refreshDrawer();
  };
  const whole = a.mode === "everywhere";
  const kids = [h("h4", {}, "What it may use on this PC")];
  kids.push(h("div.seg", { role: "group", "aria-label": "Access" },
    h("button", { type: "button", "aria-pressed": String(!whole), disabled: !can,
      onclick: () => whole && change({ mode: "folders" }, "Only the shared folders now") }, "Only shared folders"),
    h("button", { type: "button", "aria-pressed": String(whole), disabled: !can,
      onclick: async () => {
        if (whole) return;
        const yes = await ask({ title: "Let the assistant use the whole PC?", danger: true, ok: "Allow the whole PC",
          text: "It can then read any file your Windows account can, and ask to run PowerShell commands, which can reach anything. Every change and command still waits for your OK." });
        if (yes) change({ mode: "everywhere" }, "The whole PC is allowed");
      } }, "Whole PC")));
  if (whole) {
    kids.push(hint("Any folder, plus PowerShell commands. Every change and command still asks you first."));
  } else {
    kids.push(hint(a.folders.length ? "Only these folders (and what's inside them). Commands need the whole PC, because a command can reach any file."
      : "No folders shared yet: the assistant can only look up system info. Share the folders it may use."));
    if (a.folders.length) {
      kids.push(h("ul.plain-list.folder-list", {}, a.folders.map((f) => h("li", {}, h("code", {}, f),
        can ? h("button.btn.small", { type: "button", title: `Stop sharing ${f}`, onclick: () => change({ remove: f }, "Not shared any more") }, "Remove") : null))));
    }
    if (can) {
      const quick = (info.suggested || []).filter((s) => !a.folders.some((f) => f.toLowerCase() === s.toLowerCase()));
      kids.push(h("div.row.wrap", {},
        draftInput({ id: "share-folder", type: "text", placeholder: "Folder path, e.g. D:\\Photos", "aria-label": "Folder to share", spellcheck: "false" }),
        h("button.btn.small.primary", { type: "button", onclick: () => {
          const v = (drafts["share-folder"] || "").trim();
          if (!v) return toast("Type a folder path first", { error: true });
          drafts["share-folder"] = "";
          change({ add: v }, "Folder shared");
        } }, "Share")),
        quick.length ? h("div.row.wrap", {}, quick.map((s) => h("button.btn.small", { type: "button", onclick: () => change({ add: s }, "Folder shared") },
          icon("i-plus"), s.split(/[\\/]/).pop()))) : null);
    }
  }
  if (!can) kids.push(hint("Change this on the PC itself (it can't be widened from a phone or another PC)."));
  return h("div.access", {}, ...kids.filter(Boolean));
}

function toolsSect() {
  const info = app.toolsInfo;
  if (!info) return null;
  // one chip per thing that can be ready or not; the long explanations sit in each chip's tooltip
  const chip = (ok, label, value, title, cls = "") => h("span.sg-chip" + (ok === true ? ".ok" : ok === false ? ".no" : "") + cls, { title },
    h("span.sg-dot", { "aria-hidden": "true" }), h("b", {}, label), value ? h("span", {}, value) : null);
  const where = (i, name) => {
    if (!i.allowed) return chip(false, name, "off", i.reason);
    const n = (i.access?.always?.length || 0) + (i.access?.chat_rules?.length || 0);
    const m = modeOf(i.access?.prompt_mode);
    return chip(true, name, `allowed · ${m.name}${n ? ` · ${n} saved` : ""}`, `${m.name} (${m.risk}): ${m.text}`);
  };
  const sb = info.sandbox || {};
  const chips = [where(info, `This PC (${info.host})`)];
  if (info.ai_pc) chips.push(where(info.ai_pc, `AI PC (${info.ai_pc.host || info.ai_pc.name})`));
  if (info.web) {
    chips.push(chip(!!info.web.on, "Web", info.web.on ? info.web.name : "off", info.web.on
      ? "Searches the web and reads public pages, never this PC or your home network. Once a chat has seen your files, web searches ask first."
        + (info.web.provider === "basic" ? " For full web results, add a free Brave Search API key (README → Web search)." : "")
      : "Web access is off on this PC (ai web on)."));
  }
  if (sb.linux) chips.push(chip(!!sb.linux.ok, "Linux sandbox", sb.linux.ok ? sb.linux.engine : "not set up",
    sb.linux.ok ? "Scripts run in a throwaway container that can't see this PC. Pages that need JavaScript open in an isolated browser there." : sb.linux.how));
  if (sb.windows) chips.push(chip(!!sb.windows.ok, "Windows Sandbox", sb.windows.ok ? "ready" : "not set up", sb.windows.ok ? "" : sb.windows.how));
  const kids = [h("div.sg-chips", {}, chips)];
  const howTo = [sb.linux && !sb.linux.ok ? ["Linux sandbox", sb.linux.how] : null, sb.windows && !sb.windows.ok ? ["Windows Sandbox", sb.windows.how] : null].filter(Boolean);
  if (howTo.length) {
    kids.push(h("details.sg-how", {}, h("summary", {}, "How to set up the sandboxes"),
      ...howTo.map(([k, t]) => h("p.hint", {}, h("b", {}, `${k}: `), t)),
      hint("Runs without internet and without saving files go on their own; internet or saving asks first.")));
  }
  if (sb.linux && !sb.linux.ok && info.can_change_access && app.status?.auth?.user?.role === "admin") {
    kids.push(h("div.row", {}, h("button.btn.small", { type: "button", title: "Uses Docker Desktop if it's installed, or installs it for your Windows user (Windows may ask once to allow WSL 2)", onclick: async (e) => {
      e.currentTarget.disabled = true;
      try { await app.api.serverAction({ action: "docker_setup" }); toast("Docker setup opened in a window on this PC."); }
      catch (x) { toast(`Couldn't start Docker setup: ${x.message}`, { error: true }); }
    } }, icon("i-download"), "Set up Docker")));
  }
  if (info.allowed) kids.push(accessBlock(info));
  kids.push(hint("Changed files are backed up first (data/tool-backups); deleted ones go to the Recycle Bin. Pick the PC and switch tools for one chat with the wrench by the message box."));
  kids.push(h("div.row.wrap", {},
    app.status?.auth?.user?.role === "admin" ? null : h("button.btn.small", { type: "button", onclick: () => app.openPerms?.() }, icon("i-lock"), "Manage permissions"),
    h("button.btn.small", { type: "button", onclick: () => app.openToolsLog(true) }, icon("i-info"), "What it ran (activity log)")));
  const el = sect("Where tools run", ...kids.filter(Boolean));
  el.id = "tools-sect";
  return el;
}

function historySect() {
  if (!app.store) return null;
  const serverOk = !!app.status?.storage?.server;
  const mode = app.store.mode;
  const kids = [
    h("div.field", {}, h("div.lab", {}, "Save chats"),
      seg([["server", "On the server"], ["device", "This device only"]], mode, (v) => app.setHistoryMode(v), "Where chats are saved")),
  ];
  if (!serverOk) kids.push(hint("The server has chat saving turned off, so chats stay in this browser."));
  else kids.push(hint(mode === "server" ? "Every device signed in to this server sees the same chats." : "Chats stay in this browser. Other devices won't see them."));
  if (!app.device.persistent) kids.push(hint("This browser won't let the app store data (private window?). Device chats are lost when the tab closes."));
  kids.push(h("div.row", {},
    serverOk ? h("button.btn.small", { type: "button", onclick: () => app.moveChats(mode === "server" ? "device" : "server") },
      icon(mode === "server" ? "i-device" : "i-server"), mode === "server" ? "Copy to this device" : "Copy device chats to server") : null,
    h("button.btn.small", { type: "button", onclick: () => app.exportAll() }, icon("i-download"), "Export all")));
  if (serverOk) kids.push(chatLogBlock());
  kids.push(h("div.row", {}, h("button.btn.small.danger", { type: "button", onclick: async () => {
    if (await ask({ title: "Delete all chats on this device?", text: "Chats saved on the server aren't affected. This can't be undone.", ok: "Delete", danger: true })) {
      await app.clearDevice();
      toast("Device chats deleted");
    }
  } }, icon("i-trash"), "Delete chats on this device")));
  return sect("History", ...kids);
}

function connSect() {
  const inp = h("input", { type: "url", id: "f-server", placeholder: location.origin, value: app.conn.base || "", spellcheck: "false", inputmode: "url" });
  const st = app.status;
  return sect("Connection",
    h("dl.kv", {},
      h("dt", {}, "Server"), h("dd", {}, app.conn.base || location.origin),
      h("dt", {}, "Status"), h("dd", {}, app.online ? "Connected" : "Not reachable"),
      st?.auth?.required ? [h("dt", {}, "Sign-in"), h("dd", {}, st.auth.mode === "accounts" ? "Accounts" : "Token required")] : null),
    h("div.field", {}, h("label", { for: "f-server" }, "Server address"), inp),
    hint("Leave empty to use the server this page came from. For the Android app, enter e.g. http://192.168.1.20:8080, then sign in with your username and password."),
    h("div.row", {},
      h("button.btn.small.primary", { type: "button", onclick: () => app.setConnection(inp.value.trim(), inp.value.trim() === app.conn.base ? app.conn.token : "") }, "Save and reconnect"),
      st?.auth?.required && st.auth.user?.via !== "this_pc" ? h("button.btn.small", { type: "button", onclick: () => app.logout() }, icon("i-logout"), "Sign out") : null));
}

function lookSect() {
  const p = app.prefs;
  return sect("Appearance",
    h("div.field", {}, h("div.lab", {}, "Theme"),
      seg([["system", "System"], ["dark", "Dark"], ["light", "Light"]], p.theme || "system", (v) => { app.setPref("theme", v); renderDrawer(); }, "Theme")),
    h("div.field", {}, h("div.lab", {}, "Text size"),
      seg([["s", "Small"], ["m", "Medium"], ["l", "Large"]], p.size || "m", (v) => { app.setPref("size", v); renderDrawer(); }, "Text size")),
    h("div.field", {}, h("div.lab", {}, "Chat look"),
      seg([["line", "Signal line"], ["bubbles", "Bubbles"]], p.chat === "bubbles" ? "bubbles" : "line", (v) => { app.setPref("chat", v); renderDrawer(); }, "Chat look")),
    h("div.field", {}, h("div.lab", {}, "Density"),
      seg([[false, "Comfortable"], [true, "Compact"]], !!p.compact, (v) => { app.setPref("compact", v); renderDrawer(); }, "Density")),
    h("div.field", {}, h("div.lab", {}, "Work overview"),
      seg([["auto", "Tiles"], ["off", "Off"]], p.tiles === "off" ? "off" : "auto", (v) => { app.setPref("tiles", v); renderDrawer(); }, "Work overview")));
}

const SHORTCUTS = [["Search chats", "Ctrl K"], ["New chat", "Ctrl ⇧ O"], ["Settings", "Ctrl ,"], ["Show / hide chats", "Ctrl ⇧ S"],
  ["Stop answer, close panel", "Esc"], ["Focus message box", "/"], ["Edit your last message", "↑"],
  ["Copy last answer", "Ctrl ⇧ C"], ["Previous / next chat", "Alt ↑ ↓"], ["New line", "⇧ Enter"]];

function aboutSect() {
  const st = app.status || {};
  const e = st.engine || {};
  return sect("About",
    h("dl.kv", {},
      h("dt", {}, "App"), h("dd", {}, `${st.name || "YSSLabs"} ${st.version || ""}`.trim()),
      h("dt", {}, "This page"), h("dd", {}, (app.pageBuild || "").replace("yssvirus-shell-", "web ") || "–",
        st.app && app.pageBuild && st.app !== app.pageBuild ? ` (the AI PC has ${st.app.replace("yssvirus-shell-", "web ")}: reload)` : ""),
      /YSSVirusAssistantApp\/([\d.]+)/.test(navigator.userAgent)
        ? [h("dt", {}, "Phone app"), h("dd", {}, navigator.userAgent.match(/YSSVirusAssistantApp\/([\d.]+)/)[1])] : null,
      h("dt", {}, "Engine"), h("dd", {}, e.build ? `llama.cpp ${e.build}` : "llama.cpp"),
      e.model_path ? [h("dt", {}, "Model file"), h("dd", {}, e.model_path.split(/[\\/]/).pop())] : null,
      h("dt", {}, "Context"), h("dd", {}, e.n_ctx ? `${fmtNum(e.n_ctx)} tokens` : "–")),
    h("h3", { style: "margin-top:18px" }, "Keyboard shortcuts"),
    h("div.keys", {}, SHORTCUTS.flatMap(([a, k]) => [h("span", {}, a), h("kbd", {}, k)])));
}

// ---------------------------------------------------------------- stats popover

export function toggleStats(open) {
  const st = $("#stats");
  const btn = $("#stats-btn");
  open = open ?? st.hidden;
  st.hidden = !open;
  btn.setAttribute("aria-expanded", String(open));
  clearInterval(statsTimer);
  if (!open) return;
  renderStats();
  place(st, btn);
  statsTimer = setInterval(async () => {
    if (st.hidden) return clearInterval(statsTimer);
    await app.pollStatus();
    renderStats();
  }, 2000);
}

export function refreshStats() { if (!$("#stats").hidden) renderStats(); }

function spark(values) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", "spark");
  svg.setAttribute("viewBox", "0 0 300 44");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `Writing speed over the last ${values.length} answers`);
  if (values.length < 2) return svg;
  const max = Math.max(...values) * 1.15 || 1;
  const pts = values.map((v, i) => [i * (300 / (values.length - 1)), 42 - (v / max) * 38]);
  const d = pts.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join("");
  const area = document.createElementNS(ns, "path");
  area.setAttribute("d", `${d}L300,44L0,44Z`);
  area.setAttribute("fill", "var(--accent-soft)");
  const line = document.createElementNS(ns, "path");
  line.setAttribute("d", d);
  line.setAttribute("fill", "none");
  line.setAttribute("stroke", "var(--accent)");
  line.setAttribute("stroke-width", "2");
  line.setAttribute("vector-effect", "non-scaling-stroke");
  line.setAttribute("stroke-linejoin", "round");
  svg.append(area, line);
  return svg;
}

function meter(label, value, max, text) {
  const pct = max ? Math.min(100, (value / max) * 100) : 0;
  return h("div.meter", {}, h("div.lab", {}, h("span", {}, label), h("b", {}, text)),
    h("div.bar", { role: "meter", "aria-label": label, "aria-valuemin": 0, "aria-valuemax": max, "aria-valuenow": Math.round(value) },
      h("i", { class: pct > 85 ? "warn" : "", style: `width:${pct.toFixed(1)}%` })));
}

function renderStats() {
  const st = app.status || {};
  const e = st.engine || {};
  const sys = st.system || {};
  const last = app.lastStats;
  const speeds = app.speedHistory.slice(-20);
  const up = e.since ? fmtDur(Date.now() / 1000 - e.since) : "";
  const stateText = { ready: `Ready${up ? ` · up ${up}` : ""}`, loading: "Loading model…", stopped: "Engine off", error: "Engine error" }[e.state] || "Not connected";
  const ctxUsed = app.ctxUsed || 0;
  const kids = [
    h("h3", {}, h("span.dot", { dataset: { state: app.online ? e.state || "offline" : "offline" } }), stateText),
    h("dl.kv", { style: "margin-bottom:14px" },
      h("dt", {}, "Model"), h("dd", {}, e.model || "–"),
      h("dt", {}, "Profile"), h("dd", {}, e.profile || "–"),
      h("dt", {}, "Memory size"), h("dd", {}, e.n_ctx ? `${fmtNum(e.n_ctx)} tokens` : "–"),
      e.vision ? [h("dt", {}, "Vision"), h("dd", {}, "on")] : null),
    h("div.big2", {},
      h("div", {}, h("b", {}, last?.predicted_per_second ? last.predicted_per_second.toFixed(1) : "–"), h("span", {}, "writing tok/s")),
      h("div", {}, h("b", {}, last?.prompt_per_second ? fmtNum(last.prompt_per_second) : "–"), h("span", {}, "reading tok/s"))),
  ];
  if (speeds.length > 1) kids.push(spark(speeds));
  if (e.n_ctx) kids.push(meter("This chat's memory use", ctxUsed, e.n_ctx, `${fmtNum(ctxUsed)} / ${fmtNum(e.n_ctx)}`));
  if (sys.ram_total) {
    const used = sys.ram_total - (sys.ram_free ?? sys.ram_total);
    kids.push(meter("Server RAM", used, sys.ram_total, `${used.toFixed(1)} / ${sys.ram_total.toFixed(0)} GB`));
  }
  kids.push(h("dl.kv", { style: "margin-top:12px" },
    sys.cpu ? [h("dt", {}, "CPU"), h("dd", {}, sys.cpu)] : null,
    sys.gpu ? [h("dt", {}, "GPU"), h("dd", {}, sys.gpu)] : null,
    app.conn.base ? [h("dt", {}, "Server"), h("dd", {}, app.conn.base)] : null,
    app.latency ? [h("dt", {}, "Round trip"), h("dd", {}, `${Math.round(app.latency)} ms`)] : null));
  if (app.online && (e.state === "ready" || e.state === "stopped" || e.state === "error")) {
    kids.push(h("div.row", { style: "margin-top:12px" }, e.state === "ready"
      ? h("button.btn.small", { type: "button", onclick: () => app.unloadModel() }, icon("i-power"), "Free memory")
      : h("button.btn.small.primary", { type: "button", onclick: () => app.loadModel() }, icon("i-bolt"), "Load model")));
  }
  $("#stats").replaceChildren(...kids);
}
