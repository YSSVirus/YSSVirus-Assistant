"""Run code where it can't touch this PC. Standard library only.

  - Linux scripts (bash, sh, python) in a locked-down Docker container: no network unless asked, no
    capabilities, read-only system, a memory/CPU/process cap, an unprivileged user, and only a fresh
    work folder mounted.
  - Windows scripts (PowerShell, cmd) in Windows Sandbox: a throwaway virtual machine that is wiped when
    it closes; no network unless asked, no clipboard, printers, camera, microphone or GPU, and only the
    fresh work folder mapped.

Nothing from the PC is visible inside except copies of the files handed in. Results come back as text;
files the script made are copied out only when a folder is named for them (and only into a new folder).
The code itself travels as a file in the work folder, never on a command line.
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
from xml.sax.saxutils import escape

import atomic

IS_WIN = os.name == "nt"
SETTINGS = {"image": "python:3.12-slim", "memory": "2g", "cpus": 2, "max_copy_mb": 200}


def docker_paths() -> list[Path]:
    """Where Docker's command may live: PATH, then Docker Desktop's per-user and all-users folders, then the
    folder Windows lists for it (Apps & features), so an existing install is used wherever it is."""
    out = []
    w = shutil.which("docker")
    if w:
        out.append(Path(w))
    if IS_WIN:
        la, pf = os.environ.get("LOCALAPPDATA", ""), os.environ.get("ProgramFiles", r"C:\Program Files")
        out += [Path(la) / "Programs" / "DockerDesktop" / "resources" / "bin" / "docker.exe",
                Path(pf) / "Docker" / "Docker" / "resources" / "bin" / "docker.exe"]
        try:
            import winreg
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Docker Desktop") as k:
                        loc = winreg.QueryValueEx(k, "InstallLocation")[0]
                        if loc:
                            out.append(Path(loc) / "resources" / "bin" / "docker.exe")
                except OSError:
                    pass
        except ImportError:
            pass
    return out


def find_docker() -> list[str]:
    for p in docker_paths():
        if p.is_file():
            return [str(p)]
    return ["docker"]


def docker_desktop_exe() -> Path | None:
    """Docker Desktop's own program (to start it), next to the docker command it came with."""
    for p in docker_paths():
        exe = p.parent.parent.parent / "Docker Desktop.exe"
        if exe.is_file():
            return exe
    return None


DOCKER = find_docker()  # tests point this at a stand-in
WSB_EXE = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsSandbox.exe"
WSB_PROCS = ("WindowsSandbox.exe", "WindowsSandboxClient.exe", "WindowsSandboxRemoteSession.exe", "WindowsSandboxServer.exe")
BOOT_SECONDS = 180  # Windows Sandbox takes a while to start
LANGS = {"linux": {"bash": ("_script.sh", ["bash"]), "sh": ("_script.sh", ["sh"]), "python": ("_script.py", ["python3"])},
         "windows": {"powershell": ("_script.ps1", None), "cmd": ("_script.cmd", None)}}
OURS = {"_script.sh", "_script.py", "_script.ps1", "_script.cmd", "_run.ps1", "_output.txt", "_exit.txt", "_last_output.txt"}
TEMP_STATE = ".yss-sandbox"


class SandboxError(Exception):
    pass


_cache: dict = {"t": 0.0, "v": None}
_lock = threading.Lock()
_starting = threading.Lock()  # one Docker Desktop start at a time
START_SECONDS = 240           # how long to wait for Docker Desktop's engine after starting it
POLL_SECONDS = 3
_running: dict[str, dict] = {}  # run id -> {"kind": "docker"|"wsb", "name": container name}
_stop: set[str] = set()
_wsb_busy = threading.Lock()


def _exec(argv: list[str], timeout: int = 30):
    kw = {"creationflags": 0x08000000} if IS_WIN else {}
    try:
        return subprocess.run(argv, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, **kw)
    except (FileNotFoundError, PermissionError):
        return None
    except subprocess.TimeoutExpired:
        return None


