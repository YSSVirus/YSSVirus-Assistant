"""The inside of the CAD box (cad.py is the outside): runs a CadQuery script or opens a CAD file, measures the result, draws it
and writes it in other formats. It runs only in a locked container: a tar with job.json and maybe the file comes in through stdin, a
tar with the results goes out through stdout.

Memory: this process only loads the libraries. The script runs in a child, which writes the shapes down with their measures;
then every file and picture is made in a child of its own. The system ends the child, not this one, when memory runs out;
then it is done again coarser and one picture at a time. So there is an answer as long as the shape itself can be made.

This process must never use the CAD engine itself: that starts helper threads, which don't come along into a child, and the
child would wait for them for ever.
"""
import contextlib
import io
import json
import math
import os
import re
import signal
import struct
import sys
import tarfile
import traceback
import warnings
import zipfile
from xml.etree import ElementTree

warnings.filterwarnings("ignore")
os.environ.setdefault("VTK_DEFAULT_OPENGL_WINDOW", "vtkEGLRenderWindow")   # drawn by the processor, without a screen
for _k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS"):
    os.environ.setdefault(_k, "1")

VIEWS = {   # where one looks from, what is up there
    "iso": ((-1, -1.3, .95), (0, 0, 1)), "front": ((0, -1, 0), (0, 0, 1)), "back": ((0, 1, 0), (0, 0, 1)), "left": ((-1, 0, 0), (0, 0, 1)),
    "right": ((1, 0, 0), (0, 0, 1)), "top": ((0, 0, 1), (0, 1, 0)), "bottom": ((0, 0, -1), (0, -1, 0)), "iso_back": ((1, 1.3, .95), (0, 0, 1)),
    "iso_below": ((-1, -1.3, -.95), (0, 0, 1))}
WORDS = {"iso": "from front left, above", "front": "Front (x, z)", "back": "Back (x, z)", "left": "Left (y, z)", "right": "Right (y, z)", "top": "Top (x, y)",
         "bottom": "Bottom (x, y)", "iso_back": "from back right, above", "iso_below": "from front left, below"}
ACROSS = {"front": (0, 2), "back": (0, 2), "left": (1, 2), "right": (1, 2), "top": (0, 1), "bottom": (0, 1)}
COLOURS = [(.55, .66, .76), (.88, .60, .34), (.50, .73, .52), (.80, .52, .60), (.62, .56, .80), (.82, .76, .42), (.45, .74, .76), (.70, .62, .54)]
CUT = (.93, .42, .25)      # where the model was cut open
MESHES = ("stl", "obj", "ply", "3mf")
W = os.environ.get("YSS_CAD_DIR", "/tmp/cad")
OUT = W + "/out"
STEP_SECS = 100      # for one picture, one file


class Said(Exception):
    """A reason in words."""


def write(name, data):
    with open(f"{OUT}/{name}", "wb") as f:
        f.write(data)


# ------------------------------------------------------------------------------------------------ opening files

def read_3mf(path):
    pts, tris = [], []
    with zipfile.ZipFile(path) as z:
        name = next((n for n in z.namelist() if n.lower().endswith(".model")), None)
        if not name or z.getinfo(name).file_size > 300 * 2**20:
            raise Said("there is no model in this 3MF file, or it is too big")
        for _, e in ElementTree.iterparse(z.open(name)):
            tag = e.tag.rsplit("}", 1)[-1]
            if tag == "mesh":
                at = len(pts)
                pts += [tuple(float(v.get(k)) for k in "xyz") for v in e.iter() if v.tag.endswith("}vertex") or v.tag == "vertex"]
                tris += [tuple(at + int(t.get(k)) for k in ("v1", "v2", "v3")) for t in e.iter() if t.tag.endswith("}triangle") or t.tag == "triangle"]
                e.clear()
    return poly(pts, tris)


def poly(pts, tris):
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
    p, c = vtkPoints(), vtkCellArray()
    p.SetDataTypeToDouble()
    for x in pts:
        p.InsertNextPoint(*x)
    for t in tris:
        c.InsertNextCell(3, t)
    out = vtkPolyData()
    out.SetPoints(p)
    out.SetPolys(c)
    return out


def triangles_only(pd):
    from vtkmodules.vtkFiltersCore import vtkCleanPolyData, vtkTriangleFilter
    c = vtkCleanPolyData()
    c.SetInputData(pd)
    c.SetToleranceIsAbsolute(True)
    c.SetAbsoluteTolerance(1e-6)
    t = vtkTriangleFilter()
    t.SetInputConnection(c.GetOutputPort())
    t.PassLinesOff()
    t.PassVertsOff()
    t.Update()
    return t.GetOutput()


def load_mesh(path, ext):
    if ext == "3mf":
        pd = read_3mf(path)
    else:
        from vtkmodules.vtkIOGeometry import vtkOBJReader, vtkSTLReader
        from vtkmodules.vtkIOPLY import vtkPLYReader
        r = {"stl": vtkSTLReader, "obj": vtkOBJReader, "ply": vtkPLYReader}[ext]()
        r.SetFileName(path)
        r.Update()
        pd = r.GetOutput()
    pd = triangles_only(pd)
    if not pd.GetNumberOfPolys():
        raise Said(f"there is no shape in this {ext.upper()} file")
    return pd


