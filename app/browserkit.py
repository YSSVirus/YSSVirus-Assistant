"""What the isolated browser (and Node.js, for apps tried out in the sandbox) needs, where it comes from, and installing it
after the person said yes. Standard library only.

Microsoft's browser image has Chromium but not the Python package that drives it (`import playwright` fails in it). So a
ready image is made once on this PC: Microsoft's image plus the packages below. Nothing is installed on the PC itself.

  - Every source is fixed here: the image by its sha256 digest (Docker checks it), each package by address, size and
    sha256 (checked here before it is used). A file that doesn't match is thrown away and nothing is installed.
  - The ready image is built without a network, so nothing else can come in, and it only counts as installed after a
    real browser started in it once.
  - Nothing here starts by itself: tools and Settings ask the person first (`question()`), and only an admin may say yes.

To move to another version: change BASE, its digest and PACKAGES together (pypi.org/pypi/<name>/<version>/json lists the
hashes), then run it once in real Docker.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import tarfile
import threading
import time
import urllib.request
from pathlib import Path

BASE = "mcr.microsoft.com/playwright/python:v1.66.0-noble"
BASE_DIGEST = "sha256:3bf4f79ee1a783259b966e0b6f5ec2275c50090afdcb08b12bb4cc03d53396d0"
BASE_REF = f"{BASE.rsplit(':', 1)[0]}@{BASE_DIGEST}"
PYPI = "https://files.pythonhosted.org/packages/"
# (name, version, made by, processor or "" for any, path under PYPI, bytes, sha256)
PACKAGES = (
    ("playwright", "1.66.0", "Microsoft", "amd64",
     "ac/30/4b038b65230a3a1775469c45b8329fff12edd1732b31a3af5af4a38ca6ab/playwright-1.66.0-py3-none-manylinux1_x86_64.whl",
     54498368, "1c761e39d5b665e38d99abf939781ea41d4d23a18c161683816c353d9726a143"),
    ("playwright", "1.66.0", "Microsoft", "arm64",
     "60/19/1c6a627dfb336669a05bf7aab6ffb381befeae6fd15ce3520ed9c872469e/"
     "playwright-1.66.0-py3-none-manylinux_2_17_aarch64.manylinux2014_aarch64.whl",
     53710333, "105f31249b7033963135601b312c7433389845bd2cabbd73e2f5fd6e2b3e67f3"),
    ("greenlet", "3.5.6", "the greenlet project", "amd64",
     "66/6a/1594f3869c57c149abdb380492529e04d4c0229b5e4d79572c5bd0aaa673/"
     "greenlet-3.5.6-cp312-cp312-manylinux_2_24_x86_64.manylinux_2_28_x86_64.whl",
     621404, "975736b002ed080d124cf81a79cb7e05cb26d6b3f5c7a7b651c0fcce70353aa1"),
    ("greenlet", "3.5.6", "the greenlet project", "arm64",
     "27/89/366d2af5061eeefa5012f510d95a99c8620dcc457609838db4d538820318/"
     "greenlet-3.5.6-cp312-cp312-manylinux_2_24_aarch64.manylinux_2_28_aarch64.whl",
     611700, "e85880b538e59a59f55117b81f208a6660ad5ac328aad9305f812d9b8bc67a0f"),
    ("pyee", "16.1.1", "the pyee project", "",
     "d9/e9/e30ba00fee12757822d01de6b699650c78c38a1ff76f9b1815d1c724cb15/pyee-16.1.1-py3-none-any.whl",
     18055, "0cc6a84ae263b0ab00fa1694580f4839608aaa5e413758f3de067cfa6bd6a02d"),
    ("typing_extensions", "4.16.0", "the Python typing project", "",
     "49/d3/b8441a820a491ddfc024b0b0cf0393375b75ea13866d9c66727e54c2fc80/typing_extensions-4.16.0-py3-none-any.whl",
     45571, "481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8"),
)
DOCKERFILE = (f"FROM {BASE_REF}\nCOPY wheels /tmp/wheels\n"
              "RUN python3 -m pip install --no-index --no-deps --no-cache-dir --break-system-packages /tmp/wheels/*.whl "
              "&& rm -rf /tmp/wheels\n")
KIT = hashlib.sha256((DOCKERFILE + json.dumps(PACKAGES)).encode()).hexdigest()[:12]
IMAGE = f"yss-browser:{KIT}"   # a change to anything above makes another name, so an old image is never used for it
# the last step: a real browser has to start, locked down like the real ones, before it counts as installed
PROBE = ("from playwright.sync_api import sync_playwright\n"
         "with sync_playwright() as p:\n"
         "    b=p.chromium.launch(headless=True,args=['--disable-dev-shm-usage']);g=b.new_page()\n"
         "    g.set_content('<b id=x>ready</b>');print('YSS-OK '+g.inner_text('#x'));b.close()\n")
BASE_MB = 2000   # what the person is told the image takes to download, about

# Node.js for apps started with node, npm, ... (livebrowser.py): the official image, 22 LTS, as published 2026-12-19
NODE_DIGEST = "sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e"
NODE_IMAGE = f"node@{NODE_DIGEST}"
NODE_NOT_INSTALLED = ("this app needs Node.js, and that isn't installed in the sandbox yet. An admin can install it: Settings → "
                      "Tools → Live browser → Install Node.js (or Allow, when the app asks)")

ERROR_CODE = "browser_not_installed"
NOT_INSTALLED = ("the isolated browser isn't installed on this PC yet. An admin can install it: Settings → Tools → Live "
                 "browser → Install (or Allow, when the app asks)")


class KitError(Exception):
    """Shown to the person as is."""


def _mb(n: int) -> str:
    return f"{n / 1e6:.0f} MB" if n >= 1e6 else f"{max(1, round(n / 1000))} KB"


def packages(arch: str) -> list[tuple]:
    out = [p for p in PACKAGES if p[3] in ("", arch)]
    if not any(p[0] == "playwright" for p in out):
        raise KitError(f"the isolated browser isn't available for this processor ({arch})")
    return out


def fetch(url: str, size: int, sha: str, opener=urllib.request.urlopen, stop=lambda: False) -> bytes:
    """One package, or KitError. Never more bytes than expected, and only when size and sha256 both match."""
    name, got, h = url.rsplit("/", 1)[1], io.BytesIO(), hashlib.sha256()
    try:
        with opener(url, timeout=60) as r:
            while True:
                if stop():
                    raise KitError("stopped: nothing was installed")
                b = r.read(1 << 20)
                if not b:
                    break
                got.write(b)
                h.update(b)
                if got.tell() > size:
                    break
    except OSError as e:
        raise KitError(f"couldn't download {name} from {url.split('/')[2]}: {e}") from None
    if got.tell() != size or h.hexdigest() != sha:
        raise KitError(f"{name} doesn't match its expected checksum, so it was thrown away and nothing was installed. "
                       "Try again; if it keeps happening, something is changing downloads on the way to this PC")
    return got.getvalue()


def context(files: dict[str, bytes], dockerfile: str = DOCKERFILE) -> bytes:
    """What `docker build` gets: the Dockerfile and the checked packages, nothing from this PC's folders."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as t:
        for name, data in {"Dockerfile": dockerfile.encode(), **{f"wheels/{n}": b for n, b in files.items()}}.items():
            i = tarfile.TarInfo(name)
            i.size, i.mode = len(data), 0o644
            t.addfile(i, io.BytesIO(data))
    return out.getvalue()


