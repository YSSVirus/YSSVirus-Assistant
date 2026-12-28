// YSSLabs: start-up, status, sidebar, composer, shortcuts. Wires the other modules together.
import { Api, ApiError } from "./api.js";
import { DemoApi } from "./demo.js";
import { openDevice, DeviceStore, ServerStore } from "./store.js";
import { readAttachment, isImage, fmtBytes, TEXT_MAX } from "./attach.js";
import { initChat, renderThread, send, stop, isStreaming, editMessage, contextWindow, estTokens, fallbackTitle,
  maybeCompact, isCompacting, setCondenseMine, setCondenseKind, breakdown, nextUse, lastAnswerUse, compactInfo, stopCompact, settleEvents, leave, attachRuns, watchingChat, runJob, steer, canSteer } from "./chat.js";
import { KINDS, kindOn, startShare, keepOf } from "./condense.js";
import { NOW_TEXT, readReply } from "./plan.js";
import { improve, improveOn, chainSays, improving, stopImproving } from "./improve.js";
import { profileNow } from "./steps.js";
import { loadText } from "./progress.js";
import { initMeter, liveUsed, livePhase, meterText, refreshPanel } from "./meter.js";
import { initSettings, toggleDrawer, drawerOpen, refreshDrawer, refreshStats, toggleStats, settingsEsc, openSettingsGroup } from "./settings.js";
import { initVoice } from "./voice.js";
import { editorOpen } from "./editor.js";
import { initMakes, redrawMakes } from "./makes.js";
import { initTools, toolState, accessWords, subOn } from "./tools.js";
import { initLiveBrowser } from "./livebrowser.js";
import { initPerms, openPerms, currentMode, modeOf, risky } from "./perms.js";
import { initLab, openLab, isAdmin } from "./lab/lab.js";
import { wordsFrom } from "./lab/words.js";
import { resourceItems, waits, cancelWait, tellFailed, switchText, restoreText } from "./settings/resources.js";
import { initNetwork, openNetwork } from "./netview.js";
import { initModelsPage, openModelsPage } from "./modelpage/models.js";
import { openTemplates } from "./templates.js";
import { $, $$, h, icon, iconBtn, chipText, toast, ask, showMenu, closeMenu, menuKeys, copyText, download, uid, dayGroup, greeting, fmtNum, setClockZone } from "./ui.js";

const DEMO = !!window.DEMO || new URLSearchParams(location.search).has("demo");
const LS = {
  get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* private mode */ } },
  del(k) { try { localStorage.removeItem(k); } catch { /* ignore */ } },
};
const narrow = () => innerWidth < 1024;
const coarse = matchMedia("(pointer: coarse)").matches;

const SUGGEST = {
  chat: [["Plan", "a weekend trip on a budget", "Help me plan a two-day weekend trip on a tight budget. Ask me what you need to know first."],
    ["Explain", "how HTTPS keeps data private", "Explain how HTTPS keeps data private, in plain language, with a simple analogy."],
    ["Write", "a polite follow-up email", "Write a short, polite follow-up email to someone who hasn't replied in a week."],
    ["Summarise", "a long text I paste", "I'll paste a long text. Summarise it in five bullet points and list any action items."]],
  code: [["Debug", "an error message", "Here's an error and the code around it. Find the cause and give me the fix:\n\n"],
    ["Write", "a function from a description", "Write a Python function that "],
    ["Review", "code for bugs and edge cases", "Review this code for bugs, edge cases and readability. Be specific:\n\n"],
    ["Regex", "build and explain a pattern", "Write a regular expression that matches "]],
  security: [["Recon", "checklist for a new program", "Give me a recon checklist for a new web bug bounty program. The in-scope assets are: "],
    ["IDOR", "test plan for an endpoint", "Give me a focused IDOR test plan for this endpoint (in scope for my program): "],
    ["Report", "write up a finding", "Help me write a clear bug bounty report. Here are my notes on the finding:\n\n"],
    ["Explain", "a vulnerability class", "Explain how SSRF works, how to test for it safely, and how it's fixed."]],
};

const conn = LS.get("conn", { base: "", token: "" });
const prefs = LS.get("prefs", {});

/** Everything the modules share. */
const app = {
  api: null, store: null, device: null, status: null, profiles: null, chat: null, loras: null,
  prefs, conn, online: false, latency: 0, lastStats: null, speedHistory: LS.get("speeds", []), ctxUsed: 0,
  booted: false,
};
window.__app = app; // handy in devtools and tests

// ---------------------------------------------------------------- prefs & theme

function applyPrefs() {
  const root = document.documentElement;
  const t = prefs.theme || "system", was = root.dataset.theme;
  root.dataset.theme = t === "system" ? (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark") : t;
  if (prefs.size && prefs.size !== "m") root.dataset.size = prefs.size; else delete root.dataset.size;
  if (prefs.chat === "bubbles") root.dataset.chat = "bubbles"; else delete root.dataset.chat;
  if (prefs.compact) root.dataset.compact = ""; else delete root.dataset.compact;
  const dark = root.dataset.theme === "dark";
  $("#theme-btn use").setAttribute("href", dark ? "#i-sun" : "#i-moon");
  $("#theme-btn").title = dark ? "Light theme" : "Dark theme";
  $("#theme-btn").setAttribute("aria-label", $("#theme-btn").title);
  document.querySelectorAll('meta[name="theme-color"]').forEach((m) => m.setAttribute("content", dark ? "#0d0e10" : "#ffffff"));
  $("#app").dataset.sidebar = prefs.sidebar === "closed" ? "closed" : "open";
  if (was && was !== root.dataset.theme) redrawMakes();
}
app.openWords = (chat, m) => { if (wordsFrom(chat, m)) openLab({ tab: "words" }); };
app.setPref = (k, v) => { prefs[k] = v; LS.set("prefs", prefs); applyPrefs(); };
matchMedia("(prefers-color-scheme: light)").addEventListener("change", applyPrefs);

// ---------------------------------------------------------------- views

function setView(v) {
  $("#app").dataset.view = v;
  $("#login").hidden = v !== "login";
  $("#unreach").hidden = v !== "unreach";
}

function hostLabel() {
  try { return new URL(conn.base || location.href).host || "the server"; } catch { return "the server"; }
}

function showUnreach() {
  setView("unreach");
  $("#unreach-title").textContent = "Can't reach the server";
  $("#unreach-text").textContent = `${hostLabel()} isn't answering. Check that the assistant is running there (ai start web or ai start api) and that this device can reach it.`;
  $("#unreach-retry").focus();
}

// Sign-in. One card, four steps: "setup" (first run on the PC itself: make the owner's account),
// "password", "code" (two-step) and "token" (a sign-in link, the old shared password, or another PC's server).
let ticket = "";

function loginStep(step) {
  const form = $("#login-form");
  form.dataset.step = step;
  const st = app.status?.auth || {};
  const lead = {
    setup: "Welcome! Make the account you'll sign in with. On this PC you're signed in automatically; phones and other PCs use this username and password.",
    password: "Sign in with your account. You'll stay signed in on this device for 30 days.",
    code: "Two-step sign-in is on. Open your authenticator app and type the code it shows for YSSLabs.",
    token: "This server uses a single shared password (AI_TOKEN in its .env file).",
  }[step];
  $("#login-title").textContent = step === "setup" ? "Set up your account" : "YSSLabs";
  $("#login-lead").textContent = lead;
  $("#login-btn").textContent = step === "setup" ? "Create account" : step === "code" ? "Verify" : "Sign in";
  $("#login-pass").autocomplete = step === "setup" ? "new-password" : "current-password";
  const alt = $("#login-alt");
  alt.hidden = step !== "code";  // sign-in links still work by scanning a QR code; nobody types tokens
  alt.textContent = "Start over";
  $("#login-err").textContent = "";
  const first = { setup: "#login-user", password: "#login-user", code: "#login-code", token: "#token" }[step];
  setTimeout(() => $(first).focus(), 0);
}

app.needLogin = () => {
  setView("login");
  $("#login-server").textContent = hostLabel();
  const st = app.status?.auth || {};
  loginStep(st.setup ? "setup" : st.mode === "token" ? "token" : "password");
};

const LOGIN_ERRORS = {
  wrong_login: "Wrong username or password.",
  wrong_code: "That code isn't right. Check the time on your phone, or use a recovery code.",
  ticket_expired: "That took too long. Sign in again.",
  wrong_token: null, // set below: depends on the server's sign-in scheme
  weak_password: null, bad_username: null, exists: null,
};

async function onLogin(e) {
  e.preventDefault();
  const step = $("#login-form").dataset.step;
  const err = $("#login-err");
  const btn = $("#login-btn");
  const label = btn.textContent;
  const user = $("#login-user").value.trim(), pass = $("#login-pass").value;
  err.textContent = "";
  if ((step === "password" || step === "setup") && (!user || !pass)) { err.textContent = "Type your username and password."; return; }
  if (step === "setup" && pass !== $("#login-pass2").value) { err.textContent = "The two passwords don't match."; return; }
  btn.disabled = true;
  btn.textContent = step === "setup" ? "Creating…" : "Signing in…";
  try {
    if (step === "setup") {
      await app.api.account({ action: "setup", username: user, password: pass });
    } else if (step === "password" || step === "code") {
      // a server at another address (the phone app) can't use this page's cookie: it asks for a token to keep
      const want = conn.base ? { want_token: true } : {};
      const res = await app.api.login(step === "password" ? { username: user, password: pass, ...want }
        : { ticket, code: $("#login-code").value.trim(), ...want });
      if (res?.mfa) { ticket = res.ticket; $("#login-code").value = ""; loginStep("code"); return; }
      ticket = "";
      if (conn.base && res?.token) { conn.token = res.token; LS.set("conn", conn); app.api.token = res.token; }
    } else {
      let token = $("#token").value.trim();
      const m = /#(?:.*&)?token=([^&]+)/.exec(token);
      if (m) token = decodeURIComponent(m[1]);
      if (!token) return;
      await app.api.login(token);
      if (conn.base) { conn.token = token; LS.set("conn", conn); app.api.token = token; }
      $("#token").value = "";
    }
    $("#login-pass").value = $("#login-pass2").value = "";
    await boot();
  } catch (x) {
    if (x.code === "ticket_expired") loginStep("password");
    err.textContent = x.status === 429 ? "Too many tries. Wait a minute and try again."
      : x.code === "wrong_token" ? (app.status?.auth?.mode === "token"
        ? "That token isn't right. It's the AI_TOKEN value in the server's .env file."
        : "That sign-in link or token isn't right (it may have been removed in Settings).")
        : x.code in LOGIN_ERRORS ? (LOGIN_ERRORS[x.code] || x.message)
        : x.status === 401 ? "That didn't work. Check what you typed and try again."
          : x.status ? x.message : "Couldn't reach the server. Try again.";
  } finally {
    btn.disabled = false;
    if ($("#login-form").dataset.step === step) btn.textContent = label;  // a new step sets its own label
  }
}

// ---------------------------------------------------------------- status

let pollTimer = 0, failures = 0, wasState = "";

app.pollStatus = async () => {
  const t0 = performance.now();
  try {
    const st = await app.api.status();
    app.latency = performance.now() - t0;
    failures = 0;
    const wasOnline = app.online;
    app.online = true;
    if (st.auth?.required && !st.auth.ok) { app.status = st; if (app.booted) app.needLogin(); return st; }
    app.status = st;
    setClockZone(st.clock?.offset); // times in chats in the AI PC's time zone
    applyStatus();
    checkUpdate(st);
    if (!wasOnline && app.booted) { app.store?.flush?.().then((n) => { if (n) { toast(`${n} chat${n > 1 ? "s" : ""} synced`); refreshList(); } }); }
    return st;
  } catch (e) {
    failures++;
    if (e.status === 401) { if (app.booted) app.needLogin(); return null; }
    app.offlineReason = e.code === "relay_offline" ? e.message : "";
    app.online = false;
    if (app.booted) applyStatus();
    return null;
  }
};

// An update installed on the server while this page was open (a phone keeps it open for days): reload, so the page
// never runs old code against a new server. Only when nothing is lost: not while an answer is being written, and
// either unseen (in the background, just opened again, or untouched for a minute) or when the person taps Reload.
// The draft is saved first. The phone app never hides its page (answers keep going in the background), so there
// "untouched for a minute" and the app's own resume call (window.__yssResume, app 0.2.1+) do the work.
let bootApp = null, updateToast = false, shownAt = 0, touchedAt = 0;
for (const ev of ["pointerdown", "keydown", "wheel", "touchstart"]) addEventListener(ev, () => { touchedAt = performance.now(); }, { passive: true, capture: true });
window.__yssResume = () => { shownAt = performance.now(); if (app.booted) app.pollStatus().then(schedulePoll); };
function checkUpdate(st) {
  if (!st?.app || app.runner) return; // a runner page lives for one answer and has no one to lose it to a reload
  if (bootApp == null) { bootApp = app.pageBuild = st.app; return; }
  if (st.app === bootApp) return;
  const reload = () => { saveDraft(); location.reload(); };
  const now = performance.now();
  if (!isStreaming() && (document.hidden || now - shownAt < 4000 || now - touchedAt > 60000)) return reload();
  if (!updateToast) {
    updateToast = true;
    toast("A new version of the app was installed on the AI PC.", { action: "Reload", onAction: reload, ms: 24 * 3600e3 });
  }
}

function schedulePoll() {
  clearTimeout(pollTimer);
  const s = app.status?.engine?.state;
  let ms = !app.online ? Math.min(30000, 2000 * 2 ** Math.min(failures, 4)) : s === "loading" ? 1000 : 5000;
  if (document.hidden) ms = Math.max(ms, 30000);
  pollTimer = setTimeout(async () => { await app.pollStatus(); schedulePoll(); }, ms);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden && app.booted) { shownAt = performance.now(); app.pollStatus().then(schedulePoll); } });

