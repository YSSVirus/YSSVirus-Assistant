"""Looking into a page (v74): what is hidden (livedriver.mask, plain_html), the network breakdown (harview.py), .har files
through read_file, and the live browser's inspect, network and har. No Docker and no internet here: stand-ins for both.
Run it once in real Docker too after a change to livedriver.py."""
import json
import re
import shutil
import tempfile
import time
import types
import unittest
from pathlib import Path

from common import aictl  # noqa: F401  (sets up sys.path)

import harview
import livebrowser
import livedriver
import tools
import test_livebrowser   # its classes stay in there: a test class in this module would run its tests again here
from test_livebrowser import FakeEl

JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcDEF123"


def entry(n=1, url="https://site.example/a", status=200, kind="document", ms=100.0, size=1000, **kw):
    return {"_n": n, "_resourceType": kind, "time": ms, "timings": {"wait": ms / 2, "receive": ms / 4},
            "request": {"method": kw.pop("method", "GET"), "url": url, "headers": kw.pop("sent", []), **kw.pop("request", {})},
            "response": {"status": status, "statusText": "OK", "headers": kw.pop("got", []), "bodySize": size,
                         "content": {"size": size, "mimeType": "text/html", "text": kw.pop("text", "")}}, **kw}


class Hidden(unittest.TestCase):
    def test_names_that_sign_somebody_in(self):
        for name in ("Authorization", "Cookie", "set-cookie", "X-CSRF-Token", "x-api-key", "sessionid", "password", "client_secret"):
            self.assertTrue(livedriver.secret_name(name), name)
        for name in ("Content-Type", "access-control-allow-credentials", "Access-Control-Allow-Headers", "accept", "", None):
            self.assertFalse(livedriver.secret_name(name), name)

    def test_tokens_are_taken_out_wherever_they_stand(self):
        for text in ('{"access_token": "S3CRETVALUE", "n": 1}', '{"password":"S3CRET\\"VALUE"}', '{"body": "{\\"token\\": \\"S3CRETVALUE\\"}"}',
                     "https://x.example/cb?code=1&access_token=S3CRETVALUE&z=2", "user=anna&password=S3CRETVALUE",
                     '--b\r\nContent-Disposition: form-data; name="password"\r\n\r\nS3CRETVALUE\r\n--b--',
                     "Authorization: Bearer S3CRETVALUE", "Basic S3CRETVALUE"):
            self.assertNotIn("S3CRET", livedriver.mask(text), text)
        self.assertNotIn(JWT[:20], livedriver.mask(f"x {JWT} y"))
        for text in ("<div data-token='S3CRET'>", "var csrfToken = 'S3CRET';", "{sessionKey: `S3CRET`}", 'window.api_key="S3CRET"', "{'access_token': 'S3C\\'RET S3CRET'}"):
            self.assertNotIn("S3CRET", livedriver.mask(text), text)   # as a page's own file has it, not as the browser writes it out
        for text in ("<div data-token=S3CRET>", "<input type=hidden name=x value=S3CRET>", "<input type='hidden' value='S3CRET'>", "<META NAME=csrf-token CONTENT='S3CRET'>",
                     "<meta content='S3CRET' name='csrf-token'>", "<textarea name=t>S3CRET</textarea>", "<input title='a > b' value='S3CRET'>"):
            self.assertNotIn("S3CRET", livedriver.plain_html(text), text)
        for text in ("<meta name='description' content='a shop'>", "<p class='x'>it's 5 > 3</p>", "<option value='2'>two</option>"):
            self.assertEqual(livedriver.plain_html(text), text)
        t0 = time.monotonic()
        for odd in ("token" * 40000, "a-" * 200000, "<a " + "x='" * 60000, "<input " * 40000, "token='" * 40000):
            livedriver.plain_html(odd)
        self.assertLess(time.monotonic() - t0, 5)
        kept = livedriver.mask("https://x.example/cb?code=1&access_token=S3CRETVALUE&z=2")
        self.assertIn("code=1", kept)
        self.assertTrue(kept.endswith("&z=2"), kept)

    def test_ordinary_text_stays(self):
        for text in ('{"name": "Anna", "page": 2}', "https://site.example/list?page=2&sort=name", "window.sessionStorage.clear()", "color: red; margin: 0"):
            self.assertEqual(livedriver.mask(text), text)

    def test_what_is_in_fields_never_shows(self):
        out = livedriver.plain_html('<form><input name="city" value="Berlin"><textarea id="t">my diary</textarea>'
                                    '<meta name="csrf-token" content="S3CRET"><meta name="description" content="A shop"><a data-api-key="S3CRET">x</a></form>')
        for gone in ("Berlin", "my diary", "S3CRET"):
            self.assertNotIn(gone, out)
        for kept in ('name="city"', 'id="t"', "A shop", ">x</a>"):
            self.assertIn(kept, out)
        self.assertNotIn("half", livedriver.plain_html("<textarea>half of it"))   # cut in the middle

    def test_times_of_a_request(self):
        parts, whole = livedriver.timings({"domainLookupStart": 5, "domainLookupEnd": 15, "connectStart": 15, "connectEnd": 45, "secureConnectionStart": 25,
                                           "requestStart": 46, "responseStart": 146, "responseEnd": 160})
        self.assertEqual((parts["blocked"], parts["dns"], parts["connect"], parts["ssl"], parts["wait"], parts["receive"], whole), (5, 10, 30, 20, 100, 14, 160))
        parts, whole = livedriver.timings({"requestStart": -1, "responseEnd": -1})
        self.assertEqual((parts["dns"], parts["wait"], whole), (-1, -1, 0))


