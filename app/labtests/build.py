"""CAD tests: parts with exact sizes, saved as STEP and measured in the box with CadQuery (image CAD_IMAGE, which also gives the
model the cad tool)."""
from __future__ import annotations

from labtests import CAD_IMAGE, boxed, number, script

# In front of a check: the saved part, and whether there is material at a point.
CAD = '''
import cadquery as cq
V = cq.Vector
def part(p):
    vals = cq.importers.importStep("/work/" + p).vals()
    s = [x for v in vals for x in v.Solids()] or [cq.Solid.makeSolid(x) for v in vals for x in v.Shells()]   # CadQuery itself saves a shelled part as a skin
    assert s, "no solid in the file"
    return s
def near(a, b, t=.05): return abs(a - b) <= t
def size(s):
    b = cq.Compound.makeCompound(s).BoundingBox(1e-3)
    return (b.xlen, b.ylen, b.zlen)
def low(s):
    b = cq.Compound.makeCompound(s).BoundingBox(1e-3)
    return (b.xmin, b.ymin, b.zmin)
def is_size(s, *want): return all(near(a, b) for a, b in zip(size(s), want))
def full(s, *p): return any(x.isInside(V(*p), 1e-5) for x in s)
def volume(s): return sum(x.Volume() for x in s)
def round_hole(s, at, axis, d, t=.06):
    """Empty just inside the circle and full just outside it, at eight places."""
    o = [k for k in range(3) if k != axis]
    def p(r, a):
        q = list(at); q[o[0]] += r * math.cos(a); q[o[1]] += r * math.sin(a); return q
    turn = [.2 + k * math.pi / 4 for k in range(8)]
    return not full(s, *at) and all(not full(s, *p(d / 2 - t, a)) and full(s, *p(d / 2 + t, a)) for a in turn)
S = []
'''
HOW = " You have the cad tool (CadQuery). Lengths are in millimetres. Look at the measures and pictures it gives you, and correct the part until it is right."


def cadbox(i, level, name, ask, checks, **kw):
    return boxed(i, "cad", level, name, ask + HOW, checks, image=CAD_IMAGE, memory="2g", rounds=40, **kw)


