"""Tries the benchmark's own checks in the real box (needs Docker; not part of the automatic tests):

    python tests/bench_check.py [test id ...] [--keep <folder>]

For every test done in the box: with a right answer (bench_solutions.py, or the set's own for HumanEval) every check has to pass,
and with the box left as it was at least one has to fail. No model is used."""
import json
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(Path(__file__).parent)]
import boxtools  # noqa: E402
import labpack  # noqa: E402
import testruns  # noqa: E402
from bench_solutions import ANSWERS, SOLUTIONS  # noqa: E402

HE = {labpack._public(x, labpack.sources(), 0)["id"]: x for x in json.loads(labpack.PUBLIC.read_text(encoding="utf-8"))["items"] if "solution" in x}


def right_words(t: dict) -> str:
    """The final answer of a test that only wants a number."""
    return next((f"Answer: {c['value']}" for c in t["checks"] if c["kind"] == "number"), ANSWERS.get(t["id"], "Done."))


def once(t: dict, folder: Path, good: bool) -> tuple[bool, float | None, list]:
    b = t["box"]
    box = boxtools.Box(folder, image=b.get("image") or "", memory=b.get("memory") or "")
    for f in b.get("files") or []:
        p = folder / f["path"]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f["content"], encoding="utf-8", newline="")
    try:
        box.start()
        if b.get("setup"):
            text, code = box.exec(b["setup"], 300)
            assert code == 0, f"setup: {text[-400:]}"
        if good:
            s = SOLUTIONS.get(t["id"])
            if t["id"] in HE:
                s = {"solution.py": HE[t["id"]]["prompt"] + HE[t["id"]]["solution"]}
            if isinstance(s, str):
                text, code = box.exec(s, 300)
                assert code == 0, f"solution: {text[-400:]}"
            for name, content in (s or {}).items() if isinstance(s, dict) else ():
                (folder / name).write_text(content, encoding="utf-8", newline="")
        box.renew()   # marks get a new box, as in a run
        checks = testruns.run_checks(t["checks"], {"answer": right_words(t) if good else "Done."}, box, folder)
    finally:
        box.close()
    return all(c["ok"] for c in checks), testruns.score_of(checks), checks


def main() -> int:
    args = sys.argv[1:]
    keep = Path(args.pop(args.index("--keep") + 1)) if "--keep" in args else Path(tempfile.mkdtemp(prefix="bench-"))
    ids = {a for a in args if not a.startswith("-")}
    todo = [t for t in labpack.tests() if t["tools"] and (not ids or t["id"] in ids)]
    bad = 0

    def job(t):
        t0, out = time.time(), []
        for good in (True, False):
            folder = keep / t["id"] / ("good" if good else "empty")
            folder.mkdir(parents=True, exist_ok=True)
            try:
                ok, score, checks = once(t, folder, good)
                why = "" if ok == good else "; ".join(re.sub(r"\s+", " ", c["detail"])[:600] for c in checks if c["ok"] != good)
            except Exception as e:  # noqa: BLE001
                ok, score, why = None, None, f"{type(e).__name__}: {e}"
            out.append((ok, score, why))
        return t, out, time.time() - t0
    with ThreadPoolExecutor(2) as ex:   # boxes at once: this PC is also used for other things
        for t, ((g, gs, gw), (e, es, ew)), secs in ex.map(job, todo):
            fine = g is True and e is False
            bad += not fine
            print(f"{'ok  ' if fine else 'BAD '} {t['id']:<28} right answer {gs}, untouched {es}, {secs:.0f} s" + (f"\n       right: {gw}" if gw else "") + (f"\n       untouched: {ew}" if ew else ""), flush=True)
    print(f"{len(todo) - bad} of {len(todo)} fine; files in {keep}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
