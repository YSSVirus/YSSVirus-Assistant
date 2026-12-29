"""The Models page: what's installed and how big, a library to install from, looking up any link, removing.

Standard library only. Sources a model can come from (aictl.model_source): a Hugging Face repo + quant, an
Ollama library name (its registry API, the same one `ollama pull` reads), or one https link to a .gguf file
(public addresses only, every redirect too, and the file must start with the GGUF magic).

Removing deletes files only inside models_dir, only that model's own files (two entries can share a repo
folder), only after the person typed the model's name, never while it is loaded or downloading. Its config
section goes through config_edit.delete, which backs config.toml up first, so it can be downloaded again.
"""
from __future__ import annotations

import json
import re
import shutil
import urllib.error
import urllib.parse
from pathlib import Path

import config_edit
import models_safety
import pace

CATALOG_FILE = "models-catalog.json"
HF_LINK_HOSTS = ("huggingface.co", "www.huggingface.co", "hf.co")
OLLAMA_LINK_HOSTS = ("ollama.com", "www.ollama.com", "registry.ollama.ai")
SIDE_SUFFIXES = (".part", ".bad")
PREFERRED_QUANTS = ("UD-Q4_K_XL", "Q4_K_M", "Q4_K_XL", "MXFP4", "Q4_0", "IQ4_XS", "Q4_K_S", "Q5_K_M")  # the usual 4-bit picks


class ModelsError(Exception):
    """Shown to the person as is."""


# ---------------------------------------------------------------------------- the library

