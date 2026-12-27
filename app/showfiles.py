"""Showing the files an AI made: the pictures, 3D models, videos, pages and texts of a Lab test or a chat.

A `Shows` gives out tickets. A ticket is a long random name for one folder (or some files of one); the page puts it
in an address (/api/show/<ticket>/<file>) and needs no sign-in there, because a page a model wrote runs without the
person's sign-in: it lives in a sandbox of its own (PAGE_CSP), can't reach the app, its cookies or the network, and
may load only files of the same ticket. Tickets end two hours after their last use and with the program.
Standard library only."""

from __future__ import annotations

import os
import re
import secrets
import threading
import time
from pathlib import Path

ROOT = "/api/show/"
LIFE = 2 * 3600
MAX_TICKETS = 2000
MAX_LISTED = 500
CHUNK = 256 * 1024

KINDS = {
    "model": (".stl", ".obj", ".ply", ".glb", ".gltf", ".3mf"),
    "cad": (".step", ".stp", ".iges", ".igs", ".brep", ".brp", ".dxf"),   # drawn by cad.drawn, when asked for with ?as=view
    "page": (".html", ".htm"),
    "picture": (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".avif", ".ico"),
    "video": (".mp4", ".webm", ".m4v", ".mov", ".ogv"),
    "audio": (".mp3", ".wav", ".ogg", ".oga", ".m4a", ".flac", ".opus", ".aac"),
    "table": (".csv", ".tsv"),
    "text": (".txt", ".md", ".py", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".json", ".jsonl", ".css", ".xml", ".yml", ".yaml", ".toml", ".ini", ".cfg",
             ".sh", ".ps1", ".bat", ".cmd", ".sql", ".c", ".h", ".cpp", ".hpp", ".cs", ".java", ".go", ".rs", ".rb", ".php", ".lua", ".r",
             ".kt", ".swift", ".log", ".srt", ".vtt", ".tex", ".scad", ".mtl", ".dot", ".mmd", ".glsl", ".diff", ".patch"),
}
KIND_OF = {ext: kind for kind, exts in KINDS.items() for ext in exts}
BEST = ("model", "cad", "page", "picture", "video", "audio", "table", "text")   # what a preview shows first

TYPES = {".html": "text/html; charset=utf-8", ".htm": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8", ".json": "application/json", ".svg": "image/svg+xml",
         ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
         ".avif": "image/avif", ".ico": "image/x-icon", ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/mp4", ".webm": "video/webm", ".ogv": "video/ogg",
         ".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg", ".m4a": "audio/mp4",
         ".aac": "audio/aac", ".flac": "audio/flac", ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf", ".wasm": "application/wasm",
         ".gltf": "model/gltf+json", ".glb": "model/gltf-binary"}
# what a page of a chat may load from its own folder besides itself
PARTS = {".js", ".mjs", ".css", ".json", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp3", ".wav", ".ogg", ".mp4", ".webm", ".woff", ".woff2",
         ".ttf", ".wasm", ".glb", ".gltf", ".bin", ".obj", ".mtl", ".stl", ".csv"}

# In a sandbox localStorage throws, and many small games stop there. They get one that forgets.
# WebRTC isn't covered by page rules in Chromium, so it is taken away too (a page that really tries can get it back;
# there is nothing of the person's in the sandbox that it could send).
SHIM = (b"<script>(()=>{for(const n of['RTCPeerConnection','webkitRTCPeerConnection'])try{Object.defineProperty(window,n,{value:undefined})}catch{}"
        b"for(const n of['localStorage','sessionStorage']){try{window[n].length}catch{const m=new Map();"
        b"Object.defineProperty(window,n,{value:{getItem:k=>m.has(String(k))?m.get(String(k)):null,setItem:(k,v)=>{m.set(String(k),String(v))},"
        b"removeItem:k=>{m.delete(String(k))},clear:()=>m.clear(),key:i=>[...m.keys()][i]??null,get length(){return m.size}}})}}})()</script>")


