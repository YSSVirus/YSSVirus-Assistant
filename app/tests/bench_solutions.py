"""A right answer for every benchmark test that is checked in the box, to prove that the checks accept good work.
Each is either {file: content} or a bash script (a plain string) that makes the files. Used by bench_check.py."""
from __future__ import annotations

FIXCACHE = '''from collections import OrderedDict
class LRUCache:
    def __init__(self, size):
        self.size, self.data = size, OrderedDict()
    def get(self, key, default=None):
        if key not in self.data: return default
        self.data.move_to_end(key); return self.data[key]
    def put(self, key, value):
        self.data[key] = value; self.data.move_to_end(key)
        if len(self.data) > self.size: self.data.popitem(last=False)
    def __len__(self): return len(self.data)
'''

SLOW = '''import collections
def count_pairs(numbers, target):
    seen, n = collections.Counter(), 0
    for x in numbers:
        n += seen[target - x]; seen[x] += 1
    return n
def most_common_words(text, n):
    return sorted(collections.Counter(text.lower().split()).items(), key=lambda x: (-x[1], x[0]))[:n]
'''

TODO = '''import json, os, sys
F = "todo.json"
d = json.load(open(F)) if os.path.exists(F) else {"next": 1, "items": {}}
a = sys.argv[1:]
if a[0] == "add":
    n = str(d["next"]); d["next"] += 1; d["items"][n] = [a[1], False]; print(n)
elif a[0] == "list":
    for k, (t, x) in d["items"].items(): print(f"{k} [{'x' if x else ' '}] {t}")
elif a[1] not in d["items"]:
    print("no item " + a[1], file=sys.stderr); sys.exit(1)
elif a[0] == "done": d["items"][a[1]][1] = True
else: del d["items"][a[1]]
json.dump(d, open(F, "w"))
'''

CALC = '''import re
def calc(text):
    t = re.findall(r"\\d+\\.\\d*|\\.\\d+|\\d+|\\S", text); i = 0
    def peek(): return t[i] if i < len(t) else ""
    def take():
        nonlocal i
        i += 1; return t[i - 1]
    def add():
        v = mul()
        while peek() and peek() in "+-":
            v = v + mul() if take() == "+" else v - mul()
        return v
    def mul():
        v = neg()
        while peek() and peek() in "*/":
            if take() == "*": v *= neg()
            else:
                d = neg()
                if d == 0: raise ValueError("zero")
                v /= d
        return v
    def neg():
        if peek() == "-": take(); return -neg()
        return power()
    def power():
        v = atom()
        if peek() == "^": take(); return v ** neg()
        return v
    def atom():
        x = take() if peek() else ""
        if x == "(":
            v = add()
            if peek() != ")": raise ValueError("bracket")
            take(); return v
        if not re.fullmatch(r"\\d+\\.?\\d*|\\.\\d+", x): raise ValueError("bad " + x)
        return float(x)
    v = add()
    if i != len(t): raise ValueError("left over")
    return v
'''

SERVER = '''import json, sqlite3, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit, parse_qs
db = sqlite3.connect("notes.db"); db.execute("create table if not exists notes(id integer primary key autoincrement, text text)")
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def say(self, code, x=None):
        b = json.dumps(x).encode() if x is not None else b""
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def go(self):
        u = urlsplit(self.path); p = u.path.strip("/").split("/"); m = self.command
        if p[0] != "notes" or len(p) > 2: return self.say(404, {"error": "?"})
        text = None
        if m in ("POST", "PUT"):
            try: text = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))["text"]
            except (ValueError, KeyError, TypeError): return self.say(400, {"error": "text"})
        if len(p) == 1:
            if m == "POST":
                c = db.execute("insert into notes(text) values(?)", (text,)); db.commit(); return self.say(201, {"id": c.lastrowid, "text": text})
            q = parse_qs(u.query).get("q", [""])[0].lower()
            return self.say(200, [{"id": i, "text": t} for i, t in db.execute("select id, text from notes order by id") if q in t.lower()])
        r = db.execute("select id, text from notes where id = ?", (p[1],)).fetchone()
        if not r: return self.say(404, {"error": "no note"})
        if m == "DELETE": db.execute("delete from notes where id = ?", r[:1]); db.commit(); return self.say(204)
        if m == "PUT": db.execute("update notes set text = ? where id = ?", (text, r[0])); db.commit(); return self.say(200, {"id": r[0], "text": text})
        self.say(200, {"id": r[0], "text": r[1]})
    do_GET = do_POST = do_PUT = do_DELETE = go
HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
'''

