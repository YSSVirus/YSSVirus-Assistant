"""Look inside a program with Ghidra (the NSA's free reverse-engineering tool): what it is, its functions, texts and
imports, and any function as C code. Standard library only.

The program is never started. Ghidra reads a copy of it inside a virtual machine (Docker's Linux VM), there in a container
with no network, no rights and a read-only system. No folder of this PC is shared with it: the copy goes in through a pipe,
Ghidra's own files stay in the VM (one volume per program), and only a few text files with fixed names come back. They are
kept in data/decompile/<checksum>/, so the next look is quick. Without a virtual machine it doesn't run at all.
Ghidra itself is installed only after a person's yes (GhidraKit), from its makers' release with a fixed checksum.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import struct
import subprocess
import tarfile
import threading
import time
import urllib.request
import uuid
from pathlib import Path

import browserkit
import sandbox

# Read on 2026-12-26 from GitHub's release API and Docker Hub. This Ghidra needs Java 25 (its application.properties).
VERSION = "12.2"
ZIP = "ghidra_12.2_PUBLIC_20261016.zip"
URL = f"https://github.com/NationalSecurityAgency/ghidra/releases/download/Ghidra_{VERSION}_build/{ZIP}"
SIZE = 569_712_708
SHA = "2c2cd776db3c1f6a097ba418922378ac3649cadd5e844a6f5f088ae628a7be67"
JAVA_DIGEST = "sha256:4b8048a40721206a8880e8cd3a6a699fb3d94be4afb5c8ff587bbd8b303149a1"
JAVA = f"eclipse-temurin@{JAVA_DIGEST}"   # 25-jdk-noble
JAVA_MB = 140
# `jar` unpacks the zip (the image has no unzip) but forgets which files are programs
DOCKERFILE = f"""FROM {JAVA} AS unpack
COPY {ZIP} /tmp/g.zip
RUN mkdir /u && cd /u && jar xf /tmp/g.zip && mv /u/ghidra_* /ghidra && find /ghidra -type f \\( -name '*.sh' -o -name analyzeHeadless -o -path '*/os/linux_*' \\) -exec chmod 755 {{}} +
FROM {JAVA}
COPY --from=unpack /ghidra /opt/ghidra
"""
KIT = hashlib.sha256((DOCKERFILE + SHA).encode()).hexdigest()[:12]
IMAGE = f"yss-ghidra:{KIT}"
NOT_INSTALLED = ("Ghidra isn't installed on this PC yet. An admin can install it: Settings → Tools → Look inside programs → Install "
                 "(or say yes when the app asks). Don't try to install it another way")
SCRIPT = Path(__file__).resolve().parent / "ghidra" / "YssLook.java"
HEADLESS = "/opt/ghidra/support/analyzeHeadless"
LOCKED = ("--init", "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only",
          "--tmpfs", "/tmp:rw,size=512m", "--pids-limit", "512", "--memory", "3g", "--memory-swap", "3g",
          "--user", "1000:1000", "-e", "HOME=/tmp",
          "-e", "JAVA_TOOL_OPTIONS=-Duser.home=/tmp",   # Java takes the home folder from the system's list, not from HOME
          "-e", "GHIDRA_MAXMEM=2G", "--pull", "never")

# in the VM: a volume is the only thing that stays. /var/tmp, because a new volume takes over its "anyone may write"
WORK = "/var/tmp"
# what the container runs: unpack what comes in, let Ghidra look ("$@"), send back the texts. Fixed: nothing asked for is in it
INSIDE = (f"cd {WORK} && rm -rf out script program.bin && tar -xf - && {{ {HEADLESS} \"$@\" > out/log.txt 2>&1; rm -f program.bin; "
          "tar -cf - out; }")
RESULTS = {"functions.jsonl": 80, "strings.jsonl": 160, "imports.jsonl": 40, "code.jsonl": 40, "log.txt": 20, "info.json": 4}   # MB each
VOLUME = "yss-look-"
NO_VM = ("this only runs inside a virtual machine, and Docker on this PC doesn't use one. On Windows it does by itself; "
         "on Linux use Docker Desktop")

ACTIONS = ("info", "functions", "strings", "imports", "function")
MAX_MB = 200
ANALYSE_SECS, LOOK_SECS = 1200, 600   # Ghidra's own limit for the first look; one later look
KEEP = 12                             # programs whose results are kept; the oldest make room
PAGE, CODE_CHARS, NAMES = 60, 16_000, 8
_FOLDER = re.compile(r"[0-9a-f]{40}")
_one = threading.Lock()


class LookError(Exception):
    """Why a program couldn't be looked into. The message is for the person and the model."""


