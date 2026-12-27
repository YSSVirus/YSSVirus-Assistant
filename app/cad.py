"""CAD models: made from a CadQuery script, or opened from a file (STEP, IGES, BREP, STL, DXF), measured, drawn as pictures,
cut open and saved in other formats. Standard library only on this side.

The work is done by cadbox.py in a container of its own inside Docker's virtual machine: no network, no rights, a read-only
system, and no folder of this PC. What is needed goes in through a pipe, only files with known names come back. The script is a
program a model wrote, so nothing that comes back is trusted. When memory is short the box draws coarser and in steps
instead of giving up (cadbox.py), and a run that was ended for lack of memory is tried once more that way.

What was made is kept in data/cad/<id>/ for a while, so the person can turn it in the page (`Kept`). The Lab's box has the
same tool on its own files (boxtools.py). CadQuery itself is installed only after a person's yes (CadKit).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import tarfile
import threading
import time
import uuid
from pathlib import Path

import browserkit
import sandbox
from decompile import VM_ASK, is_vm

# Read on 2026-12-27 from pypi.org. CadQuery 2.8 needs OpenCascade 7.9, and that one exactly this VTK.
# (name, version, made by, path under browserkit.PYPI, bytes, sha256)
PACKAGES = (
    ("cadquery", "2.8.0", "the CadQuery project",
     "42/3c/57a6c1683576c9a626207399972c2e83420dc6f87c239446190021d649db/cadquery-2.8.0-py3-none-any.whl",
     201893, "0acaddf36415551c26c3f8237907980ba86c277e211c32398121c839f719c81f"),
    ("cadquery-ocp", "7.9.3.1", "the CadQuery project (the OpenCascade engine)",
     "92/dd/34c253145b0ce21feefef5e855ea376162c25342a243ec625ae993978328/cadquery_ocp-7.9.3.1-cp312-cp312-manylinux_2_31_x86_64.whl",
     67791146, "8f8810f39a15f41b8d696f2d19e17116a5519d8ef5d837b84ab6de9ffd4e674b"),
    ("cadquery-ocp-proxy", "7.9.3.1", "the CadQuery project",
     "a6/84/566162a2fe2c6f5519bf6c9f8ca9535173cee42cc6d547d02c27b28c3402/cadquery_ocp_proxy-7.9.3.1-py3-none-any.whl",
     3263, "8259b53668784b682fe2e4a6c1fed8293886d52bf6c3b2ecc2aec986c49e92d7"),
    ("vtk", "9.5.2", "Kitware",
     "c5/6c/e5544c77b568bfbcc3592fb5e23a5dee8e84df9ee316230509362fb6d432/vtk-9.5.2-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
     112292112, "454711c51038824ddc75f955e1064c4e214b452c2e67083f01a8b43fc0ed62cb"),
    ("casadi", "3.8.2", "the CasADi project",
     "4f/29/50f0e1e8c114813d25463f8753ff9f8a06a7c5358d9890e60950a1acc133/casadi-3.8.2-cp311-abi3-manylinux2014_x86_64.whl",
     92352869, "e7565f06da49f5d097c57eba0f1f53b86242dd6c876c5aea5193f03364a02a14"),
    ("scipy", "1.18.1", "the SciPy project",
     "df/64/ff35eb9e54894cf471ff4716abd3c81eb0a0626869217ce3e6ba4ccf17d7/scipy-1.18.1-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
     35344199, "f55fa87b6c612ecd6b058f167c53231b1d14e412efe361d3d6e38b3631c73218"),
    ("numba", "0.68.1", "the Numba project",
     "43/23/0813ab091f60403c33cb741392ae77db13324587748df6f52167bf3a2404/numba-0.68.1-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
     3890001, "8b33fee239194b9b6cb9b176f3c2563b94e5882fd846748ad0cf960daeee5406"),
    ("llvmlite", "0.50.0", "the Numba project",
     "4c/72/22b6449e15bec4cc86c62b659e6c625ab777d01e87aaec717ecef440f87a/llvmlite-0.50.0-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
     59696588, "d501e5103076b9a14be885d2574dc2f6793171aa54a853d1244e011d476f1399"),
    ("numpy", "2.5.5", "the NumPy project",
     "99/61/522b973ba38987b22a4a71beaed2ea6ac9fd4f687baaa2bc9a45100625e0/numpy-2.5.5-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
     15720599, "704d819265e5d1064d932968e9ee85fff2103ccc78c05b878c06943ba27b8507"),
    ("ezdxf", "1.4.5", "the ezdxf project",
     "d5/e7/1f8f3e2ff4a736f86654f20d25d7cfc63d74d8ad09609120b0ada9f4146e/ezdxf-1.4.5-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
     6190473, "0b2b1bd330a4919433434585a363dc981e0d62833f3bde3582b40bedc0b31425"),
    ("fonttools", "4.69.1", "the fontTools project",
     "43/ef/3575cacafe63d7d78b639e815bb3637cd0a66c6365efc5aed636a92cdb12/fonttools-4.69.1-py3-none-any.whl",
     1301769, "20e9dfac71694d9eeae48bb53c877bdf43b914794d69a769940728a1929cc835"),
    ("nlopt", "2.11.0", "the NLopt project",
     "d0/0d/9f826469fdc6dd21f18c52dbe209b2c7a29b71d2b6bb21f494bcc7260085/nlopt-2.11.0-cp312-cp312-manylinux_2_24_x86_64.manylinux_2_28_x86_64.whl",
     402848, "b7ea0d34cb00ed71fb032ff24a1b5599a61ca0101984c3fdfd954eca569e8ad2"),
    ("multimethod", "1.12", "the multimethod project",
     "af/98/cff14d53a2f2f67d7fe8a4e235a383ee71aba6a1da12aeea24b325d0c72a/multimethod-1.12-py3-none-any.whl",
     10646, "fd0c473c43558908d97cc06e4d68e8f69202f167db46f7b4e4058893e7dbdf60"),
    ("runtype", "0.5.3", "the runtype project",
     "80/db/879902580d720925092c86eaab2ceee7493e2fadbb5b718f54289b04d277/runtype-0.5.3-py3-none-any.whl",
     31944, "ea8cc6828217ebfda5c159dce969e832efd865a09d6ad1fc993f5bf5e1a627ee"),
    ("pyparsing", "3.3.4", "the pyparsing project",
     "ec/8b/ce4d6756098c77d74e9a6d7c9c3f705d72c66f9e05f4af7a0305c6a2dbb3/pyparsing-3.3.4-py3-none-any.whl",
     124815, "908d480b884e4c8418067f47abf4c4a90ac920b2b4e9436d6ca18080337b2dac"),
    ("typing_extensions", "4.16.0", "the Python typing project",
     "49/d3/b8441a820a491ddfc024b0b0cf0393375b75ea13866d9c66727e54c2fc80/typing_extensions-4.16.0-py3-none-any.whl",
     45571, "481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8"),
    ("pillow", "13.0.0", "the Pillow project",
     "e6/99/fdf65cc539e266ab93546c261bdf98411fe165c6e4e13f9dbf597097192b/pillow-13.0.0-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
     7144542, "42d63be3af4f9b951b199b0a9d23365d37ab14687e6d77b74940432c8515c4ca"),
)
MB = round(sum(p[4] for p in PACKAGES) / 1e6)
DOCKERFILE = (f"FROM {browserkit.IMAGE}\nUSER root\nCOPY wheels /tmp/wheels\n"
              "RUN python3 -m pip install --no-index --no-deps --no-cache-dir --break-system-packages /tmp/wheels/*.whl && rm -rf /tmp/wheels\n")
KIT = hashlib.sha256((DOCKERFILE + json.dumps(PACKAGES)).encode()).hexdigest()[:12]
IMAGE = f"yss-cad:{KIT}"
NOT_INSTALLED = ("the CAD tools aren't installed on this PC yet. An admin can install them: Settings → Tools → CAD models → Install "
                 "(or say yes when the app asks). Don't try to install them another way")
NO_VM = ("this only runs inside a virtual machine, and Docker on this PC doesn't use one. On Windows it does by itself; "
         "on Linux use Docker Desktop")
BOX = Path(__file__).with_name("cadbox.py")


class CadError(Exception):
    """Why it didn't work. The message is for the person and the model."""