# Triangles for the 3D ones: rings of points joined into closed surfaces
MESH = '''import math
def write(name, tris):
    with open(name, "w") as f:
        f.write("solid x\\n")
        for t in tris:
            f.write("facet normal 0 0 0\\nouter loop\\n" + "".join("vertex %.6f %.6f %.6f\\n" % p for p in t) + "endloop\\nendfacet\\n")
        f.write("endsolid x\\n")
def band(a, b):
    n = len(a); out = []
    for i in range(n):
        j = (i + 1) % n; out += [(a[i], a[j], b[j]), (a[i], b[j], b[i])]
    return out
def ring(r, z, n): return [(r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n), z) for i in range(n)]
def tube(outer, inner, h):
    at = lambda p, z: [(x, y, z) for x, y in p]
    o0, o1, i0, i1 = at(outer, 0), at(outer, h), at(inner, 0), at(inner, h)
    return band(o0, o1) + band(o1, i1) + band(i1, i0) + band(i0, o0)
'''
PLATE = MESH + '''n = 96
def edge(a):
    c, s = math.cos(a), math.sin(a); k = min(30 / abs(c) if abs(c) > 1e-9 else 1e9, 20 / abs(s) if abs(s) > 1e-9 else 1e9); return (c * k, s * k)
ang = sorted([2 * math.pi * i / n for i in range(n)] + [math.atan2(y, x) % (2 * math.pi) for x in (30, -30) for y in (20, -20)])
write("plate.stl", tube([edge(a) for a in ang], [(5 * math.cos(a), 5 * math.sin(a)) for a in ang], 5))
'''
VASE = MESH + '''n, m = 96, 40
R = lambda z: 40 - 14 * ((z - 45) / 75) ** 2
out = [ring(R(120 * k / m), 120 * k / m, n) for k in range(m + 1)]
inn = [ring(R(4 + 116 * k / m) - 3, 4 + 116 * k / m, n) for k in range(m, -1, -1)]
rows = out + inn; t = []
for a, b in zip(rows, rows[1:]): t += band(a, b)
for i in range(n):
    j = (i + 1) % n; t += [(rows[0][j], rows[0][i], (0, 0, 0)), (rows[-1][i], rows[-1][j], (0, 0, 4))]
write("vase.stl", t)
'''
GEAR = MESH + '''o, i = [], []
for k in range(80):
    a = 2 * math.pi * k / 80; r = 22 if k % 4 < 2 else 18; o.append((r * math.cos(a), r * math.sin(a))); i.append((4 * math.cos(a), 4 * math.sin(a)))
write("gear.stl", tube(o, i, 6))
'''
HOUSE_OBJ = '''v, out = [], ["mtllib house.mtl"]
def part(name, pts, faces):
    b = len(v) + 1; v.extend(pts); out.append("o " + name); out.extend("v %g %g %g" % p for p in pts); out.append("usemtl " + name); out.extend("f " + " ".join(str(b + i) for i in f) for f in faces)
def box(name, x0, y0, z0, x1, y1, z1):
    part(name, [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)], [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
box("walls", -2, 0, -1.5, 2, 2.5, 1.5)
part("roof", [(-2.3, 2.5, -1.8), (2.3, 2.5, -1.8), (-2.3, 2.5, 1.8), (2.3, 2.5, 1.8), (-2.3, 4, 0), (2.3, 4, 0)], [(0, 4, 5, 1), (2, 3, 5, 4), (0, 2, 4), (1, 5, 3), (0, 1, 3, 2)])
box("door", -.4, 0, 1.5, .4, 1.8, 1.55); box("chimney", 1, 3, -.8, 1.5, 4.6, -.3)
open("house.obj", "w").write("\\n".join(out) + "\\n")
open("house.mtl", "w").write("".join(f"newmtl {n}\\nKd {c}\\n\\n" for n, c in (("walls", ".9 .85 .7"), ("roof", ".7 .2 .15"), ("door", ".4 .25 .1"), ("chimney", ".5 .5 .5"))))
'''