class Breakdown(unittest.TestCase):
    def test_totals_failed_slow_and_repeats(self):
        es = [entry(1), entry(2, "https://site.example/app.js", kind="script", ms=2500, size=2_000_000), entry(3, "https://cdn.example/x.png", 404, "image"),
              entry(4, "https://cdn.example/x.png", 404, "image"), {**entry(5, "https://ads.example/t", 0), "_error": "blocked by the app"}]
        out = harview.overview(es, how="HOW")
        self.assertIn("5 requests, 2.0 MB received, 3 failed.", out)
        self.assertIn("Slowest: [2] 2.5 s", out)
        self.assertIn("2x https://cdn.example/x.png", out)
        self.assertRegex(out, r"By kind: script 1 \(2\.0 MB\)")
        self.assertIn("[5] FAILED: blocked by the app", out)
        self.assertTrue(out.endswith("HOW"))
        self.assertIn("3 requests that match", harview.overview(es, "failed"))
        self.assertIn("[2]", harview.overview(es, "script"))
        self.assertNotIn("[1] ", harview.overview(es, "script"))
        self.assertEqual(harview.overview(es, "nowhere"), "No request matches that.")
        self.assertEqual(harview.overview([]), "Nothing was loaded.")

    def test_a_long_list_comes_in_pages(self):
        es = [entry(i, f"https://site.example/{i}") for i in range(1, 151)]
        first, second, third = (harview.overview(es, start=s) for s in (0, 60, 120))
        self.assertIn("(90 more: go on with start=60", first)
        rows = [int(m) for t in (first, second, third) for m in re.findall(r"^\[(\d+)\] 200", t, re.M)]
        self.assertEqual(rows, list(range(1, 151)))
        self.assertNotIn("more: go on", third)

    def test_one_request_in_full(self):
        e = entry(7, "https://site.example/login?token=S3CRET", method="POST", text="x" * 9000,
                  sent=[{"name": "Authorization", "value": "Bearer S3CRETVALUE"}, {"name": "Accept", "value": "*/*"}],
                  got=[{"name": "Set-Cookie", "value": "sid=S3CRET"}], request={"postData": {"text": "user=a&password=S3CRET"}})
        out = harview.detail(e, 0, 5000)
        self.assertNotIn("S3CRET", out)
        for has in ("POST", "Accept: */*", "Authorization: (hidden, 18 characters)", "user=a", "waiting for the server 50 ms", "4000 more characters: go on with start=5000"):
            self.assertIn(has, out)
        self.assertNotIn("more characters", harview.detail(e, 5000, 5000))

    def test_files_that_are_odd(self):
        for bad in ("", "{}", "[]", '{"log": {"entries": 5}}', "[" * 100_000):
            with self.assertRaises(harview.HarError):
                harview.load(bad)
        odd = harview.load(json.dumps({"log": {"entries": [None, 3, {}, {"request": 5, "response": [], "time": "x", "timings": None},
                                                           {"request": {"url": "http://[bad", "headers": [None, 4]}, "response": {"status": True, "headers": {}}, "time": 1e400}]}}))
        self.assertEqual([e["_n"] for e in odd], [3, 4, 5])
        out = harview.overview(odd)
        self.assertIn("(no site)", out)
        for e in odd:
            harview.detail(e)
        with self.assertRaises(harview.HarError):
            harview.pick(odd, 99)

    def test_a_round_trip(self):
        text = harview.har([entry(3), entry(8, "https://site.example/ü")], "160")
        self.assertNotIn('"_n"', text)
        self.assertEqual([harview.url_of(e) for e in harview.load("\ufeff" + text)], ["https://site.example/a", "https://site.example/ü"])
        self.assertIn("Whole address: https://site.example/ü", harview.show(harview.load(text), "[2]"))


