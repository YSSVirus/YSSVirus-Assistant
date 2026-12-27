// The Android app (projects/local-ai/android) shows this same web app and adds `window.YSSAndroid`.
// Through it the page tells the phone when an answer starts, needs an OK, and ends, so the phone can keep
// working while the screen is off and notify when the answer is ready. In a normal browser this does nothing.
import { h, icon } from "./ui.js";

const bridge = () => (typeof window !== "undefined" && window.YSSAndroid) || null;
export const inApp = () => !!bridge();

function call(name, ...args) {
  const b = bridge();
  if (!b || typeof b[name] !== "function") return;
  try { b[name](...args.map((a) => (a == null ? "" : String(a)))); } catch { /* never break the chat */ }
}

const chatId = (chat) => chat?.id || "";
const chatTitle = (chat) => (chat?.title || "").slice(0, 80);

/** An answer started: the phone keeps the app running (screen off, other apps) until it ends. */
export function appAnswerStarted(chat) { call("answerStarted", chatId(chat), chatTitle(chat)); }
/** The answer is waiting for the person (Allow / Share): notify when the app isn't on screen. */
export function appNeedsInput(chat, what) { call("needsInput", chatId(chat), chatTitle(chat), what); }
/** The answer ended. kind: done | error | stopped. */
export function appAnswerEnded(chat, kind, seconds) { call("answerEnded", chatId(chat), chatTitle(chat), kind, Math.round(seconds || 0)); }

/** Settings → This phone: switch server, notification permission. Only inside the Android app. */
export function appSect(sect, hint) {
  const b = bridge();
  if (!b) return null;
  let server = "";
  let notif = "";
  try { server = b.serverLabel(); notif = b.notificationsAllowed() === "true" ? "allowed" : "off"; } catch { /* older app */ }
  return sect("This phone",
    hint("You're using the YSSVirus Assistant phone app. It keeps an answer going while your screen is off or you're in "
      + "another app, and notifies you when it's ready. That works while your phone is on the same network as the AI PC."),
    h("dl.kv", {}, h("dt", {}, "Server"), h("dd", {}, server || "–"), h("dt", {}, "Notifications"), h("dd", {}, notif || "–")),
    h("div.row.wrap", {},
      h("button.btn.small.primary", { type: "button", onclick: () => call("openServers") }, icon("i-server"), "Switch server"),
      notif === "off" ? h("button.btn.small", { type: "button", onclick: () => call("askNotifications") }, icon("i-bolt"), "Allow notifications") : null));
}
