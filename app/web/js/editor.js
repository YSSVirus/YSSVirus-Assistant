// A pop-up editor for Settings forms (profiles, models, tools). It lives in its own <dialog>, outside the
// Settings drawer, so the drawer redrawing on every status poll never wipes what's being typed.
import { h, icon } from "./ui.js";

let dlg = null;

function dialogEl() {
  if (!dlg) {
    dlg = h("dialog.dialog.wide.editor", { id: "editor", "aria-labelledby": "editor-title" });
    document.body.append(dlg);
  }
  return dlg;
}

const fid = (id) => "ed-" + id;

/** One field. f: {id, label, type, value, options, min, max, step, hint, placeholder, rows, required, mono} */
export function field(f) {
  const id = fid(f.id);
  let inp;
  if (f.type === "textarea" || f.type === "code") {
    inp = h("textarea", { id, rows: f.rows || 4, placeholder: f.placeholder || "", spellcheck: f.type === "code" ? "false" : "true",
      class: f.type === "code" ? "mono" : "" });
    inp.value = f.value ?? "";
  } else if (f.type === "select") {
    inp = h("select", { id }, (f.options || []).map(([v, t]) => h("option", { value: v, selected: String(v) === String(f.value ?? "") }, t)));
  } else if (f.type === "check") {
    inp = h("input", { id, type: "checkbox", checked: !!f.value });
    return h("label.ed-check", { for: id, dataset: { key: f.id } }, inp, h("span", {}, f.label), f.hint ? h("small", {}, f.hint) : null);
  } else {
    inp = h("input", { id, type: f.type === "number" ? "number" : "text", placeholder: f.placeholder || "", spellcheck: "false",
      autocomplete: "off", min: f.min, max: f.max, step: f.step ?? (f.type === "number" ? "any" : undefined) });
    inp.value = f.value ?? "";
  }
  return h("div.ed-field", { dataset: { key: f.id } }, h("label", { for: id }, f.label, f.required ? h("span.req", { "aria-hidden": "true" }, " *") : null),
    inp, f.hint ? h("small", {}, f.hint) : null);
}

/** Read a field's value back: numbers as numbers ("" = not set), checkboxes as booleans. */
export function readField(root, f) {
  const el = root.querySelector("#" + fid(f.id));
  if (!el) return undefined;
  if (f.type === "check") return el.checked;
  const v = el.value;
  if (f.type === "number") return v.trim() === "" ? "" : Number(v);
  return v;
}

/**
 * Open the editor. fields: list of field specs (or DOM nodes for custom parts).
 * onSave(values, dlg) may throw: the message is shown and the editor stays open.
 * Resolves to onSave's result, or null when cancelled.
 */
export function openEditor({ title, intro = "", fields = [], ok = "Save", danger = false, onSave, extra = null, wide = true }) {
  const d = dialogEl();
  d.classList.toggle("wide", wide);
  const err = h("p.ed-err", { role: "alert", hidden: true });
  const form = h("form.ed-form", { method: "dialog", novalidate: true });
  const body = h("div.ed-body", {}, ...fields.map((f) => (f instanceof Node ? f : field(f))), extra);
  const save = h("button.btn" + (danger ? ".danger" : ".primary"), { type: "submit" }, ok);
  form.append(...[
    h("div.ed-head", {}, h("h2", { id: "editor-title" }, title),
      h("button.icon-btn", { type: "button", "aria-label": "Close", onclick: () => d.close("cancel") }, icon("i-x"))),
    intro ? h("p", {}, intro) : null,
    body, err,
    h("div.row", {}, h("button.btn", { type: "button", onclick: () => d.close("cancel") }, "Cancel"), save),
  ].filter(Boolean));
  d.replaceChildren(form);
  return new Promise((resolve) => {
    let result = null;
    d.addEventListener("close", () => resolve(d.returnValue === "ok" ? result : null), { once: true });
    form.onsubmit = async (e) => {
      e.preventDefault();
      const vals = {};
      for (const f of fields) if (!(f instanceof Node) && f.id) vals[f.id] = readField(form, f);
      const missing = fields.find((f) => !(f instanceof Node) && f.required && (vals[f.id] === "" || vals[f.id] == null));
      if (missing) { err.textContent = `${missing.label} is needed.`; err.hidden = false; form.querySelector("#" + fid(missing.id))?.focus(); return; }
      save.disabled = true;
      err.hidden = true;
      try {
        result = onSave ? await onSave(vals, form) : vals;
        if (result === false) return; // onSave showed its own message
        d.close("ok");
      } catch (x) {
        err.textContent = x.message || String(x);
        err.hidden = false;
      } finally { save.disabled = false; }
    };
    d.returnValue = "";
    d.showModal();
    form.querySelector(".ed-body input, .ed-body textarea, .ed-body select")?.focus();
  });
}

export const editorOpen = () => !!dlg?.open;
