"""Browser tests: the web app against a live gateway and the stand-in engine (web_ui.e2e.js).

Skipped when Node.js or its Playwright package isn't installed. The stand-in proves the
plumbing (streaming, cancel, attachments, history, switching), not model quality or speed.
"""
import os
import shutil
import subprocess
import unittest

from common import HERE, Env

SCRIPT = HERE / "web_ui.e2e.js"


def node_playwright() -> bool:
    node = shutil.which("node")
    if not node:
        return False
    return subprocess.run([node, "-e", "require('playwright')"], capture_output=True).returncode == 0


@unittest.skipUnless(node_playwright(), "needs Node.js with the playwright package")
class WebUI(Env):
    fake_env = {"FAKE_DELAY": "0.03"}

    def run_suite(self, mode, arg):
        url = self.inproc_gateway()
        r = subprocess.run(["node", str(SCRIPT), mode, url, arg], capture_output=True, text=True, timeout=600,
                           env={**os.environ, **self.fake_env})
        self.assertEqual(r.returncode, 0, f"\n{r.stdout}\n{r.stderr[-3000:]}")

    def test_main(self):
        os.environ.update(self.fake_env)
        self.start_engine()
        self.run_suite("main", str(self.fake_log))


@unittest.skipUnless(node_playwright(), "needs Node.js with the playwright package")
class WebUILogin(Env):
    require_token = "true"
    token = "e2e-token-6f2b9c"

    def test_login(self):
        self.start_engine()
        url = self.inproc_gateway()
        r = subprocess.run(["node", str(SCRIPT), "login", url, self.token], capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, f"\n{r.stdout}\n{r.stderr[-3000:]}")


if __name__ == "__main__":
    unittest.main()