class CadKit(browserkit.Kit):
    """CadQuery and what it needs on top of the isolated browser's image (`browser`: its Kit, installed first when missing)."""
    name, missing, file = "the CAD tools", NOT_INSTALLED, "cad-kit.json"

    def __init__(self, browser: browserkit.Kit, *a, **kw):
        super().__init__(*a, **kw)
        self.browser = browser

    @property
    def image(self) -> str:
        return IMAGE

    def parts(self, arch: str = "amd64") -> list[dict]:
        own = [{"name": f"{n} {v}", "by": by, "source": "pypi.org", "size": browserkit._mb(size), "sha256": sha}
               for n, v, by, _p, size, sha in PACKAGES]
        return own + ([] if self.browser.installed(docker_up=False) else self.browser.parts(arch))

    def question(self) -> list[str]:
        first = "" if self.browser.installed(docker_up=False) else \
            f" The isolated browser it is built on isn't here yet and comes first (about {browserkit.BASE_MB / 1000:.0f} GB, from Microsoft)"
        return ["The CAD tools (CadQuery) aren't installed on this PC yet. They are installed once, then this goes on",
                f"It downloads {len(PACKAGES)} packages, about {MB} MB in all, from pypi.org, Python's official package site: CadQuery, the "
                f"OpenCascade engine, VTK for the pictures, and what they need.{first}",
                "Every file is checked against a fixed SHA-256 checksum before it is used. It runs in Docker's virtual machine, without "
                "internet and without access to your folders; nothing is installed in Windows itself"]

    def _make(self, step, stop) -> None:
        step("Checking Docker")
        arch = (self._run("ask Docker", "version", "--format", "{{.Server.Arch}}", timeout=30).stdout or b"").decode().strip()
        if arch != "amd64":
            raise browserkit.KitError(f"the CAD tools aren't available for this processor ({arch})")
        if not is_vm((self._run("ask Docker", "info", "--format", VM_ASK, timeout=30).stdout or b"").decode("utf-8", "replace")):
            raise browserkit.KitError(NO_VM)
        self.data_dir.mkdir(parents=True, exist_ok=True)   # Setup on a new PC gets here before the app ever ran
        if shutil.disk_usage(self.data_dir).free < 6 * 2**30:
            raise browserkit.KitError("this needs about 6 GB of free disk space while it is put together")
        if not self.browser.installed(fresh=True):
            step("Installing the isolated browser first")
            self.browser.install(say=step, stop=stop)
        tmp = self.data_dir / f"cad-setup-{uuid.uuid4().hex[:8]}"
        new = f"yss-cad:new-{uuid.uuid4().hex[:8]}"
        (tmp / "wheels").mkdir(parents=True)
        try:
            got = 0
            for name, version, _by, path, size, sha in PACKAGES:   # one at a time to the disk: together they are 400 MB
                step(f"Downloading {name} {version} ({browserkit._mb(size)}) from pypi.org and checking it; {got // 10**6} of {MB} MB done")
                (tmp / "wheels" / path.rsplit("/", 1)[1]).write_bytes(browserkit.fetch(browserkit.PYPI + path, size, sha, self.opener, stop))
                got += size
            (tmp / "Dockerfile").write_text(DOCKERFILE, encoding="utf-8", newline="\n")
            step("Putting it together (no network, a few minutes)")
            self._run("put the CAD tools together", "build", "--network", "none", "-t", new, str(tmp), timeout=1800)
            step("Making and drawing one small part to check it")
            job = {"code": PROBE, "save": ["step", "stl"], "views": ["iso", "top"]}
            r = self.docker(*argv(f"yss-cad-{uuid.uuid4().hex[:10]}", new, 2048), timeout=300, stdin=pack_bytes(job))
            files = take(r.stdout or b"") if r is not None else {}
            info = json.loads(files.get("info.json") or b"{}")
            if abs(info.get("volume", 0) - 5607.3) > 1 or not all(files.get(x) for x in ("view.png", "model.ply", "out.step", "out.stl")):
                said = info.get("error") or ((r.stderr or b"").decode("utf-8", "replace").strip().splitlines() or ["it gave no reason"])[-1] if r else "no answer in time"
                raise browserkit.KitError(f"the CAD tools were put together but don't work, so they aren't used: {said[-300:]}")
            self._run("finish the CAD tools", "tag", new, IMAGE, timeout=30)
        finally:
            self.docker("image", "rm", new, timeout=120)      # only this name; the finished image keeps its own
            shutil.rmtree(tmp, ignore_errors=True)            # the folder made above, nothing else


