"""Real files out of what an AI wrote in its answer: PDF, Word, Excel and PowerPoint.

The answer holds the text (Markdown, or comma-separated rows for a spreadsheet) in a ```file block, so any model can make
files, also one without tools. The app keeps nothing: the file is made when the person clicks Download, and nothing is
written on their PC before that. So this needs no file permission, and it can't change a file that is already there.

  documents  Markdown -> blocks() -> to_docx / to_pptx / page() -> PDF by the browser that is on this PC
  sheets     rows -> sheets() -> to_xlsx; simple formulas are worked out too, so a viewer that can't calculate shows them

The text is a model's: it is only ever escaped text here. The page a PDF is printed from may load nothing and run nothing.
Standard library only."""

from __future__ import annotations

import base64
import datetime
import io
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import zipfile
from html import escape
from pathlib import Path

TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}
MAX_TEXT = 4_000_000
MAX_PICS, MAX_PIC = 60, 12_000_000
MAX_ROWS, MAX_COLS = 100_000, 500
PAPER = {"a4": (210, 297), "letter": (215.9, 279.4)}


class MakeError(Exception):
    pass


def make(name: str, text: str, pictures: list | None = None, paper: str = "a4", find_browser=None) -> tuple[bytes, str]:
    """(the file, its content type). `pictures`: the drawn diagrams of the text as base64 PNG, in order (None = not drawn)."""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in TYPES:
        raise MakeError(f"the app can't make .{ext} files")
    if not isinstance(text, str) or len(text) > MAX_TEXT:
        raise MakeError("that is too much text for one file")
    paper = paper if paper in PAPER else "a4"
    if ext == "xlsx":
        return to_xlsx(sheets(text)), TYPES[ext]
    pics = [_picture(p) for p in (pictures or [])[:MAX_PICS]]
    parts = blocks(text)
    title = next((_plain(b[2]) for b in parts if b[0] == "h"), "") or name.rsplit(".", 1)[0]
    if ext == "docx":
        return to_docx(parts, pics, paper, title), TYPES[ext]
    if ext == "pptx":
        return to_pptx(slides(text), pics, title), TYPES[ext]
    return to_pdf(page(parts, pics, paper, title), find_browser), TYPES[ext]


def _picture(b64) -> tuple[bytes, int, int] | None:
    """(PNG, width, height), or None when it isn't a PNG of a sensible size."""
    if not isinstance(b64, str) or len(b64) > MAX_PIC * 4 // 3 + 8:
        return None
    try:
        data = base64.b64decode(b64, validate=True)
    except ValueError:
        return None
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    w, h = struct.unpack(">II", data[16:24])
    return (data, w, h) if 0 < w <= 20000 and 0 < h <= 20000 else None


# ---------------------------------------------------------------------- Markdown

INLINE = re.compile(r"(?P<code>`+)(?P<c>.+?)(?P=code)(?!`)|!?\[(?P<lt>[^\]\n]*)\]\((?P<lu>[^\s)]+)(?:\s+\"[^\"]*\")?\)"
                    r"|(?P<b>\*\*|__)(?=\S)(?P<bt>.+?)(?<=\S)(?P=b)(?![*_])|~~(?=\S)(?P<st>.+?)(?<=\S)~~"
                    r"|(?<!\w)(?P<i>[*_])(?=\S)(?P<it>.+?)(?<=\S)(?P=i)(?!\w)|(?P<br><br\s*/?>)|\\(?P<esc>[\\`*_{}\[\]()#+\-.!|~>$])", re.S | re.I)


def inline(text: str, **style) -> list[dict]:
    """Runs of text: {"t": text, "b": bold, "i": italic, "s": struck out, "c": code, "u": link}."""
    out, at = [], 0
    for m in INLINE.finditer(text):
        if m.start() > at:
            out.append({"t": text[at:m.start()], **style})
        at = m.end()
        if m["code"]:
            out.append({"t": m["c"], **style, "c": True})
        elif m["lu"]:
            good = re.match(r"(?:https?://|mailto:)", m["lu"], re.I)
            out += inline(m["lt"] or m["lu"], **style, **({"u": m["lu"]} if good and "u" not in style else {}))
        elif m["b"]:
            out += inline(m["bt"], **{**style, "b": True})
        elif m["st"]:
            out += inline(m["st"], **{**style, "s": True})
        elif m["i"]:
            out += inline(m["it"], **{**style, "i": True})
        elif m["br"]:
            out.append({"t": "\n", **style})
        else:
            out.append({"t": m["esc"], **style})
    if at < len(text):
        out.append({"t": text[at:], **style})
    return out


def _plain(runs: list[dict]) -> str:
    return "".join(r["t"] for r in runs)


def _cells(line: str) -> list[str]:
    line = line.strip()
    line = line[1:] if line.startswith("|") else line
    line = line[:-1] if line.endswith("|") and not line.endswith("\\|") else line
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line)]


RULE = re.compile(r"\s{0,3}\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")
ITEM = re.compile(r"(\s*)(?:([-*+])|(\d{1,9})[.)])\s+(.*)$")
FENCE = re.compile(r"\s{0,3}(`{3,}|~{3,})\s*([\w+#.-]*)")
DIAGRAM = ("mermaid", "diagram")


