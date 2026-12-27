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
  return fails;
}
