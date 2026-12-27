// Settings → Tools → Live browser: on/off and its limits. Server: /api/tools/live/settings (admins; turning it off works
// from any device, everything else only on the PC itself: the server says so in can_change / can_turn_off).
import { h, toast, fmtTook } from "../ui.js";

let ctx; // {app, sect, hint, refresh}
const st = { info: null, on: "here", error: "", at: 0, loading: false, busy: "", drafts: {} };

const FIELDS = [
  ["idle_minutes", "Close after this many minutes without use", 1],
  ["browser_mb", "Memory for the browser (MB)", 1],
  ["app_mb", "Memory for the app being tested (MB)", 1],
  ["min_free_gb", "Free memory needed to start (GB)", 0.1],
];

/** Returns the previous context, so the cases can put it back. */
export function initLiveSettings(c) { const was = ctx; ctx = c; return was; }

/** The PC this chat's tools run on is the one whose browser is set up here. */
const where = () => (ctx.app.toolsInfo?.ai_pc && ctx.app.chat?.settings?.toolsOn === "ai_pc" ? "ai_pc" : "here");

/** What's wrong with a typed value, or "". */
export function fieldProblem(v, limits) {
  const n = Number(v);
  if (String(v).trim() === "" || !Number.isFinite(n)) return "Type a number.";
  return limits && (n < limits[0] || n > limits[1]) ? `Between ${limits[0]} and ${limits[1]}.` : "";
}

async function load() {
  const on = where();
  if (st.loading || (st.on === on && Date.now() - st.at < 15000)) return;
  if (st.on !== on) Object.assign(st, { info: null, drafts: {} });
  Object.assign(st, { loading: true, on });
  try { st.info = await ctx.app.api.liveSettings(on); st.error = ""; } catch (x) { st.error = x.message; }
  Object.assign(st, { loading: false, at: Date.now() });
  ctx.refresh();
}

async function save(change, done) {
  if (st.busy) return;
  st.busy = "Saving…";
  st.error = "";
  ctx.refresh();
  try {
    st.info = await ctx.app.api.liveSettingsSave({ ...change, ...(st.on === "ai_pc" ? { target: "ai_pc" } : {}) });
    for (const k of Object.keys(change)) delete st.drafts[k];
    toast(done);
    ctx.app.loadTools?.(); // the AI's tool list changes with the switch
  } catch (x) { st.error = `Not saved: ${x.message}`; }
  Object.assign(st, { busy: "", at: Date.now() });
  ctx.refresh();
}

const KITS = {
  browser: { key: "kit", id: "lb-kit", button: "lb-install", name: "the isolated browser", go: "Install", there: "The isolated browser is installed on this PC.",
    missing: "The isolated browser isn't installed yet." },
  node: { key: "node", id: "lb-node", button: "lb-install-node", name: "Node.js", go: "Install Node.js", there: "Node.js for the sandbox is installed.",
    missing: "Node.js isn't installed in the sandbox.", about: "Only needed to try out apps made with Node.js. The app also asks when one needs it." },
  ghidra: { key: "ghidra", id: "lb-ghidra", button: "lb-install-ghidra", name: "Ghidra", go: "Install Ghidra", there: "Ghidra is installed on this PC.",
    missing: "Ghidra isn't installed yet.", about: "The app also asks the first time the assistant needs it." },
};

