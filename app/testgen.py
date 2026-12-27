"""Generate Model Lab tests with a model, three ways:

- prompt:   the owner describes what to test, plus how many;
- template: one of the managed templates (lab.templates), plus how many;
- random:   just how many; each batch takes a template picked at random (by weight).

The result is drafts, never saved here: the owner reviews them and saves the ones they want.
Standard library only.
"""
from __future__ import annotations

import json
import random
import re
import threading
import time

import lab

GEN_SYSTEM = (
    "You write test cases for an AI assistant. Each test is one task a user gives it, plus automatic checks of "
    "the reply. Reply with JSON only, no other text:\n"
    '{"tests": [{"name": "<short title>", "prompt": "<the exact message to send>", '
    '"checks": [{"kind": "<kind>", "value": "<text>", "path": "<only for file checks>"}], '
    '"rubric": "<what a good answer does, one or two sentences>"}]}\n'
    "Check kinds: contains / not_contains (text that must or must not be in the reply), regex (a Python regex the "
    "reply must match), file_exists / file_contains (a path under /work, only when the assistant has a box), "
    "tool_called (a tool name, only with a box). Use checks only when they can be checked exactly; a test can "
    "have none. Make the tests different from each other and from the ones listed as already existing."
)
BATCH = 5
CHECK_KINDS = {"contains", "not_contains", "regex", "file_exists", "file_contains", "tool_called"}
BOX_KINDS = {"file_exists", "file_contains", "tool_called"}
RANDOM_FALLBACK = {"name": "Anything", "instructions": "Anything a general assistant is asked day to day; vary the "
                   "topic and difficulty.", "tools": False, "network": False, "rubric": "", "weight": 1}


def pick_template(templates: list[dict], rng: random.Random) -> dict:
    pool = [t for t in templates if t.get("weight", 1) > 0] or [RANDOM_FALLBACK]
    return rng.choices(pool, weights=[t.get("weight", 1) or 1 for t in pool])[0]


def user_message(instructions: str, n: int, tools: bool, network: bool, avoid: list[str]) -> str:
    box = ("The assistant has an isolated Linux box: tools list_dir, read_file, write_file, edit_file, run_command "
           "in /work" + (", and web_search/fetch_page (it has internet)" if network else ", and no internet")
           + ". Tasks should need the box.") if tools else \
        "The assistant has no tools: tasks must be answerable in the reply alone. Don't use file or tool checks."
    out = f"Write {n} test(s).\n\nWHAT TO TEST\n{instructions}\n\n{box}"
    if avoid:
        out += "\n\nALREADY EXISTING (don't repeat these)\n" + "\n".join(f"- {a[:160]}" for a in avoid[-40:])
    return out


def parse(text: str, tools: bool, network: bool, rubric: str, source: dict) -> list[dict]:
    """Model reply -> cleaned test drafts. Broken items and checks are dropped, not fatal."""
    m = re.search(r"\{.*\}|\[.*\]", text or "", re.S)
    if not m:
        return []
    try:
        j = json.loads(m.group(0))
    except ValueError:
        return []
    items = j.get("tests") if isinstance(j, dict) else j
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict) or not isinstance(it.get("prompt"), str) or not it["prompt"].strip():
            continue
        checks = []
        for c in it.get("checks") or []:
            if not isinstance(c, dict) or c.get("kind") not in CHECK_KINDS or (c["kind"] in BOX_KINDS and not tools):
                continue
            c = {k: str(v) for k, v in c.items() if k in ("kind", "value", "path") and v not in (None, "")}
            try:
                checks += lab.clean_checks([c])
            except (lab.LabError, TypeError, ValueError):
                continue
        try:
            t = lab.clean_test({"name": str(it.get("name") or "")[:120], "prompt": it["prompt"], "tools": tools,
                                "box": {"network": network}, "checks": checks,
                                "rubric": str(it.get("rubric") or rubric or "")})
        except (lab.LabError, TypeError, ValueError):
            continue
        t["source"] = source
        out.append(t)
    return out


def _norm(s: str) -> str:
    return re.sub(r"\W+", " ", s.lower()).strip()