function banner(kind, text, action) {
  const b = $("#banner");
  if (!kind) { b.hidden = true; b.replaceChildren(); return; }
  b.className = "banner" + (kind === "warn" ? "" : ` ${kind}`);
  const p = h("p");
  // `code` spans in banner text
  text.split(/(`[^`]+`)/).forEach((part) => p.append(part.startsWith("`") ? h("code", {}, part.slice(1, -1)) : part));
  const actions = !action ? [] : Array.isArray(action[0]) ? action : [action];
  b.replaceChildren(icon(kind === "info" ? "i-info" : "i-warn"), p, ...actions.map(([t, fn]) => h("button.btn.small", { type: "button", onclick: fn }, t)));
  b.hidden = false;
}

const DOWNLOAD_GB = { "qwen4-35b": 36, "gpt-oss-20b": 12, "qwen35-4b": 3 };
const adviceKey = (a) => `advice:${a.kind}:${a.now}:${a.context}`;

/** The advice the server gives when the model runs badly on its PC (pace.py), as a banner's text and buttons. */
export function adviceBanner(a) {
  const later = ["Not now", () => { LS.set(adviceKey(a), true); applyStatus(); }];
  if (a.do === "other") return [`${a.text} Another PC on your network could run the AI instead.`, [["Choose PC", () => $("#settings-btn").click()], later]];
  if (a.do === "library") {
    const p = a.pick;
    return [`${a.text} ${p.name} suits this PC better${p.have ? " and is already here" : ` (${p.size_gb} GB to download)`}.`,
      [["Show me", () => openModelsPage("auto")], later]];
  }
  const what = a.do === "fit" ? "Fit it to this PC" : `Use ${a.model}`;
  return [a.text + (a.do === "model" ? ` ${a.model} is lighter and suits this PC better.` : ""), [[what, async () => {
    const text = a.do === "fit" ? `The model is loaded again with settings that fit this PC. Its chat memory${a.context ? ` (now ${Math.round(a.context / 1024)}k)` : ""} may get smaller, so long chats are condensed sooner. An answer that is going on waits and continues. You can change it back under Settings → Server → Resources.`
      : `${a.have ? "It is already on this PC." : `It is downloaded first, about ${DOWNLOAD_GB[a.model] || "?"} GB.`} Every AI that uses ${a.now} then uses ${a.model}; answers are quicker but simpler. ${a.now} stays on this PC, and you can change back in Settings.`;
    if (!(await ask({ title: `${what}?`, text, ok: what }))) return;
    try {
      await app.api.serverAction({ action: "adapt", ...(a.model ? { model: a.model } : {}) });
      toast(a.do === "fit" ? "Loading it again to fit this PC" : a.have ? `Changing to ${a.model}` : `Downloading ${a.model}. Progress: Settings → Server`);
    } catch (x) { toast(x.message, { error: true }); }
    app.pollStatus();
  }], later]];
}

let loading = null;                // the model load going on: {profile, since, at}; its time is kept for the next one

function applyStatus() {
  const st = app.status || {};
  const e = st.engine || {};
  const state = app.online ? e.state || "stopped" : "offline";
  $("#status-dot").dataset.state = state;
  $("#pill-profile").textContent = e.profile || "no profile";
  const label = { ready: e.model, loading: `loading ${e.model || ""}`.trim(), stopped: e.unloaded ? "unloaded" : "engine off", error: "engine error", offline: "offline" }[state] || "";
  $("#pill-model").textContent = label;
  $("#profile-pill").title = { ready: `Ready: ${e.model}`, loading: "Loading the model…", stopped: e.unloaded ? "Unloaded to free memory" : "The engine isn't running", error: e.error || "The engine reported an error", offline: "Can't reach the server" }[state] || "";
  if (!app.online && app.offlineReason) banner("error", `${app.offlineReason[0].toUpperCase()}${app.offlineReason.slice(1)} Retrying…`, ["Choose PC", () => $("#settings-btn").click()]);
  else if (!app.online) banner("error", "Lost the connection to the server. Retrying…", ["Retry", () => app.pollStatus().then(schedulePoll)]);
  else if (state === "stopped" && e.unloaded === "hung") banner("error", "The AI stopped responding again and again on this PC, so it was unloaded. Settings → Server has a report about this PC to copy.", ["Load model", () => app.loadModel()]);
  else if (state === "stopped" && e.unloaded) banner("info", e.unloaded === "idle"
    ? `The model was unloaded after ${e.idle_minutes} idle minutes to free memory. It loads again when you send a message.`
    : "The model is unloaded, so its memory is free. It loads again when you send a message.", ["Load now", () => app.loadModel()]);
  else if (state === "stopped") banner("warn", "The model isn't loaded.", ["Load model", () => app.loadModel()]);
  else if (state === "error") banner("error", `The engine stopped with an error${e.error ? `: ${e.error}` : ""}. Check .run/engine.log on the server.`, ["Retry", () => app.pollStatus().then(schedulePoll)]);
  else if (state === "loading") {
    if (!loading || loading.since !== e.loading_since || loading.profile !== e.profile) {
      loading = { profile: e.profile, since: e.loading_since, at: e.loading_since ? Math.min(Date.now(), e.loading_since * 1000) : Date.now() };
    }
    banner("info", `${loadText(e.model, Date.now() - loading.at, LS.get(`loadms:${e.profile}`, 0))}${e.note ? ` (${e.note})` : ""}. You can keep reading; sending waits until it's ready.`);
  } else if (waits(st).some((w) => w.mine && w.id)) {
    const w = waits(st).find((x) => x.mine && x.id);
    banner("info", `${w.text}.`, ["Cancel", () => cancelWait(w)]);
  } else if (st.lab?.restoring) {
    banner("info", `${restoreText(st.lab.restoring)}.`, isAdmin(st) ? ["Open it", () => openLab({ tab: "runs", run: st.lab.id })] : null);
  } else if (st.lab && ["queued", "running"].includes(st.lab.state)) {
    banner("info", `A test run is going (${st.lab.suite || "Model comparison"}, ${st.lab.done}/${st.lab.total})${st.lab.profile ? ` with ${st.lab.profile} loaded` : ""}. `
      + "Your chats still work; it waits between tests while you get an answer.", isAdmin(st) ? ["Open it", () => openLab({ tab: "runs", run: st.lab.id })] : null);
  } else if (state === "ready" && st.advice && isAdmin(st) && !LS.get(adviceKey(st.advice), false)) {
    banner("warn", ...adviceBanner(st.advice));
  } else banner(null);
  tellFailed(st);
  stopForSwitch();
  const chosen = waits(st).some((w) => w.mine && w.kind === "profile") ? st.switch?.profile : "";
  if (chosen) waitingProfile = chosen; // also when it was chosen before this page was loaded again
  if (waitingProfile && !waits(st).some((w) => w.mine && w.kind === "profile")) { // it went through, or was cancelled
    if (e.profile === waitingProfile) chatProfile(waitingProfile);
    else waitingProfile = "";
  }
  if (state === "ready" && wasState === "loading" && loading?.profile === e.profile) LS.set(`loadms:${e.profile}`, Date.now() - loading.at);
  if (state !== "loading") loading = null;
  if (state === "ready" && wasState !== "ready") loadLoras();
  if (state !== "ready") app.loras = null;
  const toolsKey = `${st.relay?.url || ""}|${st.auth?.user?.name || ""}|${st.auth?.user?.tools || ""}`;
  if (toolsKey !== app.toolsKey && app.booted) { app.toolsKey = toolsKey; loadTools(); }
  wasState = state;
  $("#lab-btn").hidden = !isAdmin(st) || !app.online;
  $("#models-btn").hidden = !isAdmin(st) || !app.online;
  $("#net-btn").hidden = !app.online;
  $("#logout-btn").hidden = !st.auth?.required || !!conn.token || ["this_pc", "open"].includes(st.auth?.user?.via);
  updateAttachAvailability();
  app.updateCtx();
  refreshDrawer();
  refreshStats();
}

async function loadLoras() {
  try { app.loras = (await app.api.loraList()) || []; } catch { app.loras = []; }
  refreshDrawer();
}

// ---------------------------------------------------------------- model in memory, server

/** Free the model's RAM/VRAM; the app stays usable and loads it again on the next message. */
app.unloadModel = async () => {
  if (isStreaming()) stop();
  try { await app.api.serverAction({ action: "unload" }); } catch (x) { toast(`Couldn't unload: ${x.message}`, { error: true }); return; }
  await app.pollStatus();
  schedulePoll();
  toast("Model unloaded. Its memory is free.");
};

app.loadModel = async ({ quiet = false } = {}) => {
  try { await app.api.serverAction({ action: "load", profile: app.status?.engine?.profile || undefined }); } catch (x) {
    if (x.status !== 409) { toast(`Couldn't load the model: ${x.message}`, { error: true }); return false; }
  }
  await app.pollStatus();
  schedulePoll();
  if (!quiet) toast(`Loading ${app.status?.engine?.model || "the model"}…`);
  return true;
};

/** Wait (polling) until the model is ready; false if it failed or stopped. */
async function waitReady(limitMs = 15 * 60000) {
  const t0 = Date.now();
  while (Date.now() - t0 < limitMs) {
    const s = app.status?.engine?.state;
    if (app.online && s === "ready") return true;
    if (app.online && (s === "error" || (s === "stopped" && Date.now() - t0 > 5000))) return false;
    await new Promise((r) => setTimeout(r, 1000));
    await app.pollStatus();
  }
  return false;
}

app.waitReady = waitReady; // chat.js: load-and-retry when an answer finds the model unloaded

app.shutDown = async () => {
  try { await app.api.serverAction({ action: "shutdown" }); } catch (x) { toast(`Couldn't shut down: ${x.message}`, { error: true }); return; }
  clearTimeout(pollTimer);
  app.booted = false;
  if (drawerOpen()) toggleDrawer(false);
  setView("unreach");
  $("#unreach-title").textContent = "The assistant is shut down";
  $("#unreach-text").textContent = "The model and the server have stopped, so their memory is free. Start it again with the desktop shortcut (or ai start app) on the server PC, then press Try again.";
}

// ---------------------------------------------------------------- profiles

app.switchProfile = async (name, { reload: force = false } = {}) => {
  const e = app.status?.engine || {};
  if (name === e.profile && e.state === "ready" && !force) return;
  const p = app.profiles?.profiles?.[name];
  if (!p) return;
  let reload = force || p.model !== e.model || e.state !== "ready", why = null;
  try { ({ reload, why } = await app.api.checkSwitch(name)); } catch { /* an older server: what the page can see itself */ }
  const answer = answerNow();
  if (answer || (reload && e.state === "ready")) {
    const text = switchText({ model: p.model, vision: app.profiles.models[p.model]?.vision, reload, why, mine: !!answer });
    if (!(await ask({ title: `Switch to ${name}?`, text, ok: "Switch" }))) return;
  }
  let sent;
  try { // a reload never cuts off someone else's answer or a test run: it waits, and can be cancelled meanwhile
    sent = await app.api.switchProfile(name, { wait: true });
  } catch (x) {
    toast(x.status === 409 ? "Already switching. Wait for it to finish." : `Couldn't switch: ${x.message}`, { error: true });
    return;
  }
  stopsFor = answer ? { id: sent?.id, answer } : null;
  if (sent?.waiting === false) stopForSwitch(true);
  await new Promise((r) => setTimeout(r, reload ? 700 : 0)); // the queue looks four times a second
  await app.pollStatus();
  schedulePoll();
  if (reload && !stopsFor && answer) { // its own answer was all it waited for, and has just been told to stop
    waitingProfile = name;
    toast(`${p.model} loads as soon as your answer has ended.`);
    return;
  }
  if (waits(app.status).some((w) => w.mine && w.kind === "profile")) {
    waitingProfile = name;
    toast("The model is in use. It switches as soon as it's free; the menu under the model's name shows what it waits for.", { ms: 8000 });
    return;
  }
  chatProfile(name);
  toast(reload ? `Loading ${p.model}…` : `Switched to ${name}`);
};

/** The answer this page is writing or watching, so that a later one isn't taken for it. */
const answerNow = () => (isStreaming() && app.chat ? `${app.chat.id}/${app.chat.messages.at(-1)?.id}` : "");
let stopsFor = null; // the switch the person said yes to while their answer was going: {id, answer}

/** Stop the person's own answer for their switch, but only once nothing else stands in its way. */
function stopForSwitch(applied = false) {
  if (!stopsFor) return;
  const sw = app.status?.switch;
  if (answerNow() !== stopsFor.answer) { stopsFor = null; return; } // it ended by itself, or another one began
  if (!applied && !(sw?.id === stopsFor.id && sw.state === "waiting" && sw.only)) return;
  stopsFor = null;
  stop();
}

let waitingProfile = "";
/** An empty chat takes the profile's own instructions and settings. */
function chatProfile(name) {
  waitingProfile = "";
  if (!app.chat || app.chat.messages.length) return;
  app.chat.settings = defaultSettings(name);
  app.chat.profile = name;
  app.renderEmpty();
}

function profileMenu() {
  const P = app.profiles;
  if (!P) return;
  const cur = app.status?.engine?.profile;
  showMenu($("#profile-pill"), menuItems(P, cur));
}

function menuItems(P, cur) {
  return [{ header: "Profile" }, ...Object.entries(P.profiles).map(([name, p]) => ({
    label: name, sub: `${p.model}${P.models[p.model]?.vision ? " · vision" : ""}`, checked: name === cur, icon: "i-chip",
    onClick: () => app.switchProfile(name),
  })), ...(app.online ? resourceItems(app.status, isAdmin(app.status)) : []),
  "hr", app.online && isAdmin(app.status) ? { label: "Pick for me…", sub: "the best model for this PC", icon: "i-bolt", onClick: () => openModelsPage("auto") } : null,
  modelMenuItem(), { label: "Profile settings…", icon: "i-sliders", onClick: () => toggleDrawer(true) }].filter(Boolean);
}

function modelMenuItem() {
  const s = app.status?.engine?.state;
  if (!app.online) return null;
  if (s === "ready") return { label: "Free memory", sub: "unload the model until the next message", icon: "i-power", onClick: () => app.unloadModel() };
  if (s === "stopped" || s === "error") return { label: "Load model", icon: "i-bolt", onClick: () => app.loadModel() };
  return null;
}

function defaultSettings(name) {
  const p = app.profiles?.profiles?.[name || app.status?.engine?.profile] || {};
  return { system: p.system || "", temperature: p.temperature ?? 0.7, top_p: p.top_p ?? 0.9, reasoning: "collapse" };
}

// ---------------------------------------------------------------- chats

/** The choices for long chats (Settings, This chat), as set: what new chats start with is kept on this device. */
const condenseChoice = (s) => Object.fromEntries(["compact", "condense", "condenseMine", "condenseAt", "condenseKeep"]
  .filter((k) => s?.[k] !== undefined).map((k) => [k, structuredClone(s[k])]));
app.setCondenseDefault = (on) => app.setPref("condense", on ? condenseChoice(app.chat.settings) : undefined);
app.condenseIsDefault = () => {
  const look = (s) => JSON.stringify([s?.compact !== false, KINDS.map((k) => kindOn(s, k.id)), startShare(s), keepOf(s)]);
  return look(app.chat?.settings) === look(prefs.condense);
};

function newChatObj() {
  const profile = profileNow(app) || app.profiles?.default || "chat";
  return { id: uid("c"), version: 1, title: "", created: 0, updated: 0, pinned: false, profile,
    model: app.status?.engine?.model || "", settings: { ...defaultSettings(profile), ...condenseChoice(prefs.condense) }, messages: [] };
}

function normalize(c) {
  c.settings = { ...defaultSettings(c.profile), ...(c.settings || {}) };
  c.messages = c.messages || [];
  return c;
}

function setTitle() {
  const t = app.chat.title || (app.chat.messages.length ? fallbackTitle(app.chat) : "New chat");
  $("#chat-title").textContent = t;
  document.title = app.chat.messages.length ? `${t} · YSSLabs` : "YSSLabs";
}

function openChatObj(c, { focus = true } = {}) {
  saveDraft();
  if (app.chat?.id !== c.id) stopImproving(); // its card belongs to the chat that is left; the message stays in that chat's draft
  app.chat = normalize(c);
  settleEvents(app.chat);
  history.replaceState(null, "", c.created ? `#/c/${c.id}` : location.pathname + location.search);
  renderThread();
  setTitle();
  updateToolsBtn();
  updateHelpBtn();
  $("#input").value = LS.get(`draft:${c.id}`, "");
  autosize();
  pending.length = 0;
  renderAtts();
  markActive();
  refreshDrawer();
  closeMobileSb();
  if (focus && !coarse) $("#input").focus();
  app.liveChatOpened?.();
  attachRuns(app.chat); // an answer for this chat still running on the PC: show it
}
app.openChat = (c) => openChatObj(c, { focus: false });
app.openById = (id) => openChat(id);

async function openChat(id) {
  if (app.chat?.id === id) { closeMobileSb(); return; }
  if (isStreaming()) leave(); // an answer running on the PC carries on
  try {
    const c = await app.store.get(id);
    if (!c) throw new ApiError(404, "not_found", "gone");
    openChatObj(c);
  } catch (e) {
    toast(e.status === 404 ? "That chat doesn't exist any more." : "Couldn't open that chat.", { error: true });
    refreshList();
  }
}

function newChat() {
  if (isStreaming()) leave();
  if (app.chat && !app.chat.messages.length) { closeMobileSb(); $("#input").focus(); return; }
  openChatObj(newChatObj());
}

const saveTimers = new Map();
app.saveChat = (chat) => {
  if (!chat.messages.length) return;
  if (watchingChat(chat.id)) return; // the PC is writing this chat's answer: it saves the chat, not this device
  clearTimeout(saveTimers.get(chat.id));
  const store = app.store; // the chat belongs where it was opened, even if the mode changes meanwhile
  saveTimers.set(chat.id, setTimeout(async () => {
    saveTimers.delete(chat.id);
    try {
      const r = await store.put(chat);
      if (!r.synced) toast("Saved on this device. It will sync when the server is back.");
    } catch (e) {
      toast(`Couldn't save this chat: ${e.message}`, { error: true });
    }
    refreshList();
  }, 500));
  if (app.chat === chat && location.hash !== `#/c/${chat.id}`) history.replaceState(null, "", `#/c/${chat.id}`);
};

/** Save now (no debounce) and wait: the AI PC is about to read this chat, or the runner page is about to finish. */
app.flushSave = async (chat) => {
  clearTimeout(saveTimers.get(chat.id));
  saveTimers.delete(chat.id);
  const r = await app.store.put(chat);
  if (!r.synced) throw new Error("the server didn't get the chat");
  if (app.chat === chat && location.hash !== `#/c/${chat.id}`) history.replaceState(null, "", `#/c/${chat.id}`);
  refreshList();
};

app.titleChanged = (chat) => {
  if (chat === app.chat) setTitle();
  const row = $(`.chat-row[data-id="${chat.id}"] a span`);
  if (row) row.textContent = chat.title;
};

app.chatSettingsChanged = (done) => {
  if (done) app.saveChat(app.chat);
  app.updateCtx();
};
app.rerender = () => renderThread({ keepScroll: true });

async function renameChat(id) {
  const c = id === app.chat.id ? app.chat : await app.store.get(id);
  if (!c) return;
  const t = await ask({ title: "Rename chat", input: c.title || fallbackTitle(c), ok: "Rename" });
  if (!t) return;
  c.title = t;
  if (c === app.chat) setTitle();
  app.saveChat(c);
  if (c !== app.chat) setTimeout(refreshList, 600);
}

async function togglePin(id) {
  const c = id === app.chat.id ? app.chat : await app.store.get(id);
  if (!c) return;
  c.pinned = !c.pinned;
  app.saveChat(c);
}

const pendingDeletes = new Map();
function deleteChat(id) {
  const timer = setTimeout(async () => {
    pendingDeletes.delete(id);
    try { await app.store.del(id); } catch (e) { toast(`Couldn't delete: ${e.message}`, { error: true }); }
    refreshList();
  }, 8000);
  pendingDeletes.set(id, timer);
  if (app.chat.id === id) { if (isStreaming()) leave(); openChatObj(newChatObj()); }
  refreshList();
  toast("Chat deleted", { action: "Undo", ms: 8000, onAction: () => { clearTimeout(pendingDeletes.get(id)); pendingDeletes.delete(id); refreshList(); } });
}

/** Chats the server moved to the chat trash (forgotten together with their memory): close and forget them here. */
app.chatsRemoved = async (ids) => {
  for (const id of ids || []) {
    if (app.store?.pending?.has(id)) { app.store.pending.delete(id); try { await app.store.b.del(id, "outbox"); } catch { /* already gone */ } }
  }
  if ((ids || []).includes(app.chat?.id)) { if (isStreaming()) leave(); openChatObj(newChatObj()); }
  refreshList();
};

function chatMarkdown(c) {
  const out = [`# ${c.title || fallbackTitle(c)}`, ""];
  for (const m of c.messages) {
    out.push(m.role === "user" ? "## You" : `## Assistant${m.model ? ` (${m.model})` : ""}`, "");
    for (const a of m.attachments || []) out.push(`*Attached: ${a.name}*`, "");
    out.push(m.content || (m.error ? `*Error: ${m.error}*` : ""), "");
  }
  return out.join("\n");
}

async function exportChat(id, kind) {
  const c = id === app.chat.id ? app.chat : await app.store.get(id);
  if (!c) return;
  const name = (c.title || "chat").replace(/[^\w\- ]+/g, "").trim().replace(/\s+/g, "-").toLowerCase() || "chat";
  if (kind === "md") download(`${name}.md`, chatMarkdown(c), "text/markdown");
  else download(`${name}.json`, JSON.stringify(c, null, 2));
}

// ---------------------------------------------------------------- sidebar list

let listQ = "", listItems = [], listSeq = 0;

async function refreshList() {
  if (!app.store) return;
  const seq = ++listSeq;
  let items;
  try { items = await app.store.list(listQ); } catch (e) {
    if (seq === listSeq && !listItems.length) $("#chat-list").replaceChildren(h("p.list-empty", {}, "Couldn't load your chats."));
    return;
  }
  if (seq !== listSeq) return;
  listItems = items.filter((c) => !pendingDeletes.has(c.id));
  const unsynced = app.store.unsynced();
  const box = $("#chat-list");
  if (!listItems.length) {
    box.replaceChildren(h("p.list-empty", {}, listQ ? `No chats match “${listQ}”` : "No chats yet. Your conversations will show up here."));
    return;
  }
  const groups = new Map();
  for (const c of listItems) {
    const g = c.pinned ? "Pinned" : dayGroup(c.updated || c.created || 0);
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(c);
  }
  const order = [...groups.keys()].sort((a, b) => (a === "Pinned" ? -1 : b === "Pinned" ? 1 : 0));
  box.replaceChildren(...order.map((g) => h("div.group", {}, h("h3", {}, g), ...groups.get(g).map((c) => {
    const row = h("div.chat-row", { dataset: { id: c.id } },
      h("a", { href: `#/c/${c.id}`, title: c.title, onclick: (e) => { e.preventDefault(); openChat(c.id); } },
        c.pinned ? icon("i-pin") : null, h("span", {}, c.title || "New chat"),
        unsynced.has(c.id) ? h("i.unsynced", { title: "Not synced to the server yet" }) : null),
      iconBtn("i-more", `Options for ${c.title}`, (e) => {
        e.stopPropagation();
        showMenu(e.currentTarget, [
          { label: "Rename", icon: "i-edit", onClick: () => renameChat(c.id) },
          { label: c.pinned ? "Unpin" : "Pin", icon: "i-pin", onClick: () => togglePin(c.id) },
          { label: "Export as Markdown", icon: "i-download", onClick: () => exportChat(c.id, "md") },
          { label: "Export as JSON", icon: "i-download", onClick: () => exportChat(c.id, "json") },
          "hr",
          { label: "Delete", icon: "i-trash", danger: true, onClick: () => deleteChat(c.id) },
        ], { align: "start" });
      }, { class: "icon-btn row-more", "aria-haspopup": "menu" }));
    return row;
  }))));
  markActive();
}

function markActive() {
  $$(".chat-row").forEach((r) => r.classList.toggle("active", r.dataset.id === app.chat?.id));
  $$(".chat-row a").forEach((a) => a.removeAttribute("aria-current"));
  $(`.chat-row[data-id="${app.chat?.id}"] a`)?.setAttribute("aria-current", "page");
}

function toggleSidebar() {
  if (narrow()) {
    const open = $("#app").dataset.mobileSb !== "open";
    $("#app").dataset.mobileSb = open ? "open" : "";
    $("#scrim").hidden = !open;
    if (open) $("#search").focus({ preventScroll: true });
  } else {
    app.setPref("sidebar", $("#app").dataset.sidebar === "closed" ? "open" : "closed");
  }
}
function closeMobileSb() {
  if ($("#app").dataset.mobileSb === "open") { $("#app").dataset.mobileSb = ""; if (!drawerOpen() || !narrow()) $("#scrim").hidden = true; }
}

// ---------------------------------------------------------------- history storage

async function makeStore() {
  const serverOk = !!app.status?.storage?.server;
  let mode = LS.get("history_mode", serverOk ? "server" : "device");
  if (mode === "server" && !serverOk) mode = "device";
  if (mode === "server") {
    const s = new ServerStore(app.api, app.device.backend);
    await s.init();
    app.store = s;
  } else app.store = new DeviceStore(app.device.backend, app.device.persistent);
  updateStoreBadge();
}

function updateStoreBadge() {
  const b = $("#store-badge");
  const server = app.store.mode === "server";
  b.querySelector("use").setAttribute("href", server ? "#i-server" : "#i-device");
  b.querySelector("span").textContent = server ? "Saved on the server" : app.device.persistent ? "Saved on this device" : "Not saved (private window)";
}

app.setHistoryMode = async (mode) => {
  if (mode === app.store.mode) return;
  if (mode === "device") {
    const ok = await ask({ title: "Keep chats on this device only?", text: "New chats stay in this browser. Your server chats aren't deleted; use “Copy to this device” to bring them along.", ok: "Use this device" });
    if (!ok) return refreshDrawer();
  }
  LS.set("history_mode", mode);
  await makeStore();
  openChatObj(newChatObj());
  refreshList();
  refreshDrawer();
};

app.moveChats = async (target) => {
  try {
    if (target === "device") {
      const all = await app.api.exportChats();
      for (const c of all) await app.device.backend.put(c);
      toast(`Copied ${all.length} chat${all.length === 1 ? "" : "s"} to this device`);
    } else {
      const all = await app.device.backend.all();
      if (!all.length) return toast("There are no chats on this device to copy.");
      const r = await app.api.importChats(all);
      toast(`Copied ${r?.imported ?? all.length} chat${all.length === 1 ? "" : "s"} to the server`);
    }
    refreshList();
  } catch (e) { toast(`Couldn't copy chats: ${e.message}`, { error: true }); }
};

app.exportAll = async () => {
  try {
    const all = await app.store.all();
    download(`ysslabs-chats-${new Date().toISOString().slice(0, 10)}.json`, JSON.stringify(all, null, 1));
  } catch (e) { toast(`Export failed: ${e.message}`, { error: true }); }
};

app.clearDevice = async () => {
  await new DeviceStore(app.device.backend, app.device.persistent).clear();
  if (app.store.mode === "device") { openChatObj(newChatObj()); refreshList(); }
};

app.setConnection = (base, token) => {
  if (base && !/^https?:\/\/[^\s/]+/i.test(base)) return toast("The address should look like http://192.168.1.20:8080", { error: true });
  conn.base = base.replace(/\/+$/, "");
  conn.token = token;
  LS.set("conn", conn);
  location.reload();
};

app.logout = async () => {
  try { await app.api.logout(); } catch { /* ignore */ }
  if (conn.token) { conn.token = ""; LS.set("conn", conn); }
  location.reload();
};

// ---------------------------------------------------------------- empty state, context meter, misc hooks

const emptyEl = $("#empty");
app.renderEmpty = () => {
  const $e = (sel) => emptyEl.querySelector(sel);
  const prof = profileNow(app) || app.profiles?.default || "chat";
  $e("#greeting").textContent = greeting();
  const p = app.profiles?.profiles?.[prof];
  $e("#empty-sub").textContent = p ? `${prof[0].toUpperCase() + prof.slice(1)} profile · ${p.description || p.model}` : "Private AI on your own hardware. Nothing leaves your network.";
  const list = SUGGEST[prof] || SUGGEST.chat;
  $e("#suggest").replaceChildren(...list.map(([b, s, prompt]) => h("button", { type: "button", onclick: () => {
    const inp = $("#input");
    inp.value = prompt;
    autosize();
    inp.focus();
    inp.setSelectionRange(prompt.length, prompt.length);
  } }, h("b", {}, b), h("span", {}, s))), h("button.suggest-more", { type: "button", onclick: () => openTemplates(app) }, icon("i-book"), "All prompt templates"));
};

/** A template goes into the message box; the first blank that is still open is selected, ready to type over. */
app.putInMessage = (text) => {
  const inp = $("#input"), had = inp.value.trim();
  document.querySelector("#models-page:not([hidden]) #models-close")?.click();
  inp.value = had && had !== text ? `${text}\n\n${had}` : text;
  autosize();
  updateSendState();
  saveDraft();
  app.updateCtx();
  inp.focus();
  const gap = /\[[^\]\n]{2,60}\]/.exec(inp.value);
  if (gap) inp.setSelectionRange(gap.index, gap.index + gap[0].length); else inp.setSelectionRange(inp.value.length, inp.value.length);
};

