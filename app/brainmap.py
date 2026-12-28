"""The network view: a person's chats, and what they have in common, as points and lines (web/js/netview.js).

Points: chats, the AIs that answered, the tools they used, the files and projects they worked on, and the subjects that come
up in more than one chat. A line says that two belong together, and how strongly. Everything comes from the chats the person
has already; nothing new is stored, no model is asked, and a chat is only read again after it changed. Standard library only."""

from __future__ import annotations

import json
import math
import re
import threading
from collections import Counter
from pathlib import Path

MAX_CHATS, MAX_FILES, MAX_TOPICS, FILES_PER_CHAT, TOPICS_PER_CHAT = 400, 160, 70, 10, 6
FILE_TOOLS = {"read_file", "edit_file", "write_file", "append_file", "search_files", "cad", "decompile"}
WORD = re.compile(r"[^\W\d_][\w'\u2019-]{2,30}")
# Words that say nothing about a subject. For other languages the share of chats a word is in does the same job.
DULL = set("""the and for that this with you your are was were have has had not but can could would should will just like get got make made let lets need needs want wants
what when where which who why how there here them they their its it's i'm don't doesn't isn't didn't can't also some any all more most much many one two very then than into out our from
about after before over under again still really please thanks thank okay yes sure seems going able work working works file files thing things something anything everything way time use used using
see look looks show shows know think try add new now only even other another each every same own good better best right back put set give take tell said say does did done been being because
already aswell doing first keep last says must number three four five people single maybe little long line lines next open part again always never quite ever
used using help find check change write read inside outside instead today yesterday would'd that's what's there's let's you're i'll i've they're we're
und der die das ein eine ist nicht ich sie mit auf den dem des von aber les des une est pas que qui dans pour avec por para con una los las del como het een van niet voor""".split())
GONE = {"working_notes", "use_tool", "cut_off_action", "search_memory"}   # housekeeping: says nothing about a chat

_seen: dict[str, tuple] = {}   # path -> (mtime, what one chat holds)
_lock = threading.Lock()


def _words(text: str) -> Counter:
    text = re.sub(r"```.*?(```|$)|https?://\S+|[A-Za-z]:\\\S+", " ", text[:20000], flags=re.S)
    return Counter(w for w in (m.group().casefold().strip("'\u2019-") for m in WORD.finditer(text)) if w not in DULL and len(w) > 3)


def _path(raw) -> str:
    p = str(raw or "").strip().strip('"').replace("\\", "/")
    return re.sub(r"/{2,}", "/", p).rstrip("/")[:300]


def one(chat: dict) -> dict:
    """What a chat is about, in short."""
    ais, tools, files, recall, said = Counter(), Counter(), Counter(), Counter(), []
    for m in chat.get("messages") or []:
        if not isinstance(m, dict):
            continue
        if m.get("role") == "user":
            said.append(m["content"] if isinstance(m.get("content"), str) else "")
            for a in m.get("attachments") or []:
                if isinstance(a, dict) and a.get("name"):
                    files[_path(a["name"])] += 1
            continue
        if m.get("model"):
            ais[str(m["model"])] += 1
        for r in m.get("recall") or []:
            if isinstance(r, dict) and r.get("kind") == "chat" and r.get("source"):
                recall[str(r["source"])] += 1
        for part in (m, *(s for s in m.get("steps") or [] if isinstance(s, dict))):
            if part is not m and part.get("model"):
                ais[str(part["model"])] += 1
            for r in part.get("rounds") or []:
                for c in (r.get("calls") or []) if isinstance(r, dict) else []:
                    name = str(c.get("name") or "")
                    if not name or name in GONE:
                        continue
                    tools[name] += 1
                    if name in FILE_TOOLS and c.get("status") == "ok":
                        try:
                            args = json.loads(c.get("arguments") or "{}")
                        except ValueError:
                            continue
                        p = _path(args.get("path")) if isinstance(args, dict) else ""
                        if p and "." in p.rsplit("/", 1)[-1]:
                            files[p] += 1
    title = str(chat.get("title") or "New chat")
    words = _words("\n".join(said))
    for w in _words(title):
        words[w] += 3
    return {"id": str(chat.get("id")), "title": title[:90], "created": chat.get("created") or 0, "updated": chat.get("updated") or 0, "count": len(said),
            "ais": dict(ais), "tools": dict(tools), "files": dict(files.most_common(40)), "recall": dict(recall), "words": dict(words.most_common(60))}