def load(path, ext):
    """(what the script gets as `part`, items to show, triangles only)"""
    import cadquery as cq
    if ext in ("step", "stp"):
        try:
            a = cq.Assembly.importStep(path)
            got = items_of(a, ext)
            if got:
                one = got[0]["shape"] if len(got) == 1 else cq.Compound.makeCompound([x["shape"] for x in got])
                return cq.Workplane(obj=one), got, None
        except Exception:  # noqa: BLE001  (a plain part, or one without names)
            pass
        part = cq.importers.importStep(path)
        return part, items_of(part, "part"), None
    if ext in ("iges", "igs"):
        from OCP.IGESControl import IGESControl_Reader
        r = IGESControl_Reader()
        if int(r.ReadFile(path)) != 1 or not r.TransferRoots():
            raise Said("this IGES file can't be read")
        part = cq.Workplane(obj=cq.Shape.cast(r.OneShape()))
        return part, items_of(part, "part"), None
    if ext in ("brep", "brp"):
        part = cq.Workplane(obj=cq.Shape.importBrep(path))
        return part, items_of(part, "part"), None
    if ext == "dxf":
        part = cq.importers.importDXF(path)
        return part, items_of(part, "outline"), None
    if ext in MESHES:
        pd = load_mesh(path, ext)
        return solid_from(pd), [], pd
    raise Said(f"files of the kind .{ext} can't be opened here")


def solid_from(pd):
    """A solid the script can cut and join, from a small closed mesh; else None."""
    import cadquery as cq
    n = pd.GetNumberOfPolys()
    if n > 4000 or open_edges(pd):
        return None
    try:
        faces = []
        for i in range(n):
            c = pd.GetCell(i)
            p = [cq.Vector(*pd.GetPoint(c.GetPointId(k))) for k in range(3)]
            faces.append(cq.Face.makeFromWires(cq.Wire.makePolygon(p, close=True)))
        s = cq.Solid.makeSolid(cq.Shell.makeShell(faces))
        return cq.Workplane(obj=s.fix() if s.Volume() > 0 else s)
    except Exception:  # noqa: BLE001  (a mesh that is no clean solid)
        return None


def items_of(x, name="part", colour=None):
    """Everything drawable in what a script made: [{name, shape, colour}]."""
    import cadquery as cq
    if x is None:
        return []
    if isinstance(x, cq.Assembly):
        out = []
        for shape, full, loc, c in x:
            c = c.toTuple()[:3] if c is not None else None
            out.append({"name": full.rsplit("/", 1)[-1] or full, "shape": cq.Shape.cast(shape.wrapped).moved(loc), "colour": c})
        return out
    if isinstance(x, cq.Sketch):
        w = cq.Workplane().placeSketch(x)
        x = w.val()._faces if hasattr(w.val(), "_faces") else w
    if isinstance(x, cq.Workplane):
        # by what it really is: shell() hands out a solid called a compound, and saved like that it lost its solid
        vals = [cq.Shape.cast(v.wrapped) for v in x.vals() if isinstance(v, cq.Shape)]
        if not vals:
            return []
        solids = [s for v in vals for s in v.Solids()]
        got = solids if solids and not all(isinstance(v, (cq.Solid, cq.Compound)) for v in vals) else vals
        if solids and not any(v.Solids() for v in vals):
            got = vals
        shape = got[0] if len(got) == 1 else cq.Compound.makeCompound(got)
        return [{"name": name, "shape": shape, "colour": colour}]
    if isinstance(x, cq.Shape):
        return [{"name": name, "shape": cq.Shape.cast(x.wrapped), "colour": colour}]
    if isinstance(x, dict):
        return [i for k, v in x.items() for i in items_of(v, str(k), colour)]
    if isinstance(x, (list, tuple)):
        return [i for n, v in enumerate(x) for i in items_of(v, f"{name} {n + 1}", colour)]
    return []


def colour_of(c):
    import cadquery as cq
    if c is None:
        return None
    try:
        if isinstance(c, cq.Color):
            return c.toTuple()[:3]
        if isinstance(c, str):
            if re.fullmatch(r"#[0-9a-fA-F]{6}", c):
                return tuple(int(c[i:i + 2], 16) / 255 for i in (1, 3, 5))
            return cq.Color(c).toTuple()[:3]
        v = [float(x) for x in c][:3]
        return tuple(x / 255 for x in v) if max(v) > 1 else tuple(v)
    except Exception:  # noqa: BLE001  (a colour name nobody knows: the usual one then)
        return None