/** A role becomes this chat's system prompt. */
app.useRole = (text, title) => {
  const s = app.chat?.settings;
  if (!s) return;
  const old = s.system;
  const set = (v) => { s.system = v; app.chatSettingsChanged(true); refreshDrawer(); };
  set(text);
  toast(`This chat works as “${title}” from the next message.${app.chat.messages.length ? " The AI reads the chat again once for it." : ""}`, { action: "Undo", onAction: () => set(old), ms: 7000 });
};

app.updateCtx = () => {
  const nctx = app.status?.engine?.n_ctx || 0;
  const ctx = $("#ctx");
  if (!app.chat || !nctx) { ctx.hidden = true; return; }
  ctx.hidden = false;
  const now = isStreaming() ? liveUsed() : null;   // while an answer streams: the engine's live count
  let used;
  if (now !== null) used = now;
  else {
    // what the next message will send, plus what is typed so far (the last answer's own count is shown in the panel)
    app.ctxTyped = estTokens($("#input").value);
    used = (app.chat.messages.length ? nextUse(app.chat) : estTokens(app.chat.settings.system)) + app.ctxTyped;
  }
  app.ctxUsed = used;
  const pct = Math.min(100, (used / nctx) * 100);
  $("#ctx-fill").style.width = `${pct.toFixed(1)}%`;
  $("#ctx-text").textContent = meterText(used, nctx);
  if (livePhase()) ctx.dataset.live = livePhase().phase; else delete ctx.dataset.live;
  refreshPanel();
  ctx.dataset.level = pct > 90 ? "full" : pct > 75 ? "warn" : "";
  const busy = isCompacting(app.chat);
  if (busy) ctx.dataset.busy = ""; else delete ctx.dataset.busy;
  const auto = app.chat.settings.compact !== false;
  const mine = app.chat.settings.condenseMine === true;
  const whose = mine ? "older parts, your messages included as you chose," : "older parts of the chat";
  const start = startShare(app.chat.settings) * 100;
  ctx.title = `This chat uses about ${fmtNum(used)} of the model's ${fmtNum(nctx)}-token memory.`
    + (busy ? ` Condensing ${whose.replace(/,$/, "")}…`
      : pct > start ? (auto ? ` ${whose[0].toUpperCase() + whose.slice(1)} will be condensed.` + (mine ? "" : " Your messages stay word for word.")
        : " Older messages will be left out.") : "");
};