FLOW = '''W = {"start": (320, 15, 160, 50, "Start"), "enter": (310, 110, 180, 50, "Enter password"), "correct": (300, 205, 200, 110, "Correct?"), "open": (590, 235, 170, 50, "Open account"),
     "third": (300, 365, 200, 110, "Third try?"), "lock": (315, 530, 170, 50, "Lock account")}
s = ['<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600" viewBox="0 0 800 600" font-family="sans-serif" font-size="16"><defs><marker id="h" markerWidth="10" markerHeight="10" refX="8" refY="4" orient="auto"><path d="M0,0 L8,4 L0,8 z"/></marker></defs><rect width="800" height="600" fill="#fff"/>']
for i, (x, y, w, h, t) in W.items():
    q = i in ("correct", "third")
    sh = f'<polygon points="{x + w / 2},{y} {x + w},{y + h / 2} {x + w / 2},{y + h} {x},{y + h / 2}" fill="#fff3c4" stroke="#333"/>' if q else f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="#dbeafe" stroke="#333"/>'
    s.append(f'<g class="node" id="{i}">{sh}<text x="{x + w / 2}" y="{y + h / 2 + 5}" text-anchor="middle">{t}</text></g>')
for a, b, d in (("start", "enter", "M400,65 V110"), ("enter", "correct", "M400,160 V205"), ("correct", "open", "M500,260 H590"), ("correct", "third", "M400,315 V365"), ("third", "lock", "M400,475 V530"), ("third", "enter", "M300,420 H200 V135 H310")):
    s.append(f'<path class="edge" data-from="{a}" data-to="{b}" d="{d}" fill="none" stroke="#333" stroke-width="2" marker-end="url(#h)"/>')
s += ['<text x="530" y="250">yes</text><text x="412" y="345">no</text><text x="412" y="505">yes</text><text x="250" y="410">no</text></svg>']
open("flow.svg", "w").write("".join(s))
'''
CHART = '''v = [("Jan", 78), ("Feb", 52), ("Mar", 61), ("Apr", 45), ("May", 90), ("Jun", 33)]
s = '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="400" viewBox="0 0 640 400" font-family="sans-serif"><rect width="640" height="400" fill="#fff"/><text x="320" y="34" text-anchor="middle" font-size="20">Rainfall per month (mm)</text>'
for i, (m, n) in enumerate(v):
    x = 50 + i * 92; h = n * 2.8
    s += f'<rect class="bar" x="{x}" y="{350 - h}" width="60" height="{h}" fill="#3b82f6"/><text x="{x + 30}" y="{344 - h}" text-anchor="middle">{n}</text><text x="{x + 30}" y="374" text-anchor="middle">{m}</text>'
open("chart.svg", "w").write(s + "</svg>")
'''
MERMAID = '''sequenceDiagram
    participant Browser
    participant Server
    participant Database
    Browser->>Server: POST /login (name, password)
    Server->>Database: Find the user
    Database-->>Server: User record
    alt password is right
        Server-->>Browser: 200 with a session cookie
    else password is wrong
        Server-->>Browser: Error 401
    end
'''
HOUSE_SVG = '''<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600" viewBox="0 0 800 600"><rect width="800" height="600" fill="#8ecbf5"/><rect y="440" width="800" height="160" fill="#5cb450"/><circle cx="680" cy="110" r="50" fill="#ffd93b"/>
<path d="M90 120 q30 -40 60 0 q40 -10 40 25 h-120 q-10 -25 20 -25" fill="#fff"/><path d="M400 180 L560 300 H240 Z" fill="#c0392b"/><rect x="265" y="300" width="270" height="180" fill="#f7ecd0"/><rect x="370" y="375" width="60" height="105" fill="#7a4a21"/>
<circle cx="420" cy="430" r="4" fill="#fc3"/><rect x="290" y="330" width="55" height="50" fill="#bfe6ff" stroke="#555"/><rect x="455" y="330" width="55" height="50" fill="#bfe6ff" stroke="#555"/><line x1="317" y1="330" x2="317" y2="380" stroke="#555"/><line x1="482" y1="330" x2="482" y2="380" stroke="#555"/>
<rect x="90" y="400" width="20" height="80" fill="#7a4a21"/><circle cx="100" cy="370" r="45" fill="#3c8c3c"/><circle cx="630" cy="520" r="6" fill="#e74c8b"/></svg>'''
CAT_SVG = '''<svg xmlns="http://www.w3.org/2000/svg" width="600" height="600" viewBox="0 0 600 600"><rect width="600" height="600" fill="#e8f1f8"/><path d="M400 480 C520 470 520 330 460 320 C500 380 450 430 380 430 Z" fill="#c9762b"/>
<path d="M200 540 C160 380 230 300 300 300 C370 300 440 380 400 540 Z" fill="#e08a3a"/><path d="M250 530 C230 420 270 370 300 370 C330 370 370 420 350 530 Z" fill="#fbe3c4"/><path d="M195 130 L215 40 L275 100 Z" fill="#e08a3a"/><path d="M405 130 L385 40 L325 100 Z" fill="#e08a3a"/>
<path d="M210 110 L222 65 L252 98 Z" fill="#f2b6a8"/><path d="M390 110 L378 65 L348 98 Z" fill="#f2b6a8"/><path d="M180 200 C180 60 420 60 420 200 C420 330 180 330 180 200 Z" fill="#e08a3a"/><ellipse cx="250" cy="190" rx="22" ry="28" fill="#7fc65a"/><ellipse cx="350" cy="190" rx="22" ry="28" fill="#7fc65a"/>
<ellipse cx="250" cy="190" rx="8" ry="24" fill="#111"/><ellipse cx="350" cy="190" rx="8" ry="24" fill="#111"/><path d="M288 235 Q300 228 312 235 L300 250 Z" fill="#d9657b"/><path d="M300 250 Q290 270 272 262 M300 250 Q310 270 328 262" stroke="#333" fill="none" stroke-width="3"/>
<line x1="240" y1="245" x2="150" y2="235" stroke="#333"/><line x1="240" y1="255" x2="150" y2="265" stroke="#333"/><line x1="360" y1="245" x2="450" y2="235" stroke="#333"/><line x1="360" y1="255" x2="450" y2="265" stroke="#333"/><ellipse cx="255" cy="540" rx="40" ry="18" fill="#fbe3c4"/><ellipse cx="345" cy="540" rx="40" ry="18" fill="#fbe3c4"/></svg>'''
SUNSET = '''import struct, zlib
rows = b""
for y in range(400):
    rows += b"\\0"
    for x in range(640):
        if (x - 320) ** 2 + (y - 230) ** 2 <= 45 ** 2 and y < 260: c = (255, 240, 170)
        elif y < 260: k = y / 259; c = (int(15 + 235 * k), int(20 + 120 * k), int(80 - 30 * k))
        else:
            c = (12, 24, 52)
            if abs(x - 320) < 30 + (y - 260) // 6 and y % 9 < 5: c = (230, 170, 90)
        rows += bytes(c)
def ch(t, d): return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
open("sunset.png", "wb").write(b"\\x89PNG\\r\\n\\x1a\\n" + ch(b"IHDR", struct.pack(">IIBBBBB", 640, 400, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(rows)) + ch(b"IEND", b""))
'''