def run_script(code, part, mesh):
    """(items, what it printed)"""
    import cadquery as cq
    shown, printed = [], io.StringIO()

    def show(obj, name=None, color=None, colour=None, options=None, **_):
        if isinstance(options, dict):
            color = color or options.get("color")
        shown.extend(items_of(obj, str(name or f"part {len(shown) + 1}"), colour_of(color if color is not None else colour)))
        return obj
    ns = {"__name__": "__main__", "cq": cq, "cadquery": cq, "math": math, "part": part, "mesh": mesh, "show": show, "show_object": show}
    try:
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
            exec(compile(code, "script.py", "exec"), ns)  # noqa: S102  (that is what this box is for)
    except SystemExit:
        pass
    except BaseException as e:  # noqa: BLE001
        lines, at = code.split("\n"), [f.lineno for f in traceback.extract_tb(e.__traceback__) if f.filename == "script.py"]
        if isinstance(e, SyntaxError) and e.filename == "script.py":
            at = [e.lineno or 1]
        where = f" in line {at[-1]}: {lines[at[-1] - 1].strip()[:200]}" if at and at[-1] <= len(lines) else ""
        text = str(e).strip().split("\n")[0][:400]
        raise Said(f"the script stopped{where}\n{type(e).__name__}{f': {text}' if text else ''}{hint(type(e).__name__, text)}"
                   + (f"\nIt had printed:\n{printed.getvalue()[-1500:]}" if printed.getvalue().strip() else "")) from None
    if not shown:
        for k in ("result", "assembly", "assy", "model"):
            shown = items_of(ns.get(k), k if k != "result" else "part")
            if shown:
                break
    if not shown:   # the last thing the script named that is a shape
        for k, v in reversed(list(ns.items())):
            if k not in ("part", "mesh") and not k.startswith("_"):
                shown = items_of(v, k)
                if shown:
                    break
    if not shown:
        raise Said("the script ran but left no shape: put the finished part in a variable named result, or call show(part, name=\"...\", color=\"...\") for each part"
                   + (f"\nIt printed:\n{printed.getvalue()[-1500:]}" if printed.getvalue().strip() else ""))
    return shown, printed.getvalue()


def hint(kind, text):
    if "StdFail_NotDone" in kind or "StdFail_NotDone" in text or "BRep_API: command not done" in text:
        return "\nUsually a fillet, chamfer or shell that is too big for the edges beside it: make it smaller, choose fewer edges, or do it before the cuts."
    if "Standard_NullObject" in kind + text or "Null TopoDS_Shape" in text:
        return "\nA step before this one gave no shape (an empty selection or a cut that removed everything)."
    if "No pending wires" in text or "pending" in text:
        return "\nDraw a closed outline first (rect, circle, polyline(...).close()), then extrude."
    return ""


# ------------------------------------------------------------------------------------------------ measuring

def r3(v):
    v = round(float(v), 3)
    return 0.0 if v == 0 else v


def whole(shapes):
    import cadquery as cq
    return shapes[0] if len(shapes) == 1 else cq.Compound.makeCompound(shapes)