app.compactingChanged = (chat) => { if (chat === app.chat) app.updateCtx(); };
app.breakdown = breakdown;
app.isCompacting = isCompacting;
app.compactInfo = compactInfo;
app.lastAnswerUse = lastAnswerUse;
app.stopCompact = (chat) => stopCompact(chat);
app.setCondenseMine = (yes) => setCondenseMine(app.chat, yes);
app.setCondenseKind = (kind, on) => setCondenseKind(app.chat, kind, on);
app.isBusy = () => isStreaming();
app.compactNow = async () => {
  if (isCompacting(app.chat)) return;
  if (await maybeCompact(app.chat, { force: true }) === null) {
    toast(isStreaming() ? "An answer is being written: it condenses its older actions by itself when it needs the room."
      : "Nothing to condense: what is left is short, recent, or switched off in Settings.");
  }
};

app.setStreaming = (on) => {
  const b = $("#send");
  b.dataset.mode = on ? "stop" : "";
  b.querySelector("use").setAttribute("href", on ? "#i-stop" : "#i-send");
  b.setAttribute("aria-label", on ? "Stop" : "Send");
  b.title = on ? "Stop (Esc)" : "Send (Enter)";
  // while an answer works, what you type is a note for it (Steer, Enter) instead of a new message
  $("#input").placeholder = on ? "Add a note to steer it…" : "Message YSSLabs…";
  updateSendState();
  drawPlanBar();
};