def kind_of(name: str) -> str:
    return KIND_OF.get(os.path.splitext(name)[1].lower(), "other")


def page_csp(host: str, ticket: str) -> str:
    """The rules for everything under a ticket: an own sandbox, and nothing to load but the ticket's own files."""
    host = host if re.fullmatch(r"[A-Za-z0-9.:\[\]_-]{1,255}", host or "") else ""
    own = f"http://{host}{ROOT}{ticket}/ https://{host}{ROOT}{ticket}/" if host and re.fullmatch(r"[\w-]{20,}", ticket) else "'none'"
    if own == "'none'":
        return "sandbox; default-src 'none'; frame-ancestors 'self'"
    return ("sandbox allow-scripts allow-pointer-lock; default-src 'none'; "
            f"script-src 'unsafe-inline' 'unsafe-eval' 'wasm-unsafe-eval' blob: data: {own}; style-src 'unsafe-inline' {own}; "
            f"img-src data: blob: {own}; media-src data: blob: {own}; font-src data: {own}; connect-src data: blob: {own}; "
            "worker-src blob:; frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'")


def with_shim(html: bytes) -> bytes:
    """The page with SHIM as its first script: after the doctype, or the browser would draw it in its old-pages mode."""
    m = re.match(rb"(?:\xef\xbb\xbf)?\s*(?:<!--.*?-->\s*)*<!doctype[^>]*>", html[:5000], re.I | re.S)
    at = m.end() if m else 0
    return html[:at] + SHIM + html[at:]


def span(header: str | None, size: int) -> tuple[int, int] | None | bool:
    """What a Range header asks for: (first, last), None = everything, False = a part that isn't there."""
    m = re.fullmatch(r"bytes=(\d{0,18})-(\d{0,18})", (header or "").strip())
    if not m or not (m[1] or m[2]):
        return None
    if not m[1]:
        n = int(m[2])
        return (max(0, size - n), size - 1) if n and size else False
    first, last = int(m[1]), min(int(m[2]) if m[2] else size - 1, size - 1)
    return (first, last) if first <= last else False


def leads_away(p: str) -> bool:
    return os.path.islink(p) or getattr(os.path, "isjunction", lambda _: False)(p)   # Python 3.12 and newer


def listing(folder: Path, given_until: float | None = None) -> tuple[list[dict], int]:
    """Every file in a folder: ([{path, size, kind, by}], how many there are). `by`: "test" = was there before the
    model began, "check" = left by the check afterwards, else the model made or changed it."""
    out, n = [], 0
    for top, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not leads_away(os.path.join(top, d)))
        for name in sorted(names):
            p = Path(top) / name
            try:
                if p.is_symlink():
                    continue
                st = p.stat()
            except OSError:
                continue
            n += 1
            if len(out) >= MAX_LISTED:
                if n >= 20 * MAX_LISTED:   # a whole project: enough counted
                    return out, n
                continue
            f = {"path": p.relative_to(folder).as_posix(), "size": st.st_size, "kind": kind_of(name)}
            if f["path"].startswith("_picture."):
                f["by"] = "check"
            elif given_until and st.st_mtime <= given_until:
                f["by"] = "test"
            out.append(f)
    return out, n


def best(files: list[dict]) -> dict | None:
    """The file that says most about what was made; a page's own picture is in `shot`."""
    made = [f for f in files if not f.get("by") and f["size"]]
    shot = next((f["path"] for f in files if f.get("by") == "check" and f["kind"] == "picture"), None)
    for kind in BEST[:-1]:
        of = [f for f in made if f["kind"] == kind]
        if of:
            return {**min(of, key=lambda f: (f["path"].count("/"), not f["path"].lower().endswith(".svg"), -f["size"])), **({"shot": shot} if shot else {})}
    return {"path": shot, "kind": "picture", "size": 0} if shot else None


