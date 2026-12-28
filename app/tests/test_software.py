"""The software library: software.py (what needs what, installing in order) and /api/tools/library (who may do what).
Nothing is downloaded and no Docker is started: kits, voice and Docker are stand-ins."""
import re
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import common
import software
import tools

ROOT = Path(__file__).resolve().parents[1]


class Kit:
    def __init__(self, name, log, here=False, fail=""):
        self.name, self.log, self.here, self.fail, self.step, self.hold = name, log, here, fail, "", None

    def installed(self, up=False, fresh=False):
        return self.here

    def view(self, up):
        return {"installed": self.here, "busy": False, "step": self.step, "error": "", "parts": [], "extra": "not for the page"}

    def install(self, say=None, stop=None):
        self.log.append(self.name)
        while self.hold and not self.hold.is_set():
            if stop and stop():
                raise RuntimeError("stopped")
            time.sleep(0.01)
        if self.fail:
            raise RuntimeError(self.fail)
        self.here = True


class Voice:
    def __init__(self, log):
        self.log, self.ready, self.tts, self.job = log, False, False, None

    def status(self):
        return {"ready": self.ready, "model": "base", "models": [{"name": "base", "label": "Fast", "size": 148e6}], "tts": {"ready": self.tts, "available": True}}

    def job_view(self):
        return self.job

    def start_setup(self, model):
        self.log.append(f"voice:{model}")
        self.job = {"state": "done", "model": model}
        if model == "tts":
            self.tts = True
        else:
            self.ready = True

    def cancel_setup(self):
        self.job = {"state": "stopped"}


def library(here=(), fail=None, docker=True):
    log = []
    kits = {n: Kit(n, log, n in here, (fail or {}).get(n, "")) for n in software.KITS}
    state = {"docker": docker}

    def setup():
        log.append("docker")
        state["docker"] = True
    lib = software.Library(kits, Voice(log), setup, lambda start: state["docker"], lambda: state["docker"], sleep=lambda s: None)
    return lib, log


def finished(lib):
    lib.job["thread"].join(5)
    return lib.job_view()


class Needs(unittest.TestCase):
    def test_everything_named_exists(self):
        for name, s in software.SOFTWARE.items():
            self.assertIn(s[2], software.CATEGORIES, name)
            for n in s[5]:
                self.assertLess(software.ORDER.index(n), software.ORDER.index(name), f"{name} would be installed before {n}")
        specs = {s["name"] if isinstance(s, dict) else s for s in tools.SPECS}
        for name, f in software.FUNCTIONS.items():
            self.assertLessEqual(set(f[2]), set(software.SOFTWARE), name)
            self.assertLessEqual(set(f[3]), specs, name)

    def test_what_a_piece_needs_comes_first(self):
        self.assertEqual(software.needs(["cad"]), ["docker", "browser", "cad"])
        self.assertEqual(software.needs(["media", "speak", "node"]), ["docker", "browser", "node", "media", "speak"])
        self.assertEqual(software.needs(["listen"]), ["listen"])

    def test_the_command_line_has_the_same_names(self):
        self.assertEqual(set(common.aictl.SOFTWARE), set(software.SOFTWARE) - {"docker"})

    def test_sizes(self):
        self.assertEqual([software.size_text(n) for n in (80, 2000, 1400)], ["about 80 MB", "about 2 GB", "about 1.4 GB"])


