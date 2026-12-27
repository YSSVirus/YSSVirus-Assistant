"""Shared set-up for the tests: a temporary config, the stand-in llama-server, and helpers.

Everything runs against tests/fake_llama_server.py: no model, no GPU, no internet.
"""
import importlib.util
import io
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
sys.path.insert(0, str(PROJECT))

spec = importlib.util.spec_from_file_location("aictl", PROJECT / "aictl.py")
aictl = importlib.util.module_from_spec(spec)
sys.modules["aictl"] = aictl   # as in the app: `import aictl` anywhere gives this same one
spec.loader.exec_module(aictl)
import gateway  # noqa: E402

EMPTY = b"GGUF" + (3).to_bytes(4, "little") + bytes(16)  # version 3, no tensors, no values: the smallest real model file


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


CONFIG = """
[server]
host = "127.0.0.1"
port = {gw_port}
history = {history}
data_dir = "{tmp}/data"
require_token = {require_token}
auth = {auth}
max_upload_mb = {max_upload_mb}

[client]
server = "{client}"

[engine]
runtime = "native"
engine_port = {engine_port}
models_dir = "{tmp}/models"
adapters_dir = "{tmp}/adapters"
default_profile = "chat"
server_binary = "{server}"

[models.big]
repo = "org/Big-GGUF"
quant = "Q4_K_M"
context = 4096
cpu_moe = true
mmproj = "F16"

[models.small]
repo = "org/Small-GGUF"
quant = "Q4_K_M"

[profiles.chat]
model = "big"
system = "be nice"
loras = []

[profiles.tuned]
model = "small"
loras = [{{ file = "style.gguf", scale = 0.5 }}]
"""


class Env(unittest.TestCase):
    """Temp project state + config; subclasses can override the config knobs below."""
    history = "true"
    require_token = '"auto"'
    auth = '"token"'  # the original single-password mode; accounts are tested in test_accounts.py
    max_upload_mb = 25
    client = "local"
    token = ""
    fake_env: dict = {}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.gw_port, self.engine_port = free_port(), free_port()
        self.cfg_path = self.tmp / "config.toml"
        self.write_config()
        for repo, files in {"org__Big-GGUF": ["Big-Q4_K_M.gguf", "mmproj-F16.gguf"],
                            "org__Small-GGUF": ["Small-Q4_K_M.gguf"]}.items():
            d = self.tmp / "models" / repo
            d.mkdir(parents=True)
            for f in files:
                (d / f).write_bytes(EMPTY)
        (self.tmp / "adapters").mkdir()
        (self.tmp / "adapters" / "style.gguf").write_bytes(b"GGUF")
        self.fake_log = self.tmp / "fake.log"
        env = {"FAKE_LOG": str(self.fake_log), "AI_TOKEN": self.token, **self.fake_env}
        self.patches = [mock.patch.object(aictl, "RUN", self.tmp / ".run"),
                        mock.patch.object(aictl, "STATE", self.tmp / ".run" / "state.json"),
                        mock.patch.object(aictl, "ENV_FILE", self.tmp / ".env"),
                        mock.patch.dict(os.environ, env)]
        for p in self.patches:
            p.start()
        self.cfg = aictl.load_config(self.cfg_path)
        self.servers = []

    def write_config(self, **over):
        knobs = dict(gw_port=self.gw_port, engine_port=self.engine_port, tmp=self.tmp.as_posix(),
                     server=(HERE / "fake_llama_server.py").as_posix(), history=self.history,
                     require_token=self.require_token, auth=self.auth, max_upload_mb=self.max_upload_mb, client=self.client)
        knobs.update(over)
        self.cfg_path.write_text(CONFIG.format(**knobs))

    def tearDown(self):
        for srv in self.servers:
            srv.shutdown()
            srv.server_close()
        with redirect_stdout(io.StringIO()):
            aictl.stop_gateway()
            aictl.stop_engine(self.cfg)
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers -----------------------------------------------------------

    def quiet(self, fn, *a, **kw):
        buf = io.StringIO()
        with redirect_stdout(buf):
            fn(*a, **kw)
        return buf.getvalue()

    def start_engine(self, prof="chat"):
        self.quiet(aictl.ensure_engine, self.cfg, prof)

    def inproc_gateway(self, cfg=None):
        """Run the gateway in this process (fast); returns its base URL."""
        srv, gw = gateway.make_server(aictl, cfg or self.cfg)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.servers.append(srv)
        self.gw = gw
        return f"http://127.0.0.1:{srv.server_address[1]}"

    def req(self, url, body=None, method=None, headers=None, raw=False):
        """(status, headers, parsed-or-raw body) without raising on HTTP errors."""
        data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
        r = urllib.request.Request(url, data=data, method=method,
                                   headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(r, timeout=20) as resp:
                out, code, hdrs = resp.read(), resp.status, resp.headers
        except urllib.error.HTTPError as e:
            out, code, hdrs = e.read(), e.code, e.headers
        if raw:
            return code, hdrs, out
        try:
            return code, hdrs, json.loads(out) if out else None
        except ValueError:
            return code, hdrs, out

    def fake_events(self):
        if not self.fake_log.exists():
            return []
        return [json.loads(line) for line in self.fake_log.read_text().splitlines() if line.strip()]
