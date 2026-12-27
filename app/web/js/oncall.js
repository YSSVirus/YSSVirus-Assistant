// On-call tools (v72): rarely used tools stand in every request as one line each, not with their full description.
// use_tool gives the full description of one, then runs it. The app turns such a call into the real tool BEFORE
// anything looks at it (approvals, permissions, logs, cards, loop checks), so nothing about how a tool runs changes.
// The request keeps the call as the model wrote it (c.via), so the next one is still an exact continuation.
// Pure: no page, no app.

export const USE = "use_tool";

/** A tool's description as one short line: its first sentence. */
export function oneLine(text, max = 90) {
  const s = String(text || "").replace(/\s+/g, " ").trim();
  const first = /^.*?[.!?](?=\s|$)/.exec(s)?.[0] || s;
  const t = first.replace(/[.!?]$/, "");
  return t.length > max ? `${t.slice(0, max - 1).trimEnd()}…` : t;
}

/** The definition of use_tool for these tools, or null when none are on call. */
export function useDef(tools) {
  const on = tools.filter((t) => t.x_call);
  if (!on.length) return null;
  return { type: "function", function: { name: USE,
    description: "More tools you have, used less often. They work like your other tools. Call this with name and no arguments to "
      + "get a tool's full description, then again with its arguments to run it.\n"
      + on.map((t) => `- ${t.function.name}: ${oneLine(t.function.description)}`).join("\n"),
    parameters: { type: "object", properties: {
      name: { type: "string", enum: on.map((t) => t.function.name) },
      arguments: { type: "object", description: "The tool's own arguments. Leave out to read its description first." } },
    required: ["name"] } } };
}

/** What a use_tool call means: {name, args} (run this tool) or {say, ok} (an answer from the app: the description, or what's wrong). */
export function readUse(raw, tools) {
  let a = null;
  try { a = JSON.parse(raw || "{}"); } catch { /* said below */ }
  if (!a || typeof a !== "object" || Array.isArray(a)) return { ok: false, say: "Error: the arguments aren't valid JSON." };
  const t = tools.find((x) => x.function.name === a.name);
  if (!t) {
    return { ok: false, say: `Error: there is no tool called ${String(a.name || "(no name given)").slice(0, 80)}. On call: `
      + `${tools.filter((x) => x.x_call).map((x) => x.function.name).join(", ")}.` };
  }
  let args = a.arguments;
  if (typeof args === "string" && args.trim()) { try { args = JSON.parse(args); } catch { args = null; } }
  // a model sometimes puts the tool's own arguments beside the name
  if (args === undefined) {
    const { name, arguments: _, ...rest } = a; // eslint-disable-line no-unused-vars
    const props = t.function.parameters?.properties || {};
    if (Object.keys(rest).length && Object.keys(rest).every((k) => k in props)) args = rest;
  }
  const p = t.function.parameters || {};
  const about = `${t.function.name}: ${t.function.description}\nArguments (JSON schema): ${JSON.stringify(p)}`;
  if (args === undefined || args === "") {
    if (!Object.keys(p.properties || {}).length) return { name: t.function.name, args: {} }; // nothing to ask for
    return { ok: true, say: `${about}\nNothing ran yet. To run it, call ${USE} with name "${t.function.name}" and arguments.` };
  }
  if (!args || typeof args !== "object" || Array.isArray(args)) return { ok: false, say: `Error: arguments must be an object. Nothing ran.\n${about}` };
  const missing = (p.required || []).filter((k) => args[k] === undefined);
  if (missing.length) return { ok: false, say: `Error: ${missing.join(", ")} missing. Nothing ran.\n${about}` };
  return { name: t.function.name, args };
}

/** Turn a use_tool call into the real one, in place: c.via keeps what the model wrote. A question for a description
 *  (or a mistake) keeps the name use_tool and gets its answer in c.said. Any other call stays as it is. */
export function realCall(c, tools) {
  if (c.name !== USE) return c;
  const r = readUse(c.arguments, tools);
  if (r.name) Object.assign(c, { via: c.arguments || "{}", name: r.name, arguments: JSON.stringify(r.args) });
  else c.said = { ok: r.ok, text: r.say };
  return c;
}
