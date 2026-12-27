// Phone notifications: Settings → Phone notifications, and telling the server when an answer finished.
// The server decides whether to ping (the person's settings live there, so every device shares them).
import { h, icon, toast } from "./ui.js";

let app, refresh;
export function initNotify(ctx, rerender) { app = ctx; refresh = rerender; }

const st = { info: null, at: 0, error: "", testing: false };

async function load(force = false) {
  if (!force && Date.now() - st.at < 10000) return;
  st.at = Date.now();
  try { st.info = await app.api.notifyInfo(); st.error = ""; } catch (e) { st.info = null; st.error = e.status === 404 ? "This AI PC's app is too old for phone notifications." : e.message; }
  refresh();
}

/** Called once when an answer ends (also when it failed). Never throws, never blocks the chat. */
export function answerFinished(chat, m, ms) {
  if (!app?.api || app.api.demo || m.stopped) return;
  app.api.notifyDone({ seconds: Math.round(ms / 1000), hidden: !!app.runner || document.hidden || !document.hasFocus(),
    error: !!m.error, chat_title: chat.title || "" }).catch(() => {});
}

export function notifySect(sect, hint) {
  if (!app.status?.auth?.ok && app.status?.auth) return null;
  load();
  const i = st.info;
  if (!i) return sect("Phone notifications", hint(st.error || "Loading…"));
  const set = async (body) => {
    try { st.info = await app.api.notifySettings(body); } catch (e) { toast(e.message, { error: true }); }
    refresh();
  };
  const segBtn = (opts, val, pick, label) => h("div.seg", { role: "group", "aria-label": label },
    opts.map(([v, t]) => h("button", { type: "button", "aria-pressed": String(v === val), onclick: () => pick(v) }, t)));
  const kids = [
    hint("Get a ping on your phone when the assistant finishes an answer, through the free ntfy app. "
      + "The ping only says that an answer is ready, how long it took and the chat's title: nothing from the answer itself."),
    h("div.field", {}, h("div.lab", {}, "Phone notifications"), segBtn([[true, "On"], [false, "Off"]], i.on, (v) => set({ on: v }), "Phone notifications")),
  ];
  if (i.on) {
    const secs = h("input", { type: "number", min: 0, max: 3600, step: 5, value: i.min_seconds, style: "width:6em", "aria-label": "Seconds",
      onchange: (e) => set({ min_seconds: +e.target.value || 0 }) });
    kids.push(
      h("div.field", {}, h("div.lab", {}, "When"), h("select", { "aria-label": "When to notify", onchange: (e) => set({ when: e.target.value }) },
        [["away", "Long answers, when I'm away"], ["long", "Every long answer"], ["always", "Every answer"]]
          .map(([v, t]) => h("option", { value: v, selected: i.when === v }, t)))),
      i.when !== "always" ? h("div.field", {}, h("div.lab", {}, "Long means over"), h("div.row", {}, secs, h("span", {}, "seconds"))) : null,
      h("label.check", {}, h("input", { type: "checkbox", checked: i.title, onchange: (e) => set({ title: e.target.checked }) }),
        h("span", {}, "Include the chat's title", h("small", {}, "Off: the ping only says \"Answer ready\"."))),
      h("label.check", {}, h("input", { type: "checkbox", checked: i.errors, onchange: (e) => set({ errors: e.target.checked }) }),
        h("span", {}, "Also when an answer stops with an error")),
      h("div.field", {}, h("div.lab", {}, "Set up your phone"),
        h("ol.hint", {},
          h("li", {}, "Install the free ", h("b", {}, "ntfy"), " app (Play Store / App Store)."),
          h("li", {}, "In the app tap ", h("b", {}, "+"), ", and subscribe to this topic: ", h("code", {}, i.topic),
            i.server !== "https://ntfy.sh" ? h("span", {}, " on server ", h("code", {}, i.server)) : null),
          h("li", {}, "Press Send a test below.")),
        i.qr_svg ? h("img.qr", { src: "data:image/svg+xml;base64," + btoa(i.qr_svg), width: 150, height: 150,
          alt: "QR code: opens this notification channel on your phone" }) : null,
        h("p.hint", {}, "Anyone who knows the topic can read these pings, so keep it to yourself. Make a new one if it got out (then subscribe again)."),
        h("div.row.wrap", {},
          h("button.btn.small.primary", { type: "button", disabled: st.testing, onclick: async () => {
            st.testing = true; refresh();
            try {
              const r = await app.api.notifyTest();
              toast(r.sent ? "Test sent. It should show on your phone in a few seconds." : `Couldn't send: ${r.error || "no answer from ntfy"}`, { error: !r.sent });
            } catch (e) { toast(e.message, { error: true }); }
            st.testing = false; refresh();
          } }, icon("i-bolt"), st.testing ? "Sending…" : "Send a test"),
          h("button.btn.small", { type: "button", onclick: async () => {
            try { await navigator.clipboard.writeText(i.topic); toast("Topic copied."); } catch { toast("Couldn't copy; select the topic instead.", { error: true }); }
          } }, "Copy topic"),
          h("button.btn.small", { type: "button", onclick: () => set({ new_topic: true }) }, "Make a new topic"))),
      h("details", {}, h("summary", {}, "Own ntfy server"),
        h("div.row", {}, h("input", { type: "url", value: i.server, "aria-label": "ntfy server", spellcheck: "false",
          onchange: (e) => set({ server: e.target.value }) }))));
  }
  return sect("Phone notifications", ...kids.filter(Boolean));
}
