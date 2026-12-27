"""How much of the PC the model may use: graphics memory, chat memory, CPU threads, cores, priority, idle time.

"As now" (no [resources] in config.toml) is today's behaviour: the engine's command, priority and cores are left
exactly as they are. Any other choice is a profile of settings:

  gpu       model = as the model is set up · fill = as many layers as fit · layers = a number · none = no GPU
  layers    how many (expert) layers go on the GPU, with gpu = "layers"
  free_gb   graphics memory to keep free, with gpu = "fill"
  context   chat memory in tokens, 0 = the model's own
  memory    where the chat memory is kept: card = beside the model on the graphics card · small = there too, stored in
            8 bits, so about twice as much fits · ram = in normal memory (much slower, but there is far more of it)
  threads   CPU threads, 0 = as set in [engine]
  cores     logical processors the engine may use, 0 = all
  priority  low, below, normal, high
  idle      free the model after this many minutes without use, 0 = never, -1 = the server's own setting

gpu, layers, free_gb, context, memory and threads are part of the engine's command (a change reloads the model); cores,
priority and idle change at once. A mixture-of-experts model keeps its attention layers on the GPU and moves whole
layers of experts; other models move whole layers.

Fill: Windows doesn't refuse too much graphics memory, it silently spills into normal memory and everything gets
slow. So the number of layers is worked out from the model file and the free memory, and after the load nvidia-smi
is asked what is really left; too little: a few layers fewer, loaded again. What the model needs besides those
layers is only guessed the first time; then it is measured and remembered (.run/gpu-fit.json).

The engine's own --fit isn't used: b13132 refuses as soon as -ngl or -ot is given, and Qwen4 needs -ot.

Standard library only. aictl.ensure_engine drives this; the gateway decides when.
"""
from __future__ import annotations

import contextlib
import ctypes
import json
import os
import re
import struct
import subprocess
import time
from pathlib import Path

import atomic

IS_WIN = os.name == "nt"
AS_NOW, AUTO = "as-now", "auto"
PRIORITIES = ("low", "below", "normal", "high")
GPU_MODES = ("model", "fill", "layers", "none")
MEMORY = ("card", "small", "ram")
DEFAULTS = {"gpu": "model", "layers": 0, "free_gb": 0.5, "context": 0, "memory": "card", "threads": 0, "cores": 0,
            "priority": "normal", "idle": -1}
BUILTIN = ("fit", "full", "balanced", "light", "large", "huge")
LABELS = {AS_NOW: "As now", "fit": "Fit this PC", "full": "Full", "balanced": "Balanced", "light": "Light",
          "large": "Large context", "huge": "Huge context (slow)", AUTO: "Auto"}
AUTO_DEFAULTS = {"away": "full", "using": "light", "away_minutes": 10, "games": True}
RESERVED = (AS_NOW, AUTO, "active", *AUTO_DEFAULTS)
MAX_OWN = 20
NAME_RX = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
MB = 2**20
LARGE, HUGE = 131072, 262144  # chat memory of "Large context" and "Huge context"
SMALL_KV = 0.54        # 8-bit chat memory takes this share of the usual 16-bit one
LOW_RAM_GB = 1.5       # less normal memory left than this after loading: the person is told
FIRST_GUESS_MB = 700   # work buffers; only used until the first load has been measured
MAX_LOADS = 6          # after this many loads a fill settles for what is known to fit
LAST_LOAD = MAX_LOADS + 3  # and here it ends, whatever happens


class ResourceError(ValueError):
    """A value that can't be used; the message is for the person."""


class GaveUp(Exception):
    """The load was stopped on purpose: don't try again."""


def cpu_count() -> int:
    return os.cpu_count() or 1


