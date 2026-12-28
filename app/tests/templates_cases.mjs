// Cases for v83: the template library (templates.js): blanks, filling them in, finding, and the panel itself.
export async function runCases(T, app) {
  const fails = [];
  const ok = (label, cond, got) => { if (!cond) fails.push(`${label}${got === undefined ? "" : `: got ${JSON.stringify(got)?.slice(0, 400)}`}`); };
  const b = T.blanks("Fix {{Program|calc.py}} in {{Language}} and {{Program|other}}. Keep {{ }} and { x }.");
  ok("each blank once, with its example", b.length === 2 && b[0].name === "Program" && b[0].example === "calc.py" && b[1].name === "Language", b);
  const f = T.fill("Fix {{Program|calc.py}}, {{Program}} in {{Language}}", { Program: "a$&b" });
  ok("filled in everywhere, word for word", f.includes("Fix a$&b, a$&b"), f);
  const r = await app.api.templates();
  ok("the library loads", Array.isArray(r?.templates) && r.templates.length > 2, r?.templates?.length);
  const hit = T.find(r.templates, r.templates[0].title);
  ok("found by title", (hit.templates || hit).some?.((t) => t.id === r.templates[0].id), hit);

  // ---- folders, and list or icons
  const wait = async (fn) => { for (let i = 0; i < 150; i++) { const v = fn(); if (v) return v; await new Promise((r) => setTimeout(r, 20)); } return null; };
  const answer = async (words) => { const d = await wait(() => document.querySelector("#dialog[open]")); if (words !== undefined) d.querySelector("#dialog-input").value = words; d.querySelector("[type=submit]").click(); };
  const pref = app.prefs.tplView;
  app.setPref("tplView", "list");
  const v = T.templatesView(app, {}), $ = (s) => v.querySelector(s), $$ = (s) => [...v.querySelectorAll(s)];
  document.body.append(v);
  await wait(() => $(".tp-row"));
  const folder = () => $$(".tp-list section").find((x) => x.querySelector("h5")?.textContent.trim() === "Game ideas");
  ok("an empty folder shows in the list", /Empty/.test(folder()?.textContent), $(".tp-list").textContent);
  $('.tp-row[data-id="game-small"]').click();
  $("#tp-folder").value = "Game ideas"; $("#tp-folder").dispatchEvent(new Event("change"));
  ok("moved with the list of folders", await wait(() => folder()?.querySelector('[data-id="game-small"]')) && $$('.tp-row[data-id="game-small"]').length === 2, folder()?.textContent);
  $(".tp-newf").click(); await answer("Work");
  ok("a new folder", await wait(() => $$(".tp-list h5").some((x) => x.textContent.trim() === "Work")));
  $('.tp-views [data-v="icons"]').click();
  const tiles = () => $$(".tp-tile b").map((x) => x.textContent);
  ok("icons: folders first, and it is remembered", app.prefs.tplView === "icons" && v.dataset.view === "icons" && tiles().slice(0, 3).join() === "Game ideas,Work,New folder" && !$(".tp-row"), tiles());
  const drop = (el, id) => { const d = new DataTransfer(); d.setData("text/x-template", id); el.dispatchEvent(new DragEvent("dragover", { dataTransfer: d, bubbles: true, cancelable: true })); el.dispatchEvent(new DragEvent("drop", { dataTransfer: d, bubbles: true, cancelable: true })); };
  drop($$(".tp-folder").find((x) => /^Work/.test(x.textContent.trim())), "code");
  ok("dragged into a folder", await wait(() => $$(".tp-folder").some((x) => /Work\s*1 template/.test(x.textContent))), $(".tp-list").textContent);
  $$(".tp-folder").find((x) => /Work/.test(x.textContent)).click();
  ok("a folder opens", tiles().join() === "Senior engineer" && $(".tp-path b").textContent === "Work", tiles());
  $('.tp-facts [aria-label^="Rename"]').click(); await answer("Job");
  ok("renamed, and still in it", await wait(() => $(".tp-path b")?.textContent === "Job") && tiles().length === 1, $(".tp-list").textContent);
  $(".tp-tile").click();
  ok("a template opens over the whole page, with a way back", v.dataset.one === "true" && !!$(".tp-back") && /senior software engineer/.test($(".tp-text").textContent));
  $(".tp-back").click();
  $('.tp-facts [aria-label^="Delete"]').click(); await answer();
  ok("a folder goes, what was in it stays", await wait(() => !$(".tp-path")) && !tiles().includes("Job") && (await app.api.templates()).templates.some((x) => x.id === "code" && !x.folder), tiles());
  const s = $(".tp-search"); s.value = "error"; s.dispatchEvent(new Event("input"));
  ok("finding among icons", tiles().includes("Fix this error") && !tiles().includes("New folder"), tiles());
  ok("no word null", !/null|undefined/.test(v.textContent), v.textContent);
  v.remove(); app.setPref("tplView", pref);
  return fails;
}
