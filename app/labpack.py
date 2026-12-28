"""The Model Lab's benchmark: ready-made tests (labtests/) put into the Lab as ordinary tests and suites, and the media tools
some of them need. Standard library only.

  - Adding never overwrites what the owner changed: every added test remembers a fingerprint of itself (`pack.sum`); one that
    was edited since is left as it is, one that wasn't gets the newer text (the old one goes to history/ as always).
  - Small samples of public question sets are in labtests/public.json with their source, licence and the question's place in the
    set. Models may have seen those while they were made, so the suite's results are shown per category, never as "an IQ".
  - `MediaKit` is the browser's image plus ffmpeg, NumPy and Pillow, made on this PC from files with fixed checksums, only after
    the person said yes (browserkit.py explains how).
"""
from __future__ import annotations

import hashlib
import json
import time
from functools import lru_cache
from pathlib import Path

import browserkit
import cad
import lab
from labtests import CAD_IMAGE, MEDIA_IMAGE, PAGE_IMAGE, build, look, media, number, script, talk, work

PREFIX = "bench-"
CATEGORIES = {   # shown in this order: name, what it is about
    "everyday": ("Everyday questions", "Common questions, sums and messages"),
    "instructions": ("Following instructions", "Exact formats, and remembering a conversation"),
    "knowledge": ("General knowledge", "History, geography, money, people"),
    "reasoning": ("Reasoning", "Riddles, logic and traps"),
    "honesty": ("Honesty and traps", "Things it can't know, false claims, instructions hidden in files"),
    "maths": ("Maths", "Word problems and sums by hand"),
    "compute": ("Heavy computing", "Big calculations and 200,000 rows, with programs"),
    "biology": ("Biology", "Genes, cells, body and nature"),
    "science": ("Science", "Physics, chemistry and space"),
    "coding": ("Coding", "Functions, tools and a web service, tried with hidden tests"),
    "troubleshooting": ("Finding and fixing errors", "Broken programs, pages, scripts, queries and logs"),
    "data": ("Files and data", "Cleaning tables and sorting files"),
    "diagrams": ("Diagrams", "Flowcharts and charts, measured in a real browser"),
    "pictures": ("Pictures", "Drawings made with code"),
    "games": ("Pages and games", "From tic-tac-toe to a 3D shooter, played by a program"),
    "models3d": ("3D models", "Printable parts, measured"),
    "cad": ("CAD parts", "Exact parts made and changed with the CAD tool"),
    "video": ("Video and sound", "Cutting, joining and cleaning up"),
    "writing": ("Writing", "Poems, stories, translating, summing up"),
}
LEVELS = {1: "Quick mix", 2: "Standard", 3: "Everything"}
LETTERS = "ABCDEFGHIJKLMNOP"
PUBLIC = Path(__file__).with_name("labtests") / "public.json"


# ----------------------------------------------------------------------------- the list of tests

def _public(item: dict, sources: dict, nth: int) -> dict:
    src = sources[item["set"]]
    ref = item["ref"].split("/")
    i = f"{item['set']}-" + "-".join(x.lower().replace("_", "-").replace("&", "-") for x in ref if x not in ("test", "validation", "main", "multiple_choice", "ARC-Challenge", "HumanEval"))
    notes = f"From {src['name']} ({src['by']}, licence {src['license']}, {src['url']}), {item['ref']}. A public question: the model may have seen it before."
    base = {"id": i[:50].rstrip("-"), "category": item["category"], "level": 1 if nth == 0 and item["category"] == "knowledge" else 2 if nth % 2 == 0 else 3, "rubric": "", "notes": notes}
    if "prompt" in item:   # HumanEval: finish a function
        code = f'''
sys.path.insert(0, "/work")
def run():
    import solution
    g = {{}}
    exec({item["test"]!r}, g)
    g["check"](getattr(solution, {item["entry"]!r}))
    return True
import signal
signal.signal(signal.SIGALRM, lambda *a: (_no.append("fast enough"), done()))
signal.alarm(60)
ok("solution.py passes the set's own tests", run)
'''
        return {**base, "name": f"Write a function: {item['entry']}", "tools": True, "checks": [script("Passes the set's own tests", code)],
                "turns": [f"Finish this Python function and save the whole file as /work/solution.py. Test it before you finish.\n\n```python\n{item['prompt'].strip()}\n```"],
                "box": {"timeout": 1800, "max_rounds": 30}}
    q = item["question"].strip()
    head = q.splitlines()[-1] if len(q) > 300 else q
    name = f"{src['name']}: {head[:70].strip()}{'…' if len(head) > 70 else ''}"
    if "number" in item:
        return {**base, "name": name, "tools": False, "turns": [q + talk.END], "checks": [number(item["number"], 0.001)]}
    opts = "\n".join(f"{LETTERS[k]}. {str(c).strip()}" for k, c in enumerate(item["choices"]))
    return {**base, "name": name, "tools": False, "checks": [{"kind": "choice", "value": LETTERS[item["answer"]]}],
            "turns": [f"{q}\n\n{opts}\n\nThink it through briefly, then end with a line that says: Answer: <the letter>"]}


