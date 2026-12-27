"""Is this model file safe? Who made it, who packed it, and what a check of the file itself found.

A .gguf file is only numbers, words and one template: llama.cpp reads it as data and never starts it as a program (other
model formats, like pickle, can carry code; the app never takes those). So what can still be wrong is
  * it isn't really a GGUF, or its header is made to trip up the program that reads it   -> inspect()
  * its chat template tries things a template has no use for                             -> template_problems()
  * it isn't the file the publisher put up                                              -> SHA-256 against the source
  * a scanner knows it as bad                          -> Hugging Face's own scans, Windows Defender on this PC
No check proves that a file is harmless, and the page says so. Nothing is ever sent anywhere: Hugging Face is only asked
for what it already found, and Windows Defender looks at the file here without removing anything (-DisableRemediation).

Standard library only.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.parse
from pathlib import Path

import atomic

MAGIC = b"GGUF"
MAX_KEYS, MAX_TENSORS, MAX_TEXT = 100_000, 1_000_000, 64 << 20
SIZES = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}  # GGUF value types with a fixed size
TEXT, LIST = 8, 9
FORMATS = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}
OPEN_LICENSES = ("apache-2.0", "mit", "bsd-3-clause", "cc0-1.0")


class Broken(Exception):
    """What is wrong with the file, in words for the person."""


# ---------------------------------------------------------------------------- the file itself

class _Reader:
    def __init__(self, f, size: int):
        self.f, self.size, self.at = f, size, 0

    def take(self, n: int) -> bytes:
        if n < 0 or self.at + n > self.size:
            raise Broken("its header says it is longer than it really is")
        b = self.f.read(n)
        if len(b) != n:
            raise Broken("it ends in the middle of its header")
        self.at += n
        return b

    def skip(self, n: int) -> None:
        if n < 0 or self.at + n > self.size:
            raise Broken("its header says it is longer than it really is")
        self.f.seek(n, 1)
        self.at += n

    def num(self, fmt: str):
        return struct.unpack(fmt, self.take(struct.calcsize(fmt)))[0]

    def text(self, keep: bool = True) -> str:
        n = self.num("<Q")
        if n > MAX_TEXT:
            raise Broken("one of the texts in its header is impossibly long")
        if not keep:
            self.skip(n)
            return ""
        return self.take(n).decode("utf-8", "replace")

    def value(self, kind: int, keep: bool = True, depth: int = 0):
        if kind in SIZES:
            return self.num(FORMATS[kind])
        if kind == TEXT:
            return self.text(keep)
        if kind != LIST or depth > 2:
            raise Broken("its header holds a kind of value that doesn't exist")
        inner, count = self.num("<I"), self.num("<Q")
        if count > self.size:
            raise Broken("a list in its header is longer than the whole file")
        if inner in SIZES:
            self.skip(count * SIZES[inner])
            return None
        for _ in range(count):
            self.value(inner, False, depth + 1)
        return None


def inspect(path: Path) -> dict:
    """Read a GGUF header the careful way: every length is checked against the file before it is used. Returns
    {"arch", "name", "tensors", "templates": [...]}; raises Broken when the file isn't what it says it is."""
    size = path.stat().st_size
    with open(path, "rb") as f:
        r = _Reader(f, size)
        if size < 24 or r.take(4) != MAGIC:
            raise Broken("it isn't a GGUF model file")
        version, tensors, keys = r.num("<I"), r.num("<Q"), r.num("<Q")
        if version not in (2, 3):
            raise Broken(f"it says it is GGUF version {version}, which doesn't exist")
        if tensors > MAX_TENSORS or keys > MAX_KEYS:
            raise Broken("its header promises an impossible number of parts")
        meta: dict = {}
        for _ in range(keys):
            key = r.text()
            if len(key) > 65535:
                raise Broken("a name in its header is impossibly long")
            kind = r.num("<I")
            value = r.value(kind)
            if value is not None:
                meta[key] = value
        align = meta.get("general.alignment", 32)
        if not isinstance(align, int) or align < 1 or align > 1 << 20 or align & (align - 1):
            raise Broken("its parts are lined up in an impossible way")
        far = 0
        for _ in range(tensors):
            if len(r.text()) > 256:
                raise Broken("a part has an impossibly long name")
            dims = r.num("<I")
            if dims > 4:
                raise Broken("a part has more dimensions than llama.cpp knows")
            total = 1
            for _ in range(dims):
                total *= r.num("<Q")
            if total >= 1 << 60:
                raise Broken("a part is said to be impossibly big")
            r.num("<I")
            far = max(far, r.num("<Q"))
        start = (r.at + align - 1) // align * align
        if tensors and start + far > size:
            raise Broken("some of its parts lie past the end of the file")
    return {"arch": str(meta.get("general.architecture") or ""), "name": str(meta.get("general.name") or ""), "tensors": tensors,
            "templates": [v for k, v in meta.items() if k.startswith("tokenizer.chat_template") and isinstance(v, str)]}


