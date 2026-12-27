// Cases for Settings → Chains and helpers (web/js/settings/chains.js) against the demo's in-memory chains: warnings,
// the editor (typing survives the drawer's redraws, order, copies, what gets saved), clashes with another device,
// read-only for people who aren't admins, and the settings for calling other AIs and the prompt helper.
// Run by run_browser_cases.mjs in the open app (/web/?demo). The real checks and storage are in test_chains.py.

const wait = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(f, ms = 3000) {
  for (const t0 = Date.now(); Date.now() - t0 < ms; await wait(15)) { const v = f(); if (v) return v; }
  return null;
}
const $ = (s, root = document) => root.querySelector(s);
const byText = (sel, text, root = document) => [...root.querySelectorAll(sel)].find((x) => x.textContent.trim() === text);
const type = (el, v) => { el.value = v; el.dispatchEvent(new Event("input", { bubbles: true })); };
const choose = (el, v) => { el.value = v; el.dispatchEvent(new Event("input", { bubbles: true })); el.dispatchEvent(new Event("change", { bubbles: true })); };

export async function runCases(C, app) {
  const fails = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}${got === undefined ? "" : `: got ${JSON.stringify(got)}`}`); };
  const S = await import("/web/js/settings.js");
  const redraw = () => S.refreshDrawer();

  // ---- what a chain needs (pure)
  const P = { profiles: { code: { model: "a", loras: [] }, sec: { model: "a" }, max: { model: "b", loras: [] }, tuned: { model: "a", loras: [{ file: "x", scale: 1 }] },
    fast: { model: "c", loras: [] } }, models: { a: { downloaded: true }, b: { downloaded: true }, c: { downloaded: false } } };
  const step = (id, profile, over = {}) => ({ id, name: id, on: true, kind: "work", profile, found: "fix", fixer: "", ...over });
  const swaps = (...list) => C.stepNotes(list, P, "code").swaps;
  ok("same model, no change", swaps(step("1", "code"), step("2", "sec"), step("3", "")) === 0);
  ok("into max and back", swaps(step("1", "max"), step("2", "code"), step("3", "sec")) === 2);
  ok("other fine-tunes count as a change", swaps(step("1", "tuned"), step("2", "sec")) === 2);
  ok("a step that is off changes nothing", swaps(step("1", "max", { on: false }), step("2", "sec")) === 0);
  let n = C.stepNotes([step("1", "fast"), step("2", "gone"), step("3", "")], P, "code").notes;
  ok("model not downloaded is said", n[1].some((x) => x.warn && /isn't downloaded/.test(x.text)), n[1]);
  ok("unknown profile is said", n[2].some((x) => x.warn && /no profile called "gone"/.test(x.text)), n[2]);
  const check = (over) => C.stepNotes([step("w", "", { on: over.workOn ?? true }), step("c", "", { kind: "check", ...over })], P, "code").notes.c;
  ok("a check with a fixer is fine", check({}).length === 0);
  ok("nothing that is on can fix it", check({ workOn: false })[0]?.warn === true);
  ok("the chosen fixer is off", /that step is off/.test(check({ workOn: false, fixer: "w" })[0]?.text));
  ok("only reporting needs no fixer", check({ workOn: false, found: "report" }).length === 0);
  ok("copy names", C.copyName("A", ["A", "a (COPY)"]) === "A (copy 2)", C.copyName("A", ["A", "a (COPY)"]));
  ok("copy names fit", C.copyName("x".repeat(60), []).length === 60);
  const mended = C.mendFixers([step("c", "", { kind: "check", fixer: "w" }), step("w", "")]);
  ok("a fixer that now comes later is forgotten", mended[0].fixer === "");

  // ---- the page, on fresh demo data
  const realApi = app.api, realLoad = app.loadTools;
  const { DemoApi } = await import("/web/js/demo.js");
  const api = new DemoApi();
  const sub = { app, sect: (t, ...k) => { const s = document.createElement("section"); s.className = "sect"; const h3 = document.createElement("h3"); h3.textContent = t;
    s.append(h3, ...k.flat().filter(Boolean)); return s; },
  hint: (t) => { const p = document.createElement("p"); p.className = "hint"; p.textContent = t; return p; }, refresh: () => S.refreshDrawer() };
  const group = () => $("#sg-chains");
  const data = () => api.chainData();
  const dlg = () => $("#editor");
  const settled = async (v) => { await until(() => data().version >= v); await wait(30); };
  const save = () => dlg().querySelector("button[type=submit]").click();
  const openRow = async (id) => { if ($(`#ch-row-${id}`).getAttribute("aria-expanded") !== "true") $(`#ch-row-${id}`).click(); await wait(10); return $(`#ch-row-${id}`).closest("li"); };
  // the browser sends a dialog's "close" event with the next frame, and a tab in the background draws none
  const realClose = HTMLDialogElement.prototype.close;
  HTMLDialogElement.prototype.close = function close(v) {
    let sent = false;
    this.addEventListener("close", () => { sent = true; }, { once: true });
    realClose.call(this, v);
    setTimeout(() => { if (!sent) this.dispatchEvent(new Event("close")); }, 60);
  };
  try {
    app.api = api;
    C.initChains(sub);
    S.openSettingsGroup("chains");
    await until(() => $("#ch-row-plan-do"));
    ok("the ready-made chains are listed", group().querySelectorAll("[id^=ch-row-]").length === 3);
    ok("no null or object text", !/null|undefined|\[object/.test(group().textContent), group().textContent.match(/.{20}(null|undefined|\[object).{10}/)?.[0]);

    // on/off
    group().querySelector('[aria-label="Plan, Do on"]').click();
    await settled(1);
    ok("switching off is saved", data().chains[2].on === false && data().chains[2].steps.length === 2);

    // edit: typing survives redraws, order and fields come out right
    (await openRow("plan-code-security"));
    byText("button", "Edit", group()).click();
    await until(() => dlg()?.open);
    const ais = [...dlg().querySelectorAll("[data-step] .ch-ai")];
    ok("each step's AI can be picked without opening it", ais.map((x) => x.value).join() === "max,code,security" && !$("#ed-plan-text") && ais.every((x) => !x.disabled && x.offsetWidth > 60), ais.map((x) => x.value));
    $("#ch-open-code").click();
    const text = () => $("#ed-code-text");
    ok("saved instructions are in the box", text().value === data().chains[0].steps[1].instructions && text().value.length > 20);
    text().focus();
    type(text(), "typed by hand\nsecond line");
    text().setSelectionRange(5, 5);
    const same = text();
    for (let i = 0; i < 3; i++) redraw();
    ok("typed text, the cursor and the focus survive the drawer's redraws", text() === same && same.value === "typed by hand\nsecond line" && same.selectionStart === 5
      && document.activeElement === same);
    choose($("#ed-code-profile"), "max");
    ok("typed text survives a change of profile", text().value === "typed by hand\nsecond line");
    ok("the warning follows the profile", /Changes the model here/.test($("[data-step=security]", dlg()).textContent) && !/Changes the model here/.test($("[data-step=code]", dlg()).textContent));
    choose($("#ed-code-profile"), "code");
    choose($("#ed-plan-profile"), "code");
    ok("another AI for the plan, the step stays closed", $("#ed-plan-profile").value === "code" && !$("#ed-plan-text"));
    $("#ch-copy-code").click();
    const copied = [...dlg().querySelectorAll("[data-step]")].map((x) => x.dataset.step)[2];
    ok("copying a step", dlg().querySelectorAll("[data-step]").length === 4 && copied !== "code" && $(`#ed-${copied}-text`).value.startsWith("typed by hand"));
    $("#ch-open-security").click();
    choose($("#ed-security-fixer"), copied);
    type($("#ed-security-rounds"), "3");
    $(`#ch-down-${copied}`).click();
    ok("moving the fixer below the check goes back to the nearest one", $("#ed-security-fixer").value === "" && $("#ed-security-rounds").value === "3");
    $(`#ch-del-${copied}`).click();
    $("#ed-security-g-plan").click();
    ok("no limits at the start", ["minutes", "retries", "wait", "repeats"].every((k) => $(`#ed-chain-${k}`).value === "") && $("#ed-security-minutes").value === "");
    type($("#ed-chain-minutes"), "10");
    type($("#ed-chain-retries"), "2");
    type($("#ed-chain-wait"), "45");
    type($("#ed-chain-repeats"), "8");
    type($("#ed-chain-repeats"), ""); // emptied again: none
    type($("#ed-security-minutes"), "5");
    ok("improving first: as the chat is set", $("#ed-chain-improve").value === "chat");
    choose($("#ed-chain-improve"), "off");
    type($("#ed-chain-name"), "  ");
    save();
    await until(() => !$(".ed-err", dlg()).hidden);
    ok("a name is asked for, and the editor stays", dlg().open && /name/.test($(".ed-err", dlg()).textContent));
    type($("#ed-chain-name"), "Plan, Code, Security");
    // another device saves in between
    await api.chainsAction({ action: "delete", version: data().version, id: "plan-do" });
    save();
    await until(() => /another device/.test($(".ed-err", dlg()).textContent));
    ok("a clash keeps the text and says so", dlg().open && text().value.startsWith("typed by hand") && data().chains[0].steps[1].instructions !== text().value);
    save();
    await until(() => !dlg().open);
    const c0 = data().chains[0];
    ok("saving again saves it all", c0.steps.map((s) => s.id).join() === "plan,code,security" && c0.steps[1].instructions === "typed by hand\nsecond line"
      && c0.steps[2].rounds === 3 && c0.steps[2].gets.plan === true && c0.ready === true, c0);
    ok("limits are saved as numbers, empty means none", JSON.stringify(c0.limits) === JSON.stringify({ minutes: 10, retries: 2, wait: 45, repeats: 0 }) && c0.steps[2].minutes === 5, [c0.limits, c0.steps[2].minutes]);
    ok("and shown with the chain", /10 min for each step · 5 min for Security · tries again by itself up to 2 times after 45 seconds/.test(group().textContent), group().textContent);
    ok("never improved first: saved and shown", c0.improve === "off" && /never improved first/.test(group().textContent), c0.improve);
    ok("the plan's new AI is saved", c0.steps[0].profile === "code", c0.steps[0]);
    ok("and the other device's change is still there", data().chains.length === 2 && !$("#ch-row-plan-do"));

    // cancelling with changes asks, and keeps them
    await wait(20);
    byText("button", "Edit", await openRow("code-security")).click();
    await until(() => dlg().open);
    $("#ch-open-code").click();
    type(text(), "half an idea");
    byText("button", "Cancel", dlg()).click();
    await until(() => $("#dialog").open);
    byText("button", "Keep editing", $("#dialog")).click();
    await until(() => dlg().open);
    ok("keep editing brings the text back", text()?.value === "half an idea");
    byText("button", "Cancel", dlg()).click();
    await until(() => $("#dialog").open);
    byText("button", "Throw away", $("#dialog")).click();
    await until(() => !$("#dialog").open);
    await wait(30);
    ok("throwing away saves nothing", !dlg().open && data().chains[1].steps[0].instructions !== "half an idea");

    // a new chain, copy, delete, bring back
    byText("button", "Make a chain", group()).click();
    await until(() => dlg().open);
    type($("#ed-chain-name"), "Mine");
    type(dlg().querySelector('[id$="-name"][id^="ed-s"]'), "Only step");
    for (let i = 0; i < 12; i++) $("#ch-add").disabled || $("#ch-add").click();
    ok("at most 12 steps", dlg().querySelectorAll("[data-step]").length === 12 && $("#ch-add").disabled);
    for (const b of [...dlg().querySelectorAll("[id^=ch-del-]")].slice(1).map((x) => x.id)) $("#" + b).click();
    ok("the last step can't be deleted", dlg().querySelectorAll("[data-step]").length === 1 && dlg().querySelector("[id^=ch-del-]").disabled);
    save();
    await until(() => !dlg().open);
    const mine = data().chains.at(-1);
    ok("a new chain has no limits", JSON.stringify(mine.limits) === JSON.stringify({ minutes: 0, retries: -1, wait: 30, repeats: 0 }) && mine.steps[0].rounds === 0 && !mine.steps[0].minutes, mine);
    ok("the new chain is saved", mine.name === "Mine" && mine.steps[0].name === "Only step" && mine.steps[0].gets.previous === true, mine);
    await wait(20);
    byText("button", "Copy", await openRow(mine.id)).click();
    await until(() => data().chains.length === 4);
    ok("a copy gets its own name", data().chains.at(-1).name === "Mine (copy)" && data().chains.at(-1).id !== mine.id);
    await wait(30);
    byText("button", "Delete", $(`#ch-row-${mine.id}`).closest("li")).click();
    await until(() => $("#dialog").open);
    ok("deleting says where the copy stays", /chain-backups/.test($("#dialog").textContent));
    byText("button", "Delete", $("#dialog")).click();
    await until(() => data().chains.length === 3);
    await wait(30);
    byText("button", "Bring back the ready-made ones", group()).click();
    await until(() => data().chains.some((c) => c.id === "plan-do"));
    ok("the deleted ready-made chain is back, the edited one untouched", data().chains[0].steps[1].instructions === "typed by hand\nsecond line");

    // calling other AIs, two quick clicks one after the other
    await wait(30);
    let loads = 0;
    app.loadTools = async () => { loads++; };
    let v = data().version;
    ok("calling is off at the start", data().calls.on === false && !(await api.tools()).call_tools);
    group().querySelector('[aria-label="Calling other AIs"]').click();
    group().querySelector('[aria-label="Load the first model again at the end"]').click();
    await settled(v + 2);
    ok("both quick changes are saved", data().calls.on === true && data().calls.reload === false, data().calls);
    ok("the tool list is read again", loads === 2 && (await api.tools()).call_tools.length === 3, loads);
    choose($("#ch-which"), "some");
    await settled(v + 3);
    $("#ch-p-fast").click();
    await settled(v + 4);
    ok("allowed profiles", !data().calls.profiles.includes("fast") && data().calls.profiles.includes("max"), data().calls.profiles);
    choose($("#ch-max"), "3");
    await settled(v + 5);
    ok("calls per answer is a number", data().calls.max === 3);

    // the prompt helper
    choose($("#ch-improver"), "max");
    await settled(v + 6);
    ok("the helper's profile, with its cost said", data().improve.profile === "max" && /changes the model before and after/.test(group().textContent));
    byText("button", "Change", group()).click();
    await until(() => dlg().open);
    type($("#ed-improve-text"), "x".repeat(8001));
    save();
    await until(() => !$(".ed-err", dlg()).hidden);
    ok("too long is said", /8,001/.test($(".ed-err", dlg()).textContent));
    type($("#ed-improve-text"), "be brief");
    redraw();
    save();
    await until(() => !dlg().open);
    ok("the helper's instructions are saved", data().improve.instructions === "be brief" && data().improve.profile === "max");

    // people who aren't admins
    data().can_edit = false;
    C.initChains(sub);
    await C.loadChains(true);
    await wait(20);
    const live = [...group().querySelectorAll(".sw,select,input,.btn")].filter((x) => !x.disabled && x.textContent !== "See");
    ok("nothing can be changed", live.length === 0, live.map((x) => x.outerHTML.slice(0, 80)));
    ok("and it says why", /Only an admin can change them/.test(group().textContent));
    byText("button", "See the steps", await openRow("code-security")).click();
    await until(() => dlg().open);
    ok("the steps can be read, not changed", $("#ed-security-text").value.length > 20 && [...dlg().querySelectorAll(".ch-editor input,.ch-editor select,.ch-editor textarea,.ch-editor .sw")].every((x) => x.disabled)
      && !dlg().querySelector(".ch-btns"));
    v = data().version;
    save();
    await until(() => !dlg().open);
    ok("closing saves nothing", data().version === v);

    // an answer that doesn't come
    C.initChains(sub);
    api.chains = async () => { throw new Error("can't reach the server"); };
    await C.loadChains(true);
    await wait(20);
    ok("a failed load is said", /can't reach the server/.test(group().textContent));
  } finally {
    if (dlg()?.open) dlg().close("cancel");
    await wait(20);
    if ($("#dialog").open) $("#dialog").close("ok");
    await wait(100);
    HTMLDialogElement.prototype.close = realClose;
    app.api = realApi;
    app.loadTools = realLoad;
    C.initChains(sub);
    S.toggleDrawer(false);
    await C.loadChains(true);
  }
  return fails;
}
