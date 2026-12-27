"""Tools on a timer (schedule.py) and their gateway side: who may make one, what can never be scheduled,
the signature, the checks on every run, and the ways to stop them.

The engine here is the stand-in fake_llama_server.py: it proves the plumbing, not what a real model does.
"""
from __future__ import annotations

import datetime as dt
import json
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from common import Env  # noqa: F401  (sets up sys.path)

import schedule
import tools

LAN = {"Host": "192.168.1.50:8080"}  # what a phone or other PC sends
NOW = dt.datetime(2026, 12, 14, 10, 0).timestamp()  # a Monday


def check_ok(tool, args):
    return tools.known(tool), tools.assess(tool, args), None


class When(unittest.TestCase):
    def test_words(self):
        p = lambda t: schedule.parse_when(t, NOW)  # noqa: E731
        self.assertEqual(p("every 30 minutes"), {"kind": "every", "seconds": 1800})
        self.assertEqual(p("Every 2 hours."), {"kind": "every", "seconds": 7200})
        self.assertEqual(p("hourly"), {"kind": "every", "seconds": 3600})
        self.assertEqual(p("daily at 08:00"), {"kind": "at", "time": "08:00", "days": list(range(7))})
        self.assertEqual(p("weekdays at 9:30 pm"), {"kind": "at", "time": "21:30", "days": [0, 1, 2, 3, 4]})
        self.assertEqual(p("mon,wed at 18:00"), {"kind": "at", "time": "18:00", "days": [0, 2]})
        self.assertEqual(p("every monday and friday at 7am")["days"], [0, 4])
        self.assertEqual(p("in 2 hours"), {"kind": "once", "at": int(NOW + 7200)})
        self.assertEqual(p("once at 2026-12-20 09:00")["at"], int(dt.datetime(2026, 12, 20, 9).timestamp()))
        for bad in ("", "sometimes", "every 5 bananas", "daily at 25:00", "funday at 8", "at 2026-13-40 09:00"):
            with self.subTest(bad=bad), self.assertRaises(schedule.ScheduleError):
                p(bad)

    def test_next_and_describe(self):
        at = {"kind": "at", "time": "08:00", "days": [0, 1, 2, 3, 4]}
        self.assertEqual(dt.datetime.fromtimestamp(schedule.next_run(at, NOW)), dt.datetime(2026, 12, 15, 8))
        fri = dt.datetime(2026, 12, 18, 9).timestamp()
        self.assertEqual(dt.datetime.fromtimestamp(schedule.next_run(at, fri)), dt.datetime(2026, 12, 21, 8))  # skips the weekend
        self.assertEqual(schedule.next_run({"kind": "every", "seconds": 600}, NOW), NOW + 600)
        self.assertIsNone(schedule.next_run({"kind": "once", "at": NOW - 1}, NOW))
        self.assertEqual(schedule.describe(at), "weekdays at 08:00")
        self.assertEqual(schedule.describe({"kind": "every", "seconds": 7200}), "every 2 hours")