def status(fresh: bool = False) -> dict:
    """Which sandboxes this PC has, and how to get a missing one. Cached for a minute."""
    now = time.monotonic()
    if not fresh and _cache["v"] and now - _cache["t"] < 60:
        return _cache["v"]
    if DOCKER == ["docker"]:  # Docker may have been installed since the app started
        DOCKER[:] = find_docker()
    linux = {"ok": False, "engine": "Docker", "startable": False}
    r = _exec(DOCKER + ["info", "--format", "{{.OSType}}"], timeout=20)
    if r is None:
        linux["how"] = ("Docker isn't installed: Settings → Tools → Set up Docker, or run ai docker setup (it installs it for you)."
                        if IS_WIN else "Install Docker (docs.docker.com/engine/install) and let your user run it.")
    elif r.returncode and docker_desktop_exe():
        # installed but stopped: it's started automatically the first time a sandbox (or the browser) needs it
        linux["startable"] = True
        linux["how"] = "Docker Desktop isn't running yet; it starts automatically when a sandbox is needed (about a minute)."
    elif r.returncode:
        linux["how"] = "Docker is installed but not running: Settings → Tools → Set up Docker, or ai docker start."
    elif b"linux" not in (r.stdout or b"").lower():
        linux["how"] = "Docker is set to Windows containers: right-click its tray icon → Switch to Linux containers."
    else:
        linux["ok"] = True
    win = {"ok": IS_WIN and WSB_EXE.exists(), "engine": "Windows Sandbox"}
    if not win["ok"]:
        win["how"] = ("Turn on Windows Sandbox (Windows 10/11 Pro): in PowerShell as administrator run "
                      "Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All, "
                      "then restart the PC." if IS_WIN else "Windows scripts need a Windows PC with Windows Sandbox.")
    _cache.update(t=now, v={"linux": linux, "windows": win})
    return _cache["v"]


def _wsl_systems() -> list[str]:
    """The Linux systems this Windows user has in WSL."""
    import winreg
    out = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Lxss") as k:
            for i in range(winreg.QueryInfoKey(k)[0]):
                with winreg.OpenKey(k, winreg.EnumKey(k, i)) as d:
                    out.append(str(winreg.QueryValueEx(d, "DistributionName")[0]))
    except OSError:
        pass
    return out


def quiet_docker(home: Path, appdata: Path, systems: list[str]) -> list[str]:
    """Docker Desktop opens its dashboard at every start, and WSL an unseen window for Linux programs: both take the
    keyboard from whatever the person is doing. Turned off, but only where they never chose for themselves, and WSL's
    only when nothing but Docker uses it. The file is backed up first. Returns what was changed."""
    did, stamp = [], time.strftime("%Y%m%d-%H%M%S")

    def save(f: Path, text: str, what: str) -> None:
        if f.exists():
            shutil.copy2(f, f.with_name(f"{f.name}.before-yss-{stamp}"))
        new = f.with_name(f.name + ".yss-new")
        new.write_text(text, encoding="utf-8")
        atomic.replace(new, f)
        did.append(what)
    try:
        f = appdata / "Docker" / "settings-store.json"
        d = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}   # none yet: its first start has terms to show
        if d.get("LicenseTermsVersion") and "OpenUIOnStartupDisabled" not in d:
            save(f, json.dumps({**d, "OpenUIOnStartupDisabled": True}, indent=2), "dashboard")
    except (OSError, ValueError, AttributeError):
        pass
    try:
        f = home / ".wslconfig"
        text = f.read_text(encoding="utf-8") if f.exists() else ""
        if systems and all(s.startswith("docker-desktop") for s in systems) and not re.search(r"(?mi)^\s*guiApplications\s*=", text):
            line = "guiApplications=false\n"
            new, n = re.subn(r"(?mi)^(\s*\[wsl2\][^\n]*)(?:\n|\Z)", lambda m: m[1] + "\n" + line, text, count=1)
            save(f, new if n else (text.rstrip("\n") + "\n\n" if text.strip() else "") + "[wsl2]\n" + line, "wsl window")
    except (OSError, ValueError):
        pass
    return did


