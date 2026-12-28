"""PyTorch for training models on this PC: which build fits this machine, and installing it after the person chose it.
Standard library only.

Two ways to train, both off until someone picks them (Repo → Tools and functions, Setup, or `ai software setup`):

  fast    on the NVIDIA graphics card. The build is picked for this card and driver (best_build): newer cards get the
          CUDA 13.0 build, older ones (GTX 900 / 10 series, Volta) the CUDA 12.6 build, the last that still runs them.
          A card or driver that none fits is shown greyed out, with what would make it fit.
  simple  on the processor. Works on any 64-bit Windows PC; much slower, fine for tiny models.

Every file is fixed here by address, size and SHA-256, checked while it downloads; a file that doesn't match is thrown
away. The wheels are unpacked into engine/torch/<way>/site (nothing is installed into Python itself), and a way only counts
as installed after PyTorch started from there once (and, for fast, saw the graphics card).

All builds are PyTorch 2.14.1, so a model trains the same either way and you can switch between them. 2.14 is the last
PyTorch with CUDA 12.x builds (PyTorch dev-discuss, "CUDA 12.6 wheels will no longer be published from 2.15"). To move
to another version: change BUILDS and DEPS together from download.pytorch.org/whl/<cuXXX>/torch/ and pypi.org/pypi/<name>/json.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

import atomic

TORCH = "2.14.1"
R2 = "https://download-r2.pytorch.org/whl/"
PYPI = "https://files.pythonhosted.org/packages/"
# name: label, file under R2, bytes, sha256, lowest compute capability, highest, lowest driver (Windows)
BUILDS = {
    "cu130": ("CUDA 13.0", f"cu130/torch-{TORCH}%2Bcu130-cp314-cp314-win_amd64.whl", 1998854405,
              "e25757e423be3c107a36d7495fa5aeb021b9ab506457cd7c7e068505f0283ae0", 7.5, 12.9, 580.0),
    "cu126": ("CUDA 12.6", f"cu126/torch-{TORCH}%2Bcu126-cp314-cp314-win_amd64.whl", 2623168985,
              "7297cd4c9cea15d93acb74cae927f5043705fb3570bad9e552adedc9ce2d6a77", 5.0, 9.0, 528.33),
    "cpu": ("processor", f"cpu/torch-{TORCH}%2Bcpu-cp314-cp314-win_amd64.whl", 125949396,
            "a93db7947d53caab62c2436205a60ddf9c3150c2e09eb9b24610c1c3f4cbaf99", 0, 0, 0),
}
# what PyTorch needs on Windows (its requires_dist), each a wheel for any platform except MarkupSafe
DEPS = (
    ("filelock", "4.7.0", "98/67/9a25620cfe8714d1cbc824dfa137726f51c3f96907d03481d59dc4b9a826/filelock-4.7.0-py3-none-any.whl", 250968,
     "4683ff145006a0a568ae9ebcacedab5b7c36974ff1852beb8d24eb543b68769b"),
    ("typing_extensions", "4.16.0", "49/d3/b8441a820a491ddfc024b0b0cf0393375b75ea13866d9c66727e54c2fc80/typing_extensions-4.16.0-py3-none-any.whl",
     45571, "481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8"),
    ("setuptools", "84.2.1", "ef/55/6dc6d6bb953bdfc52519a0059592c52b6e3b8ad51cf8256dffceb55b0610/setuptools-84.2.1-py3-none-any.whl", 876263,
     "ca140b45d5325a9478f880e351484f62fef15f336462e449ca0c03c873d589c2"),
    ("sympy", "1.14.0", "a2/09/77d55d46fd61b4a135c444fc97158ef34a095e5681d0a6c10b75bf356191/sympy-1.14.0-py3-none-any.whl", 6299353,
     "e091cc3e99d2141a0ba2847328f5479b05d94a6635cb96148ccb3f34671bd8f5"),
    ("mpmath", "1.4.1", "13/f2/abeec3db71d221ccd3cd89d206be1fabf5a3ee7178862f5fba23a59607e0/mpmath-1.4.1-py3-none-any.whl", 567787,
     "dc4f0ea2304480d4a9a48a94c1020571558ade522b44a6912efac63a586e140f"),
    ("networkx", "3.7", "7e/cd/fe58041e9011f307c490e3e17dd48cc516448f7c698a3f2d9d9d65d7e6a8/networkx-3.7-py3-none-any.whl", 2142205,
     "e3fd2c13a7814cee3746340d8d7f8598a67f16a58bf47fb7f8793fab6efca1b0"),
    ("jinja2", "3.1.6", "62/a1/3d680cbfd5f4b8f15abc1d571870c5fc3e594bb582bc3b64ea099db13e56/jinja2-3.1.6-py3-none-any.whl", 134899,
     "85ece4451f492d0c13c5dd7c13a64681a86afae63a5f347908daf103ce6d2f67"),
    ("MarkupSafe", "3.0.4", "80/f0/5792ff768a410f93ee3f84fc19345295ffc352d2c936b424cb37e514714c/markupsafe-3.0.4-cp314-cp314-win_amd64.whl", 14501,
     "c1bc67752d5f21013cfe430df4062441714eab79f65a6a05e01505957e9c35fe"),
    ("fsspec", "2026.9.0", "6c/c0/a98505f18594f1bce828bb159cec0fcf9860562f1a2c85913409fc8f3d9e/fsspec-2026.9.0-py3-none-any.whl", 221738,
     "8dd6e646e99ea382bd85f97a45e6b526a442d79423a7dc673f1e2756d05fcb5f"),
)
WAYS = ("fast", "simple")
TITLES = {"fast": "Training: Fast", "simple": "Training: Simple"}
MIN_GPU_MB = 2000


class KitError(Exception):
    pass


def parse_gpus(text: str) -> list[dict]:
    """nvidia-smi --query-gpu=name,memory.total,driver_version,compute_cap --format=csv,noheader,nounits."""
    out = []
    for line in (text or "").splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) < 4:
            continue
        try:
            out.append({"name": p[0], "mb": int(float(p[1])), "driver": p[2], "cc": float(p[3])})
        except ValueError:
            continue
    return out


def _driver(v: str) -> float:
    m = re.match(r"(\d+)\.(\d+)", v or "")
    return float(f"{m[1]}.{m[2]}") if m else 0.0


def best_build(gpus: list[dict]) -> dict:
    """{"build": name or None, "gpu": the card, "why": what is missing when none fits}. The best card counts."""
    if not gpus:
        return {"build": None, "gpu": None, "why": "Needs an NVIDIA graphics card. Simple works on any PC."}
    g = max(gpus, key=lambda x: (x["cc"], x["mb"]))
    d = _driver(g["driver"])
    if g["cc"] < 5.0:
        return {"build": None, "gpu": g, "why": f"The {g['name']} is too old for PyTorch (it needs a card from about 2014 or newer)."}
    if g["mb"] < MIN_GPU_MB:
        return {"build": None, "gpu": g, "why": f"The {g['name']} has {g['mb'] / 1024:.1f} GB; training needs at least 2 GB on the card."}
    for name in ("cu130", "cu126"):
        _, _, _, _, lo, hi, drv = BUILDS[name]
        if lo <= g["cc"] <= hi and d >= drv:
            return {"build": name, "gpu": g, "why": ""}
    need = 580 if g["cc"] > 9.0 else 528.33
    return {"build": None, "gpu": g, "why": f"Update the NVIDIA driver to {need:g} or newer (this PC has {g['driver']})."}


def files_for(build: str) -> list[dict]:
    label, path, size, sha = BUILDS[build][:4]
    return [{"name": f"PyTorch {TORCH} ({label})", "url": R2 + path, "size": size, "sha256": sha}] + \
           [{"name": f"{n} {v}", "url": PYPI + p, "size": s, "sha256": h} for n, v, p, s, h in DEPS]


def mb_of(build: str) -> int:
    return round(sum(f["size"] for f in files_for(build)) / 1e6)


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith("https://"):
            raise KitError("the download tried to leave https")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url: str, dest: Path, size: int, sha: str, stop=lambda: False, progress=lambda n: None, opener=None) -> None:
    """To dest, checking size and SHA-256 on the way; a wrong file is deleted. progress(bytes so far)."""
    opener = opener or urllib.request.build_opener(_HttpsOnly)
    part = Path(str(dest) + ".part")
    h, n = hashlib.sha256(), 0
    try:
        with opener.open(urllib.request.Request(url, headers={"User-Agent": "YSSLabs"}), timeout=60) as r, open(part, "wb") as f:
            while True:
                if stop():
                    raise KitError("stopped")
                b = r.read(1 << 20)
                if not b:
                    break
                n += len(b)
                if n > size:
                    raise KitError(f"{dest.name} is bigger than it should be")
                h.update(b)
                f.write(b)
                progress(n)
        if n != size or h.hexdigest() != sha:
            raise KitError(f"{dest.name} didn't match its checksum, so it was thrown away")
        part.replace(dest)
    except OSError as e:
        raise KitError(f"the download of {dest.name} broke off: {e}") from e
    finally:
        part.unlink(missing_ok=True)


def unpack(wheel: Path, site: Path) -> None:
    """A wheel is a zip of what goes into site-packages; *.data/purelib|platlib also go there, the rest isn't needed."""
    with zipfile.ZipFile(wheel) as z:
        for info in z.infolist():
            name = info.filename
            parts = name.split("/")
            if ".." in parts or name.startswith("/") or ":" in parts[0]:
                raise KitError(f"{wheel.name} has an odd path inside: {name[:80]}")
            if parts[0].endswith(".data"):
                if len(parts) < 3 or parts[1] not in ("purelib", "platlib"):
                    continue
                parts = parts[2:]
            target = site.joinpath(*parts)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)