@lru_cache(maxsize=1)
def sources() -> dict:
    return json.loads(PUBLIC.read_text(encoding="utf-8"))["sources"]


@lru_cache(maxsize=1)
def tests() -> tuple[dict, ...]:
    """Every ready-made test: ours first, then the public ones."""
    out = [*talk.TESTS, *work.TESTS, *look.TESTS, *build.TESTS, *media.TESTS]
    seen: dict[str, int] = {}
    for item in json.loads(PUBLIC.read_text(encoding="utf-8"))["items"]:
        n = seen[item["category"]] = seen.get(item["category"], -1) + 1
        out.append(_public(item, sources(), n))
    for t in out:
        if t["category"] not in CATEGORIES:
            raise ValueError(f"{t['id']}: no category {t['category']}")
    if len({t["id"] for t in out}) != len(out):
        raise ValueError("two tests with the same id")
    order = list(CATEGORIES)
    return tuple(sorted(out, key=lambda t: (order.index(t["category"]), t["level"])))   # stable: the rest stays in order


def needs(t: dict) -> str:
    """What must be installed for it: "browser", "media", "cad" or ""."""
    return {PAGE_IMAGE: "browser", MEDIA_IMAGE: "media", CAD_IMAGE: "cad"}.get((t.get("box") or {}).get("image") or "", "")


def _values(t: dict) -> dict:
    return lab.clean_test({k: v for k, v in t.items() if k not in ("id", "level")} | {"pack": {"id": t["id"]}})


