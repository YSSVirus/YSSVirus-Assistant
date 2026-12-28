"""PDF, Word, Excel and PowerPoint out of an answer's text (makefile.py)."""
import base64
import io
import struct
import sys
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest import mock
from xml.dom import minidom

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import makefile as M  # noqa: E402

F = "`" * 3


def png(w=80, h=40):
    ch = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))  # noqa: E731
    return b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress((b"\0" + b"\x50" * w * 3) * h)) + ch(b"IEND", b"")


def opened(data):
    """Every part of an Office file, each XML one well-formed and every link inside pointing at a part that is there."""
    z = zipfile.ZipFile(io.BytesIO(data))
    parts = {n: z.read(n) for n in z.namelist()}
    for n, d in parts.items():
        if n.endswith((".xml", ".rels")):
            doc = minidom.parseString(d)
            if n.endswith(".rels"):
                base = n.replace("_rels/", "").rsplit("/", 1)[0] if "/" in n.replace("_rels/", "") else ""
                for r in doc.getElementsByTagName("Relationship"):
                    if r.getAttribute("TargetMode") == "External":
                        continue
                    at = [p for p in base.split("/") if p]
                    for step in r.getAttribute("Target").split("/"):
                        at = at[:-1] if step == ".." else [*at, step]
                    assert "/".join(at) in parts, f"{n} -> {'/'.join(at)}"
    for o in minidom.parseString(parts["[Content_Types].xml"]).getElementsByTagName("Override"):
        assert o.getAttribute("PartName")[1:] in parts, o.getAttribute("PartName")
    return {n: d.decode("utf-8") if n.endswith((".xml", ".rels")) else d for n, d in parts.items()}


MD = f"""# Plan & <costs>

Some **bold *both***, `a<b`, ~~old~~, [link](https://e.com/?a=1&b=2), [bad](javascript:alert(1)) and snake_case_name.

3. Three
4. Four
   - inner

- [x] done

| A | B |
|:-|-:|
| 1 | x \\| y |

{F}mermaid
flowchart LR
{F}

{F}python
if a < b: pass
{F}
"""


class Markdown(unittest.TestCase):
    def test_blocks(self):
        kinds = [b[0] for b in M.blocks(MD)]
        self.assertEqual(kinds, ["h", "p", "li", "li", "li", "li", "table", "pic", "code"])
        p = M.blocks(MD)[1][1]
        self.assertIn({"t": "both", "b": True, "i": True}, p)
        self.assertTrue(any(r.get("u") == "https://e.com/?a=1&b=2" for r in p))
        self.assertFalse(any("javascript" in r.get("u", "") for r in p))
        self.assertIn("snake_case_name", M._plain(p))
        self.assertEqual(M._plain(M.blocks(MD)[6][2][0][1]), "x | y")

    def test_unclosed_and_odd_text_never_fails(self):
        for t in ("", "\n\n", f"{F}python\nx", "| a |", "|a|b|\n|-|", "#", "> ", "- ", "**", "[x](", "\x00\x07\ud800 a", "1. \n2. ", "a" * 50000, "*" * 3000, "_" * 3000, "`" * 3000):
            for ext in ("docx", "pptx", "xlsx"):
                opened(M.make(f"a.{ext}", t)[0])
            M.page(M.blocks(t), [], "a4", "t")


