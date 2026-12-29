// Runs every browser case file against the open app (/web/?demo on a plain file server of the project folder) and
// returns {name: failures}; [] = passed. In the page's console:
//   (await import("/tests/run_browser_cases.mjs")).runAll()        all of them
//   (await import("/tests/run_browser_cases.mjs")).runAll(["loop"]) only some
const v = Date.now();
// after an edit: freshen the browser's cached copies, then reload the page
export const refresh = (names) => Promise.all(names.map((n) => fetch(`/web/${n}`, { cache: "reload" }))).then(() => location.reload());
const js = (name) => import(`/web/js/${name}.js`);
const FILES = {
  show: async (T) => T.runCases(),
  reads: async (T) => T.runCases(await js("reads"), await js("chat")),
  oncall: async (T) => T.runCases(await js("oncall"), await js("tools"), await js("notes"), await js("chat")),
  projects: async (T) => T.runCases(await js("projects"), await js("tools"), await js("chat")),
  notes: async (T) => T.runCases(await js("notes")),
  tiles: async (T) => T.runCases(await js("tiles")),
  fileindex: async (T) => T.runCases(await js("fileindex")),
  labmemory: async (T) => T.runCases(await js("chat"), await js("notes"), await js("reads"), await js("fileindex"), await js("condense")),
  stuck: async (T) => T.runCases(await js("runaway")),
  request: async (T) => T.runCases(await js("chat")),
  salvage: async (T) => T.runCases(await js("chat"), window.__app),
  progress: async (T) => T.runCases(await js("chat"), window.__app),
  viewer: async (T) => T.runCases(await js("chat"), window.__app),
  steer: async (T) => T.runCases(await js("chat"), await js("ui"), window.__app),
  pictures: async (T) => T.runCases(await js("chat"), await js("tools"), window.__app),
  chainsettings: async (T) => T.runCases(await js("settings/chains"), window.__app),
  loop: async (T) => T.runCases(await js("chat"), window.__app),
  answering: async (T) => T.runCases(await js("answering")),
  condense: async (T) => T.runCases(await js("chat"), window.__app),
  chains: async (T) => T.runCases(await js("chat"), await js("steps"), window.__app),
  improve: async (T) => T.runCases(await js("improve"), await js("steps"), window.__app),
  makes: async (T) => T.runCases(await js("render"), await js("makes"), await js("words"), await js("chat"), window.__app),
  wordbyword: async (T) => T.runCases(await js("lab/words"), window.__app),
  training: async (T) => T.runCases(window.__app),
  netview: async (T) => T.runCases(await js("netview"), window.__app),
  plan: async (T) => T.runCases(await js("chat"), await js("plan"), window.__app),
  resources: async (T) => T.runCases(),
  switch: async (T) => T.runCases(), // needs its tab in front, and the real poll
  lab_timing: async (T) => T.runCases(),
  bench: async (T) => T.runCases(),
  lab_lists: async (T) => T.runCases(),
  settings: async (T) => T.runCases(),
  checked: async (T) => T.runCases(await js("checked"), await js("chat"), window.__app),
  templates: async (T) => T.runCases(await js("templates"), window.__app),
  models: async (T) => T.runCases(),
  livebrowser: async (T) => T.runCases(null, window.__app), // about 40 s; also at 375 px wide
};
export async function runAll(names = Object.keys(FILES)) {
  const app = window.__app, out = {};
  while (!app.booted || !app.chat || !app.toolsInfo) await new Promise((r) => setTimeout(r, 20));
  // the page's own status poll would put the demo's engine back in the middle of a case: none while the cases run
  const poll = app.realPoll = app.pollStatus; // realPoll: for a case about what the status brings
  app.pollStatus = async () => app.status;
  await new Promise((r) => setTimeout(r, 700)); // and one that was already on its way has landed
  for (const n of names) {
    app.pollStatus = n === "switch" ? poll : async () => app.status; // switching is about what a status poll brings
    try { const r = await FILES[n](await import(`/tests/${n}_cases.mjs?v=${v}`)); out[n] = r?.failed || r; } catch (e) { out[n] = [`threw: ${e.stack || e}`]; }
  }
  app.pollStatus = poll;
  return out;
}