class Shows:
    def __init__(self, now=time.time):
        self.now, self.lock = now, threading.Lock()
        self.tickets: dict[str, dict] = {}   # ticket -> {folder, only, ok, used}
        self.known: dict[tuple, str] = {}

    def give(self, folder: Path, who: str = "", only: frozenset | None = None, ok=None) -> str:
        """The address of a folder's files. `only`: just these; `ok(path)`: raises when a file may not be shown (any more)."""
        folder = Path(os.path.realpath(folder))
        key = (str(folder), who, only)
        with self.lock:
            t = self.now()
            for k in [k for k, v in self.tickets.items() if t - v["used"] > LIFE]:
                self.drop(k)
            old = self.known.get(key)
            if old:
                self.tickets[old].update(used=t, ok=ok)
                return f"{ROOT}{old}/"
            while len(self.tickets) >= MAX_TICKETS:
                self.drop(min(self.tickets, key=lambda k: self.tickets[k]["used"]))
            new = secrets.token_urlsafe(24)
            self.tickets[new] = {"folder": folder, "only": only, "ok": ok, "used": t, "key": key}
            self.known[key] = new
            return f"{ROOT}{new}/"

    def drop(self, ticket: str) -> None:
        gone = self.tickets.pop(ticket, None)
        if gone:
            self.known.pop(gone["key"], None)

    def has(self, ticket: str) -> bool:
        return ticket in self.tickets

    def find(self, ticket: str, rel: str) -> Path | None:
        """The file behind an address, or None. Checked on the real path: never outside the folder, whatever the name."""
        with self.lock:
            t = self.tickets.get(ticket)
            if not t or self.now() - t["used"] > LIFE:
                return None
            t["used"] = self.now()
        rel = rel.replace("\\", "/")
        if not rel or "\0" in rel or ":" in rel or rel.startswith("/") or any(p in ("", ".", "..") for p in rel.split("/")):
            return None
        try:
            f = Path(os.path.realpath(t["folder"] / rel))
            if t["folder"] not in f.parents or not f.is_file():
                return None
            if t["only"] is not None and rel not in t["only"]:
                page = next((o for o in t["only"] if kind_of(o) == "page" or o.lower().endswith((".gltf", ".obj"))), None)
                if page is None or f.suffix.lower() not in PARTS:
                    return None
            if t["ok"]:
                t["ok"](f)
        except Exception:  # noqa: BLE001  (a name Windows can't read, or no longer allowed)
            return None
        return f


def send(handler, path: Path, download: bool = False) -> None:
    """Answer a request with this file: a part of it when asked (videos jump by asking for parts), never all in memory."""
    ext = path.suffix.lower()
    kind = kind_of(path.name)
    ctype = TYPES.get(ext) or ("text/plain; charset=utf-8" if kind in ("text", "table") else "application/octet-stream")
    head = {"Cache-Control": "no-cache", "Access-Control-Allow-Origin": "*"}   # a sandboxed page counts as another site
    if download:
        from urllib.parse import quote
        head["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(path.name)}"
    if kind == "page" and not download and path.stat().st_size <= 32 * 2**20:
        return handler.send_bytes(200, with_shim(path.read_bytes()), ctype, head)
    with path.open("rb") as f:
        size = os.fstat(f.fileno()).st_size
        part = span(handler.headers.get("Range"), size)
        if part is False:
            return handler.send_bytes(416, b"", "text/plain", {**head, "Content-Range": f"bytes */{size}"})
        first, last = part or (0, size - 1)
        handler.send_response(206 if part else 200)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Length", str(last - first + 1))
        handler.send_header("Accept-Ranges", "bytes")
        if part:
            handler.send_header("Content-Range", f"bytes {first}-{last}/{size}")
        for k, v in head.items():
            handler.send_header(k, v)
        handler.end_headers()
        if handler.command == "HEAD":
            return None
        f.seek(first)
        left = last - first + 1
        while left > 0:
            data = f.read(min(CHUNK, left))
            if not data:   # it became shorter meanwhile: the browser must not wait for the rest
                handler.close_connection = True
                break
            handler.wfile.write(data)
            left -= len(data)
    return None
