"""Long-term memory: a search index of past chats, shared files and the activity log. Standard library only.

The model only holds so much (64k tokens on this PC), so older chats fall out of its view. This keeps a keyword
index on disk (SQLite's built-in full-text search, ranked by relevance) and hands the model a few relevant lines,
never whole chats, so nothing gets slower.

- One database per person: data/memory/<name>.sqlite. Nobody sees anyone else's memory.
- What's in it: each question and answer of a saved chat, text files in the folders the person shared, and their
  own activity log (one entry per day). The original chats, files and logs are never changed by this module.
- Forgetting removes items and remembers that they were forgotten (a "tombstone"), so they are never indexed
  again, not even by a rebuild. "Forget everything" also sets a cut-off: nothing from before it comes back.
  Both can be undone with unforget(), which only lets things be indexed again.
- Search text from people or the model is turned into quoted words: no query syntax ever reaches SQLite.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

KINDS = ("chat", "file", "activity")
CHUNK = 1500                 # characters per item
HALF = 700                   # each side of a question + answer
TEXT_EXT = {".txt", ".md", ".markdown", ".rst", ".log", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml", ".toml",
            ".ini", ".cfg", ".conf", ".xml", ".html", ".htm", ".css", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".py",
            ".pyw", ".ps1", ".psm1", ".bat", ".cmd", ".sh", ".c", ".h", ".cpp", ".hpp", ".cs", ".java", ".kt", ".go",
            ".rs", ".rb", ".php", ".lua", ".sql", ".r", ".swift", ".vb", ".srt", ".tex", ".nfo"}
MAX_FILES = 5000             # per person, per scan
STOP = set("""a an and are as at be been but by can could did do does for from had has have he her his how i if in
into is it its just me my no not of on or our she so than that the their them then there these they this to too
us was we were what when where which who why will with would you your yes ok okay please thanks thank hi hello
want need like make get got let show tell give use also some any all more most very really about over out up""".split())

SCHEMA = """
CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY, kind TEXT NOT NULL, source TEXT NOT NULL, ref TEXT NOT NULL,
  title TEXT, created REAL, chars INTEGER, sig TEXT, UNIQUE(kind, source, ref));
CREATE INDEX IF NOT EXISTS items_src ON items(kind, source);
CREATE INDEX IF NOT EXISTS items_created ON items(created);
CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(title, body, tokenize='porter unicode61');
CREATE TABLE IF NOT EXISTS forgotten(kind TEXT NOT NULL, source TEXT NOT NULL, ref TEXT NOT NULL, at REAL,
  PRIMARY KEY(kind, source, ref));
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, size INTEGER, mtime REAL);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


def safe_name(user: str) -> str:
    return re.sub(r"[^a-z0-9._-]", "_", (user or "owner").strip().lower())[:64] or "owner"


def secs(t) -> float:
    """Chats store milliseconds; files and logs seconds."""
    try:
        t = float(t or 0)
    except (TypeError, ValueError):
        return 0.0
    return t / 1000 if t > 1e11 else t


def words(text: str, drop_stop: bool = False) -> list[str]:
    out = []
    for w in re.findall(r"\w+", (text or "").lower()):
        if len(w) < 2 or w.isdigit() and len(w) < 3 or drop_stop and (w in STOP or len(w) < 3):
            continue
        if w not in out:
            out.append(w)
    return out


def fts_query(text: str, any_word: bool = False, drop_stop: bool = False, limit: int = 12) -> str:
    """Quoted words joined by AND (default) or OR. Quoting makes every word a plain term: no operators."""
    ws = words(text, drop_stop)[:limit]
    return (" OR " if any_word else " AND ").join(f'"{w}"' for w in ws)


def plain(s) -> str:
    """A search snippet without its highlight marks, on one line."""
    return " ".join(str(s or "").replace("\x02", "").replace("\x03", "").split())


def _sig(*parts: str) -> str:
    return hashlib.sha1("\x1f".join(parts).encode("utf-8", "replace")).hexdigest()[:16]