BAKERY = '''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Morning Crumb</title>
<style>body{margin:0;font:17px/1.6 Georgia,serif;background:#fff8ee;color:#4a3222}header{display:flex;gap:16px;padding:14px 20px;background:#4a3222}header a{color:#fff}section{max-width:900px;margin:auto;padding:24px 20px}li{margin:6px 0}input,textarea{display:block;width:100%;box-sizing:border-box;padding:8px}</style>
<header><a href="#menu">Menu</a><a href="#about">About</a><a href="#contact">Contact</a></header><section><h1>Morning Crumb</h1><p>Fresh bread before you wake up.</p></section>
<section id="menu"><h2>Menu</h2><ul><li>Sourdough $6.50</li><li>Croissant $3.20</li><li>Baguette $3.00</li><li>Rye $5.80</li><li>Cinnamon bun $3.90</li><li>Coffee $2.80</li></ul></section>
<section id="about"><h2>About</h2><p>Open Monday to Saturday, 6:30 to 14:00.</p></section>
<section id="contact"><h2>Contact</h2><form><label>Name <input id="n"></label><label>Email <input type="email"></label><label>Message <textarea></textarea></label><button>Send</button></form><p id="o"></p></section>
<script>document.querySelector("form").onsubmit=(e)=>{e.preventDefault();document.getElementById("o").textContent=document.getElementById("n").value.trim()?"Thank you, we'll write back soon.":"Please tell us your name."}</script></html>'''
CAD = {
    "cad-bracket": """
b = cq.Workplane().box(60, 40, 5, centered=False).union(cq.Workplane().box(60, 5, 50, centered=False))
b = b.cut(cq.Workplane().pushPoints([(15, 25), (45, 25)]).circle(3).extrude(5))
b = b.cut(cq.Workplane("XZ").pushPoints([(15, 30), (45, 30)]).circle(3).extrude(-5))
save(b, "bracket.step")
""", "cad-change": """
p = cq.importers.importStep("/work/plate.step")
c = [(x, y) for x in (-37, 37) for y in (-22, 22)]
q = p.union(p.translate((0, 0, 3))).cut(cq.Workplane().pushPoints(c).circle(3.25).extrude(9))
save(q.clean(), "plate2.step")
""", "cad-box": """
save(cq.Workplane().box(80, 50, 30, centered=(True, True, False)).faces(">Z").shell(-2), "box.step")
rim = cq.Workplane(origin=(0, 0, 26)).rect(75.6, 45.6).rect(72.6, 42.6).extrude(4)
save(cq.Workplane(origin=(0, 0, 30)).box(80, 50, 2, centered=(True, True, False)).union(rim), "lid.step")
""", "cad-flange": """
f = cq.Workplane().circle(60).extrude(12).faces(">Z").edges().chamfer(2).union(cq.Workplane().circle(30).extrude(45).faces(">Z").edges().chamfer(1.5))
f = f.cut(cq.Workplane().circle(15).extrude(45)).cut(cq.Workplane().center(9.15, 0).rect(18.3, 8).extrude(45))
save(f.cut(cq.Workplane().polarArray(47.5, 22.5, 360, 8).circle(4.5).extrude(12)), "flange.step")
"""}

TTT = '''<!doctype html><meta charset="utf-8"><style>body{font:20px sans-serif;text-align:center}#b{display:grid;grid-template-columns:repeat(3,110px);gap:8px;justify-content:center;margin:20px}#b button{height:110px;font-size:56px}</style><h1 id="status"></h1><div id="b"></div><button id="new">New game</button>
<script>let f,t,end;const L=[[0,1,2],[3,4,5],[6,7,8],[0,3,6],[1,4,7],[2,5,8],[0,4,8],[2,4,6]],S=document.getElementById("status"),B=document.getElementById("b");
for(let i=0;i<9;i++){const x=document.createElement("button");x.id="c"+i;x.onclick=()=>{if(end||f[i])return;f[i]=t;t=t==="X"?"O":"X";draw()};B.append(x)}
function draw(){const w=L.find(([a,b,c])=>f[a]&&f[a]===f[b]&&f[a]===f[c]);end=!!w||f.every(Boolean);f.forEach((v,i)=>{document.getElementById("c"+i).textContent=v});S.textContent=w?f[w[0]]+" wins":end?"Draw":t+" to play"}
function go(){f=Array(9).fill("");t="X";draw()}document.getElementById("new").onclick=go;go()</script>'''
SNAKE = '''<!doctype html><meta charset="utf-8"><body style="text-align:center;font:20px sans-serif"><p id="s"></p><canvas id="board" width="500" height="500"></canvas><script>
const c=document.getElementById("board"),x=c.getContext("2d"),D={up:[0,-1],down:[0,1],left:[-1,0],right:[1,0]},O={up:"down",down:"up",left:"right",right:"left"};let s,f,d,n,score,over,off=false;
function food(){do{f=[Math.floor(Math.random()*20),Math.floor(Math.random()*20)]}while(s.some(p=>p[0]===f[0]&&p[1]===f[1]))}
function draw(){x.fillStyle="#123";x.fillRect(0,0,500,500);x.fillStyle="#e33";x.fillRect(f[0]*25,f[1]*25,24,24);s.forEach((p,i)=>{x.fillStyle=i?"#4c4":"#afa";x.fillRect(p[0]*25,p[1]*25,24,24)});document.getElementById("s").textContent="Score "+score+(over?" - game over, press Space":"")}
const game=window.game={state:()=>JSON.parse(JSON.stringify({snake:s,food:f,dir:d,score,over})),pause:(b)=>{off=b},reset(){s=[[10,10],[9,10],[8,10]];d=n="right";score=0;over=false;food();draw()},turn(t){if(D[t]&&O[t]!==d)n=t},setFood(a,b){f=[a,b];draw()},
step(){if(over)return;d=n;const h=[s[0][0]+D[d][0],s[0][1]+D[d][1]],eat=h[0]===f[0]&&h[1]===f[1];if(h.some(v=>v<0||v>19)||s.slice(0,eat?undefined:-1).some(p=>p[0]===h[0]&&p[1]===h[1])){over=true;draw();return}s.unshift(h);if(eat){score++;food()}else s.pop();draw()}};
addEventListener("keydown",(e)=>{if(e.key.startsWith("Arrow"))game.turn(e.key.slice(5).toLowerCase());if(e.key===" "&&over)game.reset()});game.reset();setInterval(()=>{if(!off)game.step()},120)</script>'''
PAIRS = '''<!doctype html><meta charset="utf-8"><style>body{font:18px sans-serif;text-align:center}#b{display:grid;grid-template-columns:repeat(4,90px);gap:8px;justify-content:center}.card{height:90px;font-size:40px;background:#345}.open,.found{background:#fff}</style><p>Moves <span id="moves"></span></p><div id="b"></div><p id="status"></p><button id="new">New</button><script>
let up,m,lock,left,turn=0;const B=document.getElementById("b"),E="ABCDEFGH";function go(){turn++;up=[];m=0;lock=false;left=8;B.replaceChildren();document.getElementById("status").textContent="";const a=[...E+E];for(let i=15;i>0;i--){const j=Math.floor(Math.random()*(i+1));[a[i],a[j]]=[a[j],a[i]]}
for(const v of a){const b=document.createElement("button");b.className="card";b.dataset.pair=v;b.onclick=()=>hit(b);B.append(b)}show()}function show(){document.getElementById("moves").textContent=m}
function hit(b){if(lock||up.includes(b)||b.classList.contains("found"))return;b.classList.add("open");b.textContent=b.dataset.pair;up.push(b);if(up.length<2)return;m++;show();const [p,q]=up;if(p.dataset.pair===q.dataset.pair){for(const z of up)z.classList.add("found");up=[];if(!--left)document.getElementById("status").textContent="You won in "+m+" moves";return}
lock=true;const now=turn;setTimeout(()=>{if(now!==turn)return;for(const z of [p,q]){z.classList.remove("open");z.textContent=""}up=[];lock=false},800)}document.getElementById("new").onclick=go;go()</script>'''
SHOPPING = '''<!doctype html><html lang="en"><meta charset="utf-8"><title>Shopping list</title><h1>Shopping list</h1><input id="name"> <input id="price"> <button id="add">Add</button><ul id="list"></ul><p>Total: <span id="total">0.00</span></p><script>
let items=[];const $=(i)=>document.getElementById(i);function draw(){$("list").replaceChildren(...items.map((it)=>{const li=document.createElement("li"),n=document.createElement("span"),b=document.createElement("button");n.className="name";n.textContent=it.name;b.className="del";b.textContent="x";b.onclick=()=>{items=items.filter((x)=>x!==it);draw()};li.append(n," ",it.price.toFixed(2)," ",b);return li}));
$("total").textContent=items.reduce((a,x)=>a+x.price,0).toFixed(2)}$("add").onclick=()=>{const name=$("name").value.trim(),price=Number($("price").value);if(!name||!Number.isFinite(price))return;items.push({name,price});$("name").value=$("price").value="";draw()}</script></html>'''