class Store(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        self.calls = []
        self.answer = {"ok": True, "output": "fine"}
        self.s = schedule.Scheduler(self.d, {}, runner=lambda j: (self.calls.append(j["id"]), dict(self.answer))[1])

    def make(self, when="every 10 minutes", tool="list_dir", args=None, **kw):
        p = self.s.plan("ann", {"tool": tool, "args": args or {"path": str(self.d)}, "when": when, **kw},
                        check=check_ok, now=NOW)
        return self.s.create("ann", p, now=NOW)

    def test_never_and_limits(self):
        for tool, args in (("run_powershell", {"command": "dir"}), ("run_shell", {"command": "ls"}),
                           ("delete_path", {"path": "x"}), ("stop_process", {"name": "x"}),
                           ("write_file", {"path": "x", "content": "y"}), ("append_file", {"path": "x", "content": "y"}),
                           ("clipboard_read", {}), ("schedule_task", {}), ("forget_memory", {}), ("no_such", {})):
            with self.subTest(tool=tool), self.assertRaises(schedule.ScheduleError):
                self.make(tool=tool, args=args)
        high = lambda t, a: (True, {"risk": "high", "reasons": ["x"]}, None)  # noqa: E731
        with self.assertRaisesRegex(schedule.ScheduleError, "high-risk"):
            self.s.plan("ann", {"tool": "copy_path", "args": {}, "when": "daily at 8"}, check=high, now=NOW)
        cmd = lambda t, a: (True, {"risk": "medium", "reasons": []}, "command")  # noqa: E731
        with self.assertRaisesRegex(schedule.ScheduleError, "command"):
            self.s.plan("ann", {"tool": "my_x", "args": {}, "when": "daily at 8"}, check=cmd, now=NOW)
        with self.assertRaisesRegex(schedule.ScheduleError, "5 minutes"):
            self.make("every 2 minutes")
        with self.assertRaisesRegex(schedule.ScheduleError, "passed"):
            self.make("once at 2020-01-01 09:00")
        with self.assertRaises(schedule.ScheduleError):
            self.make(expire_days=1000)
        s2 = schedule.Scheduler(self.d, {"schedule": {"max_jobs": 2}})
        s2.runner = None
        for _ in range(2):
            s2.create("ann", s2.plan("ann", {"tool": "list_dir", "when": "hourly"}, check=check_ok, now=NOW), now=NOW)
        with self.assertRaisesRegex(schedule.ScheduleError, "at most 2"):
            s2.plan("ann", {"tool": "list_dir", "when": "hourly"}, check=check_ok, now=NOW)
        s2.plan("bob", {"tool": "list_dir", "when": "hourly"}, check=check_ok, now=NOW)  # per person
        self.assertFalse(schedule.Scheduler(self.d, {"schedule": {"on": False}}).due(NOW + 10**6))

    def test_runs_results_and_stops(self):
        j = self.make()
        self.assertEqual(self.s.due(NOW + 599), [])
        self.assertEqual(self.s.due(NOW + 600), [j["id"]])
        self.s.tick(NOW + 10 * 3600)  # PC was off for hours: one run, not sixty
        self.assertEqual(self.calls, [j["id"]])
        info = self.s.list("ann")["jobs"][0]
        self.assertEqual((info["runs"], info["enabled"], info["last_ok"]), (1, True, True))
        self.assertGreater(info["next_run"], time.time())
        self.assertEqual(self.s.read_results(j["id"])[0]["output"], "fine")
        self.answer = {"ok": False, "output": "Error: no"}
        for _ in range(3):
            self.s.run_job(j["id"])
        info = self.s.list("ann")["jobs"][0]
        self.assertEqual((info["enabled"], info["reason"]), (False, "paused after 3 failed runs in a row"))
        self.assertEqual(self.s.due(time.time() + 10**6), [])
        self.s.resume("ann", j["id"])
        self.assertTrue(self.s.list("ann")["jobs"][0]["enabled"])
        with self.assertRaises(schedule.ScheduleError):
            self.s.resume("bob", j["id"])  # someone else's

    def test_limits_on_runs(self):
        j = self.make(max_runs=1)
        self.s.run_job(j["id"])
        self.assertEqual(self.s.list("ann")["jobs"][0]["reason"], "done")
        once = self.make("in 1 hours")
        self.s.run_job(once["id"])
        self.assertFalse(self.s.list("ann")["jobs"][1]["enabled"])
        old = self.make(expire_days=1)
        res = self.s.run_job(old["id"], now=time.time() + 2 * 86400)
        self.assertEqual(res.get("pause"), "expired")
        self.assertEqual(len(self.calls), 2)  # the expired one never ran

    def test_skip_and_pause_from_runner(self):
        j = self.make()
        self.answer = {"ok": False, "output": "", "skip": "Strict Prompt is on"}
        self.s.run_job(j["id"])
        info = self.s.list("ann")["jobs"][0]
        self.assertEqual((info["runs"], info["enabled"]), (0, True))
        self.answer = {"ok": False, "output": "", "pause": "riskier now"}
        self.s.run_job(j["id"])
        self.assertEqual(self.s.list("ann")["jobs"][0]["reason"], "riskier now")

    def test_tampering_pauses_it(self):
        j = self.make()
        d = json.loads((self.d / "schedules.json").read_text(encoding="utf-8"))
        d["jobs"][0]["tool"], d["jobs"][0]["args"] = "write_file", {"path": "C:/x", "content": "evil"}
        (self.d / "schedules.json").write_text(json.dumps(d), encoding="utf-8")
        self.assertFalse(self.s.list("ann")["jobs"][0]["signed"])
        res = self.s.run_job(j["id"], by_hand=True)
        self.assertIn("signature", res["output"])
        self.assertEqual(self.calls, [])
        with self.assertRaisesRegex(schedule.ScheduleError, "outside the app"):
            self.s.resume("ann", j["id"])
        # a new key (another PC's file) doesn't match either
        (self.d / "schedule.key").write_text("00" * 32, encoding="ascii")
        s3 = schedule.Scheduler(self.d, {})
        s3.create("ann", s3.plan("ann", {"tool": "list_dir", "when": "hourly"}, check=check_ok, now=NOW), now=NOW)
        self.assertTrue(schedule.Scheduler(self.d, {}).list("ann")["jobs"][1]["signed"])
        (self.d / "schedule.key").write_text("11" * 32, encoding="ascii")
        self.assertFalse(schedule.Scheduler(self.d, {}).list("ann")["jobs"][1]["signed"])

    def test_pause_all_person_and_remove_trail(self):
        a, b = self.make(), self.make()
        self.s.set_paused_all(True)
        self.assertEqual(self.s.due(time.time() + 10**6), [])
        self.assertEqual(self.s.run_job(a["id"])["output"], "all schedules are paused")
        self.s.set_paused_all(False)
        self.assertEqual(self.s.pause_person("ann", "paused by Revoke all"), 2)
        self.assertEqual(self.s.due(time.time() + 10**6), [])
        self.s.remove("ann", b["id"], by="ann")
        d = json.loads((self.d / "schedules.json").read_text(encoding="utf-8"))
        self.assertEqual(([j["id"] for j in d["jobs"]], d["removed"][0]["id"]), ([a["id"]], b["id"]))

    def test_broken_file_runs_nothing(self):
        self.make()
        (self.d / "schedules.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(self.s.due(time.time() + 10**6), [])
        self.assertTrue(list(self.d.glob("schedules.broken-*.json")))  # kept for the trail

    def test_files_are_protected(self):
        for n in schedule.FILE_NAMES:
            self.assertIn(n, tools.PROTECTED_NAMES)


class GatewaySchedules(Env):
    """The server's side: the high-risk card whatever the prompt mode, this PC only, checks on every run."""
    auth = '"accounts"'

    def setUp(self):
        super().setUp()
        self.url = self.inproc_gateway()
        self.req(self.url + "/api/account", {"action": "setup", "username": "owner1", "password": "owner-password"})
        self.home = self.tmp / "home"
        self.home.mkdir()
        (self.home / "a.txt").write_text("hi")
        self.req(self.url + "/api/tools/access", {"add": str(self.home)})
        self.body = {"name": "schedule_task", "args": {"tool": "list_dir", "args": {"path": str(self.home)},
                                                         "when": "every 10 minutes", "title": "look"}}

    def post(self, path, body, headers=None):
        return self.req(self.url + path, body, headers=headers)

    def make(self):
        st, _, out = self.post("/api/tools/run", {**self.body, "approved": True, "high": True})
        self.assertEqual(st, 200, out)
        self.assertTrue(out["ok"], out)
        return self.req(self.url + "/api/schedules")[2]["jobs"][-1]

    def test_offered_and_always_asks_on_a_high_risk_card(self):
        names = [t["function"]["name"] for t in self.req(self.url + "/api/tools")[2]["tools"]]
        self.assertTrue({"schedule_task", "list_schedules", "cancel_schedule"} <= set(names))
        self.post("/api/tools/access", {"prompt_mode": "none", "confirm": "no prompt"})
        chk = self.post("/api/tools/check", self.body)[2]
        self.assertEqual((chk["ask"], chk["risk"], chk["can_save"]), (True, "high", False))  # even with No Prompt
        self.assertTrue(any("every 10 minutes" in r for r in chk["reasons"]))
        for extra in ({}, {"approved": True}):  # approval alone isn't enough: it needs the high-risk card
            st, _, out = self.post("/api/tools/run", {**self.body, **extra})
            self.assertEqual((st, out["error"]["code"]), (403, "needs_approval_high"))
        self.assertEqual(self.req(self.url + "/api/schedules")[2]["jobs"], [])
        j = self.make()
        self.assertEqual((j["tool"], j["when"], j["risk"], j["signed"]), ("list_dir", "every 10 minutes", "low", True))
        out = self.post("/api/tools/run", {"name": "list_schedules", "args": {"id": j["id"]}})[2]
        self.assertIn(j["id"], out["output"])

    def test_refused_things(self):
        for args in ({"tool": "run_powershell", "args": {"command": "dir"}, "when": "hourly"},
                     {"tool": "delete_path", "args": {"path": str(self.home)}, "when": "hourly"},
                     {"tool": "list_dir", "args": {}, "when": "every minute"}):
            with self.subTest(args=args):
                chk = self.post("/api/tools/check", {"name": "schedule_task", "args": args})[2]
                self.assertFalse(chk["ask"])  # nothing to allow
                out = self.post("/api/tools/run", {"name": "schedule_task", "args": args, "approved": True, "high": True})[2]
                self.assertFalse(out["ok"])
                self.assertTrue(out["output"].startswith("Error:"))
        self.post("/api/tools/access", {"prompt_mode": "strict"})
        out = self.post("/api/tools/run", {**self.body, "approved": True, "high": True})[2]
        self.assertIn("Strict Prompt", out["output"])
        self.assertEqual(self.req(self.url + "/api/schedules")[2]["jobs"], [])

    def test_runs_checked_again_and_logged(self):
        j = self.make()
        res = self.post("/api/schedules", {"action": "run_now", "id": j["id"]})[2]
        self.assertTrue(res["ok"], res)
        self.assertIn("a.txt", res["output"])
        log = [e for e in self.req(self.url + "/api/tools/log")[2]["entries"] if e.get("how") == "schedule"]
        self.assertEqual((log[0]["tool"], log[0]["schedule"]), ("list_dir", j["id"]))
        results = self.req(self.url + f"/api/schedules?results={j['id']}")[2]["results"]
        self.assertIn("a.txt", results[-1]["output"])
        # the folder is no longer shared: the run fails (scope is checked on the run)
        self.post("/api/tools/access", {"remove": str(self.home)})
        self.assertFalse(self.post("/api/schedules", {"action": "run_now", "id": j["id"]})[2]["ok"])
        # Strict Prompt: skipped, not run
        self.post("/api/tools/access", {"prompt_mode": "strict"})
        self.assertEqual(self.gw.schedule.run_job(j["id"]).get("skip"), "Strict Prompt is on, so nothing runs without asking")

    def test_revoke_all_and_other_devices(self):
        j = self.make()
        self.post("/api/tools/access", {"revoke_all": True})
        info = self.req(self.url + "/api/schedules")[2]["jobs"][0]
        self.assertEqual((info["enabled"], info["reason"]), (False, "paused by Revoke all"))
        self.post("/api/schedules", {"action": "resume", "id": j["id"]})
        # from a phone: sign in, then pausing works, turning back on and making new ones don't
        st, hdrs, _ = self.req(self.url + "/api/login", {"username": "owner1", "password": "owner-password"}, headers=LAN)
        phone = {**LAN, "Cookie": hdrs["Set-Cookie"].split(";")[0]}
        self.assertEqual(self.post("/api/schedules", {"action": "pause", "id": j["id"]}, phone)[0], 200)
        st, _, out = self.post("/api/schedules", {"action": "resume", "id": j["id"]}, phone)
        self.assertEqual((st, out["error"]["code"]), (403, "local_only"))
        self.assertEqual(self.post("/api/schedules", {"action": "pause_all"}, phone)[0], 200)
        self.assertTrue(self.req(self.url + "/api/schedules")[2]["paused_all"])
        self.assertEqual(self.post("/api/schedules", {"action": "resume_all"}, phone)[0], 403)
        self.assertEqual(self.post("/api/schedules", {"action": "remove", "id": j["id"]}, phone)[0], 200)
        self.assertEqual(self.req(self.url + "/api/schedules")[2]["jobs"], [])

    def test_riskier_later_pauses(self):
        j = self.make()
        self.gw.schedule_check = lambda t, a: (True, {"risk": "medium", "reasons": ["changed"]}, None)
        self.assertIn("now medium risk", self.gw.schedule.run_job(j["id"])["pause"])


if __name__ == "__main__":
    unittest.main()
