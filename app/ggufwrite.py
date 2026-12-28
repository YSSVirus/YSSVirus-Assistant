"""Writing and reading GGUF files, the format the engine (llama.cpp) loads. Standard library only.

Used for models made on this PC (Model Comparison & Training → Train a model): the trainer hands over its weights and its
tokenizer, and this writes one file the engine can run like any downloaded model. The layout is the "llama" one:

  token_embd, then per block attn_norm, attn_q, attn_k, attn_v, attn_output, ffn_norm, ffn_gate, ffn_up, ffn_down,
  then output_norm and output.

Shapes are given the way PyTorch has them ([rows, columns]); GGUF stores the dimensions the other way round, which is done
here. Rotary positions are the engine's "normal" kind for llama (neighbouring pairs), so the trainer must use that kind too
(trainer.py does; tests/test_ggufwrite.py checks a model written here against the engine's own answer).
"""
from __future__ import annotations

import struct
from pathlib import Path

MAGIC = b"GGUF"
VERSION = 3
ALIGN = 32
# value types
U8, I8, U16, I16, U32, I32, F32, BOOL, STR, ARR, U64, I64, F64 = range(13)
# tensor types
T_F32, T_F16 = 0, 1
_PACK = {U8: "<B", I8: "<b", U16: "<H", I16: "<h", U32: "<I", I32: "<i", F32: "<f", BOOL: "<?", U64: "<Q", I64: "<q", F64: "<d"}


class GGUFError(Exception):
    pass


def _str(s: str) -> bytes:
    b = s.encode("utf-8")
    return struct.pack("<Q", len(b)) + b


def _value(kind: int, v) -> bytes:
    if kind == STR:
        return _str(v)
    if kind == ARR:
        sub, items = v
        return struct.pack("<IQ", sub, len(items)) + b"".join(_value(sub, x) for x in items)
    return struct.pack(_PACK[kind], v)