def holes_of(shape):
    """Round holes and round outsides: {"d", "deep", "axis", "at", "inside"}, those on one axis put together."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cylinder
    from OCP.TopAbs import TopAbs_REVERSED
    found = {}
    for f in shape.Faces()[:3000]:
        s = BRepAdaptor_Surface(f.wrapped)
        if s.GetType() != GeomAbs_Cylinder:
            continue
        c = s.Cylinder()
        ax, r = c.Axis(), c.Radius()
        d, p = ax.Direction(), ax.Location()
        turn = abs(s.LastUParameter() - s.FirstUParameter())
        v = (d.X(), d.Y(), d.Z())
        k = max(range(3), key=lambda i: abs(v[i]))
        sign = 1 if v[k] > 0 else -1
        v = tuple(x * sign for x in v)
        o = (p.X(), p.Y(), p.Z())
        t = -sum(a * b for a, b in zip(o, v))
        near = tuple(a + b * t for a, b in zip(o, v))   # the point of the axis nearest to the middle of everything
        inside = (f.wrapped.Orientation() == TopAbs_REVERSED) == bool(c.Direct())
        a, b = sorted((s.FirstVParameter() * sign, s.LastVParameter() * sign))
        base = sum(x * y for x, y in zip(o, v))
        key = (round(r, 3), tuple(round(x, 3) for x in v), tuple(round(x, 2) for x in near), inside)
        e = found.setdefault(key, {"turn": 0.0, "a": a + base, "b": b + base})
        e["turn"] += turn if e["a"] <= b + base and a + base <= e["b"] else 0
        e["a"], e["b"] = min(e["a"], a + base), max(e["b"], b + base)
    out = []
    for (r, v, near, inside), e in found.items():
        if e["turn"] < 1.9 * math.pi:   # a rounded corner, not a hole
            continue
        axis = next((n for n, i in (("x", 0), ("y", 1), ("z", 2)) if v[i] > .9999), "slanted")
        out.append({"d": r3(2 * r), "deep": r3(e["b"] - e["a"]), "axis": axis, "at": [r3(x) for x in near], "inside": inside, "from": r3(e["a"]), "to": r3(e["b"])})
    return sorted(out, key=lambda x: (not x["inside"], -x["d"]))[:60]


def measure(items):
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape  # noqa: F401  (loaded before the memory is needed)
    shapes = [i["shape"] for i in items]
    every = whole(shapes)
    box = every.BoundingBox(1e-3)
    parts, bad = [], []
    for i in items[:200]:
        s, b = i["shape"], i["shape"].BoundingBox(1e-3)
        ok = s.isValid()
        if not ok:
            bad.append(i["name"])
        solid = bool(s.Solids())
        parts.append({"name": i["name"], "size": [r3(b.xlen), r3(b.ylen), r3(b.zlen)], "low": [r3(b.xmin), r3(b.ymin), r3(b.zmin)],
                      "volume": r3(s.Volume()) if solid and ok else 0, "solids": len(s.Solids()), "valid": ok})
    info = {"size": [r3(box.xlen), r3(box.ylen), r3(box.zlen)], "low": [r3(box.xmin), r3(box.ymin), r3(box.zmin)],
            "volume": r3(sum(p["volume"] for p in parts)), "area": r3(sum(s.Area() for s in shapes)), "solids": sum(p["solids"] for p in parts),
            "faces": len(every.Faces()), "edges": len(every.Edges()), "parts": parts, "count": len(items), "invalid": bad[:20], "flat": not every.Solids()}
    if not info["flat"]:
        c = whole([s for x in shapes for s in x.Solids()]).Center()
        info["centre"] = [r3(c.x), r3(c.y), r3(c.z)]
    try:
        info["round"] = holes_of(every)
    except Exception:  # noqa: BLE001  (only a help)
        info["round"] = []
    if 1 < len(items) <= 14:
        info["overlaps"] = overlaps(items)
    return info


def overlaps(items):
    out, boxes = [], [i["shape"].BoundingBox(1e-3) for i in items]
    for a in range(len(items)):
        for b in range(a + 1, len(items)):
            x, y = boxes[a], boxes[b]
            if any(lo >= hi - 1e-4 for lo, hi in ((max(x.xmin, y.xmin), min(x.xmax, y.xmax)), (max(x.ymin, y.ymin), min(x.ymax, y.ymax)), (max(x.zmin, y.zmin), min(x.zmax, y.zmax)))):
                continue
            try:
                v = sum(p.intersect(q).Volume() for p in items[a]["shape"].Solids() for q in items[b]["shape"].Solids())   # body by body: a compound counts twice
            except Exception:  # noqa: BLE001
                continue
            if v > 1e-3:
                out.append([items[a]["name"], items[b]["name"], r3(v)])
    return out


def open_edges(pd):
    from vtkmodules.vtkFiltersCore import vtkFeatureEdges
    f = vtkFeatureEdges()
    f.SetInputData(pd)
    f.BoundaryEdgesOn()
    f.NonManifoldEdgesOn()
    f.FeatureEdgesOff()
    f.ManifoldEdgesOff()
    f.Update()
    return f.GetOutput().GetNumberOfCells()


def measure_mesh(pd):
    from vtkmodules.vtkFiltersCore import vtkMassProperties
    m = vtkMassProperties()
    m.SetInputData(pd)
    m.Update()
    b, n = pd.GetBounds(), open_edges(pd)
    return {"size": [r3(b[1] - b[0]), r3(b[3] - b[2]), r3(b[5] - b[4])], "low": [r3(b[0]), r3(b[2]), r3(b[4])], "volume": 0 if n else r3(m.GetVolume()), "area": r3(m.GetSurfaceArea()),
            "triangles": pd.GetNumberOfPolys(), "open_edges": n, "mesh": True, "parts": [], "count": 1}


# ------------------------------------------------------------------------------------------------ cutting open

def section_of(text):
    m = re.fullmatch(r"\s*([xyz])\s*(?:=\s*(-?\d+(?:\.\d+)?))?\s*", str(text or ""), re.I)
    if not m:
        raise Said("section must look like x=0, y=12.5 or z=3 (what lies beyond it is left out)")
    return "xyz".index(m[1].lower()), None if m[2] is None else float(m[2])


def cut_items(items, axis, at):
    """The part towards the viewer taken away, so one looks inside: beyond x, before y (the front), above z."""
    import cadquery as cq
    b = whole([i["shape"] for i in items]).BoundingBox(1e-3)
    lo, hi = [b.xmin, b.ymin, b.zmin], [b.xmax, b.ymax, b.zmax]
    at = (lo[axis] + hi[axis]) / 2 if at is None else at
    p, q = [v - 1 for v in lo], [v + 1 for v in hi]
    if axis == 2:
        p[2] = at
    else:
        q[axis] = at          # the isometric view looks from low x and low y
    if any(q[k] - p[k] < 1e-6 for k in range(3)):
        raise Said(f"the cut {'xyz'[axis]}={at:g} doesn't touch the model, it lies from {r3(lo[axis]):g} to {r3(hi[axis]):g}")
    tool = cq.Solid.makeBox(q[0] - p[0], q[1] - p[1], q[2] - p[2], cq.Vector(*p))
    out = []
    for i in items:
        s = i["shape"].cut(tool)
        if s.Faces():
            out.append({**i, "shape": s, "cut": (axis, at)})
    if not out:
        raise Said(f"nothing is left of the model after the cut {'xyz'[axis]}={at:g}")
    return out, at


def cut_mesh(pd, axis, at):
    from vtkmodules.vtkCommonDataModel import vtkPlane, vtkPlaneCollection
    from vtkmodules.vtkFiltersGeneral import vtkClipClosedSurface
    b = pd.GetBounds()
    at = (b[2 * axis] + b[2 * axis + 1]) / 2 if at is None else at
    if not b[2 * axis] < at < b[2 * axis + 1]:
        raise Said(f"the cut {'xyz'[axis]}={at:g} doesn't touch the model, it lies from {r3(b[2 * axis]):g} to {r3(b[2 * axis + 1]):g}")
    p, all_ = vtkPlane(), vtkPlaneCollection()
    o, n = [0, 0, 0], [0, 0, 0]
    o[axis], n[axis] = at, -1 if axis == 2 else 1
    p.SetOrigin(*o)
    p.SetNormal(*n)
    all_.AddItem(p)
    c = vtkClipClosedSurface()
    c.SetInputData(pd)
    c.SetClippingPlanes(all_)
    c.SetScalarModeToColors()
    c.SetBaseColor(*COLOURS[0])
    c.SetClipColor(*CUT)
    c.Update()
    return c.GetOutput(), at


# ------------------------------------------------------------------------------------------------ triangles and pictures

def tolerance(size, rough):
    return max(max(size) / 1500, 1e-3) * rough


def mesh_items(items, size, rough):
    """[(points, triangles, colour, triangles on the cut)] of every item."""
    out = []
    for n, i in enumerate(items):
        base = i["colour"] or COLOURS[n % len(COLOURS)]
        pts, tris, cut, at = [], [], [], i.get("cut")
        for f in i["shape"].Faces():
            v, t = f.tessellate(tolerance(size, rough), .25 * min(rough, 3))
            k = len(pts)
            pts += [(p.x, p.y, p.z) for p in v]
            on = at and v and all(abs((p.x, p.y, p.z)[at[0]] - at[1]) < 1e-5 for p in v)
            (cut if on else tris).extend((a + k, b + k, c + k) for a, b, c in t)
        out.append((pts, tris, base, cut))
    return out


def ply(meshes):
    head, vs, fs, k = [], io.BytesIO(), io.BytesIO(), 0
    n = 0
    for pts, tris, colour, cut in meshes:
        for group, c in ((tris, colour), (cut, CUT)):
            if not group:
                continue
            rgb = struct.pack("3B", *(max(0, min(255, round(x * 255))) for x in c))
            for p in pts:
                vs.write(struct.pack("<3f", *p) + rgb)
            for t in group:
                fs.write(struct.pack("<B3i", 3, *(i + k for i in t)))
            k += len(pts)
            n += len(group)
    head = (f"ply\nformat binary_little_endian 1.0\nelement vertex {k}\nproperty float x\nproperty float y\nproperty float z\nproperty uchar red\nproperty uchar green\n"
            f"property uchar blue\nelement face {n}\nproperty list uchar int vertex_indices\nend_header\n")
    return head.encode() + vs.getvalue() + fs.getvalue()


def lines_of(items, size, rough):
    """The real edges of the shape, as chains of points."""
    out = []
    for i in items:
        for e in i["shape"].Edges():
            try:
                n = 2 if e.geomType() == "LINE" else max(6, int(28 / rough))
                out.append([p.toTuple() for p in e.positions([k / (n - 1) for k in range(n)])])
            except Exception:  # noqa: BLE001  (an edge without length)
                pass
    return out


def draw(name, views, size, low, meshes=None, lines=None, surface=None, px=520):
    """One picture with a view in each field, drawn without a graphics card."""
    import vtkmodules.vtkRenderingFreeType  # noqa: F401  (the writing in the picture)
    import vtkmodules.vtkRenderingOpenGL2  # noqa: F401
    from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkFiltersCore import vtkFeatureEdges, vtkPolyDataNormals
    from vtkmodules.vtkIOImage import vtkPNGWriter
    from vtkmodules.vtkRenderingAnnotation import vtkAxesActor
    from vtkmodules.vtkRenderingCore import vtkActor, vtkLight, vtkPolyDataMapper, vtkRenderer, vtkRenderWindow, vtkTextActor, vtkWindowToImageFilter
    from vtkmodules.vtkInteractionWidgets import vtkOrientationMarkerWidget  # noqa: F401

    def actor(pd, colour, light=True, wide=1.0, own=False):
        m = vtkPolyDataMapper()
        m.SetInputData(pd)
        m.SetScalarVisibility(own)
        m.SetResolveCoincidentTopologyToPolygonOffset()
        a = vtkActor()
        a.SetMapper(m)
        p = a.GetProperty()
        p.SetColor(*colour)
        p.SetLineWidth(wide)
        p.SetLighting(light)
        p.SetAmbient(.28)
        p.SetDiffuse(.75)
        return a

    actors = []
    for pts, tris, colour, cut in meshes or []:
        for group, c in ((tris, colour), (cut, CUT)):
            if group:
                n = vtkPolyDataNormals()
                n.SetInputData(poly(pts, group))
                n.SplittingOn()
                n.SetFeatureAngle(25)
                n.ConsistencyOff()
                n.Update()
                actors.append(actor(n.GetOutput(), c))
    if surface is not None:
        actors.append(actor(surface, COLOURS[0], own=surface.GetCellData().GetScalars() is not None))
        f = vtkFeatureEdges()
        f.SetInputData(surface)
        f.SetFeatureAngle(28)
        f.ColoringOff()
        f.Update()
        actors.append(actor(f.GetOutput(), (.1, .13, .17), False, 1.3))
    if lines:
        p, c = vtkPoints(), vtkCellArray()
        for chain in lines:
            ids = [p.InsertNextPoint(*x) for x in chain]
            c.InsertNextCell(len(ids), ids)
        pd = vtkPolyData()
        pd.SetPoints(p)
        pd.SetLines(c)
        actors.append(actor(pd, (.1, .13, .17), False, 1.6))
    cols = 1 if len(views) == 1 else 2 if len(views) <= 4 else 3
    rows = math.ceil(len(views) / cols)
    w = vtkRenderWindow()
    w.SetOffScreenRendering(1)
    w.SetMultiSamples(4)
    big = px * (3 if len(views) == 1 else 2) // 2
    w.SetSize(cols * big, rows * big * (3 if len(views) == 1 else 4) // (4 if len(views) == 1 else 5))
    mid = [a + b / 2 for a, b in zip(low, size)]
    half = math.dist((0, 0, 0), size) / 2 or 1
    for k, v in enumerate(views):
        ren = vtkRenderer()
        x, y = k % cols, rows - 1 - k // cols
        ren.SetViewport(x / cols, y / rows, (x + 1) / cols, (y + 1) / rows)
        ren.SetBackground(*((.965, .97, .975) if (x + y) % 2 else (.985, .988, .99)))
        for a in actors:
            ren.AddActor(a)
        for where, much in (((0, 0, 1), .8), ((.35, 1, .5), .45)):   # from the eye, and from above it, or the top looks darkest
            lamp = vtkLight()
            lamp.SetLightTypeToCameraLight()
            lamp.SetPosition(*where)
            lamp.SetIntensity(much)
            ren.AddLight(lamp)
        eye, up = VIEWS[v]
        d = math.dist((0, 0, 0), eye)
        cam = ren.GetActiveCamera()
        cam.ParallelProjectionOn()
        cam.SetFocalPoint(*mid)
        cam.SetPosition(*(m + e / d * half * 4 for m, e in zip(mid, eye)))
        cam.SetViewUp(*up)
        wide, high = w.GetSize()[0] / cols, w.GetSize()[1] / rows
        if v in ACROSS:
            a, b = ACROSS[v]
            cam.SetParallelScale(max(size[b] / 2, size[a] / 2 * high / wide, half * .02) * 1.42)
        else:
            cam.SetParallelScale(half * 1.1 * max(1, high / wide))
        ren.ResetCameraClippingRange()
        t = vtkTextActor()
        t.SetInput(WORDS[v] + (f"   {size[ACROSS[v][0]]:g} x {size[ACROSS[v][1]]:g}" if v in ACROSS else ""))
        t.GetTextProperty().SetFontSize(max(13, big // 32))
        t.GetTextProperty().SetColor(.12, .15, .2)
        t.SetPosition(10, 8)
        ren.AddViewProp(t)
        if v not in ACROSS:   # which way x, y and z go
            ax = vtkAxesActor()
            ln = half * .34
            ax.SetTotalLength(ln, ln, ln)
            ax.SetConeRadius(.25)
            for q in (ax.GetXAxisCaptionActor2D(), ax.GetYAxisCaptionActor2D(), ax.GetZAxisCaptionActor2D()):
                q.GetTextActor().SetTextScaleModeToNone()
                q.GetCaptionTextProperty().SetFontSize(max(12, big // 36))
                q.GetCaptionTextProperty().SetColor(.12, .15, .2)
                q.GetCaptionTextProperty().ItalicOff()
                q.GetCaptionTextProperty().ShadowOff()
            from vtkmodules.vtkCommonTransforms import vtkTransform
            tr = vtkTransform()
            tr.Translate(*(a - half * .1 for a in low))
            ax.SetUserTransform(tr)
            ren.AddActor(ax)
        w.AddRenderer(ren)
    w.Render()
    f = vtkWindowToImageFilter()
    f.SetInput(w)
    f.ReadFrontBufferOff()
    f.Update()
    p = vtkPNGWriter()
    p.SetFileName(f"{OUT}/{name}")
    p.SetInputConnection(f.GetOutputPort())
    p.Write()


def draw_dxf(path, px=1100):
    """A flat drawing as it is in the file, by its lines."""
    import ezdxf
    from ezdxf import bbox, disassemble  # noqa: F401
    from PIL import Image, ImageDraw
    doc = ezdxf.readfile(path)
    chains = []
    for p in disassemble.to_primitives(disassemble.recursive_decompose(doc.modelspace())):
        try:
            v = [(x.x, x.y) for x in p.vertices()] if not p.path else [(x.x, x.y) for x in p.path.flattening(.05)]
        except Exception:  # noqa: BLE001
            continue
        if v:
            chains.append(v)
        if len(chains) > 60_000:
            break
    if not chains:
        raise Said("there is nothing to draw in this DXF file")
    xs, ys = [x for c in chains for x, _ in c], [y for c in chains for _, y in c]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    k = (px - 80) / max(x1 - x0, y1 - y0, 1e-9)
    w, h = round((x1 - x0) * k) + 80, round((y1 - y0) * k) + 110
    im = Image.new("RGB", (w * 2, h * 2), (249, 250, 251))
    d = ImageDraw.Draw(im)
    for c in chains:
        q = [((x - x0) * k * 2 + 80, (y1 - y) * k * 2 + 80) for x, y in c]
        if len(q) > 1:
            d.line(q, fill=(35, 45, 60), width=3)
        else:
            d.ellipse((q[0][0] - 2, q[0][1] - 2, q[0][0] + 2, q[0][1] + 2), fill=(35, 45, 60))
    im = im.resize((w, h), Image.LANCZOS)
    ImageDraw.Draw(im).text((12, h - 24), f"{x1 - x0:g} x {y1 - y0:g}", fill=(35, 45, 60))
    im.save(f"{OUT}/view.png")
    kinds = {}
    for e in doc.modelspace():
        kinds[e.dxftype()] = kinds.get(e.dxftype(), 0) + 1
    return {"size": [r3(x1 - x0), r3(y1 - y0), 0], "low": [r3(x0), r3(y0), 0], "drawing": True, "entities": dict(sorted(kinds.items(), key=lambda x: -x[1])[:15]),
            "layers": [x.dxf.name for x in doc.layers][:30], "parts": [], "count": 1}


# ------------------------------------------------------------------------------------------------ saving

def save(kind, items, pd, size, rough):
    import cadquery as cq
    path = f"{OUT}/out.{kind}"
    if pd is not None:
        if kind not in ("stl", "ply", "obj"):
            raise Said(f"a model made of triangles (STL, OBJ, PLY, 3MF) can only be saved as stl, ply or obj, not as {kind}")
        from vtkmodules.vtkIOGeometry import vtkOBJWriter, vtkSTLWriter
        from vtkmodules.vtkIOPLY import vtkPLYWriter
        w = {"stl": vtkSTLWriter, "ply": vtkPLYWriter, "obj": vtkOBJWriter}[kind]()
        w.SetFileName(path)
        w.SetInputData(pd)
        if kind != "obj":
            w.SetFileTypeToBinary()
        w.Write()
        return
    shape = whole([i["shape"] for i in items])
    tol = tolerance(size, rough) / 2
    if kind in ("step", "glb"):
        a, used = cq.Assembly(name="model"), set()
        for n, i in enumerate(items):
            name = re.sub(r"[/\\]", "_", i["name"]) or "part"
            while name in used:
                name += "_"
            used.add(name)
            a.add(i["shape"], name=name, color=cq.Color(*(i["colour"] or COLOURS[n % len(COLOURS)])) if i["colour"] or len(items) > 1 or kind == "glb" else None)
        if kind == "step" and len(items) == 1 and not items[0]["colour"]:
            cq.exporters.export(cq.Workplane(obj=shape), path, "STEP")
        else:
            a.export(path, tolerance=tol, angularTolerance=.15 * rough) if kind == "glb" else a.export(path)
    elif kind == "brep":
        shape.exportBrep(path)
    elif kind in ("stl", "3mf"):
        cq.exporters.export(cq.Workplane(obj=shape), path, {"stl": "STL", "3mf": "3MF"}[kind], tolerance=tol, angularTolerance=.12 * rough)
    elif kind == "ply":
        write("out.ply", ply(mesh_items(items, size, rough)))
    elif kind == "svg":
        cq.exporters.export(cq.Workplane(obj=shape), path, "SVG", opt={"width": 900, "height": 700, "showAxes": False, "projectionDir": (-1, -1.3, .95), "strokeWidth": -1})
    elif kind == "dxf":
        w = cq.Workplane(obj=shape)
        if shape.Solids():   # what a laser cuts: the outline at half height
            b = shape.BoundingBox(1e-3)
            w = cq.Workplane(cq.Plane.XY(origin=(0, 0, (b.zmin + b.zmax) / 2))).add(shape).section()
        cq.exporters.exportDXF(w, path)
    else:
        raise Said(f"can't save as {kind}")
    if not os.path.isfile(path) or not os.path.getsize(path):
        raise Said(f"nothing came out as {kind}")


# ------------------------------------------------------------------------------------------------ the run

def child(f, secs=STEP_SECS):
    """Do it in a process of its own: "" when it worked, "memory" when the system ended it, else why not."""
    r, w = os.pipe()
    pid = os.fork()
    if not pid:
        os.close(r)
        said = "it stopped without a reason"
        try:
            signal.alarm(secs)
            try:
                with open("/proc/self/oom_score_adj", "w") as h:
                    h.write("1000")   # this one goes first when memory runs out
            except OSError:
                pass
            f()
            said = ""
        except Said as e:
            said = str(e)
        except MemoryError:
            said = "memory"
        except BaseException as e:  # noqa: BLE001
            said = f"{type(e).__name__}: {str(e).splitlines()[0][:300] if str(e) else ''}"
        os.write(w, (said or "-").encode()[:30_000])
        os._exit(0)
    os.close(w)
    got = b""
    while b := os.read(r, 4096):
        got += b
    os.close(r)
    _, code = os.waitpid(pid, 0)
    if os.WIFSIGNALED(code):
        if os.WTERMSIG(code) == signal.SIGALRM:
            return f"it wasn't done after {secs} seconds, so it was left out"
        return "memory" if os.WTERMSIG(code) == signal.SIGKILL else f"it crashed (signal {os.WTERMSIG(code)})"
    return "" if got == b"-" else got.decode("utf-8", "replace") or "it stopped without a reason"


def keep(where, items):
    """Shapes for the next process."""
    os.makedirs(f"{W}/{where}", exist_ok=True)
    for n, i in enumerate(items):
        i["shape"].exportBin(f"{W}/{where}/{n}.bin")
    with open(f"{W}/{where}/list.json", "w") as f:
        json.dump([{"name": i["name"], "colour": i["colour"], "cut": i.get("cut")} for i in items], f)


def kept(where):
    import cadquery as cq
    with open(f"{W}/{where}/list.json") as f:
        return [{**i, "shape": cq.Shape.importBin(f"{W}/{where}/{n}.bin")} for n, i in enumerate(json.load(f))]


def careful(what, f, light, notes):
    """Try it well, then coarser and coarser when there isn't enough memory for it."""
    why = ""
    for rough in ((4, 12) if light else (1, 4, 12)):
        why = child(lambda r=rough: f(r))
        if why != "memory":
            break
    else:
        notes.append(f"{what}: not enough memory, also not when done coarsely")
        return False
    if why:
        notes.append(f"{what}: {why}")
        return False
    if rough > 1:
        notes.append(f"{what}: done coarser, because memory was short (the measures are exact all the same)")
    return True