class GhidraKit(browserkit.Kit):
    """Ghidra on a Java image, put together on this PC from files with fixed checksums, only after a yes."""
    name, missing, file = "Ghidra", NOT_INSTALLED, "ghidra-kit.json"

    @property
    def image(self) -> str:
        return IMAGE

    def parts(self, arch: str = "amd64") -> list[dict]:
        return [{"name": f"Ghidra {VERSION}", "by": "the US National Security Agency's open-source project", "source": "github.com",
                 "size": browserkit._mb(SIZE), "sha256": SHA},
                {"name": "Java 25 (Eclipse Temurin)", "by": "the Eclipse Foundation's official image", "source": "Docker Hub (docker.io)",
                 "size": f"about {JAVA_MB} MB", "sha256": JAVA_DIGEST[7:]}]

    def question(self) -> list[str]:
        g, j = self.parts()
        return ["Ghidra, the tool that looks inside programs, isn't installed on this PC yet. It is installed once, then this goes on",
                f"It downloads {g['name']} from {g['source']} ({g['by']}, {g['size']}) and {j['name']} from {j['source']} ({j['by']}, {j['size']})",
                "Both are checked against fixed SHA-256 checksums before they are used. It runs in Docker's virtual machine, without internet "
                "and without access to your folders; nothing is installed in Windows itself"]

    def _download(self, dest: Path, step, stop) -> None:
        """To a file, not into memory: it is over half a gigabyte."""
        h, got, said = hashlib.sha256(), 0, 0.0
        try:
            with self.opener(URL, timeout=60) as r, open(dest, "wb") as f:
                while b := r.read(1 << 20):
                    got += len(b)
                    if got > SIZE:
                        break
                    h.update(b)
                    f.write(b)
                    if stop():
                        raise browserkit.KitError("stopped: nothing was installed")
                    if time.monotonic() - said > 2:
                        said, since = time.monotonic(), self.since
                        step(f"Downloading Ghidra from github.com: {got // 2**20} of {SIZE // 2**20} MB")
                        self.since = since   # the time shown is the whole download's
        except OSError as e:
            raise browserkit.KitError(f"couldn't download Ghidra from github.com: {e}") from None
        if got != SIZE or h.hexdigest() != SHA:
            raise browserkit.KitError("the Ghidra download doesn't match its expected checksum, so it was thrown away and nothing was "
                                      "installed. Try again; if it keeps happening, something is changing downloads on the way to this PC")

    def _make(self, step, stop) -> None:
        step("Checking Docker")
        arch = (self._run("ask Docker", "version", "--format", "{{.Server.Arch}}", timeout=30).stdout or b"").decode().strip()
        if not is_vm((self._run("ask Docker", "info", "--format", VM_ASK, timeout=30).stdout or b"").decode("utf-8", "replace")):
            raise browserkit.KitError(NO_VM)
        if arch != "amd64":
            raise browserkit.KitError(f"Ghidra's release has no decompiler for this processor ({arch})")
        self.data_dir.mkdir(parents=True, exist_ok=True)   # Setup on a new PC gets here before the app ever ran
        if shutil.disk_usage(self.data_dir).free < 5 * 2**30:
            raise browserkit.KitError("this needs about 5 GB of free disk space while it is put together")
        tmp = self.data_dir / f"ghidra-setup-{uuid.uuid4().hex[:8]}"
        new = f"yss-ghidra:new-{uuid.uuid4().hex[:8]}"
        tmp.mkdir(parents=True)
        try:
            step(f"Downloading Ghidra from github.com ({browserkit._mb(SIZE)}) and checking it")
            self._download(tmp / ZIP, step, stop)
            (tmp / "Dockerfile").write_text(DOCKERFILE, encoding="utf-8", newline="\n")
            step(f"Downloading Java from Docker Hub (about {JAVA_MB} MB)")
            self._run("download Java", "pull", JAVA, timeout=1800)
            step("Putting it together (no network, a few minutes)")
            self._run("put Ghidra together", "build", "--network", "none", "-t", new, str(tmp), timeout=1800)
            step("Trying it once on a small program")
            # /bin/true of the image itself, all the way to C code: only that shows that every part works
            cmd = (f"mkdir /tmp/s /tmp/o && cat > /tmp/s/YssLook.java && echo entry > /tmp/o/request.txt && {HEADLESS} /tmp p -import /bin/true "
                   "-scriptPath /tmp/s -postScript YssLook.java /tmp/o all > /tmp/log 2>&1; "
                   "test -s /tmp/o/info.json && grep -q '\"code\":\"' /tmp/o/code.jsonl && echo YSS-OK ghidra || tail -n 25 /tmp/log")
            r = self._run("start Ghidra", "run", "--rm", "-i", *LOCKED, new, "bash", "-c", cmd, timeout=600, stdin=SCRIPT.read_bytes())
            out = (r.stdout or b"").decode("utf-8", "replace")
            if "YSS-OK ghidra" not in out:
                raise browserkit.KitError(f"Ghidra was put together but doesn't work, so it isn't used: {why(out)}")
            self._run("finish Ghidra", "tag", new, IMAGE, timeout=30)
        finally:
            self.docker("image", "rm", new, timeout=120)      # only this name; the finished image keeps its own
            shutil.rmtree(tmp, ignore_errors=True)            # the folder made above, nothing else


