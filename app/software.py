"""The software library: what the assistant can do, which extra software each of those things needs, and installing it.
One list for the app (Settings -> Software library, /api/tools/library), `ai software` and the Setup window. Standard library only.

Nothing here is ever downloaded on its own: a person picks it. The tools that run in Docker are browserkit.Kit objects
(fixed downloads, checked by SHA-256, tried once before they count as installed); voice is voice.py's own setup; Docker is
`ai docker setup`, which opens its own window because Docker shows its own terms."""
import threading
import time

# name: (title, what it is for, category, about how many MB to download, what it is, what it needs first)
SOFTWARE = {
    "docker": ("Docker Desktop", "Runs the assistant's tools in a virtual machine, away from your files", "base", 600, "docker", ()),
    "browser": ("Isolated browser", "Opens web pages and tries out what the assistant builds", "web", 2000, "kit", ("docker",)),
    "node": ("Node.js", "Runs apps written in JavaScript, and checks JavaScript files for mistakes", "web", 80, "kit", ("docker",)),
    "cad": ("CAD tools", "Makes and reads exact 3D parts (STEP, STL)", "make", 400, "kit", ("docker", "browser")),
    "ghidra": ("Ghidra", "Looks inside programs: what they do, why they fail", "make", 710, "kit", ("docker",)),
    "media": ("Video tools", "The model comparison tests with videos, sound and 3D models", "lab", 90, "kit", ("docker", "browser")),
    "listen": ("Speech to text", "Turns what you say into text, on this PC", "voice", 160, "voice", ()),
    "speak": ("Natural voice", "Reads answers aloud with a natural voice made on this PC", "voice", 90, "voice", ()),
    "train_fast": ("Training: Fast", "Trains models on the graphics card. Much quicker", "train", 2634, "torch", ()),
    "train_simple": ("Training: Simple", "Trains models on the processor. Works on any PC, slower", "train", 137, "torch", ()),
}
CATEGORIES = {"base": "Needed by most", "web": "Web and apps", "make": "Making and inspecting", "voice": "Voice", "lab": "Model comparison", "train": "Training"}
KITS = tuple(n for n, s in SOFTWARE.items() if s[4] == "kit")
ORDER = tuple(SOFTWARE)   # also the order things are installed in: what others need comes first

# name: (title, what you get, the software it needs, the tools it switches, an example to ask for)
FUNCTIONS = {
    "sandbox": ("Run code safely", "Tries out scripts in a throwaway box that can't see your files.", ("docker",), ("run_sandboxed",),
                "Write a script that renames photos by date, and test it first."),
    "browser": ("Use a real browser", "Opens what it builds, clicks through it and shows you the picture.", ("docker", "browser"), ("browser", "run_app"),
                "Build a to-do page and check in the browser that adding an item works."),
    "node": ("Try out Node.js apps", "Also starts apps that need Node.js, and finds mistakes in JavaScript files.", ("docker", "browser", "node"), (),
             "Start this Express app and see if the login page works."),
    "cad": ("Design CAD parts", "Makes exact parts from a description, measures them, and shows them in 3D.", ("docker", "browser", "cad"), ("cad",),
            "Make a bracket 60 x 40 x 5 mm with four 4 mm holes, as a STEP file."),
    "decompile": ("Look inside programs", "Reads a program's code without starting it.", ("docker", "ghidra"), ("decompile",),
                  "What does tool.exe do, and why does it say 'file not found'?"),
    "listen": ("Talk to it", "The microphone button turns speech into text, only on this PC.", ("listen",), (), "Tap the microphone and speak."),
    "speak": ("Hear answers", "Answers are read aloud in a natural voice.", ("speak",), (), "Turn on 'Read answers aloud' under Voice."),
    "train": ("Train and make models", "Makes a new model from your own text, or trains one made here further. Fast or Simple, either is enough.",
              (), (), "In Model Comparison & Training, open Train a model."),
    "media": ("Test models with video and 3D", "The model comparison tests that make or cut videos and build 3D models.", ("docker", "browser", "media"), (),
              "In the Lab, run the test set 'Video'."),
}


def size_text(mb: int) -> str:
    return f"about {mb / 1000:.1f} GB".replace(".0 ", " ") if mb >= 1000 else f"about {mb} MB"


def needs(names) -> list[str]:
    """These and everything they need, in the order to install them."""
    want: set[str] = set()

    def add(n: str) -> None:
        if n not in want:
            want.add(n)
            for x in SOFTWARE[n][5]:
                add(x)
    for n in names:
        add(n)
    return [n for n in ORDER if n in want]


