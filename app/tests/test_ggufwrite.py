"""Models made on this PC: the word pieces (tokenizer.py) and the GGUF file (ggufwrite.py).

The last tests write a tiny model with made-up weights, compute its answer here in plain Python with the same maths the trainer
uses, and ask the real engine for the same: both must agree, and the engine must cut text into the same pieces. They are skipped
when no engine program is found (LOCAL_AI_ENGINE, or server_binary in config.toml)."""
import json
import math
import os
import random
import re
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import ggufwrite  # noqa: E402
import tokenizer  # noqa: E402

TEXT = ("The cat sat on the mat. The dog sat on the log. Cats and dogs like to sit in the sun, and 42 birds sang. "
        "Ein Fuchs läuft über die Straße. ") * 30


def engine() -> Path | None:
    e = os.environ.get("LOCAL_AI_ENGINE")
    if e:
        return Path(e) if Path(e).is_file() else None
    for cfg in [HERE / "config.toml"] + ([Path(os.environ["LOCAL_AI_DATA"]) / "config.toml"] if os.environ.get("LOCAL_AI_DATA") else []):
        if cfg.is_file():
            m = re.search(r'(?m)^server_binary\s*=\s*"([^"]+)"', cfg.read_text(encoding="utf-8"))
            if m and Path(m[1]).is_file():
                return Path(m[1])
    return None


