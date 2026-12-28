"""The isolated box a test run's agent works in. Standard library only.

Each box is a fresh Linux container that lives for one test (or one series of repeats that continue each other).
As light as it can be: reading and writing files needs no container at all, so one is started only by the first
command (and Docker with it); most tests of words and files never start anything. As strict as it can be:

  - `--network none` unless the test turns the internet on, `--cap-drop ALL`, `no-new-privileges`, a read-only
    system with a small /tmp, process/memory/CPU caps and an unprivileged user (the same lock-down as sandbox.py);
  - with internet it still has no way out of its own: it sits on a network without one, and only the filter from
    browser.py (public addresses, ports 80 and 443) gets it to the web, or only to the sites the test names. So it
    can't reach this PC, the home network, or a site where the answers are;
  - a command that prints without end or fills the disk is stopped (PRINT_MAX, DISK_MAX);
  - the marks are worked out in a new container (`renew`): nothing the model left running can touch them;
  - the only folder from this PC it sees is its own new, empty work folder (mounted at /work), into which the
    test's files are written as copies;
  - it is removed when the test ends; the work folder stays with the run's logs so you can look at what it made.

The agent's tools act only on the box: file tools on /work (checked on the real path, so links can't point out of
it) and `run_command` as bash inside the container, with the command sent on stdin (never on a command line).
There is no way from these tools to this PC's files, programs or the person's shared folders.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path, PurePosixPath

import cad
import labmemory
import sandbox
import tools

IS_WIN = os.name == "nt"
OUT_CAP = 20_000
READ_CHARS = 12_000
WORK = "/work"
NOTE_APPROVE = " The person must approve."
NETWORK = "yss-lab"             # its own network, without a way out
MEMORY = "1g"                   # when the test doesn't say: a box is for small programs
SAME_START = 80                # a second write_file that starts with the same characters is a new version, not a part
DEEPEST = 16                   # folders deep: below that, Docker on Windows gives a box's user "Input/output error"
LIFE = 24 * 3600                # seconds until a box ends by itself, should the app be gone
PRINT_MAX = 16 * 1024 * 1024    # what one command may print
KEEP_HEAD, KEEP_TAIL = 200_000, 200_000
DISK_MAX = 4 * 1024 ** 3        # what a box may put on this PC's disk
DISK_LEFT = 1024 ** 3           # and it never takes the last of it


class BoxError(Exception):
    pass


class BoxDown(BoxError):
    """The box itself can't be started: that is no result of the model's action, the test can't go on."""


def folder_size(root: Path) -> int:
    n = 0
    for d, _, files in os.walk(root):
        for x in files:
            try:
                n += os.lstat(os.path.join(d, x)).st_size
            except OSError:
                pass
    return n


def _quiet():
    return {"creationflags": 0x08000000} if IS_WIN else {}


def _cap(text: str, n: int = OUT_CAP) -> str:
    if len(text) <= n:
        return text
    head = n * 2 // 3
    return f"{text[:head]}\n[... {len(text) - n} characters left out ...]\n{text[-(n - head):]}"


# ------------------------------------------------------------------------------------------- tool definitions

def _spec(name: str, desc: str | None = None, **param_desc) -> dict:
    d = copy.deepcopy(tools.SPECS[name][1])
    fn = d["function"]
    fn["description"] = (desc or fn["description"]).replace(NOTE_APPROVE, "").replace("Windows marks it as downloaded.", "")
    for k, v in param_desc.items():
        fn["parameters"]["properties"][k]["description"] = v
    return d


def definitions(network: bool = False, sites=(), image: str = "") -> list[dict]:
    """The tools a model gets inside a box (OpenAI style). With a list of sites there is no search or fetch_page: those
    run on this PC and would go anywhere; run_command reaches the sites through the filter."""
    out = [
        _spec("list_dir", "List the files and folders in a folder of the box, with sizes.",
              path="Folder path in the box (default /work)"),
        _spec("read_file", path="File path in the box (relative paths start in /work)"),
        _spec("search_files", path="Folder, or one file, in the box to search in"),
        _spec("write_file", path="File path in the box (relative paths start in /work)"),
        _spec("append_file", path="File path in the box (the file must already exist)"),
        _spec("edit_file", path="File path in the box"),
        _spec("delete_path", "Delete a file or folder in /work.", path="File or folder path in the box"),
        {"type": "function", "function": {
            "name": "run_command",
            "description": "Run a bash command or script in the box (Linux) and return its output and exit code. "
                           "It starts in /work. Use it for anything the file tools can't do: running programs, "
                           "tests, installing nothing that needs the internet unless the internet is on.",
            "parameters": {"type": "object", "properties": {
                "command": {"type": "string", "description": "The command or script (bash)"},
                "timeout_seconds": {"type": "integer", "description": "Stop after this many seconds (default 120, max 600)"}},
                "required": ["command"]}}},
    ]
    out[0]["function"]["parameters"]["required"] = []
    if image in ("@cad", cad.IMAGE):   # only there: one more description in every test would change all the others
        out.append(_spec("cad", path="A STEP, IGES, BREP, STL, OBJ, PLY, 3MF or DXF file in the box to open",
                         save="Files to save in the box, the ending says the kind: .step, .stl, .3mf, .glb, .dxf (the outline cut at half height), .svg, .brep, .png (the pictures)"))
    if network and not sites:
        out += [_spec("web_search"), _spec("fetch_page")]
    return out


