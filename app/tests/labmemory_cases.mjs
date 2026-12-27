// The Lab's memory rules (labmemory.py) are a port of the page's own. Both get the cases in labmemory_cases.json.gz; "want" is
// what the page's code gave. Here the page is checked against it, in test_labmemory.py the port: when only one side is
// changed, one of the two fails. After a wanted change to the page's rules: record() gives the new file's text (gzip it).

const plain = (x) => JSON.parse(JSON.stringify(x ?? null));
const M = (C, m) => ({ ...m, groups: m.groups?.map((g) => C.newGroup(m, g.from, g.to, ["actions", "notes", "steps"], g.text)) });

/** {name of a rule: (...arguments) => its result}. An answer ("m") comes with its groups as {from, to, text}. */
export const rules = (chat, notes, reads, index, condense) => ({
  bodyStub: chat.bodyStub, sentArgs: chat.sentArgs, capped: chat.capped, foldedNote: chat.foldedNote,
  roundMessages: (m, ...a) => chat.roundMessages(M(condense, m), ...a).map((x) => ({ ...x })),
  packRounds: (m, ...a) => { const x = M(condense, m), r = chat.packRounds(x, ...a); return r === true || r === false ? r : { ...r, rounds: [...r.rounds], pack: x.pack }; },
  salvageCall: (t) => { const r = chat.salvageCall(t); return r && { name: r.name, arguments: r.arguments, salvaged: r.salvaged }; },
  salvageNote: chat.salvageNote,
  cutRound: (res, part, how) => chat.cutRound(res, { content: "" }, "PC", part, how).calls[0].output,
  quoteResult: notes.quoteResult, unquote: notes.unquote, unquoteArgs: notes.unquoteArgs, writeRoomFor: notes.writeRoomFor,
  writePart: notes.writePart, partText: notes.partText, afterCut: notes.afterCut, partChars: notes.partChars, fitAfterCut: notes.fitAfterCut,
  notesBlockFor: notes.notesBlockFor, notesMaxFor: notes.notesMaxFor, factsOf: notes.factsOf, nudgeFor: notes.nudgeFor,
  notesHintFor: notes.notesHintFor, applyNotes: notes.applyNotes, archiveWith: notes.archiveWith,
  readBlocks: (t) => reads.readBlocks(t).map(({ path, a, b, lines }) => ({ path, a, b, lines: lines.map((l) => [l.n, l.t]) })),
  slimRead: reads.slimRead, askedAgain: reads.askedAgain, readStub: reads.readStub,
  addOutline: (l, o) => index.addOutline(l, o).list, movedText: index.movedText, indexBlock: index.indexBlock, nameNudge: index.nameNudge,
  runningAsk: (m, from, to, max) => condense.runningAsk(m, { from, to }, ["actions", "notes", "steps"], max),
});

const load = async () => new Response((await fetch(`/tests/labmemory_cases.json.gz?v=${Date.now()}`)).body.pipeThrough(new DecompressionStream("gzip"))).json();

export async function record(...mods) {
  const R = rules(...mods);
  return JSON.stringify((await load()).map(({ f, a }) => ({ f, a, want: plain(R[f](...plain(a))) })), null, 0).replaceAll('{"f":', '\n{"f":');
}

export async function runCases(...mods) {
  const R = rules(...mods), cases = await load(), bad = [];
  for (const [i, { f, a, want }] of cases.entries()) {
    const got = JSON.stringify(plain(R[f](...plain(a))));
    if (got !== JSON.stringify(want)) bad.push(`${i} ${f}: ${got.slice(0, 300)}`);
  }
  if (cases.length < 100) bad.push(`only ${cases.length} cases`);
  return { failed: bad, passed: cases.length - bad.length };
}