def make(job, src, ext):
    """Run the script or open the file, measure, and write the shapes down."""
    part, items, pd, printed = None, [], None, ""
    if src:
        try:
            part, items, pd = load(src, ext)
        except Said:
            raise
        except Exception as e:  # noqa: BLE001
            raise Said(f"this {ext.upper()} file can't be opened: {str(e).splitlines()[0][:300] if str(e) else type(e).__name__}") from None
        if not items and pd is None:
            raise Said(f"there is no shape in this {ext.upper()} file")
    if job.get("code"):
        if pd is not None and part is None and re.search(r"\bpart\b", job["code"]):
            raise Said("this mesh can't be used as a solid (`part`): it has over 4,000 triangles or isn't closed. It can be viewed, measured and saved as stl, ply or obj")
        items, printed = run_script(job["code"], part, pd)
        pd = None
    info = measure_mesh(pd) if pd is not None else measure(items)
    info["printed"] = printed[-4000:]
    if pd is None:
        keep("items", items)
    write("info.json", json.dumps({**info, "notes": ["the pictures weren't finished"]}).encode())   # from here on there is an answer


def work(job):
    notes, ext, light = [], (job.get("ext") or "").lower(), bool(job.get("light"))
    src = f"{W}/in.{ext}" if ext else ""
    if ext == "dxf" and not job.get("code"):
        info = draw_dxf(src)
        info["notes"] = notes
        write("info.json", json.dumps(info).encode())
        return
    import cadquery  # noqa: F401  (loaded once, here, for all the children)
    why = child(lambda: make(job, src, ext), secs=0)
    if why == "memory":
        raise MemoryError
    if why:
        raise Said(why)
    with open(f"{OUT}/info.json") as f:
        info = json.load(f)
    size, low, mesh = info["size"], info["low"], bool(info.get("mesh"))

    def things(where="items"):
        """(items, triangles only)"""
        if not mesh:
            return kept(where), None
        pd = load_mesh(src, ext)
        return [], cut_mesh(pd, *section_of(job["section"]))[0] if where == "cut" else pd

    for kind in job.get("save") or []:
        if kind != "png":
            careful(f"saving as {kind}", lambda r, k=kind: save(k, *things(), size, r), light, notes)
    where = "items"
    if job.get("section"):
        axis, at = section_of(job["section"])

        def cut():
            if mesh:
                cut_mesh(load_mesh(src, ext), axis, at)
            else:
                keep("cut", cut_items(kept("items"), axis, at)[0])
        why = child(cut)
        if why:
            notes.append(f"cutting it open: {'not enough memory' if why == 'memory' else why}. The pictures show it whole")
        else:
            where = "cut"
            info["section"] = f"{'xyz'[axis]}={r3(low[axis] + size[axis] / 2 if at is None else at):g}"

    def model(rough):
        items, surface = things(where)
        if surface is not None:
            t = triangles_only(surface)
            pts = [t.GetPoint(i) for i in range(t.GetNumberOfPoints())]
            tris = [tuple(t.GetCell(i).GetPointId(k) for k in range(3)) for i in range(t.GetNumberOfPolys())]
            write("model.ply", ply([(pts, tris, COLOURS[0], [])]))
        else:
            write("model.ply", ply(mesh_items(items, size, rough)))
    if not info.get("flat"):
        careful("the 3D view", model, light, notes)
    views = [v for v in job.get("views") or [] if v in VIEWS][:6]
    if views:
        if info.get("flat") and size[2] < 1e-6:
            views = ["top"]

        def pictures(rough, some=None):
            items, surface = things(where)
            draw("view.png", some or views, size, low, None if mesh else mesh_items(items, size, rough), None if mesh else lines_of(items, size, rough), surface,
                 px=520 if rough == 1 else 400 if rough == 4 else 300)
        if not careful("the pictures", pictures, light, notes) and len(views) > 1:
            careful("one picture", lambda r: pictures(r, views[:1]), True, notes)
    info["notes"], info["views"] = notes, views
    write("info.json", json.dumps(info).encode())