class Documents(unittest.TestCase):
    def test_word(self):
        pic = base64.b64encode(png()).decode()
        got = opened(M.make("a.docx", MD, [pic])[0])
        doc = got["word/document.xml"]
        self.assertIn("Plan &amp; &lt;costs&gt;", doc)
        self.assertEqual(got["word/media/image1.png"], png())
        self.assertIn('w:startOverride w:val="3"', got["word/numbering.xml"])
        self.assertIn("https://e.com/?a=1&amp;b=2", got["word/_rels/document.xml.rels"])
        self.assertNotIn("javascript", got["word/_rels/document.xml.rels"])

    def test_two_numbered_lists_count_on_their_own(self):
        doc = opened(M.make("a.docx", "1. a\n2. b\n\ntext\n\n1. c\n")[0])["word/document.xml"]
        self.assertIn('w:numId w:val="2"', doc)
        self.assertIn('w:numId w:val="3"', doc)

    def test_a_picture_that_isnt_one_shows_the_text_instead(self):
        for bad in (None, "xx", base64.b64encode(b"GIF89a").decode(), 5):
            got = opened(M.make("a.docx", MD, [bad])[0])
            self.assertIn("flowchart LR", got["word/document.xml"])

    def test_slides(self):
        text = f"# Bakery\nIn spring\n\n# Slide 2: Why\n- a\n- b\n\n{F}mermaid\nx\n{F}\n\n---\n\n# Costs\n| A | B |\n|-|-|\n| 1 | 2 |"
        self.assertEqual([M._plain(t) for t, _ in M.slides(text)], ["Bakery", "Why", "Costs"])
        got = opened(M.make("a.pptx", text, [base64.b64encode(png()).decode()])[0])
        self.assertIn("ppt/slides/slide3.xml", got)
        self.assertIn("rIdP1", got["ppt/slides/slide2.xml"])
        self.assertIn("<a:tbl>", got["ppt/slides/slide3.xml"])
        self.assertEqual([M._plain(t) for t, _ in M.slides("# Deck\n\n## One\na\n\n## Two\nb")], ["Deck", "One", "Two"])

    def test_the_page_for_a_pdf_is_only_escaped_text(self):
        html = M.page(M.blocks('<script>alert(1)</script> <img src=x onerror=y>\n\n# <b>'), [], "letter", "</title><script>")
        self.assertNotIn("<script", html)
        self.assertNotIn("<img", html)
        self.assertIn("default-src 'none'", html)
        self.assertIn("215.9mm 279.4mm", html)

    def test_no_browser_says_what_to_do(self):
        with self.assertRaisesRegex(M.MakeError, "Word version"):
            M.make("a.pdf", "x", find_browser=lambda: None)

    def test_pdf_runs_the_browser_closed_and_cleans_up(self):
        seen = {}

        def run(argv, **kw):
            seen["argv"] = argv
            out = next(a.split("=", 1)[1] for a in argv if a.startswith("--print-to-pdf="))
            seen["dir"] = Path(out).parent
            Path(out).write_bytes(b"%PDF-1.7 x")
        with mock.patch.object(M.subprocess, "run", run):
            data, kind = M.make("a.pdf", "hi", find_browser=lambda: "edge.exe")
        self.assertEqual((data[:4], kind), (b"%PDF", "application/pdf"))
        self.assertFalse(seen["dir"].exists())
        with mock.patch.object(M.subprocess, "run", lambda *a, **k: None), self.assertRaisesRegex(M.MakeError, "made no PDF"):
            M.make("a.pdf", "hi", find_browser=lambda: "edge.exe")

    def test_limits(self):
        with self.assertRaises(M.MakeError):
            M.make("a.exe", "x")
        with self.assertRaises(M.MakeError):
            M.make("noending", "x")
        with self.assertRaises(M.MakeError):
            M.make("a.docx", "x" * (M.MAX_TEXT + 1))


class Sheets(unittest.TestCase):
    def cells(self, text, sheet=0):
        return [[c["v"] for c in r] for r in M.view(text)[sheet]["rows"]]

    def test_values(self):
        for text, want in (("007", ("t", "007")), ("1,200", ("n", 1200, 0)), ("$2.50", ("n", 2.5, 2)), ("-$3", ("n", -3, 2)), ("25%", ("n", .25, 5)), ("7.5%", ("n", .075, 6)), ("+49 30 123", ("t", "+49 30 123")),
                           ("12345678901234567", ("t", "12345678901234567")), ("1,2", ("t", "1,2")), ("", ("",)), ("2026-13-01", ("t", "2026-13-01")), ("-", ("t", "-")), ("1e5", ("n", 100000, 0)), ("0.5", ("n", .5, 0)), (".", ("t", "."))):
            self.assertEqual(M.value(text), want, text)
        self.assertEqual(M.value("2026-01-31")[1], 46053)

    def test_sheets_and_formulas(self):
        t = '# Sheet: Sales\nItem,N,Price,Total\nA,2,$2.50,=B2*C2\nB,"1,000",$1,=B3*C3\nSum,=SUM(B2:B3),,=SUM(D2:D3)\n\n# Sheet: Sum up\nX,=Sales!D4\nY,=IF(B1>10, "yes, big", "no")\nZ,=ROUND(B1/7, 2)\nBad,=1/0\nLeft,=VLOOKUP(1,A1:B2,2)\n'
        self.assertEqual(self.cells(t)[1:], [["A", "2", "$2.50", "$5.00"], ["B", "1000", "$1.00", "$1,000.00"], ["Sum", "1002", "", "$1,005.00"]])
        self.assertEqual([r[1] for r in self.cells(t, 1)], ["1005", "yes, big", "143.57", "=1/0", "=VLOOKUP(1,A1:B2,2)"])
        got = opened(M.make("a.xlsx", t)[0])
        self.assertIn('<sheet name="Sum up"', got["xl/workbook.xml"])
        self.assertIn("<f>SUM(D2:D3)</f><v>1005.0</v>", got["xl/worksheets/sheet1.xml"])
        self.assertIn("<f>1/0</f></c>", got["xl/worksheets/sheet2.xml"])

    def test_a_formula_may_only_calculate(self):
        for f in ('=WEBSERVICE("http://x")', "=cmd|'/C calc'!A0", '=HYPERLINK("http://x","y")', "=[other.xlsx]S!A1", "=DDE(1)"):
            self.assertEqual(M.value(f)[0], "t", f)
            self.assertNotIn("<f>", opened(M.make("a.xlsx", f"a\n{f}")[0])["xl/worksheets/sheet1.xml"])

    def test_circles_and_depth_end(self):
        self.assertEqual(self.cells("=A2\n=A1"), [["=A2"], ["=A1"]])
        long = "\n".join(["1"] + [f"=A{i}+1" for i in range(1, 400)])
        self.assertEqual(len(self.cells(long)), 200)
        opened(M.make("a.xlsx", long)[0])
        self.assertEqual(self.cells("=9^9^9^9")[0], ["=9^9^9^9"])

    def test_markdown_table_and_names(self):
        self.assertEqual(self.cells("| A | **B** |\n|---|---|\n| 1 | 2 |"), [["A", "B"], ["1", "2"]])
        names = [n for n, _ in M.sheets("# Sheet: a/b\n1\n# Sheet: A B\n2\n# Sheet: " + "x" * 60 + "\n3\n# Sheet:\n4")]
        self.assertEqual(len(set(n.lower() for n in names)), 4)
        self.assertTrue(all(0 < len(n) <= 31 and "/" not in n for n in names), names)
        self.assertEqual(self.cells("a;b\n1;2"), [["a", "b"], ["1", "2"]])

    def test_too_wide(self):
        with self.assertRaises(M.MakeError):
            M.sheets(",".join("a" * 600))


