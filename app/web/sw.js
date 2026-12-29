// App-shell cache so the UI opens instantly and offline. API and model traffic is never cached.
const CACHE = "yssvirus-shell-v93";
const SHELL = ["./", "index.html", "app.css", "manifest.webmanifest", "icons/logo.svg",
  "js/main.js", "js/api.js", "js/ui.js", "js/chat.js", "js/render.js", "js/store.js", "js/attach.js", "js/settings.js", "js/help.js", "js/helptexts.js", "js/modelpage/software.js", "js/account.js", "js/tools.js", "js/runaway.js", "js/notes.js", "js/reads.js", "js/fileindex.js", "js/projects.js", "js/oncall.js", "js/demo.js", "js/theme.js", "js/meter.js", "js/busy.js", "js/progress.js", "js/perms.js", "js/memory.js", "js/notify.js", "js/native.js", "js/editor.js", "js/settings/models.js", "js/settings/toolsmgr.js", "js/calendar.js", "js/schedules.js", "js/gmail.js", "js/voice.js", "js/answering.js", "js/condense.js", "js/pictures.js", "js/steps.js", "js/tiles.js", "js/tileview.js", "js/improve.js", "js/plan.js", "js/makes.js", "js/words.js", "js/netview.js", "draw.html", "js/drawbox.js", "js/templates.js", "js/checked.js", "js/livebrowser.js", "js/livemark.js", "js/settings/chains.js", "js/settings/resources.js", "js/settings/livebrowser.js",
  "js/modelpage/models.js", "js/lab/lab.js", "js/lab/common.js", "js/lab/compare.js", "js/lab/steps.js", "js/show/show.js", "js/show/model.js", "js/show/mesh.js", "js/lab/bench.js", "js/lab/edit.js", "js/lab/data.js", "js/lab/words.js", "js/lab/train.js", "js/lab/gen.js", "js/lab/res.js", "js/lab/timing.js",
  "vendor/marked.esm.js", "vendor/purify.es.mjs", "vendor/hljs/highlight.min.js",
  "vendor/fonts/inter-latin-wght-normal.woff2", "vendor/fonts/jetbrains-mono-latin-400-normal.woff2"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin) return;
  if (/^\/(api|v1|completion|props|lora-adapters|slots|health|tokenize|detokenize)\b/.test(url.pathname)) return;
  // network first (so updates show up at once), cache as the fallback
  e.respondWith(fetch(e.request).then((res) => {
    if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(e.request, copy)); }
    return res;
  }).catch(() => caches.match(e.request).then((r) => r || caches.match("index.html"))));
});
