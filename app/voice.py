"""Talking to the assistant: speech to text on this PC with whisper.cpp (Settings -> Voice).

The web app records the person's voice, turns it into a small WAV file (16 kHz, mono) and sends it to
/api/voice/transcribe. This module runs whisper.cpp's `whisper-cli` on it, on this PC's CPU, and gives back
the text. Nothing is sent anywhere else, and the audio is never kept: it is written to a temporary file in
data/voice/tmp only while whisper reads it, then deleted. Answers are read aloud by the person's own device
(the browser's or phone's voice), so that part never reaches the server at all.

Setup (admin, on this PC) downloads whisper.cpp's ready-made build from its GitHub release (checked against
the SHA-256 pinned in ENGINES) and one speech model from Hugging Face (checked against the SHA-256
in MODELS, read from Hugging Face's own file list). Redirects are followed only to https addresses. Settings live in data/voice/settings.json.

Standard library only, like the rest of the gateway.
"""
from __future__ import annotations

import json
import os
import re
import struct
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import atomic

WHISPER_REPO = "ggml-org/whisper.cpp"
MODEL_REPO = "ggerganov/whisper.cpp"
# The whisper.cpp build Setup installs, pinned (checked on GitHub 2026-12-15: release b5907, sizes and the
# SHA-256 GitHub publishes). Pinned in code so a changed release or a wrong API answer can never slip a
# different program in. GitHub marks these builds "prerelease"; that is how whisper.cpp publishes them.
# To move to a newer build: read the asset's size and digest from the GitHub API and change it here.
ENGINES = {
    "nt": {"tag": "b5907", "name": "whisper-bin-x64.zip", "size": 9168428,
           "sha256": "ecca07b277d943e9b9f4712856a144b857271a6b333104e511e1988e80db582b"},
    "posix": {"tag": "b5907", "name": "whisper-bin-ubuntu-x64.tar.gz", "size": 10413708,
              "sha256": "a6199027fe5b4239c84171d2bca4c0ff44ec86a515494d5a39b237b212d429bd"},
}
# The programs themselves, as unpacked from the pinned downloads above: the archives are deleted after unpacking, so
# these are checked again before each run (a changed or swapped program on disk is refused, not run). Only programs
# this app installed under engine/ are checked; one the owner chose in settings ("binary") is theirs.
PROGRAM_SHA256 = {  # the program and every library next to it (a planted or swapped DLL would run inside it)
    "whisper-cli.exe": {  # b5907 Windows (Release folder of the pinned zip)
        "whisper-cli.exe": "5d6dfed3346283b7deda6059540903c9fcffb438bdb9691dbbef8703215e74ab",
        "SDL2.dll": "de23db1694a3c7a4a735e7ecd3d214b2023cc2267922c6c35d30c7fc7370d677",
        "ggml-base.dll": "8d39c07aa87336605b9f635a620dca54717a05ee469a0a8360a98548c13f79f0",
        "ggml-cpu-alderlake.dll": "ad8f82b0844638d32ae3430164253c2959c6ced3df91dfe537bf4a4659a78192",
        "ggml-cpu-cannonlake.dll": "ee77279108cabd969f343d59e1b276cd4865e253fd9a95ff2964a3ffc8deb1e1",
        "ggml-cpu-cascadelake.dll": "5fc36128c3fd4bdd9695a15a6fb107f0ddae8dfdfff5ebeb2c164cb86fab6c44",
        "ggml-cpu-haswell.dll": "4f73242546d21ac9d969d7f0b65b59425b6735f200a282217e4bcdb1241b7412",
        "ggml-cpu-icelake.dll": "0c81fb0c1eb667d16704db6769746452204765948e0acccf5a4ac0c24d48de87",
        "ggml-cpu-sandybridge.dll": "7359322839c10611644a5f4905ae2bf94727f0d75199f7952c0156bbc07428a4",
        "ggml-cpu-skylakex.dll": "1677c24c9dfc47e78af1a23151c39d7275198bc6195c6d3c6b303ab845527d48",
        "ggml-cpu-sse42.dll": "12750ca1f363f89aac65897eec07e263f529fd4935d0ee12922663c7904b95e2",
        "ggml-cpu-x64.dll": "c693e520294a5c4c664676d32a5adbd4dd4afc737abd7f722299833d46807ad1",
        "ggml.dll": "854b3c776bf7b5dfe12dc64206a81fece241582d49adff87346b934e1f006361",
        "llama.dll": "17b4ba358feaf56560c89842ad8466af79bd34101e2e5e66d0dac069f4b648c2",
        "parakeet.dll": "b6eee996231ea539416e252b84504930231d3dcf7a86df5d89e1ed25b3fd4dfa",
        "whisper.dll": "9b97c86cc0980bf630c673916b2ab7a3f8f591bc8ed59361210d21d111b61e79",
    },
    "piper.exe": {  # 2023.11.14-2 Windows
        "piper.exe": "96f3da3811151580073e40bb4dd20eb0fb8115f5f5f76e2fb54282b3edfa5c1f",
        "espeak-ng.dll": "9588480f8197df62fd8461a8431f8eaec6e8e7749c5ffcbe7fee656fe40a2189",
        "onnxruntime.dll": "a630f67f4a82b6689e4178bf81d362d945522dd907b2a92cb43cebf72c83a06f",
        "onnxruntime_providers_shared.dll": "71705b9bd76baced583eb37fe5ec2101946b4de50f1e9bdb156109f7e8082980",
        "piper_phonemize.dll": "4b5f344b2f31204a8a94a0bf485f93e4971671e81188a0d67f326e113bfb0b2e",
    },
}
# Speech models (checked on Hugging Face 2026-12-15: sizes and LFS SHA-256 from its file list).
MODELS = {
    "base": {"file": "ggml-base.bin", "size": 147951465,
             "sha256": "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe",
             "label": "Fast (148 MB)", "note": "Quick on a CPU; good for clear speech."},
    "small": {"file": "ggml-small.bin", "size": 487601967,
              "sha256": "1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b",
              "label": "Better (488 MB)", "note": "Fewer mistakes, about three times slower."},
    "turbo": {"file": "ggml-large-v3-turbo-q5_0.bin", "size": 574041195,
              "sha256": "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2",
              "label": "Best (574 MB)", "note": "Most accurate, slowest on a CPU."},
}
DEFAULT_MODEL = "base"

