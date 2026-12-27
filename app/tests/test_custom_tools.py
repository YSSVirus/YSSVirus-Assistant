"""Settings → Tools: hand-made tools and per-tool settings for the built-in ones (custom_tools.py, tools.py,
/api/tools/custom). Values the model sends must never become part of a script's text; every limit of the
built-in tools (approval, whole-PC access for commands, public-only web, protected files) still holds."""
import http.server
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from common import Env

import custom_tools as ct
import tools
import websearch

LAN = {"Host": "192.168.1.50:8080"}
IS_WIN = tools.IS_WIN
SHELL = "powershell" if IS_WIN else "bash"
EVIL = "$(echo PWNED); `echo PWNED`; \"; echo PWNED; '; echo PWNED #"


def cmd_tool(**over):
    t = {"name": "my_echo", "label": "Echo", "description": "Echo some text back", "kind": "command",
         "shell": SHELL, "script": ('Write-Output "got:{text}"' if IS_WIN else 'echo "got:{text}"'),
         "inputs": [{"name": "text", "type": "string", "description": "what to echo"}]}
    t.update(over)
    return t


class Validation(unittest.TestCase):
    def test_names_kinds_inputs(self):
        ok = ct.validate(cmd_tool())
        self.assertEqual((ok["name"], ok["enabled"], ok["timeout_seconds"]), ("my_echo", True, 120))
        bad = [({"name": "echo"}, "start with my_"), ({"name": "my_Echo"}, "start with my_"), ({"name": "my_"}, "start with my_"),
               ({"kind": "magic"}, "kind must be"), ({"description": ""}, "description is needed"),
               ({"inputs": [{"name": "Bad"}]}, "each input needs a name"), ({"inputs": [{"name": "a"}, {"name": "a"}]}, "two inputs"),
               ({"inputs": [{"name": "a", "type": "object"}]}, "type must be"), ({"script": 'echo {nope}'}, "aren't inputs"),
               ({"script": ""}, "script is needed"), ({"shell": "cmd"}, "powershell or bash"),
               ({"timeout_seconds": 9999}, "timeout"), ({"inputs": [{"name": f"i{n}"} for n in range(13)]}, "at most 12"),
               ({"label": "two\nlines"}, "one line"), ({"script": "x\x00"}, "null")]
        for over, msg in bad:
            with self.subTest(over=over), self.assertRaisesRegex(ct.CustomError, msg):
                ct.validate(cmd_tool(**over))
        with self.assertRaisesRegex(ct.CustomError, "built-in"):
            ct.validate(cmd_tool(name="my_x"), builtin_names={"my_x"})

    def test_web_rules(self):
        base = {"name": "my_get", "description": "d", "kind": "web", "url": "https://api.example.com/q?s={term}",
                "inputs": [{"name": "term"}]}
        self.assertEqual(ct.validate(base)["method"], "GET")
        for over, msg in [({"url": "https://{term}.example.com/"}, "never in the host"), ({"url": "ftp://x/{term}"}, "http"),
                          ({"url": "https://user:pw@x.com/{term}"}, "headers"), ({"method": "DELETE"}, "GET or POST"),
                          ({"body": {"a": 1}}, "GET request has no body"), ({"headers": {"Host": "x"}}, "isn't allowed"),
                          ({"headers": {"X-A": "a\nb"}}, "one line"), ({"url": "https://x.com/{other}"}, "aren't inputs"),
                          ({"method": "POST", "body": {"q": "{missing}"}}, "aren't inputs")]:
            with self.subTest(over=over), self.assertRaisesRegex(ct.CustomError, msg):
                ct.validate({**base, **over})

    def test_sandbox_and_instruction(self):
        s = ct.validate({"name": "my_py", "description": "d", "kind": "sandbox", "language": "python", "code": "print({n})",
                         "inputs": [{"name": "n", "type": "integer"}]})
        self.assertEqual((s["os"], s["network"]), ("linux", False))
        with self.assertRaisesRegex(ct.CustomError, "windows sandbox tools use"):
            ct.validate({**s, "os": "windows", "language": "cmd"})
        i = ct.validate({"name": "my_style", "description": "How I like reports", "kind": "instruction", "text": "Short."})
        self.assertFalse(ct.needs_approval(i))

    def test_approval_by_kind(self):
        self.assertTrue(ct.needs_approval(ct.validate(cmd_tool())))
        web = {"name": "my_w", "description": "d", "kind": "web", "url": "https://x.com/"}
        self.assertFalse(ct.needs_approval(ct.validate(web)))
        self.assertTrue(ct.needs_approval(ct.validate({**web, "method": "POST"})))
        self.assertTrue(ct.needs_approval(ct.validate({**web, "home_network": True})))
        sb = {"name": "my_s", "description": "d", "kind": "sandbox", "code": "true"}
        self.assertFalse(ct.needs_approval(ct.validate(sb)))
        self.assertTrue(ct.needs_approval(ct.validate({**sb, "network": True})))

    def test_check_args(self):
        t = ct.validate({"name": "my_t", "description": "d", "kind": "instruction", "text": "x",
                         "inputs": [{"name": "n", "type": "integer"}, {"name": "f", "type": "number", "required": False},
                                    {"name": "b", "type": "boolean", "required": False}, {"name": "s", "required": False}]})
        self.assertEqual(ct.check_args(t, {"n": "5", "f": "1.5", "b": "true", "s": 7}), {"n": 5, "f": 1.5, "b": True, "s": "7"})
        for args, msg in [({}, "n is needed"), ({"n": "x"}, "n must be a integer"), ({"n": True}, "integer"),
                          ({"n": 1, "zzz": 1}, "unknown inputs"), ({"n": 1, "s": "a" * 10001}, "too long"),
                          ({"n": 1, "f": "nan"}, "number"), ({"n": 1, "s": {"a": 1}}, "string"), ("nope", "object")]:
            with self.subTest(args=args), self.assertRaisesRegex(ct.CustomError, msg):
                ct.check_args(t, args)