PROBE = 'import cadquery as cq\nresult = cq.Workplane("XY").box(40, 30, 5).faces(">Z").workplane().hole(10)\n'

# ------------------------------------------------------------------------------------------------ the box

FILES = ("step", "stp", "iges", "igs", "brep", "brp", "stl", "obj", "ply", "3mf", "dxf")       # what can be opened
SAVES = ("step", "stl", "3mf", "glb", "brep", "dxf", "svg", "ply", "obj", "png")                 # what can be saved
SOLID = ("step", "stp", "iges", "igs", "brep", "brp")                                          # the page can't draw these itself
VIEWS = ("iso", "front", "back", "left", "right", "top", "bottom", "iso_back", "iso_below")
FIRST_VIEWS = ["iso", "front", "right", "top"]
MAX_MB, MAX_CODE = 100, 200_000
MEMORY, MORE = 2048, 3072       # MB for the box; what a second try may have, when Docker's machine has it
SECS = 420
KEEP, KEEP_MB = 60, 1500        # models kept to look at, the oldest make room
_BACK = {"info.json": 4, "view.png": 12, "model.ply": 160, **{f"out.{k}": 200 for k in SAVES}}   # MB: what may come back
BOOT = "import sys;b=sys.stdin.buffer;exec(compile(b.read(int(b.readline())),'cadbox.py','exec'),{'__name__':'__main__'})"
_ID = re.compile(r"[0-9a-f]{16}")
_vm: dict = {}