# Reading answers aloud with a natural voice, made on this PC (Piper, neural text-to-speech on the CPU): the text never
# leaves the network. Piper's last standalone Windows build; the project has no published checksum for it, so the
# size and SHA-256 below are of the file downloaded from its official GitHub release on 2026-12-15 (and scanned).
PIPER_REPO = "rhasspy/piper"
TTS_ENGINES = {
    "nt": {"tag": "2023.11.14-2", "name": "piper_windows_amd64.zip", "size": 22477236,
           "sha256": "f3c58906402b24f3a96d92145f58acba6d86c9b5db896d207f78dc80811efcea"},
}
VOICE_REPO = "rhasspy/piper-voices"
TTS_VOICES = {  # from Hugging Face; sha256 as Hugging Face publishes it (the .json's taken from the same download)
    "lessac": {"label": "Lessac", "note": "US English, clear and natural", "path": "en/en_US/lessac/medium",
               "file": "en_US-lessac-medium.onnx", "size": 63201294,
               "sha256": "5efe09e69902187827af646e1a6e9d269dee769f9877d17b16b1b46eeaaf019f",
               "json_size": 4885, "json_sha256": "efe19c417bed055f2d69908248c6ba650fa135bc868b0e6abb3da181dab690a0"},
}
DEFAULT_VOICE = "lessac"
SPEAK_CHARS = 1200           # longest text read in one go (the page sends a sentence or two at a time)
SPEAK_PER_MINUTE = 120
LANGUAGES = ("auto", "en", "de", "es", "fr", "it", "nl", "pt", "pl", "ru", "uk", "tr", "ar", "hi", "ja", "ko", "zh")
MAX_SECONDS = 300            # longest recording accepted (5 minutes)
MAX_BYTES = 16 * 2**20       # a 5-minute 16 kHz mono 16-bit WAV is about 9.6 MB
RUN_TIMEOUT = 300            # seconds whisper may take for one recording
PER_MINUTE = 60              # recordings per person per minute (a long talk arrives as pieces)
PROMPT_CHARS = 400           # the earlier text of a long talk, given to whisper as context for the next piece
NOISE = re.compile(r"\[(BLANK_AUDIO|MUSIC|NOISE|SILENCE|INAUDIBLE)\]|\((music|silence|noise|inaudible)\)", re.I)
DEFAULTS = {"model": DEFAULT_MODEL, "threads": 0}  # threads 0 = half the CPU cores (the chat model needs the rest)


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    """Follows redirects only to https addresses (GitHub and Hugging Face both send downloads to a CDN)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise VoiceError(f"the download was redirected to a non-https address ({urllib.parse.urlsplit(newurl).netloc}); refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def https_opener():
    """The opener every voice setup download uses: https redirects only (certificate checks stay on)."""
    return urllib.request.build_opener(_HttpsOnly)


class VoiceError(Exception):
    """Something the person can fix or should know; the message is shown as is."""

    def __init__(self, message: str, code: str = "voice_error", status: int = 400):
        super().__init__(message)
        self.code, self.status = code, status


def wav_info(data: bytes) -> dict:
    """Check that `data` is a plain PCM WAV file and say how long it is. Raises VoiceError otherwise."""
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise VoiceError("the recording isn't a WAV file", "bad_audio")
    pos, fmt, size = 12, None, None
    while pos + 8 <= len(data):
        cid, n = data[pos:pos + 4], struct.unpack("<I", data[pos + 4:pos + 8])[0]
        if cid == b"fmt " and n >= 16:
            fmt = struct.unpack("<HHIIHH", data[pos + 8:pos + 24])
        elif cid == b"data":
            size = min(n, len(data) - pos - 8)
            break
        pos += 8 + n + (n & 1)
    if not fmt or size is None:
        raise VoiceError("the recording is missing its audio", "bad_audio")
    tag, channels, rate, _, _, bits = fmt
    if tag != 1 or bits != 16 or channels not in (1, 2) or not 8000 <= rate <= 48000:
        raise VoiceError("the recording must be 16-bit PCM WAV", "bad_audio")
    seconds = size / (rate * channels * 2)
    return {"rate": rate, "channels": channels, "seconds": round(seconds, 2)}


def clean_prompt(text: str) -> str:
    """The context for the next piece: printable text only, the last PROMPT_CHARS characters, cut at a word."""
    t = "".join(c for c in (text or "") if c.isprintable()).strip()
    if len(t) > PROMPT_CHARS:
        t = t[-PROMPT_CHARS:]
        t = t[t.find(" ") + 1:] if " " in t else t
    return t


def clean_text(out: str) -> str:
    """whisper's text without timestamps, noise markers and extra spaces."""
    lines = []
    for line in out.splitlines():
        line = re.sub(r"^\s*\[\d[\d:.,]*\s*-->\s*[\d:.,]*\]\s*", "", line)
        line = NOISE.sub("", line).strip()
        if line:
            lines.append(line)
    return re.sub(r"\s+", " ", " ".join(lines)).strip()