def main():
    out = os.dup(1)                 # what libraries print must not get between the results
    log = os.open("/dev/null", os.O_WRONLY)
    os.dup2(log, 1)
    os.makedirs(OUT, exist_ok=True)
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as t:
        for i in t:
            if re.fullmatch(r"job\.json|in\.[a-z0-9]{1,5}", i.name) and i.isreg():
                with open(f"{W}/{i.name}", "wb") as f:
                    src = t.extractfile(i)
                    while b := src.read(1 << 20):
                        f.write(b)
    try:
        with open(f"{W}/job.json", encoding="utf-8") as f:
            work(json.load(f))
    except Said as e:
        write("info.json", json.dumps({"error": str(e)}).encode())
    except MemoryError:
        os.kill(os.getpid(), signal.SIGKILL)   # the same to the other side as when the system ends it
    except BaseException as e:  # noqa: BLE001
        write("info.json", json.dumps({"error": f"{type(e).__name__}: {str(e)[:600]}"}).encode())
    with os.fdopen(out, "wb") as f, tarfile.open(fileobj=f, mode="w|") as t:
        for name in sorted(os.listdir(OUT)):
            t.add(f"{OUT}/{name}", name, recursive=False)
    os._exit(0)   # VTK and OpenCascade take their time to put everything away


if __name__ == "__main__":
    main()
