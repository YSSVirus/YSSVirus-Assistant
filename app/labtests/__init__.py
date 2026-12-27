"""The Model Lab's ready-made tests: what a model is asked, and how the answer is checked by a program (labpack.py puts
them in the Lab). `talk.py` needs only an answer; `work.py`, `look.py`, `build.py` (CAD) and `media.py` are done in the box; `public.json`
holds small samples of public question sets, with their sources and licences.

A check in the box runs after the model is done, on its files. It says how many of its points were right, so a game that
nearly works scores more than an empty page. Every one of them is tried with a good and an empty answer:
`tests/bench_check.py` (needs Docker).
"""
from __future__ import annotations

import re

PAGE_IMAGE = "@browser"   # the isolated browser's image: Python, Playwright and Chromium
MEDIA_IMAGE = "@media"    # the same plus ffmpeg, NumPy and Pillow (labpack.MediaKit)
CAD_IMAGE = "@cad"        # the same plus CadQuery (cad.CadKit); a test in it also has the cad tool

# At the top of every check. `ok(name, f)`: f() has to be true; an exception counts as a no.
_BASE = '''import json, math, os, re, signal, subprocess, sys
_yes, _no = [], []
def ok(name, f):
    try:
        good, why = bool(f() if callable(f) else f), ""
    except BaseException as e:
        good, why = False, f" ({type(e).__name__}: {str(e).splitlines()[0][:90] if str(e) else ''})"
    (_yes if good else _no).append(name + why)
    return good
def read(p):
    return open("/work/" + p, encoding="utf-8", errors="replace").read()
def sh(cmd, timeout=60, **kw):
    return subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=True, text=True, timeout=timeout, **kw)
def done():
    for x in _no:
        print("missing: " + x)
    print(f"SCORE {len(_yes)}/{len(_yes) + len(_no)}")
    sys.stdout.flush()
    os._exit(1 if _no else 0)
def _late(*a):   # slow work keeps the points it already has; what wasn't reached counts as missing
    _no.append("the rest wasn't reached: the check took too long")
    _no.extend("not reached" for _ in range(_ALL - len(_yes) - len(_no)))
    done()
signal.signal(signal.SIGALRM, _late)
signal.alarm(280)   # testruns.py stops a script after 300 s
'''

# For pages, games and pictures: a real browser without a network. A picture of the page is kept for the person.
_PAGE = '''import base64
from playwright.sync_api import sync_playwright
_pw = sync_playwright().start()
_br = _pw.chromium.launch(args=["--disable-dev-shm-usage", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
errors = []
def page(path=None, w=1000, h=800):
    g = _br.new_page(viewport={"width": w, "height": h})
    g.set_default_timeout(6000)
    g.on("pageerror", lambda e: errors.append(str(e)))
    g.on("dialog", lambda d: d.accept())
    if path:
        if not os.path.isfile("/work/" + path):
            print("missing: the file " + path)
            print("SCORE 0/1")
            sys.stdout.flush()
            os._exit(1)
        g.goto("file:///work/" + path)
        g.wait_for_timeout(400)
    return g
def shot(g, name="_picture.png"):
    try:
        g.screenshot(path="/work/" + name, timeout=30000)
    except Exception:
        pass
def pixels(path, w, h):
    """A picture file (SVG, PNG ...) drawn w x h: a function (x, y) -> (r, g, b, a), and its own size."""
    kind = {"svg": "svg+xml", "jpg": "jpeg"}.get(path.rsplit(".", 1)[-1].lower(), path.rsplit(".", 1)[-1].lower())
    data = base64.b64encode(open("/work/" + path, "rb").read()).decode()
    g = page()
    got = g.evaluate("""async ([src, w, h]) => { const i = new Image(); i.src = src; await i.decode();
      const c = document.createElement('canvas'); c.width = w; c.height = h; const x = c.getContext('2d'); x.drawImage(i, 0, 0, w, h);
      const d = x.getImageData(0, 0, w, h).data; let s = ''; for (let k = 0; k < d.length; k += 8192) s += String.fromCharCode(...d.subarray(k, k + 8192));
      return [btoa(s), i.naturalWidth, i.naturalHeight, c.toDataURL('image/png')]; }""", [f"data:image/{kind};base64,{data}", w, h])
    raw = base64.b64decode(got[0])
    if kind == "svg+xml":
        open("/work/_picture.png", "wb").write(base64.b64decode(got[3].split(",")[1]))
    g.close()
    return (lambda x, y: tuple(raw[(int(y) * w + int(x)) * 4:(int(y) * w + int(x)) * 4 + 4])), (got[1], got[2])
def near(c, want, by=60):
    return c[3] > 200 and all(abs(a - b) <= by for a, b in zip(c, want))
'''