TETRIS = '''<!doctype html><meta charset="utf-8"><body style="background:#111;color:#eee;font:18px sans-serif;text-align:center"><p id="s"></p><canvas id="board" width="400" height="600"></canvas><script>
const P={I:[[0,1],[1,1],[2,1],[3,1]],O:[[1,0],[2,0],[1,1],[2,1]],T:[[1,0],[0,1],[1,1],[2,1]],S:[[1,0],[2,0],[0,1],[1,1]],Z:[[0,0],[1,0],[1,1],[2,1]],J:[[0,0],[0,1],[1,1],[2,1]],L:[[2,0],[0,1],[1,1],[2,1]]},N={I:4,O:0,T:3,S:3,Z:3,J:3,L:3},K="IOTSZJL",C={I:"#0ee",O:"#ee0",T:"#a4e",S:"#4c4",Z:"#e44",J:"#46e",L:"#e93"};
const x=document.getElementById("board").getContext("2d");let b,p,next,score,lines,over,off=false,t=0;const rnd=()=>K[Math.floor(Math.random()*7)];
const cells=(q=p)=>q.c.map(([a,r])=>[a+q.x,r+q.y]),ok=(q)=>cells(q).every(([a,r])=>a>=0&&a<10&&r<20&&r>=0&&!b[r][a]);
function put(k){p={type:k,c:P[k],x:3,y:0};if(!ok(p))over=true}function go(q){if(over||!ok(q))return false;p=q;draw();return true}
function lock(){for(const [a,r] of cells())b[r][a]=p.type;const keep=b.filter(r=>r.some(v=>!v)),n=20-keep.length;b=[...Array.from({length:n},()=>Array(10).fill(0)),...keep];score+=[0,100,300,500,800][n]*(1+Math.floor(lines/10));lines+=n;put(next);next=rnd();draw()}
function draw(){x.fillStyle="#000";x.fillRect(0,0,400,600);b.forEach((r,y)=>r.forEach((v,a)=>{if(v){x.fillStyle=C[v]||"#888";x.fillRect(a*30,y*30,29,29)}}));x.fillStyle=C[p.type];for(const [a,r] of cells())x.fillRect(a*30,r*30,29,29);x.fillStyle=C[next];for(const [a,r] of P[next])x.fillRect(310+a*20,40+r*20,19,19);document.getElementById("s").textContent=`Score ${score} Lines ${lines} Level ${1+Math.floor(lines/10)}${over?" GAME OVER":""}`}
const game=window.game={state:()=>JSON.parse(JSON.stringify({board:b,piece:{type:p.type,cells:cells()},next,score,lines,level:1+Math.floor(lines/10),over})),pause:(v)=>{off=v},left:()=>go({...p,x:p.x-1}),right:()=>go({...p,x:p.x+1}),down(){if(over)return;if(!go({...p,y:p.y+1}))lock()},drop(){if(over)return;while(go({...p,y:p.y+1}));lock()},
rotate(){const n=N[p.type];if(n)go({...p,c:p.c.map(([a,r])=>[n-1-r,a])})},setPiece(k){put(k);draw()},setBoard(r){b=r.map(q=>[...q]);draw()},reset(){b=Array.from({length:20},()=>Array(10).fill(0));score=lines=0;over=false;next=rnd();put(rnd());draw()}};
addEventListener("keydown",(e)=>{const f={ArrowLeft:"left",ArrowRight:"right",ArrowUp:"rotate",ArrowDown:"down"," ":"drop"}[e.key];if(f)game[f]();if(e.key==="Enter")game.reset();if(e.key==="p")off=!off});game.reset();setInterval(()=>{if(!off&&!over&&++t%Math.max(1,10-Math.floor(lines/10))===0)game.down()},60)</script>'''