def _launch(exe: Path) -> None:
    """Start Docker Desktop on its own (it keeps running after the assistant stops). Tests replace this."""
    quiet_docker(Path.home(), Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming"), _wsl_systems())
    subprocess.Popen([str(exe)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=0x00000008 | 0x00000200)  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


LENDER = None        # the gateway's (parking.py): LENDER(GB wanted, does Docker run) gets memory from the loaded model when less is free
NEED_GB, NEED_START_GB = 2.5, 4.0   # free memory wanted for a tool in Docker, and when Docker itself has to start


def make_room(need: float, up: bool = True) -> None:
    """Before something heavy starts. It only helps: a failure here never stops a tool."""
    try:
        if LENDER:
            LENDER(need, up)
    except Exception:  # noqa: BLE001
        pass


def ensure_docker(wait: float | None = None, run_id: str = "") -> bool:
    """Make sure Docker's engine answers: start Docker Desktop (detached) if it's installed but stopped, then
    wait for it. Returns whether it's running. Never installs anything; of Docker's settings only
    its own window at start is turned off (quiet_docker)."""
    up = status(fresh=True)["linux"]["ok"]
    make_room(NEED_GB if up else NEED_START_GB, up)
    if up:
        return True
    exe = docker_desktop_exe()
    if not exe or not IS_WIN:
        return False
    with _starting:
        if status(fresh=True)["linux"]["ok"]:  # someone else started it while this one waited
            return True
        try:
            _launch(exe)
        except OSError:
            return False
        end = time.monotonic() + (START_SECONDS if wait is None else wait)
        while time.monotonic() < end:
            if run_id and run_id in _stop:
                return False
            time.sleep(POLL_SECONDS)
            if status(fresh=True)["linux"]["ok"]:
                return True
    return False


def summary() -> str:
    s = status()
    ok = [f"{k} ({v['engine']})" for k, v in s.items() if v["ok"]]
    ok += [f"{k} ({v['engine']}, which starts on its own the first time: allow about a minute)"
           for k, v in s.items() if not v["ok"] and v.get("startable")]
    return ("Available on this PC: " + ", ".join(ok) + "." if ok
            else "No sandbox is set up on this PC yet; if asked, the tool says how to turn one on.")


def cancel(run_id: str) -> bool:
    with _lock:
        r = _running.get(run_id)
    if not r:
        return False
    _stop.add(run_id)
    if r["kind"] == "docker":
        _exec(DOCKER + ["kill", r["name"]], timeout=20)
    return True


def new_workdir(base: Path) -> Path:
    d = base / f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    (d / "work").mkdir(parents=True)
    return d


# ---------------------------------------------------------------- a work folder that stays for the rest of an answer
#
# Only the folder stays: every run is a new container with the same lockdown. Runs with internet never get one, so
# files from the PC and the internet don't meet unless the person allowed exactly that run.

KEEP_IDLE = 30 * 60   # seconds without a run after which a kept folder is removed
KEEP_MAX = 12         # kept folders at most (the longest unused goes first)
_kept: dict[str, dict] = {}   # "person|chat" -> {answer, root, used, busy}


def kept_workdir(base: Path, who: str, answer: str) -> Path | None:
    """The folder this answer's sandbox runs share, made when there is none. Another answer of the same chat gets a new
    one. None while another run uses it (two at once must not mix). Give it back with release_workdir."""
    sweep_workdirs()
    sweep_leftovers(base)
    with _lock:
        k = _kept.get(who)
        if k and k["busy"]:
            return None
        old = None
        if k and (k["answer"] != answer or not (k["root"] / "work").is_dir()):
            old = _kept.pop(who)["root"]
            k = None
        if not k:
            k = _kept[who] = {"answer": answer, "root": new_workdir(base), "used": time.monotonic(), "busy": False}
        k.update(busy=True, used=time.monotonic())
    if old:
        shutil.rmtree(old, ignore_errors=True)
    return k["root"]


def release_workdir(root: Path) -> None:
    gone = False
    with _lock:
        k = next((k for k in _kept.values() if k["root"] == root), None)
        if k:
            k.update(busy=False, used=time.monotonic())
        else:
            gone = True  # the answer ended while its last run was still going
    if gone:
        shutil.rmtree(root, ignore_errors=True)
        return
    t = threading.Timer(KEEP_IDLE + 1, sweep_workdirs)  # an answer that never says it ended (a closed browser)
    t.daemon = True
    t.start()


def drop_workdir(who: str, answer: str = "") -> bool:
    """The answer is over: its folder goes."""
    with _lock:
        k = _kept.get(who)
        if not k or (answer and k["answer"] != answer):
            return False
        del _kept[who]
    if not k["busy"]:
        shutil.rmtree(k["root"], ignore_errors=True)
    return True


def sweep_workdirs(every: bool = False) -> None:
    now, old = time.monotonic(), []
    with _lock:
        idle = sorted((w for w, k in _kept.items() if not k["busy"]), key=lambda w: _kept[w]["used"])
        for i, w in enumerate(idle):
            if every or now - _kept[w]["used"] > KEEP_IDLE or len(idle) - i > KEEP_MAX:
                old.append(_kept.pop(w)["root"])
    for root in old:
        shutil.rmtree(root, ignore_errors=True)


_LEFT = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")


def sweep_leftovers(base: Path) -> None:
    """Folders a crash or a power cut left behind (a day old, named like ours, not in use): at the first kept run."""
    try:
        with _lock:
            used = {k["root"] for k in _kept.values()}
        for p in base.iterdir():
            if _LEFT.fullmatch(p.name) and p not in used and not p.is_symlink() and time.time() - p.stat().st_mtime > 86400:
                shutil.rmtree(p, ignore_errors=True)
    except OSError:
        pass


def drop_links(work: Path) -> None:
    """A script may leave a link that points out of the work folder. Nothing on this PC may follow it later (the next
    copy in, a script saved under that name, files saved out), so such links go."""
    home = os.path.realpath(work)
    for d, dirs, names in os.walk(work):
        for n in dirs + names:
            p = os.path.join(d, n)
            if os.path.islink(p):
                to = os.path.realpath(p)
                if to != home and not to.startswith(home + os.sep):
                    try:
                        os.unlink(p)
                    except OSError:
                        pass


def copy_in(sources: list[Path], work: Path, again: bool = False) -> list[str]:
    """Copies of the given files/folders into the work folder (the originals are never touched). `again`: the folder
    was used before, so a file of the same name is replaced by the new copy."""
    limit, total, names = SETTINGS["max_copy_mb"] * 2**20, 0, []
    for src in sources:
        dst = work / src.name
        n = 1
        if again and dst.name not in OURS and dst.name not in names and dst.exists():
            shutil.rmtree(dst) if dst.is_dir() and not dst.is_symlink() else dst.unlink()
        while dst.exists() or dst.name in OURS:
            n += 1
            dst = work / f"{src.stem}-{n}{src.suffix}"
        if src.is_dir():
            for p in src.rglob("*"):
                if p.is_file() and not p.is_symlink():
                    total += p.stat().st_size
            if total > limit:
                raise SandboxError(f"the files to copy in are over {SETTINGS['max_copy_mb']} MB")
            shutil.copytree(src, dst, symlinks=False, ignore_dangling_symlinks=True,
                            ignore=lambda d, items: [i for i in items if os.path.islink(os.path.join(d, i))])
        elif src.is_file():
            total += src.stat().st_size
            if total > limit:
                raise SandboxError(f"the files to copy in are over {SETTINGS['max_copy_mb']} MB")
            shutil.copy2(src, dst)
        else:
            raise SandboxError(f"no such file or folder: {src}")
        names.append(dst.name)
    return names


def _snapshot(work: Path) -> dict[str, tuple[int, float]]:
    out = {}
    for p in work.rglob("*"):
        if p.is_file():
            st = p.stat()
            out[p.relative_to(work).as_posix()] = (st.st_size, st.st_mtime)
    return out


def _decode(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", "replace")
    return raw.decode("utf-8-sig", "replace")


def docker_argv(name: str, work: Path, interp: list[str], script: str, network: bool, image: str = "") -> list[str]:
    mem = str(SETTINGS["memory"])
    return DOCKER + [
        "run", "--rm", "--name", name, "--init",
        "--network", "bridge" if network else "none",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--read-only", "--tmpfs", "/tmp:rw,size=256m",
        "--pids-limit", "256", "--memory", mem, "--memory-swap", mem, "--cpus", str(SETTINGS["cpus"]),
        "--user", "1000:1000", "-e", "HOME=/tmp", "-e", "PYTHONUNBUFFERED=1",
        "-v", f"{work}:/work", "-w", "/work",
        image or SETTINGS["image"], *interp, f"/work/{script}"]


def wsb_config(work: Path, network: bool) -> str:
    """Windows Sandbox settings: everything off except the work folder (and the network, if asked)."""
    return f"""<Configuration>
  <VGpu>Disable</VGpu>
  <Networking>{'Enable' if network else 'Disable'}</Networking>
  <AudioInput>Disable</AudioInput>
  <VideoInput>Disable</VideoInput>
  <PrinterRedirection>Disable</PrinterRedirection>
  <ClipboardRedirection>Disable</ClipboardRedirection>
  <ProtectedClient>Enable</ProtectedClient>
  <MemoryInMB>4096</MemoryInMB>
  <MappedFolders>
    <MappedFolder>
      <HostFolder>{escape(str(work))}</HostFolder>
      <SandboxFolder>C:\\work</SandboxFolder>
      <ReadOnly>false</ReadOnly>
    </MappedFolder>
  </MappedFolders>
  <LogonCommand>
    <Command>powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File C:\\work\\_run.ps1</Command>
  </LogonCommand>
</Configuration>
"""


RUN_PS1 = """$ErrorActionPreference = 'Continue'
Set-Location C:\\work
try {
  %s
  $code = $LASTEXITCODE
} catch { $_ | Out-File -Append -Encoding utf8 C:\\work\\_output.txt; $code = 1 }
Set-Content -Path C:\\work\\_exit.txt -Value "$code" -Encoding ascii
shutdown.exe /s /t 0
"""


def run(os_name: str, language: str, code: str, workroot: Path, timeout: int, run_id: str = "",
        network: bool = False, script: str = "", image: str = "", missing: str = "") -> dict:
    """Run `code` in a sandbox. `workroot` was made by new_workdir (files already copied into its work/).
    `image`: another Linux image made on this PC (the pictures-and-video kit), run with the same lockdown; never
    downloaded here: `missing` says how to install it when it isn't there.
    Returns {"output", "exit_code", "created": [relative paths], "work": Path}."""
    os_name = (os_name or "linux").lower()
    if os_name not in LANGS:
        raise SandboxError("os must be linux or windows")
    language = (language or ("bash" if os_name == "linux" else "powershell")).lower()
    if language not in LANGS[os_name]:
        raise SandboxError(f"{os_name} sandboxes run: {', '.join(LANGS[os_name])}")
    st = status(fresh=True)[os_name]
    make_room(NEED_GB if st["ok"] and os_name == "linux" else NEED_START_GB, bool(st["ok"]))
    if not st["ok"] and st.get("startable"):
        _register(run_id, {"kind": "starting"})  # so Stop works while Docker starts
        try:
            if ensure_docker(run_id=run_id):
                st = status(fresh=True)[os_name]
        finally:
            with _lock:
                _running.pop(run_id, None)
    if not st["ok"]:
        if run_id and run_id in _stop:
            _stop.discard(run_id)
            raise SandboxError("stopped by the person while Docker was starting")
        if st.get("startable"):
            raise SandboxError(f"Docker Desktop was started but didn't answer within {START_SECONDS} s. "
                               "Open Docker Desktop to see why (it may be updating or need you to accept something), then try again.")
        raise SandboxError(f"no {st['engine']} on this PC. {st['how']}")
    if not isinstance(code, str) or not code.strip():
        raise SandboxError("some code is needed")
    work = workroot / "work"
    interp = LANGS[os_name][language][1]
    script = script or LANGS[os_name][language][0]
    newline = "\r\n" if os_name == "windows" else "\n"
    (work / script).write_text(code.replace("\r\n", "\n").replace("\n", newline), encoding="utf-8-sig" if language == "powershell" else "utf-8", newline="")
    before = _snapshot(work)
    if os_name == "linux":
        out, code_ = _run_docker(work, interp, script, timeout, run_id, network, image, missing)
        drop_links(work)
    else:
        out, code_ = _run_wsb(workroot, work, script, language, timeout, run_id, network)
    after = _snapshot(work)
    created = sorted(k for k, v in after.items() if k not in OURS and k != script and before.get(k) != v)
    return {"output": out, "exit_code": code_, "created": created, "work": work}


def _register(run_id: str, info: dict) -> None:
    if run_id:
        with _lock:
            _running[run_id] = info


def _unregister(run_id: str) -> bool:
    with _lock:
        _running.pop(run_id, None)
    if run_id in _stop:
        _stop.discard(run_id)
        return True
    return False


def _run_docker(work: Path, interp, script: str, timeout: int, run_id: str, network: bool, image: str = "", missing: str = ""):
    pulled = ""
    have = _exec(DOCKER + ["image", "inspect", image or SETTINGS["image"]], timeout=30)
    if image and (have is None or have.returncode):
        raise SandboxError(missing or f"{image} isn't on this PC")
    if have is None or have.returncode:
        p = _exec(DOCKER + ["pull", SETTINGS["image"]], timeout=900)
        if p is None or p.returncode:
            raise SandboxError(f"couldn't download the sandbox image {SETTINGS['image']}: "
                               + _decode((p.stderr if p else b"") or b"")[-300:])
        pulled = f"(downloaded the sandbox image {SETTINGS['image']} first)\n"
    name = f"yss-sbx-{uuid.uuid4().hex[:10]}"
    _register(run_id, {"kind": "docker", "name": name})
    kw = {"creationflags": 0x08000000} if IS_WIN else {}
    p = subprocess.Popen(docker_argv(name, work, interp, script, network, image), stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kw)
    note = ""
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _exec(DOCKER + ["kill", name], timeout=20)
        out, _ = p.communicate()
        note = f"\n[stopped after {timeout} s]"
    finally:
        if _unregister(run_id):
            note = "\n[stopped by the person]"
    if p.returncode == 137 and not note:   # ended from outside, and not by us: the memory limit
        note = (f"\n[ended: it most likely needed more memory than the sandbox has ({SETTINGS['memory']}). Do it in smaller parts: read files "
                "line by line, work in blocks, keep less at a time, use one process]")
    return pulled + (_decode(out or b"").rstrip() or "(no output)") + note, p.returncode


def _wsb_running() -> bool:
    r = _exec(["tasklist", "/fo", "csv", "/nh"], timeout=20)
    names = _decode(r.stdout).lower() if r else ""
    return any(f'"{n.lower()}"' in names for n in WSB_PROCS)


def _run_wsb(root: Path, work: Path, script: str, language: str, timeout: int, run_id: str, network: bool):
    busy = SandboxError("Windows Sandbox is already open (only one can run at a time): close it and try again")
    if not _wsb_busy.acquire(blocking=False):
        raise busy
    if _wsb_running():
        _wsb_busy.release()
        raise busy
    try:
        inner = (f"& powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File C:\\work\\{script} *>&1 | "
                 "Out-File -Encoding utf8 C:\\work\\_output.txt" if language == "powershell" else
                 f"cmd.exe /c C:\\work\\{script} > C:\\work\\_output.txt 2>&1")
        (work / "_run.ps1").write_text(RUN_PS1 % inner, encoding="utf-8-sig")
        wsb = root / "sandbox.wsb"  # outside the mapped folder: the sandbox can't change its own settings
        wsb.write_text(wsb_config(work, network), encoding="utf-8")
        _register(run_id, {"kind": "wsb", "name": ""})
        subprocess.Popen([str(WSB_EXE), str(wsb)])
        end = time.monotonic() + timeout + BOOT_SECONDS
        note, code = "", None
        while time.monotonic() < end:
            if (work / "_exit.txt").exists():
                time.sleep(0.5)
                try:
                    code = int((work / "_exit.txt").read_text().strip() or 0)
                except ValueError:
                    code = 1
                break
            if run_id in _stop:
                note = "\n[stopped by the person]"
                break
            time.sleep(1)
        else:
            note = f"\n[stopped after {timeout} s (plus up to {BOOT_SECONDS} s to start Windows Sandbox)]"
        if code is None:  # still open: close it (it's wiped on close)
            for n in WSB_PROCS:
                _exec(["taskkill", "/IM", n, "/F"], timeout=20)
        _unregister(run_id)
        out = work / "_output.txt"
        text = _decode(out.read_bytes()).rstrip() if out.exists() else ""
        return (text or "(no output)") + note, code
    finally:
        _wsb_busy.release()