# what no chat template needs: Python's insides (the known way out of a template), other files, programs
_ODD = [(re.compile(r"__\w+__|\battr\s*\(\s*['\"]_"), "reaches for Python's inner parts"),
        (re.compile(r"\{%-?\s*(?:include|import|from|extends)\b"), "loads other files"),
        (re.compile(r"\b(?:os|subprocess|sys|socket|builtins)\s*\.\s*\w+\s*\(|\b(?:popen|eval|exec)\s*\("), "tries to start something")]


def template_problems(templates: list[str]) -> list[str]:
    return sorted({why for t in templates for rx, why in _ODD if rx.search(t)})


# ---------------------------------------------------------------------------- scanners

def defender_path() -> Path | None:
    if os.name != "nt":
        return None
    p = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Windows Defender" / "MpCmdRun.exe"
    return p if p.is_file() else None


def defender(path: Path, timeout: float = 900) -> tuple[bool | None, str]:
    """(True = nothing found, False = a threat, None = no answer), words. Only looks: nothing is removed."""
    exe = defender_path()
    if not exe:
        return None, "Windows Defender isn't on this PC"
    try:
        r = subprocess.run([str(exe), "-Scan", "-ScanType", "3", "-File", str(path), "-DisableRemediation"],
                           capture_output=True, text=True, errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return None, "Windows Defender took too long, so there is no answer from it"
    except OSError as e:
        return None, f"Windows Defender couldn't be started ({e})"
    out = (r.stdout or "") + (r.stderr or "")
    if r.returncode == 0:
        return True, "Windows Defender found no threats"
    if re.search(r"found \d+ threat|threat\s*(?:information|:)", out, re.I):
        name = re.search(r"Threat\s*:\s*(\S+)", out)
        return False, "Windows Defender found a threat" + (f": {name.group(1)}" if name else "")
    return None, "Windows Defender gave no answer (another antivirus may be in charge here)"


def scan_result(info: dict | None, names: list[str] | None = None) -> tuple[bool | None, str]:
    """What Hugging Face's own scanners say about these files (all of the repo when `names` is None)."""
    s = (info or {}).get("scan")
    if not isinstance(s, dict):
        return None, "Hugging Face has no scan result for it"
    mine = {n.lower() for n in names or []}
    bad = []
    for x in s.get("filesWithIssues") or []:
        x = x if isinstance(x, dict) else {"path": str(x)}
        p = str(x.get("path") or "")
        if names is None or p.rsplit("/", 1)[-1].lower() in mine:
            bad.append((p, str(x.get("level") or "flagged")))
    if bad:
        return False, "Hugging Face's scanners flagged " + ", ".join(f"{p} ({lv})" for p, lv in bad[:3])
    if not s.get("scansDone"):
        return None, "Hugging Face hasn't finished scanning it"
    return True, "Hugging Face's malware scans found nothing"


# ---------------------------------------------------------------------------- who made it, who packed it

_cache: dict = {}
_lock = threading.Lock()


def _ask(ctl, path: str):
    key = ctl.HF + path
    with _lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < 1800:
        return hit[1]
    try:
        got = ctl.http_json(ctl.HF + path, timeout=20)
    except (urllib.error.URLError, OSError, ValueError):
        return None  # not kept: the next look asks again
    with _lock:
        if len(_cache) > 300:
            _cache.clear()
        _cache[key] = (time.time(), got)
    return got


def repo_info(ctl, repo: str) -> dict | None:
    """From Hugging Face's API: {"author", "base", "license", "arch", "scan", "tags"} or None when it can't be reached."""
    d = _ask(ctl, f"/api/models/{repo}?securityStatus=true")
    if not isinstance(d, dict) or not d.get("id", d.get("modelId")):
        return None
    card = d.get("cardData") if isinstance(d.get("cardData"), dict) else {}
    return {"author": str(d.get("author") or repo.split("/")[0]), "base": base_of(d.get("tags"), card), "tags": d.get("tags") or [],
            "license": str(card.get("license") or ""), "arch": str((d.get("gguf") or {}).get("architecture") or ""),
            "scan": d.get("securityRepoStatus")}


def base_of(tags, card: dict | None = None) -> str:
    """The model a packed copy was made from ('google/gemma-4-12B-it')."""
    b = (card or {}).get("base_model")
    b = b[0] if isinstance(b, list) and b else b
    if isinstance(b, str) and "/" in b:
        return b
    for t in tags or []:
        m = re.fullmatch(r"base_model:(?:\w+:)?([\w.-]+/[\w.-]+)", str(t))
        if m:
            return m.group(1)
    return ""


def verified(ctl, org: str) -> bool | None:
    d = _ask(ctl, f"/api/organizations/{urllib.parse.quote(org)}/overview")
    return bool(d.get("isVerified")) if isinstance(d, dict) and "isVerified" in d else None


# whose models carry this name, for a packed copy that doesn't say what it was made from
_FAMILIES = [("Qwen", r"qwen"), ("Google", r"gemma"), ("Meta", r"llama-?\d|muse-"), ("OpenAI", r"gpt-oss"), ("NVIDIA", r"nemotron"),
             ("Mistral", r"mi[nx]?istral|mistral|devstral|magistral"), ("Microsoft", r"\bphi-\d"), ("IBM", r"granite"),
             ("Liquid AI", r"\blfm\d"), ("DeepSeek", r"deepseek"), ("Z.ai", r"\bglm-"), ("Moonshot AI", r"\bkimi-")]


def origin(cat: dict, repo: str, base: str = "", checked: bool | None = None) -> dict:
    """{"vendor", "by", "trust": official | known | other, "verified", "changed"}. `vendor` made the model, `by` packed
    the file. A changed model ("abliterated", "uncensored") isn't the vendor's any more, whoever packed it."""
    vendors, packers = cat.get("vendors") or {}, cat.get("packers") or {}
    org = repo.split("/")[0]
    of = lambda o: next((v for v, orgs in vendors.items() if o.lower() in (x.lower() for x in orgs)), "")  # noqa: E731
    changed = bool(re.search(r"ablit|uncensor|heretic|unbound|liberat|merge|distill|finetune", repo + " " + base, re.I))
    own = of(org)
    family = next((v for v, rx in _FAMILIES if re.search(rx, repo.split("/")[-1], re.I)), "")
    vendor = own or of(base.split("/")[0]) or family or base.split("/")[0]
    pack = next((p for k, p in packers.items() if k.lower() == org.lower()), None)
    trust = "official" if own and not changed else "known" if pack and not changed else "other"
    return {"vendor": vendor, "by": own or (pack or {}).get("name") or org, "org": org, "trust": trust, "changed": changed,
            "verified": checked if checked is not None else bool((pack or {}).get("verified"))}


# ---------------------------------------------------------------------------- does the engine know this kind of model?

_archs: dict = {}


def engine_knows(ctl, cfg: dict, arch: str) -> bool | None:
    """Whether this PC's llama.cpp has this architecture's name in it. None when that can't be told."""
    if not arch or not re.fullmatch(r"[\w.-]{2,60}", arch):
        return None
    try:
        lib = Path(ctl.server_binary(cfg)).with_name("llama.dll")
        st = lib.stat()
    except Exception:  # noqa: BLE001  (Docker, no engine yet, another system)
        return None
    key = (str(lib), st.st_mtime, arch)
    if key not in _archs:
        _archs[key] = b"\0" + arch.encode() + b"\0" in lib.read_bytes()
    return _archs[key]


# ---------------------------------------------------------------------------- the whole check, and its record

RECORDS = "model-checks.json"


def records(data_dir: Path) -> dict:
    try:
        d = json.loads((Path(data_dir) / RECORDS).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _prints(files: list[Path]) -> dict:
    return {p.name: [p.stat().st_size, int(p.stat().st_mtime)] for p in files}


def record_for(recs: dict, name: str, files: list[Path]) -> dict | None:
    """The saved check, only while the files are still the ones that were checked."""
    r = recs.get(name)
    try:
        return r if r and r.get("files") == _prints(files) else None
    except OSError:
        return None


def check(ctl, cfg: dict, name: str, files: list[Path], *, cat: dict, hashed: bool = False, step=lambda **k: True) -> dict | None:
    """Look at a downloaded model from every side. `hashed`: its SHA-256 was already compared, right after the download.
    `step(text=, done=, total=)` reports progress and returns False to stop. Returns the record, or None (no files)."""
    files = [p for p in files if p.name.lower().endswith(".gguf")]
    if not files:
        return None
    model = cfg["models"][name]
    kind, ref = ctl.model_source(model)
    before = _prints(files)
    rows: list[dict] = []
    add = lambda what, ok, text: rows.append({"what": what, "ok": ok, "text": text})  # noqa: E731

    step(text="Reading how the file is built")
    templates, wrong, arch = [], [], ""
    for p in files:
        try:
            got = inspect(p)
            templates += got["templates"]
            arch = arch or got["arch"]
        except Broken as e:
            wrong.append(f"{p.name}: {e}")
        except OSError as e:
            wrong.append(f"{p.name} can't be read ({e.strerror or e})")
    add("format", not wrong, "; ".join(wrong) if wrong else "It is a real GGUF file: data only, nothing in it is run as a program")
    odd = template_problems(templates)
    add("template", not odd, f"Its chat template {' and '.join(odd)}, which no normal model needs" if odd
        else "Its chat template holds nothing unusual" if templates else "It has no chat template of its own")

    want: dict = {}
    if not hashed and kind in ("hf", "ollama"):
        step(text="Asking the source for its checksums")
        try:
            want = {f["name"]: f.get("sha256") for f in ctl.source_files(model)}
        except Exception:  # noqa: BLE001  (offline, or the repo is gone: said below)
            want = {}
    if hashed:
        add("source", True, "Byte for byte the file its publisher put up (SHA-256)")
    elif any(want.get(p.name) for p in files):
        bad, total, base = [], sum(p.stat().st_size for p in files), 0
        for p in files:
            if want.get(p.name):
                got = _sha(p, lambda n, b=base: step(text=f"Comparing {p.name} with the original", done=b + n, total=total), ctl.Stopped)
                if got != want[p.name].removeprefix("sha256:"):
                    bad.append(p.name)
            base += p.stat().st_size
        add("source", not bad, f"{', '.join(bad)} is not the file that is online now: it was changed, damaged or replaced by a newer one"
            if bad else "Byte for byte the file its publisher put up (SHA-256)")
    else:
        add("source", None, "The source gives no checksum to compare with" if kind == "url" else "Couldn't get the checksums from the source")

    if kind == "hf":
        info = repo_info(ctl, ref)
        add("scan", *scan_result(info, [p.name for p in files]))
        o = origin(cat, ref, (info or {}).get("base", ""), verified(ctl, ref.split("/")[0]) if info else None)
        add("publisher", True if o["trust"] != "other" else None, who_words(o))
    elif kind == "ollama":
        add("publisher", True if "/" not in ref else None, "From Ollama's own library" if "/" not in ref else "Put up by an Ollama user")
    else:
        add("publisher", None, "From a link: nobody vouches for it")

    answer = None
    for p in files:
        if step(text=f"Windows Defender looks at {p.name}") is False:
            raise ctl.Stopped("stopped")
        ok, words = defender(p)
        answer = (ok, words) if answer is None or ok is False or (ok is None and answer[0]) else answer
        if ok is False:
            break
    add("defender", *answer)
    bad = [r for r in rows if r["ok"] is False]
    # a different checksum alone is mostly a newer upload: a warning. The others mean: don't load it.
    level = "bad" if any(r["what"] != "source" for r in bad) else "note" if bad or any(r["ok"] is None for r in rows) else "ok"
    return {"at": time.time(), "level": level, "checks": rows, "arch": arch, "files": before}


def _sha(path: Path, tell, stopped) -> str:
    h, n = hashlib.sha256(), 0
    with open(path, "rb") as f:
        while chunk := f.read(8 << 20):
            h.update(chunk)
            n += len(chunk)
            if tell(n) is False:
                raise stopped("stopped")
    return h.hexdigest()


def who_words(o: dict) -> str:
    if o["changed"]:
        return f"A changed version by {o['by']}" + (f", not {o['vendor']}'s own" if o["vendor"] else "")
    if o["trust"] == "official":
        return f"{o['by']}'s own file"
    if o["trust"] == "known":
        return f"Packed by {o['by']}, a well-known packer" + (f", from {o['vendor']}'s model" if o["vendor"] else "")
    return f"Packed by {o['by']}, whom this app doesn't know" + (f", from {o['vendor']}'s model" if o["vendor"] else "")


def refusal(data_dir: Path, name: str, files: list[Path]) -> str:
    """Why this model must not be loaded, or "". Only what a check of these very files found, and nobody accepted."""
    r = record_for(records(data_dir), name, [p for p in files if p.name.lower().endswith(".gguf")])
    if not r or r.get("level") != "bad" or r.get("accepted"):
        return ""
    return (f"{name} isn't loaded: its safety check found a problem ("
            + "; ".join(x["text"] for x in r["checks"] if x["ok"] is False) + "). See Settings → Models.")


def save(data_dir: Path, name: str, rec: dict) -> None:
    path = Path(data_dir) / RECORDS
    with _lock:
        recs = records(data_dir)
        recs[name] = rec
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(recs, indent=1), encoding="utf-8")
        atomic.replace(tmp, path)
