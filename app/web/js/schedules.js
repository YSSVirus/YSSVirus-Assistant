// Settings → Schedules: the tools the assistant runs on a timer. See each one, its last results, pause,
// remove, run now, and Pause all. Pausing and removing work from any device; turning things back on
// only on the PC itself (the server decides). Results are tool output: shown as text only, never HTML.
import { h, icon, toast, ask } from "./ui.js";

let app, refresh;
export function initSchedules(ctx, rerender) { app = ctx; refresh = rerender; }

const sch = { info: null, at: 0, error: "", open: null, results: null, busy: "" };

const when = (t) => t ? new Date(t * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "–";

export async function loadSchedules(force = false) {
  if (!force && Date.now() - sch.at < 10000) return;
  sch.at = Date.now();
  try { sch.info = await app.api.schedules(); sch.error = ""; } catch (e) { sch.info = null; sch.error = e.status === 404 ? "" : e.message; }
  refresh();
}

async function act(body, done) {
  sch.busy = body.id || body.action;
  refresh();
  try {
    const r = await app.api.scheduleAction(body);
    if (done) done(r);
  } catch (e) { toast(e.message, { error: true }); }
  sch.busy = "";
  await loadSchedules(true);
  if (sch.open) await showResults(sch.open, false);
}

async function showResults(id, toggle = true) {
  if (toggle && sch.open === id) { sch.open = null; sch.results = null; refresh(); return; }
  sch.open = id;
  try { sch.results = (await app.api.scheduleResults(id)).results || []; } catch (e) { sch.results = []; toast(e.message, { error: true }); }
  refresh();
}

/** Short words for one job's arguments (the full JSON is in the title and the details). */
function argsLine(a) {
  const s = JSON.stringify(a || {});
  return s.length > 120 ? s.slice(0, 120) + "…" : s;
}

export function schedulesSummary() {
  const i = sch.info;
  if (!i) return "Tools the assistant runs on a timer";
  if (!i.on) return "Turned off on this PC";
  const on = i.jobs.filter((j) => j.enabled).length;
  return i.paused_all ? "All paused" : `${on} running · ${i.jobs.length - on} paused`;
}

export function schedulesSect(sect, hint) {
  if (!app.status?.auth?.ok && app.status?.auth) return null;
  loadSchedules();
  const i = sch.info;
  if (!i) return sect("Schedules", hint(sch.error || "Loading…"));
  if (!i.on) return sect("Schedules", hint("Schedules are turned off on this PC ([schedule] on = false in config.toml)."));
  const local = i.can_resume;
  const kids = [hint("The assistant can ask to run one of its tools on its own, on a timer (for example: read a page every morning). "
    + "Each one needs your OK on this PC, runs exactly the action you allowed, and is checked again before every run. "
    + `Commands, deleting, closing programs, the clipboard and high-risk actions are never scheduled. At least ${i.limits.min_minutes} minutes between runs; each stops after ${i.limits.expire_days} days unless it says otherwise.`)];

  kids.push(h("div.row.wrap", {},
    i.paused_all
      ? h("p.hint.bad", {}, icon("i-warn"), " All schedules are paused.")
      : h("button.btn.small.danger", { type: "button", disabled: !i.jobs.length || sch.busy === "pause_all",
        title: i.admin ? "Stop every schedule on this PC until an admin turns them back on here" : "Pause all of your schedules",
        onclick: () => act({ action: "pause_all" }, () => toast("All schedules paused")) }, icon("i-power"), "Pause all"),
    i.paused_all && i.admin && local ? h("button.btn.small", { type: "button", onclick: () => act({ action: "resume_all" }) }, "Turn schedules back on") : null));

  if (!i.jobs.length) kids.push(hint("No schedules yet. Ask the assistant, e.g. “every weekday at 8:00, read the page … for me”."));
  const rows = i.jobs.map((j) => {
    const busy = sch.busy === j.id;
    const state = !j.signed ? h("span.tag.bad", { title: "This schedule was changed outside the app, so it won't run" }, "changed outside the app")
      : j.enabled ? h("span.tag", {}, "on") : h("span.tag.muted", {}, "paused");
    const open = sch.open === j.id;
    return h("li.sched-item", {},
      h("div.sched-head", {}, h("b", {}, j.title || j.tool), state, i.admin && j.person !== app.status?.auth?.user?.name ? h("small", {}, ` · ${j.person}`) : null),
      h("small.sched-what", { title: JSON.stringify(j.args) }, `${j.tool} ${argsLine(j.args)}`),
      h("small.sched-when", {}, `${j.when} · next ${j.enabled && !i.paused_all ? when(j.next_run) : "–"} · ${j.runs} run${j.runs === 1 ? "" : "s"}`
        + (j.last_run ? ` · last ${when(j.last_run)} ${j.last_ok ? "ok" : "failed"}` : "") + ` · until ${when(j.expires)}`),
      j.reason ? h("small.sched-why", {}, j.reason) : null,
      h("div.row.wrap", {},
        j.enabled
          ? h("button.btn.small", { type: "button", disabled: busy, onclick: () => act({ action: "pause", id: j.id }) }, "Pause")
          : local && j.signed ? h("button.btn.small", { type: "button", disabled: busy, onclick: () => act({ action: "resume", id: j.id }) }, "Resume") : null,
        local && j.signed ? h("button.btn.small", { type: "button", disabled: busy, title: "Run it once now (checked like a scheduled run)",
          onclick: () => act({ action: "run_now", id: j.id }, (r) => toast(r.ok ? "Ran it" : `Failed: ${String(r.output || "").slice(0, 160)}`, { error: !r.ok })) }, "Run now") : null,
        h("button.btn.small", { type: "button", "aria-expanded": String(open), onclick: () => showResults(j.id) }, open ? "Hide results" : "Results"),
        h("button.btn.small.danger", { type: "button", disabled: busy, onclick: async () => {
          if (await ask({ title: "Remove this schedule?", text: `${j.title || j.tool} (${j.when}) stops for good. It stays in the activity log.`, ok: "Remove", danger: true })) act({ action: "remove", id: j.id });
        } }, icon("i-trash"), "Remove")),
      open ? resultsList() : null);
  });
  if (rows.length) kids.push(h("ul.plain-list.sched-list", {}, rows));
  if (!local) kids.push(hint("On this device you can pause and remove schedules. Turning them back on, Run now and new schedules only work on the PC that runs them."));
  if (sch.error) kids.push(h("p.hint.bad", { role: "alert" }, sch.error));
  const el = sect("Schedules", ...kids.filter(Boolean));
  el.id = "schedules-sect";
  return el;
}

function resultsList() {
  const r = sch.results;
  if (!r) return h("p.hint", {}, "Loading…");
  if (!r.length) return h("p.hint", {}, "No runs yet.");
  return h("ul.plain-list.sched-results", {}, r.slice().reverse().map((x) => h("li", {},
    h("small", {}, `${when(x.at)} · ${x.ok ? "ok" : "failed"}${x.by_hand ? " · run by hand" : ""}`),
    h("pre.sched-out", {}, x.output || "(no output)"))));
}
