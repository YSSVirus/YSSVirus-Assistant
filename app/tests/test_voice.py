"""Voice (voice.py): WAV checks, whisper's text cleaned up, setup checks every download, and the gateway API.
whisper-cli is a small fake script here: these tests prove the plumbing, never speech-recognition quality."""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import struct
import sys
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from unittest import mock

from common import Env, aictl  # noqa: F401  (sets up sys.path)

import voice

LAN = {"Host": "192.168.1.50:8080"}
FAKE = r'''import os, sys, pathlib
args = sys.argv[1:]
pathlib.Path(os.environ["FAKE_WHISPER_LOG"]).write_text(" ".join(args), encoding="utf-8")
if os.environ.get("FAKE_WHISPER_FAIL"):
    print("error: failed to load model", file=sys.stderr); sys.exit(3)
wav = args[args.index("-f") + 1]
assert os.path.isfile(wav)
print("whisper_full_with_state: auto-detected language: en (p = 0.99)", file=sys.stderr)
print("[BLANK_AUDIO]")
print(" Hello there,")
print(" how are you? (music)")
'''


def wav(seconds=1.0, rate=16000, channels=1, bits=16, tag=1) -> bytes:
    n = int(seconds * rate) * channels * (bits // 8)
    fmt = struct.pack("<HHIIHH", tag, channels, rate, rate * channels * bits // 8, channels * bits // 8, bits)
    body = b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", n) + b"\0" * n
    return b"RIFF" + struct.pack("<I", len(body)) + body


def fake_whisper(folder: Path) -> Path:
    script = folder / "fake_whisper.py"
    script.write_text(FAKE, encoding="utf-8")
    if os.name == "nt":
        exe = folder / "whisper-cli.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        exe = folder / "whisper-cli"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        exe.chmod(0o755)
    return exe


class Wav(unittest.TestCase):
    def test_reads_length_and_refuses_other_formats(self):
        self.assertEqual(voice.wav_info(wav(2.5))["seconds"], 2.5)
        self.assertEqual(voice.wav_info(wav(1, rate=48000, channels=2))["rate"], 48000)
        for bad in (b"", b"not audio at all" * 4, wav(1, bits=8), wav(1, tag=3), wav(1, rate=4000)):
            with self.assertRaises(voice.VoiceError):
                voice.wav_info(bad)

    def test_text_without_timestamps_and_noise(self):
        out = "[00:00:00.000 --> 00:00:02.000]  Hello\n[BLANK_AUDIO]\n (music) world .\n"
        self.assertEqual(voice.clean_text(out), "Hello world .")
        self.assertEqual(voice.clean_text("[BLANK_AUDIO]\n"), "")


class Transcribe(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.v = voice.Voice(self.tmp / "data", self.tmp, aictl)
        self.exe = fake_whisper(self.tmp)
        self.v._save({"binary": str(self.exe), "model": "base"})
        self.log = self.tmp / "args.txt"
        self.env = mock.patch.dict(os.environ, {"FAKE_WHISPER_LOG": str(self.log)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def model(self):
        p = self.v.model_path("base")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"model")

    def test_not_ready_until_the_model_is_there(self):
        self.assertFalse(self.v.status()["ready"])
        with self.assertRaises(voice.VoiceError) as e:
            self.v.transcribe(wav(1))
        self.assertEqual(e.exception.status, 503)
        self.model()
        self.assertTrue(self.v.status()["ready"])

    def test_text_comes_back_and_the_recording_is_not_kept(self):
        self.model()
        r = self.v.transcribe(wav(1.5), "de", "owner")
        self.assertEqual(r["text"], "Hello there, how are you?")
        self.assertEqual(r["seconds"], 1.5)
        args = self.log.read_text()
        self.assertIn("-l de", args)
        self.assertIn(str(self.v.model_path("base")), args)
        self.assertEqual(list((self.v.dir / "tmp").iterdir()), [])  # deleted after reading
        self.assertIn("-l auto", (self.v.transcribe(wav(1), "klingon"), self.log.read_text())[1])
        self.assertNotIn("--prompt", self.log.read_text())  # no earlier text: no context

    def test_says_which_language_it_heard(self):
        # the page keeps the language of a talk's first piece for the rest: short pieces guessed alone went wrong
        self.model()
        self.assertEqual(self.v.transcribe(wav(1), "auto", "owner")["language"], "en")
        self.assertEqual(self.v.transcribe(wav(1), "de", "owner")["language"], "de")
        self.assertNotIn("-np", self.log.read_text().split())

    def test_a_long_talk_goes_in_pieces_with_the_text_before_as_context(self):
        # web/js/voice.js cuts a long talk into 12-28 s pieces; each piece carries the text said before it
        self.model()
        self.v.transcribe(wav(1), "en", "owner", "We talked about the beach and")
        self.assertIn("--prompt We talked about the beach and", self.log.read_text())
        long = "word " * 300 + "the very end"
        self.v.transcribe(wav(1), "en", "owner", "\x00bad\x1b" + long)
        ctx = self.log.read_text().split("--prompt ", 1)[1]
        self.assertTrue(ctx.endswith("the very end"))
        self.assertLessEqual(len(ctx), voice.PROMPT_CHARS)
        self.assertNotIn("\x1b", ctx)
        self.assertEqual(voice.clean_prompt("  \n "), "")
        self.assertGreaterEqual(voice.PER_MINUTE, 60)  # pieces of a long talk must not hit the rate limit

    def test_failure_and_limits(self):
        self.model()
        with mock.patch.dict(os.environ, {"FAKE_WHISPER_FAIL": "1"}):
            with self.assertRaises(voice.VoiceError) as e:
                self.v.transcribe(wav(1))
        self.assertIn("failed to load model", str(e.exception))
        self.assertEqual((e.exception.status, e.exception.code), (503, "whisper_failed"))  # not a 500 "crash"
        self.assertEqual(list((self.v.dir / "tmp").iterdir()), [])
        self.assertEqual(self.v.transcribe(wav(0.1))["text"], "")  # too short: whisper isn't even started
        with self.assertRaises(voice.VoiceError) as e:
            self.v.transcribe(wav(voice.MAX_SECONDS + 5, rate=8000))
        self.assertEqual(e.exception.status, 413)
        self.v.recent["sam"] = [__import__("time").time()] * voice.PER_MINUTE
        with self.assertRaises(voice.VoiceError) as e:
            self.v.transcribe(wav(1), user="sam")
        self.assertEqual(e.exception.status, 429)

    def test_settings(self):
        with self.assertRaises(voice.VoiceError):
            self.v.update({"model": "small"})  # not downloaded
        with self.assertRaises(voice.VoiceError):
            self.v.update({"model": "nope"})
        self.assertEqual(self.v.update({"threads": 2})["threads"], 2)
        self.assertEqual(self.v.update({"threads": 0})["threads"], max(1, (os.cpu_count() or 2) // 2))


class Setup(unittest.TestCase):
    """Every download is checked: the whisper.cpp build against ENGINES, the model against MODELS; https only."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.v = voice.Voice(self.tmp / "data", self.tmp, aictl)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("Release/whisper-cli.exe" if os.name == "nt" else "build/bin/whisper-cli", b"exe")
        self.zip = buf.getvalue()
        self.model = b"speech model"
        self.name = "whisper-bin-x64.zip" if os.name == "nt" else "whisper-bin-ubuntu-x64.tar.gz"
        self.calls = []

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def pinned(self, sha):
        key = "nt" if os.name == "nt" else "posix"
        return mock.patch.dict(voice.ENGINES, {key: {**voice.ENGINES[key], "size": len(self.zip), "sha256": sha}})

    def fake_download(self, url, dest, size, on_progress=None, **kw):
        self.calls.append((url, kw.get("opener")))
        dest.write_bytes(self.zip if "/releases/download/" in url else self.model)

    def test_engine_is_pinned_and_fetched_over_https(self):
        for key, e in voice.ENGINES.items():
            self.assertRegex(e["sha256"], r"^[0-9a-f]{64}$", key)
            self.assertGreater(e["size"], 1_000_000, key)
        a = self.v.release_asset()
        self.assertTrue(a["url"].startswith("https://github.com/ggml-org/whisper.cpp/releases/download/"))
        with mock.patch.object(aictl, "http_json", side_effect=AssertionError("no API call: the build is pinned")):
            self.v.release_asset()

    @unittest.skipUnless(os.name == "nt", "the fake release is a zip, like the Windows build")
    def test_engine_checked_and_unpacked(self):
        self.calls = []
        with self.pinned(hashlib.sha256(self.zip).hexdigest()), mock.patch.object(aictl, "download", self.fake_download):
            b = self.v.install_engine()
        self.assertEqual(b.name, "whisper-cli.exe")
        self.assertFalse((b.parent.parent / self.name).exists())  # the zip is removed after unpacking
        self.assertEqual(self.v.binary(), b)
        self.assertIsNotNone(self.calls[0][1])  # downloaded with the https-only opener

    def test_engine_with_wrong_checksum_is_refused(self):
        self.calls = []
        with self.pinned("1" * 64), mock.patch.object(aictl, "download", self.fake_download):
            with self.assertRaises(voice.VoiceError) as e:
                self.v.install_engine()
        self.assertIn("checksum", str(e.exception))
        self.assertIsNone(self.v.binary())

    def test_redirects_only_to_https(self):
        h = voice._HttpsOnly()
        req = urllib.request.Request("https://github.com/x")
        with self.assertRaises(voice.VoiceError):
            h.redirect_request(req, None, 302, "Found", {}, "http://evil.example/x")
        self.assertEqual(h.redirect_request(req, None, 302, "Found", {}, "https://cdn.example/x").full_url,
                         "https://cdn.example/x")

    def test_model_checked(self):
        with mock.patch.dict(voice.MODELS, {"base": {**voice.MODELS["base"], "size": len(self.model),
                                                    "sha256": hashlib.sha256(self.model).hexdigest()}}), \
                mock.patch.object(aictl, "download", self.fake_download):
            self.assertEqual(self.v.install_model("base").read_bytes(), self.model)
        with mock.patch.object(aictl, "download", self.fake_download):
            with self.assertRaises(voice.VoiceError):
                self.v.install_model("small")  # real checksum, fake bytes
        self.assertFalse(self.v.model_path("small").exists())


class GatewayVoice(Env):
    auth = '"accounts"'

    def setUp(self):
        super().setUp()
        self.url = self.inproc_gateway()
        self.req(self.url + "/api/account", {"action": "setup", "username": "owner1", "password": "owner-password"})
        exe = fake_whisper(self.tmp)
        self.gw.voice._save({"binary": str(exe), "model": "base"})
        p = self.gw.voice.model_path("base")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"model")
        self.env = mock.patch.dict(os.environ, {"FAKE_WHISPER_LOG": str(self.tmp / "args.txt")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.gw.exiting = True
        super().tearDown()

    def test_phone_app_path_signed_in_person_on_the_lan(self):
        # what the Android app does: a non-admin person signs in from another device, keeps the token, and sends
        # the WAV its recorder made (16 kHz mono 16-bit) to /api/voice/transcribe over the LAN
        self.assertEqual(self.req(self.url + "/api/users", {"action": "add", "username": "kid",
                                                            "password": "kid-password"})[0], 200)
        st, _, out = self.req(self.url + "/api/login", {"username": "kid", "password": "kid-password",
                                                        "want_token": True, "label": "Phone"}, headers=LAN)
        self.assertEqual(st, 200)
        phone = {**LAN, "Authorization": f"Bearer {out['token']}"}
        st, _, r = self.req(self.url + "/api/voice/transcribe?lang=auto", wav(2), headers={**phone, "Content-Type": "audio/wav"})
        self.assertEqual((st, r["text"]), (200, "Hello there, how are you?"))
        # the next piece of a long talk: the text so far travels in a header (never the address, which logs keep)
        st, _, r = self.req(self.url + "/api/voice/transcribe?lang=auto", wav(2), headers={
            **phone, "Content-Type": "audio/wav", "X-Voice-Context": urllib.parse.quote("Café first, and then")})
        self.assertEqual(st, 200)
        self.assertIn("--prompt Café first, and then", (self.tmp / "args.txt").read_text(encoding="utf-8"))
        st, _, info = self.req(self.url + "/api/voice", headers=phone)
        self.assertEqual((st, info["can_edit"]), (200, False))  # can talk, can't set up or change voice
        self.assertEqual(self.req(self.url + "/api/voice", {"action": "setup", "model": "small"}, headers=phone)[0], 403)
        self.assertEqual(self.req(self.url + "/api/voice/transcribe", wav(1),
                                  headers={**LAN, "Authorization": "Bearer yss_wrong", "Content-Type": "audio/wav"})[0], 401)

    def test_status_names_the_web_app_version(self):
        # open pages reload themselves when this changes (an update was installed while a phone kept the page open)
        sw = (Path(voice.__file__).parent / "web" / "sw.js").read_text(encoding="utf-8")
        app = self.req(self.url + "/api/status")[2]["app"]
        self.assertTrue(app.startswith("yssvirus-shell-v"))
        self.assertIn(f'"{app}"', sw)

    def test_api(self):
        st, hdrs, info = self.req(self.url + "/api/voice")
        self.assertEqual(st, 200)
        self.assertTrue(info["ready"] and info["can_edit"])
        self.assertIn("microphone=(self)", hdrs["Permissions-Policy"])
        self.assertIn("media-src 'self' blob:", hdrs["Content-Security-Policy"])  # the natural voice plays from a blob
        st, _, r = self.req(self.url + "/api/voice/transcribe?lang=en", wav(1), headers={"Content-Type": "audio/wav"})
        self.assertEqual((st, r["text"]), (200, "Hello there, how are you?"))
        self.assertEqual(self.req(self.url + "/api/voice/transcribe", b"nope", headers={"Content-Type": "audio/wav"})[0], 400)
        self.assertEqual(self.req(self.url + "/api/voice", {"threads": 2})[2]["threads"], 2)
        self.assertEqual(self.req(self.url + "/api/voice", {"model": "zzz"})[0], 400)
        # signed-out LAN devices get nothing, recordings included
        self.assertEqual(self.req(self.url + "/api/voice", headers=LAN)[0], 401)
        self.assertEqual(self.req(self.url + "/api/voice/transcribe", wav(1), headers={**LAN, "Content-Type": "audio/wav"})[0], 401)
        # the activity log has the settings change, never a recording
        log = json.dumps(self.gw.activity.read(limit=50) if hasattr(self.gw.activity, "read") else [])
        self.assertNotIn("transcribe", log)


FAKE_PIPER = r'''import os, sys, pathlib
args = sys.argv[1:]
text = sys.stdin.buffer.read().decode("utf-8")
pathlib.Path(os.environ["FAKE_PIPER_LOG"]).write_text(" ".join(args) + "\n" + text, encoding="utf-8")
if os.environ.get("FAKE_PIPER_FAIL"):
    print("[error] voice file broken", file=sys.stderr); sys.exit(2)
pathlib.Path(args[args.index("-f") + 1]).write_bytes(b"RIFF fake wav " + text.encode("utf-8"))
'''


def fake_piper(folder: Path) -> Path:
    script = folder / "fake_piper.py"
    script.write_text(FAKE_PIPER, encoding="utf-8")
    if os.name == "nt":
        exe = folder / "piper.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        exe = folder / "piper"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        exe.chmod(0o755)
    return exe


class NaturalVoice(Env):
    """Answers read aloud by Piper on the AI PC: pinned downloads, signed-in people only, nothing kept."""
    auth = '"accounts"'

    def setUp(self):
        super().setUp()
        self.url = self.inproc_gateway()
        self.req(self.url + "/api/account", {"action": "setup", "username": "owner1", "password": "owner-password"})
        self.v = self.gw.voice
        self.exe = fake_piper(self.tmp)
        self.log = self.tmp / "piper.txt"
        self.env = mock.patch.dict(os.environ, {"FAKE_PIPER_LOG": str(self.log)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.gw.exiting = True
        super().tearDown()

    def ready(self):
        p = self.v.tts_voice_path("lessac")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"voice")
        p.with_suffix(".onnx.json").write_bytes(b"{}")
        return mock.patch.object(voice.Voice, "tts_binary", return_value=self.exe)

    def test_downloads_are_pinned(self):
        for e in list(voice.TTS_ENGINES.values()) + list(voice.TTS_VOICES.values()):
            self.assertRegex(e["sha256"], r"^[0-9a-f]{64}$")
        self.assertRegex(voice.TTS_VOICES["lessac"]["json_sha256"], r"^[0-9a-f]{64}$")
        self.assertTrue(self.v.tts_asset()["url"].startswith("https://github.com/rhasspy/piper/releases/download/"))

    def test_voice_file_checked_against_its_checksum(self):
        def dl(url, dest, size, on_progress=None, **kw):
            self.assertTrue(url.startswith("https://huggingface.co/rhasspy/piper-voices/resolve/main/"))
            self.assertIsNotNone(kw.get("opener"))
            dest.write_bytes(b"tampered")
        with mock.patch.object(aictl, "download", dl), self.assertRaises(voice.VoiceError) as e:
            self.v.install_tts_voice("lessac")
        self.assertIn("checksum", str(e.exception))
        self.assertFalse(self.v.tts_voice_path("lessac").exists())

    def test_reads_aloud_and_keeps_nothing(self):
        self.assertEqual(self.req(self.url + "/api/voice/speak", {"text": "Hi"})[2]["error"]["code"], "tts_off")
        with self.ready():
            self.assertTrue(self.req(self.url + "/api/voice")[2]["tts"]["ready"])
            st, hdrs, out = self.req(self.url + "/api/voice/speak", {"text": "Café is at\n4 pm.", "rate": 2}, raw=True)
            self.assertEqual((st, hdrs["Content-Type"]), (200, "audio/wav"))
            self.assertEqual(out, "RIFF fake wav Café is at 4 pm.".encode("utf-8"))
            args = self.log.read_text(encoding="utf-8")
            self.assertIn("--length_scale 0.50", args)  # twice as fast
            self.assertEqual(list((self.v.dir / "tmp").glob("*.wav")), [])  # the audio isn't kept
            self.assertEqual(self.req(self.url + "/api/voice/speak", {"text": "  "})[0], 400)
            # signed-out LAN devices can't use it
            self.assertEqual(self.req(self.url + "/api/voice/speak", {"text": "Hi"}, headers=LAN)[0], 401)
            with mock.patch.dict(os.environ, {"FAKE_PIPER_FAIL": "1"}):
                st, _, err = self.req(self.url + "/api/voice/speak", {"text": "Hi"})
            self.assertEqual((st, err["error"]["code"]), (503, "tts_failed"))
        # what was read isn't in the activity log
        log = json.dumps(self.gw.activity.read(limit=50) if hasattr(self.gw.activity, "read") else [])
        self.assertNotIn("Café", log)

    def test_only_the_owner_on_this_pc_sets_it_up(self):
        self.req(self.url + "/api/users", {"action": "add", "username": "kid", "password": "kid-password"})
        st, _, out = self.req(self.url + "/api/login", {"username": "kid", "password": "kid-password",
                                                        "want_token": True, "label": "Phone"}, headers=LAN)
        self.assertEqual(self.req(self.url + "/api/voice", {"action": "setup", "model": "tts"},
                                  headers={**LAN, "Authorization": f"Bearer {out['token']}"})[0], 403)

class Programs(unittest.TestCase):
    """The programs this app installed are checked against their pins before each run (the archive is gone by then)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.v = voice.Voice(self.tmp / "data", self.tmp, aictl)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make(self, name, files):
        d = self.tmp / "engine" / name / "x"
        d.mkdir(parents=True, exist_ok=True)
        for f, data in files.items():
            (d / f).write_bytes(data)
        return mock.patch.dict(voice.PROGRAM_SHA256, {next(iter(files)): {f: hashlib.sha256(data).hexdigest()
                                                                           for f, data in files.items()}}), d

    def test_pins_cover_the_program_and_its_libraries(self):
        for exe, pins in voice.PROGRAM_SHA256.items():
            self.assertIn(exe, pins)
            self.assertTrue(any(n.endswith(".dll") for n in pins), exe)
            for name, sha in pins.items():
                self.assertRegex(sha, r"^[0-9a-f]{64}$", name)

    def test_a_changed_program_or_library_is_refused(self):
        pin, d = self.make("piper", {"piper.exe": b"good program", "onnxruntime.dll": b"good lib"})
        with pin:
            self.v.check_program(d / "piper.exe")  # all match: runs
            (d / "onnxruntime.dll").write_bytes(b"swapped library!")
            with self.assertRaises(voice.VoiceError) as e:
                self.v.check_program(d / "piper.exe")
            self.assertEqual(e.exception.code, "program_changed")
            self.assertIn("onnxruntime.dll", str(e.exception))
            (d / "onnxruntime.dll").write_bytes(b"good lib")
            self.v.check_program(d / "piper.exe")
            (d / "piper.exe").write_bytes(b"swapped program!")
            with self.assertRaises(voice.VoiceError):
                self.v.check_program(d / "piper.exe")

    def test_a_library_that_appeared_beside_it_is_refused(self):
        pin, d = self.make("piper", {"piper.exe": b"good program"})
        with pin:
            self.v.check_program(d / "piper.exe")
            (d / "version.dll").write_bytes(b"planted")  # Windows loads a DLL from the program's folder first
            with self.assertRaises(voice.VoiceError) as e:
                self.v.check_program(d / "piper.exe")
            self.assertIn("version.dll", str(e.exception))

    def test_a_file_that_vanishes_while_checked_is_refused_not_a_crash(self):
        pin, d = self.make("piper", {"piper.exe": b"good program"})
        with pin, mock.patch.object(aictl, "sha256", side_effect=PermissionError("locked")):
            with self.assertRaises(voice.VoiceError) as e:
                self.v.check_program(d / "piper.exe")
        self.assertEqual((e.exception.code, e.exception.status), ("program_changed", 503))

    def test_a_same_size_swap_with_its_time_set_back_is_hashed_again(self):
        # the file is replaced by another of the same size whose modified time was copied from the original:
        # size and mtime match, but it's a different file (Windows: new creation time; elsewhere: inode change)
        pin, d = self.make("piper", {"piper.exe": b"good program"})
        f = d / "piper.exe"
        with pin:
            self.v.check_program(f)
            st = f.stat()
            threading.Event().wait(0.05)
            evil = d / "new.tmp"
            evil.write_bytes(b"evil program")  # same size
            os.utime(evil, ns=(st.st_atime_ns, st.st_mtime_ns))
            os.replace(evil, f)
            self.assertEqual((f.stat().st_size, f.stat().st_mtime_ns), (st.st_size, st.st_mtime_ns))
            if f.stat().st_ctime_ns == st.st_ctime_ns:
                self.skipTest("this file system kept the same ctime for the swapped file")
            with self.assertRaises(voice.VoiceError):
                self.v.check_program(f)

    def test_a_program_the_owner_chose_is_not_checked(self):
        own = self.tmp / "mine" / "piper.exe"
        own.parent.mkdir()
        own.write_bytes(b"anything")
        self.v.check_program(own)

    def test_speak_and_transcribe_checking_at_once_never_fail_and_hash_once(self):
        # both programs checked from many threads at the same moment (a 500 from a KeyError was possible before)
        p1, d1 = self.make("whisper", {"whisper-cli.exe": b"w" * 1000, "whisper.dll": b"wl" * 500})
        p2, d2 = self.make("piper", {"piper.exe": b"p" * 1000, "espeak-ng.dll": b"e" * 900})
        hashed = []
        real = aictl.sha256

        def counting(f):
            hashed.append(str(f))
            return real(f)

        errors = []

        def go(b):
            try:
                for _ in range(20):
                    self.v.check_program(b)
            except Exception as e:  # noqa: BLE001
                errors.append(repr(e))

        with p1, p2, mock.patch.object(aictl, "sha256", counting):
            ts = [threading.Thread(target=go, args=(d1 / "whisper-cli.exe" if i % 2 else d2 / "piper.exe",)) for i in range(8)]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
            n = len(hashed)
            self.v.check_program(d1 / "whisper-cli.exe")
            self.v.check_program(d2 / "piper.exe")
        self.assertEqual(errors, [])
        self.assertLessEqual(n, 4 * 8)  # each file hashed at most once per thread that raced to it, then cached
        self.assertEqual(len(hashed), n)  # alternating calls don't hash again


class PhoneApp(unittest.TestCase):
    """Answers play without a tap in the phone app, so its WebView must only ever show the paired AI PC's pages."""

    def test_other_pages_open_in_the_browser(self):
        src = (Path(voice.__file__).parent / "android" / "src" / "com" / "yssvirus" / "assistant" / "MainActivity.java").read_text(encoding="utf-8")
        i = src.index("public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r)")
        body = src[i:src.index("\n        }", i)]
        self.assertIn("if (server.equals(originOf(u.toString()))) return false;", body)  # only the paired server loads inside
        self.assertIn("Intent.ACTION_VIEW", body)  # everything else goes to the phone's browser
        self.assertTrue(body.rstrip().endswith("return true;"))  # ...and never loads in the WebView
        self.assertNotIn("setSupportMultipleWindows(true)", src)  # no pop-up windows that bypass the check

if __name__ == "__main__":
    unittest.main()