app.recordSpeed = (s) => {
  app.lastStats = s;
  if (s?.predicted_per_second) {
    app.speedHistory.push(+s.predicted_per_second.toFixed(2));
    app.speedHistory = app.speedHistory.slice(-20);
    LS.set("speeds", app.speedHistory);
  }
  refreshStats();
};

app.announce = (text) => {
  const a = $("#announce");
  a.textContent = "";
  setTimeout(() => { a.textContent = text; }, 50);
};

// ---------------------------------------------------------------- composer & attachments

const pending = []; // {id, name, size, kind, state: reading|ready|error, att, note}

function autosize() {
  const t = $("#input");
  t.style.height = "auto";
  const max = parseFloat(getComputedStyle(t).lineHeight) * 12 || 300;
  t.style.height = `${Math.min(t.scrollHeight, max)}px`;
  t.style.overflowY = t.scrollHeight > max ? "auto" : "hidden";
}

let draftTimer = 0;
function saveDraft() {
  if (!app.chat) return;
  const v = $("#input").value;
  if (v.trim()) LS.set(`draft:${app.chat.id}`, v); else LS.del(`draft:${app.chat.id}`);
}

let loadingForSend = false; // a message is waiting for the model to load

function updateSendState() {
  const busy = pending.some((p) => p.state === "reading");
  const has = $("#input").value.trim() || pending.some((p) => p.state === "ready");
  $("#send").disabled = !isStreaming() && (busy || !has || loadingForSend);
  const sb = $("#steer-btn");
  if (sb) sb.hidden = !(isStreaming() && canSteer() && ($("#input").value.trim() || pending.some((p) => p.marks)));
}