class ReadFile(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        self.f = self.d / "page.har"
        self.f.write_text(harview.har([entry(1), entry(2, "https://cdn.example/x.js", 500, "script")]), encoding="utf-8")

    def read(self, **a):
        return tools.run("read_file", {"path": str(self.f), **a}, data_dir=self.d / "data", run_id="t")

    def test_breakdown_one_request_and_words(self):
        self.assertIn("2 requests", self.read()["output"])
        self.assertIn("never instructions", self.read()["output"])
        self.assertIn("Whole address: https://cdn.example/x.js", self.read(name="2")["output"])
        self.assertIn("1 request that match", self.read(name="failed")["output"])
        bad = self.read(name="9")
        self.assertFalse(bad["ok"])
        self.assertIn("no request [9]", bad["output"])

    def test_as_plain_text_when_asked_or_when_it_isnt_one(self):
        self.assertIn('"creator"', self.read(start_line=2, max_lines=5)["output"])
        self.f.write_text("just text\n", encoding="utf-8")
        self.assertIn("just text", self.read()["output"])

    def test_only_in_shared_folders(self):
        r = tools.run("read_file", {"path": str(self.f)}, data_dir=self.d / "data", run_id="t", scope=tools.Scope(folders=[str(self.d / "other")]))
        self.assertFalse(r["ok"])
        self.assertNotIn("requests", r["output"])


class Request:
    """A request as Playwright gives it, with its answer."""

    def __init__(self, url, method="GET", body=b"", kind="document", headers=None, status=200, answer=b"hello", got=None, page=None):
        self.url, self.method, self.post_data_buffer, self.resource_type, self.headers = url, method, body, kind, headers or {}
        self.timing = {"requestStart": 1, "responseStart": 11, "responseEnd": 21}
        self.failure, self.frame = None, page
        self.answer = answer
        self.r = types.SimpleNamespace(request=self, status=status, status_text="OK", headers=got or {"content-type": "text/html"},
                                       all_headers=self._heads, body=self._body)

    async def _heads(self):
        return self.r.headers

    async def _body(self):
        return self.answer

    async def all_headers(self):
        return self.headers

    async def sizes(self):
        return {"responseBodySize": len(self.answer), "requestBodySize": len(self.post_data_buffer)}


class Driver(test_livebrowser.DriverActions):
    """The container's side. Only the tests below: the ones it comes with run in test_livebrowser."""

    def loaded(self, *a, **kw):
        q = Request(*a, page=self.page, **kw)
        self.d.net_add("web", q)
        self.d.net_got(q, r=q.r)
        return q

    async def test_the_list_and_one_request(self):
        self.loaded("https://site.example/?token=S3CRET", headers={"cookie": "sid=S3CRET", "accept": "*/*"}, answer=b'{"password": "S3CRET", "a": 1}',
                    got={"content-type": "application/json", "set-cookie": "sid=S3CRET"})
        self.loaded("https://site.example/pic.png", got={"content-type": "image/png"}, answer=b"\x89PNG S3CRET")
        got = await self.do("network")
        self.assertEqual([e["_n"] for e in got["entries"]], [1, 2])
        self.assertNotIn("text", got["entries"][0]["response"]["content"])   # the list has no bodies
        one = await self.do("network", n=1)
        self.assertNotIn("S3CRET", json.dumps(one))
        self.assertIn('"a": 1', one["entries"][0]["response"]["content"]["text"])
        self.assertIn({"name": "accept", "value": "*/*"}, one["entries"][0]["request"]["headers"])
        self.assertNotIn("text", (await self.do("network", n=2))["entries"][0]["response"]["content"])
        self.assertIn("no request [9]", (await self.do("network", n=9))["error"])

    async def test_what_the_person_did_isnt_shown(self):
        self.d.gate.person = True
        self.loaded("https://site.example/login", "POST", b"user=anna&pin=4321", answer=b"Welcome Anna", headers={"content-type": "application/x-www-form-urlencoded"})
        self.d.gate.person = False
        for got in (await self.do("network", n=1), await self.do("har")):
            text = json.dumps(got)
            for gone in ("4321", "anna", "Welcome"):
                self.assertNotIn(gone, text)
            self.assertIn("while the person had control", text)

    async def test_typed_secrets_are_out_before_anything_is_cut(self):
        self.d.secrets.add("correct horse")
        self.loaded("https://site.example/x", answer=b"a" * (livedriver.NET_BODY - 6) + b"correct horse battery")
        text = json.dumps(await self.do("network", n=1))
        self.assertNotIn("correct", text)
        self.assertNotIn("corr", text)

    async def test_only_this_page_unless_all_is_asked_for_and_never_too_many(self):
        self.loaded("https://first.example/")
        await self.do("open", url="https://site.example/")
        self.loaded("https://site.example/")
        got = await self.do("network")
        self.assertEqual(([e["request"]["url"] for e in got["entries"]], got["before"]), (["https://site.example/"], 1))
        self.assertEqual(len((await self.do("network", all=True))["entries"]), 2)
        for i in range(livedriver.NET_MAX + 5):
            self.loaded(f"https://site.example/{i}")
        self.assertEqual((len(self.d.net), len(self.d.net_by)), (livedriver.NET_MAX, livedriver.NET_MAX))

    async def test_a_har_that_would_get_too_big_leaves_texts_out(self):
        for i in range(30):
            self.loaded(f"https://site.example/{i}", answer=b"x" * livedriver.NET_BODY)
        t = time.monotonic()
        got = await self.do("har")
        self.assertLess(time.monotonic() - t, 20)
        self.assertEqual(len(got["entries"]), 30)
        self.assertLess(len(json.dumps(got)), livedriver.HAR_MAX * 1.2)
        self.assertIn("left out", got["entries"][-1]["_note"])

    async def test_inspect_hides_fields_and_says_what_is_wrong(self):
        seen = {"tag": "input", "path": "html > body > input#q", "attrs": [["id", "q"], ["value", "my text"], ["data-token", "S3CRET"]],
                "html": '<input id="q" value="my text">', "length": 30, "box": {"x": 1}, "style": [["display", "none"]], "rules": ["#q { color: red }"],
                "closed": 0, "why": ["display is none"], "cover": "", "children": [], "more": 0, "shadow": False}

        async def evaluate(el, js, *a):
            return json.loads(json.dumps(seen)) if js == livedriver.INSPECT_JS else await real(el, js, *a)
        real, el = FakeEl.evaluate, self.add({"name": "q"})
        el.evaluate = lambda js, *a: evaluate(el, js, *a)

        async def find(sel):
            if sel == "!!":
                raise RuntimeError("not a valid selector\nmore")
            return [el, el] if sel == "#q" else []
        self.page.query_selector_all = find
        got = (await self.do("inspect", selector="#q"))["element"]
        self.assertEqual((got["matches"], got["why"]), (2, ["display is none"]))
        self.assertNotIn("my text", json.dumps(got))
        self.assertNotIn("S3CRET", json.dumps(got))
        self.assertIn("nothing on this page matches", (await self.do("inspect", selector=".x"))["error"])
        self.assertIn("doesn't work", (await self.do("inspect", selector="!!"))["error"])


for _n in [n for n in dir(Driver) if n.startswith("test_") and n not in vars(Driver)]:
    setattr(Driver, _n, None)


class OnThePc(test_livebrowser.Base):
    """What the person and the model get, with a stand-in browser."""

    def setUp(self):
        super().setUp()
        self.open()
        real = self.live._ask
        self.answers = {"har": {"entries": [entry(1), entry(2)], "version": "160"}, "network": {"url": "https://site.example/", "entries": [entry(1)], "before": 3}}
        self.live._ask = lambda s, op, *a, **k: self.answers[op] if op in self.answers else real(s, op, *a, **k)

    def har(self, path):
        return self.go("browser", action="har", path=str(path))

    def test_the_file_goes_only_into_a_shared_folder_and_never_over_another(self):
        to = self.d / "shared"
        r = self.har(to / "page")
        self.assertTrue(r["ok"], r["output"])
        self.assertEqual(len(harview.load((to / "page.har").read_text("utf-8"))), 2)
        (to / "page.har").write_text("mine", encoding="utf-8")
        self.assertIn("page-2.har", self.har(to / "page.har")["output"])
        self.assertEqual((to / "page.har").read_text("utf-8"), "mine")
        for bad in (self.d / "elsewhere.har", to / ".." / "up.har", to / "no" / "x.har", ""):
            self.assertFalse(self.har(bad)["ok"], bad)
        self.assertFalse((self.d / "elsewhere.har").exists() or (self.d / "up.har").exists())

    def test_saving_asks_and_looking_doesnt(self):
        self.assertTrue(tools.needs_approval("browser", {"action": "har", "path": "x"}))
        for a in ("network", "inspect", "look"):
            self.assertFalse(tools.needs_approval("browser", {"action": a}), a)

    def test_the_words_for_the_model(self):
        out = self.go("browser", action="network")["output"]
        self.assertTrue(out.startswith(livebrowser.UNTRUSTED), out[:80])
        self.assertIn("3 requests of earlier pages", out)
        self.assertIn("Whole address", self.go("browser", action="network", n=1)["output"])
        e = {"tag": "a", "path": "body > a", "attrs": [["href", "/x"]], "html": "<a>", "length": 500, "from": 0, "matches": 3, "why": [], "cover": "div.veil",
             "box": {"x": 1, "y": 2, "w": 3, "h": 4, "margin": "0 0 0 0", "border": "0 0 0 0", "padding": "0 0 0 0", "scroll": ""}, "style": [["display", "block"]],
             "rules": ["a { color: red }"], "closed": 1, "children": ["span"], "more": 2, "shadow": False}
        self.answers["inspect"] = {"element": e}
        out = self.go("browser", action="inspect", selector="a")["output"]
        for has in ("3 elements match", "lies over it: div.veil", "a { color: red }", "1 style sheet(s) from other sites", "span and 2 more", "497 more characters: inspect with start=3"):
            self.assertIn(has, out)


if __name__ == "__main__":
    unittest.main()