class Pieces(unittest.TestCase):
    def setUp(self):
        self.tok = tokenizer.train([TEXT], size=330)

    def test_round_trip(self):
        for t in [TEXT[:200], "Völlig neu: 日本語 and emoji 😀!", "  spaces\n\nand\ttabs ", ""]:
            self.assertEqual(self.tok.decode(self.tok.encode(t)), t)

    def test_learns_common_words(self):
        self.assertLess(len(self.tok.encode("The cat sat on the mat.")), 10)
        self.assertIn(tokenizer.as_letters(" the"), self.tok.vocab)

    def test_size_and_specials(self):
        self.assertLessEqual(len(self.tok.vocab), 330)
        self.assertEqual(self.tok.vocab[-2:], list(tokenizer.SPECIALS))
        self.assertEqual(self.tok.encode("a<|endoftext|>b")[1], self.tok.eos)
        self.assertEqual(len(set(self.tok.vocab)), len(self.tok.vocab))

    def test_saved(self):
        again = tokenizer.Tokenizer.load(json.loads(json.dumps(self.tok.save())))
        self.assertEqual(again.encode(TEXT[:300]), self.tok.encode(TEXT[:300]))

    def test_stops(self):
        self.assertEqual(len(tokenizer.train([TEXT], size=5000, stop=lambda: True).merges), 0)

    def test_chat_text(self):
        self.assertEqual(tokenizer.chat_text([{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello"}]),
                         "User: Hi\nAssistant: Hello\n")


# ------------------------------------------------------------------ a tiny model and its answer in plain Python

DIM, LAYERS, HEADS, KV, FFN, CTX = 32, 2, 4, 2, 64, 64


def made_up(tok, seed=7):
    rnd = random.Random(seed)
    V, hd = len(tok.vocab), DIM // HEADS
    w = lambda r, c, s=0.2: [[rnd.gauss(0, s) for _ in range(c)] for _ in range(r)]   # noqa: E731
    norm = lambda: [1 + rnd.gauss(0, .1) for _ in range(DIM)]                          # noqa: E731
    m = {"token_embd.weight": w(V, DIM, 1.0), "output_norm.weight": [norm()], "output.weight": w(V, DIM)}
    for i in range(LAYERS):
        m |= {f"blk.{i}.attn_norm.weight": [norm()], f"blk.{i}.attn_q.weight": w(DIM, DIM), f"blk.{i}.attn_k.weight": w(KV * hd, DIM),
              f"blk.{i}.attn_v.weight": w(KV * hd, DIM), f"blk.{i}.attn_output.weight": w(DIM, DIM), f"blk.{i}.ffn_norm.weight": [norm()],
              f"blk.{i}.ffn_gate.weight": w(FFN, DIM), f"blk.{i}.ffn_up.weight": w(FFN, DIM), f"blk.{i}.ffn_down.weight": w(DIM, FFN)}
    return m


def mat(W, x):
    return [sum(a * b for a, b in zip(row, x)) for row in W]


def rms(x, g, eps=1e-5):
    s = 1 / math.sqrt(sum(v * v for v in x) / len(x) + eps)
    return [v * s * gg for v, gg in zip(x, g)]


def rope(v, pos, base=10000.0):
    """Neighbouring pairs, as trainer.py and the engine's llama do it."""
    out = v[:]
    d = len(v)
    for i in range(0, d, 2):
        a = pos * base ** (-i / d)
        c, s = math.cos(a), math.sin(a)
        out[i], out[i + 1] = v[i] * c - v[i + 1] * s, v[i] * s + v[i + 1] * c
    return out


def forward(m, ids):
    hd, rep = DIM // HEADS, HEADS // KV
    xs = [m["token_embd.weight"][t][:] for t in ids]
    for L in range(LAYERS):
        p = f"blk.{L}."
        hs = [rms(x, m[p + "attn_norm.weight"][0]) for x in xs]
        q = [mat(m[p + "attn_q.weight"], h) for h in hs]
        k = [mat(m[p + "attn_k.weight"], h) for h in hs]
        v = [mat(m[p + "attn_v.weight"], h) for h in hs]
        q = [sum((rope(qq[i * hd:(i + 1) * hd], t) for i in range(HEADS)), []) for t, qq in enumerate(q)]
        k = [sum((rope(kk[i * hd:(i + 1) * hd], t) for i in range(KV)), []) for t, kk in enumerate(k)]
        for t in range(len(xs)):
            o = []
            for hh in range(HEADS):
                g = hh // rep
                qh = q[t][hh * hd:(hh + 1) * hd]
                sc = [sum(a * b for a, b in zip(qh, k[u][g * hd:(g + 1) * hd])) / math.sqrt(hd) for u in range(t + 1)]
                mx = max(sc)
                e = [math.exp(s - mx) for s in sc]
                z = sum(e)
                o += [sum(e[u] / z * v[u][g * hd + j] for u in range(t + 1)) for j in range(hd)]
            xs[t] = [a + b for a, b in zip(xs[t], mat(m[p + "attn_output.weight"], o))]
        for t in range(len(xs)):
            h = rms(xs[t], m[p + "ffn_norm.weight"][0])
            gate, up = mat(m[p + "ffn_gate.weight"], h), mat(m[p + "ffn_up.weight"], h)
            act = [g / (1 + math.exp(-g)) * u for g, u in zip(gate, up)]
            xs[t] = [a + b for a, b in zip(xs[t], mat(m[p + "ffn_down.weight"], act))]
    logits = mat(m["output.weight"], rms(xs[-1], m["output_norm.weight"][0]))
    mx = max(logits)
    z = sum(math.exp(v - mx) for v in logits)
    return [math.exp(v - mx) / z for v in logits]


def save(path, m, tok):
    shapes = {n: [len(m[n]), len(m[n][0])] if len(m[n]) > 1 else [len(m[n][0])] for n in m}
    tensors = [(n, shapes[n], ggufwrite.T_F32, struct.pack(f"<{len(m[n]) * len(m[n][0])}f", *[v for row in m[n] for v in row]))
               for n in ggufwrite.llama_names(LAYERS)]
    meta = ggufwrite.llama_meta("test", vocab=tok.vocab, merges=tok.merges, specials=tok.specials, context=CTX, dim=DIM, layers=LAYERS,
                                ffn=FFN, heads=HEADS, kv_heads=KV, chat_template=tokenizer.TEMPLATE)
    return ggufwrite.write(path, meta, tensors)


class File(unittest.TestCase):
    def test_written_and_read_back(self):
        tok = tokenizer.train([TEXT], size=300)
        m = made_up(tok)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "m.gguf"
            save(f, m, tok)
            r = ggufwrite.read(f, data=True)
            self.assertFalse(Path(str(f) + ".part").exists())
        self.assertEqual(r["meta"]["general.architecture"], "llama")
        self.assertEqual(r["meta"]["tokenizer.ggml.tokens"], tok.vocab)
        self.assertEqual(r["meta"]["llama.block_count"], LAYERS)
        self.assertEqual(list(r["tensors"]), ggufwrite.llama_names(LAYERS))
        self.assertEqual(r["tensors"]["blk.0.attn_k.weight"]["shape"], [KV * DIM // HEADS, DIM])
        first = struct.unpack("<f", r["tensors"]["output.weight"]["data"][:4])[0]
        self.assertAlmostEqual(first, m["output.weight"][0][0], places=5)
        self.assertTrue(all(t["offset"] % ggufwrite.ALIGN == 0 for t in r["tensors"].values()))

    def test_wrong_size_refused(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(ggufwrite.GGUFError):
            ggufwrite.write(Path(d) / "x.gguf", [], [("a", [2, 2], ggufwrite.T_F32, b"\0" * 12)])

    def test_not_gguf(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "x").write_bytes(b"nope")
            with self.assertRaises(ggufwrite.GGUFError):
                ggufwrite.read(Path(d) / "x")


@unittest.skipUnless(engine(), "no engine program here")
class Engine(unittest.TestCase):
    """The real engine loads the file, cuts text like tokenizer.py, and computes what forward() computes."""

    @classmethod
    def setUpClass(cls):
        cls.tok = tokenizer.train([TEXT], size=320)
        cls.m = made_up(cls.tok)
        cls.dir = tempfile.TemporaryDirectory()
        f = Path(cls.dir.name) / "tiny.gguf"
        save(f, cls.m, cls.tok)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            cls.port = s.getsockname()[1]
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        cls.p = subprocess.Popen([str(engine()), "-m", str(f), "--port", str(cls.port), "--host", "127.0.0.1", "-ngl", "0", "-c", str(CTX),
                                  "-t", "2", "--no-warmup"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=flags)
        for _ in range(120):
            try:
                if json.load(urllib.request.urlopen(f"http://127.0.0.1:{cls.port}/health", timeout=2)).get("status") == "ok":
                    return
            except OSError:
                pass
            if cls.p.poll() is not None:
                raise RuntimeError("the engine stopped: " + cls.p.stderr.read().decode(errors="replace")[-1500:])
            time.sleep(0.5)
        raise RuntimeError("the engine didn't get ready")

    @classmethod
    def tearDownClass(cls):
        cls.p.kill()
        cls.p.wait(10)
        cls.p.stderr.close()
        cls.dir.cleanup()

    def ask(self, path, body):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", json.dumps(body).encode(), {"Content-Type": "application/json"})
        return json.load(urllib.request.urlopen(req, timeout=60))

    def test_same_pieces(self):
        for t in ["The cat sat on the mat.", " Ein Fuchs läuft über die Straße, 1234 Vögel!", "dogs_and cats -- ok?\n\n  yes"]:
            got = self.ask("/tokenize", {"content": t, "add_special": False})["tokens"]
            self.assertEqual(got, self.tok.encode(t), t)

    def test_same_answer(self):
        ids = [self.tok.eos] + self.tok.encode("The dog sat on")
        r = self.ask("/completion", {"prompt": ids, "n_predict": 1, "n_probs": 5, "temperature": 0, "cache_prompt": False})
        top = r["completion_probabilities"][0]["top_logprobs"]
        mine = forward(self.m, ids)
        for t in top:
            self.assertAlmostEqual(math.exp(t["logprob"]), mine[t["id"]], delta=2e-3, msg=t)
        self.assertEqual(top[0]["id"], max(range(len(mine)), key=mine.__getitem__))


if __name__ == "__main__":
    unittest.main()