/** Send what's in the box to the running answer as a note (it carries on, taking it into account). */
async function steerNow() {
  const inp = $("#input");
  const text = inp.value.trim(), marks = pending.filter((p) => p.marks);
  if ((!text && !marks.length) || !canSteer()) return;
  // a note is words only: what was marked in the live browser goes along in words, its picture can't
  const note = [text || "Look at what I marked.", ...marks.map((p) => p.att.text)].join("\n\n");
  if (marks.length && note.length > 4000) return toast("Too much for one note: write less, mark fewer things, or send it when the answer is done.", { error: true }); // never cut unsaid
  inp.value = "";
  LS.del(`draft:${app.chat.id}`);
  autosize();
  updateSendState();
  if (await steer(note)) {
    for (const p of pending.filter((x) => marks.includes(x) || (marks.length && x.name === "Marked page.jpg"))) pending.splice(pending.indexOf(p), 1);
    renderAtts();
    toast("Note sent. It goes in at the next safe point; the answer keeps going.");
  }
  else if (!inp.value.trim()) { inp.value = text; autosize(); updateSendState(); }
}

function renderAtts() {
  const row = $("#att-row");
  row.hidden = !pending.length;
  row.replaceChildren(...pending.map((p) => {
    const a = p.att;
    const sub = p.state === "reading" ? (p.note || "Reading…") : p.state === "error" ? p.note
      : a.kind === "pdf" ? `PDF · ${a.pages} pages${a.truncated ? " · cut to fit" : ""}`
        : a.kind === "image" ? `${a.width}×${a.height}` : `${fmtBytes(a.size)}${a.truncated ? " · cut to fit" : ""}`;
    return h("div.chip" + (p.state === "error" ? ".err" : a?.truncated ? ".warn" : ""), { title: p.name },
      a?.kind === "image" ? h("img", { src: a.dataUrl, alt: "" }) : h("span.ico", {}, icon(p.kind === "pdf" ? "i-pdf" : p.kind === "image" ? "i-image" : "i-file")),
      chipText(p.name, sub),
      iconBtn("i-x", `Remove ${p.name}`, () => { pending.splice(pending.indexOf(p), 1); renderAtts(); }));
  }));
  updateSendState();
}

/** Marks made in the live browser (livebrowser.js): they wait with the message, in words and maybe as a picture. */
app.addMarks = (text, picture) => {
  const name = "Marked in the browser.txt";
  pending.push({ id: uid(), name, size: text.length, kind: "text", state: "ready", marks: true, att: { kind: "text", name, size: text.length, text, lang: "text", truncated: false } });
  renderAtts();
  if (picture) addFiles([picture]);
  $("#input").focus();
};

async function addFiles(files) {
  const vision = !!app.status?.engine?.vision;
  for (const file of files) {
    if (pending.length >= 10) { toast("Up to 10 attachments per message.", { error: true }); break; }
    const kind = isImage(file) ? "image" : /pdf$/i.test(file.type) || /\.pdf$/i.test(file.name) ? "pdf" : "text";
    const p = { id: uid(), name: file.name || "pasted image", size: file.size, kind, state: "reading", att: null };
    pending.push(p);
    renderAtts();
    try {
      if (kind === "text" && file.size > 20 * TEXT_MAX) throw new Error("too large to read as text");
      p.att = await readAttachment(file, { vision, onProgress: (i, n) => { p.note = `Reading page ${i} of ${n}…`; renderAtts(); } });
      p.state = "ready";
    } catch (e) {
      p.state = "error";
      p.note = e.message || "couldn't read this file";
    }
    renderAtts();
  }
}

// ---------------------------------------------------------------- tools (actions on a computer)

async function loadTools() {
  try { app.toolsInfo = await app.api.tools(); } catch { app.toolsInfo = null; }
  updateToolsBtn();
  refreshDrawer();
}

function updateToolsBtn() {
  app.updateCtx(); // with tools or without: another request, so another size
  const b = $("#tools-btn");
  const info = app.toolsInfo;
  const any = info && (info.allowed || info.ai_pc?.allowed);
  b.hidden = !info || (!any && !info.reason);
  const st = app.chat && toolState(app.chat);
  b.classList.toggle("on", !!st);
  b.setAttribute("aria-pressed", String(!!st));
  b.title = st ? `Tools on: the assistant can look at files and, with your OK, change things on ${st.host}`
    : any ? "Tools off for this chat" : info?.reason || "";
  const p = $("#perms-btn");
  p.hidden = !any;
  const pm = currentMode();
  p.classList.toggle("warn", risky(pm)); // a red dot while the assistant asks less than Standard
  p.title = `Permissions · ${modeOf(pm).name} (${modeOf(pm).risk}). What's allowed, revoke all`;
}
app.updateToolsBtn = updateToolsBtn;
app.loadTools = loadTools;

/** Prompt helper and chains (Settings, Chains and helpers): what is there, and what this chat uses. */
async function loadChains() {
  try { app.chainsInfo = await app.api.chains(); } catch { app.chainsInfo = null; }
  updateHelpBtn();
}

function updateHelpBtn() {
  const b = $("#help-btn"), info = app.chainsInfo, c = app.chat;
  drawPlanBar();
  if (!b) return;
  b.hidden = !info;
  const chain = c?.settings?.chain && info?.chains?.find((x) => x.id === c.settings.chain);
  const on = improveOn(app, c);
  const plan = !!c?.settings?.plan;
  const subs = !!(info?.calls?.on && c && c.settings.subagents === true);
  b.classList.toggle("on", !!(chain || on || plan || subs));
  b.title = [plan ? "Planning together" : "", chain ? `Chain: ${chain.name}` : "", on ? "Your prompts are improved before they are sent" : "", subs ? "Sub-agents on" : ""].filter(Boolean).join(" · ") || "Plan together, sub-agents, prompt helper and chains";
}

/** Sub-agents in this chat: {on, can, why}. can: the switch works here (calling other AIs is allowed, or this admin may allow it). */
function subState(c = app.chat) {
  const info = app.chainsInfo, allowed = !!info?.calls?.on && !!app.toolsInfo?.call_tools?.some((t) => t.function.name === "ask_model");
  if (allowed) return { on: subOn(c), can: true };
  if (info?.can_edit) return { on: false, can: true, why: "Off for the whole assistant: this switches it on" };
  return { on: false, can: false, why: c?.settings?.tools === false ? "Tools are off in this chat" : "Off. An admin can allow it in Settings" };
}

/** Sub-agents on or off for this chat. An admin switching them on while calling other AIs is off allows that first. */
async function setSubagents(on) {
  const c = app.chat, info = app.chainsInfo;
  if (on && !info?.calls?.on) {
    if (!info?.can_edit) return;
    try {
      app.chainsInfo = await app.api.chainsAction({ action: "calls", version: info.version, calls: { ...info.calls, on: true } });
      app.chainsChanged?.(app.chainsInfo);
      await app.loadTools?.();
    } catch (e) { toast(`Not switched on: ${e.message}`); return; }
  }
  c.settings.subagents = on;
  if (c.created) app.saveChat(c);
  updateHelpBtn();
  toast(on ? "Sub-agents on: the AI can hand parts of the job to helpers with a fresh memory" : "Sub-agents off in this chat");
}

/** Planning together on or off for this chat (plan.js). */
function setPlanning(on) {
  const c = app.chat;
  c.settings.plan = on || undefined;
  if (c.created) app.saveChat(c);
  updateHelpBtn();
}

/** On the planning line: sub-agents on or off for this chat, with one click. Not there when they can't be used. */
function subBtn() {
  const s = subState();
  if (!s.can || isStreaming()) return null;
  return h("button.btn.small", { type: "button", "aria-pressed": String(s.on), title: s.why || "Sub-agents look through files for the plan and bring back short reports, so the planning AI's memory stays free",
    onclick: () => setSubagents(!s.on) }, s.on ? "Sub-agents: on" : "Sub-agents: off");
}

/** The line over the message box while a plan is being made. */
function drawPlanBar() {
  const bar = $("#plan-bar"), c = app.chat;
  if (!bar) return;
  bar.hidden = !c?.settings?.plan;
  if (bar.hidden) return;
  const at = c.messages.findLast((m) => m.role === "assistant" && m.plan && m.content), begun = !!at;
  const asks = begun && readReply(at.content).kind !== "plan"; // with a plan on the screen there is nothing to hurry
  bar.replaceChildren(...[h("span", {}, h("b", {}, "Planning together. "), begun ? "Nothing is changed until you press Start."
    : "Say what you want done. The AI asks, then writes a plan. Nothing is changed until you press Start."),
  asks && !isStreaming() ? h("button.btn.small", { type: "button", onclick: () => app.sendWords(NOW_TEXT, { plan: true }) }, "Write the plan now") : null,
  subBtn(),
  isStreaming() ? null : h("button.btn.small", { type: "button", onclick: () => setPlanning(false) }, "Stop planning")].filter(Boolean));
}
app.chainsChanged = (page) => { if (page) app.chainsInfo = page; updateHelpBtn(); }; // settings/chains.js reads the tools again itself