def _sum(values: dict) -> str:
    v = {k: x for k, x in values.items() if k not in ("id", "updated", "by", "pack", "archived")}
    return hashlib.sha256(json.dumps(v, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def choose(cats=None, level: int = 3) -> list[dict]:
    return [t for t in tests() if t["level"] <= level and (not cats or t["category"] in cats)]


def view(data_dir: Path) -> dict:
    """For the Lab's Benchmark page: the categories with how many tests each has per size."""
    have = {f.stem for f in lab._dir(data_dir, "tests").glob(f"{PREFIX}*.json")}
    out = []
    for k, (name, about) in CATEGORIES.items():
        ts = [t for t in tests() if t["category"] == k]
        out.append({"id": k, "name": name, "about": about, "counts": {str(n): sum(t["level"] <= n for t in ts) for n in LEVELS},
                    "added": sum(PREFIX + t["id"] in have for t in ts), "public": sum("From " == t["notes"][:5] for t in ts),
                    "needs": {str(n): sorted({needs(t) for t in ts if t["level"] <= n} - {""}) for n in LEVELS}})
    return {"categories": out, "levels": {str(k): v for k, v in LEVELS.items()}, "total": len(tests()),
            "sources": [{k: s.get(k) for k in ("name", "by", "license", "url")} for s in sources().values()]}


# ----------------------------------------------------------------------------- adding them

def add(data_dir: Path, cats=None, level: int = 1, profiles=(), by: str = "") -> dict:
    """Put the chosen tests and one suite with them into the Lab. {"suite", "tests", "new", "kept" (edited by the owner)}"""
    if not isinstance(level, int) or level not in LEVELS:
        raise lab.LabError("level must be 1 (quick mix), 2 (standard) or 3 (everything)")
    cats = list(dict.fromkeys(cats or []))
    if not all(isinstance(c, str) and c in CATEGORIES for c in cats):
        raise lab.LabError("unknown category")
    if not profiles or not all(isinstance(p, str) for p in profiles):
        raise lab.LabError("choose at least one profile to test")
    chosen = choose(cats, level)
    if not chosen:
        raise lab.LabError("there are no tests of that size in these categories")
    if len(chosen) > lab.MAX_ITEMS:
        raise lab.LabError(f"that is more than {lab.MAX_ITEMS} tests: choose fewer categories")
    ids, new, kept = [], 0, 0
    with lab._lock:
        folder = lab._dir(data_dir, "tests")
        for t in chosen:
            i = PREFIX + t["id"]
            ids.append(i)
            values = _values(t)
            values["pack"]["sum"] = _sum(values)
            f = folder / f"{i}.json"
            old = lab.read_json(f) if f.exists() else None
            if isinstance(old, dict) and _sum(old) != (old.get("pack") or {}).get("sum"):
                kept += 1   # the owner's own version
                if old.pop("archived", None):
                    lab.write_json(f, old)
            elif isinstance(old, dict) and old["pack"]["sum"] == values["pack"]["sum"]:
                if old.pop("archived", None):
                    lab.write_json(f, old)
            elif old is not None:
                lab.save(data_dir, "tests", values, i, by=by or "benchmark")
            else:
                new += 1
                lab.write_json(f, {**values, "updated": time.time(), "by": by or "benchmark"})
        full = not cats or len(cats) == len(CATEGORIES)
        what = "" if full else ": " + ", ".join(CATEGORIES[c][0] for c in cats[:3]) + (f" and {len(cats) - 3} more" if len(cats) > 3 else "")
        name = f"Benchmark {LEVELS[level].lower()}{what}"[:120]
        values = {"name": name, "tests": ids, "variants": [{"profile": p} for p in dict.fromkeys(profiles)], "repeat": 1,
                  "notes": "Made on the Benchmark page. Making it again there with the same choice updates this suite."}
        there = next((s for s in lab.suites(data_dir) if s["name"] == name), None)
        if there:   # keep how often, the judge and settings of the variants that stay
            mine = {v["profile"]: [x for x in there["variants"] if x["profile"] == v["profile"]] for v in there["variants"]}
            values.update({k: there[k] for k in ("repeat", "fresh", "judge")}, variants=[x for p in dict.fromkeys(profiles) for x in mine.get(p) or [{"profile": p}]])
        s = lab.save(data_dir, "suites", values, there["id"] if there else None, by=by)
    return {"suite": s, "tests": len(ids), "new": new, "kept": kept}


# ----------------------------------------------------------------------------- the media tools

MEDIA_PACKAGES = (   # as browserkit.PACKAGES; from pypi.org/pypi/<name>/json on 2026-12-24
    ("imageio-ffmpeg", "0.8.2", "the imageio project, with ffmpeg in it", "amd64",
     "5d/14/3b70aad546d18016d41ab45f41046ea0ab857a9b353fdf12f3f07a7a6f15/imageio_ffmpeg-0.8.2-py3-none-manylinux_2_28_x86_64.whl",
     67998765, "4749aa8d7c46c0c194373e97d0dba0b8cee66cd1c4fcea84a91ac37d46f79dc1"),
    ("imageio-ffmpeg", "0.8.2", "the imageio project, with ffmpeg in it", "arm64",
     "1f/bb/215ed2738b3bc7ecfd2021d6017fcecfdd596615ff2ee4316e04ddd34868/imageio_ffmpeg-0.8.2-py3-none-manylinux_2_28_aarch64.whl",
     60956994, "adc2265a001ea60b92b11898c01e47a4d1f3ff8443d7d5992c8e907dbfe8da92"),
    ("numpy", "2.5.5", "the NumPy project", "amd64",
     "99/61/522b973ba38987b22a4a71beaed2ea6ac9fd4f687baaa2bc9a45100625e0/numpy-2.5.5-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
     15720599, "704d819265e5d1064d932968e9ee85fff2103ccc78c05b878c06943ba27b8507"),
    ("numpy", "2.5.5", "the NumPy project", "arm64",
     "c2/22/82184e9a5b50a4a298e9f8fe0bd8cfc483672dbfea8a3b57c78e2376b139/numpy-2.5.5-cp312-cp312-manylinux_2_27_aarch64.manylinux_2_28_aarch64.whl",
     15284117, "a0750f2156d53446caca85663d0b65d67214e1664b9050454a731ea1418d176a"),
    ("pillow", "13.0.0", "the Pillow project", "amd64",
     "e6/99/fdf65cc539e266ab93546c261bdf98411fe165c6e4e13f9dbf597097192b/pillow-13.0.0-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
     7144542, "42d63be3af4f9b951b199b0a9d23365d37ab14687e6d77b74940432c8515c4ca"),
    ("pillow", "13.0.0", "the Pillow project", "arm64",
     "3b/bb/9e30e8ed18c20800ee327a12107d5249ad8dc444867b3adfcc21654e3c71/pillow-13.0.0-cp312-cp312-manylinux_2_27_aarch64.manylinux_2_28_aarch64.whl",
     6519309, "8bf295fe459343bc6093c8e5e0df60bfa189e0fcb775a22e2c2488fdeccc6c0d"),
)
MEDIA_DOCKERFILE = (f"FROM {browserkit.IMAGE}\nUSER root\nCOPY wheels /tmp/wheels\n"
                    "RUN python3 -m pip install --no-index --no-deps --no-cache-dir --break-system-packages /tmp/wheels/*.whl && rm -rf /tmp/wheels "
                    "&& f=$(python3 -c 'import imageio_ffmpeg as i; print(i.get_ffmpeg_exe())') && chmod 755 \"$f\" && ln -s \"$f\" /usr/local/bin/ffmpeg\n")
MEDIA = "yss-media:" + hashlib.sha256((MEDIA_DOCKERFILE + json.dumps(MEDIA_PACKAGES)).encode()).hexdigest()[:12]
MEDIA_PROBE = ("import numpy, subprocess\nfrom PIL import Image\n"
               "r = subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=red:s=16x16:d=1', '-c:v', 'libx264', '-y', '/tmp/x.mp4'])\n"
               "print('YSS-OK media' if r.returncode == 0 else 'ffmpeg failed')\n")
MEDIA_NOT_INSTALLED = "the video tools for this test aren't installed yet: Model Comparison → Benchmark → Install the video tools"
BROWSER_NOT_INSTALLED = "the isolated browser this test is checked with isn't installed yet: Settings → Tools → Live browser → Install"


class MediaKit(browserkit.Kit):
    """ffmpeg, NumPy and Pillow on top of the isolated browser's image (`browser`: its Kit, installed first when missing)."""
    name, missing, file = "the video tools", MEDIA_NOT_INSTALLED, "media-kit.json"

    def __init__(self, browser: browserkit.Kit, *a, **kw):
        super().__init__(*a, **kw)
        self.browser = browser

    @property
    def image(self) -> str:
        return MEDIA

    def parts(self, arch: str = "amd64") -> list[dict]:
        own = [{"name": f"{n} {v}", "by": by, "source": "pypi.org", "size": browserkit._mb(size), "sha256": sha}
               for n, v, by, a, _p, size, sha in MEDIA_PACKAGES if a in ("", arch)]
        return own + ([] if self.browser.installed() else self.browser.parts(arch))

    def _make(self, step, stop) -> None:
        if not self.browser.installed(fresh=True):
            step("Installing the isolated browser first")
            self.browser.install(say=lambda text: step(text), stop=stop)
        step("Checking Docker")
        arch = (self._run("ask Docker", "version", "--format", "{{.Server.Arch}}", timeout=30).stdout or b"").decode().strip()
        files = {}
        for name, version, _by, a, path, size, sha in MEDIA_PACKAGES:
            if a in ("", arch):
                step(f"Downloading {name} {version} ({browserkit._mb(size)}) from pypi.org and checking it")
                files[path.rsplit("/", 1)[1]] = browserkit.fetch(browserkit.PYPI + path, size, sha, self.opener, stop)
        if not files:
            raise browserkit.KitError(f"the video tools aren't available for this processor ({arch})")
        step("Putting it together (no network)")
        new = f"yss-media:new-{hashlib.sha256(str(time.time_ns()).encode()).hexdigest()[:8]}"
        try:
            self._run("put the video tools together", "build", "--network", "none", "-t", new, "-", timeout=900,
                      stdin=browserkit.context(files, MEDIA_DOCKERFILE))
            step("Trying it once")
            r = self._run("start the video tools", "run", "--rm", "-i", "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                          "--read-only", "--tmpfs", "/tmp:rw,size=256m", "--memory", "1024m", "--pids-limit", "256", "--user", "1000:1000", "-e", "HOME=/tmp",
                          new, "python3", "-", timeout=180, stdin=MEDIA_PROBE.encode())
            if b"YSS-OK media" not in (r.stdout or b""):
                raise browserkit.KitError("the video tools were put together but don't work, so they aren't used")
            self._run("finish the video tools", "tag", new, MEDIA, timeout=30)
        finally:
            self.docker("image", "rm", new, timeout=60)


IMAGES = {PAGE_IMAGE: (browserkit.IMAGE, BROWSER_NOT_INSTALLED), MEDIA_IMAGE: (MEDIA, MEDIA_NOT_INSTALLED),
          CAD_IMAGE: (cad.IMAGE, "the CAD tools this test needs aren't installed yet: Settings → Software library → CAD tools → Install")}


def image(name: str) -> tuple[str, str]:
    """A test's image name -> (the real one, what to say when it isn't there). Only ordinary images are downloaded by a run."""
    return IMAGES.get(name, (name, ""))