def system_hint(box: "Box | None") -> str:
    if box is None:
        return "You have no tools in this test: answer directly."
    sites = getattr(box, "sites", None)
    net = "There is NO internet in the box." if not box.network else \
        f"Of the internet only these sites can be reached: {', '.join(sites)}." if sites else \
        "The internet is ON in the box: public websites, through the proxy that is already set."
    return (f"You are working inside an isolated Linux box (a Docker container, image {box.image}). Your files are in "
            f"/work; nothing else from any real computer is reachable. {net} Use the tools to look at, create and run "
            "things; run_command runs bash in /work. Work step by step and check your results.")


# ------------------------------------------------------------------------------------------- the box

class Box:
    """A work folder, and a container for it from the first command on. `start()` raises BoxDown (no Docker, image
    missing, ...). `stop`: once set, nothing is started any more. `told(**what)` hears of every start."""

    def __init__(self, work: Path, network: bool = False, image: str = "", memory: str = "", cpus: float | None = None,
                 sites=(), stop: threading.Event | None = None, told=lambda **what: None):
        self.work = Path(work)
        self.work.mkdir(parents=True, exist_ok=True)
        self.network = bool(network)
        import labpack
        deep = len(self.work.resolve().parts) - 1
        if sandbox.IS_WIN and deep > DEEPEST:
            raise BoxError(f"the folder for this test is {deep} folders deep, and Docker on Windows reaches at most {DEEPEST}. "
                           f"Move the app's data folder closer to the drive's root (data_dir in config.toml). It is: {self.work}")
        self.image, self.missing = labpack.image(image or sandbox.SETTINGS["image"])
        self.sites = list(sites or ()) if network else []
        self.stop, self.told = stop, told
        self.memory = memory or MEMORY
        self.cpus = cpus or sandbox.SETTINGS["cpus"]
        self.name = f"yss-lab-{uuid.uuid4().hex[:10]}"
        self.started = self.closed = False
        self.spent = 0.0          # seconds it took to start, all starts together
        self._procs: set[subprocess.Popen] = set()
        self._lock = threading.Lock()

    # -- life cycle

    def argv(self) -> list[str]:
        return sandbox.DOCKER + [
            "run", "-d", "--rm", "--name", self.name, "--init",
            "--network", NETWORK if self.network else "none", *self.proxy_env(),
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--read-only", "--tmpfs", "/tmp:rw,nosuid,nodev,size=512m",
            "--ulimit", f"fsize={DISK_MAX}", "--ulimit", "core=0",
            "--pids-limit", "256", "--memory", self.memory, "--memory-swap", self.memory, "--cpus", str(self.cpus),
            "--user", "1000:1000", "-e", "HOME=/tmp", "-e", "PYTHONUNBUFFERED=1",
            "-v", f"{self.work}:{WORK}", "-w", WORK,
            "--label", "yss-lab=1",
            self.image, "sleep", str(LIFE)]

    def proxy_env(self) -> list[str]:
        if not self.network:
            return []
        at, out = f"http://{self.name}-net:3128", []
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            out += ["-e", f"{k}={at}"]
        return out + ["-e", "NO_PROXY=localhost,127.0.0.1", "-e", "no_proxy=localhost,127.0.0.1", "-e", "NODE_USE_ENV_PROXY=1"]

    def start(self, stop: threading.Event | None = None) -> str:
        """Start the container now. Returns a note (e.g. that the image was downloaded first)."""
        t = time.monotonic()
        try:
            note = self._start(stop or self.stop)
        except BoxDown:
            raise
        except BoxError as e:
            raise BoxDown(str(e)) from None
        took = time.monotonic() - t
        self.spent += took
        self.told(name=self.name, image=self.image, network=self.network, sites=self.sites, memory=self.memory,
                  note=note, ms=round(took * 1000))
        return note

    def _filter(self) -> None:
        """The box's only way to the web, in a container of its own."""
        import browser
        try:
            browser.ensure_network(NETWORK)
            net = f"{self.name}-net"
            extra = ("--label", "yss-lab=1", "-e", f"YSS_LIFE={LIFE}", *(("-e", f"YSS_ONLY={','.join(self.sites)}") if self.sites else ()))
            for step in (browser.proxy_argv(net, extra), ["network", "connect", NETWORK, net], ["start", net]):
                r = browser._d(*step, timeout=60)
                if r is None or r.returncode:
                    raise BoxError("the box's way to the internet didn't start: " + sandbox._decode((r.stderr if r else b"") or b"")[-300:])
        except browser.BrowserError as e:
            raise BoxError(str(e)) from None

    def _pull(self, image: str) -> str:
        have = sandbox._exec(sandbox.DOCKER + ["image", "inspect", image], timeout=30)
        if have is not None and not have.returncode:
            return ""
        if self.missing and image == self.image:
            raise BoxError(self.missing)   # made on this PC after the person said yes, never downloaded by a run
        p = sandbox._exec(sandbox.DOCKER + ["pull", image], timeout=900)
        if p is None or p.returncode:
            raise BoxError(f"couldn't download the box image {image}: " + sandbox._decode((p.stderr if p else b"") or b"")[-300:])
        return f"downloaded the box image {image} first"

    def _start(self, stop: threading.Event | None) -> str:
        if self.closed or (stop is not None and stop.is_set()):
            raise BoxError("stopped")
        st = sandbox.status(fresh=True)["linux"]
        sandbox.make_room(sandbox.NEED_GB)
        if not st["ok"] and st.get("startable"):
            sandbox.ensure_docker()
            st = sandbox.status(fresh=True)["linux"]
        if not st["ok"]:
            raise BoxError(f"Docker isn't available: {st.get('how', '')}".strip())
        if stop is not None and stop.is_set():
            raise BoxError("stopped")
        note = self._pull(self.image)
        self.started = True   # from here on there may be something to take away
        try:
            if self.network:
                self._pull(sandbox.SETTINGS["image"])   # what the filter runs in
                self._filter()
            r = sandbox._exec(self.argv(), timeout=120)
            if r is None or r.returncode:
                raise BoxError("the box didn't start: " + sandbox._decode((r.stderr if r else b"") or b"")[-400:])
            if self.closed:   # stopped meanwhile
                raise BoxError("stopped")
            if not self.sees_files():   # found now, not by a model that waits for its files to come back
                raise BoxError(f"the box can't reach its files in {self.work}. Restart Docker Desktop, then try again")
        except BoxError:
            self.renew()
            raise
        return note

    def sees_files(self) -> bool:
        """Can the box's own user reach /work? (root often still can when it can't.)"""
        r = sandbox._exec(sandbox.DOCKER + ["exec", self.name, "ls", WORK], timeout=30)
        return r is not None and not r.returncode

    def renew(self) -> None:
        """Take the container away with everything that runs in it. The next command gets a new one; /work stays."""
        if self.started:
            sandbox._exec(sandbox.DOCKER + ["rm", "-f", self.name, *([f"{self.name}-net"] if self.network else [])], timeout=60)
            self.started = False

    def close(self) -> None:
        self.closed = True
        self.renew()

    def kill(self) -> None:
        with self._lock:
            procs = list(self._procs)
        for p in procs:
            try:
                p.kill()
            except OSError:
                pass
        self.close()

    # -- running things

    def exec(self, command: str, timeout: int = 120) -> tuple[str, int | None]:
        """Run bash in the box with the script on stdin, starting the box when it isn't there yet. Returns (output, exit
        code). A command that prints or stores too much is stopped, and the box with it: its files stay."""
        if not self.started:
            self.start()
        timeout = max(1, min(int(timeout or 120), 600))
        argv = sandbox.DOCKER + ["exec", "-i", "-w", WORK, self.name,
                                 "timeout", "-k", "5", str(timeout), "bash", "-s"]
        free = self._free()
        p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **_quiet())
        with self._lock:
            self._procs.add(p)
        head, tail, seen = bytearray(), bytearray(), [0]

        def feed():
            try:
                p.stdin.write(command.encode("utf-8"))
                p.stdin.close()
            except (OSError, ValueError):
                pass

        def read():
            try:
                while data := p.stdout.read1(65536):
                    seen[0] += len(data)
                    room = KEEP_HEAD - len(head)
                    head.extend(data[:max(0, room)])
                    tail.extend(data[max(0, room):])
                    if len(tail) > 2 * KEEP_TAIL:
                        del tail[:-KEEP_TAIL]
            except (OSError, ValueError):
                pass
        threads = [threading.Thread(target=x, daemon=True) for x in (feed, read)]
        end, look, why = time.monotonic() + timeout + 30, time.monotonic() + 1, ""
        try:
            for t in threads:
                t.start()
            while threads[1].is_alive():
                threads[1].join(0.1)
                now = time.monotonic()
                if seen[0] > PRINT_MAX:
                    why = f"it printed more than {PRINT_MAX // 1024 ** 2} MB"
                elif now >= look:
                    look = now + 1
                    why, free = self._too_full(free)
                if why or now > end:
                    p.kill()
                    break
            threads[1].join(5)
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(10)
        finally:
            with self._lock:
                self._procs.discard(p)
            if not threads[1].is_alive():
                p.stdout.close()
        del tail[:-KEEP_TAIL]
        left = seen[0] - len(head) - len(tail)
        text = sandbox._decode(bytes(head)) + (f"\n[... {left} characters left out ...]\n" if left > 0 else "") + sandbox._decode(bytes(tail))
        text, code = text.rstrip(), p.returncode
        if why:
            self.renew()   # the command itself may still be running in there
            return (f"{text}\n[stopped: {why}. Everything that was running in the box ended with it; the files in /work are "
                    "still there. Print less, and delete what you don't need.]", 137)
        if code == 124:
            text += f"\n[stopped after {timeout} s]"
        return text, code

    def _free(self) -> int:
        try:
            return shutil.disk_usage(self.work).free
        except OSError:
            return 0

    def _too_full(self, free: int) -> tuple[str, int]:
        """(why the box must stop, or ""; what to compare the free space with next). The disk's free space is quick to
        ask; only when that has gone down a lot is the folder itself counted: something else may have used it."""
        now = self._free()
        low = now < DISK_LEFT
        if not free or not (free - now > DISK_MAX // 4 or (low and free - now > 64 * 1024 ** 2)):
            return "", free
        size = folder_size(self.work)
        if size > DISK_MAX:
            return f"/work holds more than {DISK_MAX // 1024 ** 3} GB", now
        if low and size > 64 * 1024 ** 2:
            return "this PC's disk is almost full", now
        return "", now


# ------------------------------------------------------------------------------------------- the tools

PICTURES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}   # .svg is text and can be read