def blocks(text: str) -> list[tuple]:
    """("h", level, runs) ("p", runs) ("li", depth, number or None, runs) ("quote", runs) ("code", text)
    ("table", head, rows, aligns) ("hr",) ("new",) = a new page, ("pic", n, source) = the n-th diagram."""
    out, para, n_pic = [], [], 0
    lines = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ").split("\n")

    def flush():
        if para:
            out.append(("p", inline(_join(para))))
            para.clear()

    i = 0
    while i < len(lines):
        ln = lines[i]
        i += 1
        f = FENCE.match(ln)
        if f:
            flush()
            body = []
            while i < len(lines) and not re.match(rf"\s{{0,3}}{re.escape(f[1][0])}{{{len(f[1])},}}\s*$", lines[i]):
                body.append(lines[i])
                i += 1
            i += 1
            if f[2].lower() in DIAGRAM:
                out.append(("pic", n_pic, "\n".join(body)))
                n_pic += 1
            else:
                out.append(("code", "\n".join(body)))
            continue
        if not ln.strip():
            flush()
            continue
        if re.match(r"\s*(<!--\s*page ?break\s*-->|\\(pagebreak|newpage))\s*$", ln, re.I):
            flush()
            out.append(("new",))
            continue
        h = re.match(r"\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$", ln)
        if h:
            flush()
            out.append(("h", len(h[1]), inline(h[2])))
            continue
        if "|" in ln and i < len(lines) and RULE.match(lines[i]) and "|" in lines[i]:
            flush()
            head = _cells(ln)
            align = ["center" if c.startswith(":") and c.endswith(":") else "right" if c.endswith(":") else "left" for c in _cells(lines[i])]
            i += 1
            rows = []
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(_cells(lines[i]))
                i += 1
            width = max([len(head), *map(len, rows)])
            fit = lambda r: [inline(c) for c in (r + [""] * width)[:width]]  # noqa: E731
            out.append(("table", fit(head), [fit(r) for r in rows], (align + ["left"] * width)[:width]))
            continue
        if re.match(r"\s{0,3}([-*_])(\s*\1){2,}\s*$", ln):
            flush()
            out.append(("hr",))
            continue
        li = ITEM.match(ln)
        if li and not (para and not li[2] and li[3] != "1"):
            flush()
            words = [re.sub(r"^\[([ xX])\]\s+", lambda c: "\u2611 " if c[1].strip() else "\u2610 ", li[4])]
            while i < len(lines) and lines[i].strip() and not ITEM.match(lines[i]) and not FENCE.match(lines[i]) and not re.match(r"\s{0,3}(#{1,6}\s|>|\|)", lines[i]):
                words.append(lines[i])
                i += 1
            out.append(("li", min(8, len(li[1]) // 2), int(li[3]) if li[3] else None, inline(_join(words))))
            continue
        if ln.lstrip().startswith(">"):
            flush()
            words = [re.sub(r"^\s*>\s?", "", ln)]
            while i < len(lines) and lines[i].lstrip().startswith(">"):
                words.append(re.sub(r"^\s*>\s?", "", lines[i]))
                i += 1
            out.append(("quote", inline(_join(words))))
            continue
        para.append(ln)
    flush()
    return out


def _join(lines: list[str]) -> str:
    """Lines of one paragraph: two spaces or a backslash at the end of one start a new line, as in Markdown."""
    out = ""
    for k, ln in enumerate(lines):
        hard = ln.endswith("  ") or ln.endswith("\\")
        out += ln.strip().rstrip("\\") + ("" if k == len(lines) - 1 else "<br>" if hard else " ")
    return out


def _depths(parts: list[tuple]) -> list[tuple]:
    """The same blocks, list depths counted 0, 1, 2… however far the model indented them."""
    out, seen = [], []
    for b in parts:
        if b[0] != "li":
            seen = []
            out.append(b)
            continue
        while seen and seen[-1] > b[1]:
            seen.pop()
        if not seen or seen[-1] < b[1]:
            seen.append(b[1])
        out.append(("li", len(seen) - 1, b[2], b[3]))
    return out


# ---------------------------------------------------------------------- PDF

STYLE = """@page{size:%s;margin:18mm 17mm}*{box-sizing:border-box}body{font:11pt/1.5 "Segoe UI",Arial,"Noto Sans",sans-serif;color:#1d2126;margin:0;overflow-wrap:anywhere}
h1,h2,h3,h4,h5,h6{line-height:1.25;margin:1.3em 0 .45em;break-after:avoid;color:#11151a}h1{font-size:22pt}h2{font-size:16pt;border-bottom:1px solid #d9dde2;padding-bottom:.2em}h3{font-size:13pt}h4,h5,h6{font-size:11pt}
body>:first-child{margin-top:0}p{margin:0 0 .7em}ul,ol{margin:0 0 .7em;padding-left:1.6em}li{margin:.15em 0}li>ul,li>ol{margin:.15em 0}
table{border-collapse:collapse;width:100%%;margin:.4em 0 1em;font-size:10pt}th,td{border:1px solid #cfd4da;padding:5px 8px;vertical-align:top;text-align:left}th{background:#eef1f4}tr{break-inside:avoid}thead{display:table-header-group}
pre{background:#f4f6f8;border:1px solid #dfe3e8;border-radius:4px;padding:8px 10px;font:9pt/1.45 Consolas,"DejaVu Sans Mono",monospace;white-space:pre-wrap}code{font-family:Consolas,"DejaVu Sans Mono",monospace;font-size:.92em;background:#f1f3f5;padding:0 .25em;border-radius:3px}pre code{background:none;padding:0}
blockquote{margin:0 0 .8em;padding:.2em 0 .2em 1em;border-left:3px solid #b9c0c8;color:#4b545e}hr{border:0;border-top:1px solid #cfd4da;margin:1.2em 0}a{color:#1a5fb4}
figure{margin:.6em 0 1em;text-align:center;break-inside:avoid}figure img{max-width:100%%;max-height:215mm}.new{break-after:page}"""


def _html_runs(runs: list[dict]) -> str:
    out = []
    for r in runs:
        t = escape(r["t"]).replace("\n", "<br>")
        for k, tag in (("c", "code"), ("s", "s"), ("i", "em"), ("b", "strong")):
            if r.get(k):
                t = f"<{tag}>{t}</{tag}>"
        out.append(f'<a href="{escape(r["u"])}">{t}</a>' if r.get("u") else t)
    return "".join(out)


def page(parts: list[tuple], pics: list, paper: str, title: str) -> str:
    """The document as a page to print. Everything in it is escaped, and its rules let it load and run nothing."""
    out, lists = [], []

    def close(depth=0):
        while len(lists) > depth:
            out.append(f"</li></{lists.pop()}>")

    for b in _depths(parts):
        kind = b[0]
        if kind == "li":
            tag = "ol" if b[2] is not None else "ul"
            close(b[1] + 1)
            if len(lists) == b[1] + 1 and lists[-1] != tag:
                close(b[1])
            if len(lists) == b[1] + 1:
                out.append("</li>")
            else:
                out.append(f'<ol start="{b[2]}">' if tag == "ol" else "<ul>")
                lists.append(tag)
            out.append(f"<li>{_html_runs(b[3])}")
            continue
        close()
        if kind == "h":
            out.append(f"<h{b[1]}>{_html_runs(b[2])}</h{b[1]}>")
        elif kind == "p":
            out.append(f"<p>{_html_runs(b[1])}</p>")
        elif kind == "quote":
            out.append(f"<blockquote>{_html_runs(b[1])}</blockquote>")
        elif kind == "code":
            out.append(f"<pre><code>{escape(b[1])}</code></pre>")
        elif kind == "hr":
            out.append("<hr>")
        elif kind == "new":
            out.append('<div class="new"></div>')
        elif kind == "table":
            cell = lambda tag, runs, a: f'<{tag} style="text-align:{a}">{_html_runs(runs)}</{tag}>'  # noqa: E731
            out.append("<table><thead><tr>" + "".join(cell("th", c, a) for c, a in zip(b[1], b[3])) + "</tr></thead><tbody>"
                       + "".join("<tr>" + "".join(cell("td", c, a) for c, a in zip(r, b[3])) + "</tr>" for r in b[2]) + "</tbody></table>")
        elif kind == "pic":
            p = pics[b[1]] if b[1] < len(pics) else None
            out.append(f'<figure><img width="{p[1] // 2}" src="data:image/png;base64,{base64.b64encode(p[0]).decode()}"></figure>' if p
                       else f"<pre><code>{escape(b[2])}</code></pre>")
    close()
    w, h = PAPER[paper]
    return ('<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
            f"img-src data:; style-src 'unsafe-inline'\"><title>{escape(title)}</title><style>{STYLE % f'{w}mm {h}mm'}</style></head><body>{''.join(out)}</body></html>")


_one_pdf = threading.Lock()   # a browser takes memory: one at a time


def to_pdf(html: str, find_browser=None, timeout: float = 90) -> bytes:
    exe = find_browser() if find_browser else None
    if not exe:
        raise MakeError("a PDF needs Microsoft Edge or Google Chrome on the PC that runs this app, and neither was found. The Word version works without.")
    with _one_pdf:
        d = Path(tempfile.mkdtemp(prefix="yss-pdf-"))
        try:
            src, out = d / "page.html", d / "out.pdf"
            src.write_text(html, encoding="utf-8")
            argv = [exe, "--headless=new", f"--user-data-dir={d / 'profile'}", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                    "--disable-sync", "--disable-background-networking", "--disable-component-update", "--disable-gpu", "--no-pdf-header-footer",
                    f"--print-to-pdf={out}", src.as_uri()]
            try:
                subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0)
            except subprocess.TimeoutExpired:
                raise MakeError("making the PDF took too long, so it was stopped. The Word version works without the browser.") from None
            except OSError as e:
                raise MakeError(f"the browser that makes the PDF couldn't start ({e.strerror or e})") from None
            data = out.read_bytes() if out.is_file() else b""
            if not data.startswith(b"%PDF"):
                raise MakeError("the browser on this PC made no PDF. The Word version works without it.")
            return data
        finally:
            for _ in range(10):   # the browser may still hold its profile for a moment
                shutil.rmtree(d, ignore_errors=True)
                if not d.exists():
                    break
                threading.Event().wait(.3)


# ---------------------------------------------------------------------- Office files: shared

XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def x(text) -> str:
    return escape(BAD.sub("", str(text)))


def _zip(files: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0)), data, zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def _rels(items: list[tuple]) -> str:
    """items: (id, type, target[, outside])."""
    return (XML + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(f'<Relationship Id="{i[0]}" Type="{i[1] if i[1].startswith("http") else f"{REL}/{i[1]}"}" Target="{x(i[2])}"{" TargetMode=" + chr(34) + "External" + chr(34) if len(i) > 3 else ""}/>'
                      for i in items) + "</Relationships>")


def _types(parts: list[tuple[str, str]]) -> str:
    return (XML + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/>'
            + "".join(f'<Override PartName="{p}" ContentType="{t}"/>' for p, t in parts) + "</Types>")


def _core(title: str) -> str:
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (XML + '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f'<dc:title>{x(title)}</dc:title><dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created></cp:coreProperties>')


CORE = ("/docProps/core.xml", "application/vnd.openxmlformats-package.core-properties+xml")
CORE_REL = ("rId9", "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties", "docProps/core.xml")

# ---------------------------------------------------------------------- Word

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
HEAD_PT = {1: 22, 2: 16, 3: 13, 4: 11, 5: 11, 6: 11}


def _docx_styles() -> str:
    heads = "".join(f'<w:style w:type="paragraph" w:styleId="Heading{n}"><w:name w:val="heading {n}"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>'
                    f'<w:pPr><w:keepNext/><w:spacing w:before="{320 if n < 3 else 240}" w:after="100"/><w:outlineLvl w:val="{n - 1}"/></w:pPr>'
                    f'<w:rPr><w:b/><w:color w:val="11151A"/><w:sz w:val="{HEAD_PT[n] * 2}"/></w:rPr></w:style>' for n in range(1, 7))
    return (XML + f'<w:styles xmlns:w="{W}"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Calibri" w:cs="Calibri"/><w:sz w:val="22"/><w:szCs w:val="22"/></w:rPr></w:rPrDefault>'
            '<w:pPrDefault><w:pPr><w:spacing w:after="140" w:line="276" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
            '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>' + heads +
            '<w:style w:type="paragraph" w:styleId="ListParagraph"><w:name w:val="List Paragraph"/><w:basedOn w:val="Normal"/><w:pPr><w:spacing w:after="50"/></w:pPr></w:style>'
            '<w:style w:type="paragraph" w:styleId="Quote"><w:name w:val="Quote"/><w:basedOn w:val="Normal"/><w:pPr><w:pBdr><w:left w:val="single" w:sz="18" w:space="10" w:color="B9C0C8"/></w:pBdr><w:ind w:left="300"/></w:pPr><w:rPr><w:color w:val="4B545E"/></w:rPr></w:style>'
            '<w:style w:type="paragraph" w:styleId="Code"><w:name w:val="Code"/><w:basedOn w:val="Normal"/><w:pPr><w:shd w:val="clear" w:color="auto" w:fill="F4F6F8"/><w:spacing w:after="0" w:line="250" w:lineRule="auto"/></w:pPr>'
            '<w:rPr><w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/><w:sz w:val="18"/></w:rPr></w:style></w:styles>')


def _docx_runs(runs: list[dict], links: dict, bold=False) -> str:
    out = []
    for r in runs:
        props = ('<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/>' if r.get("c") else "") + ("<w:b/>" if r.get("b") or bold else "") \
            + ("<w:i/>" if r.get("i") else "") + ("<w:strike/>" if r.get("s") else "") + ('<w:color w:val="1A5FB4"/>' if r.get("u") else "") \
            + ('<w:u w:val="single"/>' if r.get("u") else "")
        words = "<w:br/>".join(f'<w:t xml:space="preserve">{x(t)}</w:t>' for t in r["t"].split("\n"))
        run = f"<w:r>{f'<w:rPr>{props}</w:rPr>' if props else ''}{words}</w:r>"
        if r.get("u"):
            rid = links.setdefault(r["u"], f"rIdL{len(links) + 1}")
            run = f'<w:hyperlink r:id="{rid}">{run}</w:hyperlink>'
        out.append(run)
    return "".join(out)


def to_docx(parts: list[tuple], pics: list, paper: str, title: str) -> bytes:
    pw, ph = (round(v * 56.6929) for v in PAPER[paper])   # mm -> twentieths of a point
    margin = 1080
    room = pw - 2 * margin
    links, media, body, nums, last = {}, {}, [], [], None   # nums: start of each numbered list
    p = lambda style, inner, more="": f"<w:p><w:pPr>{f'<w:pStyle w:val={chr(34)}{style}{chr(34)}/>' if style else ''}{more}</w:pPr>{inner}</w:p>"  # noqa: E731
    for b in _depths(parts):
        kind = b[0]
        if kind == "li":
            if b[2] is None:
                num = 1
            else:
                fresh = not last or last[0] != "li" or (b[1] > last[1]) or (last[1] == b[1] and last[2] is None)
                if fresh or not nums:
                    if not (last and last[0] == "li" and last[1] > b[1]):
                        nums.append(b[2])
                num = len(nums) + 1
            body.append(p("ListParagraph", _docx_runs(b[3], links), f'<w:numPr><w:ilvl w:val="{b[1]}"/><w:numId w:val="{num}"/></w:numPr>'))
        elif kind == "h":
            body.append(p(f"Heading{b[1]}", _docx_runs(b[2], links)))
        elif kind == "p":
            body.append(p("", _docx_runs(b[1], links)))
        elif kind == "quote":
            body.append(p("Quote", _docx_runs(b[1], links)))
        elif kind == "code":
            body += [p("Code", f'<w:r><w:t xml:space="preserve">{x(ln)}</w:t></w:r>') for ln in b[1].split("\n")] + [p("", "")]
        elif kind == "hr":
            body.append(p("", "", '<w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" w:color="CFD4DA"/></w:pBdr>'))
        elif kind == "new":
            body.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
        elif kind == "table":
            wide = room // len(b[1])
            edge = "".join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="CFD4DA"/>' for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
            cell = lambda runs, a, head: (f'<w:tc><w:tcPr><w:tcW w:w="{wide}" w:type="dxa"/>{"<w:shd w:val=%sclear%s w:color=%sauto%s w:fill=%sEEF1F4%s/>" % ((chr(34),) * 6) if head else ""}</w:tcPr>'  # noqa: E731
                                          + p("", _docx_runs(runs, links, head), f'<w:spacing w:before="40" w:after="40"/><w:jc w:val="{a}"/>') + "</w:tc>")
            body.append(f'<w:tbl><w:tblPr><w:tblW w:w="{wide * len(b[1])}" w:type="dxa"/><w:tblBorders>{edge}</w:tblBorders></w:tblPr><w:tblGrid>' + f'<w:gridCol w:w="{wide}"/>' * len(b[1]) + "</w:tblGrid>"
                        + "<w:tr><w:trPr><w:tblHeader/></w:trPr>" + "".join(cell(c, a, True) for c, a in zip(b[1], b[3])) + "</w:tr>"
                        + "".join("<w:tr>" + "".join(cell(c, a, False) for c, a in zip(r, b[3])) + "</w:tr>" for r in b[2]) + "</w:tbl>" + p("", ""))
        elif kind == "pic":
            pic = pics[b[1]] if b[1] < len(pics) else None
            if not pic:
                body += [p("Code", f'<w:r><w:t xml:space="preserve">{x(ln)}</w:t></w:r>') for ln in b[2].split("\n")]
            else:
                n = len(media) + 1
                media[f"word/media/image{n}.png"] = pic[0]
                cx, cy = _fit(pic[1] * 4762, pic[2] * 4762, room * 635, (ph - 2 * margin) * 635 * 8 // 10)   # drawn at twice the size
                body.append(p("", f'<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="{n}" name="Diagram {n}"/>'
                                  '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic>'
                                  f'<pic:nvPicPr><pic:cNvPr id="{n}" name="Diagram {n}"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="rIdP{n}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
                                  f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>',
                              '<w:jc w:val="center"/>'))
        last = b
    lvl = lambda i, fmt, text: (f'<w:lvl w:ilvl="{i}"><w:start w:val="1"/><w:numFmt w:val="{fmt}"/><w:lvlText w:val="{text}"/><w:lvlJc w:val="left"/>'  # noqa: E731
                                f'<w:pPr><w:ind w:left="{(i + 1) * 420}" w:hanging="360"/></w:pPr></w:lvl>')
    numbering = (XML + f'<w:numbering xmlns:w="{W}"><w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="hybridMultilevel"/>' + "".join(lvl(i, "bullet", "\u2022\u25e6\u25aa"[i % 3]) for i in range(9))
                 + '</w:abstractNum><w:abstractNum w:abstractNumId="1"><w:multiLevelType w:val="hybridMultilevel"/>' + "".join(lvl(i, ("decimal", "lowerLetter", "lowerRoman")[i % 3], f"%{i + 1}.") for i in range(9)) + "</w:abstractNum>"
                 '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
                 + "".join(f'<w:num w:numId="{k + 2}"><w:abstractNumId w:val="1"/>' + "".join(f'<w:lvlOverride w:ilvl="{i}"><w:startOverride w:val="{s}"/></w:lvlOverride>' for i in range(9)) + "</w:num>" for k, s in enumerate(nums))
                 + "</w:numbering>")
    doc = (XML + f'<w:document xmlns:w="{W}" xmlns:r="{REL}" xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
           f'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><w:body>{"".join(body)}<w:sectPr><w:pgSz w:w="{pw}" w:h="{ph}"/>'
           f'<w:pgMar w:top="{margin}" w:right="{margin}" w:bottom="{margin}" w:left="{margin}" w:header="560" w:footer="560" w:gutter="0"/></w:sectPr></w:body></w:document>')
    main = "application/vnd.openxmlformats-officedocument.wordprocessingml."
    return _zip({
        "[Content_Types].xml": _types([("/word/document.xml", main + "document.main+xml"), ("/word/styles.xml", main + "styles+xml"), ("/word/numbering.xml", main + "numbering+xml"), CORE]),
        "_rels/.rels": _rels([("rId1", "officeDocument", "word/document.xml"), CORE_REL]), "docProps/core.xml": _core(title), "word/document.xml": doc,
        "word/_rels/document.xml.rels": _rels([("rId1", "styles", "styles.xml"), ("rId2", "numbering", "numbering.xml"), *((rid, "hyperlink", u, True) for u, rid in links.items()),
                                               *((f"rIdP{k + 1}", "image", f"media/image{k + 1}.png") for k in range(len(media)))]),
        "word/styles.xml": _docx_styles(), "word/numbering.xml": numbering, **media})


def _fit(w: int, h: int, max_w: int, max_h: int) -> tuple[int, int]:
    k = min(1, max_w / w, max_h / h)
    return max(1, int(w * k)), max(1, int(h * k))


# ---------------------------------------------------------------------- Excel

SHEET = re.compile(r"\s*#+\s*sheet\s*:?\s*(.*?)\s*$", re.I)
NUM = re.compile(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)?(?:\.\d+)?(?:[eE][+-]?\d{1,3})?$")
MONEY = {"$": '"$"#,##0.00', "\u20ac": '"\u20ac"#,##0.00', "\u00a3": '"\u00a3"#,##0.00'}
FORMATS = [None, None, *MONEY.values(), "0%", "0.00%", "yyyy\\-mm\\-dd", "yyyy\\-mm\\-dd\\ hh:mm"]   # cell style -> number format; style 1 = the first row
PCT, PCT2, DAY, DAYTIME = 5, 6, 7, 8
# A formula from a model may only calculate. These reach outside the file or start something.
UNSAFE = re.compile(r"\||\[|WEBSERVICE|FILTERXML|HYPERLINK|IMPORT|\bCALL\b|REGISTER|\bEXEC\b|\bRTD\b|DDE|IMAGE\s*\(|INFO\s*\(|CELL\s*\(", re.I)


def sheets(text: str) -> list[tuple[str, list[list[str]]]]:
    """[(name, rows of text)]. Sheets start with a line "# Sheet: Name"; rows are comma-separated, or a Markdown table."""
    parts, now = [], ["", []]
    for ln in text.replace("\r\n", "\n").replace("\r", "\n").strip("\n").split("\n"):
        m = SHEET.match(ln)
        if m:
            if any(s.strip() for s in now[1]):
                parts.append(now)
            now = [m[1], []]
        else:
            now[1].append(ln)
    if any(s.strip() for s in now[1]) or not parts:
        parts.append(now)
    out, used = [], set()
    for k, (name, lines) in enumerate(parts):
        while lines and not lines[0].strip():
            lines.pop(0)
        while lines and not lines[-1].strip():
            lines.pop()
        name = re.sub(r"[\[\]:*?/\\]", " ", BAD.sub("", name)).strip().strip("'")[:31] or f"Sheet{k + 1}"
        base, n = name, 2
        while name.lower() in used:
            name = f"{base[:27]} ({n})"
            n += 1
        used.add(name.lower())
        first = next((s for s in lines if s.strip()), "")
        if first.lstrip().startswith("|"):
            rows = [[_plain(inline(c)) for c in _cells(s)] for s in lines if s.strip() and not RULE.match(s)]
        else:
            sep = max(",\t;", key=first.count) if first.count(",") == 0 else ","
            rows = _rows("\n".join(lines), sep)
        rows = _lost_rows(rows)
        if len(rows) > MAX_ROWS or any(len(r) > MAX_COLS for r in rows):
            raise MakeError(f"a sheet may have {MAX_ROWS:,} rows and {MAX_COLS} columns at most")
        out.append((name, rows))
    return out


def _own_row(row: list[str]) -> int | None:
    """The row its formulas work with, when each is of the kind =C5*D5 (two or more cells, all in one row)."""
    found = set()
    for c in row:
        c = c.strip()
        if not c.startswith("=") or re.search(r'[:!$"]', c):
            continue
        refs = re.findall(r"(?<![A-Za-z0-9_.])([A-Za-z]{1,3})(\d+)(?![\w(])", c)
        if len({k.upper() for k, _ in refs}) >= 2 and len({n for _, n in refs}) == 1:
            found.add(int(refs[0][1]))
    return found.pop() if len(found) == 1 else None


def _lost_rows(rows: list[list[str]]) -> list[list[str]]:
    """A model that plans an empty row between groups counts it in its formulas, and now and then forgets to write it: from there on
    every line would work with the line below it. The rows go back in, but only when that makes all such formulas right."""
    want = [_own_row(r) for r in rows]
    if sum(w is not None for w in want) < 3 or all(w in (None, n) for n, w in enumerate(want, 1)):
        return rows
    out, checked = [], []
    for row, w in zip(rows, want):
        gap = w - len(out) - 1 if w is not None else 0
        if 0 < gap <= 3:
            out += [[""] for _ in range(gap)]
        out.append(row)
        if w is not None:
            checked.append(w == len(out))
    return out if all(checked) else rows


def _rows(text: str, sep: str) -> list[list[str]]:
    """Rows of separated text. As CSV, and a formula may hold commas and quotes as models write them: =IF(A1>1, "yes", "no")."""
    rows, row, i, n = [], [], 0, len(text)
    while i <= n:
        while i < n and text[i] == " ":
            i += 1
        if i < n and text[i] == '"':
            cell, i = "", i + 1
            while i < n:
                if text[i] == '"':
                    if text[i + 1:i + 2] != '"':
                        i += 1
                        break
                    i += 1
                cell += text[i]
                i += 1
            while i < n and text[i] not in (sep, "\n"):   # what stands behind the closing quote belongs to it
                cell += text[i]
                i += 1
        else:
            at, deep, quoted, formula = i, 0, False, text[i:i + 1] == "="
            while i < n and text[i] != "\n" and (text[i] != sep or formula and (deep > 0 or quoted)):
                if formula:
                    quoted ^= text[i] == '"'
                    deep += 0 if quoted else (text[i] == "(") - (text[i] == ")")
                i += 1
            cell = text[at:i]
        row.append(cell.strip())
        if i >= n or text[i] == "\n":
            rows.append(row)
            row = []
            if i >= n:
                break
        i += 1
    return rows


def value(text: str) -> tuple:
    """("t", text) ("n", number, style) ("f", formula) or ("", ) for an empty cell."""
    s = text.strip()
    if not s:
        return ("",)
    if s[0] == "=" and len(s) > 1:
        return ("t", s) if UNSAFE.search(s) or len(s) > 8000 else ("f", s[1:])
    if (d := re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)(?:[ T](\d\d):(\d\d)(?::\d\d)?)?", s)):
        try:
            t = datetime.datetime(*(int(v) for v in d.groups(default="0")))
            if t.year >= 1901:
                gone = t - datetime.datetime(1899, 12, 30)
                return ("n", gone.days + gone.seconds / 86400 if d[4] else gone.days, DAYTIME if d[4] else DAY)
        except ValueError:
            pass
        return ("t", s)
    style, n = 0, s
    if (m := re.fullmatch(r"([+-]?)([$\u20ac\u00a3])\s?(.+)", s)):
        style, n = 2 + list(MONEY).index(m[2]), m[1] + m[3]
    elif s.endswith("%"):
        n = s[:-1].strip()
        style = PCT2 if "." in n else PCT
    digits = re.sub(r"\D", "", n.split("e")[0].split("E")[0])
    if not digits or not NUM.match(n) or len(digits) > 15 or (re.match(r"[+-]?0\d", n)) or n.startswith("+"):
        return ("t", s)   # also phone numbers, article numbers with leading zeros and long ids
    v = float(n.replace(",", ""))
    if style in (PCT, PCT2):
        v = round(v / 100, 12)
    return ("n", int(v) if v == int(v) and abs(v) < 1e15 else v, style)


def col(n: int) -> str:
    s = ""
    while n >= 0:
        s, n = chr(65 + n % 26) + s, n // 26 - 1
    return s


def _colnum(s: str) -> int:
    n = 0
    for c in s.upper():
        n = n * 26 + ord(c) - 64
    return n - 1


class Calc:
    """Works out simple formulas (+ - * / ^ %, comparisons, SUM, AVERAGE, MIN, MAX, COUNT, COUNTA, ROUND, ABS, IF,
    SUMIF, COUNTIF, AVERAGEIF), so the
    numbers show in a preview and in Excel's protected view. What it can't do it leaves to Excel: result() is None then."""

    TOK = re.compile(r"\s*(?:(?P<num>\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+)|(?P<str>\"(?:[^\"]|\"\")*\")|(?P<ref>(?:(?:'(?:[^']|'')+'|[A-Za-z_][\w.]*)!)?(?:\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?|\$?[A-Za-z]{1,3}:\$?[A-Za-z]{1,3})(?![\w(]))"
                     r"|(?P<fn>[A-Za-z][A-Za-z0-9.]*)\s*(?=\()|(?P<op><=|>=|<>|[-+*/^%&=<>(),]))")

    def __init__(self, book: list[tuple[str, list[list[tuple]]]]):
        self.book = {n.lower(): rows for n, rows in book}
        self.done: dict = {}
        self.depth = 0

    def cell(self, sheet: str, r: int, c: int):
        rows = self.book[sheet]
        v = rows[r][c] if r < len(rows) and c < len(rows[r]) else ("",)
        return None if v[0] == "" else v[1] if v[0] != "f" else self.result(sheet, r, c)

    def result(self, sheet: str, r: int, c: int):
        key = (sheet, r, c)
        if key not in self.done:
            self.done[key] = ArithmeticError("goes in circles")
            self.depth += 1
            try:
                if self.depth > 100:
                    raise ArithmeticError("too deep")
                self.done[key] = self.run(sheet, self.book[sheet][r][c][1])
            except (ArithmeticError, ValueError, KeyError, IndexError, TypeError) as e:
                self.done[key] = ArithmeticError(str(e))
            finally:
                self.depth -= 1
        v = self.done[key]
        if isinstance(v, ArithmeticError):
            raise v
        return v

    def show(self, sheet: str, r: int, c: int):
        try:
            v = self.result(sheet.lower(), r, c)
        except ArithmeticError:
            return None
        return v if isinstance(v, (int, float, str, bool)) else None

    def run(self, sheet: str, text: str):
        toks, at = [], 0
        while at < len(text.rstrip()):
            m = self.TOK.match(text, at)
            if not m:
                raise ValueError("unknown")
            toks.append((m.lastgroup, m[m.lastgroup]))
            at = m.end()
        self_, pos = self, [0]
        peek = lambda: toks[pos[0]] if pos[0] < len(toks) else (None, None)  # noqa: E731

        def take(op):
            if peek() != ("op", op):
                raise ValueError(op)
            pos[0] += 1

        def num(v):
            if v is None:
                return 0
            if isinstance(v, list) or isinstance(v, str):
                raise ValueError("not a number")
            return v

        def left(ops, below):
            v = below()
            while peek()[0] == "op" and peek()[1] in ops:
                op = peek()[1]
                pos[0] += 1
                v = ops[op](v, below())
            return v

        text_of = lambda v: "" if v is None else f"{v:.15g}" if isinstance(v, float) else str(v)  # noqa: E731
        compare = lambda: left({"=": lambda a, b: a == b, "<>": lambda a, b: a != b, "<": lambda a, b: num(a) < num(b), ">": lambda a, b: num(a) > num(b),  # noqa: E731
                                "<=": lambda a, b: num(a) <= num(b), ">=": lambda a, b: num(a) >= num(b)}, join)
        join = lambda: left({"&": lambda a, b: text_of(a) + text_of(b)}, add)  # noqa: E731
        add = lambda: left({"+": lambda a, b: num(a) + num(b), "-": lambda a, b: num(a) - num(b)}, times)  # noqa: E731
        times = lambda: left({"*": lambda a, b: num(a) * num(b), "/": lambda a, b: num(a) / num(b)}, power)  # noqa: E731

        def pow_(a, b):
            if abs(num(b)) > 400 or abs(num(a)) > 1e15:
                raise ValueError("too big")
            return float(num(a)) ** num(b)

        power = lambda: left({"^": pow_}, unary)  # noqa: E731

        def unary():
            k, v = peek()
            if k == "op" and v in "+-":
                pos[0] += 1
                n = num(unary())
                return -n if v == "-" else n
            out = atom()
            while peek() == ("op", "%"):
                pos[0] += 1
                out = num(out) / 100
            return out

        def atom():
            k, v = peek()
            pos[0] += 1
            if k == "num":
                return float(v) if re.search(r"[.eE]", v) else int(v)
            if k == "str":
                return v[1:-1].replace('""', '"')
            if k == "ref":
                return self_.ref(sheet, v)
            if (k, v) == ("op", "("):
                out = compare()
                take(")")
                return out
            if k == "fn":
                take("(")
                args = []
                if peek() != ("op", ")"):
                    args.append(compare())
                    while peek() == ("op", ","):
                        pos[0] += 1
                        args.append(compare())
                take(")")
                return self_.call(v.upper(), args)
            raise ValueError("unknown")

        out = compare()
        if pos[0] != len(toks) or isinstance(out, list):
            raise ValueError("unknown")
        return out

    def ref(self, sheet: str, text: str):
        if "!" in text:
            s, text = text.rsplit("!", 1)
            sheet = s.strip("'").replace("''", "'").lower()
            if sheet not in self.book:
                raise ValueError("no such sheet")
        whole = re.fullmatch(r"([A-Za-z]+):([A-Za-z]+)", text.replace("$", ""))  # A:A is all of column A
        if whole:
            text = f"{whole[1]}1:{whole[2]}{max(1, len(self.book[sheet]))}"
        at = [(int(m[2]) - 1, _colnum(m[1])) for m in re.finditer(r"([A-Za-z]+)(\d+)", text.replace("$", ""))]
        if any(r < 0 for r, _ in at):
            raise ValueError("row 0")
        if len(at) == 1:
            return self.cell(sheet, *at[0])
        (r1, c1), (r2, c2) = at
        r1, r2, c1, c2 = min(r1, r2), max(r1, r2), min(c1, c2), max(c1, c2)
        r2 = min(r2, len(self.book[sheet]) - 1)
        if (r2 - r1 + 1) * (c2 - c1 + 1) > 2_000_000:
            raise ValueError("too big")
        return [self.cell(sheet, r, c) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)]

    @staticmethod
    def test(rule):
        """What the second part of SUMIF and COUNTIF asks for: "Food", 5, ">10". Wildcards are left to Excel."""
        m = re.fullmatch(r"(<=|>=|<>|=|<|>)?(.*)", rule, re.S) if isinstance(rule, str) else None
        op, want = (m[1] or "=", m[2].strip()) if m else ("=", rule)
        if isinstance(want, str):
            if re.search(r"[*?~]", want):
                raise ValueError("wildcard")
            try:
                want = float(want)
            except ValueError:
                want = want.casefold()
        number = isinstance(want, (int, float))
        if op in ("=", "<>"):
            same = lambda v: (isinstance(v, (int, float)) and v == want) if number else ("" if v is None else str(v).casefold()) == want  # noqa: E731
            return same if op == "=" else lambda v: not same(v)
        if not number:
            raise ValueError("not a number")
        return lambda v: isinstance(v, (int, float)) and {"<": v < want, ">": v > want, "<=": v <= want, ">=": v >= want}[op]

    @staticmethod
    def call(fn: str, args: list):
        if fn in ("SUMIF", "COUNTIF", "AVERAGEIF"):
            where, good = args[0] if isinstance(args[0], list) else [args[0]], Calc.test(args[1])
            what = args[2] if len(args) > 2 and fn != "COUNTIF" else where
            what = what if isinstance(what, list) else [what]
            if len(what) != len(where):
                raise ValueError("different sizes")
            hits = [w for v, w in zip(where, what) if good(v)]
            hit = [w for w in hits if isinstance(w, (int, float)) and not isinstance(w, bool)]
            return len(hits) if fn == "COUNTIF" else sum(hit) if fn == "SUMIF" else sum(hit) / len(hit)
        flat = [v for a in args for v in (a if isinstance(a, list) else [a])]
        nums = [v for v in flat if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if fn == "SUM":
            return round(sum(nums), 10)
        if fn == "COUNT":
            return len(nums)
        if fn == "COUNTA":
            return sum(v is not None for v in flat)
        if fn in ("AVERAGE", "MIN", "MAX"):
            return (sum(nums) / len(nums)) if fn == "AVERAGE" else (min(nums, default=0) if fn == "MIN" else max(nums, default=0))
        if fn == "ABS" and len(args) == 1:
            return abs(args[0] or 0)
        if fn == "ROUND" and len(args) == 2:
            q = 10 ** int(args[1])
            v = (args[0] or 0) * q
            return (int(abs(v) + .5 + 1e-9) / q) * (1 if v >= 0 else -1)
        if fn == "IF" and len(args) in (2, 3):
            return args[1] if args[0] else args[2] if len(args) == 3 else False
        raise ValueError(f"{fn} is left to Excel")


def _worked(book: list[tuple[str, list[list[str]]]]):
    """[(name, cells, style of each column's numbers)] and the Calc for them."""
    cells = [(n, [[value(c) for c in r] for r in rows]) for n, rows in book]
    out = []
    for n, rows in cells:
        kinds: dict[int, int] = {}
        for r in rows:
            for c, v in enumerate(r):
                if v[0] == "n" and v[2] and v[2] < DAY:
                    kinds.setdefault(c, v[2])
        for c in range(max((len(r) for r in rows), default=0)):   # =B2*C2 with money in C is money; a share of it isn't
            found = [_formula_style(rows, r[c][1]) for r in rows if c not in kinds and c < len(r) and r[c][0] == "f"]
            if any(found):
                kinds[c] = next(f for f in found if f)
        out.append((n, rows, kinds))
    return out, Calc(cells)


def _formula_style(rows: list[list[tuple]], text: str) -> int:
    if "/" in text or "!" in text or re.match(r"\s*(COUNT|IF)", text, re.I):
        return 0
    for m in re.finditer(r"([A-Z]{1,3})\$?(\d+)", text.upper()):
        c, r = _colnum(m[1]), int(m[2]) - 1
        v = rows[r][c] if 0 <= r < len(rows) and c < len(rows[r]) else ("",)
        if v[0] == "n" and 2 <= v[2] <= 4:
            return v[2]
    return 0


def shown(v, style: int = 0) -> str:
    """A number as the sheet shows it, for the preview."""
    if isinstance(v, bool) or isinstance(v, str):
        return str(v).upper() if isinstance(v, bool) else v
    if style in (2, 3, 4):
        return f"{'-' if v < 0 else ''}{list(MONEY)[style - 2]}{abs(v):,.2f}"
    if style == PCT:
        return f"{v * 100:.0f}%"
    if style == PCT2:
        return f"{v * 100:.2f}%"
    if style in (DAY, DAYTIME):
        t = datetime.datetime(1899, 12, 30) + datetime.timedelta(minutes=round(v * 1440))
        return t.strftime("%Y-%m-%d" if style == DAY else "%Y-%m-%d %H:%M")
    return f"{v:.10g}"


def view(text: str, max_rows: int = 200) -> list[dict]:
    """The sheets as rows of what one sees, for the card in the chat."""
    book, calc = _worked(sheets(text))
    out = []
    for n, rows, kinds in book:
        def look(v, r, c, n=n, kinds=kinds):
            if v[0] == "f":
                got = calc.show(n, r, c)
                return {"v": shown(got, kinds.get(c, 0)) if got is not None else f"={v[1]}", "f": f"={v[1]}"}
            return {"v": "" if v[0] == "" else v[1] if v[0] == "t" else shown(v[1], v[2]), **({"n": 1} if v[0] == "n" else {})}
        out.append({"name": n, "count": len(rows), "rows": [[look(v, r, c) for c, v in enumerate(row)] for r, row in enumerate(rows[:max_rows])]})
    return out


def to_xlsx(book: list[tuple[str, list[list[str]]]]) -> bytes:
    book, calc = _worked(book)
    s = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    files, names = {}, []
    for k, (n, rows, kinds) in enumerate(book):
        wide: dict[int, int] = {}
        lines = []
        for r, row in enumerate(rows):
            cs = []
            for c, v in enumerate(row):
                at, head = f"{col(c)}{r + 1}", r == 0 and len(rows) > 1
                if v[0] == "":
                    if head:
                        cs.append(f'<c r="{at}" s="1"/>')
                    continue
                if v[0] == "t":
                    cs.append(f'<c r="{at}" t="inlineStr"{" s=%s1%s" % ((chr(34),) * 2) if head else ""}><is><t xml:space="preserve">{x(v[1][:32767])}</t></is></c>')
                    size = max(len(ln) for ln in v[1].split("\n"))
                elif v[0] == "n":
                    cs.append(f'<c r="{at}" s="{v[2] or (1 if head else 0)}"><v>{v[1]!r}</v></c>')
                    size = len(shown(v[1], v[2]))
                else:
                    got, style = calc.show(n, r, c), kinds.get(c, 0)
                    kind = "b" if isinstance(got, bool) else "str" if isinstance(got, str) else ""
                    cs.append(f'<c r="{at}" s="{style}"{f" t={chr(34)}{kind}{chr(34)}" if kind else ""}><f>{x(v[1])}</f>'
                              + ("" if got is None else f"<v>{int(got) if isinstance(got, bool) else x(got) if isinstance(got, str) else repr(got)}</v>") + "</c>")
                    size = len(shown(got, style)) if got is not None else 10
                wide[c] = max(wide.get(c, 0), size)
            lines.append(f'<row r="{r + 1}">{"".join(cs)}</row>')
        cols = "".join(f'<col min="{c + 1}" max="{c + 1}" width="{min(60, max(9, w * 1.1 + 2)):.1f}" customWidth="1"/>' for c, w in sorted(wide.items()))
        pane = '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>' if len(rows) > 1 else ""
        files[f"xl/worksheets/sheet{k + 1}.xml"] = (XML + f'<worksheet xmlns="{s}"><sheetViews><sheetView workbookViewId="0"{" tabSelected=%s1%s" % ((chr(34),) * 2) if k == 0 else ""}>{pane}</sheetView></sheetViews>'
                                                    f'<sheetFormatPr defaultRowHeight="15"/>{f"<cols>{cols}</cols>" if cols else ""}<sheetData>{"".join(lines)}</sheetData></worksheet>')
        names.append(n)
    own = {f: 164 + i for i, f in enumerate(f for f in FORMATS if f and f != "0%" and f != "0.00%")}
    fmt = lambda f: 0 if f is None else {"0%": 9, "0.00%": 10}.get(f) or own[f]  # noqa: E731
    styles = (XML + f'<styleSheet xmlns="{s}"><numFmts count="{len(own)}">' + "".join(f'<numFmt numFmtId="{i}" formatCode="{x(f)}"/>' for f, i in own.items()) + "</numFmts>"
              '<fonts count="2"><font><sz val="11"/><name val="Calibri"/><family val="2"/></font><font><b/><sz val="11"/><name val="Calibri"/><family val="2"/></font></fonts>'
              '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FFE8ECF1"/><bgColor indexed="64"/></patternFill></fill></fills>'
              '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
              f'<cellXfs count="{len(FORMATS)}">' + "".join(f'<xf numFmtId="{fmt(f)}" fontId="{int(i == 1)}" fillId="{2 if i == 1 else 0}" borderId="0" xfId="0"'
                                                            + (' applyFont="1" applyFill="1"/>' if i == 1 else ' applyNumberFormat="1"/>' if f else "/>") for i, f in enumerate(FORMATS))
              + '</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')
    main = "application/vnd.openxmlformats-officedocument.spreadsheetml."
    return _zip({
        "[Content_Types].xml": _types([("/xl/workbook.xml", main + "sheet.main+xml"), ("/xl/styles.xml", main + "styles+xml"), *((f"/xl/worksheets/sheet{k + 1}.xml", main + "worksheet+xml") for k in range(len(names))), CORE]),
        "_rels/.rels": _rels([("rId1", "officeDocument", "xl/workbook.xml"), CORE_REL]), "docProps/core.xml": _core(names[0]),
        "xl/workbook.xml": XML + f'<workbook xmlns="{s}" xmlns:r="{REL}"><sheets>' + "".join(f'<sheet name="{x(n)}" sheetId="{k + 1}" r:id="rId{k + 1}"/>' for k, n in enumerate(names)) + '</sheets><calcPr calcId="191029" fullCalcOnLoad="1"/></workbook>',
        "xl/_rels/workbook.xml.rels": _rels([*((f"rId{k + 1}", "worksheet", f"worksheets/sheet{k + 1}.xml") for k in range(len(names))), (f"rId{len(names) + 1}", "styles", "styles.xml")]),
        "xl/styles.xml": styles, **files})


# ---------------------------------------------------------------------- PowerPoint

A, P = "http://schemas.openxmlformats.org/drawingml/2006/main", "http://schemas.openxmlformats.org/presentationml/2006/main"
SW, SH = 12192000, 6858000   # 16:9
EDGE = 640080


def slides(text: str) -> list[tuple[list, list]]:
    """[(title runs, blocks)]: a slide starts at each # heading (or ## when there is no more than one #), or at a line ---."""
    parts = blocks(text)
    ones = sum(b[0] == "h" and b[1] == 1 for b in parts)
    top = 1 if ones > 1 else 2 if any(b[0] == "h" and b[1] == 2 for b in parts) else 1
    out = []
    for b in parts:
        if b[0] == "h" and b[1] <= top:
            if out and not out[-1][0] and not out[-1][1]:
                out.pop()   # the --- before this heading
            out.append((re_slide(b[2]), []))
        elif b[0] in ("hr", "new"):
            if out and (out[-1][0] or out[-1][1]):
                out.append(([], []))
        else:
            if not out:
                out.append(([], []))
            out[-1][1].append(b)
    out = [s for s in out if s[0] or s[1]]
    return out or [([{"t": " "}], [])]


def re_slide(runs: list[dict]) -> list[dict]:
    """The title without a "Slide 3:" in front."""
    if runs:
        runs = [{**runs[0], "t": re.sub(r"^\s*slide\s+\d+\s*[:.\u2013-]\s*", "", runs[0]["t"], flags=re.I)}, *runs[1:]]
    return runs if _plain(runs).strip() else [{"t": " "}]


def _a_runs(runs: list[dict], pt: float, links: dict, color="1D2126", bold=False) -> str:
    out = []
    for r in runs:
        link = f'<a:hlinkClick r:id="{links.setdefault(r["u"], f"rIdL{len(links) + 1}")}"/>' if r.get("u") else ""
        pr = (f'<a:rPr lang="en-US" sz="{int(pt * 100)}"{" b=%s1%s" % ((chr(34),) * 2) if r.get("b") or bold else ""}{" i=%s1%s" % ((chr(34),) * 2) if r.get("i") else ""}'
              f'{" strike=%ssngStrike%s" % ((chr(34),) * 2) if r.get("s") else ""} dirty="0"><a:solidFill><a:srgbClr val="{color}"/></a:solidFill>'
              + ('<a:latin typeface="Consolas"/>' if r.get("c") else "") + link + "</a:rPr>")
        out.append("<a:br/>".join(f"<a:r>{pr}<a:t>{x(t)}</a:t></a:r>" if t else "" for t in r["t"].split("\n")))
    return "".join(out)


def _box(n: int, name: str, at: tuple, paras: str, anchor="t") -> str:
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{n}" name="{name}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr><p:spPr><a:xfrm><a:off x="{at[0]}" y="{at[1]}"/><a:ext cx="{at[2]}" cy="{at[3]}"/></a:xfrm>'
            f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr><p:txBody><a:bodyPr wrap="square" lIns="0" tIns="0" rIns="0" bIns="0" anchor="{anchor}"><a:normAutofit/></a:bodyPr><a:lstStyle/>{paras or "<a:p/>"}</p:txBody></p:sp>')


def _slide(title: list, parts: list, pics: list, first: bool, media: list, links: dict) -> str:
    parts = _depths(parts)
    words = [b for b in parts if b[0] in ("p", "li", "quote", "h", "code") or b[0] == "pic" and not (b[1] < len(pics) and pics[b[1]])]
    things = [b for b in parts if b not in words and b[0] in ("table", "pic")]
    wide = SW - 2 * EDGE
    if first and not things and len(_plain([r for b in words for r in (b[1] if b[0] == "p" else b[-1] if isinstance(b[-1], list) else [])])) < 220 and not any(b[0] in ("li", "code") for b in words):
        paras = "".join(f'<a:p><a:pPr algn="ctr"/>{_a_runs(b[1] if b[0] in ("p", "quote") else b[2], 22, links, "4B545E")}</a:p>' for b in words if b[0] in ("p", "quote", "h"))
        shapes = [_box(2, "Title", (EDGE, 1900000, wide, 1500000), f'<a:p><a:pPr algn="ctr"/>{_a_runs(title, 44, links, "11151A", True)}</a:p>', "b"), _box(3, "Subtitle", (EDGE, 3600000, wide, 1500000), paras)]
    else:
        shapes = [_box(2, "Title", (EDGE, 420000, wide, 760000), f'<a:p>{_a_runs(title, 32 if len(_plain(title)) < 50 else 26, links, "11151A", True)}</a:p>', "ctr")]
        top, tall = 1330000, SH - 1330000 - 420000
        col_w = wide if not things or not words else (wide - 360000) // 2
        if words:
            # the size that fits: lines at 20 pt over what the box holds
            chars = col_w / 12700 / (20 * .5)
            lines = sum(sum(max(1, -(-len(ln) // max(8, int(chars - 3 * (b[1] if b[0] == "li" else 0))))) for ln in (b[1] if b[0] == "code" else b[2] if b[0] == "pic" else _plain(b[-1])).split("\n")) + .35 for b in words)
            pt = max(10, min(20, 20 * (tall / 12700 / (20 * 1.25) / max(lines, 1)) ** .6))
            paras = []
            for b in words:
                gap = f'<a:spcAft><a:spcPts val="{int(pt * 35)}"/></a:spcAft>'
                if b[0] == "li":
                    left = 285750 * (b[1] + 1)
                    paras.append(f'<a:p><a:pPr marL="{left}" indent="-285750">{gap}' + ('<a:buFont typeface="Arial"/><a:buChar char="&#8226;"/>' if b[2] is None else f'<a:buFont typeface="+mj-lt"/><a:buAutoNum type="arabicPeriod" startAt="{max(1, min(32767, b[2]))}"/>')
                                 + f"</a:pPr>{_a_runs(b[3], pt, links)}</a:p>")
                elif b[0] in ("code", "pic"):
                    paras.append(f'<a:p><a:pPr>{gap}<a:buNone/></a:pPr>{_a_runs([{"t": b[1] if b[0] == "code" else b[2], "c": True}], pt * .8, links)}</a:p>')
                else:
                    paras.append(f'<a:p><a:pPr>{gap}<a:buNone/></a:pPr>{_a_runs(b[2] if b[0] == "h" else b[1], pt * (1.1 if b[0] == "h" else 1), links, "4B545E" if b[0] == "quote" else "1D2126", b[0] == "h")}</a:p>')
            shapes.append(_box(3, "Text", (EDGE, top, col_w, tall), "".join(paras)))
        left = EDGE if not words else EDGE + wide - col_w
        for k, b in enumerate(things):
            each = (tall - 200000 * (len(things) - 1)) // len(things)
            y, n = top + k * (each + 200000), 4 + k
            if b[0] == "pic":
                data, w, h = pics[b[1]]
                media.append(data)
                kx = min(col_w / w, each / h)
                cx, cy = int(w * kx), int(h * kx)
                shapes.append(f'<p:pic><p:nvPicPr><p:cNvPr id="{n}" name="Diagram {n}"/><p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr><p:blipFill><a:blip r:embed="rIdP{len(media)}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
                              f'<p:spPr><a:xfrm><a:off x="{left + (col_w - cx) // 2}" y="{y + (each - cy) // 2}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>')
                continue
            rows = [b[1], *b[2]]
            rh = min(420000, each // max(1, len(rows)))
            pt = max(8, min(16, rh / 12700 * .48, 150 / len(b[1])))
            line = "".join(f'<a:{e} w="6350"><a:solidFill><a:srgbClr val="CFD4DA"/></a:solidFill></a:{e}>' for e in ("lnL", "lnR", "lnT", "lnB"))
            grid = "".join(f'<a:tr h="{rh}">' + "".join(f'<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p><a:pPr algn="{dict(left="l", right="r", center="ctr")[al]}"/>{_a_runs(c, pt, links, bold=i == 0)}</a:p></a:txBody>'
                                                        f'<a:tcPr anchor="ctr">{line}<a:solidFill><a:srgbClr val="{"E8ECF1" if i == 0 else "FFFFFF"}"/></a:solidFill></a:tcPr></a:tc>' for c, al in zip(r, b[3])) + "</a:tr>" for i, r in enumerate(rows))
            shapes.append(f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{n}" name="Table {n}"/><p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/></p:nvGraphicFramePr>'
                          f'<p:xfrm><a:off x="{left}" y="{y}"/><a:ext cx="{col_w}" cy="{rh * len(rows)}"/></p:xfrm><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table"><a:tbl><a:tblPr firstRow="1"/>'
                          f'<a:tblGrid>{f"<a:gridCol w={chr(34)}{col_w // len(b[1])}{chr(34)}/>" * len(b[1])}</a:tblGrid>{grid}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>')
    return XML + f'<p:sld xmlns:a="{A}" xmlns:r="{REL}" xmlns:p="{P}"><p:cSld>{_tree("".join(shapes))}</p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>'


def _tree(shapes: str) -> str:
    return ('<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
            + shapes + "</p:spTree>")


def _theme() -> str:
    sys_ = '<a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1><a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1>'
    rest = "".join(f'<a:{k}><a:srgbClr val="{v}"/></a:{k}>' for k, v in (("dk2", "11151A"), ("lt2", "E8ECF1"), ("accent1", "4D7C0F"), ("accent2", "1A5FB4"), ("accent3", "C2410C"), ("accent4", "7C3AED"),
                                                                         ("accent5", "0F766E"), ("accent6", "B45309"), ("hlink", "1A5FB4"), ("folHlink", "7C3AED")))
    font = lambda f: f'<a:latin typeface="{f}"/><a:ea typeface=""/><a:cs typeface=""/>'  # noqa: E731
    fill = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    return (XML + f'<a:theme xmlns:a="{A}" name="Plain"><a:themeElements><a:clrScheme name="Plain">{sys_}{rest}</a:clrScheme><a:fontScheme name="Plain"><a:majorFont>{font("Calibri")}</a:majorFont><a:minorFont>{font("Calibri")}</a:minorFont></a:fontScheme>'
            f'<a:fmtScheme name="Plain"><a:fillStyleLst>{fill * 3}</a:fillStyleLst><a:lnStyleLst>' + "".join(f'<a:ln w="{w}">{fill}</a:ln>' for w in (6350, 12700, 19050))
            + f'</a:lnStyleLst><a:effectStyleLst>{"<a:effectStyle><a:effectLst/></a:effectStyle>" * 3}</a:effectStyleLst><a:bgFillStyleLst>{fill * 3}</a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>')


def to_pptx(parts: list[tuple[list, list]], pics: list, title: str) -> bytes:
    files, n_media = {}, 0
    for k, (head, body) in enumerate(parts, 1):
        media, links = [], {}
        files[f"ppt/slides/slide{k}.xml"] = _slide(head, body, pics, k == 1, media, links)
        rels = [("rId1", "slideLayout", "../slideLayouts/slideLayout1.xml"), *((rid, "hyperlink", u, True) for u, rid in links.items())]
        for i, data in enumerate(media, 1):
            n_media += 1
            files[f"ppt/media/image{n_media}.png"] = data
            rels.append((f"rIdP{i}", "image", f"../media/image{n_media}.png"))
        files[f"ppt/slides/_rels/slide{k}.xml.rels"] = _rels(rels)
    ns = f'xmlns:a="{A}" xmlns:r="{REL}" xmlns:p="{P}"'
    level = "".join(f'<a:lvl{i}pPr><a:defRPr sz="1800"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill><a:latin typeface="+mn-lt"/></a:defRPr></a:lvl{i}pPr>' for i in range(1, 10))
    main = "application/vnd.openxmlformats-officedocument.presentationml."
    n = len(parts)
    return _zip({
        "[Content_Types].xml": _types([("/ppt/presentation.xml", main + "presentation.main+xml"), ("/ppt/slideMasters/slideMaster1.xml", main + "slideMaster+xml"), ("/ppt/slideLayouts/slideLayout1.xml", main + "slideLayout+xml"),
                                       ("/ppt/theme/theme1.xml", "application/vnd.openxmlformats-officedocument.theme+xml"), *((f"/ppt/slides/slide{k}.xml", main + "slide+xml") for k in range(1, n + 1)), CORE]),
        "_rels/.rels": _rels([("rId1", "officeDocument", "ppt/presentation.xml"), CORE_REL]), "docProps/core.xml": _core(title),
        "ppt/presentation.xml": XML + f'<p:presentation {ns}><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst><p:sldIdLst>'
        + "".join(f'<p:sldId id="{255 + k}" r:id="rId{k + 1}"/>' for k in range(1, n + 1)) + f'</p:sldIdLst><p:sldSz cx="{SW}" cy="{SH}"/><p:notesSz cx="{SH}" cy="9144000"/></p:presentation>',
        "ppt/_rels/presentation.xml.rels": _rels([("rId1", "slideMaster", "slideMasters/slideMaster1.xml"), *((f"rId{k + 1}", "slide", f"slides/slide{k}.xml") for k in range(1, n + 1)), (f"rId{n + 2}", "theme", "theme/theme1.xml")]),
        "ppt/slideMasters/slideMaster1.xml": XML + f'<p:sldMaster {ns}><p:cSld><p:bg><p:bgPr><a:solidFill><a:schemeClr val="bg1"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>{_tree("")}</p:cSld>'
        '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
        f'<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst><p:txStyles><p:titleStyle>{level}</p:titleStyle><p:bodyStyle>{level}</p:bodyStyle><p:otherStyle>{level}</p:otherStyle></p:txStyles></p:sldMaster>',
        "ppt/slideMasters/_rels/slideMaster1.xml.rels": _rels([("rId1", "slideLayout", "../slideLayouts/slideLayout1.xml"), ("rId2", "theme", "../theme/theme1.xml")]),
        "ppt/slideLayouts/slideLayout1.xml": XML + f'<p:sldLayout {ns} type="blank" preserve="1"><p:cSld name="Blank">{_tree("")}</p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>',
        "ppt/slideLayouts/_rels/slideLayout1.xml.rels": _rels([("rId1", "slideMaster", "../slideMasters/slideMaster1.xml")]),
        "ppt/theme/theme1.xml": _theme(), **files})