class Conditions(unittest.TestCase):
    def test_sumif_and_friends(self):
        head = "# Sheet: A\nCat,Item,Cost\nFood,\"Dinner, two\",$60\nfood,Lunch,$40\nFuel,,$25\n"
        def last(f):
            return M.view(head + 'Out,,"' + f.replace('"', '""') + '"\n')[0]["rows"][-1][-1]["v"]
        self.assertIn("100", last('=SUMIF(A2:A4,"Food",C2:C4)'))
        self.assertIn("100", last('=SUMIF($A$2:$A$4,A2,$C$2:$C$4)'))
        self.assertIn("2", last('=COUNTIF(A:A,"food")'))
        self.assertIn("100", last('=SUMIF(C2:C4,">30")'))
        self.assertIn("50", last('=AVERAGEIF(A2:A4,"Food",C2:C4)'))
        self.assertTrue(last('=SUMIF(A2:A4,"F*",C2:C4)').startswith("="))    # left to Excel
        self.assertTrue(last('=SUM(C:C)').startswith("="))                    # goes in circles


class LostRows(unittest.TestCase):
    """Seen with a real model (2026-12-27): it counted empty rows between the groups, and didn't write them."""
    def total(self, text, r, c):
        return M.view(text)[0]["rows"][r][c]["v"]

    def test_they_go_back_in(self):
        text = """Item,Cost,Qty,Total
Fuel,52,1,=B2*C2
Tolls,14,2,=B3*C3
Hotel,115,2,=B5*C5
Tax,2.5,4,=B6*C6
Dinner,60,1,=B8*C8
Sum,,,=SUM(D2:D8)"""
        rows = M.sheets(text)[0][1]
        self.assertEqual([r[0] for r in rows], ["Item", "Fuel", "Tolls", "", "Hotel", "Tax", "", "Dinner", "Sum"])
        self.assertEqual((self.total(text, 4, 3), self.total(text, 8, 3)), ("230", "380"))

    def test_what_is_right_or_unclear_stays(self):
        for text in ("I,B,C,D\na,1,2,=B2*C2\nb,1,2,=B3*C3\n\nc,1,2,=B5*C5",                  # the empty row is there
                     "I,B,C,D\na,1,2,=B9*C9\nb,1,2,=B9*C9\nc,1,2,=B9*C9",                      # all with one fixed row
                     "I,B,C,D\na,1,2,\nb,1,2,=B2*C2\nc,1,2,=B3*C3\nd,1,2,=B4*C4",             # with the row before
                     "I,B,C,D\na,1,2,=B2*C2\nb,1,2,=B4*C4\nc,1,2,=B3*C3",                      # no order that fits
                     "I,B,C,D\na,1,2,=B2*C2\nb,1,2,=B3*C3\nc,1,2,=B90*C90",                    # far away
                     "I,B,C\na,1,=B3+C1\nb,1,=B4+C2\nc,1,=B5+C3"):                             # different rows in one formula
            n = len(text.split("\n"))
            self.assertEqual(len(M.sheets(text)[0][1]), n, text)


if __name__ == "__main__":
    unittest.main()
