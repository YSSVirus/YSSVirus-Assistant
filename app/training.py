"""Training models on this PC (Model Comparison & Training → Train a model). Standard library only: PyTorch runs in its own
process (trainer.py), installed by trainkit.py, never inside the gateway.

  - A run is a folder in data/training/runs/<id>: job.json, data.txt (the text, gathered here from the sources picked),
    progress.jsonl and the trainer's files. Runs are never deleted from the app: they are archived.
  - Sources: your own chats on this PC, the Lab's training data, the built-in prompt library, files from folders you
    shared with the assistant (the same checks as its tools), or pasted text.
  - Fast (graphics card): the chat model is unloaded while it trains when the card's memory is needed, and loaded again
    when training stops. It never starts while an answer is being written or a Lab test runs.
  - At the end (and when stopped) the trainer writes model.gguf; "Use in chats" adds it as a model and a profile.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

import atomic
import tokenizer

# size: label, what it is, config, pieces per step (batch), learning rate, steps
SIZES = {
    "tiny": ("Tiny", "About 1 million parameters. Learns spelling and short words; minutes on a processor.",
             {"dim": 128, "layers": 4, "heads": 4, "kv_heads": 4, "ffn": 384, "context": 512, "vocab": 2048}, 8, 3e-3, 2000),
    "small": ("Small", "About 6 million parameters. Short sentences in the style of your text.",
              {"dim": 256, "layers": 6, "heads": 8, "kv_heads": 4, "ffn": 768, "context": 512, "vocab": 4096}, 16, 1.5e-3, 5000),
    "medium": ("Medium", "About 30 million parameters. Needs a lot of text and hours; best with Fast.",
               {"dim": 512, "layers": 8, "heads": 8, "kv_heads": 4, "ffn": 1536, "context": 512, "vocab": 8192}, 16, 8e-4, 20000),
}
TEXT_EXT = {".txt", ".md", ".py", ".js", ".ts", ".html", ".css", ".json", ".csv", ".toml", ".yaml", ".yml", ".ps1", ".sh", ".c", ".h",
            ".cpp", ".java", ".rs", ".go", ".rb", ".php", ".xml", ".ini", ".log", ".tex", ".rst"}
MAX_TEXT = 50_000_000      # characters gathered at most (cutting them into pieces takes a while in Python)
MAX_FILES = 20_000
NAME_RX = re.compile(r"^[a-z0-9][a-z0-9._-]{0,30}$")


class TrainError(Exception):
    pass


def params_of(c: dict) -> int:
    d, hd = c["dim"], c["dim"] // c["heads"]
    per = 2 * d + d * d * 2 + 2 * d * c["kv_heads"] * hd + 3 * d * c["ffn"]
    return 2 * c["vocab"] * d + c["layers"] * per + d


def points(lines: list[dict], most: int = 400) -> list[list]:
    """The loss curve, thinned out evenly to at most `most` points: [[step, loss]]."""
    pts = [[x["step"], x["loss"]] for x in lines if x.get("t") == "step"]
    if len(pts) <= most:
        return pts
    k = len(pts) / most
    return [pts[int(i * k)] for i in range(most)] + [pts[-1]]


def read_progress(folder: Path) -> list[dict]:
    out = []
    try:
        with open(folder / "progress.jsonl", encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return out


def summary(lines: list[dict]) -> dict:
    """Where a run is, from what the trainer wrote."""
    st = next((x for x in reversed(lines) if x.get("t") == "state"), {})
    info = next((x for x in lines if x.get("t") == "state" and x.get("state") == "training"), {})
    steps = [x for x in lines if x.get("t") == "step"]
    evals = [x for x in lines if x.get("t") == "eval"]
    last = steps[-1] if steps else {}
    rate = 0.0
    recent = steps[-20:]
    if len(recent) >= 2 and recent[-1]["at"] > recent[0]["at"]:
        rate = (recent[-1]["step"] - recent[0]["step"]) / (recent[-1]["at"] - recent[0]["at"])
    total = info.get("steps") or 0
    return {"state": st.get("state", "starting"), "text": st.get("text", ""), "step": last.get("step", info.get("resumed", 0)), "steps": total,
            "loss": last.get("loss"), "val": evals[-1]["val"] if evals else None, "best": evals[-1].get("best") if evals else None,
            "tok_s": last.get("tok_s"), "steps_s": round(rate, 3), "eta_s": round((total - last.get("step", 0)) / rate) if rate and total else None,
            "params": info.get("params"), "pieces": info.get("pieces"), "device": info.get("device"), "gpu": info.get("gpu", ""),
            "mem_mb": last.get("mem", 0), "evals": [[x["step"], x["val"]] for x in evals],
            "samples": [{"step": x["step"], "text": x["text"]} for x in lines if x.get("t") == "sample"][-6:],
            "saved": next((x for x in reversed(lines) if x.get("t") == "state" and x.get("state") == "saved"), None)}


class Training:
    def __init__(self, gw, kit, trainer: Path | None = None, popen=subprocess.Popen):
        self.gw, self.kit = gw, kit
        self.trainer = trainer or Path(__file__).with_name("trainer.py")
        self.popen = popen
        self.proc = None
        self.run_id: str | None = None
        self.gave_back: dict | None = None   # the chat model unloaded for this run: {"profile"}
        self.lock = threading.Lock()

    @property
    def dir(self) -> Path:
        d = Path(self.gw.data_dir) / "training" / "runs"
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ---- the list

    def runs(self) -> list[dict]:
        out = []
        for f in self.dir.iterdir():
            try:
                job = json.loads((f / "job.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            s = summary(read_progress(f))
            if self.run_id != f.name and s["state"] in ("starting", "pieces", "reading", "training"):
                s["state"], s["text"] = "stopped", "Stopped; it can carry on later" if (f / "ckpt.pt").exists() else "Stopped before training began"
            out.append({"id": f.name, "name": job["name"], "size": job["size"], "way": job["way"], "created": job["created"], "parent": job.get("parent"),
                        "archived": bool(job.get("archived")), "model": job.get("model"), "has_model": (f / "model.gguf").exists(),
                        "can_resume": (f / "ckpt.pt").exists(), "running": self.run_id == f.name, **{k: s[k] for k in ("state", "text", "step", "steps", "loss", "val", "params")}})
        return sorted(out, key=lambda r: r["created"], reverse=True)

    def view(self) -> dict:
        return {"kit": self.kit.view(), "sizes": {k: {"label": v[0], "what": v[1], "params": params_of(v[2]), "steps": v[5], **v[2]} for k, v in SIZES.items()},
                "runs": self.runs(), "running": self.run_id, "gave_back": self.gave_back}

    def detail(self, rid: str) -> dict:
        f = self.folder(rid)
        lines = read_progress(f)
        job = json.loads((f / "job.json").read_text(encoding="utf-8"))
        return {"id": rid, "job": {k: v for k, v in job.items() if k != "parent_dir"}, "curve": points(lines), **summary(lines),
                "running": self.run_id == rid, "has_model": (f / "model.gguf").exists(), "can_resume": (f / "ckpt.pt").exists()}

    def folder(self, rid: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{12}", rid or ""):
            raise TrainError("unknown run")
        f = self.dir / rid
        if not (f / "job.json").exists():
            raise TrainError("unknown run")
        return f

    # ---- gathering the text

    def gather(self, sources: list[dict], who: dict) -> tuple[str, list[str]]:
        parts, said, total = [], [], 0

        def add(text: str, what: str) -> bool:
            nonlocal total
            text = text.strip()
            if not text:
                return True
            if total + len(text) > MAX_TEXT:
                text = text[:MAX_TEXT - total]
            parts.append(text)
            total += len(text)
            said.append(what)
            return total < MAX_TEXT

        for s in sources:
            kind = s.get("kind")
            if kind == "text":
                add(str(s.get("text") or ""), "pasted text")
            elif kind == "chats":
                d = self.gw.user_chats(who) if getattr(self.gw, "chats_dir", None) else None
                n = 0
                for f in sorted(d.glob("*.json")) if d else []:
                    try:
                        c = json.loads(f.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        continue
                    msgs = [{"role": m.get("role"), "content": m["content"]} for m in c.get("messages") or []
                            if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str) and m["content"].strip()]
                    if msgs:
                        n += 1
                        if not add(tokenizer.chat_text(msgs), ""):
                            break
                said = [x for x in said if x]
                said.append(f"{n} of your chats")
            elif kind == "dataset":
                import lab
                name = str(s.get("name") or "")
                try:
                    rows = lab.dataset(self.gw.data_dir, name)
                except Exception as e:  # noqa: BLE001
                    raise TrainError(f"the training data '{name}' can't be read: {e}") from e
                for r in rows:
                    if r.get("messages") and r.get("rating", 0) >= 0:
                        add(tokenizer.chat_text(r["messages"]), "")
                said = [x for x in said if x]
                said.append(f"training data '{name}' ({len(rows)} examples)")
            elif kind == "prompts":
                import promptlib
                text = "\n\n\n".join(f"{p.get('title', '')}\n{p.get('what', '')}\n{p.get('text', '')}" for p in promptlib.ready())
                add(text, "the built-in prompt library")
            elif kind == "files":
                scope = self.gw.tool_scope(who)
                n = 0
                for raw in s.get("paths") or []:
                    try:
                        root = Path(scope.check(str(raw)))
                    except Exception as e:  # noqa: BLE001  (outside the shared folders, or protected)
                        raise TrainError(f"{raw}: {e}") from e
                    files = [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file())[:MAX_FILES]
                    for p in files:
                        if p.suffix.lower() not in TEXT_EXT:
                            continue
                        try:
                            scope.check(str(p))
                            t = p.read_text(encoding="utf-8", errors="replace")
                        except Exception:  # noqa: BLE001  (protected or unreadable: left out)
                            continue
                        n += 1
                        if not add(t, ""):
                            break
                said = [x for x in said if x]
                said.append(f"{n} files")
            else:
                raise TrainError("unknown kind of text")
        text = "\n\n\n".join(parts)
        if len(text) < 2000:
            raise TrainError("there is too little text to learn from (at least a few pages are needed)")
        return text, said

    # ---- starting and stopping

    def start(self, data: dict, who: dict) -> dict:
        way = data.get("way") or self.kit.active()
        if way not in ("fast", "simple") or not self.kit.installed(way):
            raise TrainError("pick and install a way of training first: Fast or Simple")
        parent = data.get("parent")
        with self.lock:
            if self.proc and self.proc.poll() is None:
                raise TrainError("a model is being trained already; stop it first")
            if parent:
                pf = self.folder(parent)
                pjob = json.loads((pf / "job.json").read_text(encoding="utf-8"))
                if not (pf / "ckpt.pt").exists():
                    raise TrainError("that model has nothing saved to carry on from")
                size, cfg, name = pjob["size"], pjob["config"], pjob["name"]
            else:
                size = data.get("size") if data.get("size") in SIZES else "tiny"
                cfg = dict(SIZES[size][2])
                name = str(data.get("name") or "").strip().lower()
                if not NAME_RX.match(name):
                    raise TrainError("give it a short name: small letters, digits, dots and dashes")
            label, _, _, batch, lr, steps = SIZES[size]
            steps = int(data.get("steps") or steps)
            if not 10 <= steps <= 1_000_000:
                raise TrainError("steps must be between 10 and 1,000,000")
            text, said = self.gather(data.get("sources") or [], who)
            free = self.free_card(way, data.get("free_card", True), who)
            rid = uuid.uuid4().hex[:12]
            f = self.dir / rid
            f.mkdir()
            (f / "data.txt").write_text(text, encoding="utf-8")
            job = {"name": name, "size": size, "config": cfg, "way": way, "steps": steps, "batch": int(data.get("batch") or batch),
                   "lr": float(data.get("lr") or lr) * (0.5 if parent else 1), "prompt": str(data.get("prompt") or "")[:200],
                   "sources": said, "chars": len(text), "created": time.time(), "by": who.get("name", ""),
                   "parent": parent, "parent_dir": str(self.folder(parent)) if parent else None,
                   "eval_every": max(50, steps // 40), "report_every": max(1, steps // 1000)}
            atomic.write_json(f / "job.json", job)
            self.launch(rid, way)
            self.gave_back = free
            self.log(who, "training started", run=rid, name=name, size=size, way=way, steps=steps, sources=", ".join(said))
        return self.detail(rid)

    def launch(self, rid: str, way: str) -> None:
        flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS if os.name == "nt" else 0
        f = self.dir / rid
        (f / "stop").unlink(missing_ok=True)
        err = open(f / "trainer.log", "ab")
        self.proc = self.popen([self.kit.python, str(self.trainer), str(self.kit.site(way)), str(f)], stdout=err, stderr=err, creationflags=flags,
                               cwd=str(self.trainer.parent))
        self.run_id = rid
        threading.Thread(target=self._watch, args=(self.proc, rid, err), daemon=True).start()

    def resume(self, rid: str, who: dict) -> dict:
        f = self.folder(rid)
        job = json.loads((f / "job.json").read_text(encoding="utf-8"))
        with self.lock:
            if self.proc and self.proc.poll() is None:
                raise TrainError("a model is being trained already; stop it first")
            if not (f / "ckpt.pt").exists():
                raise TrainError("nothing was saved yet to carry on from")
            way = self.kit.active() if not self.kit.installed(job["way"]) else job["way"]
            if not way:
                raise TrainError("PyTorch isn't installed anymore")
            if way != job["way"]:
                job["way"] = way
                atomic.write_json(f / "job.json", job)
            self.gave_back = self.free_card(way, True, who)
            self.launch(rid, way)
            self.log(who, "training resumed", run=rid, name=job["name"], way=way)
        return self.detail(rid)

    def stop(self, rid: str, who: dict) -> dict:
        f = self.folder(rid)
        if self.run_id == rid and self.proc and self.proc.poll() is None:
            (f / "stop").write_text("stop", encoding="utf-8")
            self.log(who, "training stopped", run=rid)
        return self.detail(rid)

    def _watch(self, proc, rid: str, err) -> None:
        proc.wait()
        err.close()
        with self.lock:
            if self.run_id == rid:
                self.run_id = None
            back, self.gave_back = self.gave_back, None
        f = self.dir / rid
        lines = read_progress(f)
        if proc.returncode and not any(x.get("state") == "error" for x in lines if x.get("t") == "state"):
            try:
                tail = (f / "trainer.log").read_text(encoding="utf-8", errors="replace").strip().splitlines()[-1:]
            except OSError:
                tail = []
            with open(f / "progress.jsonl", "a", encoding="utf-8") as p:
                p.write(json.dumps({"t": "state", "at": time.time(), "state": "error", "text": (tail or ["the trainer stopped"])[0][:400]}) + "\n")
        self.log(None, "training ended", run=rid, state=summary(read_progress(f))["state"])
        if back:
            self.gw.load(back["profile"])

    def free_card(self, way: str, want: bool, who: dict) -> dict | None:
        """Fast: unload the chat model of this PC while training needs the card. Returns what to load again afterwards."""
        gw = self.gw
        if way != "fast" or not want or getattr(gw, "relay", None):
            return None
        if gw.gen_live:
            raise TrainError("an answer is being written; start training when it is done")
        lab = any(j is not None and j.state["state"] in ("queued", "running") for j in (getattr(gw, "lab_run", None), getattr(gw, "lab_gen", None)))
        if lab:
            raise TrainError("a Lab test is running; start training when it is done")
        st = gw.ctl.read_state()
        prof = st.get("profile") if st.get("engine") else None
        if not prof or (st.get("engine") or {}).get("runtime") != "native":
            return None
        code, out = gw.unload("training")
        if code != 200:
            raise TrainError((out.get("error") or {}).get("message", "the chat model couldn't be unloaded"))
        self.log(who, "chat model unloaded for training", profile=prof)
        return {"profile": prof}

    # ---- afterwards

    def use_in_chats(self, rid: str, who: dict) -> dict:
        """Adds model.gguf as a model (models/trained__<name>/model.gguf) and a profile with the same name."""
        import config_edit
        f = self.folder(rid)
        job = json.loads((f / "job.json").read_text(encoding="utf-8"))
        if not (f / "model.gguf").exists():
            raise TrainError("there is no model file yet: it is written when training stops or ends")
        if self.run_id == rid:
            raise TrainError("stop the training first")
        cfg = self.gw.ctl.load_config(self.gw.cfg["_path"])
        name = job.get("model") or self._free_name(cfg, job["name"])
        dest = self.gw.ctl.dir_of(cfg, "models_dir") / f"trained__{name}"
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f / "model.gguf", dest / "model.gguf.part")
        atomic.replace(dest / "model.gguf.part", dest / "model.gguf")
        path = Path(cfg["_path"])
        if name not in cfg.get("models", {}):
            config_edit.save(path, self.gw.data_dir, "models", name, {"local": name, "context": max(512, job["config"]["context"]), "gpu_layers": 99,
                             "note": f"Made on this PC ({SIZES[job['size']][0]}, {job['steps']} steps)"}, new=True)
        if name not in self.gw.ctl.load_config(cfg["_path"]).get("profiles", {}):
            config_edit.save(path, self.gw.data_dir, "profiles", name, {"model": name, "description": f"{name}: a model made on this PC",
                             "temperature": 0.8, "top_p": 0.95}, new=True)
        job["model"] = name
        atomic.write_json(f / "job.json", job)
        self.gw.reload_settings(self.gw.ctl.load_config(cfg["_path"]))
        self.log(who, "trained model added", run=rid, model=name)
        return {"model": name, "profile": name}

    def _free_name(self, cfg: dict, base: str) -> str:
        name, n = base, 2
        while name in cfg.get("models", {}) or name in cfg.get("profiles", {}):
            name, n = f"{base[:34]}-{n}", n + 1
        return name

    def archive(self, rid: str, on: bool) -> dict:
        f = self.folder(rid)
        if self.run_id == rid:
            raise TrainError("stop the training first")
        job = json.loads((f / "job.json").read_text(encoding="utf-8"))
        job["archived"] = bool(on)
        atomic.write_json(f / "job.json", job)
        return self.detail(rid)

    def log(self, who, action: str, **more) -> None:
        try:
            self.gw.activity.add("training", action, who or {}, "", **more)
        except Exception:  # noqa: BLE001  (the log never stops training)
            pass

    def after_start(self) -> None:
        """The gateway started again: a model unloaded for a run that ended meanwhile isn't ours to load anymore."""
        self.run_id, self.proc = None, None