class Kit:
    """`docker(*args, timeout=, stdin=)` runs one Docker command and returns the finished process (None: no answer in time)."""
    name, missing, file = "the isolated browser", NOT_INSTALLED, "browser-kit.json"

    def __init__(self, data_dir: Path | None = None, docker=None, opener=urllib.request.urlopen):
        self.docker, self.opener = docker, opener
        self.data_dir = Path(data_dir) if data_dir else None
        self.lock = threading.Lock()
        self.step, self.since, self.error, self.busy = "", 0.0, "", False
        self._seen: tuple[float, bool] | None = None

    # -- is it there ------------------------------------------------------------------

    @property
    def image(self) -> str:
        return IMAGE

    @property
    def marker(self) -> Path | None:
        return self.data_dir / self.file if self.data_dir else None

    def _remember(self, there: bool) -> None:
        self._seen = (time.monotonic(), there)
        try:
            if self.marker and there:
                self.marker.parent.mkdir(parents=True, exist_ok=True)
                self.marker.write_text(json.dumps({"image": self.image, "at": round(time.time())}), encoding="utf-8")
            elif self.marker:
                self.marker.unlink(missing_ok=True)
        except OSError:
            pass   # it is only asked of Docker again then

    def installed(self, docker_up: bool = True, fresh: bool = False) -> bool:
        """Docker is asked when it runs; when it doesn't, what was true the last time counts."""
        if not docker_up:
            try:
                return bool(self.marker) and json.loads(self.marker.read_text(encoding="utf-8")).get("image") == self.image
            except (OSError, ValueError, AttributeError):
                return False
        if self._seen and not fresh and time.monotonic() - self._seen[0] < (60 if self._seen[1] else 5):
            return self._seen[1]
        r = self.docker("image", "inspect", self.image, timeout=30)
        if r is None:
            return False
        there = r.returncode == 0
        self._remember(there)
        return there

    def parts(self, arch: str = "amd64") -> list[dict]:
        """What is downloaded, for the person: name, made by, from where, size, checksum."""
        return [{"name": "Chromium browser image v1.66.0", "by": "Microsoft", "source": "mcr.microsoft.com",
                 "size": f"about {BASE_MB / 1000:.0f} GB, less if part of it is already here", "sha256": BASE_DIGEST[7:]},
                *({"name": f"{n} {v}", "by": by, "source": "pypi.org", "size": _mb(size), "sha256": sha}
                  for n, v, by, _a, _p, size, sha in packages(arch))]

    def question(self) -> list[str]:
        """The reasons on the approval card."""
        p = self.parts()
        return ["The isolated browser isn't installed on this PC yet. It is installed once, then this goes on",
                f"It downloads {p[0]['name']} from {p[0]['source']} ({p[0]['by']}, {p[0]['size']})",
                "and from pypi.org, Python's official package site: " + ", ".join(f"{x['name']} ({x['by']}, {x['size']})" for x in p[1:]),
                "Every file is checked against a fixed SHA-256 checksum before it is used. It all stays inside Docker; "
                "nothing is installed in Windows itself"]

    def view(self, docker_up: bool = True) -> dict:
        return {"installed": self.installed(docker_up), "busy": self.busy, "step": self.step,
                "secs": round(time.time() - self.since) if self.busy else 0, "error": self.error, "parts": self.parts()}

    # -- installing -------------------------------------------------------------------

    def _run(self, what: str, *args, timeout: int, stdin: bytes | None = None):
        r = self.docker(*args, timeout=timeout, stdin=stdin)
        if r is None:
            raise KitError(f"couldn't {what}: Docker didn't answer in time")
        if r.returncode:
            err = ((r.stderr or b"") + b"\n" + (r.stdout or b"")).decode("utf-8", "replace").strip()
            last = next((x.strip() for x in reversed(err.splitlines()) if x.strip()), "")
            raise KitError(f"couldn't {what}" + (f": {last[-300:]}" if last else ""))
        return r

    def install(self, say=lambda text: None, stop=lambda: False) -> None:
        """Download, check, build, try. Returns when it is installed (also when it already was), else KitError.
        Docker must be running. Only call this after the person said yes."""
        def step(text: str) -> None:
            if stop():
                raise KitError("stopped: nothing was installed")
            self.step, self.since = text, time.time()
            say(text)
        with self.lock:   # a second one waits, then finds it installed
            if self.installed(fresh=True):
                return
            self.busy, self.error = True, ""
            try:
                self._make(step, stop)
                self._remember(True)
            except KitError as e:
                self.error = str(e)
                raise
            finally:
                self.busy, self.step = False, ""

    def _make(self, step, stop) -> None:
        step("Checking Docker")
        arch = (self._run("ask Docker", "version", "--format", "{{.Server.Arch}}", timeout=30).stdout or b"").decode().strip()
        files = {}
        for name, version, _by, _a, path, size, sha in packages(arch):   # small and most likely to fail: first
            step(f"Downloading {name} {version} ({_mb(size)}) from pypi.org and checking it")
            files[path.rsplit("/", 1)[1]] = fetch(PYPI + path, size, sha, self.opener, stop)
        have = self.docker("image", "inspect", BASE_REF, timeout=30)
        if have is None or have.returncode:
            step(f"Downloading Microsoft's browser image (about {BASE_MB / 1000:.0f} GB, only once)")
            self._run("download Microsoft's browser image", "pull", BASE_REF, timeout=3600)
        step("Putting it together (no network)")
        new = f"yss-browser:new-{os.urandom(4).hex()}"
        try:
            self._run("put the browser together", "build", "--network", "none", "-t", new, "-", timeout=900, stdin=context(files))
            step("Starting the browser once to check it")
            r = self._run("start the new browser", "run", "--rm", "-i", "--network", "none", "--cap-drop", "ALL", "--security-opt",
                          "no-new-privileges", "--read-only", "--tmpfs", "/tmp:rw,size=256m", "--shm-size", "256m",
                          "--memory", "1024m", "--pids-limit", "512", "--user", "pwuser", "-e", "HOME=/tmp", new, "python3", "-",
                          timeout=180, stdin=PROBE.encode())
            if b"YSS-OK ready" not in (r.stdout or b""):
                raise KitError("the new browser started but didn't answer, so it isn't used")
            self._run("finish the browser", "tag", new, IMAGE, timeout=30)
        finally:
            self.docker("image", "rm", new, timeout=60)   # only this name; the finished image keeps its own

    def start(self, ready=lambda: True) -> None:
        """Install in the background (Settings). `ready()` starts Docker if needed and says whether it runs."""
        def go() -> None:
            try:
                if not ready():
                    raise KitError("Docker isn't running (Settings → Tools → Set up Docker, or open Docker Desktop)")
                self.install()
            except KitError as e:
                self.error = str(e)
            except Exception as e:  # noqa: BLE001  (a thread: never lose the reason)
                self.error = f"{type(e).__name__}: {e}"
            finally:
                self.busy, self.step = False, ""
        if self.busy:
            return
        self.busy, self.error, self.step, self.since = True, "", "Starting Docker", time.time()
        threading.Thread(target=go, daemon=True).start()