class Voice:
    def __init__(self, data_dir: Path, home: Path, ctl):
        self.dir = data_dir / "voice"
        self.home, self.ctl = home, ctl
        self.lock = threading.Lock()        # one recording at a time: whisper uses several CPU cores
        self.job_lock = threading.Lock()
        self.job: dict | None = None        # the setup download, shown in Settings -> Voice
        self.recent: dict[str, list[float]] = {}
        self.tts_lock = threading.Lock()    # Piper is quick; one at a time keeps the CPU for the chat model
        self.spoken: dict[str, list[float]] = {}
        self.checked: dict[tuple, bool] = {}  # (file, size, mtime) -> it matched its pin
        self.checked_lock = threading.Lock()  # speak and transcribe can check at the same moment

    # ------------------------------------------------------------------ settings and paths

    def settings(self) -> dict:
        try:
            s = json.loads((self.dir / "settings.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            s = {}
        return {**DEFAULTS, **{k: s[k] for k in s if k in ("model", "threads", "binary")}}

    def _save(self, s: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / "settings.json.tmp"
        tmp.write_text(json.dumps(s, indent=1), encoding="utf-8")
        atomic.replace(tmp, self.dir / "settings.json")

    def model_path(self, name: str) -> Path:
        return self.home / "models" / "whisper" / MODELS[name]["file"]

    def binary(self) -> Path | None:
        b = self.settings().get("binary")
        if b and Path(b).is_file():
            return Path(b)
        exe = "whisper-cli.exe" if os.name == "nt" else "whisper-cli"
        root = self.home / "engine" / "whisper"
        found = sorted(root.rglob(exe), key=lambda p: (len(p.parts), str(p)), reverse=False) if root.exists() else []
        return found[-1] if found else None

    def check_program(self, b: Path) -> None:
        """Refuses a program this app installed when it, or a library next to it, no longer matches PROGRAM_SHA256, or
        when a library that isn't pinned has appeared beside it. Each file is hashed once per change (size, mtime)."""
        try:
            inside = b.resolve().is_relative_to((self.home / "engine").resolve())
        except OSError:
            inside = False
        pins = PROGRAM_SHA256.get(b.name.lower())
        if not inside or not pins:
            return
        bad = ""
        want = {n.lower(): sha for n, sha in pins.items()}
        try:
            libs = {f.name.lower() for f in b.parent.iterdir() if f.suffix.lower() == ".dll"}
        except OSError:
            libs = set()
        extra = sorted(libs - set(want))
        if extra:
            bad = extra[0]
        else:
            for name, sha in want.items():
                f = b.parent / name
                try:
                    st = f.stat()
                except OSError:
                    bad = name
                    break
                # ctime too: a same-size swap whose mtime was set back still counts as a change
                key = (str(f).lower(), st.st_size, st.st_mtime_ns, st.st_ctime_ns)
                with self.checked_lock:
                    ok = self.checked.get(key)
                if ok is None:
                    try:
                        ok = self.ctl.sha256(f) == sha  # hashed outside the lock; a race only hashes twice
                    except OSError:  # deleted or locked between stat() and reading it: not run, not a 500
                        bad = name
                        break
                    with self.checked_lock:
                        self.checked[key] = ok
                if not ok:
                    bad = name
                    break
        if bad:
            raise VoiceError(f"{bad} next to {b.name} on the AI PC isn't the one that was installed, so it wasn't run; "
                             "set voice up again (Settings -> Voice)", "program_changed", 503)

    def threads(self) -> int:
        t = int(self.settings().get("threads") or 0)
        return t if t > 0 else max(1, (os.cpu_count() or 2) // 2)

    def status(self) -> dict:
        s = self.settings()
        have = {n: self.model_path(n).is_file() for n in MODELS}
        b = self.binary()
        model = s["model"] if s["model"] in MODELS else DEFAULT_MODEL
        return {"ready": bool(b) and have[model], "engine": bool(b), "model": model, "threads": self.threads(),
                "models": [{"name": n, "label": m["label"], "note": m["note"], "size": m["size"], "have": have[n]}
                           for n, m in MODELS.items()],
                "languages": list(LANGUAGES), "max_seconds": MAX_SECONDS, "setup": self.job_view(),
                "tts": self.tts_status()}

    def update(self, data: dict) -> dict:
        s = self.settings()
        if "model" in data:
            if data["model"] not in MODELS:
                raise VoiceError(f"unknown speech model '{data['model']}'")
            if not self.model_path(data["model"]).is_file():
                raise VoiceError("download that speech model first (Set up voice)")
            s["model"] = data["model"]
        if "threads" in data:
            t = int(data["threads"])
            if not 0 <= t <= (os.cpu_count() or 64):
                raise VoiceError("threads must be between 0 (automatic) and the number of CPU cores")
            s["threads"] = t
        self._save(s)
        return self.status()

    # ------------------------------------------------------------------ setup (download whisper.cpp + a model)

    def job_view(self) -> dict | None:
        j = self.job
        return {k: v for k, v in j.items() if k != "cancel"} if j else None

    def start_setup(self, model: str) -> dict:
        if model == "tts":
            return self.start_tts_setup()
        if model not in MODELS:
            raise VoiceError(f"unknown speech model '{model}'")
        with self.job_lock:
            if self.job and self.job["state"] == "running":
                raise VoiceError("voice setup is already running", "busy", 409)
            self.job = {"state": "running", "model": model, "step": "engine", "file": "", "done": 0, "total": 0,
                        "rate": 0, "error": "", "started": time.time(), "cancel": False}
        threading.Thread(target=self._setup_run, args=(model,), daemon=True).start()
        return self.status()

    def cancel_setup(self) -> dict:
        if self.job and self.job["state"] == "running":
            self.job["cancel"] = True
        return self.status()

    def _setup_run(self, model: str) -> None:
        job = self.job

        def progress(p: dict) -> bool:
            job.update({k: p[k] for k in ("file", "done", "total", "rate") if k in p})
            return not job["cancel"]

        try:
            if not self.binary():
                self.install_engine(progress)
            job.update(step="model", file=MODELS[model]["file"], done=0, total=MODELS[model]["size"], rate=0)
            self.install_model(model, progress)
            s = self.settings()
            s["model"] = model
            self._save(s)
            job.update(step="done", state="done")
        except Exception as e:  # noqa: BLE001  (shown in Settings; the job must never die silently)
            job.update(state="stopped" if job["cancel"] else "error", error=str(e))

    def release_asset(self) -> dict:
        """The pinned whisper.cpp build for this system (ENGINES): where it is, its size and SHA-256."""
        e = ENGINES["nt" if os.name == "nt" else "posix"]
        return {**e, "url": f"https://github.com/{WHISPER_REPO}/releases/download/{e['tag']}/{e['name']}"}

    def install_engine(self, progress=None) -> Path:
        ctl = self.ctl
        a = self.release_asset()
        dest = self.home / "engine" / "whisper" / a["tag"]
        dest.mkdir(parents=True, exist_ok=True)
        f = dest / a["name"]
        if self.job:
            self.job.update(step="engine", file=a["name"], done=0, total=a["size"] or 0)
        ctl.download(a["url"], f, a["size"], progress, opener=https_opener())
        got = ctl.sha256(f)
        if got != a["sha256"]:
            bad = ctl._keep_bad(f)
            raise VoiceError(f"the whisper.cpp download didn't match its checksum (kept as {bad.name})")
        ctl.safe_extract(f, dest)
        f.unlink()
        b = self.binary()
        if not b:
            raise VoiceError(f"the download didn't contain whisper-cli; see {dest}")
        if os.name != "nt":
            b.chmod(0o755)
        return b

    def install_model(self, name: str, progress=None) -> Path:
        ctl, m = self.ctl, MODELS[name]
        dest = self.model_path(name)
        if dest.is_file():
            return dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://huggingface.co/{MODEL_REPO}/resolve/main/{m['file']}"
        ctl.download(url, dest, m["size"], progress, opener=https_opener())
        if ctl.sha256(dest) != m["sha256"]:
            bad = ctl._keep_bad(dest)
            raise VoiceError(f"the speech model didn't match its checksum (kept as {bad.name}); try again")
        return dest

    # ------------------------------------------------------------------ reading aloud on this PC (Piper)

    def tts_binary(self) -> Path | None:
        exe = "piper.exe" if os.name == "nt" else "piper"
        root = self.home / "engine" / "piper"
        found = sorted(root.rglob(exe), key=lambda p: (len(p.parts), str(p))) if root.exists() else []
        return found[-1] if found else None

    def tts_voice_path(self, name: str) -> Path:
        return self.home / "models" / "piper" / TTS_VOICES[name]["file"]

    def tts_status(self) -> dict:
        name = self.settings().get("tts_voice") or DEFAULT_VOICE
        name = name if name in TTS_VOICES else DEFAULT_VOICE
        have = self.tts_voice_path(name).is_file() and self.tts_voice_path(name).with_suffix(".onnx.json").is_file()
        return {"ready": bool(self.tts_binary()) and have, "available": ("nt" if os.name == "nt" else "posix") in TTS_ENGINES,
                "voice": name, "voices": [{"name": n, "label": v["label"], "note": v["note"],
                                            "size": v["size"] + TTS_ENGINES.get("nt", {}).get("size", 0)}
                                           for n, v in TTS_VOICES.items()]}

    def start_tts_setup(self) -> dict:
        if not self.tts_status()["available"]:
            raise VoiceError("the natural voice is only set up automatically on Windows for now", "unsupported", 400)
        with self.job_lock:
            if self.job and self.job["state"] == "running":
                raise VoiceError("voice setup is already running", "busy", 409)
            self.job = {"state": "running", "model": "tts", "step": "engine", "file": "", "done": 0, "total": 0,
                        "rate": 0, "error": "", "started": time.time(), "cancel": False}
        threading.Thread(target=self._tts_setup_run, daemon=True).start()
        return self.status()

    def _tts_setup_run(self) -> None:
        job = self.job

        def progress(p: dict) -> bool:
            job.update({k: p[k] for k in ("file", "done", "total", "rate") if k in p})
            return not job["cancel"]

        try:
            if not self.tts_binary():
                self.install_tts_engine(progress)
            job.update(step="model", file=TTS_VOICES[DEFAULT_VOICE]["file"], done=0,
                       total=TTS_VOICES[DEFAULT_VOICE]["size"], rate=0)
            self.install_tts_voice(DEFAULT_VOICE, progress)
            job.update(step="done", state="done")
        except Exception as e:  # noqa: BLE001  (shown in Settings; the job must never die silently)
            job.update(state="stopped" if job["cancel"] else "error", error=str(e))

    def tts_asset(self) -> dict:
        e = TTS_ENGINES["nt"]
        return {**e, "url": f"https://github.com/{PIPER_REPO}/releases/download/{e['tag']}/{e['name']}"}

    def install_tts_engine(self, progress=None) -> Path:
        ctl, a = self.ctl, self.tts_asset()
        dest = self.home / "engine" / "piper" / a["tag"]
        dest.mkdir(parents=True, exist_ok=True)
        f = dest / a["name"]
        if self.job:
            self.job.update(step="engine", file=a["name"], done=0, total=a["size"])
        ctl.download(a["url"], f, a["size"], progress, opener=https_opener())
        if ctl.sha256(f) != a["sha256"]:
            bad = ctl._keep_bad(f)
            raise VoiceError(f"the Piper download didn't match its checksum (kept as {bad.name})")
        ctl.safe_extract(f, dest)
        f.unlink()
        b = self.tts_binary()
        if not b:
            raise VoiceError(f"the download didn't contain piper; see {dest}")
        return b

    def install_tts_voice(self, name: str, progress=None) -> Path:
        ctl, v = self.ctl, TTS_VOICES[name]
        dest = self.tts_voice_path(name)
        conf = dest.with_suffix(".onnx.json")
        dest.parent.mkdir(parents=True, exist_ok=True)
        base = f"https://huggingface.co/{VOICE_REPO}/resolve/main/{v['path']}/{v['file']}"
        for url, f, size, sha in ((base, dest, v["size"], v["sha256"]), (base + ".json", conf, v["json_size"], v["json_sha256"])):
            if f.is_file() and ctl.sha256(f) == sha:
                continue
            ctl.download(url, f, size, progress, opener=https_opener())
            if ctl.sha256(f) != sha:
                bad = ctl._keep_bad(f)
                raise VoiceError(f"the voice file didn't match its checksum (kept as {bad.name}); try again")
        return dest

    def speak(self, text: str, rate: float = 1.0, user: str = "") -> bytes:
        """Text to a WAV made by Piper on this PC. Nothing is kept: the temp file is deleted at once."""
        text = " ".join("".join(c if c.isprintable() else " " for c in (text or "")).split())[:SPEAK_CHARS]
        if not text:
            raise VoiceError("nothing to read", "empty", 400)
        st = self.tts_status()
        b = self.tts_binary()
        if not st["ready"] or not b:
            raise VoiceError("the natural voice isn't set up on the AI PC (Settings -> Voice)", "tts_off", 503)
        self.check_program(b)
        now = time.time()
        t = [x for x in self.spoken.get(user, []) if now - x < 60]
        if len(t) >= SPEAK_PER_MINUTE:
            raise VoiceError("too much reading aloud in a minute; wait a moment", "rate_limited", 429)
        self.spoken[user] = t + [now]
        try:
            rate = float(rate)
        except (TypeError, ValueError):
            rate = 1.0
        scale = 1 / max(0.5, min(2.0, rate))
        if not self.tts_lock.acquire(timeout=30):
            raise VoiceError("the AI PC is busy reading something else; try again", "busy", 429)
        out = self.dir / "tmp" / f"{uuid.uuid4().hex}.wav"
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            argv = [str(b), "-m", str(self.tts_voice_path(st["voice"])), "-f", str(out), "--length_scale", f"{scale:.2f}"]
            try:
                r = subprocess.run(argv, input=text.encode("utf-8"), capture_output=True, timeout=60, cwd=str(b.parent),
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except subprocess.TimeoutExpired as e:
                raise VoiceError("reading that aloud took too long", "timeout", 504) from e
            if r.returncode != 0 or not out.is_file():
                err = r.stderr.decode("utf-8", "replace").strip().splitlines()[-2:]
                raise VoiceError(f"piper failed: {' '.join(err) or r.returncode}", "tts_failed", 503)
            return out.read_bytes()
        finally:
            self.tts_lock.release()
            try:
                out.unlink()
            except OSError:
                pass

    # ------------------------------------------------------------------ speech to text

    def allow(self, user: str) -> None:
        now = time.time()
        t = [x for x in self.recent.get(user, []) if now - x < 60]
        if len(t) >= PER_MINUTE:
            raise VoiceError("too many recordings in a minute; wait a moment", "rate_limited", 429)
        t.append(now)
        self.recent[user] = t

    def transcribe(self, data: bytes, language: str = "auto", user: str = "", prompt: str = "") -> dict:
        if len(data) > MAX_BYTES:
            raise VoiceError("the recording is too long", "too_large", 413)
        info = wav_info(data)
        if info["seconds"] > MAX_SECONDS + 1:
            raise VoiceError(f"recordings can be at most {MAX_SECONDS // 60} minutes", "too_long", 413)
        if info["seconds"] < 0.2:
            return {"text": "", "seconds": info["seconds"], "ms": 0}
        lang = language if language in LANGUAGES else "auto"
        b, st = self.binary(), self.settings()
        model = self.model_path(st["model"] if st["model"] in MODELS else DEFAULT_MODEL)
        if not b or not model.is_file():
            raise VoiceError("voice isn't set up on the AI PC yet (Settings -> Voice -> Set up voice)", "voice_off", 503)
        self.check_program(b)
        self.allow(user)
        if not self.lock.acquire(timeout=60):
            raise VoiceError("the AI PC is busy with another recording; try again", "busy", 429)
        tmp = self.dir / "tmp" / f"{uuid.uuid4().hex}.wav"
        t0 = time.time()
        try:
            tmp.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(data)
            # no -np: with it whisper doesn't say which language it heard (stderr), and the page keeps that language for
            # the rest of a long talk: short pieces guessed on their own were sometimes taken for another language
            argv = [str(b), "-m", str(model), "-f", str(tmp), "-l", lang, "-t", str(self.threads()), "-nt"]
            ctx = clean_prompt(prompt)
            if ctx:  # what was said just before this piece: keeps names, spelling and sentences going across pieces
                argv += ["--prompt", ctx]
            try:
                r = subprocess.run(argv, capture_output=True, timeout=RUN_TIMEOUT, cwd=str(b.parent),
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except subprocess.TimeoutExpired as e:
                raise VoiceError("turning the recording into text took too long", "timeout", 504) from e
            out = r.stdout.decode("utf-8", "replace")
            if r.returncode != 0:
                err = r.stderr.decode("utf-8", "replace").strip().splitlines()[-3:]
                # 503, not 500: whisper (a separate program) failed, the app didn't; the message says why
                raise VoiceError(f"whisper failed: {' '.join(err) or r.returncode}", "whisper_failed", 503)
            heard = re.search(r"auto-detected language: ([a-z]{2,3})\b", r.stderr.decode("utf-8", "replace"))
            return {"text": clean_text(out), "seconds": info["seconds"], "ms": int((time.time() - t0) * 1000),
                    "language": heard.group(1) if heard and lang == "auto" else lang}
        finally:
            self.lock.release()
            try:
                tmp.unlink()
            except OSError:
                pass
