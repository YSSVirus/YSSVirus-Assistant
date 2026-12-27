// "This page is working on an answer": a small beat to the server, so a model change someone else asked for waits for
// the whole answer, also while an action runs or a question is open (switchqueue.py). The server stops waiting three
// minutes after the last beat, so a page that crashed or was closed never holds the model for ever.
//
//   const over = answering(app.api);     // the answer starts
//   try { ... } finally { over(); }      // finished, failed or stopped

const EVERY = 20000;

let count = 0, timer = 0, api = null, line = Promise.resolve();

// one after another, so a late "yes" can't arrive after the "no"
function send(on) {
  const to = api;
  line = line.then(() => to.answering(on)).catch(() => {});
  return line;
}

/** Starts the beat; returns the function that ends it (safe to call twice). Several at once count as one. */
export function answering(to, every = EVERY) {
  api = to;
  if (count++ === 0) {
    send(true);
    timer = setInterval(() => send(true), every);
  }
  let open = true;
  return () => {
    if (!open) return line;
    open = false;
    if (--count > 0) return line;
    clearInterval(timer);
    return send(false);
  };
}