class NodeKit(Kit):
    """Node.js for apps in the sandbox: one image, named by its checksum, so Docker refuses anything else."""
    name, missing, file = "Node.js", NODE_NOT_INSTALLED, "node-kit.json"

    @property
    def image(self) -> str:
        return NODE_IMAGE

    def parts(self, arch: str = "amd64") -> list[dict]:
        return [{"name": "Node.js 22 (with npm)", "by": "the Node.js project's official image", "source": "Docker Hub (docker.io)",
                 "size": "about 80 MB", "sha256": NODE_DIGEST[7:]}]

    def question(self) -> list[str]:
        p = self.parts()[0]
        return ["This app needs Node.js, and that isn't installed in the sandbox yet. It is installed once, then this goes on",
                f"It downloads {p['name']} from {p['source']} ({p['by']}, {p['size']})",
                "It is checked against a fixed SHA-256 checksum before it is used. It all stays inside Docker; "
                "nothing is installed in Windows itself"]

    def check_js(self, text: str, ext: str) -> tuple[int, str] | str | None:
        """Syntax mistakes in JavaScript, found by Node itself in a locked container that gets only the text: (line, message),
        "" when there are none, None when it can't be checked (Node.js isn't installed, Docker isn't running). Nothing is ever
        started or downloaded for it, and the code is only read, never run."""
        if time.monotonic() < self._no_js_until or not self.installed(docker_up=False):
            return None
        kinds = {".mjs": ["module"], ".cjs": ["commonjs"]}.get(ext) or \
            (["module", "commonjs"] if any(x.lstrip().startswith(("import ", "import{", "export ")) for x in text.split("\n")) else ["commonjs", "module"])
        first = None
        for kind in kinds:   # a plain .js may be either: a mistake is one only when it is wrong as both
            r = self.docker("run", "--rm", "-i", "--pull", "never", "--network", "none", "--cap-drop", "ALL", "--security-opt",
                            "no-new-privileges", "--read-only", "--pids-limit", "64", "--memory", "256m", "--user", "1000:1000",
                            self.image, "node", "--check", f"--input-type={kind}", "-", timeout=10, stdin=text.encode("utf-8", "replace"))
            if r is not None and r.returncode == 0:
                return ""
            err = (r.stderr if r is not None and r.stderr else b"").decode("utf-8", "replace").split("\n")
            at = next((i for i, x in enumerate(err) if x.startswith("[stdin]:") and x[8:].strip().isdigit()), None)
            msg = next((x.strip() for x in err if x.startswith("SyntaxError: ")), "")
            if at is None or not msg:   # Docker stopped, the image is gone, too slow: not again for a minute
                self._no_js_until = time.monotonic() + 60
                return None
            first = first or (int(err[at][8:]), msg[13:])
        return first

    _no_js_until = 0.0

    def _make(self, step, stop) -> None:
        step("Downloading Node.js from Docker Hub and checking it (about 80 MB, only once)")
        self._run("download Node.js", "pull", NODE_IMAGE, timeout=1800)
        step("Starting Node.js once to check it")
        r = self._run("start Node.js", "run", "--rm", "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                      "--read-only", "--user", "1000:1000", NODE_IMAGE, "node", "-p", "'YSS-OK ' + process.version", timeout=120)
        if b"YSS-OK v22." not in (r.stdout or b""):
            raise KitError("Node.js was downloaded but didn't answer, so it isn't used")


def why_stopped(code: int | None, err: str) -> str:
    """The real reason a browser container ended, in words, from its exit code and what it wrote."""
    lines = [x.strip() for x in (err or "").splitlines() if x.strip()]
    last = lines[-1][-300:] if lines else ""
    if "No module named 'playwright'" in err:
        return "its image lacks the playwright package: install the browser again in Settings → Tools → Live browser"
    if code == 137 or "out of memory" in err.lower():
        return "it ran out of memory: raise “Memory for the browser” in Settings → Tools → Live browser, or close other programs"
    if last:
        return last
    return f"it ended with code {code} and gave no reason" if code is not None else "it didn't answer in time and gave no reason"
