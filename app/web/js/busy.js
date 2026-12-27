// "Is it still doing something?" (v59): every request to the server that takes longer than a moment shows a small line
// saying what it is and for how long, so nothing in the app waits without saying so. api.js reports every request here;
// screens with their own, better progress (answers, condensing, downloads, voice) and quiet polling are left out.
import { $, h, fmtTook } from "./ui.js";

const SHOW_AFTER = 1200;        // quicker than this: nobody needs to be told
const SLOW_AFTER = 15000;       // from here on: say the server hasn't answered yet

// [method or "", path, what it says]; "" = quiet (polling, or it has its own progress). First match wins.
const LABELS = [
  ["GET", /^\/api\/(status|runs|server)\b/, ""],
  ["", /^\/api\/runs\/[^/]+\/(beat|claim|job|done)/, ""],
  ["POST", /^\/api\/answering/, ""],
  ["", /^\/api\/(tools\/run|memory\/recall|notify\/done)\b|^\/v1\//, ""],
  ["", /^\/api\/tools\/live(\?|$)/, ""], // the live browser's panel says itself what it waits for
  ["POST", /^\/api\/runs$/, "Handing the answer to the PC"],
  ["POST", /^\/api\/runs\/[^/]+\/stop/, "Stopping the answer on the PC"],
  ["POST", /^\/api\/runs\//, "Sending to the PC"],
  ["GET", /^\/api\/chats\/export/, "Collecting your chats"],
  ["POST", /^\/api\/chats\/import/, "Importing chats"],
  ["PUT", /^\/api\/chats\//, "Saving this chat"],
  ["DELETE", /^\/api\/chats\//, "Deleting the chat"],
  ["GET", /^\/api\/chats\?q=/, "Searching your chats"],
  ["GET", /^\/api\/chats\/?$/, "Loading your chats"],
  ["GET", /^\/api\/chats\//, "Opening the chat"],
  ["POST", /^\/api\/server/, "Asking the server"],
  ["POST", /^\/api\/profile/, "Switching profile"],
  ["POST", /^\/api\/tools\/check/, "Checking the action"],
  ["POST", /^\/api\/tools\/cancel/, "Stopping the action"],
  ["POST", /^\/api\/memory\/search/, "Searching your memory"],
  ["POST", /^\/api\/memory\/forget/, "Forgetting"],
  ["POST", /^\/api\/schedules/, "Working on the schedule"],
  ["POST", /^\/api\/gmail/, "Talking to Gmail"],
  ["", /^\/api\/login/, "Signing in"],
  ["GET", /^\/api\/logs|^\/api\/tools\/log/, "Loading the log"],
  ["GET", /./, "Loading"],
  ["", /./, "Saving"],
];

/** What the line says for a request, or "" for one that shows nothing. */
export function busyLabel(method, path) {
  return LABELS.find(([m, re]) => (!m || m === method) && re.test(path))?.[2] || "";
}

const jobs = new Set();
let timer = 0;

/** The line's text for these jobs, or "" when none has taken long enough to mention. */
export function busyText(list, now = Date.now()) {
  const due = list.filter((j) => now - j.at >= SHOW_AFTER).sort((a, b) => a.at - b.at);
  if (!due.length) return "";
  const ms = now - due[0].at;
  return `${due[0].label}${due.length > 1 ? ` (and ${due.length - 1} more)` : ""} · ${fmtTook(ms)}`
    + (ms >= SLOW_AFTER ? " · no reply from the server yet, still waiting" : "");
}

function paint() {
  const text = busyText([...jobs]);
  let el = $("#busy-line");
  if (!el && text) el = document.body.appendChild(h("div.busy-line", { id: "busy-line", role: "status" }, h("span.dot"), h("span")));
  if (el) { el.hidden = !text; el.lastElementChild.textContent = text; }
  if (!jobs.size) { clearInterval(timer); timer = 0; }
}

/** Something started; call the returned function when it ends (however it ends). */
export function busyStart(label) {
  if (!label || typeof document === "undefined") return () => {};
  const j = { label, at: Date.now() };
  jobs.add(j);
  timer ||= setInterval(paint, 400);
  return () => { if (jobs.delete(j)) paint(); };
}