def write(path: Path, meta: list[tuple[str, int, object]], tensors: list[tuple[str, list[int], int, bytes]]) -> int:
    """meta: (key, type, value), for an array value (item type, [items]). tensors: (name, PyTorch shape, T_F32/T_F16, raw
    little-endian data). Written to path + ".part" first, then renamed. Returns the size in bytes."""
    head = bytearray(MAGIC + struct.pack("<IQQ", VERSION, len(tensors), len(meta) + 1))
    head += _str("general.alignment") + struct.pack("<I", U32) + struct.pack("<I", ALIGN)
    for key, kind, v in meta:
        head += _str(key) + struct.pack("<I", kind) + _value(kind, v)
    offset = 0
    for name, shape, kind, data in tensors:
        n = 1
        for d in shape:
            n *= d
        if len(data) != n * (4 if kind == T_F32 else 2):
            raise GGUFError(f"{name}: {len(data)} bytes for the shape {shape}")
        dims = list(reversed(shape))
        head += _str(name) + struct.pack("<I", len(dims)) + b"".join(struct.pack("<Q", d) for d in dims)
        head += struct.pack("<IQ", kind, offset)
        offset += -(-len(data) // ALIGN) * ALIGN
    head += b"\0" * (-len(head) % ALIGN)
    part = Path(str(path) + ".part")
    with open(part, "wb") as f:
        f.write(head)
        for _, _, _, data in tensors:
            f.write(data)
            f.write(b"\0" * (-len(data) % ALIGN))
    part.replace(path)
    return Path(path).stat().st_size


def read(path: Path, data: bool = False) -> dict:
    """{"meta": {key: value}, "tensors": {name: {"shape": PyTorch shape, "type", "offset"[, "data"]}}}."""
    with open(path, "rb") as f:
        raw = f.read()
    if raw[:4] != MAGIC:
        raise GGUFError("not a GGUF file")
    pos = 4

    def take(fmt: str):
        nonlocal pos
        v = struct.unpack_from(fmt, raw, pos)
        pos += struct.calcsize(fmt)
        return v[0] if len(v) == 1 else v

    def text() -> str:
        nonlocal pos
        n = take("<Q")
        s = raw[pos:pos + n].decode("utf-8")
        pos += n
        return s

    def value(kind: int):
        if kind == STR:
            return text()
        if kind == ARR:
            sub, n = take("<I"), take("<Q")
            return [value(sub) for _ in range(n)]
        return take(_PACK[kind])

    version, n_t, n_kv = take("<I"), take("<Q"), take("<Q")
    meta = {}
    for _ in range(n_kv):
        k = text()
        meta[k] = value(take("<I"))
    tensors = {}
    for _ in range(n_t):
        name = text()
        dims = [take("<Q") for _ in range(take("<I"))]
        kind, off = take("<I"), take("<Q")
        tensors[name] = {"shape": list(reversed(dims)), "type": kind, "offset": off}
    align = meta.get("general.alignment", ALIGN)
    start = pos + (-pos % align)
    if data:
        for t in tensors.values():
            n = 1
            for d in t["shape"]:
                n *= d
            size = n * (4 if t["type"] == T_F32 else 2)
            t["data"] = raw[start + t["offset"]:start + t["offset"] + size]
    return {"version": version, "meta": meta, "tensors": tensors}


def llama_meta(name: str, *, vocab: list[str], merges: list[str], specials: dict[str, int], context: int, dim: int, layers: int,
               ffn: int, heads: int, kv_heads: int, rope_base: float = 10000.0, eps: float = 1e-5, about: str = "",
               chat_template: str = "") -> list[tuple[str, int, object]]:
    """The settings the engine needs for a small llama-shaped model with a byte-level BPE tokenizer (tokenizer.py)."""
    types = [3 if i in specials.values() else 1 for i in range(len(vocab))]   # 1 normal, 3 control
    meta = [("general.architecture", STR, "llama"), ("general.name", STR, name), ("general.file_type", U32, 0),
            ("general.description", STR, about or "Made on this PC with YSSLabs"),
            ("llama.context_length", U32, context), ("llama.embedding_length", U32, dim), ("llama.block_count", U32, layers),
            ("llama.feed_forward_length", U32, ffn), ("llama.attention.head_count", U32, heads),
            ("llama.attention.head_count_kv", U32, kv_heads), ("llama.rope.freq_base", F32, rope_base),
            ("llama.rope.dimension_count", U32, dim // heads), ("llama.attention.layer_norm_rms_epsilon", F32, eps),
            ("llama.vocab_size", U32, len(vocab)),
            ("tokenizer.ggml.model", STR, "gpt2"), ("tokenizer.ggml.pre", STR, "gpt-2"),
            ("tokenizer.ggml.tokens", ARR, (STR, vocab)), ("tokenizer.ggml.token_type", ARR, (I32, types)),
            ("tokenizer.ggml.merges", ARR, (STR, merges)),
            ("tokenizer.ggml.bos_token_id", U32, specials["bos"]), ("tokenizer.ggml.eos_token_id", U32, specials["eos"]),
            ("tokenizer.ggml.padding_token_id", U32, specials["eos"]),
            ("tokenizer.ggml.add_bos_token", BOOL, True), ("tokenizer.ggml.add_eos_token", BOOL, False)]
    if chat_template:
        meta.append(("tokenizer.chat_template", STR, chat_template))
    return meta


def llama_names(layers: int) -> list[str]:
    """Every tensor name of a llama model, in the order they are written."""
    out = ["token_embd.weight"]
    for i in range(layers):
        out += [f"blk.{i}.{n}.weight" for n in ("attn_norm", "attn_q", "attn_k", "attn_v", "attn_output", "ffn_norm", "ffn_gate", "ffn_up", "ffn_down")]
    return out + ["output_norm.weight", "output.weight"]