class Store(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_save_rename_trash_restore(self):
        ct.save(self.d, cmd_tool())
        with self.assertRaisesRegex(ct.CustomError, "already exists"):
            ct.save(self.d, cmd_tool())
        ct.save(self.d, cmd_tool(name="my_other"))
        t = ct.save(self.d, cmd_tool(name="my_echo2", label="Echo two"), old_name="my_echo")
        self.assertEqual([x["name"] for x in ct.load(self.d)], ["my_echo2", "my_other"])
        self.assertIn("created", t)
        with self.assertRaisesRegex(ct.CustomError, "already exists"):
            ct.save(self.d, cmd_tool(name="my_other"), old_name="my_echo2")
        ct.remove(self.d, "my_other")
        self.assertEqual([x["name"] for x in ct.load(self.d)], ["my_echo2"])
        self.assertEqual([x["name"] for x in ct.trash(self.d)], ["my_other"])
        ct.restore(self.d, "my_other")
        self.assertEqual(sorted(x["name"] for x in ct.load(self.d)), ["my_echo2", "my_other"])
        self.assertTrue(ct.trash(self.d)[0]["restored"])  # history kept
        with self.assertRaisesRegex(ct.CustomError, "already exists"):
            ct.restore(self.d, "my_other")
        with self.assertRaisesRegex(ct.CustomError, "isn't in the deleted"):
            ct.restore(self.d, "my_never")

    def test_broken_entries_and_file_are_skipped(self):
        ct.tools_file(self.d).write_text(json.dumps({"tools": [cmd_tool(), {"name": "evil", "kind": "command"}]}), encoding="utf-8")
        self.assertEqual([x["name"] for x in ct.load(self.d)], ["my_echo"])
        ct.tools_file(self.d).write_text("{not json", encoding="utf-8")
        self.assertEqual(ct.load(self.d), [])

    def test_export_import_never_overwrites(self):
        ct.save(self.d, cmd_tool())
        exp = ct.export(self.d)
        other = Path(tempfile.mkdtemp())
        try:
            ct.save(other, cmd_tool(label="Mine"))
            r = ct.import_(other, {**exp, "tools": exp["tools"] + [cmd_tool(name="my_new"), {"name": "bad"}]})
            self.assertEqual(r["added"], ["my_new"])
            self.assertEqual(len(r["skipped"]), 1)
            self.assertEqual(len(r["invalid"]), 1)
            self.assertEqual(ct.get(other, "my_echo")["label"], "Mine")
            with self.assertRaisesRegex(ct.CustomError, "isn't an export"):
                ct.import_(other, [1, 2])
        finally:
            shutil.rmtree(other, ignore_errors=True)

    def test_builtin_settings(self):
        ct.set_builtin(self.d, "read_file", tools.SPECS, enabled=False)
        ct.set_builtin(self.d, "list_dir", tools.SPECS, description="Look in a folder.")
        self.assertEqual(ct.builtin_settings(self.d), {"read_file": {"enabled": False}, "list_dir": {"description": "Look in a folder."}})
        ct.set_builtin(self.d, "read_file", tools.SPECS, enabled=True)
        ct.set_builtin(self.d, "list_dir", tools.SPECS, description="")
        self.assertEqual(ct.builtin_settings(self.d), {})
        with self.assertRaisesRegex(ct.CustomError, "no built-in"):
            ct.set_builtin(self.d, "my_echo", tools.SPECS, enabled=False)


class OnCall(unittest.TestCase):
    def test_nothing_is_taken_away(self):
        import gcal, gmail, schedule
        every = set(tools.SPECS) | set(gcal.TOOLS) | set(gmail.TOOLS) | set(schedule.TOOLS)
        self.assertEqual([n for n in tools.ON_CALL if n not in every], [])
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        with mock.patch.object(tools, "DATA_DIR", d):
            before = tools.definitions(None)
            after = tools.on_call(before)
            self.assertEqual([{k: v for k, v in t.items() if k != "x_call"} for t in after], before)  # only marked
            marked = {t["function"]["name"] for t in after if t.get("x_call")}
            self.assertIn("download_file", marked)
            self.assertFalse(marked & {"read_file", "edit_file", "run_sandboxed", "search_files", "web_search"})
            ct.set_builtin(d, "download_file", tools.ON_CALL, described=True)
            ct.set_builtin(d, "gmail_send", tools.ON_CALL, described=True)
            self.assertEqual(ct.builtin_settings(d)["gmail_send"], {"described": True})
            self.assertFalse(next(t for t in tools.on_call(before) if t["function"]["name"] == "download_file").get("x_call"))
            ct.set_builtin(d, "download_file", tools.ON_CALL, described=False)
            self.assertNotIn("download_file", ct.builtin_settings(d))
            with self.assertRaises(ct.CustomError):
                ct.set_builtin(d, "read_file", tools.ON_CALL, described=True)


class Definitions(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.old = tools.DATA_DIR
        tools.DATA_DIR = self.d

    def tearDown(self):
        tools.DATA_DIR = self.old
        shutil.rmtree(self.d, ignore_errors=True)

    def names(self, scope=tools.EVERYWHERE):
        return [t["function"]["name"] for t in tools.definitions(scope)]

    def test_custom_tools_join_the_list_and_switches_apply(self):
        ct.save(self.d, cmd_tool())
        ct.save(self.d, {"name": "my_note", "description": "A stored how-to", "kind": "instruction", "text": "Be brief."})
        defs = {t["function"]["name"]: t for t in tools.definitions(tools.EVERYWHERE)}
        self.assertEqual(defs["my_echo"]["x_custom"], {"label": "Echo", "kind": "command"})
        self.assertTrue(defs["my_echo"]["x_risky"])
        self.assertFalse(defs["my_note"]["x_risky"])
        self.assertEqual(defs["my_echo"]["function"]["parameters"]["required"], ["text"])
        # commands need the whole PC, like the built-in shell tool
        self.assertNotIn("my_echo", self.names(tools.Scope(folders=[str(self.d)])))
        self.assertIn("my_note", self.names(tools.Scope(folders=[str(self.d)])))
        ct.set_enabled(self.d, "my_note", False)
        self.assertNotIn("my_note", self.names())
        self.assertIn("switched off", tools.run("my_note", {}, data_dir=self.d)["output"])
        ct.set_builtin(self.d, "read_file", tools.SPECS, enabled=False)
        ct.set_builtin(self.d, "list_dir", tools.SPECS, description="CUSTOM TEXT")
        self.assertNotIn("read_file", self.names())
        self.assertIn("switched off", tools.run("read_file", {"path": str(self.d)}, data_dir=self.d)["output"])
        self.assertEqual(next(t for t in tools.definitions(None) if t["function"]["name"] == "list_dir")["function"]["description"],
                         "CUSTOM TEXT")
        self.assertNotEqual(tools.SPECS["list_dir"][1]["function"]["description"], "CUSTOM TEXT")  # the original is untouched
        self.assertTrue(tools.known("my_echo"))
        self.assertFalse(tools.known("my_nothing"))
        self.assertTrue(tools.is_risky("my_nothing"))  # unknown = risky

    def test_web_tools_follow_the_web_switch(self):
        ct.save(self.d, {"name": "my_w", "description": "d", "kind": "web", "url": "https://x.com/"})
        ct.save(self.d, {"name": "my_lan", "description": "d", "kind": "web", "url": "http://192.168.1.9/", "home_network": True})
        with mock.patch.object(tools, "WEB_ON", False):
            self.assertNotIn("my_w", self.names())
            self.assertIn("my_lan", self.names())  # a home-network tool isn't the internet
        self.assertTrue(next(t for t in tools.definitions(None) if t["function"]["name"] == "my_w")["x_net"])

    def test_always_rule_can_name_a_custom_tool(self):
        ct.save(self.d, cmd_tool())
        a = tools.set_access(self.d, "p", add_rule={"tool": "my_echo", "args": None})
        self.assertEqual(a["always"][0]["tool"], "my_echo")
        with self.assertRaisesRegex(tools.ToolError, "no such tool"):
            tools.set_access(self.d, "p", add_rule={"tool": "my_ghost", "args": None})


class Running(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.old = tools.DATA_DIR
        tools.DATA_DIR = self.d

    def tearDown(self):
        tools.DATA_DIR = self.old
        shutil.rmtree(self.d, ignore_errors=True)

    def test_command_values_go_by_environment_never_into_the_script(self):
        ct.save(self.d, cmd_tool())
        seen = {}
        real = tools.run_shell

        def spy(command, cwd="", timeout_seconds=120, run_id="", env=None):
            seen.update(command=command, env=env)
            return real(command, cwd, timeout_seconds, run_id, env=env)

        with mock.patch.object(tools, "run_shell", side_effect=spy):
            res = tools.run("my_echo", {"text": EVIL}, data_dir=self.d)
        self.assertTrue(res["ok"], res)
        self.assertNotIn("PWNED", seen["command"])  # the script text never holds the value
        self.assertEqual(seen["env"], {"YSS_IN_TEXT": EVIL})
        self.assertEqual(res["output"].strip(), "got:" + EVIL)  # printed literally, nothing ran
        self.assertNotIn("\nPWNED", "\n" + res["output"])

    def test_command_needs_whole_pc_and_not_admin(self):
        ct.save(self.d, cmd_tool())
        res = tools.run("my_echo", {"text": "x"}, data_dir=self.d, scope=tools.Scope(folders=[str(self.d)]))
        self.assertIn("whole PC", res["output"])
        with mock.patch.object(tools, "is_elevated", return_value=True):
            self.assertIn("administrator", tools.run("my_echo", {"text": "x"}, data_dir=self.d)["output"])
        self.assertIn("text is needed", tools.run("my_echo", {}, data_dir=self.d)["output"])

    def test_command_exit_code(self):
        ct.save(self.d, cmd_tool(name="my_fail", script="exit 3", inputs=[]))
        res = tools.run("my_fail", {}, data_dir=self.d)
        self.assertEqual((res["ok"], res["exit_code"]), (False, 3))

    def test_risk_sees_the_values(self):
        ct.save(self.d, cmd_tool())
        self.assertEqual(tools.assess("my_echo", {"text": "hello"})["risk"], "medium")
        r = tools.assess("my_echo", {"text": "x; format-volume -DriveLetter C"})
        self.assertEqual(r["risk"], "high")
        self.assertIn('runs your own command tool "Echo"', r["reasons"][0])
        self.assertTrue(tools.needs_approval("my_echo", {}))

    def test_instruction(self):
        ct.save(self.d, {"name": "my_style", "description": "d", "kind": "instruction", "text": "Write short reports."})
        self.assertEqual(tools.run("my_style", {}, data_dir=self.d), {"ok": True, "output": "Write short reports.", "truncated": False})
        self.assertEqual(tools.assess("my_style", {})["risk"], "low")

    def test_sandbox_quoting_survives_hostile_values(self):
        """The variables set at the top of a sandbox script hold exactly the value, in every language."""
        mk = lambda lang, code, osn="linux": ct.validate({  # noqa: E731
            "name": "my_s", "description": "d", "kind": "sandbox", "os": osn, "language": lang, "code": code,
            "inputs": [{"name": "v"}, {"name": "n", "type": "integer"}, {"name": "b", "type": "boolean"}]})
        vals = {"v": EVIL + "\nline2 \\ é", "n": 42, "b": True}
        py = ct.sandbox_code(mk("python", "import json; print(json.dumps([{v}, {n}, {b}]))"), vals)
        out = subprocess.run([sys.executable, "-c", py], capture_output=True, text=True, encoding="utf-8").stdout
        self.assertEqual(json.loads(out), [vals["v"], 42, True])
        if IS_WIN:
            ps = ct.sandbox_code(mk("powershell", "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                                    "ConvertTo-Json -Compress @({v}, {n}, {b})", "windows"), vals)
            out = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps], capture_output=True).stdout.decode("utf-8")
            self.assertEqual(json.loads(out), [vals["v"], 42, True])
        bash = next((b for b in (r"C:\Program Files\Git\bin\bash.exe",) if Path(b).exists()), None) if IS_WIN \
            else shutil.which("bash")
        if not bash:
            self.skipTest("no bash here to check the bash quoting with (Git for Windows' bash on Windows)")
        sh = ct.sandbox_code(mk("bash", 'printf "%s|%s|%s" {v} {n} {b}'), vals)
        out = subprocess.run([bash, "-c", sh], capture_output=True).stdout.decode("utf-8")
        self.assertEqual(out, f"{vals['v']}|42|true")

    def test_sandbox_run_passes_code_and_network(self):
        ct.save(self.d, {"name": "my_s", "description": "d", "kind": "sandbox", "language": "python", "code": "print({x})",
                         "network": True, "inputs": [{"name": "x"}]})
        with mock.patch.object(tools, "run_sandboxed", return_value=("ok", 0)) as rs:
            res = tools.run("my_s", {"x": "hi"}, data_dir=self.d)
        self.assertTrue(res["ok"])
        args = rs.call_args.args[0]
        self.assertEqual((args["network"], args["language"]), (True, "python"))
        self.assertTrue(args["code"].startswith("x = 'hi'\n"))
        self.assertTrue(tools.needs_approval("my_s", {}))


class Web(unittest.TestCase):
    """Web tools against a local test server (public_only is mocked open for that; its own checks are tested too)."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.old = tools.DATA_DIR
        tools.DATA_DIR = self.d
        self.hits = []
        hits = self.hits

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                hits.append(("GET", self.path, dict(self.headers), b""))
                if self.path.startswith("/jump"):
                    self.send_response(302)
                    self.send_header("Location", "http://elsewhere.invalid/x")
                    self.end_headers()
                    return
                body = json.dumps({"ok": True}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                hits.append(("POST", self.path, dict(self.headers), self.rfile.read(n)))
                self.send_response(500)
                self.send_header("Content-Length", "4")
                self.end_headers()
                self.wfile.write(b"oops")

        self.srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        tools.DATA_DIR = self.old
        shutil.rmtree(self.d, ignore_errors=True)

    def test_get_encodes_values_and_post_keeps_types(self):
        ct.save(self.d, {"name": "my_get", "description": "d", "kind": "web", "url": self.base + "/s?q={q}",
                         "headers": {"X-Key": "k1"}, "inputs": [{"name": "q"}]})
        ct.save(self.d, {"name": "my_post", "description": "d", "kind": "web", "method": "POST", "url": self.base + "/p",
                         "body": {"n": "{n}", "msg": "hi {q}", "list": ["{q}"]},
                         "inputs": [{"name": "q"}, {"name": "n", "type": "integer"}]})
        with mock.patch.object(websearch, "public_only"):
            res = tools.run("my_get", {"q": "a&b=c/d e"}, data_dir=self.d)
            self.assertTrue(res["ok"], res)
            self.assertIn('"ok": true', res["output"])
            self.assertEqual(self.hits[-1][1], "/s?q=a%26b%3Dc%2Fd%20e")
            self.assertEqual(self.hits[-1][2]["X-Key"], "k1")
            res = tools.run("my_post", {"q": "x", "n": 3}, data_dir=self.d)
        self.assertIn("HTTP 500", res["output"])
        self.assertEqual(json.loads(self.hits[-1][3]), {"n": 3, "msg": "hi x", "list": ["x"]})

    def test_this_pc_is_never_reachable(self):
        ct.save(self.d, {"name": "my_get", "description": "d", "kind": "web", "url": self.base + "/s"})
        ct.save(self.d, {"name": "my_lan", "description": "d", "kind": "web", "url": self.base + "/s", "home_network": True})
        for name in ("my_get", "my_lan"):  # 127.0.0.1 is the assistant itself: never, also not as "home network"
            with self.subTest(name=name):
                res = tools.run(name, {}, data_dir=self.d)
                self.assertFalse(res["ok"])
                self.assertIn("this PC or a home-network/local address", res["output"])
        self.assertEqual(self.hits, [])

    def test_home_network_tool_stays_on_its_host(self):
        ct.save(self.d, {"name": "my_lan", "description": "d", "kind": "web", "url": self.base + "/jump", "home_network": True})
        with mock.patch.object(websearch, "public_only"):
            res = tools.run("my_lan", {}, data_dir=self.d)
        self.assertFalse(res["ok"])
        self.assertIn("may only reach 127.0.0.1", res["output"])  # the redirect to another host was refused

    def test_public_redirect_is_checked_again(self):
        ct.save(self.d, {"name": "my_get", "description": "d", "kind": "web", "url": self.base + "/jump"})
        calls = []

        def check(url, allow_private=False):
            calls.append(url)
            if "elsewhere" in url:
                raise websearch.WebError("elsewhere is a home-network/local address")
        with mock.patch.object(websearch, "public_only", side_effect=check):
            res = tools.run("my_get", {}, data_dir=self.d)
        self.assertFalse(res["ok"])
        self.assertEqual(calls, [self.base + "/jump", "http://elsewhere.invalid/x"])


class Api(Env):
    auth = '"accounts"'

    def setUp(self):
        super().setUp()
        self.url = self.inproc_gateway()
        self.req(self.url + "/api/account", {"action": "setup", "username": "owner1", "password": "owner-password"})
        self.req(self.url + "/api/tools/access", {"mode": "everywhere"})

    def login(self, name, pw):
        st, hdrs, _ = self.req(self.url + "/api/login", {"username": name, "password": pw}, headers=LAN)
        self.assertEqual(st, 200)
        return {**LAN, "Cookie": hdrs["Set-Cookie"].split(";")[0]}

    def post(self, body, headers=None):
        return self.req(self.url + "/api/tools/custom", body, headers=headers)

    def run_tool(self, body, headers=None):
        return self.req(self.url + "/api/tools/run", body, headers=headers)

    def test_make_use_and_approval_enforced(self):
        code, _, r = self.post({"action": "save", "tool": cmd_tool()})
        self.assertEqual(code, 200, r)
        self.assertEqual([t["name"] for t in r["custom"]], ["my_echo"])
        info = self.req(self.url + "/api/tools")[2]
        self.assertIn("my_echo", [t["function"]["name"] for t in info["tools"]])
        code, _, r = self.run_tool({"name": "my_echo", "args": {"text": "hi"}})
        self.assertEqual((code, r["error"]["code"]), (403, "needs_approval"))  # the server asks, not just the app
        chk = self.req(self.url + "/api/tools/check", {"name": "my_echo", "args": {"text": "hi"}})[2]
        self.assertTrue(chk["ask"])
        code, _, r = self.run_tool({"name": "my_echo", "args": {"text": "hi"}, "approved": True})
        self.assertEqual(code, 200, r)
        self.assertEqual(r["output"].strip(), "got:hi")
        code, _, r = self.run_tool({"name": "my_echo", "args": {"text": "x; Format-Volume -DriveLetter C"}, "approved": True})
        self.assertEqual((code, r["error"]["code"]), (403, "needs_approval_high"))  # high risk needs its own Allow
        log = self.req(self.url + "/api/logs/activity?kind=access")[2]["entries"]
        self.assertEqual((log[0]["action"], log[0]["details"]), ("save", {"name": "my_echo", "kind": "command"}))
        self.assertNotIn("Write-Output", json.dumps(log))  # scripts aren't copied into the log

    def test_never_ask_toggle(self):
        self.post({"action": "save", "tool": cmd_tool()})
        r = self.post({"action": "always", "name": "my_echo", "on": True})[2]
        self.assertTrue(next(t for t in r["custom"] if t["name"] == "my_echo")["always"])
        self.assertEqual(self.run_tool({"name": "my_echo", "args": {"text": "hi"}})[0], 200)  # no Allow needed now
        # high risk still asks, whatever is saved
        self.assertEqual(self.run_tool({"name": "my_echo", "args": {"text": "x; Format-Volume -DriveLetter C"}})[0], 403)
        h = self.login("owner1", "owner-password")
        self.assertEqual(self.post({"action": "always", "name": "my_echo", "on": True}, h)[2]["error"]["code"], "local_only")
        self.assertEqual(self.post({"action": "always", "name": "my_echo", "on": False}, h)[0], 200)  # taking away: anywhere
        self.assertEqual(self.run_tool({"name": "my_echo", "args": {"text": "hi"}})[0], 403)
        self.req(self.url + "/api/tools/access", {"prompt_mode": "strict"})
        self.assertEqual(self.post({"action": "always", "name": "my_echo", "on": True})[2]["error"]["code"], "strict")
        self.assertEqual(self.post({"action": "always", "name": "my_ghost", "on": True})[0], 400)

    def test_rename_and_delete_drop_never_ask(self):
        self.post({"action": "save", "tool": cmd_tool()})
        self.post({"action": "always", "name": "my_echo", "on": True})
        self.post({"action": "save", "old_name": "my_echo", "tool": cmd_tool(name="my_echo2")})
        self.assertEqual(tools.access_for(self.gw.data_dir, "owner1")["always"], [])
        self.post({"action": "always", "name": "my_echo2", "on": True})
        self.assertEqual(self.post({"action": "delete", "name": "my_echo2"})[0], 200)
        self.assertEqual(tools.access_for(self.gw.data_dir, "owner1")["always"], [])
        r = self.post({"action": "restore", "name": "my_echo2"})[2]
        self.assertEqual([t["name"] for t in r["custom"]], ["my_echo2"])
        self.assertFalse(r["custom"][0]["always"])  # a restored tool asks again

    def test_who_may_change_what(self):
        self.post({"action": "save", "tool": cmd_tool()})
        h = self.login("owner1", "owner-password")
        self.assertEqual(self.post({"action": "save", "tool": cmd_tool(name="my_x")}, h)[2]["error"]["code"], "local_only")
        self.assertEqual(self.post({"action": "enable", "name": "my_echo", "enabled": True}, h)[0], 403)
        self.assertEqual(self.post({"action": "builtin", "name": "list_dir", "description": "x"}, h)[0], 403)
        self.assertEqual(self.post({"action": "restore", "name": "my_echo"}, h)[0], 403)
        # switching off and deleting work from any admin device
        self.assertEqual(self.post({"action": "builtin", "name": "read_file", "enabled": False}, h)[0], 200)
        self.assertEqual(self.post({"action": "enable", "name": "my_echo", "enabled": False}, h)[0], 200)
        self.assertEqual(self.post({"action": "delete", "name": "my_echo"}, h)[0], 200)
        # people who aren't admins see nothing
        self.req(self.url + "/api/users", {"action": "add", "username": "kid", "password": "kid-password", "role": "user"})
        kid = self.login("kid", "kid-password")
        self.assertEqual(self.req(self.url + "/api/tools/custom", headers=kid)[0], 403)
        self.assertEqual(self.post({"action": "delete", "name": "x"}, kid)[0], 403)
        self.assertEqual(self.req(self.url + "/api/tools/custom", headers=LAN)[0], 401)
        self.assertEqual(self.post({"action": "save", "tool": cmd_tool()}, {"Origin": "http://evil.example"})[0], 403)

    def test_builtin_page_and_switches(self):
        page = self.req(self.url + "/api/tools/custom")[2]
        names = [b["name"] for b in page["builtins"]]
        self.assertEqual(sorted(names), sorted(tools.SPECS))  # every built-in tool, each once
        self.assertTrue(page["can_edit"])
        self.post({"action": "builtin", "name": "read_file", "enabled": False})
        self.post({"action": "builtin", "name": "list_dir", "description": "Peek into a folder."})
        defs = {t["function"]["name"]: t for t in self.req(self.url + "/api/tools")[2]["tools"]}
        self.assertNotIn("read_file", defs)
        self.assertEqual(defs["list_dir"]["function"]["description"], "Peek into a folder.")
        self.assertIn("switched off", self.run_tool({"name": "read_file", "args": {"path": str(self.tmp)}})[2]["output"])
        self.assertEqual(self.post({"action": "builtin", "name": "nope", "enabled": False})[0], 400)
        self.assertEqual(self.post({"action": "frobnicate"})[0], 400)

    def test_export_import(self):
        self.post({"action": "save", "tool": cmd_tool()})
        code, hdrs, raw = self.req(self.url + "/api/tools/custom?export=1", raw=True)
        self.assertEqual(code, 200)
        self.assertIn("attachment", hdrs["Content-Disposition"])
        payload = json.loads(raw)
        payload["tools"].append(cmd_tool(name="my_two"))
        r = self.post({"action": "import", "payload": payload})[2]
        self.assertEqual(r["imported"]["added"], ["my_two"])
        self.assertEqual(len(r["imported"]["skipped"]), 1)

    def test_tool_files_are_protected_from_tools(self):
        self.post({"action": "save", "tool": cmd_tool()})
        f = self.gw.data_dir / "custom_tools.json"
        self.assertTrue(f.exists())
        self.assertTrue(tools.is_protected(f))
        r = self.run_tool({"name": "read_file", "args": {"path": str(f)}})[2]
        self.assertFalse(r["ok"])
        self.assertIn("belongs to the assistant itself", r["output"])
        r = self.req(self.url + "/api/tools/check", {"name": tools.SHELL, "args": {"command": "type custom_tools.json"}})[2]
        self.assertEqual(r["risk"], "high")  # a command naming it is flagged


if __name__ == "__main__":
    unittest.main()
