// Model Lab: choosing how much of the PC the model may use, per variant in a suite and when a run is started.
// A choice is "" (whatever is active when the run starts), a resource profile's name, or an object with settings of
// its own (resources.py). The server checks them; Auto can't be tested, because it changes by itself.

import { h } from "../ui.js";
import { L, check, field, num, select } from "./common.js";

const GPU = [["model", "as the model is set up"], ["fill", "fill it with as much as fits"], ["layers", "a number of layers"], ["none", "don't use it"]];
const PRIORITY = [["low", "low"], ["below", "below normal"], ["normal", "normal"], ["high", "high"]];
const SIZES = [4096, 8192, 16384, 32768, 49152, 65536, 98304, 131072, 196608, 262144];

/** The resource profiles that can be tested: [{name, label}]. Empty when the server doesn't offer them. */
export const resChoices = () => (L.data?.resources?.choices || []).filter((c) => c.name !== "auto");

/** A variant's resources in words: what the run used, else what the suite asks for; "" = whatever is active. */
export function resName(v) {
  if (v.frozen?.label) return v.frozen.label;
  if (!v.resources) return "";
  if (typeof v.resources === "object") return "Own values";
  return resChoices().find((c) => c.name === v.resources)?.label || v.resources;
}

/** Fields for settings of one's own. `s` is changed in place; `redraw` when other fields appear or go. */
export function ownValues(s, redraw) {
  const set = (k, v) => { if (v === null || v === undefined || v === "") delete s[k]; else s[k] = v; };
  const gpu = s.gpu || "model";
  const sizes = s.context && !SIZES.includes(s.context) ? [...SIZES, s.context].sort((a, b) => a - b) : SIZES;
  return h("div.lab-res-own", {},
    field("Graphics card", select(GPU, gpu, (x) => {
      set("gpu", x);
      if (x !== "layers") delete s.layers; else s.layers ??= 1;
      if (x !== "fill") delete s.free_gb;
      redraw();
    }, { "aria-label": "Graphics card" })),
    gpu === "layers" ? field("Layers on it", num(s.layers, (x) => set("layers", x), { min: 0, max: 999, step: 1, "aria-label": "Layers on the graphics card" })) : null,
    gpu === "fill" ? field("Keep free (GB)", num(s.free_gb, (x) => set("free_gb", x), { min: 0, max: 6, step: 0.1, placeholder: "0.5", "aria-label": "Graphics memory to keep free, in GB" })) : null,
    field("Chat memory", select([["", "the model's own"], ...sizes.map((n) => [n, `${n.toLocaleString("en-US")} tokens`])], s.context || "",
      (x) => set("context", x ? Number(x) : null), { "aria-label": "Chat memory" })),
    field("Keep it", select([["card", "on the graphics card"], ["small", "there, compressed (8-bit)"], ["ram", "in normal memory (RAM), slow"]], s.memory || "card",
      (x) => set("memory", x === "card" ? null : x), { "aria-label": "Where the chat memory is kept" })),
    field("Threads", num(s.threads, (x) => set("threads", x), { min: 0, step: 1, placeholder: "as set", "aria-label": "Processor threads" })),
    field("Processor cores", num(s.cores, (x) => set("cores", x), { min: 0, step: 1, placeholder: "all", "aria-label": "Processor cores" })),
    field("Priority", select(PRIORITY, s.priority || "normal", (x) => set("priority", x), { "aria-label": "Priority" })));
}

/** The Resources choice of one variant in the suite editor. */
export function variantResources(v, redraw) {
  const list = resChoices();
  if (!list.length && !v.resources) return [];
  const own = typeof v.resources === "object" && v.resources !== null;
  const known = own || !v.resources || list.some((c) => c.name === v.resources);
  return [field("Resources", select([["", "whatever is active then"], ...list.map((c) => [c.name, c.label]),
    ...(known ? [] : [[v.resources, `${v.resources} (doesn't exist any more)`]]), [":own", "own values…"]], own ? ":own" : v.resources || "", (x) => {
    if (x === ":own") v.resources = {}; else if (x) v.resources = x; else delete v.resources;
    redraw();
  })), own ? ownValues(v.resources, redraw) : null];
}

/** Tick boxes for a run. `st`: {ticks: Set, own: bool, values: {}}. */
export function tickChoices(st, redraw) {
  const now = L.data.resources;
  if (!now) return null;
  const box = (name, label) => check(label, st.ticks.has(name), (on) => { st.ticks[on ? "add" : "delete"](name); redraw(); });
  return h("div.lab-res-pick", { role: "group", "aria-label": "Resources to test" },
    box("active", `What is active now (${now.label})`), resChoices().map((c) => box(c.name, c.label)),
    check("Own values", st.own, (on) => { st.own = on; redraw(); }), st.own ? ownValues(st.values, redraw) : null);
}

/** What the ticks ask the server for: a list of choices ([] = as the suite says). */
export const ticked = (st) => [...st.ticks, ...(st.own ? [{ ...st.values }] : [])];

/** How many variants are left when their own resources are replaced; the same rule as testruns.with_resources. */
function bases(vs) {
  const seen = new Set();
  let n = 0;
  for (const v of vs) {
    const same = JSON.stringify(Object.entries(v).filter(([k]) => !["label", "resources", "frozen", "base_label"].includes(k)).sort());
    if ((v.resources || v.base_label) && seen.has(same)) continue;
    seen.add(same);
    n++;
  }
  return n;
}

/** How much a run will do: {cells, loads}. A run that already compared resources goes back to its own variants. */
export function runSize(suite, repeat, choices) {
  const vs = suite.variants;
  const n = choices.length ? bases(vs) * choices.length : vs.length;
  const kinds = choices.length ? new Set(vs.map((v) => v.profile)).size * choices.length
    : new Set(vs.map((v) => JSON.stringify([v.profile, v.resources || ""]))).size;
  return { cells: suite.tests.length * n * (repeat || suite.repeat || 1), loads: kinds };
}