VM_ASK = "{{.OperatingSystem}} | {{.KernelVersion}}"


def is_vm(said: str) -> bool:
    """Does Docker's Linux run in a virtual machine of its own? Docker Desktop always does (WSL 2, Hyper-V, or its own)."""
    return bool(re.search(r"docker desktop|microsoft|linuxkit", said, re.I))


def why(log: str) -> str:
    """What Ghidra said went wrong, from its log, in one line."""
    lines = [x.strip() for x in log.splitlines() if x.strip()]
    if any("No load spec found" in x for x in lines):
        return "Ghidra doesn't know this kind of file. It reads programs and libraries (exe, dll, sys, so, elf, dylib, Java .class)"
    if any("OutOfMemoryError" in x for x in lines):
        return "it ran out of memory: this program is too big for it"
    bad = [x for x in lines if re.search(r"\b(ERROR|Exception|error:)", x)]
    return re.sub(r"^(ERROR|WARN|INFO)\s+", "", (bad or lines or ["it gave no reason"])[0 if bad else -1])[:300]


def dotnet(path: Path) -> bool:
    """Is this Windows program made with .NET? Then its real code isn't machine code, and Ghidra shows little of it."""
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
        pe = struct.unpack_from("<I", head, 0x3C)[0]
        if head[:2] != b"MZ" or head[pe:pe + 4] != b"PE\0\0":
            return False
        opt = pe + 24
        dirs = opt + (112 if struct.unpack_from("<H", head, opt)[0] == 0x20B else 96)
        return struct.unpack_from("<I", head, dirs + 14 * 8)[0] != 0
    except (OSError, struct.error):
        return False