def _load(p: Path) -> dict | None:
    try:
        at = p.stat().st_mtime
        with _lock:
            hit = _seen.get(str(p))
        if hit and hit[0] == at:
            return hit[1]
        got = one(json.loads(p.read_text(encoding="utf-8")))
    except (OSError, ValueError, AttributeError, TypeError):
        return None
    with _lock:
        _seen[str(p)] = (at, got)
    return got


def project_of(path: str, roots: list[str]) -> str:
    """The project folder a file belongs to: one the app knows, else the folder it is in."""
    low = path.casefold()
    for r in sorted(roots, key=len, reverse=True):
        if low.startswith(r.casefold() + "/"):
            return r
    return path.rsplit("/", 1)[0] if "/" in path else ""


def build(chats: list[dict], roots: list[str] | None = None) -> dict:
    """{nodes: [{id, k, n, w, at, ...}], links: [[a, b, strength]]}: a, b are places in nodes."""
    roots = [_path(r) for r in roots or []]
    chats = sorted((c for c in chats if c["count"]), key=lambda c: -c["updated"])[:MAX_CHATS]
    nodes, at, links = [], {}, Counter()

    def node(kind: str, key: str, name: str, when: float, **more) -> int:
        i = at.get((kind, key))
        if i is None:
            i = at[(kind, key)] = len(nodes)
            nodes.append({"id": f"{kind}:{key}", "k": kind, "n": name, "w": 0, "at": when, **more})
        nodes[i]["at"] = min(nodes[i]["at"] or when, when or nodes[i]["at"])
        return i

    # subjects: words that are in some chats, but not in most of them
    inside = Counter(w for c in chats for w in c["words"])
    most = max(3, len(chats) * .35)
    score = Counter()
    for c in chats:
        for w, n in c["words"].items():
            if 2 <= inside[w] <= most:
                score[w] += (1 + math.log(n)) * math.log(1 + len(chats) / inside[w])
    topics = {w for w, _ in score.most_common(MAX_TOPICS)}
    use = Counter()
    for c in chats:
        for f, n in c["files"].items():
            use[f] += n
    keep = {f for f, _ in use.most_common(MAX_FILES)}

    for c in chats:
        when = c["created"] or c["updated"]
        me = node("chat", c["id"], c["title"], when, chat=c["id"], updated=c["updated"])
        nodes[me]["w"] += c["count"]
        for kind, got in (("ai", c["ais"]), ("tool", c["tools"])):
            for name, n in got.items():
                i = node(kind, name, name, when)
                nodes[i]["w"] += n
                links[(me, i)] += n
        for f, n in Counter({f: n for f, n in c["files"].items() if f in keep}).most_common(FILES_PER_CHAT):
            i = node("file", f.casefold(), f.rsplit("/", 1)[-1], when, path=f)
            nodes[i]["w"] += n
            links[(me, i)] += n
            root = project_of(f, roots)
            if root:
                j = node("project", root.casefold(), root.rsplit("/", 1)[-1] or root, when, path=root)
                nodes[j]["w"] += n
                links[(j, i)] = max(1, links[(j, i)])
        for w, n in Counter({w: n for w, n in c["words"].items() if w in topics}).most_common(TOPICS_PER_CHAT):
            i = node("topic", w, w, when)
            nodes[i]["w"] += n
            links[(me, i)] += n
    for c in chats:   # what a chat remembered from another one
        for other, n in c["recall"].items():
            if other != c["id"] and ("chat", other) in at:
                links[(at[("chat", c["id"])], at[("chat", other)])] += 2 * n
    # a subject only one of the chats shown kept says nothing
    deg = Counter(i for a, b in links for i in (a, b))
    good = [i for i, n in enumerate(nodes) if not (n["k"] == "topic" and deg[i] < 2)]
    new = {i: j for j, i in enumerate(good)}
    return {"nodes": [nodes[i] for i in good], "links": [[new[a], new[b], n] for (a, b), n in links.items() if a in new and b in new]}


def network(chats_dir: Path, roots: list[str] | None = None) -> dict:
    files = list(Path(chats_dir).glob("*.json"))
    got = [c for c in map(_load, files) if c]
    out = build(got, roots)
    with _lock:   # deleted chats go
        here = {str(p) for p in files}
        for k in [k for k in _seen if k not in here and str(Path(k).parent) == str(chats_dir)]:
            del _seen[k]
    return {**out, "chats": len(got)}