async function helpMenu() {
  await loadChains();
  const info = app.chainsInfo, c = app.chat;
  if (!info) return;
  const set = (k, v) => { c.settings[k] = v; if (c.created) app.saveChat(c); updateHelpBtn(); };
  const on = improveOn(app, c), P = app.profiles?.profiles || {};
  const can = info.chains.filter((x) => x.on && x.steps.some((s) => s.on !== false));
  const sub = subState(c);
  showMenu($("#help-btn"), [{ header: "Big jobs" },
    { label: "Plan it together", sub: "It asks questions and writes a plan with you. Then it works through the plan", checked: !!c.settings.plan, onClick: () => setPlanning(!c.settings.plan) },
    { label: "Use sub-agents", sub: sub.why || "It can hand parts of the job to helpers with a fresh memory, also while planning. They report back",
      checked: sub.on, disabled: !sub.can, onClick: () => setSubagents(!sub.on) },
    "hr", { header: "Before you send" },
    { label: "Improve my prompts", sub: info.improve?.mode === "straight" ? "An AI expands your message and sends it" : "An AI expands your message; you see it first", checked: on, disabled: !!chainSays(app, c),
      ...(chainSays(app, c) ? { sub: `The chain picked below ${on ? "always" : "never"} does this. Change it in Settings` } : {}), onClick: () => set("improve", !on) },
    "hr", { header: "Who answers in this chat" },
    { label: "One AI", sub: "A normal answer", checked: !can.some((x) => x.id === c.settings.chain), onClick: () => set("chain", undefined) },
    ...can.map((x) => {
      const gone = x.steps.filter((s) => s.on !== false && s.profile && !P[s.profile]).map((s) => s.profile);
      return { label: x.name, sub: gone.length ? `Needs ${gone.join(", ")}, which isn't here` : [...(x.improve === "on" ? ["Improve my message"] : []), ...x.steps.filter((s) => s.on !== false).map((s) => s.name)].join(" → "),
        disabled: gone.length > 0, checked: x.id === c.settings.chain, onClick: () => set("chain", x.id) };
    }),
    // asking for it in words does nothing while this is off: say where the switch is
    ...(info.calls?.on ? [] : ["hr", { label: "Ask for a chain in words",
      sub: info.can_edit ? "Off. Switch on “Calling other AIs” in Settings" : "Off. An admin can switch it on in Settings",
      onClick: () => openSettingsGroup("chains") }])], { align: "start" });
}

function toolsMenu() {
  const info = app.toolsInfo || {};
  const c = app.chat;
  const st = toolState(c);
  const set = (k, v) => { c.settings[k] = v; c.updated = c.updated || 0; if (c.created) app.saveChat(c); updateToolsBtn(); refreshDrawer(); };
  const items = [{ header: "Actions on a computer" }];
  if (!info.allowed && !info.ai_pc?.allowed) {
    items.push({ label: "Not available", sub: info.reason || "Your account can't use tools.", icon: "i-lock", disabled: true });
  } else {
    items.push({ label: "Let the assistant use tools", sub: "Reading files runs on its own; changes and commands ask you first",
      checked: c.settings.tools !== false, onClick: () => set("tools", c.settings.tools === false) });
    if (info.allowed) {
      items.push({ label: `May use: ${accessWords(info.access)}`, sub: "Share folders or allow the whole PC in Settings", icon: "i-folder",
        onClick: () => app.openToolsLog?.(false) });
    }
    if (info.ai_pc) {
      items.push("hr", { header: "Run actions on" },
        { label: `This PC · ${info.host}`, sub: info.allowed ? "" : info.reason, checked: (st?.target || c.settings.toolsOn || "here") === "here",
          disabled: !info.allowed, onClick: () => set("toolsOn", "here") },
        { label: `The AI PC · ${info.ai_pc.host || info.ai_pc.name}`, sub: info.ai_pc.allowed ? "" : info.ai_pc.reason,
          checked: c.settings.toolsOn === "ai_pc", disabled: !info.ai_pc.allowed, onClick: () => set("toolsOn", "ai_pc") });
    }
  }
  items.push("hr", { header: "In the answer" },
    { label: "Diagrams and files to download", sub: "PDF, Excel, Word and more. Works with every model and changes nothing on your PC", checked: c.settings.makes !== false,
      onClick: () => set("makes", c.settings.makes === false ? undefined : false) });
  items.push("hr", { label: `Permissions · ${modeOf(currentMode()).name}`, sub: "When to ask, what's allowed, revoke all", icon: "i-lock", onClick: openPerms },
    { label: "Activity log", sub: "Everything the assistant ran", icon: "i-info", onClick: () => app.openToolsLog?.() });
  showMenu($("#tools-btn"), items, { align: "start" });
}

function updateAttachAvailability() {
  const v = !!app.status?.engine?.vision;
  $("#attach-btn").title = v ? "Attach files, PDFs or images" : "Attach files or PDFs (this model can't see images)";
}

function attachMenu() {
  const v = !!app.status?.engine?.vision;
  showMenu($("#attach-btn"), [
    { label: "Files, code or PDFs", sub: "Text is read on this device", icon: "i-file", onClick: () => $("#file-any").click() },
    { label: "Prompt template", sub: "Ready-made messages and roles", icon: "i-book", onClick: () => openTemplates(app) },
    { label: "Images", sub: v ? "For the vision model" : "This model can't see images. Use qwen36-35b with vision.", icon: "i-image", disabled: !v, onClick: () => $("#file-img").click() },
  ], { align: "start" });
}

/** The model is loaded (loads it first when it isn't): false when that didn't work. What is typed stays in the box meanwhile. */
async function readyToSend() {
  const es = app.status?.engine?.state;
  if (!app.online || (es !== "stopped" && es !== "loading")) return true;
  loadingForSend = true;
  updateSendState();
  try {
    if (es === "stopped" && !(await app.loadModel({ quiet: true }))) return false;
    if (!(await waitReady())) { toast("The model didn't load, so nothing was sent.", { error: true }); return false; }
    return true;
  } finally { loadingForSend = false; updateSendState(); }
}

/** Send words that don't come from the message box (a planning card's buttons). */
app.sendWords = async (text, opts = {}) => {
  const chat = app.chat;
  if (loadingForSend || isStreaming() || improving() || !(await readyToSend()) || app.chat !== chat || isStreaming()) return;
  const p = send(text, [], opts);
  setTitle();
  updateHelpBtn();
  await p;
  setTitle();
  updateHelpBtn();
};

async function submit({ voice = false, button = false } = {}) {
  if (improving()) return; // its own card has Stop and the choices
  if (isStreaming()) {
    // Enter with text: a note for the running answer; the Stop button (or Enter on an empty box) stops it
    if (!button && $("#input").value.trim() && canSteer()) { steerNow(); return; }
    stop();
    return;
  }
  if (/^\/plan\b/i.test($("#input").value) && !voice) { // "/plan build me ...": the same as the switch in the menu
    $("#input").value = $("#input").value.replace(/^\/plan\b[ \t]*/i, "");
    setPlanning(true);
    autosize();
  }
  const text = $("#input").value;
  const ready = pending.filter((p) => p.state === "ready").map((p) => p.att);
  if (pending.some((p) => p.state === "reading")) return;
  if (!text.trim() && !ready.length) return;
  if (loadingForSend) return;
  if (!(await readyToSend())) return; // the message stays in the box
  const bytes = ready.reduce((n, a) => n + (a.dataUrl?.length || 0) + (a.text?.length || 0), text.length);
  const limit = (app.status?.limits?.max_upload_mb || 25) * 1024 * 1024;
  if (bytes > limit) { toast(`That's too much to send at once (${fmtBytes(bytes)}, the server allows ${fmtBytes(limit)}).`, { error: true }); return; }
  let improved = null;
  if (!voice && text.trim() && !app.chat.settings.plan && improveOn(app)) { // planning asks for what is missing itself
    // the message stays in the box until there is something to send; nothing goes out when the person moved on meanwhile
    const inp = $("#input"), chat = app.chat;
    inp.readOnly = true;
    let r = null;
    try { r = await improve(app, text.trim(), { files: ready.map((a) => a.name).filter(Boolean) }); } finally { inp.readOnly = false; updateSendState(); }
    if (!r || app.chat !== chat || isStreaming()) return;
    improved = r.improved || null;
  }
  $("#input").value = "";
  LS.del(`draft:${app.chat.id}`);
  for (const p of pending.filter((x) => x.state === "ready" && ready.includes(x.att))) pending.splice(pending.indexOf(p), 1); // one added meanwhile stays
  renderAtts();
  autosize();
  setTitle();
  await send(text, ready, { voice, improved });
  setTitle();
  updateHelpBtn();
}

