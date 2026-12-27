// Puts the v62 chat screens in front of you with sample data, to look at them at any size and in light and dark:
// `await (await import("/tests/look.mjs")).show("chat")` in the page's console with /web/?demo open.
// Nothing here is loaded by the app.
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const LONG = "Quarterly-report_final_version-3_(corrected by accounting, please use this one)_2026-12-21.xlsx.txt";
export const SCREENS = ["chat", "menu", "improve", "failed", "short", "chains", "edit", "condense"];

export async function show(name) {
  const app = window.__app, K = await import("/web/js/condense.js"), S = await import("/web/js/settings.js");
  const I = await import("/web/js/improve.js"), E = await import("/web/js/settings/chains.js");
  I.stopImproving();
  document.querySelectorAll("dialog[open]").forEach((d) => d.close());
  dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
  S.toggleDrawer(false);
  const file = { kind: "text", name: LONG, size: 48213, text: "line\n".repeat(900) };
  file.condensed = { text: "- 900 lines, all the same", of: K.fingerprint(file.text), at: 1 };
  const old = "The report has three parts.\n\n" + "It explains sales, costs and staff. ".repeat(40);
  const chat = { id: "look-chat-1", version: 1, title: "Report", created: 1, updated: 1, settings: {}, messages: [
    { id: "u1", role: "user", created: Date.now(), content: "summarize this pls and check C:\\Users\\me\\Documents\\numbers.xlsx",
      attachments: [file, { kind: "pdf", name: "plan.pdf", pages: 12, size: 1, text: "plan" }],
      improved: { text: "Please summarize the attached report in five bullet points, and check it against C:\\Users\\me\\Documents\\numbers.xlsx.", assumed: ["five points are enough"] } },
    { id: "a1", role: "assistant", created: Date.now(), content: old, condensed: { text: "- three parts: sales, costs, staff", of: "", at: 1 } }] };
  chat.messages[1].condensed.of = K.fingerprint(K.sourceOf(chat.messages[1]));
  app.openChat(chat);
  await wait(300);
  if (name === "chat") {
    const dt = new DataTransfer();
    dt.items.add(new File(["a,b\n1,2\n"], LONG, { type: "text/plain" }));
    dispatchEvent(new DragEvent("drop", { dataTransfer: dt, bubbles: true, cancelable: true }));
    await wait(500);
    document.querySelector("#thread").scrollTop = 0;
    document.querySelector(".msg.user").scrollIntoView({ block: "start" });
  } else if (name === "menu") document.querySelector("#help-btn").click();
  else if (name === "improve" || name === "failed") {
    const fake = { ...app, status: app.status, profiles: app.profiles, chainsInfo: { improve: { mode: "show", profile: "", instructions: "" } }, api: {
      answering: async () => {}, switchProfile: async () => ({}), chatStream: async (b, o) => {
        o.onDelta({ content: name === "failed" ? "Sure, here is your page." : "<improved>\nPlease build a login page with a user name field, a password field and a clear message when signing in fails.\n\nKeep the style of the other pages.\n</improved>\n<assumed>\n- it is a page of the site we talked about\n- no sign-up form is wanted\n</assumed>" });
        return { finish: "stop" };
      } } };
    I.improve(fake, "make login page like C:\\Users\\me\\Documents\\site\\old-login-page-from-2024.html, 3 tries max");
  } else if (name === "short") [...document.querySelectorAll(".msg .chip-btn")].find((b) => b.textContent.includes("Condensed:")).click();
  else if (name === "chains" || name === "condense") {
    S.openSettingsGroup(name === "chains" ? "chains" : "chat");
    await wait(900);
    if (name === "chains") document.querySelector("#sg-chains .sg-tname[aria-expanded='false']")?.click();
    await wait(200);
    (name === "chains" ? document.querySelector("#sg-chains") : document.querySelector("[data-condense]").closest(".field")).scrollIntoView({ block: "start" });
  } else if (name === "edit") {
    await E.loadChains(true);
    E.editChain(app.chainsInfo.chains[0]);
    await wait(300);
    document.querySelector("dialog[open] .ch-step:last-child .ch-name").click();
    document.querySelector("dialog[open] .ch-step:last-child").scrollIntoView({ block: "start" });
  }
  await wait(500);
  // anything that sticks out sideways
  const wide = [...document.querySelectorAll("body *")].filter((e) => e.offsetParent && e.getBoundingClientRect().right > innerWidth + 1 && !e.closest("pre,.menu,[hidden]"))
    .map((e) => `${e.tagName}.${e.className}`.slice(0, 60)).slice(0, 5);
  return { w: innerWidth, page: document.documentElement.scrollWidth, wide };
}