def builtin(name: str) -> dict | None:
    """The settings a ready-made profile starts with (None = no such profile)."""
    n = cpu_count()
    return {"fit": {**DEFAULTS, "gpu": "fill", "free_gb": 0.25},
            "full": {**DEFAULTS, "gpu": "fill", "free_gb": 0.3},
            "balanced": {**DEFAULTS, "gpu": "fill", "free_gb": 1.0, "cores": max(1, n * 3 // 4), "priority": "below"},
            "light": {**DEFAULTS, "gpu": "fill", "free_gb": 2.5, "cores": max(1, n // 2), "priority": "low"},
            "large": {**DEFAULTS, "gpu": "fill", "free_gb": 0.3, "context": LARGE, "memory": "small"},
            "huge": {**DEFAULTS, "gpu": "fill", "free_gb": 0.15, "context": HUGE, "memory": "ram"}}.get(name)


# ---------------------------------------------------------------------------- values

def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _whole(v, lo: int, hi: int, what: str) -> int:
    if not _number(v) or not lo <= v <= hi or v != int(v):
        raise ResourceError(f"{what} must be a whole number from {lo} to {hi}")
    return int(v)


def clean_value(key: str, v):
    """One setting, checked. Raises ResourceError with what is allowed."""
    if key == "gpu":
        if v not in GPU_MODES:
            raise ResourceError(f"gpu must be one of: {', '.join(GPU_MODES)}")
        return v
    if key == "memory":
        if v not in MEMORY:
            raise ResourceError(f"memory must be one of: {', '.join(MEMORY)}")
        return v
    if key == "priority":
        if v not in PRIORITIES:
            raise ResourceError(f"priority must be one of: {', '.join(PRIORITIES)}")
        return v
    if key == "layers":
        return _whole(v, 0, 999, "layers on the graphics card")
    if key == "free_gb":
        if not _number(v) or not 0 <= v <= 6:
            raise ResourceError("graphics memory to keep free must be from 0 to 6 GB")
        return round(float(v), 2)
    if key == "context":
        return 0 if _number(v) and v == 0 else _whole(v, 2048, 1048576, "chat memory (0 = the model's own)")
    if key == "threads":
        return _whole(v, 0, cpu_count(), "CPU threads (0 = as set for the engine)")
    if key == "cores":
        return _whole(v, 0, cpu_count(), "CPU cores (0 = all)")
    if key == "idle":
        if not _number(v) or not (v == -1 or 0 <= v <= 1440):
            raise ResourceError("idle minutes must be from 0 (never) to 1440, or -1 for the server's own setting")
        return int(v) if v == int(v) else float(v)
    raise ResourceError(f"there is no setting called '{key}'")


def clean(values: dict) -> dict:
    if not isinstance(values, dict):
        raise ResourceError("the settings must be an object")
    return {k: clean_value(k, v) for k, v in values.items()}


def section(cfg: dict) -> dict:
    s = cfg.get("resources")
    return s if isinstance(s, dict) else {}


def names(sec: dict) -> list[str]:
    """Every profile that can be chosen: the ready-made ones, then the owner's."""
    return [*BUILTIN, *(n for n, v in sec.items() if isinstance(v, dict) and n not in BUILTIN)]


def settings(sec: dict, name: str) -> dict | None:
    """A profile's full settings; None for As now. A value broken by hand counts as not set."""
    if name == AS_NOW:
        return None
    if name not in names(sec):
        raise ResourceError(f"there is no resource profile called '{name}'")
    out = builtin(name) or dict(DEFAULTS)
    for k, v in (sec.get(name) or {}).items():
        if k in DEFAULTS:
            try:
                out[k] = clean_value(k, v)
            except ResourceError:
                pass
    return out


def label(sec: dict, name: str) -> str:
    own = sec.get(name)
    return LABELS.get(name) or (str(own.get("label") or name) if isinstance(own, dict) else name)


def auto_settings(sec: dict) -> dict:
    out = {k: sec.get(k, v) for k, v in AUTO_DEFAULTS.items()}
    for k in ("away", "using"):
        if out[k] != AS_NOW and out[k] not in names(sec):
            out[k] = AUTO_DEFAULTS[k]
    if not _number(out["away_minutes"]) or not 1 <= out["away_minutes"] <= 240:
        out["away_minutes"] = AUTO_DEFAULTS["away_minutes"]
    out["games"] = bool(out["games"])
    return out


def active(sec: dict) -> str:
    a = sec.get("active", AS_NOW)
    return a if a in (AS_NOW, AUTO) or a in names(sec) else AS_NOW


def frozen(sec: dict, name: str) -> dict:
    return {"name": name, "label": label(sec, name), "settings": settings(sec, name)}


def current(cfg: dict, state: dict | None = None) -> dict:
    """What the engine is to be loaded with: {"name", "label", "settings" (None = As now)}.
    cfg["_resources"] (a Lab variant's frozen choice) comes first; with Auto, its last pick (kept in state.json)."""
    if cfg.get("_resources") is not None:
        return cfg["_resources"]
    sec = section(cfg)
    name = active(sec)
    if name == AUTO:
        name = (state or {}).get("resources_auto")
        if name != AS_NOW and name not in names(sec):
            name = auto_settings(sec)["using"]
    return frozen(sec, name)


def resolve(cfg: dict, choice, state: dict | None = None) -> dict:
    """A Lab variant's choice, frozen to exact values. choice: "" or "active" = what is active now, a profile's name
    (or "as-now"), or an object with settings of its own. Returns {"name", "label", "settings"}: give that to the
    Lab's engine link (or as cfg["_resources"] to aictl.ensure_engine)."""
    sec = section(cfg)
    if choice in (None, "", "active"):
        return current({k: v for k, v in cfg.items() if k != "_resources"}, state)
    if isinstance(choice, dict):
        return {"name": "custom", "label": "Own values", "settings": {**DEFAULTS, **clean(choice)}}
    if choice != AS_NOW and choice not in names(sec):
        raise ResourceError(f"there is no resource profile called '{choice}'")
    return frozen(sec, choice)


# ---------------------------------------------------------------------------- changing [resources] (pure)

def _title(sec: dict, text, name: str | None = None) -> str:
    title = " ".join(str(text or "").split())[:40]
    if not title:
        raise ResourceError("the profile needs a name")
    if any(label(sec, n).lower() == title.lower() for n in (AS_NOW, AUTO, *names(sec)) if n != name):
        raise ResourceError(f"a profile called '{title}' already exists")
    return title


def changed(sec: dict, data: dict) -> tuple[dict, str | None]:
    """The [resources] section after one request from the app or the command line, and the profile it was about.
    {"do": "use", "name"} · {"do": "new", "label", "values"} · {"do": "save", "name", "values"} (null = back to its
    default) · {"do": "rename", "name", "label"} · {"do": "delete", "name"} · {"do": "reset", "name"} ·
    {"do": "auto", "away"?, "using"?, "away_minutes"?, "games"?}. "use": true with new or save also chooses it."""
    out = {k: dict(v) if isinstance(v, dict) else v for k, v in sec.items()}
    do, name, known = data.get("do"), data.get("name"), names(sec)
    if do == "auto":
        for k in ("away", "using"):
            if k in data:
                if data[k] != AS_NOW and data[k] not in known:
                    raise ResourceError(f"there is no resource profile called '{data[k]}'")
                out[k] = data[k]
        if "away_minutes" in data:
            out["away_minutes"] = _whole(data["away_minutes"], 1, 240, "minutes without input")
        if "games" in data:
            if not isinstance(data["games"], bool):
                raise ResourceError("games must be true or false")
            out["games"] = data["games"]
        return out, None
    if do == "new":
        title = _title(sec, data.get("label"))
        base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:36] or "own"
        name, n = base, 2
        while name in known or name in RESERVED or name in sec:
            name, n = f"{base}-{n}", n + 1
        if len(known) - len(BUILTIN) >= MAX_OWN:
            raise ResourceError(f"at most {MAX_OWN} own profiles")
        out[name] = {"label": title}
    elif name not in known and not (do == "use" and name in (AS_NOW, AUTO)):
        raise ResourceError(f"there is no resource profile called '{name}'")
    if do == "use":
        out["active"] = name
    elif do in ("new", "save"):
        vals = data.get("values")
        if not isinstance(vals, dict):
            raise ResourceError("the settings must be an object")
        cur, base = dict(out.get(name) or {}), builtin(name) or DEFAULTS
        for k, v in vals.items():
            if v is not None or k not in DEFAULTS:
                v = clean_value(k, v)
            if v is None or v == base[k]:
                cur.pop(k, None)   # config.toml holds only what differs from the default
            else:
                cur[k] = v
        if cur:
            out[name] = cur
        else:
            out.pop(name, None)
        if data.get("use") is True:
            out["active"] = name
    elif do == "reset":
        if name in BUILTIN:
            out.pop(name, None)
        else:
            out[name] = {"label": label(sec, name)}
    elif do in ("rename", "delete"):
        if name in BUILTIN:
            raise ResourceError("the ready-made profiles can be changed and reset, not renamed or deleted")
        if do == "rename":
            out[name]["label"] = _title(sec, data.get("label"), name)
        else:
            a = auto_settings(sec)
            if active(sec) == name:
                raise ResourceError("this profile is in use; choose another one first")
            if name in (a["away"], a["using"]):
                raise ResourceError("Auto uses this profile; choose another one there first")
            out.pop(name)
    else:
        raise ResourceError("unknown resources request")
    return out, name


# ---------------------------------------------------------------------------- the engine's command

GPU_FLAGS = {"-ngl": 1, "--gpu-layers": 1, "--n-gpu-layers": 1, "-cmoe": 0, "--cpu-moe": 0,
             "-ncmoe": 1, "--n-cpu-moe": 1}
CTX_FLAGS = {"-c": 1, "--ctx-size": 1}
KV_FLAGS = {"-kvo": 0, "--kv-offload": 0, "-nkvo": 0, "--no-kv-offload": 0}
KV_TYPE_FLAGS = {"-ctk": 1, "--cache-type-k": 1, "-ctv": 1, "--cache-type-v": 1}
THREAD_FLAGS = {"-t": 1, "--threads": 1}
OT_FLAGS = ("-ot", "--override-tensor")


def value_of(args: list[str], flags) -> str | None:
    """The value that counts (the last one) of a flag with a value."""
    out = None
    for i, a in enumerate(args[:-1]):
        if a in flags:
            out = args[i + 1]
    return out


def _without(args: list[str], flags: dict) -> list[str]:
    out, i = [], 0
    while i < len(args):
        if args[i] in flags:
            i += 1 + flags[args[i]]
        else:
            out.append(args[i])
            i += 1
    return out


def _without_expert_overrides(args: list[str]) -> list[str]:
    """Drop "-ot ...exps...=CPU" parts: they would keep every expert layer in normal memory."""
    out, i = [], 0
    while i < len(args):
        if args[i] in OT_FLAGS and i + 1 < len(args):
            keep = [p for p in args[i + 1].split(",") if "exps" not in p]
            if keep:
                out += [args[i], ",".join(keep)]
            i += 2
        else:
            out.append(args[i])
            i += 1
    return out


def threads_for(s: dict, args: list[str]) -> int:
    """Threads to ask for, 0 = leave the command as it is. More threads than cores would only wait for each other."""
    have = s["threads"] or int(value_of(args, THREAD_FLAGS) or 0)
    if s["cores"] and (have or max(1, cpu_count() // 2)) > s["cores"]:
        return s["cores"]
    return s["threads"]


def merge(args: list[str], s: dict | None, shape: dict | None = None, on_gpu: int | None = None,
          has=lambda flag: True) -> list[str]:
    """Today's command with these settings in it. Each flag replaced is taken out everywhere first, so none is
    there twice (a model's extra_args may name it too). `on_gpu`: the number of layers fill settled on; a fill
    without it (no graphics card to ask, or a model file that can't be read) leaves the GPU part as it was."""
    if s is None:
        return args
    out = list(args)
    if s["context"]:
        most = (shape or {}).get("trained") or s["context"]  # beyond what it was trained for, a model writes nonsense
        out = _without(out, CTX_FLAGS) + ["-c", str(min(s["context"], most))]
    if s.get("memory") == "ram":
        if not has("--no-kv-offload"):
            raise ResourceError("this engine can't keep the chat memory in normal memory (it has no --no-kv-offload); update it")
        out = _without(out, KV_FLAGS) + ["--no-kv-offload"]
    elif s.get("memory") == "small":
        if not has("--cache-type-k"):
            raise ResourceError("this engine can't store the chat memory in 8 bits (it has no --cache-type-k); update it")
        out = _without(out, KV_TYPE_FLAGS) + ["--cache-type-k", "q8_0", "--cache-type-v", "q8_0"]
    if t := threads_for(s, args):
        out = _without(out, THREAD_FLAGS) + ["-t", str(t)]
    if s["gpu"] == "none":
        out = _without(out, GPU_FLAGS) + ["-ngl", "0"]
    elif s["gpu"] == "layers" or (s["gpu"] == "fill" and on_gpu is not None):
        if not shape:
            raise ResourceError("the model file's layers couldn't be read, so a number of layers can't be set")
        total = len(shape["layers"])
        n = min(s["layers"] if s["gpu"] == "layers" else on_gpu, total)
        out = _without(out, GPU_FLAGS)
        if shape["moe"]:
            out = _without_expert_overrides(out) + ["-ngl", "99"]
            if n < total:
                if not has("--n-cpu-moe"):
                    raise ResourceError("this engine can't split expert layers (it has no --n-cpu-moe); update it")
                out += ["--n-cpu-moe", str(total - n)]  # the first ones stay in normal memory
        else:
            out += ["-ngl", str(n)]
    return out


def request(args: list[str], s: dict | None, shape: dict | None = None, has=lambda flag: True) -> list[str]:
    """What is asked for, to compare with what the running engine was asked for. For every setting except fill this
    is the command itself; for fill it holds the wish (keep N MB free): how many layers fit depends on the moment."""
    if s is not None and s["gpu"] == "fill" and shape:
        return [*merge(args, s, shape, has=has), "fill", str(round(s["free_gb"] * 1024))]
    return merge(args, s, shape, has=has)


# ---------------------------------------------------------------------------- the model file

_FMT = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}
_shapes: dict[tuple, dict | None] = {}


def _gguf(path: Path) -> tuple[dict, dict]:
    """(metadata, {tensor name: bytes}) of one GGUF file, from its header only."""
    with open(path, "rb") as f:
        def num(t):
            fmt = "<" + _FMT[t]
            return struct.unpack(fmt, f.read(struct.calcsize(fmt)))[0]

        def text():
            n = num(10)
            if n > 2**24:
                raise ValueError("bad string")
            return f.read(n).decode("utf-8", "replace")

        def value(t):
            if t == 8:
                return text()
            if t != 9:
                return num(t)
            of, n = num(4), num(10)
            if n > 10**8:
                raise ValueError("bad list")
            if of == 8:
                for _ in range(n):
                    f.seek(num(10), 1)
                return None
            size = struct.calcsize("<" + _FMT[of])
            if n > 4096:
                f.seek(size * n, 1)
                return None
            return list(struct.unpack(f"<{n}{_FMT[of]}", f.read(size * n)))

        if f.read(4) != b"GGUF":
            raise ValueError("not a GGUF file")
        num(4)
        tensors, keys = num(10), num(10)
        if tensors > 10**6 or keys > 10**6:
            raise ValueError("bad header")
        meta = {}
        for _ in range(keys):
            k = text()
            meta[k] = value(num(4))
        at = []
        for _ in range(tensors):
            n = text()
            for _ in range(num(4)):
                num(10)
            num(4)
            at.append((num(10), n))
        align = meta.get("general.alignment") or 32
        start = (f.tell() + align - 1) // align * align
    at.sort()
    end = Path(path).stat().st_size - start
    return meta, {n: max(0, (at[i + 1][0] if i + 1 < len(at) else end) - off) for i, (off, n) in enumerate(at)}


def shape(path: Path) -> dict | None:
    """{"moe", "layers": [bytes that move with each layer], "rest": {tensor: bytes}, "kv": chat memory in bytes per
    token (a guess), "file"} of a model, all its parts together; None when the file can't be read."""
    path = Path(path)
    try:
        st = path.stat()
        key = (str(path), st.st_size, st.st_mtime_ns)
        if key in _shapes:
            return _shapes[key]
        m = re.search(r"-(\d{5})-of-(\d{5})\.gguf$", path.name, re.I)
        parts = [path.with_name(f"{path.name[:m.start()]}-{i:05d}-of-{m[2]}{path.name[-5:]}")
                 for i in range(1, int(m[2]) + 1)] if m else [path]
        meta, sizes = {}, {}
        for p in parts:
            a, b = _gguf(p)
            meta = {**a, **meta}
            sizes.update(b)
    except (OSError, ValueError, KeyError, struct.error, MemoryError):
        return None
    arch = meta.get("general.architecture") or ""

    def g(k, d=0):
        v = meta.get(f"{arch}.{k}")
        return d if v is None else v
    moe = any("_exps" in n for n in sizes)
    layers: dict[int, int] = {}
    rest = {}
    for n, b in sizes.items():
        bl = re.match(r"blk\.(\d+)\.", n)
        if bl and (not moe or "_exps" in n):
            layers[int(bl[1])] = layers.get(int(bl[1]), 0) + b
        else:
            rest[n] = b
    out = None
    if layers:
        count = max(int(g("block_count") or 0), max(layers) + 1)
        heads, all_heads = g("attention.head_count_kv") or g("attention.head_count"), g("attention.head_count")
        width = g("attention.key_length") or \
            g("embedding_length") // max(1, all_heads if isinstance(all_heads, int) else 1)
        recurrent = g("attention.recurrent_layers", None)  # hybrid models: these keep no chat memory
        attention = count - sum(1 for x in recurrent if x) if isinstance(recurrent, list) else count
        total_heads = sum(heads) if isinstance(heads, list) else heads * attention
        out = {"moe": moe, "layers": [layers.get(i, 0) for i in range(count)], "rest": rest,
               "kv": 2 * 2 * width * total_heads, "trained": int(g("context_length") or 0), "file": f"{path.name}:{st.st_size}"}
    _shapes[key] = out
    return out


# ---------------------------------------------------------------------------- how many layers fit

def count_that_fits(layers: list[int], room: int) -> int:
    """How many layers fit into `room` bytes. The last layers go on the GPU first, as the engine does it."""
    n = 0
    for b in reversed(layers):
        if b > room:
            break
        room -= b
        n += 1
    return n


def _in_ram(args: list[str]) -> bool:
    return any(a in ("-nkvo", "--no-kv-offload") for a in args)


def _kv(shape_: dict, args: list[str]) -> float:
    """Graphics memory in bytes that one token of chat memory takes with this command."""
    return 0 if _in_ram(args) else shape_["kv"] * (SMALL_KV if value_of(args, ("--cache-type-k", "-ctk")) == "q8_0" else 1)


def _moved(shape_: dict, ctx: int, kv: float | None = None) -> list[int]:
    """What each layer takes on the GPU: in a dense model its share of the chat memory moves with it."""
    if shape_["moe"]:
        return shape_["layers"]
    n = len(shape_["layers"])
    kv = shape_["kv"] if kv is None else kv
    return [int(b + kv * ctx // n) for b in shape_["layers"]]


def guess_base(shape_: dict, args: list[str], ctx: int) -> int:
    """Graphics memory needed besides the layers that move, before it was ever measured."""
    held = [p.rsplit("=", 1)[0] for i, a in enumerate(args[:-1]) if a in OT_FLAGS
            for p in args[i + 1].split(",") if p.upper().endswith("=CPU")]

    def in_ram(name):
        if name.startswith("token_embd"):
            return True
        for rx in held:
            try:
                if re.search(rx, name):
                    return True
            except re.error:
                pass
        return False
    fixed = sum(b for n, b in shape_["rest"].items() if not in_ram(n))
    return fixed + (int(_kv(shape_, args) * ctx) if shape_["moe"] else 0) + FIRST_GUESS_MB * MB


def smaller_context(ctx: int, kv: int, missing: int) -> int | None:
    """A chat memory that should leave the space asked for, or None when making it smaller can't do that."""
    if not kv or missing <= 0:
        return None
    n = int(ctx - missing * 1.1 / kv) // 4096 * 4096
    return n if n >= 8192 else None


FITS_MB = 150   # "Fit this PC": so much graphics memory left after loading means nothing spilled


def fit_steps(ctx: int, moe: bool) -> list[dict]:
    """What "Fit this PC" tries, one after another, until the model really fits on the graphics card: less chat memory,
    then half of the model's layers on the card, and in the end no card at all (slow, but never stuck)."""
    small = min(ctx, 16384)
    return [{"context": 0}, *({"context": c} for c in (32768, 16384) if c < ctx),
            *([{"context": small, "half": True}] if moe else []), {"context": min(ctx, 32768), "gpu": "none"}]


def fit_args(args: list[str], s: dict, shape_: dict, step: dict, has=lambda flag: True) -> list[str]:
    """The command of a step that isn't filled layer by layer."""
    want = {**s, "context": step["context"], "gpu": step.get("gpu", "model")}
    out = merge(args, want, shape_, has=has)
    if step.get("half"):
        out = _without(out, {k: n for k, n in GPU_FLAGS.items() if "moe" not in k}) + ["-ngl", str(len(shape_["layers"]) // 2)]
    return out


def _memo_key(shape_: dict, args: list[str], engine: str) -> str:
    """What the measured need depends on: the model file, the engine, and the rest of the command."""
    keep = _without(args, {**GPU_FLAGS, **THREAD_FLAGS, "-m": 1, "--port": 1, "--host": 1, "--alias": 1})
    return json.dumps([shape_["file"], engine, keep])


def read_memo(path: Path) -> dict:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def write_memo(path: Path, key: str, value: dict) -> None:
    d = read_memo(path)
    d.pop(key, None)
    d[key] = value
    tmp = Path(path).with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(dict(list(d.items())[-60:])), encoding="utf-8")
        atomic.replace(tmp, path)
    except OSError:
        pass  # only costs another measurement next time


def fill(args: list[str], s: dict, shape_: dict, *, load, stop, free_mb, memo: Path, engine: str = "",
         say=lambda text: None, has=lambda flag: True, sleep=time.sleep) -> dict:
    """Load the model with as many layers on the GPU as leave s["free_gb"] free, and check that it is so.
    load(args) loads and waits until it is ready (raises when it can't); stop() unloads; free_mb() asks nvidia-smi.
    Nothing may be loaded when this starts. Returns {"on_gpu", "of", "free_mb", "target_mb", "loads"} and, when even
    no layer leaves enough, {"short": MB missing, "suggest_context"}. The model is loaded at the end, or this raises.
    It always ends: after MAX_LOADS only counts that worked are used, and after LAST_LOAD it gives up. When the card
    can't be read after a good load, that load is kept ("free_mb": None, "note")."""
    target = round(s["free_gb"] * 1024)
    plain = merge(args, s, shape_, has=has)
    ctx = int(value_of(plain, CTX_FLAGS) or 8192)
    layers, total = _moved(shape_, ctx, _kv(shape_, plain)), len(shape_["layers"])
    key = _memo_key(shape_, plain, engine)
    known = read_memo(memo).get(key) or {}
    before = _settled(free_mb, sleep)
    measured = _number(known.get("base_mb"))
    base = known["base_mb"] * MB if measured else guess_base(shape_, plain, ctx)
    room = lambda: (before - target) * MB - base  # noqa: E731  (base changes when it is measured)
    n, good, too_many, loads = count_that_fits(layers, room()), set(), total + 1, 0
    what = "expert layers" if shape_["moe"] else "layers"
    while True:
        loads += 1
        say(f"Loading with {n} of {total} {what} on the graphics card"
            + (f" (try {loads}, finding what fits)" if loads > 1 else "" if measured else " (first time: finding what fits)"))
        left = None
        try:
            load(merge(args, s, shape_, n, has))
        except GaveUp:
            raise
        except Exception:
            if n == 0 or loads >= LAST_LOAD:
                raise
        else:
            try:
                left = _settled(free_mb, sleep)
            except ResourceError as e:
                return {"on_gpu": n, "of": total, "free_mb": None, "target_mb": target, "loads": loads,
                        "note": f"loaded, but not checked whether enough graphics memory stays free: {e}"}
        fits = left is not None and left >= target
        if fits:
            good.add(n)
        else:  # also one that worked before: something else needs the memory now
            too_many = min(too_many, n)
            good = {g for g in good if g < too_many}
        best = max(good, default=-1)
        if left is not None and left > max(100, target // 4):  # nearly full: part may have spilled, so no measure
            base, measured = max(0, (before - left) * MB - sum(layers[total - n:])), True
            write_memo(memo, key, {"base_mb": round(base / MB), "on_gpu": n, "free_mb": left, "target_mb": target})
        if loads >= MAX_LOADS:
            want = max(best, 0)
        elif fits:
            want = max(n, min(too_many - 1, count_that_fits(layers, room() - 64 * MB)))
        else:
            want = max(best, 0, min(n - 1, count_that_fits(layers, room()) if measured else n - 2))
        if left is not None and (want == n or loads >= LAST_LOAD):
            break
        stop()
        try:
            _settled(free_mb, sleep)
        except ResourceError:
            pass  # this only gives Windows a moment
        n = want
    out = {"on_gpu": n, "of": total, "free_mb": left, "target_mb": target, "loads": loads}
    if left < target:
        out.update(short=target - left, suggest_context=smaller_context(ctx, _kv(shape_, plain), (target - left) * MB))
    return out


def _settled(free_mb, sleep) -> int:
    """Free graphics memory once it has stopped changing (Windows gives it back a moment after a program ends)."""
    last = free_mb()
    for _ in range(12):
        sleep(0.4)
        cur = free_mb()
        if cur is not None and last is not None and abs(cur - last) < 16:
            return cur
        last = cur
    if last is None:
        raise ResourceError("the graphics card's memory couldn't be read (nvidia-smi gave no answer)")
    return last


# ---------------------------------------------------------------------------- reading the PC

def smi() -> str:
    """nvidia-smi's answer, "" when there is none. The tests replace this."""
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if IS_WIN else {}
    try:
        return subprocess.run(["nvidia-smi", "--query-gpu=memory.total,memory.used,memory.free,utilization.gpu",
                               "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10, **flags).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def gpu() -> dict | None:
    """{"total", "used", "free" (MB), "load" (%)} of the first NVIDIA card, or None."""
    m = re.match(r"\s*(\d+),\s*(\d+),\s*(\d+)(?:,\s*(\d+))?", smi() or "")
    return {"total": int(m[1]), "used": int(m[2]), "free": int(m[3]), "load": int(m[4]) if m[4] else None} if m else None


def gpu_free() -> int | None:
    g = gpu()
    return g["free"] if g else None


def cpu_times() -> tuple[int, int] | None:
    """(busy, all) processor time since the PC started; the difference between two readings gives the load."""
    try:
        if IS_WIN:
            idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
            if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                return None
            total = kernel.value + user.value   # kernel time includes idle time
            return total - idle.value, total
        with open("/proc/stat") as f:
            v = [int(x) for x in f.readline().split()[1:]]
        return sum(v) - v[3] - v[4], sum(v)
    except (OSError, AttributeError, ValueError, IndexError):
        return None


def input_idle() -> float | None:
    """Seconds since the last key press or mouse move in this Windows session (a remote desktop's counts too)."""
    if not IS_WIN:
        return None

    class Info(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    i = Info(ctypes.sizeof(Info), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(i)):
        return None
    return ((ctypes.windll.kernel32.GetTickCount() - i.dwTime) & 0xFFFFFFFF) / 1000


def full_screen() -> bool:
    """Is a game, video or presentation covering the whole screen?"""
    if not IS_WIN:
        return False
    st = ctypes.c_int(0)
    try:
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(st)):
            return False
    except (OSError, AttributeError):
        return False
    return st.value in (2, 3, 4)   # QUNS_BUSY, QUNS_RUNNING_D3D_FULL_SCREEN, QUNS_PRESENTATION_MODE


# ---------------------------------------------------------------------------- priority and cores of a running engine

PRIORITY_CLASS = {"low": 0x40, "below": 0x4000, "normal": 0x20, "high": 0x80}
NICE = {"low": 19, "below": 10, "normal": 0, "high": -5}


def core_mask(cores: int, total: int | None = None) -> int:
    """Which logical processors: every second one first (one per real core with hyper-threading), from the top, so
    processor 0, where Windows does much of its own work, is the last one taken."""
    total = total or cpu_count()
    if not cores or cores >= total:
        return (1 << total) - 1
    order = [i for i in range(total - 1, -1, -1) if i % 2] + [i for i in range(total - 1, -1, -1) if not i % 2]
    return sum(1 << i for i in order[:cores])


class NotThatProcess(OSError):
    """Another program has this process number now, or it can't be told."""


@contextlib.contextmanager
def _opened(pid: int, access: int):
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(access, False, int(pid))
    if not h:
        e = ctypes.get_last_error()
        raise ProcessLookupError(f"no process {pid}") if e == 87 else ctypes.WinError(e)
    try:
        yield k, ctypes.c_void_p(h)
    finally:
        k.CloseHandle(ctypes.c_void_p(h))


def _win_who(k, h) -> dict:
    code = ctypes.c_ulong()
    if k.GetExitCodeProcess(h, ctypes.byref(code)) and code.value != 259:  # 259 = still running
        raise ProcessLookupError("it has ended")
    size, path = ctypes.c_ulong(32768), ctypes.create_unicode_buffer(32768)
    t = [ctypes.c_ulonglong() for _ in range(4)]  # started, ended, kernel time, user time
    if not k.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(size)) or \
            not k.GetProcessTimes(h, *(ctypes.byref(x) for x in t)):
        raise ctypes.WinError(ctypes.get_last_error())
    return {"path": path.value, "born": t[0].value}


def _who(pid: int) -> dict:
    """Linux and macOS: which program a process number belongs to, and when that was started."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()
        if stat[0] in "ZX":
            raise ProcessLookupError("it has ended")
        return {"path": os.readlink(f"/proc/{pid}/exe"), "born": int(stat[19])}
    except FileNotFoundError:
        if Path("/proc/self/stat").exists():
            raise ProcessLookupError(f"no process {pid}") from None
    out = subprocess.run(["ps", "-o", "lstart=,comm=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    if not out:
        raise ProcessLookupError(f"no process {pid}")
    return {"path": out[24:].strip(), "born": out[:24]}


def process_info(pid: int) -> dict | None:
    """Of a program just started: {"path", "born"} to know it again by, and the "priority" and "cores" it started
    with, as the system writes them. None when that can't be read."""
    try:
        if IS_WIN:
            with _opened(pid, 0x0400) as (k, h):   # query information
                mask, system = ctypes.c_size_t(), ctypes.c_size_t()
                k.GetProcessAffinityMask(h, ctypes.byref(mask), ctypes.byref(system))
                return {**_win_who(k, h), "priority": k.GetPriorityClass(h), "cores": mask.value}
        cores = sum(1 << i for i in os.sched_getaffinity(pid)) if hasattr(os, "sched_getaffinity") else 0
        return {**_who(pid), "priority": os.getpriority(os.PRIO_PROCESS, pid), "cores": cores}
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def _change_process(pid: int, who: dict | None, priority: int, mask: int) -> None:
    """Process numbers are used again: only when it is still the program that was started (same path, same start time)
    is anything changed. On Windows that is asked of the very handle the change goes through."""
    def check(now):
        if not who or not who.get("path") or (now["path"], now["born"]) != (who["path"], who.get("born")):
            raise NotThatProcess(f"process {pid} isn't the engine that was started")
    if IS_WIN:
        with _opened(pid, 0x0200 | 0x0400) as (k, h):   # set information, query information
            check(_win_who(k, h))
            if priority and not k.SetPriorityClass(h, priority):
                raise ctypes.WinError(ctypes.get_last_error())
            # more than 64 logical processors come in groups, which one mask can't describe
            if mask and cpu_count() <= 64 and not k.SetProcessAffinityMask(h, ctypes.c_size_t(mask)):
                raise ctypes.WinError(ctypes.get_last_error())
        return
    check(_who(pid))
    os.setpriority(os.PRIO_PROCESS, pid, priority)
    if mask and hasattr(os, "sched_setaffinity"):
        os.sched_setaffinity(pid, {i for i in range(mask.bit_length()) if mask >> i & 1})


def set_process(pid: int, priority: str, cores: int, who: dict | None) -> None:
    """Change the engine at once. `who`: its process_info from when it was started. Raises OSError when the system
    refuses, ProcessLookupError when it isn't running, NotThatProcess when it isn't surely that program."""
    _change_process(pid, who, (PRIORITY_CLASS if IS_WIN else NICE)[priority], core_mask(cores))


def lend(pid: int, who: dict | None) -> bool:
    """Windows only: let other programs have the memory a loaded model holds but isn't using this moment. Nothing is unloaded:
    what isn't needed by anyone else is still there when the engine asks for it again, the rest is read from the disk.
    Measured (qwen4-35b, 46 GB): 17.8 GB free before, 30.2 GB after, and the next answers were as fast as before."""
    if not IS_WIN:
        return False
    with _opened(pid, 0x0100 | 0x0400) as (k, h):   # set quota, query information
        now = _win_who(k, h)
        if not who or not who.get("path") or (now["path"], now["born"]) != (who["path"], who.get("born")):
            raise NotThatProcess(f"process {pid} isn't the engine that was started")
        return bool(k.K32EmptyWorkingSet(h))


def put_back(pid: int, who: dict | None) -> None:
    """The priority and cores the engine was started with."""
    _change_process(pid, who, (who or {}).get("priority") or 0, (who or {}).get("cores") or 0)


def soften(eng: dict, s: dict | None, again: bool = False) -> dict:
    """Give the running engine these settings' priority and cores. Returns what changes in state.json's engine:
    "soft" (what it was given, None = nothing) and "soft_error". As now never touches an engine that wasn't changed,
    and gives a changed one back what it was started with. `again`: set them also when they were set before.
    Nothing happens when the engine isn't running, or when it isn't sure that the process is still the engine."""
    have = eng.get("soft")
    want = {"priority": s["priority"], "cores": s["cores"]} if s else None
    if want == have and not (again and want):
        return {"soft_error": None} if eng.get("soft_error") else {}
    if eng.get("runtime") != "native" or not eng.get("pid"):
        return {"soft_error": "priority and cores can only be set for an engine that runs directly on this PC"}
    try:
        if want:
            set_process(eng["pid"], want["priority"], want["cores"], eng.get("process"))
        else:
            put_back(eng["pid"], eng.get("process"))
    except ProcessLookupError:
        return {}
    except NotThatProcess:
        return {"soft_error": "priority and cores were left alone: it isn't sure which running program is the engine. "
                              "They are set the next time the model loads"}
    except OSError as e:
        return {"soft_error": f"priority and cores couldn't be set: {e}"}
    return {"soft": want, "soft_error": None}


# ---------------------------------------------------------------------------- Auto, and what the engine got

def auto_pick(sec: dict, idle: float | None, screen: bool) -> tuple[str, str]:
    """(profile, why) for this moment."""
    a = auto_settings(sec)
    if a["games"] and screen:
        return a["using"], "something is running full screen"
    if idle is None:
        return a["using"], "this PC can't tell whether you're using it"
    if idle < a["away_minutes"] * 60:
        return a["using"], "you're using the PC"
    return a["away"], "you're away"


def report(state: dict) -> dict | None:
    """What the loaded engine really got (for the screen and the Lab), from state.json; None when nothing is loaded."""
    eng = state.get("engine")
    if not eng:
        return None
    args = [str(a) for a in eng.get("args") or []]
    soft, fit, of = eng.get("soft") or {}, eng.get("fit") or {}, eng.get("layers")
    ngl, in_ram = value_of(args, ("-ngl", "--gpu-layers", "--n-gpu-layers")), value_of(args, ("--n-cpu-moe", "-ncmoe"))
    on = fit.get("on_gpu")
    if on is None and of:
        n = int(ngl) if (ngl or "").isdigit() else 0
        if not eng.get("moe"):
            on = min(n, of)
        else:
            on = 0 if not n or "--cpu-moe" in args or "-cmoe" in args else max(0, of - int(in_ram or 0))
    return {"resources": eng.get("resources") or {"name": AS_NOW, "label": LABELS[AS_NOW]},
            "on_gpu": on, "layers": of, "moe": bool(eng.get("moe")), "gpu": ngl != "0",
            "context": int(value_of(args, CTX_FLAGS) or 0) or None,
            "memory": "ram" if _in_ram(args) else "small" if value_of(args, ("--cache-type-k", "-ctk")) == "q8_0" else "card",
            "threads": int(value_of(args, THREAD_FLAGS) or 0) or None,
            "cores": soft.get("cores") or cpu_count(), "priority": soft.get("priority"),
            "free_mb": fit.get("free_mb"), "short_mb": fit.get("short"), "suggest_context": fit.get("suggest_context"),
            "loads": fit.get("loads"), "load_seconds": eng.get("load_seconds"), "note": eng.get("note"),
            "soft_error": eng.get("soft_error")}