TESTS = [
    cadbox("cad-bracket", 1, "CAD: an angle bracket",
           "Make an angle bracket as one solid and save it as /work/bracket.step. The flat leg lies on z = 0 and is 60 wide (x from 0 to 60), 40 deep (y from 0 to 40) and 5 thick. The upright leg is also 60 wide and 5 thick, "
           "stands at y = 0 to 5 and reaches up to z = 50. Each leg has two 6 mm holes straight through it, at x = 15 and x = 45: in the flat leg at y = 25, in the upright leg at z = 30. No rounded edges.",
           [script("The bracket is right", CAD + '''
ok("bracket.step can be read", lambda: S.extend(part("bracket.step")) or True)
ok("one solid", lambda: len(S) == 1)
ok("60 x 40 x 50, in the right place", lambda: is_size(S, 60, 40, 50) and all(near(v, 0) for v in low(S)))
ok("holes in the flat leg", lambda: all(round_hole(S, (x, 25, 2.5), 2, 6) for x in (15, 45)))
ok("holes in the upright leg", lambda: all(round_hole(S, (x, 2.5, 30), 1, 6) for x in (15, 45)))
ok("nothing extra or missing", lambda: near(volume(S), 60 * 40 * 5 + 60 * 5 * 45 - 4 * math.pi * 9 * 5, 2))
''')]),
    cadbox("cad-read", 1, "CAD: measuring a file",
           "The file /work/spacer.step holds a round spacer with a hole through its middle. How wide is the hole, in millimetres? End with a line `Answer: <number>`.",
           [number(13.4, .05)],
           setup='''python3 - <<'E'
import cadquery as cq
cq.exporters.export(cq.Workplane().circle(17.25).extrude(22).faces(">Z").workplane().hole(13.4).faces("<Z").edges().chamfer(.8), "/work/spacer.step")
E'''),
    cadbox("cad-change", 2, "CAD: changing a finished part",
           "The file /work/plate.step holds a mounting plate, 90 × 60 × 6, lying on z = 0, with four small holes near its corners and a big one in the middle. Change two things and save the result as /work/plate2.step: "
           "make the plate 9 thick instead of 6 (the bottom stays on z = 0), and make the four corner holes 6.5 wide instead of 4.5, in the same places. Everything else stays as it is, also the rounded corners.",
           [script("The changed plate is right", CAD + '''
ok("plate2.step can be read", lambda: S.extend(part("plate2.step")) or True)
ok("one solid, 90 x 60 x 9 on z = 0", lambda: len(S) == 1 and is_size(S, 90, 60, 9) and near(low(S)[2], 0))
C = [(x, y) for x in (-37, 37) for y in (-22, 22)]
ok("corner holes 6.5 wide, all the way", lambda: all(round_hole(S, (x, y, z), 2, 6.5) for x, y in C for z in (.1, 8.9)))
ok("the big hole is as it was", lambda: all(round_hole(S, (6, 0, z), 2, 28) for z in (.1, 8.9)))
ok("the corners are still rounded", lambda: not full(S, 44.3, 29.3, 4) and full(S, 41.5, 26.5, 4))
ok("nothing extra or missing", lambda: near(volume(S), 9 * (5400 - (4 - math.pi) * 25 - 4 * math.pi * 3.25 ** 2 - math.pi * 196), 3))
''')], setup='''python3 - <<'E'
import cadquery as cq
p = cq.Workplane().rect(90, 60).extrude(6).edges("|Z").fillet(5)
p = p.cut(cq.Workplane().pushPoints([(x, y) for x in (-37, 37) for y in (-22, 22)]).circle(2.25).extrude(6)).cut(cq.Workplane().center(6, 0).circle(14).extrude(6))
cq.exporters.export(p, "/work/plate.step")
E'''),
    cadbox("cad-box", 2, "CAD: a box with a lid that fits",
           "Design a small box with a lid for 3D printing, as two solids in two files. /work/box.step: outside 80 × 50 × 30, standing on z = 0 and centred on x = y = 0, walls and bottom 2 thick, open at the top. "
           "/work/lid.step: drawn where it sits when closed, so its plate is 80 × 50 × 2 from z = 30 to z = 32, and under the plate is a rim that reaches 4 down into the box (z = 26 to 30), 1.5 thick, with a gap of 0.2 "
           "to the box's walls all around. No rounded edges.",
           [script("Box and lid are right", CAD + '''
L = []
ok("both files can be read", lambda: S.extend(part("box.step")) or L.extend(part("lid.step")) or True)
ok("one solid each", lambda: len(S) == 1 and len(L) == 1)
ok("the box is 80 x 50 x 30 on z = 0", lambda: is_size(S, 80, 50, 30) and near(low(S)[2], 0))
ok("walls and bottom are 2 thick", lambda: near(volume(S), 80 * 50 * 30 - 76 * 46 * 28, 3) and not full(S, 0, 0, 2.1) and full(S, 0, 0, 1.9))
ok("the lid sits on top", lambda: is_size(L, 80, 50, 6) and near(low(L)[2], 26) and full(L, 0, 0, 31))
ok("the rim is hollow, 1.5 thick with a gap of 0.2", lambda: near(volume(L), 80 * 50 * 2 + 4 * (75.6 * 45.6 - 72.6 * 42.6), 3) and full(L, 37.7, 0, 28) and not full(L, 37.85, 0, 28))
ok("they don't run into each other", lambda: sum(a.intersect(b).Volume() for a in S for b in L) < 1e-3)
''')]),
    cadbox("cad-flange", 3, "CAD: a flange with a hub and a keyway",
           "Make a flange as one solid and save it as /work/flange.step. Its axis is the z axis. A disc of 120 across and 12 thick stands on z = 0. On top of it, in the middle, is a round hub of 60 across that reaches up to z = 45. "
           "A bore of 30 goes all the way through along the axis, with a keyway 8 wide that is cut towards +x: its flat bottom is at x = 18.3, and it runs the whole length. Eight bolt holes of 9 go through the disc on a circle of 95 across, "
           "the first at an angle of 22.5° from the x axis, the others spaced evenly. The outer edge at the top of the disc has a 2 mm chamfer (45°), and the edge at the top outside of the hub has a 1.5 mm chamfer. No other edges are broken.",
           [script("The flange is right", CAD + '''
ok("flange.step can be read", lambda: S.extend(part("flange.step")) or True)
ok("one solid, 120 across and 45 high", lambda: len(S) == 1 and is_size(S, 120, 120, 45) and near(low(S)[2], 0))
ok("disc and hub", lambda: full(S, 0, 58, 5) and full(S, 0, 29.9, 30) and not full(S, 0, 30.1, 12.2) and not full(S, 40, 0, 12.1))
ok("the bore", lambda: all(not full(S, -14.94 * math.cos(a), 14.94 * math.sin(a), z) and full(S, -15.06 * math.cos(a), 15.06 * math.sin(a), z) for a in (-1, -.3, .4, 1.1) for z in (.2, 20, 44.8)))
ok("the keyway", lambda: all(not full(S, 18.2, y, z) and full(S, 18.4, y, z) for y in (-3.9, 0, 3.9) for z in (.2, 20, 44.8)) and full(S, 17, 4.1, 20) and full(S, 17, -4.1, 20))
B = [(47.5 * math.cos(math.radians(22.5 + 45 * k)), 47.5 * math.sin(math.radians(22.5 + 45 * k))) for k in range(8)]
ok("eight bolt holes", lambda: all(round_hole(S, (x, y, z), 2, 9) for x, y in B for z in (.2, 11.8)))
ok("the chamfer of the disc", lambda: not full(S, 0, 59.1, 11.1) and full(S, 0, 58.9, 10.9))
ok("the chamfer of the hub", lambda: not full(S, 0, 29.35, 44.35) and full(S, 0, 29.1, 44.1))
def want():
    f = cq.Workplane().circle(60).extrude(12).faces(">Z").edges().chamfer(2).union(cq.Workplane().circle(30).extrude(45).faces(">Z").edges().chamfer(1.5))
    f = f.cut(cq.Workplane().circle(15).extrude(45)).cut(cq.Workplane().center(9.15, 0).rect(18.3, 8).extrude(45)).cut(cq.Workplane().pushPoints(B).circle(4.5).extrude(12))
    return near(volume(S), f.val().Volume(), 12)
ok("nothing extra or missing", want)
''')]),
]