CHECK = ("import json,sys;sys.path.insert(0,sys.argv[1]);import torch;c=torch.cuda.is_available();"
         "print(json.dumps({'torch':torch.__version__,'cuda':c,'gpu':torch.cuda.get_device_name(0) if c else '',"
         "'ok':bool(c and float(torch.ones(4,device='cuda').sum())==4) or not c}))")


class TrainKit:
    """Both ways, by name. `home` is the program's home (engine/torch/ goes there); `smi()` gives nvidia-smi's answer."""

    def __init__(self, home: Path, data_dir: Path, smi=None, python: str | None = None, opener=None, run=subprocess.run):
        self.root = Path(home) / "engine" / "torch"
        self.data_dir = Path(data_dir)
        self.smi = smi or _smi
        self.python = python or sys.executable
        self.opener, self.run = opener, run
        self.job: dict | None = None
        self.stop = False
        self.lock = threading.Lock()
        self._fit: dict | None = None

    # ---- what fits, what is here

    def fit(self, fresh: bool = False) -> dict:
        if self._fit is None or fresh:
            self._fit = best_build(parse_gpus(self.smi()))
        return self._fit

    def build_of(self, way: str) -> str | None:
        return "cpu" if way == "simple" else self.fit()["build"]

    def site(self, way: str) -> Path:
        return self.root / way / "site"

    def marker(self, way: str) -> dict | None:
        try:
            return json.loads((self.root / way / "installed.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def installed(self, way: str) -> bool:
        m = self.marker(way)
        return bool(m and m.get("torch", "").startswith(TORCH) and (self.site(way) / "torch").is_dir())

    def settings(self) -> dict:
        try:
            return json.loads((self.data_dir / "training" / "settings.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def active(self) -> str | None:
        """The way training uses now: the one chosen, else whichever is installed (fast first)."""
        have = [w for w in WAYS if self.installed(w)]
        want = self.settings().get("way")
        return want if want in have else (have[0] if have else None)

    def choose(self, way: str) -> str:
        if way not in WAYS or not self.installed(way):
            raise KitError("that way of training isn't installed")
        d = self.data_dir / "training"
        d.mkdir(parents=True, exist_ok=True)
        atomic.write_json(d / "settings.json", {**self.settings(), "way": way})
        return way

    def item(self, way: str) -> dict:
        """For the Repo's software list and the training page."""
        f, b = self.fit(), self.build_of(way)
        m = self.marker(way) or {}
        if way == "fast":
            what = (f"Trains on the graphics card ({f['gpu']['name']}). Much quicker." if f["gpu"] else "Trains on an NVIDIA graphics card. Much quicker.")
        else:
            what = "Trains on the processor. Works on any PC, slower: good for tiny models."
        return {"name": f"train_{way}", "way": way, "title": TITLES[way], "what": what, "can": b is not None, "why": "" if b else f["why"],
                "build": b, "build_label": BUILDS[b][0] if b else "", "mb": mb_of(b) if b else mb_of("cu126"),
                "installed": self.installed(way), "installed_build": m.get("build", ""), "gpu": f["gpu"],
                "better": bool(b and m.get("build") and m["build"] != b),
                "parts": [{"name": x["name"], "by": "the PyTorch project" if x["name"].startswith("PyTorch") else "its makers, from PyPI",
                           "source": "download.pytorch.org" if x["name"].startswith("PyTorch") else "pypi.org",
                           "size": f"{x['size'] / 1e6:.0f} MB" if x["size"] >= 1e6 else f"{x['size'] / 1e3:.0f} KB", "sha256": x["sha256"]}
                          for x in (files_for(b) if b else [])],
                "busy": bool(self.job and self.job.get("state") == "running" and self.job.get("way") == way),
                "step": (self.job or {}).get("step", "") if self.job and self.job.get("way") == way else ""}

    def view(self) -> dict:
        return {"ways": [self.item(w) for w in WAYS], "active": self.active(), "job": self.job_view()}

    def job_view(self) -> dict | None:
        return {k: v for k, v in self.job.items() if k != "thread"} if self.job else None

    # ---- installing

    def install(self, way: str, wait: bool = False, say=lambda t: None) -> dict:
        if way not in WAYS:
            raise KitError("unknown way of training")
        b = self.build_of(way)
        if not b:
            raise KitError(self.fit()["why"])
        with self.lock:
            if self.job and self.job["state"] == "running":
                raise KitError("PyTorch is being installed already")
            self.stop = False
            self.job = {"state": "running", "way": way, "build": b, "step": "Getting ready", "done": 0, "total": sum(f["size"] for f in files_for(b)),
                        "error": "", "since": time.time()}
        t = threading.Thread(target=self._install, args=(way, b, say), daemon=True)
        self.job["thread"] = t
        t.start()
        if wait:
            t.join()
        return self.job_view()

    def cancel(self) -> None:
        self.stop = True

    def _install(self, way: str, build: str, say) -> None:
        j = self.job
        base = self.root / way
        tmp, new = base / "download", base / "site.new"
        try:
            need = mb_of(build) * 3.2 * 1e6
            base.mkdir(parents=True, exist_ok=True)
            free = shutil.disk_usage(base).free
            if free < need:
                raise KitError(f"not enough free disk space: it needs about {need / 1e9:.1f} GB, {free / 1e9:.1f} GB are free")
            tmp.mkdir(exist_ok=True)
            shutil.rmtree(new, ignore_errors=True)
            new.mkdir()
            before = 0
            for f in files_for(build):
                j["step"] = f"Downloading {f['name']}"
                say(j["step"] + f" ({f['size'] / 1e6:.0f} MB)")
                wheel = tmp / f["url"].rsplit("/", 1)[1].replace("%2B", "+")
                download(f["url"], wheel, f["size"], f["sha256"], stop=lambda: self.stop,
                         progress=lambda n, b0=before: j.update(done=b0 + n), opener=self.opener)
                before += f["size"]
                j["step"] = f"Unpacking {f['name']}"
                unpack(wheel, new)
                wheel.unlink()
            j["step"] = "Trying it once"
            say(j["step"])
            got = self.try_site(new)
            if way == "fast" and not got.get("cuda"):
                raise KitError("PyTorch started, but couldn't use the graphics card. Updating the NVIDIA driver usually helps")
            old = base / "site"
            if old.exists():
                shutil.rmtree(old)
            new.replace(old)
            atomic.write_json(base / "installed.json", {"build": build, "torch": got["torch"], "gpu": got.get("gpu", ""), "at": time.time()})
            j.update(state="done", step="Installed")
        except Exception as e:  # noqa: BLE001  (shown beside it; nothing half-done is used)
            shutil.rmtree(new, ignore_errors=True)
            j.update(state="stopped" if self.stop else "error", error=str(e) or type(e).__name__, step="")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
            j["ended"] = time.time()

    def try_site(self, site: Path) -> dict:
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        r = self.run([self.python, "-c", CHECK, str(site)], capture_output=True, text=True, timeout=600, creationflags=flags)
        try:
            got = json.loads((r.stdout or "").strip().splitlines()[-1])
        except (ValueError, IndexError):
            raise KitError("PyTorch didn't start: " + ((r.stderr or "").strip().splitlines() or ["no answer"])[-1][:300]) from None
        if not got.get("ok"):
            raise KitError("PyTorch started, but a first sum on the graphics card went wrong")
        return got


def _smi() -> str:
    if not shutil.which("nvidia-smi"):
        return ""
    try:
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        return subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version,compute_cap", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=20, creationflags=flags).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