class _Inside:
    """What tools.read_file may open for a box: only files inside its folder (BoxTools.path)."""

    def __init__(self, box_tools: "BoxTools"):
        self.box = box_tools

    def check(self, p: Path) -> Path:
        real = p.resolve()
        if real != self.box.root and self.box.root not in real.parents:
            raise tools.ToolError("that points outside /work")
        return real


def new_version(old: str, new) -> bool:
    """Is `new` the whole file again, better, and not its next part? A next part never starts the way the file does.
    The same rule as newVersion in web/js/chat.js."""
    if not isinstance(new, str):
        return False
    old, new = old.lstrip(), new.lstrip()
    return len(old) >= SAME_START and new[:SAME_START] == old[:SAME_START] and len(new) * 2 >= len(old)


class BoxTools:
    """Runs the model's tool calls against one box. Files are handled on the work folder directly (it is the
    box's /work), commands inside the container."""

    def __init__(self, box: Box, data_dir: Path | None = None, mem=None):
        self.box = box
        self.mem = mem if mem is not None and mem.works else None   # labmemory.Memory: handle results as a chat does
        self.root = box.work.resolve()
        self.data_dir = data_dir
        self.written: set[str] = set()  # files written by write_file in this answer (refuse a 2nd plain write)

    def new_answer(self) -> None:
        self.written.clear()

    def path(self, p, must_exist: bool = False) -> Path:
        if p is None or p == "":
            p = WORK
        if not isinstance(p, str):
            raise tools.ToolError("path must be text")
        p = p.replace("\\", "/")
        pp = PurePosixPath(p)
        if pp.is_absolute():
            try:
                rel = pp.relative_to(WORK)
            except ValueError:
                raise tools.ToolError(f"{p} is outside /work: the file tools only reach /work (use run_command "
                                      "to look at the rest of the box)") from None
        else:
            rel = pp
        if any(":" in part for part in rel.parts):
            raise tools.ToolError(f"{p}: names with ':' aren't allowed (the box is Linux: paths look like /work/a/b.txt)")
        target =(self.root / Path(*rel.parts)) if rel.parts else self.root
        real = target.resolve()
        if real != self.root and self.root not in real.parents:
            raise tools.ToolError(f"{p} points outside /work")
        if must_exist and not real.exists():
            raise tools.ToolError(f"{p} doesn't exist")
        return real

    def show(self, real: Path) -> str:
        rel = real.relative_to(self.root).as_posix()
        return WORK if rel == "." else f"{WORK}/{rel}"

    def outline(self, name: str, args: dict) -> dict | None:
        """Where the parts of the file it just worked on are, with the box's own paths (for the model's file index)."""
        try:
            real = self.path(args.get("path"))
            o = tools.outline(name, {**args, "path": str(real)}, _Inside(self))
            return o and {**o, "path": self.show(real)}
        except (tools.ToolError, OSError):
            return None

    def run(self, name: str, args: dict) -> dict:
        """{"output", "status": "ok"|"error", "exit_code"?}"""
        args = args if isinstance(args, dict) else {}
        if self.mem:
            if name == "working_notes":
                return self.mem.save_notes(args)
            args = self.mem.read_args(name, labmemory.unquote_args(name, args))
            if tools.note_as_text(args):
                return {"output": tools.NOTE_MSG, "status": "error"}
        try:
            fn = getattr(self, f"t_{name}", None)
            if fn is None:
                raise tools.ToolError(f"there is no tool {name} in the box")
            out = fn(args)
            if isinstance(out, tuple):
                text, code = out
                return {"output": _cap(text or "(no output)"), "status": "ok" if code == 0 else "error", "exit_code": code}
            # a read is as long as was asked for; the memory's own limit for one result comes when it is sent
            return {"output": out if self.mem and name == "read_file" else _cap(out), "status": "ok"}
        except BoxDown:
            raise
        except tools.ToolError as e:
            return {"output": f"Error: {e}", "status": "error"}
        except (OSError, BoxError, UnicodeError) as e:
            return {"output": f"Error: {e}", "status": "error"}

    # each t_<name> returns text, or (text, exit code)

    def t_list_dir(self, a):
        d = self.path(a.get("path"), must_exist=True)
        if not d.is_dir():
            raise tools.ToolError(f"{self.show(d)} is not a folder")
        rows = []
        for x in sorted(d.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:500]:
            rows.append(f"{x.name}/" if x.is_dir() else f"{x.name}  ({x.stat().st_size:,} bytes)")
        return f"{self.show(d)}:\n" + ("\n".join(rows) if rows else "(empty)")

    def t_read_file(self, a):
        f = self.path(a.get("path"), must_exist=True)
        if not f.is_file():
            raise tools.ToolError(f"{self.show(f)} is not a file")
        if f.suffix.lower() in PICTURES:
            raise tools.ToolError(f"{self.show(f)} is a picture ({f.stat().st_size:,} bytes), and pictures can't be looked at in this box, by no tool. "
                                  "It exists and was written. Check once in the source (positions, sizes, colours) or with one short script, then finish.")
        # the PC's own read_file (maps, names, several places), looking only inside the box's folder
        real: dict[str, str] = {str(f): self.show(f)}
        parts = a.get("parts") or None
        if isinstance(parts, list):
            parts = [dict(x) if isinstance(x, dict) else x for x in parts]
            for x in parts:
                if isinstance(x, dict) and x.get("path"):
                    g = self.path(x["path"], must_exist=True)
                    real[str(g)] = self.show(g)
                    x["path"] = str(g)
        most = int(a.get("max_chars") or READ_CHARS)
        try:
            out = tools.read_file(str(f), a.get("start_line") or 1, a.get("max_lines") or None, _Inside(self), a.get("start_char") or 0,
                                  most if self.mem else min(most, READ_CHARS), a.get("name") or "", parts)
        except tools.ToolError as e:   # the box's own path, not where the folder is on this PC
            out = str(e)
            for full, shown in real.items():
                out = out.replace(full, shown)
            raise tools.ToolError(out) from None
        for full, shown in real.items():
            out = out.replace(full, shown)
        return out

    def t_search_files(self, a):
        p = self.path(a.get("path"), must_exist=True)
        out = tools.search_files(str(p), a.get("pattern") or "*", a.get("text") or "", _Inside(self), a.get("texts") or None,
                                 bool(a.get("regex")), a.get("context") or 0)
        return re.sub(re.escape(str(self.root)) + r"([^\n:]*)", lambda m: WORK + m[1].replace("\\", "/"), out)

    def _content(self, a) -> str:
        c = a.get("content")
        if not isinstance(c, str):
            raise tools.ToolError("content must be text")
        rep = a.get("repeat") or 1
        try:
            rep = int(rep)
        except (TypeError, ValueError):
            raise tools.ToolError("repeat must be a whole number") from None
        if rep < 1 or len(c) * rep > 50_000_000:
            raise tools.ToolError("repeat must be at least 1 and the result at most 50 MB")
        return c * rep

    def t_write_file(self, a):
        if a.get("append") is True:  # the older write_file(append=true): same as append_file
            return self.t_append_file(a)
        f = self.path(a.get("path"))
        key = str(f)
        if key in self.written and not a.get("replace") and not (f.is_file() and new_version(
                f.read_text(encoding="utf-8", errors="replace"), a.get("content"))):
            raise tools.ToolError(f"you already wrote {self.show(f)} in this answer: to add the next part use "
                                  "append_file (write_file would replace everything); pass replace=true only to start over")
        text = self._content(a)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8", newline="")
        self.written.add(key)
        return f"Wrote {len(text):,} characters to {self.show(f)}"

    def t_append_file(self, a):
        f = self.path(a.get("path"), must_exist=True)
        text = self._content(a)
        with open(f, "a", encoding="utf-8", newline="") as fh:
            fh.write(text)
        return f"Added {len(text):,} characters to {self.show(f)} (now {f.stat().st_size:,} bytes)"

    def t_edit_file(self, a):
        f = self.path(a.get("path"), must_exist=True)
        raw = f.read_bytes()
        text, bom, codec, crlf = tools.text_format(raw, f)
        try:
            text, made, shown = tools.make_edits(f, text, crlf, a.get("old_text") or "", a.get("new_text", ""), a.get("edits") or None)
        except tools.ToolError as e:
            raise tools.ToolError(str(e).replace(str(f), self.show(f))) from None
        f.write_bytes(bom + text.encode(codec))
        return f"Edited {self.show(f)}.{made}{tools.syntax_note(f, text)}\n{shown}"

    def t_delete_path(self, a):
        f = self.path(a.get("path"), must_exist=True)
        if f == self.root:
            raise tools.ToolError("/work itself can't be deleted")
        if f.is_dir():
            shutil.rmtree(f)
        else:
            f.unlink()
        return f"Deleted {self.show(f)}"

    def t_run_command(self, a):
        cmd = a.get("command")
        if not isinstance(cmd, str) or not cmd.strip():
            raise tools.ToolError("command must be text")
        text, code = self.box.exec(cmd, a.get("timeout_seconds") or 120)
        return f"{text or '(no output)'}\n[exit code {code}]", code

    def t_cad(self, a):
        """The same as in a chat, on the box's files. It works in a CAD box of its own, so nothing here can touch it."""
        if self.box.image != cad.IMAGE:
            raise tools.ToolError("there is no tool cad in the box")
        src = self.path(a["path"], must_exist=True) if a.get("path") else None
        try:
            to = [self.path(s) for s in cad.saves_of(a)]
            made, files = cad.make(a, src, cad.saves_of(a), run_id="")
        except cad.CadError as e:
            raise tools.ToolError(str(e)) from None
        out = [cad.report(json.loads(files["info.json"]))]
        for p in to:
            data = made.get(cad.kind_of(p.name))
            if data:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
            out.append(f"[saved {self.show(p)} ({len(data):,} bytes)]" if data else f"NOT saved: {self.show(p)} (see the notes above)")
        return "\n".join(out)

    def _web(self, name, a):
        if not self.box.network:
            raise tools.ToolError("the internet is off in this test")
        if getattr(self.box, "sites", None):
            raise tools.ToolError("this test only reaches the sites it names: use run_command (curl or python) for those")
        r = tools.run(name, a, data_dir=self.data_dir or self.root)
        return r.get("output") or ""

    def t_web_search(self, a):
        return self._web("web_search", a)

    def t_fetch_page(self, a):
        return self._web("fetch_page", a)


def parse_args(raw: str) -> dict | None:
    try:
        a = json.loads(raw or "{}")
    except ValueError:
        return None
    return a if isinstance(a, dict) else None
