"""Did the AI try what it built? The Lab's copy of web/js/checked.js (the reasons are there); test_checked.py and
checked_cases.mjs run the same cases (tests/checked_cases.json), so a change to one of them fails until the other follows."""
from __future__ import annotations

import json
import re

_WEB = re.compile(r"\.(html?|css|scss|less|svg|vue|svelte|jsx|tsx)$", re.I)
_JS = re.compile(r"\.(m?js|ts)$", re.I)
_SCRIPT = re.compile(r"\.(py|ps1|psm1|sh|bat|cmd|rb|php|go|rs|java|cs|c|cc|cpp|lua|pl|r|kt|swift)$", re.I)
_TEST_RUN = re.compile(r"\b(pytest|unittest|npm (?:run )?(?:test|start|build)|cargo (?:test|run)|go (?:test|run)|dotnet (?:test|run)|make)\b", re.I)
_SYNTAX = re.compile(r"\bnode\s+(?:--check|-c)\b[^\n;&|]*|\bpy_compile\b[^\n;&|]*|\bcompileall\b[^\n;&|]*|\bast\.parse\([^\n]*|\bbash\s+-n\b[^\n;&|]*", re.I)
_RUNNER = re.compile(r"(?:^|[\s;&|(`'\"/\\])(?:node|python3?|py|bash|sh|pwsh|powershell|deno|bun|ruby|php|perl|lua|java|gcc|g\+\+|rustc|npx)(?:\.exe)?\s", re.I)
_WRITES = ("write_file", "append_file", "edit_file")
_RUNS = ("run_sandboxed", "run_powershell", "run_shell", "run_command")
_USES = ("click", "type", "key")


def _args(c: dict) -> dict:
    try:
        a = json.loads(c.get("arguments") or "{}")
    except ValueError:
        return {}
    return a if isinstance(a, dict) else {}


def _base(p) -> str:
    return re.split(r"[\\/]", str(p or ""))[-1]


def _runs_one(a: dict, files: list[str]) -> bool:
    edits = [e.get("new_text") for e in a.get("edits") if isinstance(e, dict)] if isinstance(a.get("edits"), list) else []
    script = a.get("script") if isinstance(a.get("script"), str) else ""
    text = _SYNTAX.sub(" ", "\n".join(x for x in (a.get("code"), a.get("command"), *edits, script) if isinstance(x, str) and x))
    if _TEST_RUN.search(text):
        return True
    python = str(a.get("language") or "").lower() == "python" or script.lower().endswith(".py")
    for f in files:
        name = _base(f)
        stem = re.escape(re.sub(r"\.[^.]+$", "", name))
        if script and _base(script) == name:
            return True
        if re.search(rf"(?:^|\n)\s*(?:from\s+[\w.]*\b{stem}\b[\w.]*\s+import|import\s+[\w., ]*\b{stem}\b)", text):
            return True
        if name not in text:
            continue
        if python:
            if re.search(r"\b(subprocess|runpy|os\.system|exec\()", text):
                return True
            continue
        if any(name in x and (_RUNNER.search(f" {x} ") or re.search(rf"(?:^|\s)(?:\./|\.\\|& )\S*{re.escape(name)}", x))
               for x in re.split(r"\n|&&|;|\|", text)):
            return True
    return False


def untried(rounds: list[dict]) -> dict | None:
    """What was changed and not tried since: {files, web, why}, or None."""
    left: dict[str, str] = {}
    why, needs_use, used = "", False, False
    for r in rounds or []:
        for c in r.get("calls") or []:
            a, good, text, name = _args(c), c.get("status") == "ok", str(c.get("output") or ""), c.get("name")
            if name in _WRITES:
                p = str(a.get("path") or "")
                kind = "web" if _WEB.search(p) else "js" if _JS.search(p) else "script" if _SCRIPT.search(p) else ""
                if good and kind:
                    left.pop(p, None)
                    left[p], why, needs_use, used = kind, "", False, False
            elif name == "browser" and left:
                if not good:
                    why = text.split("\n")[0][:300]
                    continue
                if not re.search(r"^Address: (?!\(none\))", text, re.M):
                    continue
                bad = re.search(r"^\s*page error: .*", text, re.M) or re.search(r"^The site answered HTTP \d+\.", text, re.M)
                if bad:
                    why, needs_use, used = bad[0].strip()[:300], False, False
                    continue
                needs_use = needs_use or bool(re.search(r"^\[1\] ", text, re.M))
                used = used or a.get("action") in _USES
                if used or not needs_use:
                    left.clear()
                    why = ""
                else:
                    why = "The page was opened, but nothing on it was used."
            elif name in _RUNS and left:
                mine = [p for p, k in left.items() if k != "web"]
                if not mine or not _runs_one(a, mine):
                    continue
                if good:
                    for p in mine:
                        del left[p]
                    why = ""
                else:
                    ls = text.split("\n")
                    why = f"The last try failed: {next((x for x in ls if re.search('error|exception|failed', x, re.I)), ls[0]).strip()}"[:300]
    return {"files": list(left), "web": any(k != "script" for k in left.values()), "why": why} if left else None


def check_note(left: dict | None, tools: list[str]) -> str:
    """The one note before the answer ends, or "" when there is nothing (or nothing here to try it with)."""
    if not left:
        return ""
    runs = next((n for n in _RUNS if n in tools), "")
    web = left["web"] and "browser" in tools and "run_app" in tools
    if not web and not (runs and any(not _WEB.search(f) for f in left["files"])):
        return ""
    names = list(dict.fromkeys(_base(f) for f in left["files"]))
    return (f"[Note from the app, not from the person: you are about to finish, but {', '.join(names[:6])}{f' and {len(names) - 6} more' if len(names) > 6 else ''} "
            f"changed and {'was' if len(names) == 1 else 'were'}n't tried since. A syntax check or reading the code doesn't count."
            + (f" Last time: {left['why']}" if left["why"] else "") + "\n"
            + ("Try it now: run_app, then browser open. Do what the person would do first (click, type, press keys) and check that what should appear really appears. " if web
               else f"Try it now with {runs}: run it with a real example and compare the result with what it should be. ")
            + "Fix what is wrong and try again. If it can't be tried here, don't keep going: say so. Then write your final answer in full again (the person reads only "
              "that one), and say what you tried and what is still untested.]")
