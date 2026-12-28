"""Trains a model on this PC: from scratch, or more of one made here before. Runs in its own process with PyTorch
(trainkit.py installs it); the gateway starts it and reads what it writes (training.py). Nothing else uses PyTorch.

    python trainer.py <site folder> <run folder>

The run folder holds job.json (what to make), data.txt (the text to learn from) and gets:
  tokenizer.json   the word pieces (tokenizer.py), learnt from data.txt, or the parent model's
  progress.jsonl   one line per report: {"t": "step"|"eval"|"sample"|"state", ...}
  ckpt.pt          everything to carry on later (weights, optimiser, step), every few minutes and at the end
  model.gguf       the model for the engine, written at the end and whenever it is stopped
A file called "stop" in the run folder ends it cleanly: it saves first.

The model is llama-shaped and does exactly the maths ggufwrite.py's layout means for the engine: RMS norms, rotary positions
on neighbouring pairs, grouped-query attention, SwiGLU, untied output. tests/test_ggufwrite.py checks that maths against
the engine; tests/test_trainer.py checks this file's against the same reference when PyTorch is installed.
"""
from __future__ import annotations

import ctypes
import json
import math
import os
import random
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ggufwrite  # noqa: E402
import tokenizer as tk  # noqa: E402

torch = nn = F = None


def load_torch(site: str) -> None:
    global torch, nn, F
    sys.path.insert(0, site)
    import torch as _t
    import torch.nn as _nn
    import torch.nn.functional as _F
    torch, nn, F = _t, _nn, _F