def argv(name: str, image: str, mb: int, cpus: float | None = None) -> list[str]:
    return ["run", "--rm", "-i", "--name", name, "--init", "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--read-only", "--tmpfs", "/tmp:rw,nosuid,nodev,size=700m", "--pids-limit", "256", "--memory", f"{mb}m", "--memory-swap", f"{mb}m",
            "--cpus", str(cpus or sandbox.SETTINGS["cpus"]), "--user", "1000:1000", "-e", "HOME=/tmp", "-e", "NUMBA_DISABLE_JIT=1", "--pull", "never",
            image, "python3", "-I", "-c", BOOT]


def _pack(to, job: dict, file: Path | None = None) -> None:
    code = BOX.read_bytes()
    to.write(f"{len(code)}\n".encode() + code)
    with tarfile.open(fileobj=to, mode="w|") as t:
        def add(name: str, f, size: int) -> None:
            i = tarfile.TarInfo(name)
            i.size, i.mode = size, 0o644
            t.addfile(i, f)
        data = json.dumps(job).encode()
        add("job.json", io.BytesIO(data), len(data))
        if file:
            with open(file, "rb") as f:
                add(f"in.{job['ext']}", f, os.fstat(f.fileno()).st_size)


def pack_bytes(job: dict) -> bytes:
    out = io.BytesIO()
    _pack(out, job)
    return out.getvalue()


def take(data) -> dict[str, bytes]:
    """The results that came back: only plain files with the names we know, each up to its size."""
    out = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(data) if isinstance(data, bytes) else data, mode="r|") as t:
            for i in t:
                if i.name in _BACK and i.isreg() and i.size <= _BACK[i.name] * 2**20:
                    out[i.name] = t.extractfile(i).read()
    except (tarfile.TarError, EOFError):
        pass   # it ended early: what came whole counts
    return out


