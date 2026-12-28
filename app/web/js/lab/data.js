// Model Lab datasets: training examples collected from rated test answers and chats. They can teach a small model made
// on this PC (Train a model), or be exported as JSONL to fine-tune a big downloaded model elsewhere (a LoRA needs far more
// graphics memory than a home PC has); that LoRA goes back into the adapters folder (Settings → Models & profiles).

import { h, iconBtn, ask, askForm, download } from "../ui.js";
import { L, api, call, reload, go, btn, when, fold, opens } from "./common.js";

const st = { name: "", rows: null };

export function datasetsTab() {
  if (L.view.dataset) return datasetView(L.view.dataset);
  const list = L.data.datasets;
  return [h("div.lab-toolbar", {}, h("h3", {}, "Datasets")),
    h("p.hint", {}, "Collect good answers as training examples: in a run's comparison use \"Add to a dataset\" (pick a worse column too "
      + "to make a preference pair), or in a chat use a message's menu. Teach them to a model of your own in Train a model, or export them to train a LoRA for a big model elsewhere."),
    list.length ? h("div.lab-tablewrap", {}, h("table.lab-table.click", {},
      h("thead", {}, h("tr", {}, ...["Dataset", "Examples", "Rated good", "Preference pairs", "Changed"].map((t) => h("th", {}, t)))),
      h("tbody", {}, list.map((d) => h("tr", opens(() => go({ tab: "datasets", dataset: d.name })),
      h("td", {}, h("b", {}, d.name)), h("td.num", {}, d.rows), h("td.num", {}, d.good), h("td.num", {}, d.pairs), h("td", {}, when(d.updated)))))))
      : h("div.lab-empty", {}, h("p", {}, "No datasets yet.")),
    howTo()];
}

function howTo() {
  return fold("data:how", "How to train a LoRA from a dataset", "",
    h("ol", {},
      h("li", {}, "Export it: \"Chat examples (SFT)\" for supervised fine-tuning, or \"Preference pairs (DPO)\" when you collected better/worse answers."),
      h("li", {}, "Train on a GPU that can (Google Colab or a rented card) with Unsloth or TRL, on the same base model your profile uses (for example the small model of the fast profile)."),
      h("li", {}, "Convert the adapter to GGUF (llama.cpp's convert_lora_to_gguf.py) and put the file in the adapters folder."),
      h("li", {}, "Add it to a profile in Settings → Models & profiles, then compare it here: make a suite with the profile at different LoRA strengths (for example 0 and 0.8).")));
}

function datasetView(name) {
  if (st.name !== name) { st.name = name; st.rows = null; load(name); }
  const head = h("div.lab-toolbar", {},
    iconBtn("i-left", "Back to datasets", () => go({ tab: "datasets" })),
    h("h3", {}, name),
    h("div.row", {},
      btn("Export chat examples (SFT)", () => exportAs(name, "sft"), "", "i-download"),
      btn("Export preference pairs (DPO)", () => exportAs(name, "dpo"), "", "i-download")));
  if (!st.rows) return [head, h("p.hint", {}, "Loading…")];
  return [head,
    st.rows.length ? h("div.lab-rows", {}, st.rows.map((r) => {
      const user = [...r.messages].reverse().find((m) => m.role === "user")?.content || "";
      return h("div.lab-row", {},
        h("div.lab-row-head", {}, h("b", {}, user.slice(0, 140)),
          h("span.hint", {}, `rating ${r.rating ?? 0}${r.rejected ? " · has a worse answer" : ""}${r.source ? ` · ${r.source}` : ""}`),
          h("div.row", {},
            btn("Rate", () => rate(name, r)),
            btn("Remove", async () => {
              if (!await ask({ title: "Remove this example?", text: "It's left out of exports (the file keeps a record).", ok: "Remove", danger: true })) return;
              if (await call(() => api.post("/datasets/remove", { name, id: r.id }), "Removed")) { await load(name); await reload(); }
            }, ".danger"))),
        h("details", {}, h("summary", {}, `${r.messages.length} message(s)`),
          ...r.messages.map((m) => h("div.lab-turn", {}, h("span.hint", {}, m.role), h("pre.lab-pre.small", {}, m.content))),
          r.rejected ? h("div.lab-turn", {}, h("span.hint.bad", {}, "worse answer"), h("pre.lab-pre.small", {}, r.rejected)) : null),
        r.note ? h("p.hint", {}, r.note) : null);
    })) : h("p.hint", {}, "Empty.")];
}

async function load(name) {
  const r = await call(() => api.get(`/datasets/${encodeURIComponent(name)}`));
  if (r) { st.rows = r.rows; L.draw(); }
}

async function rate(name, r) {
  const f = await askForm({ title: "Rate this example", text: "-1 = bad, 0 = not rated, up to 10 = great. SFT exports can leave out low ratings.",
    ok: "Save", fields: [{ id: "rating", label: "Rating" }, { id: "note", label: "Note" }] });
  if (!f) return;
  const row = { ...r, rating: Number(f.rating || 0), note: f.note || r.note || "" };
  if (await call(() => api.post("/datasets", { name, rows: [row] }), "Saved")) await load(name);
}

async function exportAs(name, kind) {
  let min = 0;
  if (kind === "sft") {
    const f = await askForm({ title: "Export chat examples", text: "Only examples rated at least this (0 = everything not rated bad).",
      ok: "Export", fields: [{ id: "min", label: "Lowest rating" }] });
    if (!f) return;
    min = Number(f.min || 0);
  }
  const text = await call(() => api.text(`/datasets/${encodeURIComponent(name)}/export?kind=${kind}&min=${min}`));
  if (text === null) return;
  download(`${name.replace(/\s+/g, "_")}-${kind}.jsonl`, text === true ? "" : text, "application/x-ndjson");
}