def fingerprint(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(1 << 20):
            h.update(b)
    return h.hexdigest()


def argv(name: str, volume: str, *args: str) -> list[str]:
    return ["run", "--rm", "-i", "--name", name, *LOCKED, "--cpus", str(sandbox.SETTINGS["cpus"]), "-v", f"{volume}:{WORK}",
            IMAGE, "bash", "-c", INSIDE, "look", f"{WORK}/project", "look", *args, "-scriptPath", f"{WORK}/script",
            "-max-cpu", str(sandbox.SETTINGS["cpus"])]


def pack(to, wants: list[str], program: Path | None) -> None:
    """What goes into the VM: our script, what is asked, and (the first time) a copy of the program."""
    with tarfile.open(fileobj=to, mode="w|") as t:
        def add(name: str, f=None, size: int = 0) -> None:
            i = tarfile.TarInfo(name)
            i.mode, i.uid, i.gid, i.size = 0o644, 1000, 1000, size
            if f is None:
                i.type, i.mode = tarfile.DIRTYPE, 0o755
            t.addfile(i, f)
        for d in ("project", "script", "out"):
            add(d)
        for name, data in ((f"script/{SCRIPT.name}", SCRIPT.read_bytes()), ("out/request.txt", "".join(f"{w}\n" for w in wants).encode())):
            add(name, io.BytesIO(data), len(data))
        if program:
            with open(program, "rb") as f:
                add("program.bin", f, os.fstat(f.fileno()).st_size)


def take(sent: Path, out: Path) -> str:
    """The results from what the VM sent back; Ghidra's log is returned. It is not trusted: only plain files with the names
    we know, each up to its size, and info.json last (it says that the others are complete)."""
    log, info = "", None
    try:
        with tarfile.open(sent, mode="r:") as t:
            for i in t:
                name = i.name.removeprefix("out/")
                if i.name != f"out/{name}" or name not in RESULTS or not i.isreg():
                    continue
                if i.size > RESULTS[name] * 2**20:
                    raise LookError("this program gives more results than fit here")
                data = t.extractfile(i).read()
                if name == "log.txt":
                    log = data.decode("utf-8", "replace")
                elif name == "info.json":
                    info = data
                else:
                    (out / name).write_bytes(data)
    except (tarfile.TarError, EOFError):   # it ended early: what Ghidra said is the reason, when there is any
        return log
    if info is not None:
        (out / "info.json").write_bytes(info)
    return log


def _start(name: str, volume: str, args: list[str], wants: list[str], program: Path | None, sent: Path, timeout: int, run_id: str) -> str:
    """One run of Ghidra in the VM; what it sends back goes into the file `sent`, what Docker itself said is returned.
    The real one: tests replace it."""
    sandbox._register(run_id, {"kind": "docker", "name": name})
    kw = {"creationflags": 0x08000000} if os.name == "nt" else {}
    late, broken, most = False, [], sum(RESULTS.values()) * 2**20 + 2**20
    p = subprocess.Popen(sandbox.DOCKER + argv(name, volume, *args), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)

    def feed() -> None:
        try:
            pack(p.stdin, wants, program)
        except (OSError, ValueError, tarfile.TarError) as e:   # the container ended first, or the file can't be read
            broken.append(e)
        finally:
            try:
                p.stdin.close()
            except OSError:
                pass

    def read() -> None:
        got = 0
        with open(sent, "wb") as f:
            while b := p.stdout.read(1 << 16):
                got += len(b)
                if got > most:
                    sandbox._exec(sandbox.DOCKER + ["kill", name], timeout=20)
                    break
                f.write(b)
    said: list[bytes] = []
    threads = [threading.Thread(target=t, daemon=True) for t in (feed, read, lambda: said.append(p.stderr.read(1 << 16)))]
    for t in threads:
        t.start()
    try:
        end = time.monotonic() + timeout
        while True:
            try:
                p.wait(1)
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() > end:
                    raise
                if run_id in sandbox._stop:     # Stop may come before the container is there to be stopped
                    sandbox._exec(sandbox.DOCKER + ["kill", name], timeout=20)
    except subprocess.TimeoutExpired:
        late = True
        sandbox._exec(sandbox.DOCKER + ["kill", name], timeout=20)
        try:
            p.wait(30)
        except subprocess.TimeoutExpired:
            p.kill()
    finally:
        stopped = sandbox._unregister(run_id)
        for t in threads:
            t.join(30)
    if stopped:
        raise LookError("stopped by the person")
    if late:
        raise LookError(f"Ghidra wasn't done after {timeout // 60} minutes, so it was stopped")
    text = b"".join(said).decode("utf-8", "replace")
    return text or (f"ERROR the program couldn't be sent in: {broken[0]}" if broken and p.returncode else "")


def rows(path: Path) -> list[dict]:
    try:
        with open(path, encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]
    except FileNotFoundError:
        return []


def _room(base: Path) -> None:
    """The results of the programs looked at longest ago go. Only folders this file made: named by a checksum, no links."""
    own = sorted((d for d in base.iterdir() if _FOLDER.fullmatch(d.name) and d.is_dir() and not d.is_symlink()),
                 key=lambda d: d.stat().st_mtime, reverse=True)
    for d in own[KEEP:]:
        _forget(d)


def _forget(box: Path) -> None:
    """One program's results here, and Ghidra's files on it in the VM."""
    sandbox._exec(sandbox.DOCKER + ["volume", "rm", VOLUME + box.name], timeout=60)
    shutil.rmtree(box, ignore_errors=True)


def _look(path: Path, base: Path, wants: list[str], run_id: str) -> tuple[Path, dict]:
    """(the folder with what is known about this program, its info). Ghidra runs only for what isn't known yet."""
    if not path.is_file():
        raise LookError(f"no such file: {path}" if not path.exists() else "that is a folder: give the path of one program")
    if path.stat().st_size > MAX_MB * 2**20:
        raise LookError(f"this file is over {MAX_MB} MB, too big to look into here")
    if not _one.acquire(blocking=False):
        raise LookError("another program is being looked into right now: try again when that is done")
    try:
        key = fingerprint(path)
        box = base / key[:40]
        out = box / "out"
        known = {x["want"]: x for x in rows(out / "known.jsonl")}
        new = [w for w in wants if w not in known]
        first = not (out / "info.json").is_file()
        if not first and not new:
            os.utime(box)
            return out, json.loads((out / "info.json").read_text(encoding="utf-8"))
        if not sandbox.ensure_docker(run_id=run_id):
            raise LookError("Docker isn't running (Settings → Tools → Set up Docker, or open Docker Desktop)")
        r = sandbox._exec(sandbox.DOCKER + ["image", "inspect", IMAGE], timeout=30)
        if r is None or r.returncode:
            raise LookError(NOT_INSTALLED)
        vm = sandbox._exec(sandbox.DOCKER + ["info", "--format", VM_ASK], timeout=30)
        if vm is None or not is_vm((vm.stdout or b"").decode("utf-8", "replace")):
            raise LookError(NO_VM)
        volume = VOLUME + box.name
        if not first:                   # Docker was emptied since: Ghidra's files are gone, so look again
            r = sandbox._exec(sandbox.DOCKER + ["volume", "inspect", volume], timeout=30)
            first = r is None or r.returncode != 0
        if first:                       # also a look that didn't finish: from the start
            _forget(box)
            new = wants
        out.mkdir(parents=True, exist_ok=True)
        (out / "code.jsonl").unlink(missing_ok=True)
        name, sent = f"yss-ghidra-{uuid.uuid4().hex[:10]}", box / "sent.tar"
        try:
            if first:
                said = _start(name, volume, ["-import", f"{WORK}/program.bin", "-postScript", SCRIPT.name, f"{WORK}/out", "all",
                                             "-analysisTimeoutPerFile", str(ANALYSE_SECS)], new, path, sent, ANALYSE_SECS + LOOK_SECS, run_id)
            else:
                said = _start(name, volume, ["-process", "program.bin", "-noanalysis", "-readOnly", "-postScript", SCRIPT.name, f"{WORK}/out"],
                              new, None, sent, LOOK_SECS, run_id)
            log = (take(sent, out) if sent.is_file() else "") or said
        finally:
            sent.unlink(missing_ok=True)
        if not (out / "info.json").is_file():
            raise LookError(why(log))
        got = rows(out / "code.jsonl")
        if new and not got:
            raise LookError(why(log))
        with open(out / "known.jsonl", "a", encoding="utf-8", newline="\n") as f:
            f.writelines(json.dumps(x) + "\n" for x in got)
        _room(base)
        return out, json.loads((out / "info.json").read_text(encoding="utf-8"))
    finally:
        _one.release()


# ---------------------------------------------------------------------------- what the model reads

def _used(names: list[str]) -> str:
    return f"  <- {', '.join(names)}" if names else ""


def _page(what: str, lines: list[str], start: int, of: int, text: str) -> str:
    if not lines:
        return f"No {what} with “{text}” ({of:,} in all)." if text else f"No {what} found."
    start = min(max(0, start), max(0, len(lines) - 1))
    some = lines[start:start + PAGE]
    head = f"{len(lines):,} {what}" + (f" with “{text}” (of {of:,})" if text else "")
    end = start + len(some)
    return f"{head}, {start + 1}-{end}:\n" + "\n".join(some) + (f"\n[more: call again with start={end}, or narrow it with text]" if end < len(lines) else "")


def info_text(name: str, size: int, info: dict, out: Path, net: bool) -> str:
    fs = rows(out / "functions.jsonl")
    own = [f for f in fs if not f["thunk"]]
    named = [f for f in own if not re.match(r"(FUN|thunk_FUN|Unwind|Catch)_?", f["name"].rsplit("::", 1)[-1])]
    big = sorted(own, key=lambda f: -f["size"])[:12]
    blocks = info.get("blocks") or []
    notes = []
    if net:
        notes.append("This is a .NET program: its real code is .NET bytecode, which Ghidra doesn't turn back into C#. Expect little here; "
                     "the texts and names can still help.")
    if any(re.match(r"\.?(UPX|aspack|themida|vmp|petite|MPRESS)", b["name"], re.I) for b in blocks):
        notes.append("It looks packed (squeezed or scrambled, unpacked only when it runs), so most of its real code can't be seen here.")
    if info.get("timed_out"):
        notes.append("Ghidra ran out of time on the first look, so some functions may be missing or less clear.")
    libs = [x for x in info.get("libraries") or [] if x != "<EXTERNAL>"]
    exports = info.get("exports") or []
    return "\n".join([
        f"{name}: {info.get('format') or 'unknown format'}, {info.get('language')}, compiler: {info.get('compiler') or 'unknown'}, {size:,} bytes",
        *(f"Note: {n}" for n in notes),
        f"{info['functions']:,} functions ({len(named):,} with a real name), {info['strings']:,} texts, {info['imports']:,} imports",
        f"Libraries: {', '.join(libs) or 'none'}",
        *([f"Exports and entry points: {', '.join(exports[:40])}{f' and {len(exports) - 40} more' if len(exports) > 40 else ''}"] if exports else []),
        "Parts in memory: " + ", ".join(f"{b['name']} {b['at']} {b['size']:,} {b['mode']}" for b in blocks[:24]),
        "Largest functions: " + ", ".join(f"{f['name']} ({f['size']:,} bytes)" for f in big),
        'Next: call it again with action="strings" or action="imports" (text="..." narrows it) to find where something happens, then '
        'action="function", names=["..."] to read the code. '
        "The program was only read, never started."])


def code_text(got: list[dict], start: int) -> str:
    parts = []
    for x in got:
        if x.get("missing"):
            parts.append(f"No function {x['want']}: look it up with action functions and text=, or give an address inside it.")
            continue
        head = f"=== {x['name']} at {x['at']}, {x['size']:,} bytes\ncalled by: {', '.join(x['called_by']) or 'nothing found'}\n" \
               f"calls: {', '.join(x['calls']) or 'nothing'}\n"
        parts.append(head + (x["code"].strip() if x.get("code") else f"It couldn't be turned into C: {(x.get('error') or 'no reason given').strip()}"))
    text = "\n\n".join(parts)
    lines = text.split("\n")
    start = min(max(0, start), max(0, len(lines) - 1))
    some, n = [], 0
    for line in lines[start:]:
        n += len(line) + 1
        if some and n > CODE_CHARS:
            break
        some.append(line[:CODE_CHARS])
    end = start + len(some)
    return "\n".join(some) + (f"\n[more: call again with the same names and start={end}; {len(lines) - end:,} lines left]" if end < len(lines) else "")


def run(args: dict, path: Path, data_dir: Path, run_id: str = "") -> str:
    """The decompile tool. `path` was already checked against the shared folders."""
    names = args.get("names") or []
    names = [names] if isinstance(names, str) else names
    names = list(dict.fromkeys(n.strip() for n in names if isinstance(n, str) and n.strip()))
    said = next((a for a in ACTIONS if args.get(a) is True), "")   # the real model wrote strings=true instead of action="strings"
    act = str(args.get("action") or said or ("function" if names else "info")).lower()
    if act not in ACTIONS:
        raise LookError(f"action must be one of {', '.join(ACTIONS)}")
    if act == "function":
        if not names:
            raise LookError("names is needed: the functions to read, by name or address")
        if len(names) > NAMES or any(len(n) > 500 or not n.isprintable() for n in names):
            raise LookError(f"at most {NAMES} function names at a time, each on one line")
    try:
        start = int(args.get("start") or 0)
    except (TypeError, ValueError):
        start = 0
    text = str(args.get("text") or "").strip()
    base = Path(data_dir) / "decompile"
    base.mkdir(parents=True, exist_ok=True)
    out, info = _look(path, base.resolve(), names if act == "function" else [], run_id)
    if act == "info":
        return info_text(path.name, path.stat().st_size, info, out, dotnet(path))
    if act == "function":
        known = rows(out / "known.jsonl")
        return code_text([x for n in names for x in known if x["want"] == n], start)
    low = text.lower()
    has = lambda *xs: not low or any(low in str(x).lower() for x in xs)  # noqa: E731
    if act == "functions":
        every = rows(out / "functions.jsonl")
        got = [f"{f['at']}  {f['name']}  {f['size']:,} bytes, used {f['uses']}x{', only jumps on' if f['thunk'] else ''}"
               for f in every if has(f["name"], f["at"])]
        return _page("functions", got, start, len(every), text)
    if act == "strings":
        every = rows(out / "strings.jsonl")
        got = [f"{x['at']}  {json.dumps(x['text'], ensure_ascii=False)}{_used(x['used_by'])}" for x in every if has(x["text"])]
        return _page("texts", got, start, len(every), text)
    every = rows(out / "imports.jsonl")
    got = [f"{x['library']}  {x['name']}{_used(x['used_by'])}" for x in every if has(x["library"], x["name"])]
    return _page("imports", got, start, len(every), text)