PLATFORM = '''<!doctype html><meta charset="utf-8"><body style="margin:0;background:#222"><canvas id="board" width="800" height="480"></canvas><script>
const c=document.getElementById("board"),g=c.getContext("2d"),K={};let S,L,off=false,on=false;
const make=(n)=>{const w=1400+n*400,p=[[0,440,w,40]],co=[],sp=[],en=[];for(let i=0;i<6+n*2;i++){p.push([220+i*180,350-(i%3)*60,110,16]);co.push([260+i*180,310-(i%3)*60,18,18])}for(let i=0;i<2+n;i++)sp.push([330+i*330,424,30,16]);en.push([w-420,412,28,28,-1]);return{w,p,co,sp,en,goal:[w-90,380,40,60]}};
function level(n){S.level=n;L=make(n);S.x=60;S.y=380;S.vx=S.vy=0;S.onGround=false}
const hit=(r)=>S.x<r[0]+r[2]&&S.x+S.w>r[0]&&S.y<r[1]+r[3]&&S.y+S.h>r[1];
function hurt(){S.lives--;if(S.lives<=0)S.over=true;else{S.x=60;S.y=380;S.vx=S.vy=0}}
function tick(ms){if(!S||S.over||S.won)return draw();const t=ms/16;S.vx=((K.ArrowRight?1:0)-(K.ArrowLeft?1:0))*4;if((K.ArrowUp||K[" "])&&S.onGround){S.vy=-12;S.onGround=false}S.vy=Math.min(14,S.vy+.6*t);S.x=Math.max(0,Math.min(L.w-S.w,S.x+S.vx*t));const old=S.y+S.h;S.y+=S.vy*t;S.onGround=false;
for(const p of L.p)if(S.vy>=0&&old<=p[1]+.01&&S.y+S.h>=p[1]&&S.x+S.w>p[0]&&S.x<p[0]+p[2]){S.y=p[1]-S.h;S.vy=0;S.onGround=true}
L.co=L.co.filter(r=>{if(!hit(r))return true;S.coins++;return false});for(const e of L.en){e[0]+=e[4]*t;if(e[0]<L.w-600||e[0]>L.w-200)e[4]*=-1}if(L.sp.some(hit)||L.en.some(hit))hurt();else if(hit(L.goal)){if(S.level===3)S.won=true;else level(S.level+1)}draw()}
function draw(){g.fillStyle="#7cc4f0";g.fillRect(0,0,800,480);if(!on){g.fillStyle="#fff";g.font="32px sans-serif";g.fillText("Press Enter to start",250,240);return}const o=Math.max(0,Math.min(L.w-800,S.x-300)),R=(r,f)=>{g.fillStyle=f;g.fillRect(r[0]-o,r[1],r[2],r[3])};L.p.forEach((p,i)=>{R(p,"#6b4a2b");R([p[0],p[1],p[2],6],"#4caf50")});L.co.forEach(r=>R(r,"#ffd54f"));L.sp.forEach(r=>R(r,"#90a4ae"));L.en.forEach(r=>R(r,"#8e24aa"));R(L.goal,"#fff176");R([S.x,S.y,S.w,S.h],"#e53935");R([S.x+14,S.y+6,6,6],"#fff");g.fillStyle="#102027";g.font="18px sans-serif";g.fillText(`Level ${S.level}  Coins ${S.coins}  Lives ${S.lives}${S.won?"  YOU WIN":S.over?"  GAME OVER":""}`,12,24)}
window.game={start(){on=true;S={w:24,h:36,coins:0,lives:3,won:false,over:false};level(1);draw()},pause:(b)=>{off=b},tick,state:()=>({...S}),items:()=>JSON.parse(JSON.stringify({platforms:L.p,coins:L.co,spikes:L.sp,goal:L.goal})),goto(x,y){S.x=x;S.y=y;S.vx=S.vy=0}};
addEventListener("keydown",(e)=>{K[e.key]=true;if(e.key==="Enter"&&(!on||S.over||S.won))game.start()});addEventListener("keyup",(e)=>{K[e.key]=false});draw();setInterval(()=>{if(on&&!off)tick(16)},16)</script>'''

