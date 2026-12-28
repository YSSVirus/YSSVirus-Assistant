// Every control in Settings, by a name a person would use for it. settings_baseline.json holds what there was before the
// v82 redesign; settings_cases.mjs checks that all of it is still there. Run in the page: `(await import(...)).inventory()`.
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
export const IDS = ["models", "chat", "tools", "chains", "schedules", "gmail", "server", "people", "history", "memory", "languages", "voice", "notify", "calendar", "look", "about"];

const clean = (t) => (t || "").replace(/\s+/g, " ").trim();
/** What this control is called: its own label, the label that points at it, or the words on it. */
export function nameOf(el) {
  const by = el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
  const lab = by || (el.matches("input,select,textarea") ? el.closest("label") : null);
  const own = lab ? [...lab.childNodes].filter((n) => !n.matches?.("output,.help,small,select,input")).map((n) => n.textContent).join(" ") : "";
  return clean(el.getAttribute("aria-label") || own || el.placeholder || el.textContent || el.title || el.id).replace(/\d+/g, "#").slice(0, 70);
}

/** The controls inside `root`; the page's own frame (section heads, tabs, help buttons) isn't one. */
export function controls(root) {
  return [...root.querySelectorAll("button,input,select,textarea,a[href],summary")]
    .filter((e) => !e.closest(".sg-frame") && !e.matches(".sg-head,.help")).map((e) => `${e.tagName.toLowerCase()}: ${nameOf(e)}`);
}

/** Opened group by group: {group: [control, …]} without repeats. */
export async function inventory(S) {
  const out = {};
  for (const id of IDS) {
    S.toggleDrawer(false);
    S.openSettingsGroup(id);
    await wait(900);
    const root = document.querySelector(`#sg-${id}`);
    out[id] = root ? [...new Set(controls(root))] : [];
  }
  S.toggleDrawer(false);
  return out;
}
