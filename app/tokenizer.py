"""The word pieces a model made on this PC reads and writes: byte-level BPE, the kind GPT-2 uses. Standard library only.

Text is first cut the way the engine cuts it for GPT-2 ("gpt-2" pre-tokenizer: words with their leading space, numbers,
other signs, spaces), then every piece is bytes, and the most frequent neighbouring pairs are joined into new pieces until
the vocabulary has the size asked for. Any text can be written with it: a byte that was never seen is still one of the 256
starting pieces. The engine reads the same list from the GGUF file (ggufwrite.llama_meta), so both cut text alike.
"""
from __future__ import annotations

import re
from collections import Counter

# GPT-2's split, written for Python's re (no \p classes): letters, digits, other signs, spaces
SPLIT = re.compile(r"""'s|'t|'re|'ve|'m|'ll|'d| ?[^\W\d_]+| ?\d+| ?(?:[^\s\w]|_)+|\s+(?!\S)|\s+""")
SPECIALS = ("<|endoftext|>", "<|pad|>")
TEMPLATE = ("{% for m in messages %}{{ m['role'] | capitalize }}: {{ m['content'] }}\n{% endfor %}"
            "{% if add_generation_prompt %}Assistant:{% endif %}")


def _byte_map() -> dict[int, str]:
    """GPT-2's bytes-to-letters table: every byte becomes a printable character, so pieces can be stored as text."""
    keep = list(range(ord("!"), ord("~") + 1)) + list(range(ord("¡"), ord("¬") + 1)) + list(range(ord("®"), ord("ÿ") + 1))
    chars, n = keep[:], 0
    for b in range(256):
        if b not in keep:
            keep.append(b)
            chars.append(256 + n)
            n += 1
    return {b: chr(c) for b, c in zip(keep, chars)}


BYTES = _byte_map()
UNBYTES = {c: b for b, c in BYTES.items()}


def as_letters(text: str) -> str:
    return "".join(BYTES[b] for b in text.encode("utf-8"))


def chat_text(messages: list[dict]) -> str:
    """A conversation as the model sees it in chats (the same as TEMPLATE)."""
    return "".join(f"{str(m.get('role', 'user')).capitalize()}: {m.get('content', '')}\n" for m in messages)


class Tokenizer:
    def __init__(self, vocab: list[str], merges: list[str]):
        self.vocab, self.merges = vocab, merges
        self.ids = {t: i for i, t in enumerate(vocab)}
        self.rank = {tuple(m.split(" ")): i for i, m in enumerate(merges)}
        self.cache: dict[str, list[int]] = {}
        self.eos = self.ids[SPECIALS[0]]

    @property
    def specials(self) -> dict[str, int]:
        return {"bos": self.eos, "eos": self.eos}

    def _piece(self, word: str) -> list[int]:
        hit = self.cache.get(word)
        if hit is not None:
            return hit
        parts = list(word)
        while len(parts) > 1:
            best = min(((self.rank.get((a, b), 1 << 30), i) for i, (a, b) in enumerate(zip(parts, parts[1:]))))
            if best[0] == 1 << 30:
                break
            i = best[1]
            parts[i:i + 2] = [parts[i] + parts[i + 1]]
        out = [self.ids[p] for p in parts]
        if len(self.cache) < 200000:
            self.cache[word] = out
        return out

    def encode(self, text: str) -> list[int]:
        out: list[int] = []
        for chunk in re.split(r"(<\|endoftext\|>)", text):
            if chunk == SPECIALS[0]:
                out.append(self.eos)
            elif chunk:
                for w in SPLIT.findall(chunk):
                    out += self._piece(as_letters(w))
        return out

    def decode(self, ids: list[int]) -> str:
        raw = bytearray()
        for i in ids:
            t = self.vocab[i]
            if t in SPECIALS:
                continue
            raw += bytes(UNBYTES[c] for c in t)
        return raw.decode("utf-8", errors="replace")

    def save(self) -> dict:
        return {"vocab": self.vocab, "merges": self.merges}

    @classmethod
    def load(cls, d: dict) -> "Tokenizer":
        return cls(d["vocab"], d["merges"])


def train(texts, size: int = 4096, stop=lambda: False, progress=lambda done, total: None) -> Tokenizer:
    """A vocabulary of about `size` pieces (at least the 256 bytes and the specials) from these texts."""
    words: Counter = Counter()
    for t in texts:
        for chunk in t.split(SPECIALS[0]):
            words.update(as_letters(w) for w in SPLIT.findall(chunk))
    vocab = [BYTES[b] for b in range(256)]
    have = set(vocab)
    seqs = [[list(w), n] for w, n in words.items()]
    pairs: Counter = Counter()
    where: dict[tuple, set] = {}
    for k, (s, n) in enumerate(seqs):
        for p in zip(s, s[1:]):
            pairs[p] += n
            where.setdefault(p, set()).add(k)
    merges: list[str] = []
    want = max(0, size - 256 - len(SPECIALS))
    while len(merges) < want and pairs and not stop():
        (a, b), n = max(pairs.items(), key=lambda x: (x[1], x[0]))
        if n < 2:
            break
        new = a + b
        merges.append(f"{a} {b}")
        if new not in have:
            vocab.append(new)
            have.add(new)
        for k in list(where.get((a, b), ())):
            s, c = seqs[k]
            for p in zip(s, s[1:]):
                pairs[p] -= c
                if pairs[p] <= 0:
                    del pairs[p]
            i, out = 0, []
            while i < len(s):
                if i + 1 < len(s) and s[i] == a and s[i + 1] == b:
                    out.append(new)
                    i += 2
                else:
                    out.append(s[i])
                    i += 1
            seqs[k][0] = out
            for p in zip(out, out[1:]):
                pairs[p] += c
                where.setdefault(p, set()).add(k)
        where.pop((a, b), None)
        if len(merges) % 64 == 0:
            progress(len(merges), want)
    return Tokenizer(vocab + list(SPECIALS), merges)