def build_classes():
    class RMSNorm(nn.Module):
        def __init__(self, d, eps=1e-5):
            super().__init__()
            self.weight, self.eps = nn.Parameter(torch.ones(d)), eps

        def forward(self, x):
            return x * torch.rsqrt(x.pow(2).mean(-1, keepdim=True) + self.eps) * self.weight

    def rope(x, cos, sin):
        """x [batch, heads, time, head size]: rotate neighbouring pairs (0,1), (2,3) ... like the engine's llama."""
        a, b = x[..., 0::2], x[..., 1::2]
        out = torch.stack((a * cos - b * sin, a * sin + b * cos), dim=-1)
        return out.flatten(-2)

    class Block(nn.Module):
        def __init__(self, c):
            super().__init__()
            d, h, kv = c["dim"], c["heads"], c["kv_heads"]
            hd = d // h
            self.h, self.kv, self.hd = h, kv, hd
            self.attn_norm, self.ffn_norm = RMSNorm(d), RMSNorm(d)
            self.q, self.k, self.v = nn.Linear(d, d, bias=False), nn.Linear(d, kv * hd, bias=False), nn.Linear(d, kv * hd, bias=False)
            self.o = nn.Linear(d, d, bias=False)
            self.gate, self.up = nn.Linear(d, c["ffn"], bias=False), nn.Linear(d, c["ffn"], bias=False)
            self.down = nn.Linear(c["ffn"], d, bias=False)

        def forward(self, x, cos, sin):
            B, T, _ = x.shape
            h = self.attn_norm(x)
            q = self.q(h).view(B, T, self.h, self.hd).transpose(1, 2)
            k = self.k(h).view(B, T, self.kv, self.hd).transpose(1, 2)
            v = self.v(h).view(B, T, self.kv, self.hd).transpose(1, 2)
            q, k = rope(q, cos, sin), rope(k, cos, sin)
            if self.kv != self.h:
                k, v = k.repeat_interleave(self.h // self.kv, 1), v.repeat_interleave(self.h // self.kv, 1)
            a = F.scaled_dot_product_attention(q, k, v, is_causal=True)
            x = x + self.o(a.transpose(1, 2).reshape(B, T, -1))
            h = self.ffn_norm(x)
            return x + self.down(F.silu(self.gate(h)) * self.up(h))

    class Model(nn.Module):
        def __init__(self, c):
            super().__init__()
            self.c = c
            self.embed = nn.Embedding(c["vocab"], c["dim"])
            self.blocks = nn.ModuleList(Block(c) for _ in range(c["layers"]))
            self.norm = RMSNorm(c["dim"])
            self.out = nn.Linear(c["dim"], c["vocab"], bias=False)
            hd = c["dim"] // c["heads"]
            freqs = c.get("rope_base", 10000.0) ** (-torch.arange(0, hd, 2).float() / hd)
            ang = torch.arange(c["context"]).float()[:, None] * freqs[None, :]
            self.register_buffer("cos", ang.cos(), persistent=False)
            self.register_buffer("sin", ang.sin(), persistent=False)
            for n, p in self.named_parameters():
                if p.dim() == 2:
                    nn.init.normal_(p, 0, 0.02 / (math.sqrt(2 * c["layers"]) if n.endswith(("o.weight", "down.weight")) else 1))

        def forward(self, ids, targets=None):
            T = ids.shape[1]
            x = self.embed(ids)
            cos, sin = self.cos[:T], self.sin[:T]
            for b in self.blocks:
                x = b(x, cos, sin)
            logits = self.out(self.norm(x))
            if targets is None:
                return logits
            return logits, F.cross_entropy(logits.view(-1, logits.size(-1)), targets.reshape(-1))

        @torch.no_grad()
        def write(self, ids, n, temperature=0.8, top_k=40):
            for _ in range(n):
                logits = self(ids[:, -self.c["context"]:])[:, -1, :] / max(temperature, 1e-4)
                v, _ = torch.topk(logits, min(top_k, logits.size(-1)))
                logits[logits < v[:, [-1]]] = -float("inf")
                ids = torch.cat((ids, torch.multinomial(F.softmax(logits, -1), 1)), 1)
            return ids

    return Model


def gguf_tensors(model) -> list:
    """The model's weights under the engine's names, as float32 bytes."""
    sd = {k: v.detach().float().cpu().contiguous() for k, v in model.state_dict().items()}
    names = {"embed.weight": "token_embd.weight", "norm.weight": "output_norm.weight", "out.weight": "output.weight"}
    parts = {"attn_norm": "attn_norm", "q": "attn_q", "k": "attn_k", "v": "attn_v", "o": "attn_output", "ffn_norm": "ffn_norm",
             "gate": "ffn_gate", "up": "ffn_up", "down": "ffn_down"}
    for i in range(model.c["layers"]):
        for a, b in parts.items():
            names[f"blocks.{i}.{a}.weight"] = f"blk.{i}.{b}.weight"
    by = {names[k]: t for k, t in sd.items() if k in names}
    return [(n, list(by[n].shape), ggufwrite.T_F32, ctypes.string_at(by[n].data_ptr(), by[n].numel() * 4))
            for n in ggufwrite.llama_names(model.c["layers"])]


class Run:
    def __init__(self, folder: Path):
        self.dir = folder
        self.job = json.loads((folder / "job.json").read_text(encoding="utf-8"))
        self.log = open(folder / "progress.jsonl", "a", encoding="utf-8")
        self.t0 = time.time()

    def say(self, kind: str, **d) -> None:
        self.log.write(json.dumps({"t": kind, "at": round(time.time(), 2), **d}) + "\n")
        self.log.flush()

    def stopped(self) -> bool:
        return (self.dir / "stop").exists()

    def device(self) -> str:
        if self.job.get("way") == "fast":
            if not torch.cuda.is_available():
                raise RuntimeError("PyTorch can't use the graphics card now. Try Simple, or update the NVIDIA driver")
            return "cuda"
        return "cpu"

    def pieces(self, text: str) -> tk.Tokenizer:
        f = self.dir / "tokenizer.json"
        if f.exists():
            return tk.Tokenizer.load(json.loads(f.read_text(encoding="utf-8")))
        parent = self.job.get("parent_dir")
        if parent and (Path(parent) / "tokenizer.json").exists():
            tok = tk.Tokenizer.load(json.loads((Path(parent) / "tokenizer.json").read_text(encoding="utf-8")))
        else:
            self.say("state", state="pieces", text="Learning the word pieces")
            sample = text[:3_000_000]   # enough to find the common pieces; the rest is cut with them
            tok = tk.train([sample], self.job["config"]["vocab"], stop=self.stopped,
                           progress=lambda d, n: self.say("state", state="pieces", text=f"Learning the word pieces: {d} of {n}"))
        (self.dir / "tokenizer.json").write_text(json.dumps(tok.save()), encoding="utf-8")
        return tok

    def main(self) -> int:
        job, c = self.job, dict(self.job["config"])
        dev = self.device()
        torch.manual_seed(job.get("seed", 1))
        random.seed(job.get("seed", 1))
        text = (self.dir / "data.txt").read_text(encoding="utf-8", errors="replace")
        tok = self.pieces(text)
        if self.stopped():
            self.say("state", state="stopped", text="Stopped before training began")
            return 0
        c["vocab"] = len(tok.vocab)
        self.say("state", state="reading", text="Cutting the text into pieces")
        ids, done, told = [], 0, time.time()
        for doc in text.split("\n\n\n"):
            done += len(doc) + 3
            if doc.strip():
                ids += tok.encode(doc) + [tok.eos]
            if time.time() - told > 5:
                if self.stopped():
                    self.say("state", state="stopped", text="Stopped before training began")
                    return 0
                self.say("state", state="reading", text=f"Cutting the text into pieces: {min(99, 100 * done // max(1, len(text)))}%")
                told = time.time()
        if len(ids) < c["context"] * 4:
            raise RuntimeError(f"There is too little text: {len(ids)} pieces, at least {c['context'] * 4} are needed. Add more, or pick a smaller size")
        data = torch.tensor(ids, dtype=torch.long)
        cut = max(int(len(data) * 0.95), len(data) - 200_000)
        train, val = data[:cut], data[cut:]
        if len(val) < c["context"] + 2:
            train, val = data, data
        Model = build_classes()
        model = Model(c).to(dev)
        params = sum(p.numel() for p in model.parameters())
        opt = torch.optim.AdamW(model.parameters(), lr=job["lr"], betas=(0.9, 0.95), weight_decay=0.1)
        step, best = 0, None
        ck = self.dir / "ckpt.pt"
        start_from = ck if ck.exists() else (Path(job["parent_dir"]) / "ckpt.pt" if job.get("parent_dir") else None)
        if start_from and start_from.exists():
            s = torch.load(start_from, map_location=dev, weights_only=False)
            model.load_state_dict(s["model"])
            if start_from == ck:
                opt.load_state_dict(s["opt"])
                step, best = s["step"], s.get("best")
        steps, batch, T = job["steps"], job["batch"], c["context"]
        self.say("state", state="training", text="Training", params=params, pieces=len(ids), vocab=c["vocab"], device=dev,
                 gpu=torch.cuda.get_device_name(0) if dev == "cuda" else "", steps=steps, resumed=step)

        def batch_of(src):
            i = torch.randint(0, len(src) - T - 1, (batch,))
            x = torch.stack([src[j:j + T] for j in i])
            y = torch.stack([src[j + 1:j + T + 1] for j in i])
            return x.to(dev), y.to(dev)

        def lr_at(s):
            warm = max(20, steps // 50)
            if s < warm:
                return job["lr"] * (s + 1) / warm
            return job["lr"] * (0.1 + 0.9 * 0.5 * (1 + math.cos(math.pi * min(1.0, (s - warm) / max(1, steps - warm)))))

        @torch.no_grad()
        def evaluate():
            model.eval()
            out = sum(float(model(*batch_of(val))[1]) for _ in range(8)) / 8
            model.train()
            return out

        def sample():
            model.eval()
            start = job.get("prompt") or "The"
            got = model.write(torch.tensor([[tok.eos] + tok.encode(start)], device=dev), 60)
            model.train()
            return tok.decode(got[0].tolist())

        def save():
            torch.save({"model": model.state_dict(), "opt": opt.state_dict(), "step": step, "best": best, "config": c}, str(ck) + ".part")
            os.replace(str(ck) + ".part", ck)

        def export():
            meta = ggufwrite.llama_meta(job["name"], vocab=tok.vocab, merges=tok.merges, specials=tok.specials, context=T, dim=c["dim"],
                                        layers=c["layers"], ffn=c["ffn"], heads=c["heads"], kv_heads=c["kv_heads"],
                                        about=f"Made on this PC with YSSLabs: {params / 1e6:.1f}M parameters, {step} steps",
                                        chat_template=tk.TEMPLATE)
            size = ggufwrite.write(self.dir / "model.gguf", meta, gguf_tensors(model))
            self.say("state", state="saved", text="Model file written", bytes=size, step=step)

        model.train()
        last_save, last_report, seen = time.time(), time.time(), 0
        every = max(1, job.get("report_every", 10))
        while step < steps and not self.stopped():
            for g in opt.param_groups:
                g["lr"] = lr_at(step)
            x, y = batch_of(train)
            _, loss = model(x, y)
            opt.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            step += 1
            seen += batch * T
            if step % every == 0 or step == steps:
                now = time.time()
                self.say("step", step=step, loss=round(float(loss), 4), lr=lr_at(step), tok_s=round(seen / max(now - last_report, 1e-3)),
                         mem=round(torch.cuda.max_memory_allocated() / 2**20) if dev == "cuda" else 0)
                last_report, seen = now, 0
            if step % job.get("eval_every", 200) == 0 or step == steps:
                v = evaluate()
                best = v if best is None else min(best, v)
                self.say("eval", step=step, val=round(v, 4), best=round(best, 4))
                self.say("sample", step=step, text=sample())
            if time.time() - last_save > job.get("save_secs", 300):
                save()
                last_save = time.time()
        save()
        export()
        self.say("state", state="stopped" if step < steps else "done", text="Stopped; it can carry on later" if step < steps else "Done", step=step)
        return 0


def main() -> int:
    site, folder = sys.argv[1], Path(sys.argv[2])
    run = None
    try:
        load_torch(site)
        run = Run(folder)
        return run.main()
    except Exception as e:  # noqa: BLE001  (the page shows it)
        msg = str(e) or type(e).__name__
        if "out of memory" in msg.lower():
            msg = "The graphics card ran out of memory. Unload the chat model, or pick a smaller size or fewer pieces at once"
        if run:
            run.say("state", state="error", text=msg)
        else:
            print(msg, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
