"""A map of a text file: its functions, classes and sections with their line ranges (standard library only).

read_file shows it for a file too big to come back whole, search_files says which part a hit is in, and a part can be read
by name. It only ever helps to find a place: when a file can't be understood there is simply no map.
"""
from __future__ import annotations

import ast
import re
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import PurePath

MAX_CHARS = 4_000_000   # bigger files get no map
MAX_LINE = 2000         # longer lines (minified code) are not looked at
MAP_CHARS = 3500        # the longest a map may be in a result
MAP_ITEMS = 140

PY = {".py", ".pyw", ".pyi"}
MD = {".md", ".markdown"}
HTML = {".html", ".htm", ".vue", ".svelte", ".xhtml"}
JS = {".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".mts", ".cts"}
CSS = {".css", ".scss", ".less"}
OTHER = {".ps1", ".psm1", ".sh", ".bash", ".java", ".kt", ".c", ".h", ".cpp", ".hpp", ".cc", ".cs", ".go", ".rs", ".php",
         ".swift", ".rb", ".lua", ".dart", ".gradle"}
INI = {".toml", ".ini", ".cfg"}


@dataclass(frozen=True)
class Part:
    first: int   # 1-based, both ends included
    last: int
    depth: int
    kind: str    # function, class, object, section, style, script, id
    name: str    # as written: "draw", for a method inside a class "draw" too (its class is the part around it)

    def label(self) -> str:
        return f"{self.name}()" if self.kind == "function" else f"{self.kind} {self.name}".strip()


def parts(text: str, path: str = "") -> list[Part]:
    """The file's parts in order, or [] when there is nothing to show."""
    if not text or len(text) > MAX_CHARS:
        return []
    ext = PurePath(str(path)).suffix.lower()
    lines = text.split("\n")
    if ext in PY:
        return _python(text, lines)
    if ext in MD:
        return _headings(lines)
    if ext in INI:
        return _nest([(i, 0, "section", m[1].strip()) for i, s in enumerate(lines, 1)
                      if (m := re.match(r"\s*\[+([^\[\]]{1,80})\]+\s*(?:[#;].*)?$", s))], len(lines))
    if ext in HTML:
        return _html(lines)
    if ext in CSS:
        return _css(lines)
    if ext in JS or ext in OTHER:
        return _code(lines, 1, len(lines), 0, ext)
    return []


# ---------------------------------------------------------------- the languages

def _python(text: str, lines: list[str]) -> list[Part]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return _python_rough(lines)
    out: list[Part] = []

    def walk(body, depth):
        for n in body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                first = min([n.lineno, *(d.lineno for d in n.decorator_list)])
                out.append(Part(first, n.end_lineno or n.lineno, depth, "class" if isinstance(n, ast.ClassDef) else "function", n.name))
                if depth < 3:
                    walk(n.body, depth + 1)
            elif isinstance(n, (ast.If, ast.Try, ast.With)):  # definitions behind "if __name__" or a try
                walk(n.body, depth)
                walk(getattr(n, "orelse", []), depth)
    try:
        walk(tree.body, 0)
    except RecursionError:
        return _python_rough(lines)
    return sorted(out, key=lambda p: (p.first, -p.last))


def _python_rough(lines: list[str]) -> list[Part]:
    """A file with a mistake in it: by indentation."""
    out = []
    for i, s in enumerate(lines, 1):
        m = re.match(r"([ \t]*)(?:async[ \t]+)?(def|class)[ \t]+(\w+)", s[:MAX_LINE])
        if not m:
            continue
        k, last = _indent(s), i
        for j in range(i, len(lines)):
            t = lines[j]
            if t.strip():
                if _indent(t) <= k and not t.lstrip().startswith((")", "]", "}", "#")):
                    break
                last = j + 1
        out.append((i, last, k, "class" if m[2] == "class" else "function", m[3]))
    return _depths(out)


def _headings(lines: list[str]) -> list[Part]:
    found, fence = [], False
    for i, s in enumerate(lines, 1):
        if s.lstrip().startswith(("```", "~~~")):
            fence = not fence
        m = None if fence else re.match(r"(#{1,6})\s+(.{1,120})", s)
        if m:
            found.append((i, len(m[1]) - 1, "section", m[2].strip().rstrip("#").strip()))
    return _nest(found, len(lines))


def _nest(found: list[tuple[int, int, str, str]], total: int) -> list[Part]:
    """Sections that run until the next one of the same or a higher level."""
    out = []
    for n, (i, depth, kind, name) in enumerate(found):
        end = next((j - 1 for j, d, *_ in found[n + 1:] if d <= depth), total)
        out.append(Part(i, end, depth, kind, name))
    return out


def _html(lines: list[str]) -> list[Part]:
    out, i, n = [], 1, len(lines)
    while i <= n:
        s = lines[i - 1][:MAX_LINE]
        m = re.search(r"<(script|style)\b[^>]*>", s, re.I)
        if m and not re.search(rf"</{m[1]}\s*>", s[m.end():], re.I):
            tag = m[1].lower()
            end = next((j for j in range(i + 1, n + 1) if f"</{tag}" in lines[j - 1].lower()), n)
            out.append(Part(i, end, 0, tag, ""))
            if tag == "script":
                out += _code(lines, i + 1, end - 1, 1, ".js")
            i = end + 1
            continue
        m = re.search(r"<([a-zA-Z][\w-]*)\b[^>]*?\bid\s*=\s*[\"']([\w:.-]{1,60})[\"']", s)
        if m:
            out.append(Part(i, i, 0, f"<{m[1].lower()}> id", m[2]))
        i += 1
    return out


def _css(lines: list[str]) -> list[Part]:
    out = []
    for i, s in enumerate(lines, 1):
        s = s[:MAX_LINE]
        m = re.match(r"\s*([^{}/*][^{}]{0,120}?)\s*\{", s)
        if m and _indent(s) == 0:
            out.append((i, _end(lines, i, len(lines)), 0, "rule", m[1]))
    return _depths(out)


_ID = r"[A-Za-z_$][\w$]*"
_NOT = {"if", "for", "while", "switch", "catch", "return", "function", "else", "do", "try", "with", "new", "await", "typeof",
        "throw", "case", "using", "lock", "foreach", "elseif", "constructor_"}
_JS = [
    (re.compile(rf"\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*({_ID})\s*[(<]"), "function"),
    (re.compile(rf"\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+({_ID})"), "class"),
    (re.compile(rf"\s*(?:export\s+)?(?:const|let|var)\s+({_ID})\s*(?::[^=]+)?=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*(?::[^=]+)?=>|{_ID}\s*=>)"), "function"),
    (re.compile(rf"\s*(?:{_ID}\.)+({_ID})\s*=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*=>|{_ID}\s*=>)"), "function"),
    (re.compile(rf"\s*(?:export\s+)?(?:const|let|var)\s+({_ID})\s*=\s*(?:Object\.freeze\()?\{{\s*(?://.*)?$"), "object"),
    (re.compile(rf"\s+(?:static\s+)?(?:async\s+)?(?:get\s+|set\s+)?[*#]?({_ID})\s*\([^;]*\)\s*\{{"), "function"),
    (re.compile(rf"\s+[\"']?({_ID})[\"']?\s*:\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*=>|{_ID}\s*=>)"), "function"),
    (re.compile(rf"\s+[\"']?({_ID})[\"']?\s*:\s*\{{\s*(?://.*)?$"), "object"),
]
_ANY = [
    (re.compile(r"\s*(?:function|filter)\s+(?:(?:global|script|local):)?([\w-]+)", re.I), "function"),
    (re.compile(r"\s*([\w-]+)\s*\(\)\s*\{?\s*$"), "function"),                                              # sh
    (re.compile(r"\s*func\s+(?:\([^)]*\)\s*)?(\w+)\s*[(<\[]"), "function"),                                 # go, swift
    (re.compile(r"\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+(\w+)"), "function"),          # rust
    (re.compile(r"\s*(?:[\w@]+\s+)*(?:class|struct|interface|enum|trait|impl|module|namespace|object)\s+([\w.]+)"), "class"),
    (re.compile(r"\s*(?:[\w@]+\s+)*(?:fun|def|sub)\s+(?:self\.)?([\w.]+)", re.I), "function"),               # kotlin, ruby
    (re.compile(r"\s*(?:[\w:<>\[\],*&?]+\s+)+[*&]?([\w:~]+)\s*\([^;]*\)\s*(?:const\s*)?(?:throws\s+[\w, .]+)?\{?\s*$"), "function"),  # C, Java, C#
]


def _code(lines: list[str], a: int, b: int, base: int, ext: str) -> list[Part]:
    rules = _JS if ext in JS else _ANY
    out, comment, objects = [], False, []
    for i in range(a, b + 1):
        s = lines[i - 1]
        if len(s) > MAX_LINE:
            continue
        t = s.strip()
        if comment:
            comment = "*/" not in t
            continue
        if t.startswith("/*") and "*/" not in t:
            comment = True
            continue
        if not t or t.startswith(("//", "#", "*", "/*")):
            continue
        for rx, kind in rules:
            m = rx.match(s)
            if not m or m[1].lower() in _NOT:
                continue
            k = _indent(s)
            last = _end(lines, i, b)
            if kind == "object":  # only big ones, and only what is close to the top: small settings are noise
                if last - i < 8 or len([1 for e, kk in objects if e >= i and kk < k]) > 1:
                    break
                objects.append((last, k))
            out.append((i, last, k, kind, m[1]))
            break
    return _depths(out, base)


# ---------------------------------------------------------------- helpers

def _indent(s: str) -> int:
    s = s.expandtabs(4)
    return len(s) - len(s.lstrip())


def _end(lines: list[str], i: int, stop: int) -> int:
    """Where the block that starts on line i ends, by its indentation (braces inside texts and patterns can't fool that)."""
    s = lines[i - 1][:MAX_LINE]
    if s.count("{") == s.count("}") and ("{" in s or s.rstrip().endswith((";", ","))):
        return i  # all on one line
    k = _indent(s)
    for j in range(i + 1, min(stop, len(lines)) + 1):
        t = lines[j - 1][:MAX_LINE]
        if t.strip() and _indent(t) <= k:
            x = t.lstrip()
            if x.startswith(("}", "end", "fi", "done")):
                # "} else {" and the like carry on
                if x.startswith("}") and x.rstrip().endswith("{"):
                    continue
                return j
            if x.startswith(("{", ")", "]")):
                continue
            if _indent(t) < k or j > i + 1:
                return max(i, j - 1)
    return min(stop, len(lines))


def _depths(found: list[tuple], base: int = 0) -> list[Part]:
    """(first, last, indent, kind, name) to parts, deeper when they lie inside another."""
    out, open_ = [], []
    for first, last, _, kind, name in found:
        while open_ and open_[-1] < first:
            open_.pop()
        out.append(Part(first, last, base + len(open_), kind, name))
        if last > first:
            open_.append(last)
    return out


def around(ps: list[Part], line: int) -> Part | None:
    """The smallest named part a line is in."""
    k = bisect_right([p.first for p in ps], line)
    best = None
    for p in ps[:k]:
        if p.last >= line and p.name and (best is None or p.last - p.first <= best.last - best.first):
            best = p
    return best


def find(ps: list[Part], name: str) -> list[Part]:
    """The parts called `name` ("draw", "draw()", "Game.draw"), exact spelling first, then any case."""
    want = re.sub(r"\(.*$", "", str(name or "")).strip().lstrip("#")
    want = re.sub(r"^(?:async\s+)?(?:function|class|def|section|object)\s+", "", want)
    if not want:
        return []
    for same in (lambda a, b: a == b, lambda a, b: a.lower() == b.lower()):
        hit = [p for p in ps if p.name and same(p.name, want)]
        if hit:
            return hit
        if "." in want:
            owner, _, own = want.rpartition(".")
            owner = owner.rpartition(".")[2]
            hit = [p for p in ps if same(p.name, own) and any(
                q.name and same(q.name, owner) and q.first <= p.first and q.last >= p.last and q is not p for q in ps)]
            if hit:
                return hit
    return []


def show(ps: list[Part], most: int = MAP_CHARS) -> str:
    """The map as text, one part a line. When it is too long the deepest and smallest parts are left out first."""
    if not ps:
        return ""
    keep, note = list(ps), ""
    size = lambda q: sum(len(p.label()) + 2 * p.depth + 14 for p in q)
    if len(keep) > MAP_ITEMS or size(keep) > most:
        order = sorted(ps, key=lambda p: (p.depth, p.first - p.last))  # what matters most first
        keep, used = [], 0
        for p in order:
            c = len(p.label()) + 2 * p.depth + 14
            if len(keep) >= MAP_ITEMS or used + c > most:
                break
            keep.append(p)
            used += c
        keep.sort(key=lambda p: (p.first, -p.last))
        note = f"\n({len(ps) - len(keep)} smaller parts not listed; search_files with this file as path finds them)"
    return "\n".join(f"{'  ' * p.depth}{p.first}{f'-{p.last}' if p.last > p.first else ''} {p.label()}" for p in keep) + note