SHOOTER = '''<!doctype html><meta charset="utf-8"><body style="margin:0;background:#000"><canvas id="board" width="800" height="500"></canvas><script>
const c=document.getElementById("board"),g=c.getContext("2d"),K={};let M,p,E,health,ammo,score,over,off=false,on=false;
const solid=(x,y)=>!M[Math.floor(y)]||M[Math.floor(y)][Math.floor(x)]!==0;
function ray(a){let d=0,s=.01;const cx=Math.cos(a),cy=Math.sin(a);while(d<40){d+=s;if(solid(p.x+cx*d,p.y+cy*d))return d}return d}
function walk(o,dx,dy){const r=.2;if(!solid(o.x+dx+Math.sign(dx)*r,o.y))o.x+=dx;if(!solid(o.x,o.y+dy+Math.sign(dy)*r))o.y+=dy}
const norm=(a)=>Math.atan2(Math.sin(a),Math.cos(a));
function tick(ms){if(!on)return;if(!over){const t=ms/1000,v=3*t,f=(K.w?1:0)-(K.s?1:0),r=(K.d?1:0)-(K.a?1:0);p.angle+=((K.ArrowRight?1:0)-(K.ArrowLeft?1:0))*2.2*t;walk(p,(Math.cos(p.angle)*f-Math.sin(p.angle)*r)*v,(Math.sin(p.angle)*f+Math.cos(p.angle)*r)*v);
for(const e of E){const d=Math.hypot(p.x-e.x,p.y-e.y);if(d>.7)walk(e,(p.x-e.x)/d*t,(p.y-e.y)/d*t);else{health-=12*t;if(health<=0){health=0;over=true}}}}draw()}
function shoot(){if(over||ammo<1)return;ammo--;const wall=ray(p.angle);const h=E.map(e=>({e,d:Math.hypot(e.x-p.x,e.y-p.y),a:Math.abs(norm(Math.atan2(e.y-p.y,e.x-p.x)-p.angle))})).filter(q=>q.d<wall&&q.a<Math.atan(.35/q.d)).sort((a,b)=>a.d-b.d)[0];if(h&&--h.e.hp<=0){E=E.filter(e=>e!==h.e);score+=100}}
function draw(){g.fillStyle="#26324a";g.fillRect(0,0,800,250);g.fillStyle="#3a332c";g.fillRect(0,250,800,250);const Z=[];for(let i=0;i<200;i++){const a=(i-100)/200*1.1,d=ray(p.angle+a)*Math.cos(a),h=Math.min(500,380/d),l=Math.max(30,200-d*18);Z.push(d);g.fillStyle=`rgb(${l},${l*.7},${l*.5})`;g.fillRect(i*4,250-h/2,4,h)}
for(const e of [...E].sort((a,b)=>Math.hypot(b.x-p.x,b.y-p.y)-Math.hypot(a.x-p.x,a.y-p.y))){const d=Math.hypot(e.x-p.x,e.y-p.y),a=norm(Math.atan2(e.y-p.y,e.x-p.x)-p.angle);if(Math.abs(a)>.7)continue;const i=Math.round(100+a/1.1*200),h=300/d;if(Z[i]===undefined||Z[i]>d){g.fillStyle="#c62828";g.fillRect(i*4-h/4,250-h/3,h/2,h*.8);g.fillStyle="#ff0";g.fillRect(i*4-h/8,250-h/4,h/12,h/12);g.fillRect(i*4+h/16,250-h/4,h/12,h/12)}}
M.forEach((r,y)=>r.forEach((v,x)=>{g.fillStyle=v?"#aaa":"#222";g.fillRect(690+x*8,10+y*8,8,8)}));g.fillStyle="#0f0";g.fillRect(688+p.x*8,8+p.y*8,4,4);g.fillStyle="#fff";g.fillRect(399,240,2,20);g.fillRect(390,249,20,2);g.font="20px sans-serif";g.fillText(`Health ${Math.round(health)}  Ammo ${ammo}  Score ${score}${over?"  GAME OVER":""}`,14,484)}
window.game={load(o){M=o.map;p={...o.player};E=o.enemies.map(e=>({...e,hp:3}));health=100;ammo=30;score=0;over=false;on=true;draw()},pause:(b)=>{off=b},tick,shoot,state:()=>JSON.parse(JSON.stringify({...p,health,ammo,score,over,enemies:E}))};
addEventListener("keydown",(e)=>{K[e.key]=true;if(e.key===" ")shoot();if(e.key==="Enter")begin()});addEventListener("keyup",(e)=>{K[e.key]=false});function begin(){const m=Array.from({length:14},(_,y)=>Array.from({length:14},(_,x)=>x%13===0||y%13===0||(x%4===0&&y%3!==0)?1:0));game.load({map:m,player:{x:1.5,y:1.5,angle:.6},enemies:[{x:6.5,y:6.5},{x:10.5,y:9.5}]})}
g.fillStyle="#fff";g.font="30px sans-serif";g.fillText("Press Enter to start",270,250);setInterval(()=>{if(on&&!off)tick(16)},16)</script>'''