class Library:
    """What is here, and one installation at a time. `kits` are browserkit.Kit by name, `voice` a voice.Voice,
    `docker_setup()` opens Docker's own setup, `docker_up(start)` says whether Docker runs (and may start it)."""

    def __init__(self, kits: dict, voice, docker_setup, docker_up, docker_there, sleep=time.sleep, train=None):
        self.kits, self.voice, self.train = kits, voice, train
        self.docker_setup, self.docker_up, self.docker_there, self.sleep = docker_setup, docker_up, docker_there, sleep
        self.lock = threading.Lock()
        self.job: dict | None = None
        self.stop = False

    def have(self, name: str, up: bool | None = None) -> bool:
        kind = SOFTWARE[name][4]
        if kind == "docker":
            return bool(self.docker_there())
        if kind == "torch":
            return bool(self.train and self.train.installed(name[6:]))
        if kind == "kit":
            return self.kits[name].installed(self.docker_up(False) if up is None else up)
        s = self.voice.status()
        return bool(s["ready"] if name == "listen" else s["tts"]["ready"])

    def item(self, name: str, up: bool, voice: dict) -> dict:
        title, what, cat, mb, kind, first = SOFTWARE[name]
        size = size_text(mb)
        out = {"name": name, "title": title, "what": what, "category": cat, "size": size, "mb": mb, "kind": kind, "needs": list(first),
               "installed": False, "busy": False, "step": "", "error": "", "parts": [], "note": "", "can": True, "why": ""}
        if kind == "torch":
            if not self.train:
                out.update(can=False, why="Not available here.")
                return out
            t = self.train.item(name[6:])
            out.update({k: t[k] for k in ("installed", "busy", "step", "parts", "can", "why", "mb")}, what=t["what"])
            both = self.train.installed("fast") and self.train.installed("simple")
            out["active"] = bool(both and self.train.active() == name[6:])
            out["size"] = size_text(t["mb"])
            if t["can"]:
                out["note"] = f"Picked for this PC: PyTorch {t['build_label']} build." + (" A better build fits now; install it again to get it." if t["better"] else "")
            j = self.train.job_view() or {}
            if j.get("way") == name[6:] and j.get("state") == "error":
                out["error"] = j["error"]
        elif kind == "kit":
            v = self.kits[name].view(up)
            out.update({k: v[k] for k in ("installed", "busy", "step", "error", "parts")})
        elif kind == "docker":
            out["installed"] = bool(self.docker_there())
            out["parts"] = [{"name": "Docker Desktop", "by": "Docker Inc", "source": "docker.com", "size": size, "sha256": ""}]
            out["note"] = "" if up or not out["installed"] else "Not running now; it starts by itself when it is needed."
        elif name == "listen":
            out["installed"] = bool(voice["ready"])
            m = next((x for x in voice["models"] if x["name"] == voice["model"]), None)
            out["parts"] = [{"name": "whisper.cpp", "by": "the whisper.cpp project", "source": "github.com", "size": "about 10 MB", "sha256": ""},
                            {"name": f"Speech model: {m['label'] if m else voice['model']}", "by": "OpenAI, packed by whisper.cpp", "source": "huggingface.co",
                             "size": f"{m['size'] / 1e6:.0f} MB" if m else "", "sha256": ""}]
        else:
            out["installed"] = bool(voice["tts"]["ready"])
            out["parts"] = [{"name": "Piper with the voice Lessac", "by": "the Piper project (rhasspy)", "source": "github.com and huggingface.co",
                             "size": size, "sha256": ""}]
            if not voice["tts"].get("available", True):
                out["note"] = "Only on Windows for now."
        return out

    def view(self, enabled) -> dict:
        """`enabled(function name, its tools)` -> True, False, or None where there is nothing to switch."""
        up, voice = bool(self.docker_up(False)), self.voice.status()
        items = [self.item(n, up, voice) for n in SOFTWARE]
        have = {i["name"] for i in items if i["installed"]}
        funcs = []
        for n, (title, what, req, tools, example) in FUNCTIONS.items():
            missing = [x for x in needs(req) if x not in have]
            if n == "train":   # either way is enough; the one picked for this PC when there is none
                ways = [i for i in items if i["kind"] == "torch"]
                req = [i["name"] for i in ways]
                fit = [i["name"] for i in ways if i["can"]]
                missing = [] if any(i["installed"] for i in ways) else fit[:1]
            funcs.append({"name": n, "title": title, "what": what, "needs": needs(req), "missing": missing, "tools": list(tools),
                          "example": example, "on": enabled(n, tools)})
        return {"software": items, "functions": funcs, "categories": CATEGORIES, "docker_running": up, "job": self.job_view()}

    def job_view(self) -> dict | None:
        j = self.job
        if not j:
            return None
        out = {k: v for k, v in j.items() if k != "thread"}
        out["secs"] = round((j["ended"] or time.time()) - j["since"])
        now = j["now"]
        if now in self.kits:
            out["step"] = self.kits[now].step or out["step"]
        elif now in ("train_fast", "train_simple") and self.train and self.train.job:
            t = self.train.job
            out["step"], out["done_bytes"], out["total_bytes"] = t.get("step") or out["step"], t.get("done", 0), t.get("total", 0)
        elif now in ("listen", "speak"):
            v = self.voice.job_view() or {}
            if v.get("total"):
                out["done_bytes"], out["total_bytes"] = v.get("done", 0), v["total"]
                out["step"] = f"Downloading {v.get('file', '')}"
        return out

    def install(self, names, ready=lambda n: None) -> dict:
        """Installs these and what they need, one after the other, in the background. A failure skips only what needs the
        failed one. `ready(name)` is called after each that was installed."""
        bad = [n for n in names if n not in SOFTWARE]
        for n in names:
            if n in SOFTWARE and SOFTWARE[n][4] == "torch" and self.train and not self.train.item(n[6:])["can"]:
                raise ValueError(self.train.item(n[6:])["why"])
        if bad or not names:
            raise ValueError(f"unknown software: {', '.join(bad)}" if bad else "nothing was chosen")
        with self.lock:
            if self.job and self.job["state"] == "running":
                raise RuntimeError("something is being installed already; it goes on by itself")
            self.stop = False
            todo = [n for n in needs(names) if not self.have(n)]
            self.job = {"state": "running" if todo else "done", "todo": todo, "done": [], "failed": {}, "now": "", "step": "", "since": time.time(),
                        "ended": 0 if todo else time.time()}
        if todo:
            t = threading.Thread(target=self._run, args=(ready,), daemon=True)
            self.job["thread"] = t
            t.start()
        return self.job_view()

    def cancel(self) -> None:
        self.stop = True
        if self.train and self.job and self.job["now"].startswith("train_"):
            self.train.cancel()
        if self.job and self.job["now"] in ("listen", "speak"):
            self.voice.cancel_setup()

    def _run(self, ready) -> None:
        j = self.job
        for n in j["todo"]:
            if self.stop:
                break
            j["now"], j["step"] = n, "Getting ready"
            blocked = [x for x in needs([n]) if x in j["failed"]]
            try:
                if blocked:
                    raise RuntimeError(f"it needs {SOFTWARE[blocked[0]][0]}, which didn't work")
                self._one(n, j)
                j["done"].append(n)
                ready(n)
            except Exception as e:  # noqa: BLE001  (shown beside the software; the others go on)
                if not self.stop:
                    j["failed"][n] = str(e) or type(e).__name__
        j.update(state="stopped" if self.stop else "error" if j["failed"] else "done", now="", step="", ended=time.time())

    def _one(self, n: str, j: dict) -> None:
        kind = SOFTWARE[n][4]
        if kind == "docker":
            j["step"] = "Docker's own setup window is open on this PC: follow it there"
            self.docker_setup()
            for _ in range(720):   # an hour: a big download, and its terms wait for the person
                if self.stop:
                    raise RuntimeError("stopped")
                if self.docker_there() and self.docker_up(False):
                    return
                self.sleep(5)
            raise RuntimeError("Docker isn't ready yet. Finish its setup window (Windows may need a restart), then try again")
        if kind == "torch":
            j["step"] = "Downloading PyTorch"
            self.train.install(n[6:], wait=True, say=lambda t: j.update(step=t))
            t = self.train.job_view() or {}
            if t.get("state") != "done":
                raise RuntimeError(t.get("error") or "it stopped before the end")
            return
        if kind == "kit":
            j["step"] = "Starting Docker"
            if not self.docker_up(True):
                raise RuntimeError("Docker isn't running. Open Docker Desktop, then try again")
            self.kits[n].install(stop=lambda: self.stop)
            return
        self.voice.start_setup(self.voice.status()["model"] if n == "listen" else "tts")
        while (self.voice.job_view() or {}).get("state") == "running":
            self.sleep(0.5)
        v = self.voice.job_view() or {}
        if v.get("state") != "done":
            raise RuntimeError(v.get("error") or "it stopped before the end")