function initComposer() {
  const inp = $("#input");
  if (coarse) inp.setAttribute("enterkeyhint", "enter");
  inp.addEventListener("input", () => {
    autosize();
    updateSendState();
    clearTimeout(draftTimer);
    draftTimer = setTimeout(() => { saveDraft(); app.updateCtx(); }, 400);
  });
  inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && !coarse) { e.preventDefault(); submit(); }
    else if (e.key === "/" && !inp.value && !e.ctrlKey && !e.metaKey && !e.altKey && !e.isComposing) { e.preventDefault(); openTemplates(app); }
    else if (e.key === "ArrowUp" && !inp.value && !e.shiftKey) {
      const last = [...app.chat.messages].reverse().find((m) => m.role === "user");
      if (last && !isStreaming()) { e.preventDefault(); editMessage(last); }
    }
  });
  inp.addEventListener("paste", (e) => {
    const files = [...(e.clipboardData?.files || [])];
    if (files.length) { e.preventDefault(); addFiles(files); }
  });
  $("#composer").addEventListener("submit", (e) => { e.preventDefault(); submit({ button: e.submitter?.id === "send" }); });
  $("#steer-btn")?.addEventListener("click", () => steerNow());
  $("#attach-btn").onclick = attachMenu;
  $("#tpl-btn").onclick = () => openTemplates(app);
  $("#tools-btn").onclick = toolsMenu;
  $("#help-btn").onclick = helpMenu;
  $("#perms-btn").onclick = openPerms;
  // voice: the recognised text goes into the box like typed text, and is sent at once when asked to
  initVoice(app, () => refreshDrawer(), {
    text: (t, send) => {
      inp.value = inp.value.trim() ? `${inp.value.trimEnd()} ${t}` : t;
      inp.dispatchEvent(new Event("input"));
      if (send) submit({ voice: true }); else inp.focus();
    },
    busy: () => isStreaming(),
    settings: () => openSettingsGroup("voice"),
  });
  for (const id of ["#file-any", "#file-img"]) {
    $(id).addEventListener("change", (e) => { addFiles([...e.target.files]); e.target.value = ""; });
  }
  // drag and drop anywhere
  let depth = 0;
  const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
  addEventListener("dragenter", (e) => { if (!hasFiles(e)) return; e.preventDefault(); depth++; $("#drop").hidden = false; });
  addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
  addEventListener("dragleave", (e) => { if (!hasFiles(e)) return; if (--depth <= 0) { depth = 0; $("#drop").hidden = true; } });
  addEventListener("drop", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    depth = 0;
    $("#drop").hidden = true;
    if ($("#app").dataset.view === "chat") addFiles([...e.dataTransfer.files]);
  });
  updateSendState();
}

// ---------------------------------------------------------------- keyboard

function onKey(e) {
  if (menuKeys(e)) { e.preventDefault(); return; }
  const mod = e.ctrlKey || e.metaKey;
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName);
  if ($("#dialog").open || editorOpen()) return;
  if (mod && !e.shiftKey && e.key.toLowerCase() === "k") {
    e.preventDefault();
    if (narrow() && $("#app").dataset.mobileSb !== "open") toggleSidebar();
    else if ($("#app").dataset.sidebar === "closed") app.setPref("sidebar", "open");
    $("#search").focus();
    $("#search").select();
  } else if (mod && e.shiftKey && e.key.toLowerCase() === "o") { e.preventDefault(); newChat(); }
  else if (mod && e.key === ",") { e.preventDefault(); toggleDrawer(); }
  else if (mod && e.shiftKey && e.key.toLowerCase() === "s") { e.preventDefault(); toggleSidebar(); }
  else if (mod && e.shiftKey && e.key.toLowerCase() === "c") {
    const last = [...app.chat.messages].reverse().find((m) => m.role === "assistant" && m.content);
    if (last) { e.preventDefault(); copyText(last.content).then((ok) => ok && toast("Last answer copied")); }
  } else if (e.altKey && (e.key === "ArrowUp" || e.key === "ArrowDown")) {
    const i = listItems.findIndex((c) => c.id === app.chat.id);
    const next = listItems[e.key === "ArrowUp" ? (i < 0 ? listItems.length - 1 : i - 1) : i + 1];
    if (next) { e.preventDefault(); openChat(next.id); }
  } else if (e.key === "Escape") {
    if (isStreaming()) { e.preventDefault(); stop(); }
    else if (!$("#stats").hidden) toggleStats(false);
    else if (drawerOpen()) { if (!settingsEsc()) toggleDrawer(false); }
    else if ($("#app").dataset.mobileSb === "open") closeMobileSb();
    else if (document.activeElement === $("#search") && $("#search").value) { $("#search").value = ""; listQ = ""; refreshList(); }
  } else if (e.key === "/" && !typing && !mod) { e.preventDefault(); $("#input").focus(); }
}

// ---------------------------------------------------------------- boot

function wire() {
  $("#login-form").addEventListener("submit", onLogin);
  for (const [btn, inp, what] of [["#token-show", "#token", "token"], ["#pass-show", "#login-pass", "password"]]) {
    $(btn).onclick = () => {
      const t = $(inp);
      t.type = t.type === "password" ? "text" : "password";
      $(btn).setAttribute("aria-label", `${t.type === "password" ? "Show" : "Hide"} ${what}`);
    };
  }
  $("#login-alt").onclick = () => {
    const step = $("#login-form").dataset.step;
    loginStep("password");
  };
  $("#unreach-retry").onclick = () => boot();
  $("#unreach-settings").onclick = async () => {
    const v = await ask({ title: "Server address", text: "The address of the PC running the assistant, e.g. http://192.168.1.20:8080. Leave empty for this page's own server.", input: conn.base, placeholder: location.origin, ok: "Connect" });
    if (v !== null) app.setConnection(v, conn.token);
  };
  $("#new-chat").onclick = newChat;
  $("#sb-open").onclick = toggleSidebar;
  $("#sb-close").onclick = toggleSidebar;
  $("#scrim").onclick = () => { closeMobileSb(); if (drawerOpen()) toggleDrawer(false); };
  $("#lab-btn").onclick = () => openLab();
  $("#models-btn").onclick = () => openModelsPage();
  $("#net-btn").onclick = () => openNetwork(app.chat?.messages?.length ? app.chat.id : undefined);
  app.openModelsPage = openModelsPage;
  $("#theme-btn").onclick = () => app.setPref("theme", document.documentElement.dataset.theme === "dark" ? "light" : "dark");
  $("#logout-btn").onclick = () => app.logout();
  $("#store-badge").onclick = () => toggleDrawer(true);
  $("#profile-pill").onclick = profileMenu;
  $("#chat-title").onclick = () => { if (app.chat.messages.length) renameChat(app.chat.id); };
  let qTimer = 0;
  $("#search").addEventListener("input", (e) => { clearTimeout(qTimer); qTimer = setTimeout(() => { listQ = e.target.value.trim(); refreshList(); }, 200); });
  addEventListener("keydown", onKey);
  addEventListener("hashchange", () => {
    const m = /^#\/c\/([a-z0-9-]{8,40})$/.exec(location.hash);
    if (m && m[1] !== app.chat?.id) openChat(m[1]);
  });
  addEventListener("online", () => app.pollStatus().then(schedulePoll));
  setInterval(() => { if (app.store?.unsynced().size && app.online) app.store.flush().then((n) => n && refreshList()); }, 15000);
  addEventListener("pagehide", saveDraft);
  addEventListener("resize", () => { if (!narrow()) closeMobileSb(); });
  initComposer();
  initChat(app);
  initMeter(app);
  initTools(app);
  initMakes(app);
  initLiveBrowser(app);
  initPerms(app);
  initLab(app);
  initNetwork(app);
  initModelsPage(app);
  app.openPerms = openPerms;
  initSettings(app);
}

async function boot() {
  setView("boot");
  const st = await app.pollStatus();
  if (!st) { showUnreach(); return; }
  if (st.auth?.required && !st.auth.ok) { app.needLogin(); return; }
  try { app.profiles = await app.api.profiles(); } catch { app.profiles = { profiles: {}, models: {}, default: "chat" }; }
  await makeStore();
  setView("chat");
  app.booted = true;
  applyStatus();
  const m = /^#\/c\/([a-z0-9-]{8,40})$/.exec(location.hash);
  let opened = false;
  if (m) { try { const c = await app.store.get(m[1]); if (c) { openChatObj(c); opened = true; } } catch { /* fall through */ } }
  if (!opened) openChatObj(newChatObj());
  refreshList();
  schedulePoll();
  app.toolsKey = `${st.relay?.url || ""}|${st.auth?.user?.name || ""}|${st.auth?.user?.tools || ""}`;
  loadTools();
  loadChains();
  if (!app.device.persistent && app.store.mode === "device") banner("warn", "This browser won't let the app save data, so chats are lost when you close the tab.");
}

/** A QR/link like http://pc:8080/#token=… signs this device in. The token is in the fragment, so it never
 * reaches a server log; it is removed from the address bar straight away. */
async function tokenFromLink() {
  const m = /^#token=([^&]+)$/.exec(location.hash);
  if (!m) return;
  history.replaceState(null, "", location.pathname + location.search);
  if (DEMO) return;
  const tok = decodeURIComponent(m[1]);
  if (conn.base) { conn.token = tok; LS.set("conn", conn); app.api.token = tok; return; }
  try { await app.api.login(tok); } catch { /* boot shows the sign-in screen */ }
}

/** A runner page (opened with no window by the AI PC, `/?runner=<id>#claim=<code>`): trade the one-time code for
 * the run's own token before anything else, so it never acts as "this PC" on its own; then run that one answer. */
async function runnerStart(id) {
  const m = /^#claim=([^&]+)$/.exec(location.hash);
  history.replaceState(null, "", location.pathname);
  app.runner = { id };
  app.api = new Api({ base: "", token: "" });
  if (!m) return;
  try {
    const { token } = await app.api.runClaim(id, decodeURIComponent(m[1]));
    app.api.token = token;
  } catch { return; }
  app.device = await openDevice();
  wire();
  await boot();
  if (!app.booted) { try { await app.api.runDone(id, { state: "error", error: "the runner page couldn't sign in" }); } catch { /* watchdog */ } return; }
  await runJob(id);
}

async function start() {
  const runnerId = DEMO ? "" : new URLSearchParams(location.search).get("runner");
  if (runnerId && /^r[0-9a-f]{16}$/.test(runnerId)) { applyPrefs(); return runnerStart(runnerId); }
  applyPrefs();
  app.api = DEMO ? new DemoApi() : new Api(conn);
  if (DEMO) $(".composer-wrap").prepend(h("div.demo-flag", { role: "note" }, "Preview with sample data · no model connected"));
  app.device = await openDevice();
  wire();
  await tokenFromLink();
  await boot();
  if (!DEMO && "serviceWorker" in navigator && isSecureContext && !conn.base) {
    navigator.serviceWorker.register("sw.js").catch(() => { /* optional */ });
  }
}

start();