class Job:
    """One generation, run in a thread. state: queued|running|done|stopped|error; drafts grow as batches finish."""

    def __init__(self, data_dir, request: dict, engine, by: str = "", rng: random.Random | None = None):
        self.data_dir = data_dir
        self.req = clean_request(request, data_dir)
        self.engine = engine
        self.by = by
        self.rng = rng or random.Random()
        self.stop = threading.Event()
        self.state = {"id": lab.new_id("gen-"), "state": "queued", "mode": self.req["mode"], "count": self.req["count"],
                      "done": 0, "drafts": [], "error": None, "started": time.time(), "finished": None,
                      "profile": self.req["profile"], "batches": 0, "dropped": 0}

    def snapshot(self) -> dict:
        return {**self.state, "drafts": list(self.state["drafts"])}

    def execute(self) -> None:
        st = self.state
        st["state"] = "running"
        before = None
        try:
            before = self.engine.current()
            if before != self.req["profile"]:
                self.engine.load(self.req["profile"])
            avoid = [t["turns"][0] for t in lab.tests(self.data_dir)]
            seen = {_norm(a) for a in avoid}
            tries = 0
            while len(st["drafts"]) < self.req["count"] and not self.stop.is_set():
                tries += 1
                if tries > self.req["count"] + 4:  # the model keeps giving nothing usable: stop instead of looping
                    break
                n = min(BATCH, self.req["count"] - len(st["drafts"]))
                tpl = self.template_for_batch()
                tools = tpl["tools"] if self.req["tools"] is None else self.req["tools"]
                network = tools and (tpl.get("network", False) if self.req["network"] is None else self.req["network"])
                source = {"mode": self.req["mode"], "template": tpl.get("id"), "template_name": tpl.get("name")}
                r = self.engine.complete({
                    "messages": [{"role": "system", "content": GEN_SYSTEM},
                                 {"role": "user", "content": user_message(tpl["instructions"], n, tools, network, avoid)}],
                    "temperature": self.req["temperature"], "max_tokens": 600 * n + 400,
                    "chat_template_kwargs": {"enable_thinking": False}})
                st["batches"] += 1
                text = (((r.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
                got = parse(text, tools, network, tpl.get("rubric", ""), source)
                for t in got:
                    k = _norm(t["turns"][0])
                    if k in seen or len(st["drafts"]) >= self.req["count"]:
                        st["dropped"] += 1
                        continue
                    seen.add(k)
                    avoid.append(t["turns"][0])
                    st["drafts"].append(t)
                st["done"] = len(st["drafts"])
            st["state"] = "stopped" if self.stop.is_set() else "done"
            if st["state"] == "done" and len(st["drafts"]) < self.req["count"]:
                st["error"] = f"the model only gave {len(st['drafts'])} usable test(s) of {self.req['count']}"
        except Exception as e:  # noqa: BLE001 - report anything to the page
            st["state"], st["error"] = "error", f"{type(e).__name__}: {e}"
        finally:
            if before and before != self.req["profile"]:
                try:  # put back the model the owner had
                    self.engine.load(before)
                    st["restored"] = before
                except Exception as e:  # noqa: BLE001
                    st["error"] = (st["error"] + "; " if st["error"] else "") + f"couldn't load {before} again: {e}"
            st["finished"] = time.time()

    def template_for_batch(self) -> dict:
        mode = self.req["mode"]
        if mode == "prompt":
            return {"name": "Your description", "instructions": self.req["prompt"], "tools": bool(self.req["tools"]),
                    "network": bool(self.req["network"]), "rubric": ""}
        if mode == "template":
            return self.req["template"]
        return pick_template(self.req["templates"], self.rng)


def clean_request(r: dict, data_dir) -> dict:
    if not isinstance(r, dict):
        raise lab.LabError("send an object")
    mode = r.get("mode")
    if mode not in ("prompt", "template", "random"):
        raise lab.LabError("mode must be prompt, template or random")
    out = {"mode": mode, "count": lab._num(r.get("count", 5), "count", 1, 50, integer=True),
           "profile": str(r.get("profile") or ""),
           "temperature": lab._num(r.get("temperature", 0.9), "temperature", 0, 2),
           # None = let the template decide (template/random); prompt mode defaults to no tools
           "tools": None if r.get("tools") is None else bool(r["tools"]),
           "network": None if r.get("network") is None else bool(r["network"])}
    if not out["profile"]:
        raise lab.LabError("pick the profile that writes the tests")
    if mode == "prompt":
        out["prompt"] = lab._text(r.get("prompt"), "prompt", 20_000).strip()
        if not out["prompt"]:
            raise lab.LabError("describe what the tests should check")
        out["tools"] = bool(out["tools"])
        out["network"] = bool(out["network"]) and out["tools"]
    elif mode == "template":
        out["template"] = lab.get(data_dir, "templates", str(r.get("template") or ""))
    else:
        out["templates"] = lab.templates(data_dir)
    return out
