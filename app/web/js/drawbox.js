// Runs in draw.html: a box of its own without this app's sign-in, storage or network (its rules come from the gateway).
// It gets the text of a diagram and gives back a picture (SVG), which the app only ever shows as an image. So whatever a
// model writes in a diagram, or a fault in the drawing library, can't reach the chat.
/* global mermaid */
const FONT = '"Segoe UI", Roboto, Arial, sans-serif';
let n = 0;

function setup(dark) {
  mermaid.initialize({ startOnLoad: false, securityLevel: "strict", theme: dark ? "dark" : "default", fontFamily: FONT, themeVariables: { fontFamily: FONT },
    htmlLabels: false, flowchart: { htmlLabels: false, useMaxWidth: false }, class: { htmlLabels: false }, maxTextSize: 60000, maxEdges: 800, suppressErrorRendering: true });
}

async function draw({ code, dark }) {
  setup(dark);
  const { svg, diagramType } = await mermaid.render(`d${++n}`, code);
  const box = document.createElement("div");
  box.innerHTML = svg;
  const el = box.querySelector("svg");
  const v = (el.getAttribute("viewBox") || "").trim().split(/[\s,]+/).map(Number);
  let [w, h] = v.length === 4 && v[2] > 0 && v[3] > 0 ? [v[2], v[3]] : [parseFloat(el.getAttribute("width")) || 800, parseFloat(el.getAttribute("height")) || 500];
  if (v.length !== 4) el.setAttribute("viewBox", `0 0 ${w} ${h}`);
  w = Math.ceil(w); h = Math.ceil(h);
  el.setAttribute("width", w);
  el.setAttribute("height", h);
  el.style.maxWidth = "";
  return { svg: new XMLSerializer().serializeToString(el), w, h, type: diagramType };
}

let queue = Promise.resolve(); // one at a time: the library keeps its settings for the whole page
addEventListener("message", (e) => {
  if (e.source !== parent || typeof e.data?.id !== "number" || typeof e.data.code !== "string") return;
  const { id } = e.data;
  queue = queue.then(() => draw(e.data)).then((r) => parent.postMessage({ id, ...r }, "*"),
    (err) => parent.postMessage({ id, error: String(err?.message || err).slice(0, 600) }, "*"));
});
parent.postMessage({ ready: true }, "*");