class Installing(unittest.TestCase):
    def test_order_and_only_what_is_missing(self):
        lib, log = library(here=("browser",), docker=False)
        ready = []
        lib.install(["cad", "listen"], ready.append)
        j = finished(lib)
        self.assertEqual((j["state"], log), ("done", ["docker", "cad", "voice:base"]))
        self.assertEqual(ready, ["docker", "cad", "listen"])

    def test_a_failure_skips_only_what_needs_it(self):
        lib, log = library(fail={"browser": "no room on the disk"})
        lib.install(["cad", "ghidra"])
        j = finished(lib)
        self.assertEqual(j["state"], "error")
        self.assertEqual(j["done"], ["ghidra"])
        self.assertEqual(j["failed"]["browser"], "no room on the disk")
        self.assertIn("Isolated browser", j["failed"]["cad"])
        self.assertNotIn("cad", log)

    def test_one_at_a_time_and_stop(self):
        lib, log = library()
        lib.kits["browser"].hold = threading.Event()
        lib.install(["cad"])
        with self.assertRaises(RuntimeError):
            lib.install(["node"])
        lib.cancel()
        j = finished(lib)
        self.assertEqual((j["state"], j["done"], j["failed"], log), ("stopped", [], {}, ["browser"]))
        lib.kits["browser"].hold = None
        lib.install(["cad"])   # and it can start again
        self.assertEqual(finished(lib)["state"], "done")

    def test_nothing_or_nonsense(self):
        lib, _ = library(here=("browser",))
        for names in ([], ["rm -rf"]):
            with self.assertRaises(ValueError):
                lib.install(names)
        self.assertEqual(lib.install(["browser"])["state"], "done")

    def test_view(self):
        lib, _ = library(here=("browser",))
        v = lib.view(lambda name, names: None if not names else True)
        cad = next(f for f in v["functions"] if f["name"] == "cad")
        self.assertEqual((cad["needs"], cad["missing"], cad["on"]), (["docker", "browser", "cad"], ["cad"], True))
        self.assertTrue(all("extra" not in s for s in v["software"]))
        self.assertIsNone(next(f for f in v["functions"] if f["name"] == "listen")["on"])


class Endpoint(common.Env):
    auth = '"off"'

    def setUp(self):
        super().setUp()
        self.base = self.inproc_gateway()
        self.lib, self.log = library(here=("browser",))
        self.gw.library = self.lib

    def call(self, body=None):
        code, _, out = self.req(self.base + "/api/tools/library", body)
        return code, out

    def away(self, on=False):
        """As if the request came from another device."""
        p = mock.patch.object(self.servers[-1].RequestHandlerClass, "local_trusted", lambda s: on)
        p.start()
        self.addCleanup(p.stop)

    def test_look_install_and_switch(self):
        code, v = self.call()
        self.assertEqual((code, len(v["software"])), (200, len(software.SOFTWARE)))
        code, v = self.call({"action": "install", "names": ["cad"]})
        self.assertEqual(code, 200)
        finished(self.lib)
        self.assertEqual(self.log, ["cad"])
        for on in (False, True):
            code, v = self.call({"action": "switch", "function": "cad", "on": on})
            self.assertEqual((code, next(f for f in v["functions"] if f["name"] == "cad")["on"]), (200, on))

    def test_refusals(self):
        for body in ({"action": "install", "names": ["nope"]}, {"action": "install", "names": []}, {"action": "switch", "function": "media", "on": True},
                     {"action": "switch", "function": "cad", "on": "yes"}, {"action": "nope"}):
            self.assertEqual(self.call(body)[0], 400, body)
        self.assertEqual(self.log, [])

    def test_from_another_device(self):
        self.away()
        self.assertEqual(self.call({"action": "install", "names": ["listen"]})[0], 403)
        self.assertEqual(self.call({"action": "switch", "function": "cad", "on": True})[0], 403)
        self.assertEqual(self.call({"action": "switch", "function": "cad", "on": False})[0], 200)
        self.assertEqual(self.log, [])


class SameNames(unittest.TestCase):
    def test_the_setup_window_offers_what_the_library_knows(self):
        text = (ROOT / "installer" / "setup-gui.ps1").read_text(encoding="utf-8-sig")
        offered = set(re.findall(r"Add-Extra '([a-z_]+)'", text))
        self.assertEqual(offered, set(software.SOFTWARE) - {"docker"})


if __name__ == "__main__":
    unittest.main()