def _text_of(m: dict) -> str:
    c = m.get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return " ".join(p.get("text", "") for p in c if isinstance(p, dict))
    return ""


def _cut(s: str, n: int) -> str:
    s = re.sub(r"\s+\n", "\n", (s or "").strip())
    return s if len(s) <= n else s[:n].rstrip() + "…"


def chat_items(chat: dict) -> list[dict]:
    """One item per question and its answer (thinking and tool output left out)."""
    msgs = [m for m in chat.get("messages") or [] if isinstance(m, dict)]
    title = (chat.get("title") or "New chat").strip()[:120]
    out = []
    for i, m in enumerate(msgs):
        if m.get("role") != "user":
            continue
        q = _text_of(m)
        names = ", ".join(a.get("name", "") for a in m.get("attachments") or [] if isinstance(a, dict))
        if names:
            q = f"{q}\n[files: {names}]".strip()
        a = ""
        for n in msgs[i + 1:]:
            if n.get("role") == "user":
                break
            if n.get("role") == "assistant" and _text_of(n):
                a = _text_of(n)
                break
        if not (q or a):
            continue
        body = f"You: {_cut(q, HALF)}" + (f"\nAI: {_cut(a, HALF)}" if a else "")
        out.append({"ref": str(m.get("id") or i), "title": title, "body": body,
                    "created": secs(m.get("created") or chat.get("created") or chat.get("updated"))})
    return out


def file_chunks(text: str) -> list[str]:
    out, cur = [], ""
    for line in text.splitlines(keepends=True):
        while len(line) > CHUNK:  # a huge single line (minified files)
            if cur:
                out.append(cur)
                cur = ""
            out.append(line[:CHUNK])
            line = line[CHUNK:]
        if len(cur) + len(line) > CHUNK and cur:
            out.append(cur)
            cur = ""
        cur += line
    if cur.strip():
        out.append(cur)
    return [c for c in out if c.strip()]


def activity_line(e: dict) -> str:
    when = time.strftime("%H:%M", time.localtime(e.get("t", 0)))
    args = e.get("args") if isinstance(e.get("args"), dict) else {}
    what = args.get("command") or args.get("path") or args.get("query") or args.get("url") or args.get("target") or ""
    details = e.get("details") if isinstance(e.get("details"), dict) else {}
    extra = what or " ".join(f"{k}={v}" for k, v in details.items() if v not in (None, "", [], {}))
    return f"{when} {e.get('kind')}: {e.get('tool') or e.get('action')} {str(extra)[:200]}".rstrip() \
        + ("" if e.get("ok", True) else " (failed)")


def trash_chats(base: Path, dest: Path, ids) -> list[Path]:
    """Move saved chats (base/<id>.json) into dest instead of deleting them: copy one back to restore it."""
    moved = []
    for cid in ids or []:
        if not re.fullmatch(r"[a-z0-9-]{8,40}", str(cid)):
            continue
        p = Path(base) / f"{cid}.json"
        if not p.exists():
            continue
        dest.mkdir(parents=True, exist_ok=True)
        target = dest / p.name
        if target.exists():
            target = dest / f"{p.stem}-{int(time.time())}.json"
        os.replace(p, target)
        moved.append(p)
    return moved