/** Installed, being installed, or missing with a button: what is downloaded, from where, and its checksums. */
function kitPart(s, what) {
  const w = KITS[what], k = s[w.key];
  if (!k) return null;   // an older gateway
  if (k.busy) {
    st.timer ||= setTimeout(() => { st.timer = 0; st.at = 0; ctx.refresh(); }, 2000); // one, however often this is drawn
    return h("p.hint", { id: w.id, role: "status" }, `Installing${what === "browser" ? "" : ` ${w.name}`}: ${k.step || "getting ready"} · ${fmtTook(k.secs * 1000)}`);
  }
  if (k.installed) return h("p.hint", { id: w.id }, w.there);
  return h("div.lb-kit", { id: w.id },
    h("p", {}, h("b", {}, w.missing)),
    w.about ? h("p.hint", {}, w.about) : null,
    k.error ? h("p.hint.bad", { role: "alert" }, `The last try didn't work: ${k.error}`) : null,
    h("ul", {}, (k.parts || []).map((p) => h("li", {}, `${p.name}: ${p.by}, from ${p.source}, ${p.size}`))),
    h("details", {}, h("summary", {}, "Checksums (SHA-256)"),
      h("ul.lb-sums", {}, (k.parts || []).map((p) => h("li", {}, `${p.name}: `, h("code", {}, p.sha256))))),
    h("button.btn.small.primary", { type: "button", id: w.button, disabled: !s.can_install || !!st.busy,
      onclick: () => save({ install: what }, `Installing ${w.name}`) }, w.go),
    ctx.hint("Every file is checked against these checksums before it is used. It all stays inside Docker."));
}

/** Settings → Tools → Look inside programs (the decompile tool). */
export function programSect() {
  load();
  if (!st.info?.ghidra) return null;   // still loading (the section above says so), or an older gateway
  return ctx.sect("Look inside programs",
    h("p.hint", {}, "Give the assistant a program (exe, dll, so) from a shared folder and ask what it does or why it fails. It lists its "
      + "functions, texts and what it uses, and reads its code as C. The program is only read, never started, "
      + "inside a virtual machine without internet or access to your folders."),
    kitPart(st.info, "ghidra"));
}

export function liveSect() {
  load();
  const s = st.info;
  const bad = st.error ? h("p.hint.bad", { role: "alert" }, st.error) : null;
  if (!s) return ctx.sect("Live browser", bad || ctx.hint("Loading…"));
  const may = s.on ? s.can_turn_off || s.can_change : s.can_change;
  const val = (k) => st.drafts[k] ?? String(s[k] ?? "");
  const changed = FIELDS.filter(([k]) => k in st.drafts && Number(st.drafts[k]) !== s[k]);
  const saveBtn = h("button.btn.small.primary", { type: "button", id: "lb-save", disabled: !s.can_change || !!st.busy || !changed.length, onclick: () => {
    const now = FIELDS.filter(([k]) => k in st.drafts && Number(st.drafts[k]) !== s[k]);
    const wrong = now.map(([k, label]) => [label, fieldProblem(st.drafts[k], s.limits?.[k])]).find(([, p]) => p);
    if (!now.length) return;
    if (wrong) { st.error = `${wrong[0]}: ${wrong[1]}`; return ctx.refresh(); }
    save(Object.fromEntries(now.map(([k]) => [k, Number(st.drafts[k])])), "Live browser limits saved");
  } }, st.busy || "Save limits");
  const fields = h("div.lb-fields", {}, FIELDS.map(([k, label, step]) => h("div.field", {},
    h("label", { for: `lb-${k}` }, label),
    h("input", { type: "number", id: `lb-${k}`, value: val(k), step, min: s.limits?.[k]?.[0], max: s.limits?.[k]?.[1], disabled: !s.can_change || !!st.busy,
      oninput: (e) => { st.drafts[k] = e.target.value; saveBtn.disabled = false; } }))));
  return ctx.sect("Live browser",
    h("div.lb-switch", {},
      h("button.sw", { type: "button", role: "switch", id: "lb-on", "aria-checked": String(!!s.on), "aria-label": "Live browser", disabled: !may || !!st.busy,
        onclick: () => save({ on: !s.on }, s.on ? "Live browser off" : "Live browser on") }, h("span")),
      h("span", {}, s.on ? "On: the assistant can start what it builds and try it out in a sandboxed browser" : "Off")),
    kitPart(s, "browser"), kitPart(s, "node"), fields, bad, h("div.row", {}, saveBtn),
    ctx.hint("It runs in Docker with a copy of the project: it can't reach this PC or your home network, and it is wiped when it closes."),
    s.can_change ? null : ctx.hint(s.can_turn_off && s.on ? "From here you can only turn it off. Change the rest on the PC itself." : "Only an administrator can change this, on the PC itself."));
}
