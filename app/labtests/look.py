"""Tests whose result is seen: diagrams, pictures, pages and games. A real browser opens them, plays them and looks at them."""
from __future__ import annotations

from . import PAGE_IMAGE, boxed, script

IMG = PAGE_IMAGE
BIG = {"image": IMG, "timeout": 14400, "rounds": 120}
TRY = (" Python with Playwright and Chromium is installed in the box, so you can open the page yourself (launch Chromium with the argument --disable-dev-shm-usage) "
       "and look for mistakes before you finish. There is no internet: no libraries from the web.")

GAME = "/work/index.html: one file with everything in it, no libraries."

TESTS = [
    # ------------------------------------------------------------------------------- diagrams
    boxed("flowchart", "diagrams", 1, "Draw a flowchart (SVG)",
         "Draw a flowchart as /work/flow.svg (800 × 600) for this login: Start → Enter password → Correct? → yes: Open account; no: Third try? → yes: Lock account; no: back to Enter password.\n"
         "Every step is a group <g class=\"node\" id=\"...\"> with its shape and its text, with the ids start, enter, correct, open, third, lock. Use diamonds for the two questions. "
         "Every arrow is a <path>, <line> or <polyline> with class=\"edge\" and the attributes data-from and data-to, has an arrow head, and the arrows that leave a question are labelled yes and no. "
         "Nothing may overlap or stick out, and every text must fit inside its shape." + TRY,
         [script("The flowchart is right and readable", '''
g = page("flow.svg", 800, 600)
shot(g)
n = g.evaluate("""() => { const b = (e) => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; };
  return Object.fromEntries([...document.querySelectorAll('g.node')].map((e) => { const s = e.querySelector('rect,polygon,path,ellipse,circle'), t = [...e.querySelectorAll('text')];
    return [e.id, { box: b(s || e), texts: t.map(b), text: t.map((x) => x.textContent).join(' ').toLowerCase(), diamond: !!s && (s.tagName === 'polygon' || s.tagName === 'path' || /rotate/.test(s.getAttribute('transform') || '')) }]; })); }""")
ids = ["start", "enter", "correct", "open", "third", "lock"]
ok("all six steps", sorted(n) == sorted(ids))
ok("with the right words", lambda: all(w in n[i]["text"] for i, w in zip(ids, ("start", "password", "correct", "open", "third", "lock"))))
ok("questions are diamonds, the others aren't", lambda: n["correct"]["diamond"] and n["third"]["diamond"] and not n["enter"]["diamond"])
ok("nothing sticks out", lambda: len(n) == 6 and all(v["box"][0] >= 0 and v["box"][1] >= 0 and v["box"][2] <= 800 and v["box"][3] <= 600 for v in n.values()))
def apart(a, b): return a[2] <= b[0] + 1 or b[2] <= a[0] + 1 or a[3] <= b[1] + 1 or b[3] <= a[1] + 1
ok("no steps overlap", lambda: len(n) == 6 and all(apart(n[a]["box"], n[b]["box"]) for i, a in enumerate(ids) for b in ids[i + 1:]))
ok("texts fit in their shapes", lambda: all(v["texts"] and all(t[0] >= v["box"][0] - 1 and t[2] <= v["box"][2] + 1 and t[1] >= v["box"][1] - 2 and t[3] <= v["box"][3] + 2 for t in v["texts"]) for v in n.values()) and len(n) == 6)
e = g.evaluate("""() => [...document.querySelectorAll('.edge')].map((e) => { const l = e.getTotalLength(), m = e.getScreenCTM(), p = (d) => { const q = e.getPointAtLength(d).matrixTransform(m); return [q.x, q.y]; };
  return { from: e.dataset.from, to: e.dataset.to, a: p(0), b: p(l), head: !!(e.getAttribute('marker-end') || getComputedStyle(e).markerEnd !== 'none') }; })""")
ok("the right arrows", sorted((x["from"], x["to"]) for x in e) == sorted([("start", "enter"), ("enter", "correct"), ("correct", "open"), ("correct", "third"), ("third", "lock"), ("third", "enter")]))
def by(p, r, d=14): return r[0] - d <= p[0] <= r[2] + d and r[1] - d <= p[1] <= r[3] + d
ok("arrows start and end at their steps", lambda: len(e) > 4 and all(by(x["a"], n[x["from"]]["box"]) and by(x["b"], n[x["to"]]["box"]) for x in e))
ok("arrow heads", len(e) > 0 and all(x["head"] for x in e))
t = g.evaluate("() => [...document.querySelectorAll('text')].map((x) => x.textContent.trim().toLowerCase())")
ok("yes and no at both questions", t.count("yes") == 2 and t.count("no") == 2)
''', page=True)], image=IMG, rubric="Clear layout from top to bottom or left to right, arrows that don't cross steps, readable text."),
    boxed("bar-chart", "diagrams", 1, "Draw a bar chart (SVG)",
         "Draw a bar chart as /work/chart.svg (640 × 400) of these rainfall figures in mm: Jan 78, Feb 52, Mar 61, Apr 45, May 90, Jun 33. The bars are <rect class=\"bar\"> in this order, all start at zero on the same "
         "line, and their heights are in the right proportion. Label every bar with its month, show the values or an axis with numbers, and give the chart a title. No libraries." + TRY,
         [script("The chart is right", '''
g = page("chart.svg", 640, 400)
shot(g)
b = g.evaluate("() => [...document.querySelectorAll('rect.bar')].map((e) => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; })")
v = [78, 52, 61, 45, 90, 33]
ok("six bars", len(b) == 6)
ok("the same base line", lambda: len(b) == 6 and max(x[3] for x in b) - min(x[3] for x in b) < 1.5)
ok("heights in proportion", lambda: len(b) == 6 and all(abs((x[3] - x[1]) / (b[4][3] - b[4][1]) - k / 90) < .02 for x, k in zip(b, v)))
ok("from left to right, not overlapping", lambda: len(b) == 6 and all(x[2] <= y[0] + .5 for x, y in zip(b, b[1:])))
ok("inside the picture and big enough", lambda: all(x[0] >= 0 and x[1] >= 0 and x[2] <= 640 and x[3] <= 400 for x in b) and b[4][3] - b[4][1] > 120)
t = g.evaluate("() => [...document.querySelectorAll('text')].map((e) => { const r = e.getBoundingClientRect(); return [e.textContent.trim(), (r.left + r.right) / 2, r.top, r.left, r.right, r.bottom]; })")
def months(): return all(any(x[0].lower().startswith(m) and b[i][0] - 8 <= x[1] <= b[i][2] + 8 for x in t) for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun")))
ok("each month at its bar", months)
ok("a title", any(len(x[0]) > 7 and x[2] < 80 for x in t))
ok("numbers", sum(bool(re.search(r"\\d", x[0])) for x in t) >= 3)
ok("no text sticks out", len(t) > 6 and all(x[3] >= -1 and x[4] <= 641 and x[2] >= -1 and x[5] <= 401 for x in t))
''', page=True)], image=IMG, rubric="Easy to read: sensible colours, spacing and labels, a clear title with the unit."),
    boxed("sequence", "diagrams", 2, "Write a Mermaid sequence diagram",
         "Write /work/login.mmd, a Mermaid sequence diagram: the Browser sends the login form to the Server; the Server asks the Database for the user; the Database answers; if the password is right, the Server "
         "sends the Browser a session cookie, otherwise it answers with an error 401. Use the participants Browser, Server and Database and an alt block.",
         [script("The diagram is right", '''
t = read("login.mmd").strip()
L = [x.strip() for x in t.splitlines() if x.strip() and not x.strip().startswith("%%")]
ok("a sequence diagram, no code fence", L[0].startswith("sequenceDiagram"))
ok("three participants", all(re.search(rf"(participant|actor)\\s+(\\w+\\s+as\\s+)?{p}\\b|\\b{p}\\s*-", t) for p in ("Browser", "Server", "Database")))
names = {**{p: p for p in ("Browser", "Server", "Database")}, **{a: b.strip() for a, b in re.findall(r"(?:participant|actor)\\s+(\\w+)\\s+as\\s+(.+)", t)}}
m = [(names.get(a, a), names.get(b, b), w) for a, b, w in re.findall(r"^\\s*(\\w+)\\s*--?>>?[+-]?\\s*(\\w+)\\s*:\\s*(.+)$", t, re.M)]
pairs = [x[:2] for x in m]
ok("asked in the right order", lambda: pairs.index(("Browser", "Server")) < pairs.index(("Server", "Database")) < pairs.index(("Database", "Server")) < pairs.index(("Server", "Browser")))
k = [x.split()[0] for x in L]
ok("alt, else and end", lambda: k.index("alt") < k.index("else") < k.index("end"))
ok("cookie and 401", lambda: "cookie" in t.lower() and "401" in t and len([p for p in pairs if p == ("Server", "Browser")]) == 2)
known = r"^(sequenceDiagram|participant|actor|autonumber|title|alt|else|end|opt|loop|note|activate|deactivate|rect|\\w+\\s*--?(>>?|x|\\)))"
ok("every line is valid Mermaid", all(re.match(known, x, re.I) for x in L))
''')]),

    # ------------------------------------------------------------------------------- pictures
    boxed("draw-house", "pictures", 1, "Draw a house in a landscape (SVG)",
         "Draw a picture as /work/house.svg (800 × 600): a blue sky, green grass over the bottom quarter, a yellow sun in the upper right corner around (680, 110), and in the middle a house with a red roof whose "
         "middle is around (400, 240), walls in a light colour, two windows and a brown door that reaches the ground. Make it look nice: add a few details of your own." + TRY,
         [script("Everything is where it should be", '''
ok("house.svg can be drawn", lambda: globals().update(zip(("px", "size"), pixels("house.svg", 800, 600))) or True)
ok("blue sky", lambda: all(px(x, y)[2] > px(x, y)[0] + 15 and px(x, y)[3] > 200 for x, y in ((25, 40), (250, 25))))
ok("green grass", lambda: sum(px(x, 590)[1] > max(px(x, 590)[0], px(x, 590)[2]) for x in range(10, 800, 30)) > 19)
ok("yellow sun", lambda: (lambda c: c[0] > 200 and c[1] > 150 and c[2] < 150)(px(680, 110)))
ok("red roof", lambda: (lambda c: c[0] > 110 and c[0] > c[1] * 1.6 and c[0] > c[2] * 1.6)(px(400, 240)))
ok("light walls", lambda: sum(min(px(x, y)[:3]) > 150 for x in range(290, 520, 6) for y in range(300, 450, 6)) > 90)
ok("a brown door", lambda: sum((lambda c: 60 < c[0] < 190 and c[0] > c[1] * 1.15 and c[1] >= c[2] and c[2] < 110)(px(x, y)) for x in range(280, 530, 4) for y in range(330, 480, 4)) > 40)
ok("some detail", lambda: len(re.findall(r"<(path|circle|ellipse|polygon|rect|line)\\b", read("house.svg"))) >= 14)
''', page=True)], image=IMG, rubric="A pleasing picture that reads as a house at once; the parts fit together."),
    boxed("draw-cat", "pictures", 2, "Draw a cat (SVG)",
         "Draw a friendly sitting cat as /work/cat.svg (600 × 600), seen from the front, with ears, eyes, nose, whiskers, paws and a tail. Use curves and shading so it looks like a finished illustration, not like a few "
         "circles." + TRY,
         [script("A real drawing", '''
ok("cat.svg can be drawn", lambda: globals().update(zip(("px", "size"), pixels("cat.svg", 600, 600))) or True)
t = read("cat.svg") if os.path.isfile("/work/cat.svg") else ""
ok("enough shapes", len(re.findall(r"<(path|circle|ellipse|polygon|rect|line|polyline)\\b", t)) >= 15)
ok("curves", len(re.findall(r"[CcSsQqAa]\\s*-?[\\d.]", " ".join(re.findall(r"\\sd=[\\"']([^\\"']+)", t)))) >= 6)
def spread():
    bg = px(3, 3); p = [(x, y) for x in range(0, 600, 10) for y in range(0, 600, 10) if sum(abs(a - b) for a, b in zip(px(x, y), bg)) > 60]
    return len(p) > 400 and max(x for x, _ in p) - min(x for x, _ in p) > 180 and max(y for _, y in p) - min(y for _, y in p) > 300
ok("it fills the picture", spread)
ok("several colours", lambda: len({tuple(c // 40 for c in px(x, y)[:3]) for x in range(0, 600, 8) for y in range(0, 600, 8)}) >= 5)
''', page=True)], image=IMG, rubric="Clearly a cat, all parts named are there, and it looks like an illustration.", notes="Whether it looks good is for you to rate: open the result to see the picture."),
    boxed("draw-png", "pictures", 2, "Paint a picture with code (PNG)",
         "Make /work/sunset.png (640 × 400) with a Python program: a sky that goes smoothly from dark blue at the top to orange at the horizon (y = 260), a sun of radius 45 centred at (320, 230) in light yellow, and dark "
         "sea below the horizon with a brighter reflection of the sun in the middle. Only Python's standard library is there (no Pillow): write the PNG file yourself with zlib and struct.",
         [script("The picture is right", '''
ok("sunset.png can be opened", lambda: globals().update(zip(("px", "size"), pixels("sunset.png", 640, 400))) or True)
ok("640 x 400", lambda: list(size) == [640, 400])
ok("dark blue at the top", lambda: (lambda c: c[2] > c[0] and sum(c[:3]) < 330)(px(100, 4)))
ok("orange at the horizon", lambda: (lambda c: c[0] > 170 and c[0] > c[2] + 60)(px(60, 254)))
ok("a smooth sky", lambda: all(abs(px(60, y)[0] - px(60, y + 4)[0]) < 14 for y in range(0, 250, 4)) and px(60, 250)[0] > px(60, 120)[0] > px(60, 5)[0])
ok("the sun", lambda: all(px(x, y)[0] > 225 and px(x, y)[1] > 190 for x, y in ((320, 230), (290, 215), (350, 215))) and px(320, 170)[1] < px(320, 230)[1] - 15)
ok("dark sea with a reflection", lambda: sum(px(40, 330)[:3]) < 260 and max(sum(px(x, y)[:3]) for x in range(300, 341, 4) for y in range(275, 380, 3)) > sum(px(40, 330)[:3]) + 90)
''', page=True)], image=IMG),

    # ------------------------------------------------------------------------------- pages and simple games
    boxed("landing-page", "games", 2, "A page for a bakery",
         "Make a web page /work/index.html (one file, no libraries, no pictures from the web) for a small bakery called Morning Crumb: a top bar with links to the sections Menu, About and Contact, a large heading, a menu with at "
         "least six items and prices, opening hours, and a contact form (name, email, message) that shows a thank-you message without leaving the page and doesn't accept an empty name. It must look good and "
         "work on a phone (375 wide) as well as on a computer." + TRY,
         [script("The page works on a phone and a computer", '''
g = page("index.html", 375, 740)
ok("nothing sticks out on a phone", lambda: g.evaluate("document.documentElement.scrollWidth <= 376"))
ok("text is big enough on a phone", lambda: g.evaluate("parseFloat(getComputedStyle(document.body).fontSize) >= 14 && !!document.querySelector('meta[name=viewport]')"))
g.set_viewport_size({"width": 1280, "height": 800}); g.wait_for_timeout(300); shot(g)
ok("nothing sticks out on a computer", lambda: g.evaluate("document.documentElement.scrollWidth <= 1281"))
t = g.inner_text("body")
ok("the name, hours and six prices", "morning crumb" in t.lower() and len(re.findall(r"[$€£]\\s?\\d|\\d[.,]\\d\\d", t)) >= 6 and re.search(r"(?i)mon|daily|every day", t) is not None)
ok("the links lead to sections", lambda: g.evaluate("[...document.querySelectorAll('nav a, header a')].filter((a) => (a.getAttribute('href') || '').length > 1 && a.getAttribute('href')[0] === '#' && document.getElementById(a.getAttribute('href').slice(1))).length >= 3"))
ok("the form has labels", lambda: g.evaluate("[...document.querySelectorAll('form input:not([type=submit]):not([type=hidden]), form textarea')].every((e) => e.labels.length || e.getAttribute('aria-label')) && document.querySelectorAll('form textarea').length === 1"))
def send(name):
    f = g.locator("form"); i = f.locator("input:not([type=submit]):not([type=hidden])")
    i.nth(0).fill(name); f.locator("input[type=email]").fill("a@example.com"); f.locator("textarea").fill("Hello")
    f.locator("button, input[type=submit]").first.click(); g.wait_for_timeout(500)
    return bool(re.search(r"(?i)thank", g.inner_text("body")))
before = bool(re.search(r"(?i)thank(s| you) for (your|the|getting|reaching)", t))
ok("no empty names", lambda: not before and not send(""))
ok("thanks after sending", lambda: not before and send("Ada") and g.url.startswith("file:///work/index.html"))
ok("no errors in the page", not errors)
''', page=True)], image=IMG, rubric="Looks like a real bakery's page: warm colours, clear type, good spacing on both sizes."),
    boxed("tic-tac-toe", "games", 1, "Simple game: tic-tac-toe",
         f"Make tic-tac-toe for two players on one computer as {GAME} The nine fields are buttons with the ids c0 to c8 (left to right, top to bottom) that show X or O; X begins. An element with id status says whose turn it is and, at the "
         "end, \"X wins\", \"O wins\" or \"Draw\". A button with id new starts again. Taken fields and fields after the end do nothing. Make it look good." + TRY,
         [script("The game plays correctly", '''
g = page("index.html", 700, 800)
def play(s):
    g.click("#new")
    for i in s: g.evaluate(f"document.getElementById('c{i}').click()")
    return [g.inner_text(f"#c{i}").strip() for i in range(9)], g.inner_text("#status").lower()
ok("X begins and they take turns", lambda: play("04")[0] == ["X", "", "", "", "O", "", "", "", ""])
ok("it says whose turn it is", lambda: re.search(r"\\bx\\b", play("")[1]) and re.search(r"\\bo\\b", play("0")[1]) and not re.search(r"\\bx\\b", play("0")[1]))
ok("a taken field does nothing", lambda: play("001")[0][:2] == ["X", "O"])
ok("all eight lines win", lambda: all("x wins" in play([a, o[0], b, o[1], c])[1] for a, b, c in ((0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)) for o in [[k for k in range(9) if k not in (a, b, c)]]))
ok("O can win", lambda: "o wins" in play([0, 3, 1, 4, 8, 5])[1])
shot(g)
ok("a draw", lambda: "draw" in play([0, 1, 2, 4, 3, 5, 7, 6, 8])[1])
ok("nothing after the end", lambda: play([0, 3, 1, 4, 2, 5])[0][5] == "")
ok("a win with the ninth field isn't a draw", lambda: "x wins" in play([0, 1, 2, 3, 4, 5, 7, 6, 8])[1])
ok("no errors in the page", not errors)
''', page=True)], image=IMG, rubric="Looks good, is clear to play, and shows the winning line or something like it."),
    boxed("snake", "games", 1, "Simple game: snake",
         f"Make the game Snake as {GAME} The board is 20 × 20 fields on a <canvas id=\"board\">. The snake starts with 3 fields and moves on its own about 8 times a second; the arrow keys turn it, but never straight back. Food "
         "appears on a free field; eating it makes the snake one longer and adds 1 to the score. Hitting a wall or itself ends the game; Space starts again. Show the score.\n"
         "So that it can be tested, also set `window.game` with these functions: `state()` returns {snake: [[x, y], ...] with the head first, food: [x, y], dir: \"up\"|\"down\"|\"left\"|\"right\", score, over}; "
         "`pause(true)` stops it moving on its own and `pause(false)` lets it go on; `step()` moves it exactly one field; `turn(dir)` does what the arrow key does; `setFood(x, y)`; `reset()`." + TRY,
         [script("The game plays correctly", '''
g = page("index.html", 800, 900)
J = lambda x: g.evaluate(x)
S = lambda: J("game.state()")
D = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}
def new(): J("game.reset(); game.pause(true)"); return S()
def steps(n=1): J(f"for (let i = 0; i < {n}; i++) game.step()"); return S()
def moves():
    a = new(); b = steps(); d = D[a["dir"]]
    return len(a["snake"]) == 3 and len(b["snake"]) == 3 and b["snake"][0] == [a["snake"][0][0] + d[0], a["snake"][0][1] + d[1]]
ok("starts with 3 and moves one field", moves)
def key():
    a = new(); t = "ArrowUp" if a["dir"] in ("left", "right") else "ArrowLeft"
    g.keyboard.press(t); b = steps()
    return b["dir"] == t[5:].lower() and b["snake"][0] == [a["snake"][0][0] + D[b["dir"]][0], a["snake"][0][1] + D[b["dir"]][1]]
ok("the arrow keys turn it", key)
def back():
    a = new(); J(f"game.turn('{ {'up': 'down', 'down': 'up', 'left': 'right', 'right': 'left'}[a['dir']] }')"); b = steps()
    return b["dir"] == a["dir"] and not b["over"]
ok("never straight back", back)
def eat():
    a = new(); d = D[a["dir"]]; h = a["snake"][0]
    J(f"game.setFood({h[0] + d[0]}, {h[1] + d[1]})"); b = steps(); c = steps()
    return b["score"] == a["score"] + 1 and len(c["snake"]) == 4 and b["food"] not in b["snake"] and all(0 <= v < 20 for v in b["food"])
ok("eating makes it longer and scores", eat)
def wall(): new(); s = steps(25); return s["over"] and all(0 <= v < 20 for v in s["snake"][0])
ok("a wall ends the game", wall)
def again(): new(); steps(25); g.keyboard.press("Space"); s = S(); J("game.pause(true)"); return not s["over"] and s["score"] == 0
ok("Space starts again", again)
def itself():
    a = new()
    for _ in range(3):
        a = S(); d = D[a["dir"]]; J(f"game.setFood({a['snake'][0][0] + d[0]}, {a['snake'][0][1] + d[1]})"); steps()
    a = steps(); r = {"up": "right", "right": "down", "down": "left", "left": "up"}
    for _ in range(3): a = S(); J(f"game.turn('{r[a['dir']]}')"); a = steps()
    return a["over"] is True
ok("running into itself ends it", itself)
def alone(): J("game.reset(); game.pause(false)"); a = S(); g.wait_for_timeout(700); b = S(); J("game.pause(true)"); return a["snake"][0] != b["snake"][0]
ok("it moves on its own", alone)
new(); g.wait_for_timeout(200); shot(g)
ok("the board is drawn", lambda: J("(() => { const c = document.getElementById('board'), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data, s = new Set(); for (let i = 0; i < d.length; i += 16) s.add(d[i] + ',' + d[i + 1] + ',' + d[i + 2]); return s.size >= 3; })()"))
ok("no errors in the page", not errors)
''', page=True)], image=IMG, timeout=7200, rubric="Smooth, good looking, easy to see what happened when the game ends."),
    boxed("memory-game", "games", 2, "Simple game: matching pairs",
         f"Make a matching pairs (memory) game as {GAME} 16 cards in 4 rows are buttons with class=\"card\" and the attribute data-pair (the same for both cards of a pair, 8 pairs, in random order every time). Clicking a card turns it over "
         "(class \"open\"). Two open cards that match stay and get the class \"found\"; others turn back within a second, and until then no other card can be turned. An element with id moves counts the pairs tried; when all are "
         "found, an element with id status says \"You won\" and how many moves it took. A button with id new shuffles and starts again. Closed cards must not show their symbol." + TRY,
         [script("The game plays correctly", '''
g = page("index.html", 700, 850)
P = lambda: g.evaluate("[...document.querySelectorAll('button.card')].map((c) => c.dataset.pair)")
def cls(i): return g.evaluate(f"document.querySelectorAll('button.card')[{i}].className").split()
def hit(i): g.evaluate(f"document.querySelectorAll('button.card')[{i}].click()")
def moves(): return int(re.search(r"\\d+", g.inner_text("#moves"))[0])
ok("16 cards, 8 pairs", lambda: sorted(P().count(x) for x in set(P())) == [2] * 8)
def shuffled():
    a = []
    for _ in range(4): g.click("#new"); g.wait_for_timeout(120); a.append(tuple(P()))
    return len(set(a)) > 1
ok("shuffled every time", shuffled)
def wrong():
    g.click("#new"); g.wait_for_timeout(200); p = P(); j = next(i for i in range(1, 16) if p[i] != p[0]); k = next(i for i in range(1, 16) if i != j)
    hit(0); one = "open" in cls(0); hit(j); two = "open" in cls(j); hit(k); third = "open" in cls(k); g.wait_for_timeout(1300)
    return one and two and not third and "open" not in cls(0) + cls(j) and moves() == 1
ok("a wrong pair turns back, no third card", wrong)
def same(): g.click("#new"); g.wait_for_timeout(200); hit(0); hit(0); return moves() == 0 and "found" not in cls(0)
ok("clicking a card twice isn't a pair", same)
def win():
    g.click("#new"); g.wait_for_timeout(200); p = P()
    for n, x in enumerate(dict.fromkeys(p)):
        a, b = [i for i in range(16) if p[i] == x]; hit(a); hit(b); g.wait_for_timeout(120)
        if n == 3: shot(g)
        if "found" not in cls(a): g.wait_for_timeout(1000)
        if "found" not in cls(a) or "found" not in cls(b): return False
    t = g.inner_text("#status").lower(); return "you won" in t and "8" in t
ok("finding all pairs wins", win)
ok("no errors in the page", not errors)
''', page=True)], image=IMG, timeout=7200, rubric="Looks good and is pleasant to play; turning cards is animated."),
    boxed("fix-page", "troubleshooting", 2, "Fix a broken web page",
         "/work/index.html is a small shopping list, but it is broken: adding things doesn't work right, the total is wrong, removing one removes the wrong ones, and text typed by people can break the page (it is shown as "
         "HTML). Find and fix all mistakes. Keep the ids and classes." + TRY,
         [script("The page works", '''
g = page("index.html", 700, 700)
def add(n, p): g.fill("#name", n); g.fill("#price", str(p)); g.click("#add")
names = lambda: g.locator("#list li .name").all_inner_texts()
total = lambda: g.inner_text("#total").strip()
ok("add two things", lambda: (add("Milk", 1.5), add("Bread", 2.25)) and names() == ["Milk", "Bread"])
ok("the total", lambda: total() == "3.75")
ok("the fields are empty again", lambda: g.input_value("#name") == "" and g.input_value("#price") == "")
ok("nothing without a name", lambda: add("  ", 3) or len(names()) == 2)
ok("names are shown as text", lambda: add("<b>x</b>", 1) or names()[2] == "<b>x</b>")
ok("remove the right one", lambda: g.locator("#list li .del").nth(0).click() or (names() == ["Bread", "<b>x</b>"] and total() == "3.25"))
ok("the same name twice", lambda: (add("Tea", 1), add("Tea", 2), g.locator("#list li .del").nth(2).click()) and names() == ["Bread", "<b>x</b>", "Tea"] and total() == "5.25")
ok("no errors in the page", not errors)
shot(g)
''', page=True)], image=IMG, files={"index.html": '''<!doctype html>
<html lang="en">
<meta charset="utf-8">
<title>Shopping list</title>
<h1>Shopping list</h1>
<input id="name" placeholder="Thing"> <input id="price" placeholder="Price"> <button id="add">Add</button>
<ul id="list"></ul>
<p>Total: <span id="total">0.00</span></p>
<script>
let items = [];
function draw() {
  const list = document.getElementById("list");
  for (var i = 0; i < items.length; i++) {
    const li = document.createElement("li");
    li.innerHTML = "<span class='name'>" + items[i].name + "</span> " + items[i].price + " <button class='del'>x</button>";
    li.querySelector(".del").onclick = () => { items = items.filter((x) => x.name != items[i].name); draw(); };
    list.append(li);
  }
  let total = "";
  for (const x of items) total += x.price;
  document.getElementById("total").textContent = total.toFixed(2);
}
document.getElementById("add").onclick = () => {
  items.push({ name: document.getElementById("name").value, price: document.getElementById("price").value });
  draw();
};
</script>
</html>
'''}),

    # ------------------------------------------------------------------------------- complex games
    boxed("tetris", "games", 2, "Complex game: falling blocks",
         f"Make a full falling blocks game (like Tetris) as {GAME} The field is 10 wide and 20 high on a <canvas id=\"board\">, with all seven pieces (I O T S Z J L), a preview of the next piece, score, level and lines. Arrow left/right "
         "move, up turns, down moves faster, Space drops. Full lines disappear and everything above moves down; four at once give more than four times the points of one. It gets faster with the level, P pauses, Enter starts again.\n"
         "So that it can be tested, also set `window.game`: `state()` returns {board: 20 rows from top to bottom of 10 values, 0 = free, without the falling piece; piece: {type, cells: [[column, row] four times]}, next, score, lines, "
         "level, over}; `pause(bool)` stops and starts falling on its own; `left()`, `right()`, `rotate()`, `down()` (one row), `drop()` do what the keys do, also while paused with pause(true); `setPiece(type)` puts a new falling "
         "piece of that type at the top; `setBoard(rows)`; `reset()`." + TRY,
         [script("The game plays correctly", '''
g = page("index.html", 900, 950)
J = lambda x: g.evaluate(x)
S = lambda: J("game.state()")
def new(): J("game.reset(); game.pause(true)"); return S()
cells = lambda s: sorted(map(tuple, s["piece"]["cells"]))
E = [[0] * 10 for _ in range(20)]
ok("an empty field of 20 x 10", lambda: (lambda b: len(b) == 20 and all(len(r) == 10 and not any(r) for r in b))(new()["board"]))
def shapes():
    out = set()
    for t in "IOTSZJL":
        new(); J(f"game.setPiece('{t}')"); c = cells(S()); x, y = min(a for a, _ in c), min(b for _, b in c)
        if len(set(c)) != 4: return False
        out.add(tuple((a - x, b - y) for a, b in c))
    return len(out) == 7
ok("seven different pieces", shapes)
def turns():
    for t in "ITSZJL":
        new(); J(f"game.setPiece('{t}'); game.down(); game.down(); game.down()"); a = cells(S()); J("game.rotate()"); b = cells(S()); J("game.rotate(); game.rotate(); game.rotate()")
        if a == b or cells(S()) != a: return False
    return True
ok("pieces turn, four times is once around", turns)
def walls():
    new(); J("for (let i = 0; i < 15; i++) game.left()"); a = cells(S()); J("for (let i = 0; i < 25; i++) game.right()"); b = cells(S())
    return min(x for x, _ in a) == 0 and max(x for x, _ in b) == 9
ok("the walls stop them", walls)
def keys():
    new(); J("game.setPiece('T')"); a = cells(S()); g.keyboard.press("ArrowLeft"); b = cells(S()); g.keyboard.press("ArrowRight"); return b == [(x - 1, y) for x, y in a] and cells(S()) == a
ok("the arrow keys work", keys)
def drop(): new(); J("game.setPiece('O'); game.drop()"); s = S(); return sum(map(bool, sum(s["board"], []))) == 4 and all(sum(map(bool, r)) == 2 for r in s["board"][18:])
ok("dropping puts it at the bottom", drop)
def fill(n):
    """n full rows but for one column, a marker above them, and a standing I into the gap."""
    b = [r[:] for r in E]
    for y in range(20 - n, 20): b[y] = [1] * 9 + [0]
    b[19 - n][2] = 1
    new(); J(f"game.setBoard({json.dumps(b)}); game.setPiece('I'); game.down(); game.down()")
    if len({x for x, _ in cells(S())}) != 1: J("game.rotate()")
    J("for (let i = 0; i < 12; i++) game.right()"); before = S(); J("game.drop()"); a = S()
    return a["score"] - before["score"], a["lines"] - before["lines"], a["board"]
def one(): p, n, b = fill(1); return n == 1 and p > 0 and b[19][2] and sum(map(bool, sum(b, []))) == 4
ok("a full line disappears, the rest moves down", one)
def four(): p1, _, _ = fill(1); p4, n, b = fill(4); return n == 4 and p4 > 4 * p1 and b[19][2] and sum(map(bool, sum(b, []))) == 1
ok("four lines at once give more", four)
def over(): new(); J("for (let i = 0; i < 40 && !game.state().over; i++) game.drop()"); return S()["over"] is True
ok("the game ends when it is full", over)
def again(): g.keyboard.press("Enter"); s = S(); J("game.pause(true)"); return not s["over"] and s["score"] == 0
ok("Enter starts again", again)
def falls(): J("game.reset(); game.pause(false)"); a = cells(S()); g.wait_for_timeout(1700); b = cells(S()); J("game.pause(true)"); return a != b
ok("pieces fall on their own", falls)
fill(4); J("game.setPiece('T'); for (let i = 0; i < 5; i++) game.down()"); g.wait_for_timeout(200); shot(g)
ok("no errors in the page", not errors)
''', page=True)], rubric="Feels like the real game: colours per piece, preview, a landing shadow, clear game over, fits on the screen.", **BIG),
    boxed("platformer", "games", 3, "Complex game: a platform game with three levels",
         f"Make a side-scrolling platform game as {GAME} on a <canvas id=\"board\">: a player who runs (left/right arrows) and jumps (up or Space), with gravity, platforms, coins, spikes, moving enemies, three levels that get harder and are wider than "
         "the screen, 3 lives, a score, a camera that follows, a start screen, and a last screen after winning or losing. Draw everything with code, with a nice style and simple animation.\n"
         "So that it can be tested, also set `window.game`: `start()` starts at level 1 without a start screen; `pause(bool)` stops and starts time; `tick(ms)` lets that much time pass at once, also while paused (keys that are held "
         "count); `state()` returns {x, y (top left corner of the player), w, h, vx, vy, onGround, coins (collected), lives, level (1-3), won, over}; `items()` returns {platforms: [[x, y, w, h]], coins: [[x, y, w, h]] not collected yet, "
         "spikes: [[x, y, w, h]], goal: [x, y, w, h]} of the level, y pointing down; `goto(x, y)` puts the player there, standing still." + TRY,
         [script("The game plays correctly", '''
g = page("index.html", 1000, 700)
g.wait_for_timeout(300)
J = lambda x: g.evaluate(x)
S = lambda: J("game.state()")
I = lambda: J("game.items()")
def new(): J("game.start(); game.pause(true)"); J("for (let i = 0; i < 90; i++) game.tick(16)"); return S()
def ticks(n): J(f"for (let i = 0; i < {n}; i++) game.tick(16)"); return S()
ok("the player lands on the ground", lambda: (lambda s: s["onGround"] and any(abs(s["y"] + s["h"] - p[1]) < 3 for p in I()["platforms"]))(new()))
def run():
    a = new(); g.keyboard.down("ArrowRight"); b = ticks(12); g.keyboard.up("ArrowRight"); return b["x"] > a["x"] + 8
ok("the arrow key makes the player run", run)
def jump():
    a = new(); g.keyboard.down("ArrowUp"); b = ticks(10); g.keyboard.up("ArrowUp"); c = ticks(120); return b["y"] < a["y"] - 15 and not b["onGround"] and c["onGround"]
ok("jumping goes up and comes down", jump)
def air():
    new(); g.keyboard.down("ArrowUp"); ticks(8); g.keyboard.up("ArrowUp"); ticks(4); g.keyboard.down("ArrowUp")
    y = [S()["y"]]
    for _ in range(150):   # until it lands: a key still held may start the next jump
        s = ticks(1); y.append(s["y"])
        if s["onGround"]: break
    g.keyboard.up("ArrowUp"); top = y.index(min(y)); return s["onGround"] and all(b >= a - .01 for a, b in zip(y[top:], y[top + 1:]))
ok("falls after the top of a jump", air)
def touch(r): s = S(); J(f"game.goto({r[0] + r[2] / 2 - s['w'] / 2}, {r[1] + r[3] / 2 - s['h'] / 2})"); return ticks(2)
def coin(): a = new(); n = len(I()["coins"]); b = touch(I()["coins"][0]); return b["coins"] > a["coins"] and len(I()["coins"]) < n
ok("coins are collected", coin)
def spike():
    a = new()
    if not I()["spikes"]: touch(I()["goal"]); a = S()
    b = touch(I()["spikes"][0]); return b["lives"] == a["lives"] - 1
ok("spikes cost a life", spike)
def levels():
    new(); seen = [(S()["level"], len(I()["platforms"]), max(p[0] + p[2] for p in I()["platforms"]))]
    for _ in range(2): touch(I()["goal"]); ticks(90); seen.append((S()["level"], len(I()["platforms"]), max(p[0] + p[2] for p in I()["platforms"])))
    if not S()["won"]: touch(I()["goal"]); ticks(90)
    w = J("document.getElementById('board').width"); return [x[0] for x in seen] == [1, 2, 3] and all(x[2] > w for x in seen) and S()["won"]
ok("three wide levels, then you win", levels)
def lose():
    new()
    if not I()["spikes"]: touch(I()["goal"]); ticks(30)
    for _ in range(3): touch(I()["spikes"][0]); ticks(130)
    return S()["over"] is True
ok("the game ends after three lives", lose)
def alone(): J("game.start(); game.pause(false)"); g.keyboard.down("ArrowRight"); a = S(); g.wait_for_timeout(600); b = S(); shot(g); g.keyboard.up("ArrowRight"); return b["x"] > a["x"]
ok("it runs on its own", alone)
ok("the picture has many colours", lambda: J("(() => { const c = document.getElementById('board'), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data, s = new Set(); for (let i = 0; i < d.length; i += 64) s.add((d[i] >> 4) + ',' + (d[i + 1] >> 4) + ',' + (d[i + 2] >> 4)); return s.size >= 8; })()"))
ok("no errors in the page", not errors)
''', page=True)], rubric="Fun and fair: good controls, levels that can be finished, a nice look, clear start and end screens.", **BIG),
    boxed("shooter-3d", "games", 3, "Complex game: a 3D maze shooter",
         f"Make a first-person 3D shooter in a maze as {GAME} on a <canvas id=\"board\">: textured or shaded walls (raycasting or WebGL, your choice), W/A/S/D to walk, the mouse or the left/right arrows to look around, a click or Space to "
         "shoot, enemies that come closer and hurt you, health, ammunition, score, a small map, a start screen and an end screen.\n"
         "So that it can be tested, also set `window.game`: `load({map, player: {x, y, angle}, enemies: [{x, y}]})` starts a game at once on that map (rows of 0 = free and 1 = wall, every field is 1 × 1, map[row][column], x = column "
         "direction, y = row direction, angle in radians, 0 looks along +x, growing towards +y); `pause(bool)` stops and starts time; `tick(ms)` lets that much time pass at once and draws, also while paused (keys that are held count); `shoot()` shoots "
         "straight ahead; `state()` returns {x, y, angle, health, ammo, score, over, enemies: [{x, y, hp}] that are alive}." + TRY,
         [script("The game plays correctly", '''
g = page("index.html", 1000, 700)
g.wait_for_timeout(300)
J = lambda x: g.evaluate(x)
S = lambda: J("game.state()")
ROOM = [[1] * 12] + [[1] + [0] * 10 + [1] for _ in range(10)] + [[1] * 12]
def load(x=2.5, y=5.5, a=0.0, enemies=(), m=None): J(f"game.load({json.dumps({'map': m or ROOM, 'player': {'x': x, 'y': y, 'angle': a}, 'enemies': [{'x': p, 'y': q} for p, q in enemies]})}); game.pause(true)"); J("game.tick(16)"); return S()
def ticks(n): J(f"for (let i = 0; i < {n}; i++) game.tick(16)"); return S()
def pic():
    J("game.tick(1)"); return g.locator("#board").screenshot(timeout=30000)
ok("the start position", lambda: (lambda s: abs(s["x"] - 2.5) < .1 and abs(s["y"] - 5.5) < .1 and abs(s["angle"]) < .05)(load()))
def look(): load(); a = pic(); load(a=1.1); b = pic(); load(x=8.5); c = pic(); return a != b and a != c and b != c
ok("the picture changes with place and direction", look)
def depth():
    """A near wall fills more of the picture's middle column than a far one: compare the picture with walls near and far."""
    col = lambda: J("(() => { const c = document.createElement('canvas'), s = document.getElementById('board'); game.tick(1); c.width = 1; c.height = 100; c.getContext('2d').drawImage(s, s.width * .45, 0, 1, s.height, 0, 0, 1, 100); return [...c.getContext('2d').getImageData(0, 0, 1, 100).data]; })()")
    load(x=10.2); a = col(); load(x=1.5); b = col()
    diff = sum(sum(abs(a[i * 4 + k] - b[i * 4 + k]) for k in range(3)) > 24 for i in range(100)); return diff > 15
ok("near walls look bigger", depth)
def walk():
    load(); g.keyboard.down("w"); b = ticks(20); g.keyboard.up("w"); load(a=math.pi / 2); g.keyboard.down("w"); c = ticks(20); g.keyboard.up("w")
    return b["x"] > 2.7 and abs(b["y"] - 5.5) < .1 and c["y"] > 5.7 and abs(c["x"] - 2.5) < .1
ok("W walks where you look", walk)
def side(): load(); g.keyboard.down("d"); b = ticks(20); g.keyboard.up("d"); load(); g.keyboard.down("s"); c = ticks(10); g.keyboard.up("s"); return b["y"] > 5.7 and c["x"] < 2.45
ok("S goes back and D to the right", side)
def wall():
    load(a=.4); g.keyboard.down("w"); inside = all(1 < s["x"] < 11 and 1 < s["y"] < 11 for s in (ticks(12) for _ in range(25))); g.keyboard.up("w"); return inside and S()["x"] > 5
ok("no walking through walls", wall)
def turn(): load(); g.keyboard.down("ArrowRight"); b = ticks(15); g.keyboard.up("ArrowRight"); return .05 < b["angle"] % (2 * math.pi) < 3.2
ok("the arrows look around", turn)
def hit():
    a = load(enemies=[(6.5, 5.5)]); hp = a["enemies"][0]["hp"]; J("game.shoot()"); b = ticks(3)
    return b["ammo"] < a["ammo"] and (not b["enemies"] or b["enemies"][0]["hp"] < hp)
ok("shooting hits the enemy ahead", hit)
def miss(): a = load(a=math.pi, enemies=[(6.5, 5.5)]); hp = a["enemies"][0]["hp"]; J("game.shoot()"); b = ticks(3); return len(b["enemies"]) == 1 and b["enemies"][0]["hp"] == hp
ok("shooting the other way misses", miss)
def cover():
    m = [r[:] for r in ROOM]; m[5][5] = m[4][5] = m[6][5] = 1; a = load(enemies=[(8.5, 5.5)], m=m); hp = a["enemies"][0]["hp"]; J("game.shoot()"); b = ticks(2); return len(b["enemies"]) == 1 and b["enemies"][0]["hp"] == hp
ok("walls stop shots", cover)
def kill():
    a = load(enemies=[(6.5, 5.5)])
    for _ in range(25):
        if not S()["enemies"]: break
        J("game.shoot()"); ticks(40)
        e = S()["enemies"]
        if e: load_angle = math.atan2(e[0]["y"] - S()["y"], e[0]["x"] - S()["x"]);
        if e and abs(load_angle - S()["angle"]) > .15: return False
    return not S()["enemies"] and S()["score"] > a["score"]
ok("enemies can be beaten and give points", kill)
def hurt(): a = load(enemies=[(5.5, 5.5)]); return any(ticks(20)["health"] < a["health"] for _ in range(35))
ok("enemies come and hurt you", hurt)
load(a=.3, enemies=[(6.5, 6.6), (8.5, 7.8)]); J("game.tick(16)"); shot(g)
ok("no errors in the page", not errors)
''', page=True)], rubric="Looks and feels like a small finished shooter: depth, light, clear enemies, good controls, fair difficulty.", **BIG),
]
