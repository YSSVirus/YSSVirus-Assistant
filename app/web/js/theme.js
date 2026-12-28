// Runs before first paint so the page never flashes the wrong theme or text size.
(function () {
  try {
    var p = JSON.parse(localStorage.getItem("prefs") || "{}");
    var t = p.theme === "light" || p.theme === "dark" ? p.theme
      : (window.matchMedia && matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
    document.documentElement.dataset.theme = t;
    if (p.size && p.size !== "m") document.documentElement.dataset.size = p.size;
    if (p.chat === "bubbles") document.documentElement.dataset.chat = "bubbles";
    if (p.compact) document.documentElement.dataset.compact = "";
  } catch (e) {
    document.documentElement.dataset.theme = "dark";
  }
})();