def load_catalog(root: Path) -> dict:
    try:
        data = json.loads((Path(root) / CATALOG_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"checked": None, "models": []}
    return {"checked": data.get("checked"), "about": data.get("about", ""),
            "vendors": data.get("vendors") or {}, "packers": data.get("packers") or {}, "picks": data.get("picks") or {},
            "models": [m for m in data.get("models") or [] if isinstance(m, dict) and m.get("id") and m.get("source")]}


# Kinds of AI model the library shows. Only "text" ones run in this app's engine and can be installed from the library;
# the others are listed so you can see them, with what runs them ("runs"): Voice installs its own, the rest need an engine.
KINDS = {"text": "Text and chat", "picture": "Pictures", "video": "Video", "speech": "Speech to text", "voice": "Voices",
         "embedding": "Search by meaning", "music": "Music", "3d": "3D"}


def kind(entry: dict) -> str:
    return entry.get("type") or "text"


def catalog_entry(root: Path, cid: str) -> dict:
    for m in load_catalog(root)["models"]:
        if m["id"] == cid:
            if kind(m) != "text":
                raise ModelsError(f"{m['name']} isn't a chat model, so it can't be installed here. {m.get('runs') or ''}".strip())
            return m
    raise ModelsError(f"there's no '{cid}' in the library")


# ---------------------------------------------------------------------------- will it run here?

def machine(ctl, cfg: dict) -> dict:
    """RAM, graphics memory and free disk, read from this PC (never guessed)."""
    ram, _ = ctl.ram_info()
    vram = None
    try:
        gpu = ctl.gpu_name() or ""
        m = re.search(r"(\d+)\s*MiB", gpu)
        vram = round(int(m.group(1)) / 1024, 1) if m else None
    except Exception:  # noqa: BLE001  (no NVIDIA tools: CPU only)
        gpu = ""
    mdir = ctl.dir_of(cfg, "models_dir")
    probe = mdir if mdir.exists() else Path(ctl.HOME)
    return {"ram_gb": round(ram * 2**30 / 1e9, 1) if ram else None,  # GB like file sizes, not GiB
            "vram_gb": vram, "gpu": gpu or None,
            "disk_free_gb": round(shutil.disk_usage(probe).free / 1e9, 1), "models_dir": str(mdir)}


def guess_shape(text: str) -> dict:
    """Mixture-of-experts and size from a name like 'Qwen4-35B-A3B' (only a hint; the library has real values)."""
    t = text or ""
    act = re.search(r"(?:^|[-_.])A(\d+(?:\.\d+)?)B(?:$|[-_.])", t, re.I)
    tot = re.search(r"(?:^|[-_.:])(\d+(?:\.\d+)?)B(?:$|[-_.])", t, re.I)
    return {"moe": bool(act or re.search(r"moe|\d+x\d+b", t, re.I)), "total_b": float(tot.group(1)) if tot else None,
            "active_b": float(act.group(1)) if act else None, "guessed": True}


def fit(size_gb: float | None, shape: dict, mach: dict, installed: bool = False, need_gb: float | None = None) -> dict:
    """How well a model of this size and shape runs here: {"level": good|ok|slow|tight|too_big|no_space|unknown,
    "reason"}. Rules: MoE with the experts in RAM runs well; dense models past ~14B are slow
    on a small graphics card; past ~90% of memory parts must stay on the SSD (slower: Qwen4 Q6, 51 GB, runs that
    way on a PC with 46 GB RAM and a 6 GB card); past ~130% it won't run. `need_gb`: what must really be in memory, when that
    is less than the file (Qwen4's lookup table stays on the SSD)."""
    ram, vram, disk = mach.get("ram_gb"), mach.get("vram_gb"), mach.get("disk_free_gb")
    if not size_gb:
        return {"level": "unknown", "reason": "size not known yet"}
    if not installed and disk is not None and size_gb > disk:
        return {"level": "no_space", "reason": f"needs {size_gb:.1f} GB of disk; {disk:.0f} GB free"}
    if not ram:
        return {"level": "unknown", "reason": "couldn't read this PC's memory"}
    size_gb = min(size_gb, need_gb or size_gb)
    if size_gb > ram * 1.3:
        return {"level": "too_big", "reason": f"about {size_gb:.0f} GB; this PC has {ram:.0f} GB of memory"}
    if size_gb > ram * 0.9:
        return {"level": "tight", "reason": f"about {size_gb:.0f} GB with {ram:.0f} GB of memory: runs only if parts stay "
                                            "on disk (slower), and other programs get squeezed"}
    if vram and size_gb <= vram - 1:
        return {"level": "good", "reason": "fits on the graphics card: fast"}
    total, active = shape.get("total_b"), shape.get("active_b")
    if shape.get("moe"):
        few = f" (~{active:g}B per word)" if active else ""
        return {"level": "good", "reason": f"mixture-of-experts{few}: experts stay in memory, runs at a usable speed"}
    if total and total > 14:
        return {"level": "slow", "reason": f"dense {total:g}B: every word uses all of it, much slower than the MoE models here"}
    return {"level": "ok", "reason": "small enough to run at a usable speed"}


def with_fit(entry: dict, mach: dict) -> dict:
    return {**entry, "fit": fit(entry.get("size_gb"), entry, mach, need_gb=entry.get("need_gb"))}


def origin_of(cat: dict, entry: dict) -> dict:
    """Vendor, who packed the file and whether that is the vendor itself, for a library entry (nothing is looked up)."""
    src = entry["source"]
    if src.get("ollama"):
        return {"vendor": entry.get("maker", ""), "by": "Ollama", "org": "ollama", "trust": "known", "changed": False, "verified": False}
    return {**models_safety.origin(cat, src["hf"]), "vendor": entry.get("maker", "")}


# ---------------------------------------------------------------------------- pick one for me

GOALS = {"everyday": "Everyday", "code": "Coding", "pictures": "Pictures", "quick": "Quick answers"}


def suits(entry: dict, mach: dict) -> bool:
    """Good enough here to be offered: runs at a usable speed and leaves room for Windows and the chat memory."""
    f = entry.get("fit") or with_fit(entry, mach)["fit"]
    if f["level"] not in ("good", "ok"):
        return False
    need, vram = entry.get("need_gb") or entry.get("size_gb") or 0, mach.get("vram_gb") or 0
    return bool(vram and need <= vram - 1) or need + pace.HEADROOM <= (mach.get("ram_gb") or 0)


def pick(cat: dict, mach: dict, goal: str = "everyday", rows=(), skip=(), lighter_than: float | None = None) -> dict | None:
    """The first model of this goal's list that suits this PC: a library entry with its fit, or None. "Quick" wants one that
    fits on the graphics card whole, when there is any. `rows`: the installed ones (their disk space is already used).
    `skip`: names of models it must not be; `lighter_than` GB: only ones that need clearly less than this."""
    by_id = {m["id"]: m for m in cat["models"]}
    found = []
    for cid in cat.get("picks", {}).get(goal) or []:
        e = by_id.get(cid)
        if not e:
            continue
        row = row_of(e, rows)
        have = bool(row and row["have"])
        need = e.get("need_gb") or e["size_gb"]
        e = {**e, "fit": fit(e["size_gb"], e, mach, installed=have, need_gb=e.get("need_gb")), "have": have,
             "listed_as": row["name"] if row else None, "loaded": bool(row and row["loaded"])}
        if suits(e, mach) and not (row and row["name"] in skip) and (lighter_than is None or need < lighter_than - 1):
            found.append(e)
    if goal == "quick":
        found.sort(key=lambda e: (e["fit"]["level"] != "good", e["fit"]["level"] != "good" and e["size_gb"] > 6.5))
    return found[0] if found else None


def row_of(entry: dict, rows) -> dict | None:
    """The [models.x] that is this library entry, the downloaded one first."""
    src = entry["source"]
    mine = [r for r in rows if (r["source"] == "hf" and src.get("hf") == r["ref"]
                                and (r.get("quant") or "").lower() == src.get("quant", "").lower())
            or (r["source"] == "ollama" and src.get("ollama") == r["ref"])]
    return next((r for r in mine if r["have"]), mine[0] if mine else None)


def entry_of(cat: dict, row: dict) -> dict | None:
    return next((e for e in cat["models"] if row_of(e, [row])), None)


def why_pick(e: dict, goal: str) -> str:
    """One sentence with only what is known: how it runs here, and that this app is built and tested with it."""
    text = e["fit"]["reason"][:1].upper() + e["fit"]["reason"][1:]
    return text + (". This app is built and tested with it" if e["id"].startswith("qwen4-35b") else "")


# ---------------------------------------------------------------------------- looking things up

def hf_search(ctl, q: str, limit: int = 30, cat: dict | None = None) -> list[dict]:
    """Hugging Face's public model search (an API meant for programs), GGUF repos only, most downloaded first."""
    q = (q or "").strip()
    if not q or len(q) > 100:
        raise ModelsError("type what to look for (at most 100 characters)")
    url = f"{ctl.HF}/api/models?" + urllib.parse.urlencode({"search": q, "filter": "gguf", "sort": "downloads",
                                                           "direction": "-1", "limit": int(limit)})
    try:
        rows = ctl.http_json(url, timeout=30)
    except urllib.error.HTTPError as e:
        raise ModelsError(f"Hugging Face said {e.code}") from e
    except (urllib.error.URLError, OSError) as e:
        raise ModelsError(f"can't reach Hugging Face: {getattr(e, 'reason', e)}") from e
    out = []
    for r in rows if isinstance(rows, list) else []:
        rid = str(r.get("id") or r.get("modelId") or "")
        if config_edit.REPO_RX.match(rid):
            base = models_safety.base_of(r.get("tags"))
            out.append({"repo": rid, "origin": models_safety.origin(cat or {}, rid, base), "base": base,
                        "license": next((str(t)[8:] for t in r.get("tags") or [] if str(t).startswith("license:")), ""),
                        "vision": "image-text-to-text" in (r.get("tags") or []) or r.get("pipeline_tag") in ("image-text-to-text", "any-to-any"),
                        "downloads": int(r.get("downloads") or 0), "likes": int(r.get("likes") or 0),
                        "updated": str(r.get("lastModified") or r.get("createdAt") or "")[:10], **guess_shape(rid)})
    return out


def kind_of(text: str) -> str:
    """'hf', 'ollama' or 'url' for whatever someone pasted."""
    s = (text or "").strip()
    if "://" in s:
        host = (urllib.parse.urlsplit(s).hostname or "").lower()
        if host in HF_LINK_HOSTS:
            return "hf"
        if host in OLLAMA_LINK_HOSTS:
            return "ollama"
        return "url"
    if s.lower().startswith("ollama:"):
        return "ollama"
    if config_edit.REPO_RX.match(s) and ":" not in s:
        return "hf"
    return "ollama"


def ollama_name(text: str) -> str:
    """'https://ollama.com/library/gemma4:12b', 'ollama:gemma4:12b' or 'gemma4:12b' -> 'gemma4:12b'."""
    s = (text or "").strip()
    if "://" in s:
        parts = [p for p in urllib.parse.urlsplit(s).path.split("/") if p]
        if parts[:1] == ["library"]:
            parts = parts[1:]
        if parts[:1] == ["v2"]:
            raise ModelsError("paste the model's page link (ollama.com/library/name) or name:tag")
        s = "/".join(parts[:2])
    elif s.lower().startswith("ollama:"):
        s = s[7:]
    if not config_edit.OLLAMA_RX.match(s):
        raise ModelsError("an Ollama model looks like name:tag, for example gemma4:12b")
    return s


def _name_from(text: str, taken) -> str:
    base = re.sub(r"[^a-z0-9.-]+", "-", text.lower()).strip("-.")[:36] or "model"
    base = base if config_edit.NAME_RX.match(base) else "model"
    n, cand = 2, base
    while cand in taken:
        cand = f"{base[:34]}-{n}"
        n += 1
    return cand


def look(ctl, cfg: dict, text: str, mach: dict) -> dict:
    """What a link / name offers, before installing: {"kind", ...source fields, "size_gb", "fit", "name"}."""
    kind = kind_of(text)
    taken = cfg.get("models") or {}
    if kind == "hf":
        try:
            info = config_edit.parse_hf_link(text)
        except config_edit.ConfigError as e:
            raise ModelsError(str(e)) from e
        try:
            tree = ctl.hf_tree({"repo": info["repo"]})
        except ctl.AiError as e:
            raise ModelsError(str(e)) from e
        quants = config_edit.quants_in_tree(tree)
        if not quants:
            raise ModelsError("that repository has no .gguf model files (llama.cpp needs GGUF)")
        shape = guess_shape(info["repo"])
        if not shape["moe"] or not shape["total_b"]:  # the file names often say more than the repo name
            more = guess_shape(quants[-1]["quant"])
            shape = {k: shape[k] or more[k] for k in shape}
        for q in quants:
            q["fit"] = fit(q["bytes"] / 1e9, shape, mach)
        pick = info.get("quant") or next((q["quant"] for want in PREFERRED_QUANTS for q in quants
                                          if q["label"].upper() == want), quants[len(quants) // 2]["quant"])
        sizes = {q["quant"]: q["bytes"] for q in quants}
        gb = round(sizes.get(pick, 0) / 1e9, 1) or None
        repo = models_safety.repo_info(ctl, info["repo"])
        cat = load_catalog(ctl.ROOT)
        o = models_safety.origin(cat, info["repo"], (repo or {}).get("base", ""),
                                 models_safety.verified(ctl, info["repo"].split("/")[0]) if repo else None)
        clean, words = models_safety.scan_result(repo)
        return {"kind": "hf", "origin": {**o, "words": models_safety.who_words(o)}, "scan": {"ok": clean, "text": words},
                "license": (repo or {}).get("license", ""), "arch": (repo or {}).get("arch", ""),
                "engine_knows": models_safety.engine_knows(ctl, cfg, (repo or {}).get("arch", "")), "repo": info["repo"], "quant": pick, "quants": quants,
                "mmproj": config_edit.mmproj_in_tree(tree), **shape, "size_gb": gb,
                "fit": fit(gb, shape, mach),
                "name": config_edit.suggest_name(info["repo"], pick, taken)}
    if kind == "ollama":
        ref = ollama_name(text)
        try:
            layers = ctl.ollama_manifest(ref).get("layers") or []
        except ctl.AiError as e:
            raise ModelsError(str(e)) from e
        size = {k: next((int(x.get("size") or 0) for x in layers if x.get("mediaType") == mt), 0)
                for k, mt in ctl.OLLAMA_LAYERS.items()}
        if not size["model"]:
            raise ModelsError(f"{ref} has no model file in the Ollama library")
        shape = guess_shape(ref.replace(":", "-"))
        gb = round(size["model"] / 1e9, 1)
        return {"kind": "ollama", "ollama": ref, "size_gb": gb, "vision": bool(size["projector"]),
                "vision_gb": round(size["projector"] / 1e9, 2) if size["projector"] else None,
                **shape, "fit": fit(gb, shape, mach), "name": _name_from(ref.replace(":", "-").replace("/", "-"), taken)}
    try:
        url = config_edit.clean_value("models", "url", (text or "").strip(), {})
    except config_edit.ConfigError as e:
        raise ModelsError(str(e)) from e
    try:
        files = ctl.url_files({"url": url})
    except ctl.AiError as e:
        raise ModelsError(str(e)) from e
    stem = Path(urllib.parse.urlsplit(url).path).stem
    shape = guess_shape(stem)
    gb = round((files[0]["size"] or 0) / 1e9, 1) or None
    return {"kind": "url", "url": url, "host": urllib.parse.urlsplit(url).hostname, "size_gb": gb, **shape,
            "fit": fit(gb, shape, mach), "name": _name_from(stem, taken)}


def model_values(found: dict, choice: dict) -> dict:
    """The [models.x] values for installing what look() found, with the person's choices (quant, vision...)."""
    kind = found.get("kind")
    if kind == "hf":
        quant = str(choice.get("quant") or found.get("quant") or "").strip()
        if not quant:
            raise ModelsError("pick which file (quant) to use")
        values = {"repo": found["repo"], "quant": quant}
        if choice.get("mmproj"):
            values["mmproj"] = str(choice["mmproj"])
    elif kind == "ollama":
        values = {"ollama": found["ollama"]}
        if choice.get("vision"):
            values["mmproj"] = "projector"
    elif kind == "url":
        values = {"url": found["url"]}
    else:
        raise ModelsError("look the model up first")
    values["context"] = int(choice.get("context") or 8192)
    values["gpu_layers"] = int(choice.get("gpu_layers") if choice.get("gpu_layers") not in (None, "") else 99)
    if choice.get("cpu_moe") if "cpu_moe" in choice else found.get("moe"):
        values["cpu_moe"] = True
    if choice.get("note"):
        values["note"] = str(choice["note"])[:500]
    return values


# ---------------------------------------------------------------------------- what's on disk

def _inside(base: Path, p: Path) -> bool:
    try:
        p.resolve().relative_to(base.resolve())
        return True
    except (ValueError, OSError):
        return False


def own_files(ctl, cfg: dict, model: dict) -> list[Path]:
    """This model's files on disk (with its .part / .bad leftovers), never another model's."""
    try:
        d = ctl.model_dir(cfg, model)
    except ctl.AiError:
        return []
    if not d.is_dir():
        return []
    kind, _ = ctl.model_source(model)
    out = []
    for p in sorted(d.rglob("*")):
        if not p.is_file():
            continue
        name = re.sub(r"\.(part|bad\d*)$", "", p.name)  # SIDE_SUFFIXES; .bad2, .bad3 ... when kept again
        if not name.lower().endswith(".gguf"):
            continue
        low = name.lower()
        if kind != "hf":
            mine = name == "model.gguf" or (name == "mmproj.gguf" and bool(model.get("mmproj")))
        elif "mmproj" in low:
            mine = bool(model.get("mmproj")) and str(model["mmproj"]).lower() in low
        else:
            mine = str(model.get("quant") or "\0").lower() in low
        if mine:
            out.append(p)
    return out


def _size(paths) -> int:
    total = 0
    for p in paths:
        try:
            total += p.stat().st_size
        except OSError:
            pass
    return total


def loaded_model(ctl, cfg: dict) -> str | None:
    st = ctl.read_state()
    prof = st.get("profile") if st.get("engine") else None
    return (cfg.get("profiles") or {}).get(prof, {}).get("model") if prof else None


def installed(ctl, cfg: dict, downloading: str | None = None) -> dict:
    """Every [models.x] with its files and size, plus files under models_dir that no model uses (orphans)."""
    base = ctl.dir_of(cfg, "models_dir")
    loaded = loaded_model(ctl, cfg)
    claimed: set[Path] = set()
    rows = []
    for name, m in (cfg.get("models") or {}).items():
        files = own_files(ctl, cfg, m)
        claimed.update(p.resolve() for p in files)
        try:
            src, ref = ctl.model_source(m)
            label, folder = ctl.source_label(m), str(ctl.model_dir(cfg, m))
        except ctl.AiError:
            src, ref, label, folder = "?", "", "no source", ""
        have = ctl.local_model_file(cfg, m) is not None if src != "?" else False
        vision_ok = not m.get("mmproj") or (have and ctl.local_model_file(cfg, m, True) is not None)
        rows.append({"name": name, "source": src, "ref": ref, "label": label, "quant": m.get("quant"),
                     "mmproj": m.get("mmproj"), "note": m.get("note", ""), "context": m.get("context"),
                     "have": have and vision_ok, "partial": any(p.name.endswith(".part") for p in files),
                     "bytes": _size(files), "files": [p.name for p in files], "folder": folder,
                     "profiles": sorted(p for p, v in (cfg.get("profiles") or {}).items() if v.get("model") == name),
                     "loaded": name == loaded, "downloading": name == downloading})
    orphans = []
    if base.is_dir():
        for top in sorted(base.iterdir()):
            if top.is_file():
                if top.resolve() not in claimed:
                    orphans.append({"path": top.name, "bytes": _size([top]), "folder": False})
                continue
            if not top.is_dir():
                continue
            files = [p for p in top.rglob("*") if p.is_file()]
            mine = [p for p in files if p.resolve() in claimed]
            if not mine:
                orphans.append({"path": top.name, "bytes": _size(files), "folder": True, "files": len(files)})
            else:
                for p in files:
                    if p.resolve() not in claimed:
                        orphans.append({"path": p.relative_to(base).as_posix(), "bytes": _size([p]), "folder": False})
    return {"models": rows, "orphans": orphans, "loaded": loaded}


# ---------------------------------------------------------------------------- removing

def remove_model(ctl, cfg: dict, data_dir: Path, name: str, confirm: str, *, downloading: str | None = None) -> dict:
    """Delete one model's own files and its config section (backed up first). `confirm` must be its name."""
    models = cfg.get("models") or {}
    if name not in models:
        raise ModelsError(f"there's no model called '{name}'")
    if confirm != name:
        raise ModelsError(f"type the model's name ({name}) to confirm")
    if name == loaded_model(ctl, cfg):
        raise ModelsError("this model is loaded right now: load another one or free the memory first")
    if name == downloading:
        raise ModelsError("this model is downloading: stop the download first")
    users = sorted(p for p, v in (cfg.get("profiles") or {}).items() if v.get("model") == name)
    if users:
        raise ModelsError(f"profiles use this model: {', '.join(users)}. Point them at another model first.")
    base = ctl.dir_of(cfg, "models_dir")
    others = {p.resolve() for o, m in models.items() if o != name for p in own_files(ctl, cfg, m)}
    files = [p for p in own_files(ctl, cfg, models[name]) if p.resolve() not in others]
    for p in files:
        if not _inside(base, p):
            raise ModelsError(f"{p} isn't inside the models folder; nothing was deleted")
    try:
        backup = config_edit.delete(Path(cfg["_path"]), data_dir, "models", name)["backup"]
    except config_edit.ConfigError as e:
        raise ModelsError(str(e)) from e
    freed, failed = 0, []
    for p in files:
        try:
            n = p.stat().st_size
            p.unlink()
            freed += n
        except OSError:
            failed.append(p.name)
    try:
        d = ctl.model_dir(cfg, models[name])
        for sub in sorted((x for x in d.rglob("*") if x.is_dir()), key=lambda x: -len(x.parts)):
            if _inside(base, sub) and not any(sub.iterdir()):
                sub.rmdir()
        if d.is_dir() and _inside(base, d) and d.resolve() != base.resolve() and not any(d.iterdir()):
            d.rmdir()
    except (OSError, ctl.AiError):
        pass
    return {"backup": backup, "freed": freed, "files": [p.name for p in files], "failed": failed}


def remove_orphan(ctl, cfg: dict, rel: str, confirm: str) -> dict:
    """Delete a file or folder under models_dir that no model uses. `confirm` must be its last path part."""
    base = ctl.dir_of(cfg, "models_dir")
    rel = (rel or "").replace("\\", "/").strip("/")
    if not rel or ".." in rel.split("/") or ":" in rel:
        raise ModelsError("pick something from the list")
    left = {o["path"]: o for o in installed(ctl, cfg)["orphans"]}
    if rel not in left:
        raise ModelsError("that isn't an unused file in the models folder (any more)")
    target = base / rel
    if confirm != target.name:
        raise ModelsError(f"type its name ({target.name}) to confirm")
    if not _inside(base, target) or target.resolve() == base.resolve():
        raise ModelsError("that isn't inside the models folder; nothing was deleted")
    freed = left[rel]["bytes"]
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    return {"freed": freed, "path": rel}
