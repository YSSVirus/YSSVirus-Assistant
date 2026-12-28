"""What the assistant has learned about languages: how a word must be said, and rules for a language. For any language.

There is no list of languages and nothing to install per language: the model translates, and this remembers what was
settled ("in Mexico we say carro", "always usted with customers"). The person's words grow by correcting a translation, by
adding them, or by importing a list. Before a translation only the words that occur in that text are looked up, by an index,
so the list may hold hundreds of thousands of words in any number of languages and still costs the model next to nothing.

data/words.db (SQLite), every row belongs to one person. Standard library only."""

from __future__ import annotations

import csv
import io
import re
import sqlite3
import threading
import time
import unicodedata
from contextlib import closing
from pathlib import Path

MAX_TERM, MAX_NOTE, MAX_LANG, MAX_RULE = 200, 200, 60, 400
MAX_ADD, MAX_IMPORT, MAX_OWN, MAX_RULES = 500, 200_000, 1_000_000, 40
MAX_TEXT = 60_000     # as much of a message is looked through
MAX_GRAM, MAX_CHARS = 6, 12
GIVE = 60             # words that go with one question, the longest first

_lock = threading.RLock()


class WordsError(Exception):
    """Something the person should hear about."""


def _db(data_dir) -> sqlite3.Connection:
    p = Path(data_dir) / "words.db"
    p.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(p, timeout=15)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS words(id INTEGER PRIMARY KEY, who TEXT NOT NULL, src TEXT NOT NULL, dst TEXT NOT NULL, a TEXT NOT NULL, b TEXT NOT NULL,
            na TEXT NOT NULL, nb TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', at REAL NOT NULL, UNIQUE(who, src, dst, na));
        CREATE INDEX IF NOT EXISTS words_a ON words(who, na);
        CREATE INDEX IF NOT EXISTS words_b ON words(who, nb);
        CREATE TABLE IF NOT EXISTS rules(id INTEGER PRIMARY KEY, who TEXT NOT NULL, lang TEXT NOT NULL, text TEXT NOT NULL, at REAL NOT NULL, UNIQUE(who, lang, text));""")
    return db


# ---------------------------------------------------------------------- text -> what is looked up

def _joined(c: str) -> bool:
    """Scripts written without spaces between words: any part of a run may be a word."""
    n = ord(c)
    return (0x0E00 <= n <= 0x0EFF or 0x0F00 <= n <= 0x109F or 0x1780 <= n <= 0x17FF or 0x1950 <= n <= 0x19DF or 0x1A20 <= n <= 0x1AAF or 0x1B00 <= n <= 0x1B7F
            or 0x3040 <= n <= 0x30FF or 0x3400 <= n <= 0x9FFF or 0xA980 <= n <= 0xA9DF or 0xF900 <= n <= 0xFAFF or 0x20000 <= n <= 0x3FFFF)


def tokens(text: str) -> list[str]:
    """Words, the same for every script: letters with their marks, and digits."""
    out, now = [], []
    for c in unicodedata.normalize("NFKC", text).casefold():
        if unicodedata.category(c)[0] in "LNM":
            now.append(c)
        elif now and c not in "'\u2019\u02bc":     # l'eau and it's stay one word
            out.append("".join(now))
            now = []
    if now:
        out.append("".join(now))
    return out


def norm(term: str) -> str:
    return " ".join(tokens(term))


def grams(text: str) -> set[str]:
    toks, out = tokens(text[:MAX_TEXT]), set()
    for i, t in enumerate(toks):
        for n in range(1, MAX_GRAM + 1):
            if i + n > len(toks):
                break
            out.add(" ".join(toks[i:i + n]))
        if any(map(_joined, t)):
            t = t[:4000]
            out.update(t[a:a + n] for a in range(len(t)) for n in range(1, min(MAX_CHARS, len(t) - a) + 1))
        else:   # houses, Häuser's, coches: the ending may differ from the word that was learned
            out.update(t[:-k] for k in (1, 2) if len(t) - k >= 2 + k)
    return out


# ---------------------------------------------------------------------- languages

def lang(name) -> str:
    s = re.sub(r"\s+", " ", str(name or "")).strip(" .,:;")[:MAX_LANG]
    return s[:1].upper() + s[1:]


def _base(name: str) -> str:
    """Spanish (Mexico) -> spanish"""
    return re.split(r"\s*[(\[,/-]", name.casefold(), maxsplit=1)[0].strip()


def _fits(name: str, wanted: list[str]) -> bool:
    """Is a word kept for this language of use for one of these? What is kept for Mexico isn't for Spain, but for both without a place."""
    n = name.casefold()
    return any(n == w.casefold() or (_base(n) == _base(w) and (n == _base(n) or w.casefold() == _base(w))) for w in wanted)


# ---------------------------------------------------------------------- learning

def _clean(src, dst, items) -> list[tuple]:
    src, dst = lang(src), lang(dst)
    if not src or not dst:
        raise WordsError("say from which language and into which one")
    out = []
    for it in items:
        a, b, note = (re.sub(r"\s+", " ", str(it.get(k) or "")).strip() for k in ("term", "said", "note"))
        if a and b and len(a) <= MAX_TERM and len(b) <= MAX_TERM and norm(a) and norm(b):
            out.append((src, dst, a, b, norm(a), norm(b), note[:MAX_NOTE]))
    return out


def _put(db, who: str, rows: list[tuple]) -> None:
    have = db.execute("SELECT count(*) FROM words WHERE who=?", (who,)).fetchone()[0]
    if have + len(rows) > MAX_OWN:
        raise WordsError(f"that would be more than {MAX_OWN:,} words")
    now = time.time()
    db.executemany("INSERT INTO words(who,src,dst,a,b,na,nb,note,at) VALUES(?,?,?,?,?,?,?,?,?) "
                   "ON CONFLICT(who,src,dst,na) DO UPDATE SET a=excluded.a,b=excluded.b,nb=excluded.nb,note=excluded.note,at=excluded.at", [(who, *r, now) for r in rows])


def add(data_dir, who: str, src, dst, items, rules=()) -> dict:
    items = [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []
    rules = [re.sub(r"\s+", " ", str(r)).strip()[:MAX_RULE] for r in rules if str(r).strip()] if isinstance(rules, (list, tuple)) else []
    if len(items) > MAX_ADD:
        raise WordsError(f"at most {MAX_ADD} words at once; import a list for more")
    rows = _clean(src, dst, items) if items else []
    if not rows and not rules:
        raise WordsError("there is nothing in it to remember")
    if rules and not lang(dst):
        raise WordsError("say for which language the rule is")
    with _lock, closing(_db(data_dir)) as db, db:
        _put(db, who, rows)
        for r in rules:
            if db.execute("SELECT count(*) FROM rules WHERE who=? AND lang=?", (who, lang(dst))).fetchone()[0] >= MAX_RULES:
                raise WordsError(f"a language can have {MAX_RULES} rules; remove one first")
            db.execute("INSERT OR IGNORE INTO rules(who,lang,text,at) VALUES(?,?,?,?)", (who, lang(dst), r, time.time()))
    return {"words": len(rows), "rules": len(rules)}


def known(data_dir, who: str, src, dst, items, rules=()) -> bool:
    """Is all of this remembered already, just like this?"""
    if not (Path(data_dir) / "words.db").exists():
        return False
    try:
        rows = _clean(src, dst, [i for i in items or [] if isinstance(i, dict)][:MAX_ADD])
    except WordsError:
        return False
    with closing(_db(data_dir)) as db:
        return bool(rows or rules) and all(db.execute("SELECT 1 FROM words WHERE who=? AND src=? AND dst=? AND na=? AND nb=?", (who, r[0], r[1], r[4], r[5])).fetchone() for r in rows) \
            and all(db.execute("SELECT 1 FROM rules WHERE who=? AND lang=? AND text=?", (who, lang(dst), re.sub(r"\s+", " ", str(r)).strip()[:MAX_RULE])).fetchone() for r in rules or [])


def bring(data_dir, who: str, text: str, src="", dst="") -> int:
    """A list of words: "term,translation[,note]" with the languages given, or lines "from,to,term,translation[,note]" as export() writes them."""
    if not isinstance(text, str):
        raise WordsError("that isn't a list of words")
    lines = text.lstrip("\ufeff").splitlines()
    first = next((ln for ln in lines if ln.strip()), "")
    sep = "\t" if "\t" in first else ";" if first.count(";") > first.count(",") else ","
    try:
        rows = [r for r in csv.reader(lines, delimiter=sep) if any(c.strip() for c in r)]
    except csv.Error as e:
        raise WordsError(f"that list can't be read: {e}") from None
    if len(rows) > MAX_IMPORT:
        raise WordsError(f"at most {MAX_IMPORT:,} words at once")
    head = [c.strip().casefold() for c in rows[0]] if rows else []
    pairs = head[:4] == ["from", "to", "term", "translation"]
    if pairs or head[:2] == ["term", "translation"]:
        rows = rows[1:]
    if not pairs and not (lang(src) and lang(dst)):
        raise WordsError("say from which language and into which one")
    out = []
    for r in rows:
        r = [*r, "", "", "", "", ""]
        s, d, a, b, n = r[:5] if pairs else (src, dst, r[0], r[1], r[2])
        if lang(s) and lang(d):
            out += _clean(s, d, [{"term": a, "said": b, "note": n}])
    if not out:
        raise WordsError("no words found in it. Each line needs the word and its translation, like: car,carro")
    with _lock, closing(_db(data_dir)) as db, db:
        _put(db, who, out)
    return len(out)


def export(data_dir, who: str) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(["from", "to", "term", "translation", "note"])
    with closing(_db(data_dir)) as db:
        w.writerows(db.execute("SELECT src,dst,a,b,note FROM words WHERE who=? ORDER BY src,dst,na", (who,)))
    return out.getvalue()


def remove(data_dir, who: str, *, word=None, rule=None, pair=None) -> None:
    with _lock, closing(_db(data_dir)) as db, db:
        if word is not None:
            db.execute("DELETE FROM words WHERE who=? AND id=?", (who, int(word)))
        elif rule is not None:
            db.execute("DELETE FROM rules WHERE who=? AND id=?", (who, int(rule)))
        elif pair:
            db.execute("DELETE FROM words WHERE who=? AND src=? AND dst=?", (who, lang(pair[0]), lang(pair[1])))


def listing(data_dir, who: str, q: str = "", limit: int = 100) -> dict:
    if not (Path(data_dir) / "words.db").exists():
        return {"pairs": [], "words": [], "rules": [], "found": 0}
    with closing(_db(data_dir)) as db:
        pairs = [{"from": a, "to": b, "count": n} for a, b, n in db.execute("SELECT src,dst,count(*) FROM words WHERE who=? GROUP BY src,dst ORDER BY 3 DESC", (who,))]
        where, args = "who=?", [who]
        if (k := norm(q)):
            like = "%" + k.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            where += " AND (na LIKE ? ESCAPE '\\' OR nb LIKE ? ESCAPE '\\' OR src LIKE ? ESCAPE '\\' OR dst LIKE ? ESCAPE '\\')"
            args += [like] * 4
        words = [dict(zip(("id", "from", "to", "term", "said", "note"), r)) for r in
                 db.execute(f"SELECT id,src,dst,a,b,note FROM words WHERE {where} ORDER BY at DESC, id DESC LIMIT ?", (*args, limit))]
        found = db.execute(f"SELECT count(*) FROM words WHERE {where}", args).fetchone()[0]
        rules = [{"id": i, "lang": n, "text": t} for i, n, t in db.execute("SELECT id,lang,text FROM rules WHERE who=? ORDER BY lang,at", (who,))]
    return {"pairs": pairs, "words": words, "rules": rules, "found": found}


# ---------------------------------------------------------------------- what goes with a question

def for_text(data_dir, who: str, text: str, langs: list[str] | None = None) -> str:
    """The kept words that occur in this text and the rules for these languages, as lines for the model. "" when there are none."""
    if not (Path(data_dir) / "words.db").exists():
        return ""
    langs = [lang(x) for x in langs or [] if lang(x)][:12]
    keys = list(grams(text))
    seen, hits = set(), []
    with closing(_db(data_dir)) as db:
        for i in range(0, len(keys), 400):
            part = keys[i:i + 400]
            marks = ",".join("?" * len(part))
            for back, sql in ((False, "SELECT id,src,dst,a,b,note,na,at FROM words WHERE who=? AND na IN"), (True, "SELECT id,dst,src,b,a,note,nb,at FROM words WHERE who=? AND nb IN")):
                for r in db.execute(f"{sql} ({marks})", (who, *part)):
                    if langs and not (_fits(r[1], langs) or _fits(r[2], langs)):
                        continue
                    key = (r[1], r[2], r[6])
                    if key not in seen:
                        seen.add(key)
                        hits.append((len(r[6]), r[7], r))
        rules = [(n, t) for n, t in db.execute("SELECT lang,text FROM rules WHERE who=? ORDER BY at", (who,)) if _fits(n, langs)] if langs else []
    hits.sort(key=lambda h: (-h[0], -h[1]))
    out: dict[tuple, list[str]] = {}
    for _, _, r in hits[:GIVE]:
        out.setdefault((r[1], r[2]), []).append(f"{r[3]} = {r[4]}" + (f" ({r[5]})" if r[5] else ""))
    lines = [f"{a} > {b}: " + "; ".join(v) for (a, b), v in out.items()] + [f"Rule for {n}: {t}" for n, t in rules]
    return "\n".join(lines).replace("[", "(").replace("]", ")")