# For video: frames as NumPy arrays, and what ffmpeg says about a file.
_MEDIA = '''import numpy as np
def info(p):
    t = sh(["ffmpeg", "-hide_banner", "-i", "/work/" + p]).stderr
    d = re.search(r"Duration: (\\d+):(\\d+):([\\d.]+)", t)
    v = re.search(r"Video:.*?(\\d{2,5})x(\\d{2,5})", t)
    f = re.search(r"([\\d.]+) fps", t)
    return {"secs": int(d[1]) * 3600 + int(d[2]) * 60 + float(d[3]) if d else 0, "w": int(v[1]) if v else 0, "h": int(v[2]) if v else 0,
            "fps": float(f[1]) if f else 0, "audio": "Audio:" in t, "codec": (re.search(r"Video: (\\w+)", t) or ["", ""])[1]}
def frame(p, at, w=32, h=18):
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(at), "-i", "/work/" + p, "-frames:v", "1", "-vf", f"scale={w}:{h}", "-f", "rawvideo",
                        "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=60)
    return np.frombuffer(r.stdout, np.uint8).reshape(h, w, 3).astype(float)
def mean(p, at):
    return frame(p, at).mean(axis=(0, 1))
def loud(p, a, b):
    t = sh(["ffmpeg", "-hide_banner", "-ss", str(a), "-to", str(b), "-i", "/work/" + p, "-af", "volumedetect", "-vn", "-f", "null", "-"]).stderr
    m = re.search(r"mean_volume: (-?[\\d.]+) dB", t)
    return float(m[1]) if m else -99.0
'''


def script(label: str, code: str, page: bool = False, media: bool = False) -> dict:
    """A check that runs in the box, away from the model's own files (python3 -I, so a json.py in /work isn't used)."""
    points = len(re.findall(r"^(?:    )*ok\(", code, re.M))
    body = f"_ALL = {points}\n" + _BASE + (_PAGE if page else "") + (_MEDIA if media else "") + code.strip("\n") + "\ndone()\n"
    return {"kind": "script", "label": label, "value": f"cd /work\npython3 -I - <<'YSS_CHECK'\n{body}YSS_CHECK"}


def number(value, tol: float = 0) -> dict:
    return {"kind": "number", "value": str(value), "tol": tol}


def rx(label: str, pattern: str) -> dict:
    return {"kind": "regex", "label": label, "value": pattern}


def asked(i: str, category: str, level: int, name: str, ask, checks=(), rubric: str = "", notes: str = "") -> dict:
    """A test that needs only an answer. `level`: 1 = also in the quick mix, 2 = standard, 3 = only in everything."""
    return {"id": i, "category": category, "level": level, "name": name, "turns": [ask] if isinstance(ask, str) else list(ask),
            "tools": False, "checks": list(checks), "rubric": rubric, "notes": notes}


def boxed(i: str, category: str, level: int, name: str, ask, checks, image: str = "", files: dict | None = None, setup: str = "",
         rubric: str = "", notes: str = "", timeout: int = 3600, rounds: int = 60, memory: str = "") -> dict:
    """A test done with files and programs in the box. `setup`: a bash script that prepares /work before the model starts."""
    return {"id": i, "category": category, "level": level, "name": name, "turns": [ask] if isinstance(ask, str) else list(ask),
            "tools": True, "checks": list(checks), "rubric": rubric, "notes": notes,
            "box": {"image": image, "timeout": timeout, "max_rounds": rounds, "memory": memory, "setup": setup,
                    "files": [{"path": p, "content": c} for p, c in (files or {}).items()]}}