class Memory:
    def __init__(self, root: Path, settings: dict | None = None):
        self.root = Path(root)
        self.settings = {"recall_snippets": 2, "recall_chars": 160, "max_file_mb": 2,
                         "sources": list(KINDS), **(settings or {})}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    # ---------------------------------------------------------------- storage

    def path(self, user: str) -> Path:
        return self.root / f"{safe_name(user)}.sqlite"

    def _lock(self, user: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(safe_name(user), threading.Lock())

    @contextmanager
    def db(self, user: str):
        self.root.mkdir(parents=True, exist_ok=True)
        with self._lock(user):
            con = sqlite3.connect(self.path(user), timeout=30)
            try:
                con.execute("PRAGMA journal_mode=WAL")
                con.execute("PRAGMA synchronous=NORMAL")
                con.executescript(SCHEMA)
                yield con
                con.commit()
            finally:
                con.close()

    def people(self) -> list[str]:
        return sorted(p.stem for p in self.root.glob("*.sqlite")) if self.root.exists() else []

    # ---------------------------------------------------------------- meta (per-person choices)

    DEFAULTS = {"on": True, "recall": True, "delete_chats": False, "sources": None, "cutoff": 0.0,
                "activity_until": 0.0, "indexed_at": 0.0}

    def get(self, user: str, key: str):
        with self.db(user) as con:
            return self._get(con, key)

    def _get(self, con, key):
        r = con.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
        return json.loads(r[0]) if r else self.DEFAULTS.get(key)

    def put(self, user: str, **kv) -> None:
        with self.db(user) as con:
            for k, v in kv.items():
                con.execute("INSERT OR REPLACE INTO meta(k, v) VALUES(?, ?)", (k, json.dumps(v)))

    def prefs(self, user: str) -> dict:
        with self.db(user) as con:
            p = {k: self._get(con, k) for k in ("on", "recall", "delete_chats", "sources")}
        p["sources"] = [s for s in (p["sources"] or self.settings["sources"]) if s in KINDS]
        return p

    def wants(self, user: str, kind: str) -> bool:
        p = self.prefs(user)
        return bool(p["on"]) and kind in p["sources"] and kind in self.settings["sources"]

    # ---------------------------------------------------------------- writing

    def _is_forgotten(self, con, kind: str, source: str, ref: str, created: float) -> bool:
        if created and created < (self._get(con, "cutoff") or 0):
            return True
        return con.execute("SELECT 1 FROM forgotten WHERE kind=? AND source=? AND ref IN (?, '')",
                           (kind, source, ref)).fetchone() is not None

    def _replace_source(self, con, kind: str, source: str, items: list[dict]) -> int:
        """Make the items of one source (a chat, a file, a day) exactly `items`, skipping forgotten ones."""
        have = {r[1]: (r[0], r[2]) for r in con.execute(
            "SELECT id, ref, sig FROM items WHERE kind=? AND source=?", (kind, source))}
        keep, added = set(), 0
        for it in items:
            ref = it["ref"]
            if self._is_forgotten(con, kind, source, ref, it.get("created") or 0):
                continue
            sig = _sig(it["title"], it["body"])
            keep.add(ref)
            if ref in have and have[ref][1] == sig:
                continue
            if ref in have:
                self._delete_ids(con, [have[ref][0]])
            cur = con.execute("INSERT INTO items(kind, source, ref, title, created, chars, sig) VALUES(?,?,?,?,?,?,?)",
                              (kind, source, ref, it["title"], it.get("created") or time.time(), len(it["body"]), sig))
            con.execute("INSERT INTO items_fts(rowid, title, body) VALUES(?,?,?)", (cur.lastrowid, it["title"], it["body"]))
            added += 1
        gone = [v[0] for r, v in have.items() if r not in keep]
        self._delete_ids(con, gone)
        return added

    @staticmethod
    def _delete_ids(con, ids: list[int]) -> None:
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            marks = ",".join("?" * len(part))
            con.execute(f"DELETE FROM items WHERE id IN ({marks})", part)
            con.execute(f"DELETE FROM items_fts WHERE rowid IN ({marks})", part)

    def index_chat(self, user: str, chat: dict) -> int:
        if not self.wants(user, "chat") or not chat.get("id"):
            return 0
        with self.db(user) as con:
            n = self._replace_source(con, "chat", str(chat["id"]), chat_items(chat))
            con.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('indexed_at', ?)", (json.dumps(time.time()),))
            return n

    def drop_source(self, user: str, kind: str, source: str) -> None:
        """The source itself is gone (a deleted chat, an unshared file): remove it, no tombstone needed."""
        with self.db(user) as con:
            ids = [r[0] for r in con.execute("SELECT id FROM items WHERE kind=? AND source=?", (kind, source))]
            self._delete_ids(con, ids)
            if kind == "file":
                con.execute("DELETE FROM files WHERE path=?", (source,))

    def scan_files(self, user: str, folders: list[str], allowed=lambda p: True) -> dict:
        """Index text files under the person's shared folders; only changed files are read again."""
        if not self.wants(user, "file"):
            return {"indexed": 0, "removed": 0, "files": 0}
        max_bytes = int(float(self.settings["max_file_mb"]) * 2**20)
        seen: dict[str, tuple[int, float]] = {}
        for top in folders:
            for d, dirs, names in os.walk(top):
                dirs[:] = [x for x in dirs if not x.startswith(".") and x.lower() not in
                           ("node_modules", "__pycache__", "$recycle.bin", "venv", ".venv")]
                for n in names:
                    p = Path(d) / n
                    if p.suffix.lower() not in TEXT_EXT or len(seen) >= MAX_FILES:
                        continue
                    try:
                        st = p.stat()
                    except OSError:
                        continue
                    if st.st_size > max_bytes or not allowed(p):
                        continue
                    seen[str(p)] = (st.st_size, st.st_mtime)
        indexed = removed = 0
        with self.db(user) as con:
            known = {r[0]: (r[1], r[2]) for r in con.execute("SELECT path, size, mtime FROM files")}
        for path, (size, mtime) in seen.items():
            if known.get(path) == (size, mtime):
                continue
            try:
                raw = Path(path).read_bytes()
            except OSError:
                continue
            if b"\x00" in raw[:8192]:
                text = ""
            else:
                text = raw.decode("utf-8", errors="replace")
            items = [{"ref": str(i), "title": Path(path).name, "body": c, "created": mtime}
                     for i, c in enumerate(file_chunks(text))]
            with self.db(user) as con:
                indexed += bool(self._replace_source(con, "file", path, items))
                con.execute("INSERT OR REPLACE INTO files(path, size, mtime) VALUES(?,?,?)", (path, size, mtime))
        for path in set(known) - set(seen):
            self.drop_source(user, "file", path)
            removed += 1
        return {"indexed": indexed, "removed": removed, "files": len(seen)}

    def index_activity(self, user: str, entries: list[dict]) -> int:
        """Entries newest first or in any order (logs.ActivityLog.read). One item per day."""
        if not self.wants(user, "activity"):
            return 0
        with self.db(user) as con:
            until = float(self._get(con, "activity_until") or 0)
        days: dict[str, list[dict]] = {}
        newest = until
        for e in entries:
            t = float(e.get("t") or 0)
            if t <= until - 86400:  # re-read the last day, it may have grown
                continue
            days.setdefault(time.strftime("%Y-%m-%d", time.localtime(t)), []).append(e)
            newest = max(newest, t)
        n = 0
        with self.db(user) as con:
            for day, es in days.items():
                es.sort(key=lambda e: e.get("t") or 0)
                body = "\n".join(activity_line(e) for e in es)
                items = [{"ref": f"{day}#{i}", "title": f"Activity on {day}", "body": c, "created": es[0].get("t")}
                         for i, c in enumerate(file_chunks(body))]
                n += self._replace_source(con, "activity", day, items)
            con.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('activity_until', ?)", (json.dumps(newest),))
        return n

    def clear_index(self, user: str) -> None:
        """Empty the index for a rebuild. Tombstones, the cut-off and choices stay."""
        with self.db(user) as con:
            con.execute("DELETE FROM items")
            con.execute("DELETE FROM items_fts")
            con.execute("DELETE FROM files")
            con.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('activity_until', '0')")

    # ---------------------------------------------------------------- reading

    @staticmethod
    def _where(f: dict) -> tuple[str, list]:
        sql, args = [], []
        if f.get("kind") in KINDS:
            sql.append("i.kind=?")
            args.append(f["kind"])
        if f.get("source"):
            sql.append("i.source=?")
            args.append(str(f["source"]))
        if f.get("before"):
            sql.append("i.created<?")
            args.append(float(f["before"]))
        if f.get("after"):
            sql.append("i.created>=?")
            args.append(float(f["after"]))
        if f.get("older_days"):
            sql.append("i.created<?")
            args.append(time.time() - float(f["older_days"]) * 86400)
        if f.get("exclude_source"):
            sql.append("i.source<>?")
            args.append(str(f["exclude_source"]))
        return " AND ".join(sql), args

    def _select(self, con, f: dict, columns: str, order: str = "", limit: int | None = None, offset: int = 0):
        q = fts_query(f.get("query") or "")
        where, args = self._where(f)
        if q:
            sql = (f"SELECT {columns} FROM items_fts JOIN items i ON i.id = items_fts.rowid "
                   f"WHERE items_fts MATCH ?" + (f" AND {where}" if where else ""))
            args = [q, *args]
        elif f.get("query", "").strip():  # only punctuation or one-letter words: matches nothing
            return []
        else:
            sql = f"SELECT {columns} FROM items i JOIN items_fts ON items_fts.rowid = i.id" + (f" WHERE {where}" if where else "")
        if order:
            sql += f" ORDER BY {order}"
        if limit is not None:
            sql += f" LIMIT {int(limit)} OFFSET {int(offset)}"
        return con.execute(sql, args).fetchall()

    def search(self, user: str, f: dict | None = None, limit: int = 50, offset: int = 0) -> dict:
        """{"total", "items": [{id, kind, source, ref, title, created, snippet}]}, best match (or newest) first."""
        f = f or {}
        limit = max(1, min(int(limit or 50), 500))
        has_q = bool(fts_query(f.get("query") or ""))
        # \x02 … \x03 around each hit: the app highlights them; plain() removes them for the model and the CLI
        snip = "snippet(items_fts, 1, char(2), char(3), '…', 24)" if has_q else "substr(items_fts.body, 1, 220)"
        with self.db(user) as con:
            total = (self._select(con, f, "count(*)") or [(0,)])[0][0]
            rows = self._select(con, f, f"i.id, i.kind, i.source, i.ref, i.title, i.created, {snip}",
                                "bm25(items_fts, 2.0, 1.0)" if has_q else "i.created DESC", limit, offset)
        return {"total": total, "items": [{"id": r[0], "kind": r[1], "source": r[2], "ref": r[3], "title": r[4],
                                           "created": r[5], "snippet": r[6]} for r in rows]}

    def recall(self, user: str, text: str, exclude_chat: str = "", n: int | None = None, chars: int | None = None) -> list[dict]:
        """A very small handful of strong matches for a message: at most n snippets of `chars` characters.
        Strong = most of the message's key words appear in the item; otherwise nothing comes back."""
        if not self.prefs(user)["recall"] or not self.prefs(user)["on"]:
            return []
        n = int(self.settings["recall_snippets"] if n is None else n)
        chars = int(chars or self.settings["recall_chars"])
        if n <= 0:
            return []
        terms = words(text, drop_stop=True)[:10]
        if not terms:
            return []
        q = " OR ".join(f'"{w}"' for w in terms)
        need = 1 if len(terms) == 1 else 2 if len(terms) <= 4 else 3
        where, args = self._where({"exclude_source": exclude_chat} if exclude_chat else {})
        sql = ("SELECT i.id, i.kind, i.source, i.title, i.created, items_fts.body, "
               "snippet(items_fts, 1, '', '', '…', 18) FROM items_fts JOIN items i ON i.id = items_fts.rowid "
               "WHERE items_fts MATCH ?" + (f" AND {where}" if where else "") + " ORDER BY bm25(items_fts, 2.0, 1.0) LIMIT 12")
        out = []
        with self.db(user) as con:
            if not con.execute("SELECT 1 FROM items LIMIT 1").fetchone():
                return []
            for r in con.execute(sql, [q, *args]):
                body = set(words(r[5]))
                stems = {w[:5] for w in body}
                hit = sum(1 for t in terms if t in body or t[:5] in stems)
                if hit < need:
                    continue
                out.append({"id": r[0], "kind": r[1], "source": r[2], "title": r[3], "created": r[4],
                            "text": _cut(" ".join(r[6].split()), chars)})
                if len(out) >= n:
                    break
        return out

    def stats(self, user: str) -> dict:
        p = self.path(user)
        with self.db(user) as con:
            kinds = dict(con.execute("SELECT kind, count(*) FROM items GROUP BY kind").fetchall())
            forgotten = con.execute("SELECT count(*) FROM forgotten").fetchone()[0]
            cutoff, indexed = self._get(con, "cutoff"), self._get(con, "indexed_at")
        size = sum(f.stat().st_size for f in p.parent.glob(p.name + "*") if f.is_file())
        return {"items": sum(kinds.values()), "by_kind": {k: kinds.get(k, 0) for k in KINDS}, "bytes": size,
                "forgotten": forgotten, "cutoff": cutoff or 0, "indexed_at": indexed or 0, **self.prefs(user)}

    # ---------------------------------------------------------------- forgetting

    def forget(self, user: str, ids: list | None = None, f: dict | None = None, everything: bool = False,
               dry_run: bool = False) -> dict:
        """Forget single items (ids), everything a filter matches (f), or everything. Returns
        {"count", "chats": [chat ids the forgotten items came from], "kinds": {kind: n}}; dry_run changes nothing."""
        now = time.time()
        with self.db(user) as con:
            if everything:
                rows = con.execute("SELECT id, kind, source, ref FROM items").fetchall()
            elif ids:
                clean = [int(i) for i in ids if str(i).lstrip("-").isdigit()][:100000]
                rows = []
                for i in range(0, len(clean), 500):
                    part = clean[i:i + 500]
                    rows += con.execute(f"SELECT id, kind, source, ref FROM items WHERE id IN ({','.join('?' * len(part))})",
                                        part).fetchall()
            elif f and (fts_query(f.get("query") or "") or self._where(f)[0]):
                rows = self._select(con, f, "i.id, i.kind, i.source, i.ref")
            else:
                rows = []  # an empty filter never means "everything"
            kinds: dict[str, int] = {}
            for r in rows:
                kinds[r[1]] = kinds.get(r[1], 0) + 1
            chats = sorted({r[2] for r in rows if r[1] == "chat"})
            if not dry_run and rows:
                self._delete_ids(con, [r[0] for r in rows])
                for _, kind, source, ref in rows:
                    # a file's pieces move when it's edited, so a file is forgotten whole
                    con.execute("INSERT OR REPLACE INTO forgotten(kind, source, ref, at) VALUES(?,?,?,?)",
                                (kind, source, "" if kind == "file" else ref, now))
            if everything and not dry_run:
                con.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('cutoff', ?)", (json.dumps(now),))
        return {"count": len(rows), "chats": chats, "kinds": kinds}

    def forget_chat(self, user: str, chat_id: str) -> None:
        """A whole chat (all of it, including what's said in it later)."""
        with self.db(user) as con:
            ids = [r[0] for r in con.execute("SELECT id FROM items WHERE kind='chat' AND source=?", (chat_id,))]
            self._delete_ids(con, ids)
            con.execute("INSERT OR REPLACE INTO forgotten(kind, source, ref, at) VALUES('chat', ?, '', ?)", (chat_id, time.time()))

    def unforget(self, user: str) -> int:
        """Let forgotten things be indexed again (they come back with the next rebuild or change)."""
        with self.db(user) as con:
            n = con.execute("SELECT count(*) FROM forgotten").fetchone()[0]
            con.execute("DELETE FROM forgotten")
            con.execute("DELETE FROM files")  # unchanged files are read again on the next scan
            con.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('cutoff', '0')")
        return n
