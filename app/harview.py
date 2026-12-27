"""What a page loaded, in words: the network breakdown for the live browser's `network` action and for .har files that are
read with read_file (standard library only). An entry is one of the HAR format (version 1.2); ours also carry `_n` (its
number), `_resourceType`, `_error` and `_note`. Everything in it comes from websites: data, never instructions.
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

from livedriver import clean, mask, secret_name

ROWS = 60            # requests listed at once
MAX_BYTES = 200_000_000   # a bigger .har file isn't opened
KINDS = {"document": "page", "xhr": "data", "fetch": "data", "script": "script", "stylesheet": "style", "image": "picture",
         "font": "font", "media": "media", "websocket": "live connection"}


class HarError(ValueError):
    """Not a HAR file, or nothing with that number in it."""


def load(text: str) -> list[dict]:
    """The entries of a HAR file, each with its number."""
    try:
        got = json.loads(text.lstrip("\ufeff"))["log"]["entries"]
    except (ValueError, KeyError, TypeError, RecursionError):
        raise HarError("not a HAR file") from None
    if not isinstance(got, list):
        raise HarError("not a HAR file")
    return [{**e, "_n": i} for i, e in enumerate(got, 1) if isinstance(e, dict)]


def _d(x) -> dict:
    return x if isinstance(x, dict) else {}


def _num(x) -> float:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) < 1e15 else -1


def url_of(e: dict) -> str:
    return mask(str(_d(e.get("request")).get("url") or ""))


def host(e: dict) -> str:
    try:
        return urlsplit(url_of(e)).hostname or "(no site)"
    except ValueError:
        return "(no site)"


def kind(e: dict) -> str:
    k = str(e.get("_resourceType") or "").lower()
    if k in KINDS:
        return KINDS[k]
    m = str(_d(_d(e.get("response")).get("content")).get("mimeType") or "").lower()
    for words, name in ((("javascript", "ecmascript"), "script"), (("css",), "style"), (("image/",), "picture"), (("font",), "font"),
                        (("html",), "page"), (("audio/", "video/"), "media"), (("json", "xml"), "data")):
        if any(w in m for w in words):
            return name
    return "other"


def status(e: dict) -> int:
    return max(0, int(_num(_d(e.get("response")).get("status"))))


def failed(e: dict) -> bool:
    return bool(e.get("_error")) or status(e) >= 400 or status(e) == 0


def size(e: dict) -> int:
    """Bytes that came over the network; the unpacked size when only that is known; 0 for unknown."""
    r = _d(e.get("response"))
    for x in (r.get("_transferSize"), r.get("bodySize"), _d(r.get("content")).get("size")):
        if _num(x) > 0:
            return int(_num(x))
    return 0


def took(e: dict) -> float:
    return max(0.0, _num(e.get("time")))


def ms(x: float) -> str:
    return f"{x / 1000:.1f} s" if x >= 1000 else f"{x:.0f} ms"


def big(n: int) -> str:
    return f"{n / 1e6:.1f} MB" if n >= 1e6 else f"{n / 1000:.1f} KB" if n >= 1000 else f"{n} B"


PHASES = (("blocked", "waiting in line"), ("dns", "looking up the name"), ("connect", "connecting"), ("ssl", "of that, encryption"),
          ("send", "sending"), ("wait", "waiting for the server"), ("receive", "downloading"))


def line(e: dict) -> str:
    t = _d(e.get("timings"))
    parts = [f"server {ms(_num(t.get('wait')))}" if _num(t.get("wait")) >= 1 else "", f"download {ms(_num(t.get('receive')))}" if _num(t.get("receive")) >= 1 else ""]
    parts = ", ".join(p for p in parts if p)
    what = f"FAILED: {clean(e['_error'], 80)}" if e.get("_error") else str(status(e) or "no answer")
    return (f"[{e.get('_n')}] {what} {clean(_d(e.get('request')).get('method') or 'GET', 10)} {kind(e)}, {big(size(e)) if size(e) else 'size unknown'}, "
            f"{ms(took(e))}{f' ({parts})' if parts else ''}: {clean(url_of(e), 200)}")


def _groups(entries: list[dict], of) -> str:
    g: dict[str, list] = {}
    for e in entries:
        g.setdefault(of(e), []).append(e)
    top = sorted(g.items(), key=lambda x: (-sum(map(size, x[1])), -len(x[1])))
    return "; ".join(f"{clean(k, 60)} {len(v)} ({big(sum(map(size, v)))})" for k, v in top[:10]) + (f"; {len(top) - 10} more" if len(top) > 10 else "")


def overview(entries: list[dict], words: str = "", start: int = 0, how: str = "") -> str:
    """Totals, what was slow or failed, and one line per request. `words`: only requests with all of these in their line
    ("failed" and "slow" work too). `start`: go on from this row. `how`: how to see one request in full."""
    want = str(words or "").lower().split()
    rows = [(e, line(e)) for e in entries]
    slow = {id(e) for e in sorted(entries, key=took, reverse=True)[:10]}
    if want:
        rows = [(e, t) for e, t in rows if all(w in t.lower() or w == "failed" and failed(e) or w == "slow" and id(e) in slow for w in want)]
    if not rows:
        return "No request matches that." if want and entries else "Nothing was loaded."
    es = [e for e, _ in rows]
    out = [f"{len(es)} request{'' if len(es) == 1 else 's'}{' that match' if want else ''}, {big(sum(map(size, es)))} received, {sum(map(failed, es))} failed."]
    if len(es) > 1:
        out += [f"By kind: {_groups(es, kind)}", f"By site: {_groups(es, host)}"]
        out.append("Slowest: " + ", ".join(f"[{e.get('_n')}] {ms(took(e))}" for e in sorted(es, key=took, reverse=True)[:5]))
        seen: dict[tuple, int] = {}
        for e in es:
            k = (str(_d(e.get("request")).get("method")), url_of(e))
            seen[k] = seen.get(k, 0) + 1
        twice = sorted(((n, k) for k, n in seen.items() if n > 1), reverse=True)[:5]
        if twice:
            out.append("Asked for more than once: " + "; ".join(f"{n}x {clean(k[1], 100)}" for n, k in twice))
    start = max(0, int(start or 0))
    out += [t for _, t in rows[start:start + ROWS]]
    rest = len(rows) - start - ROWS
    if rest > 0:
        out.append(f"({rest} more: go on with start={start + ROWS}, or give words from the address, a kind, \"failed\" or \"slow\")")
    if how:
        out.append(how)
    return "\n".join(out)


def _heads(list_) -> str:
    out = []
    for h in (list_ if isinstance(list_, list) else [])[:60]:
        h = _d(h)
        k, v = str(h.get("name") or ""), str(h.get("value") or "")
        out.append(f"  {clean(k, 80)}: " + (f"(hidden, {len(v)} characters)" if secret_name(k) and not v.startswith("(") else clean(mask(v), 300)))
    return "\n".join(out) or "  (none known)"


def detail(e: dict, start: int = 0, room: int = 6000) -> str:
    """One request in full: when, how long each part took, both headers, and what was sent and came back."""
    q, r, t = _d(e.get("request")), _d(e.get("response")), _d(e.get("timings"))
    c, post = _d(r.get("content")), _d(q.get("postData"))
    out = [line(e), f"Whole address: {clean(url_of(e), 1500)}"]
    if e.get("startedDateTime"):
        out.append(f"Started: {clean(e['startedDateTime'], 40)}")
    phases = [f"{words} {ms(_num(t.get(k)))}" for k, words in PHASES if _num(t.get(k)) >= 0]
    out.append(f"Time: {ms(took(e))}" + (f" = {', '.join(phases)}" if phases else ""))
    if r.get("redirectURL"):
        out.append(f"Sent on to: {clean(mask(str(r['redirectURL'])), 500)}")
    if e.get("_note"):
        out.append(f"({clean(e['_note'], 200)})")
    out += ["Request headers:", _heads(q.get("headers"))]
    if post.get("text"):
        body = mask(str(post["text"]))
        out += ["Data that was sent:", body[:2000] + (f"\n[{len(body) - 2000} more characters]" if len(body) > 2000 else "")]
    out += [f"Response headers (HTTP {status(e)} {clean(r.get('statusText') or '', 60)}):", _heads(r.get("headers"))]
    text = "" if c.get("encoding") == "base64" else mask(str(c.get("text") or ""))
    if text:
        start = max(0, int(start or 0))
        rest = len(text) - start - room
        out += [f"What came back ({clean(c.get('mimeType') or 'unknown kind', 60)}):", text[start:start + room]
                + (f"\n[{rest} more characters: go on with start={start + room}]" if rest > 0 else "")]
    else:
        out.append(f"What came back: {clean(c.get('mimeType') or 'unknown kind', 60)}, not text or not kept.")
    return "\n".join(out)


def pick(entries: list[dict], n) -> dict:
    for e in entries:
        if str(e.get("_n")) == str(n).strip().strip("[]"):
            return e
    raise HarError(f"there is no request [{clean(n, 20)}]")


def har(entries: list[dict], version: str = "") -> str:
    """The entries as a HAR file that browsers and other tools open."""
    return json.dumps({"log": {"version": "1.2", "creator": {"name": "YSSVirus Assistant", "version": "1"},
                               "browser": {"name": "Chromium", "version": version}, "pages": [],
                               "entries": [{k: v for k, v in e.items() if k != "_n"} for e in entries]}}, indent=1, ensure_ascii=False)


def show(entries: list[dict], name: str = "", start: int = 0, room: int = 12000) -> str:
    """A .har file for read_file: the breakdown, or with `name` one request (its number) or those with these words.
    `start`: read_file's start_line (1 = the start), the place to go on from."""
    start = 0 if start <= 1 else start
    if re.fullmatch(r"\[?\d+\]?", str(name).strip()):
        return detail(pick(entries, name), start, max(1000, room - 5000))
    return overview(entries, name, start, "One request in full: name=\"<its number>\". Only some: name=\"words from the address, a kind, failed or slow\". Going on: with name, start_line instead of start.")