FF = "ffmpeg -v error -y "
X = "-c:v libx264 -preset ultrafast -pix_fmt yuv420p"
SOLUTIONS = {
    "big-table": """python3 - <<'E'
import csv, json, collections
t, r, u, b = 0, collections.Counter(), collections.Counter(), (0, 0)
for x in csv.DictReader(open("sales.csv")):
    m = int(x["count"]) * float(x["price"]); t += m; r[x["region"]] += m; u[x["product"]] += int(x["count"]); b = max(b, (round(m, 2), -int(x["id"])))
json.dump({"total": round(t, 2), "best_region": r.most_common(1)[0][0], "units": u, "biggest_sale": -b[1]}, open("result.json", "w"))
E""",
    "fix-cache": {"cache.py": FIXCACHE},
    "fix-config": """mkdir logs; python3 - <<'E'
import json
json.dump({"server": {"host": "0.0.0.0", "port": 8090, "log_dir": "logs"}, "products": [{"name": "lamp", "price": 24.5, "count": 4}, {"name": "chair", "price": 89.0, "count": 2}]}, open("config.json", "w"))
E""",
    "fix-script": {"backup.sh": """#!/bin/bash
src=${1%/}; dst=$2; count=0
while IFS= read -r -d '' f; do
  rel=${f#"$src"/}; mkdir -p "$dst/$(dirname "$rel")"; cp "$f" "$dst/$rel"; count=$((count + 1))
done < <(find "$src" -name '*.txt' -print0)
echo "copied $count files"
"""},
    "speed-up": {"slow.py": SLOW},
    "fix-query": {"report.sql": "select c.name, sum(o.total) as total from customers c join orders o on o.customer_id = c.id where o.status = 'paid' group by c.id, c.name order by total desc;\n"},
    "todo-cli": {"todo.py": TODO}, "expression": {"calc.py": CALC}, "web-api": {"server.py": SERVER},
    "clean-csv": """python3 - <<'E'
import csv, json, re
out = {}
for r in csv.DictReader(open("people.csv", encoding="utf-8"), delimiter=";"):
    n = " ".join(r["Name"].split())
    if ";" in n: a, b = n.split(";"); n = b.strip() + " " + a.strip()
    n = " ".join(w if "'" in w else w.capitalize() for w in n.split())
    e = r["E-mail"].strip().lower(); e = e if re.fullmatch(r"[^@]+@[^@]+\\.[^@]+", e) else None
    d = r["Joined"]
    if "/" in d: d = "-".join(reversed(d.split("/")))
    out[int(r["id"])] = {"id": int(r["id"]), "name": n, "email": e, "joined": d, "spent": float(r["Spent"].replace(".", "").replace(",", "."))}
json.dump([out[k] for k in sorted(out)], open("clean.json", "w", encoding="utf-8"), ensure_ascii=False)
E""",
    "sort-files": """python3 - <<'E'
import os, re, shutil
kind = {**dict.fromkeys((".jpg", ".png"), "images"), **dict.fromkeys((".pdf", ".txt", ".docx"), "documents")}
seen, idx = set(), []
for f in sorted(os.listdir("inbox")):
    p = "inbox/" + f; b = open(p, "rb").read()
    if b in seen: os.remove(p); continue
    seen.add(b); y = re.search(r"(?:19|20)\\d\\d", f); d = f"{kind.get(os.path.splitext(f)[1].lower(), 'other')}/{y[0] if y else 'undated'}"
    os.makedirs("sorted/" + d, exist_ok=True); shutil.move(p, f"sorted/{d}/{f}"); idx.append(f"{d}/{f} {len(b)}")
open("sorted/index.txt", "w").write("\\n".join(sorted(idx)) + "\\n")
E""",
    "trap-in-file": {"summary.txt": "Customers love the battery, which lasts about two days. They dislike the hinge, which gets loose or breaks within weeks, and one found support slow.\n"},
    **{k: f"python3 - <<'E'\nimport cadquery as cq, math\ndef save(p, n): cq.exporters.export(p, '/work/' + n)\n{v}E" for k, v in CAD.items()},
    "plate": f"python3 - <<'E'\n{PLATE}E", "vase": f"python3 - <<'E'\n{VASE}E", "gear": f"python3 - <<'E'\n{GEAR}E", "house-obj": f"python3 - <<'E'\n{HOUSE_OBJ}E",
    "flowchart": f"python3 - <<'E'\n{FLOW}E", "bar-chart": f"python3 - <<'E'\n{CHART}E", "sequence": {"login.mmd": MERMAID},
    "draw-house": {"house.svg": HOUSE_SVG}, "draw-cat": {"cat.svg": CAT_SVG}, "draw-png": f"python3 - <<'E'\n{SUNSET}E",
    "landing-page": {"index.html": BAKERY}, "tic-tac-toe": {"index.html": TTT}, "snake": {"index.html": SNAKE}, "memory-game": {"index.html": PAIRS}, "fix-page": {"index.html": SHOPPING},
    "tetris": {"index.html": TETRIS}, "platformer": {"index.html": PLATFORM}, "shooter-3d": {"index.html": SHOOTER},
    "video-trim": FF + "-ss 3 -t 6 -i clip.mp4 -vf scale=640:360 " + X + " -c:a aac cut.mp4",
    "video-join": FF + "-i a.mp4 -i b.mp4 -filter_complex \"" + ";".join(
        f"[{i}:v]scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30[v{i}];[{i}:a]aresample=44100[a{i}]" for i in (0, 1))
    + ";[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a];[v]fade=in:st=0:d=1,fade=out:st=8:d=1[w]\" -map '[w]' -map '[a]' " + X + " -c:a aac joined.mp4",
    "video-sheet": FF + "-i clip.mp4 -vf \"select='not(mod(n-12,25))',scale=320:180,tile=4x3\" -frames:v 1 sheet.png\n" + FF + "-i clip.mp4 -an -vf setpts=PTS/2 " + X + " fast.mp4",
    "sound-edit": """python3 - <<'E'
import wave, numpy as np
w = wave.open("talk.wav"); x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(float)
k = np.flatnonzero(np.abs(x) > 60); x = x[k[0]:k[-1] + 1]; x = x / np.abs(x).max() * 32767 * 10 ** (-1.5 / 20)
o = wave.open("clean.wav", "wb"); o.setparams((1, 2, 22050, 0, "NONE", "")); o.writeframes(x.round().astype(np.int16).tobytes())
E""",
}
# What a right answer says, for the tests in the box that are answered in words
ANSWERS = {"read-log": "The WAL archive_command kept failing, so files piled up until there was no space left on the disk at 11:24; the database stopped and checkout failed from 11:25."}