def _talk(args: list[str], name: str, job: dict, file: Path | None, timeout: int, run_id: str) -> tuple[dict, int | None, str]:
    """One run: (files, exit code, what it said as an error). The real one: tests replace it."""
    kw = {"creationflags": 0x08000000} if os.name == "nt" else {}
    if run_id:
        sandbox._register(run_id, {"kind": "docker", "name": name})
    p = subprocess.Popen(sandbox.DOCKER + args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    got: list = [{}, b""]

    def feed() -> None:
        try:
            _pack(p.stdin, job, file)
        except (OSError, ValueError, tarfile.TarError):
            pass   # it ended first: its own words say why
        finally:
            try:
                p.stdin.close()
            except OSError:
                pass

    def read() -> None:
        got[0] = take(p.stdout)
        while p.stdout.read(1 << 16):
            pass

    def hear() -> None:
        while b := p.stderr.read(4096):
            got[1] = (got[1] + b)[-4000:]
    threads = [threading.Thread(target=t, daemon=True) for t in (feed, read, hear)]
    for t in threads:
        t.start()
    late, stopped, end = False, False, time.monotonic() + timeout
    try:
        while True:
            try:
                p.wait(.5)
                break
            except subprocess.TimeoutExpired:
                late = time.monotonic() > end
                if late or run_id and run_id in sandbox._stop:
                    sandbox._exec(sandbox.DOCKER + ["kill", name], timeout=20)
                    if late:
                        try:
                            p.wait(20)
                        except subprocess.TimeoutExpired:
                            p.kill()
                        break
    finally:
        if run_id:
            stopped = sandbox._unregister(run_id)
        for t in threads:
            t.join(30)
        for f in (p.stdout, p.stderr):
            f.close()
    if stopped:
        raise CadError("stopped by the person")
    if late:
        raise CadError(f"it wasn't done after {timeout // 60} minutes, so it was stopped. Make the model simpler: fewer repeated details, no real threads, "
                       "cut many holes in one step")
    return got[0], p.returncode, got[1].decode("utf-8", "replace")


def vm_mb() -> int:
    """The memory of Docker's machine in MB; raises when Docker has no machine of its own."""
    if _vm.get("until", 0) < time.monotonic():
        r = sandbox._exec(sandbox.DOCKER + ["info", "--format", VM_ASK + " | {{.MemTotal}}"], timeout=30)
        said = (r.stdout or b"").decode("utf-8", "replace") if r is not None else ""
        if not is_vm(said):
            raise CadError(NO_VM)
        m = re.search(r"\| (\d+)\s*$", said)
        _vm.update(until=time.monotonic() + 600, mb=int(m[1]) // 2**20 if m else 4096)
    return _vm["mb"]


def why(files: dict, code: int | None, err: str) -> str:
    """Why there is no answer, in words, or "" when there is one."""
    try:
        info = json.loads(files.get("info.json") or b"")
        return str(info.get("error") or "")
    except ValueError:
        pass
    if code == 137:
        return "memory"
    last = next((x.strip() for x in reversed(err.splitlines()) if x.strip()), "")
    return last[-300:] or f"the CAD box ended with code {code} and gave no reason"


def box(job: dict, file: Path | None = None, run_id: str = "", timeout: int = SECS) -> dict[str, bytes]:
    """Do one job in a new box. When memory runs out it is done once more: coarser, and with more room when there is any."""
    if file and file.stat().st_size > MAX_MB * 2**20:
        raise CadError(f"this file is over {MAX_MB} MB, too big to open here")
    if not sandbox.ensure_docker(run_id=run_id):
        raise CadError("Docker isn't running (Settings → Software library → Docker, or open Docker Desktop)")
    r = sandbox._exec(sandbox.DOCKER + ["image", "inspect", IMAGE], timeout=30)
    if r is None or r.returncode:
        raise CadError(NOT_INSTALLED)
    has = vm_mb()
    tries = [(min(MEMORY, max(768, has - 700)), False), (min(MORE, max(768, has - 500)), True)]
    for mb, light in tries:
        name = f"yss-cad-{uuid.uuid4().hex[:10]}"
        files, code, err = _talk(argv(name, IMAGE, mb), name, {**job, "light": light}, file, timeout, run_id)
        bad = why(files, code, err)
        if bad != "memory":
            break
    if bad == "memory":
        raise CadError(f"making this shape alone needs more than {tries[-1][0]} MB of memory, also on a second try with more room. Make it simpler: fewer repeated "
                       "details (one tooth or hole pattern at a time), no real threads, no very fine text")
    if bad:
        raise CadError(bad)
    return files


# ------------------------------------------------------------------------------------------------ kept to look at

class Kept:
    """What was made, for the person to turn in the page: data/cad/<id>/ (model.ply, view.png, info.json)."""

    def __init__(self, data_dir: Path):
        self.base = Path(data_dir) / "cad"

    def add(self, files: dict, name: str, script: str = "", person: str = "") -> str:
        i = secrets.token_hex(8)
        d = self.base / i
        d.mkdir(parents=True)
        for n in ("model.ply", "view.png"):
            if files.get(n):
                (d / n).write_bytes(files[n])
        if script:
            (d / "script.py").write_text(script, encoding="utf-8", newline="\n")
        (d / "about.json").write_text(json.dumps({"name": name, "person": person, "at": round(time.time())}), encoding="utf-8")
        self.room()
        return i

    def folder(self, i: str, person: str | None = None) -> Path | None:
        """`person`: only when it is theirs."""
        d = self.base / i if isinstance(i, str) and _ID.fullmatch(i) else None
        try:
            about = json.loads((d / "about.json").read_text(encoding="utf-8")) if d else None
        except (OSError, ValueError):
            return None
        return d if about and (person is None or about.get("person") == person) else None

    def room(self) -> None:
        """The oldest go. Only folders this class made: named by an id, no links."""
        own = sorted((d for d in self.base.iterdir() if _ID.fullmatch(d.name) and d.is_dir() and not d.is_symlink()), key=lambda d: d.stat().st_mtime, reverse=True)
        total = 0
        for n, d in enumerate(own):
            total += sum(f.stat().st_size for f in d.iterdir() if f.is_file())
            if n and (n >= KEEP or total > KEEP_MB * 2**20):
                shutil.rmtree(d, ignore_errors=True)


_drawn = threading.Lock()


def drawn(path: Path, data_dir: Path) -> Path:
    """A STEP, IGES, BREP or DXF file as something the page can show: model.ply or view.png, kept by the file's checksum."""
    ext = path.suffix.lower().lstrip(".")
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(1 << 20):
            h.update(b)
    base, want = Path(data_dir) / "cad" / "seen", "view.png" if ext == "dxf" else "model.ply"
    out = base / f"{h.hexdigest()[:40]}-{want}"
    if not out.is_file():
        with _drawn:      # one at a time: a list of files asks for all of them at once
            if not out.is_file():
                files = box({"ext": ext, "views": []}, path, timeout=240)
                if not files.get(want):
                    raise CadError("this file has no body to turn; ask for a picture of it instead")
                base.mkdir(parents=True, exist_ok=True)
                tmp = out.with_suffix(f".{uuid.uuid4().hex[:6]}.tmp")
                tmp.write_bytes(files[want])
                tmp.replace(out)
                old = sorted(base.glob("*-*.p??"), key=lambda f: f.stat().st_mtime, reverse=True)
                for f in old[KEEP:]:
                    f.unlink(missing_ok=True)
    return out


# ------------------------------------------------------------------------------------------------ what the model reads

def _n(v) -> str:
    return f"{v:,.3f}".rstrip("0").rstrip(".") if abs(v) < 1e6 else f"{v:,.0f}"


def _xyz(v) -> str:
    return " x ".join(_n(x) for x in v)


def report(info: dict) -> str:
    lo, size = info.get("low") or [0, 0, 0], info.get("size") or [0, 0, 0]
    out = []
    if info.get("drawing"):
        kinds = ", ".join(f"{n} {k}" for k, n in (info.get("entities") or {}).items())
        out.append(f"A flat drawing, {_n(size[0])} x {_n(size[1])} (x {_n(lo[0])} to {_n(lo[0] + size[0])}, y {_n(lo[1])} to {_n(lo[1] + size[1])}). It has: {kinds}. "
                   f"Layers: {', '.join(info.get('layers') or [])}")
        return "\n".join(out + [f"Note: {n}" for n in info.get("notes") or []])
    span = ", ".join(f"{a} {_n(l)} to {_n(l + s)}" for a, l, s in zip("xyz", lo, size))
    out.append(f"Size: {_xyz(size)} mm ({span})")
    if info.get("mesh"):
        n = info.get("open_edges")
        out.append(f"A mesh of {info.get('triangles', 0):,} triangles, surface {_n(info.get('area', 0))} mm2, "
                   + (f"volume {_n(info.get('volume', 0))} mm3, closed (printable)" if not n else f"NOT closed: {n:,} open or doubled edges, a printer may refuse it"))
    elif info.get("flat"):
        out.append(f"Flat or open: {info.get('faces', 0)} faces, {info.get('edges', 0)} edges, area {_n(info.get('area', 0))} mm2. It is no solid body yet")
    else:
        c = info.get("centre") or [0, 0, 0]
        out.append((f"Volume: {_n(info.get('volume', 0))} mm3" if not info.get("invalid") else "Volume: can't be told, the shape is broken") + f", surface {_n(info.get('area', 0))} mm2, centre of mass {', '.join(_n(x) for x in c)}")
        n = info.get("solids", 0)
        out.append(f"{n} solid bod{'y' if n == 1 else 'ies'}, {info.get('faces', 0)} faces, {info.get('edges', 0)} edges; "
                   + (f"NOT a valid shape: {', '.join(info['invalid'])}" if info.get("invalid") else "the shape is valid and closed"))
        if n > 1 and info.get("count") == 1:
            out.append(f"Careful: one part made of {n} separate bodies. If it should be one piece, they don't touch")
    holes = [r for r in info.get("round") or [] if r["inside"]]
    if holes:
        some = "; ".join(f"{_n(r['d'])} across, {_n(r['deep'])} long along {r['axis']} at {', '.join(_n(x) for x in r['at'])}" for r in holes[:16])
        out.append(f"Round holes ({len(holes)}): {some}" + ("; ..." if len(holes) > 16 else ""))
    turned = [r for r in info.get("round") or [] if not r["inside"]]
    if turned:
        out.append("Round outsides: " + "; ".join(f"{_n(r['d'])} across, {_n(r['deep'])} long along {r['axis']}" for r in turned[:8]))
    parts = info.get("parts") or []
    if len(parts) > 1:
        out.append(f"{info.get('count', len(parts))} parts: " + "; ".join(f"{p['name']} {_xyz(p['size'])} at {', '.join(_n(x) for x in p['low'])}" for p in parts[:24])
                   + ("; ..." if len(parts) > 24 else ""))
    if info.get("overlaps"):
        out.append("Parts that run into each other: " + "; ".join(f"{a} and {b} ({_n(v)} mm3)" for a, b, v in info["overlaps"][:10]))
    elif info.get("overlaps") == []:
        out.append("No two parts run into each other")
    if info.get("section"):
        out.append(f"The pictures show it cut open at {info['section']} (cut faces in orange); the measures are of the whole model")
    if (info.get("printed") or "").strip():
        out.append("The script printed:\n" + info["printed"].strip())
    out += [f"Note: {n}" for n in info.get("notes") or []]
    return "\n".join(out)


def job_of(args: dict) -> dict:
    """What is asked, checked: {views, section, code}."""
    code = args.get("code")
    if code is not None and not isinstance(code, str):
        raise CadError("code must be text: a CadQuery script in Python")
    if code and len(code) > MAX_CODE:
        raise CadError(f"the script is over {MAX_CODE:,} characters")
    views = args.get("views")
    views = re.split(r"[,\s]+", views.strip()) if isinstance(views, str) else views
    views = [str(v).lower().replace("-", "_") for v in views] if isinstance(views, list) else list(FIRST_VIEWS)
    views = [{"isometric": "iso", "3d": "iso", "side": "right"}.get(v, v) for v in views if v]
    bad = [v for v in views if v not in VIEWS]
    if bad:
        raise CadError(f"views can be {', '.join(VIEWS)}, not {', '.join(bad)}")
    return {"code": code or "", "views": list(dict.fromkeys(views))[:6], "section": str(args.get("section") or "")[:40]}


def saves_of(args: dict) -> list[str]:
    s = args.get("save")
    s = [s] if isinstance(s, str) else s or []
    if not isinstance(s, list) or any(not isinstance(x, str) or not x.strip() for x in s):
        raise CadError("save must be a list of file paths, like part.step or part.stl")
    for x in s:
        if x.rsplit(".", 1)[-1].lower() not in (*SAVES, "stp"):
            raise CadError(f"{x}: can save as {', '.join('.' + k for k in SAVES)}")
    if len(s) > 8:
        raise CadError("at most 8 files at a time")
    return [x.strip() for x in s]


def kind_of(path) -> str:
    k = str(path).rsplit(".", 1)[-1].lower()
    return {"stp": "step"}.get(k, k)


def make(args: dict, file: Path | None, saves: list[str], run_id: str = "") -> tuple[dict, dict]:
    """The cad tool without the PC's folders: ({kind: bytes} of what is to be saved, files), info in files["info.json"]."""
    job = job_of(args)
    if not job["code"].strip() and not file:
        raise CadError("give it code (a CadQuery script that puts the part in `result`), or path (a STEP, IGES, BREP, STL, OBJ, PLY, 3MF or DXF file), or both: "
                       "then the file is `part` in the script")
    if file:
        job["ext"] = file.suffix.lower().lstrip(".")
        if job["ext"] not in FILES:
            raise CadError(f"{file.name}: this tool opens {', '.join(FILES)}")
    job["save"] = list(dict.fromkeys(kind_of(s) for s in saves))
    if "png" in job["save"] and not job["views"]:
        job["views"] = ["iso"]
    files = box(job, file, run_id)
    made = {k: files.get("view.png" if k == "png" else f"out.{k}") for k in job["save"]}
    return {k: v for k, v in made.items() if v}, files
