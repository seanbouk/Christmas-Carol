"""Blender stage of the walk-mesh / cells prototype. Run headless:

  blender --background --factory-startup docs/map/scrooges_house_map.blend --python tools/level/blender_level.py -- export build/level
  blender ... --python tools/level/blender_level.py -- pvs build/level

export: reads the reference map and writes geom.json:
  - quads: an estimate of the *game* geometry (finish planes, stairs as tread + riser, door
    leaves, prop hulls) split on a world grid like the game's split.json
  - obstacles: 2D convex hulls of furniture groups, per floor level
faces: the game's faces as grids (faces.json) for tools/level/build_level.py
levelvis: per eye sample, the faces it sees; per candle sample, the face vertices it lights
pvs: reads walk.json (sample points from walkmesh.py), casts rays against the occluders
  (structure, closed doors, glass) and writes vis.json:
  - per eye sample: which quads are visible (any of 5 points on the quad)
  - per candle sample (two heights): which game vertices the candle can see within range
"""
import bpy
import bmesh
import json
import math
import os
import re
import sys
import time
from mathutils import Vector
from mathutils.bvhtree import BVHTree

args = sys.argv[sys.argv.index("--") + 1:]
MODE, OUT = args[0], os.path.abspath(args[1])
os.makedirs(OUT, exist_ok=True)

GRID = 0.8
GRID_CEIL = 1.6
F0 = 3.30
LEVELS = [0.0, 1.65, 3.30, 4.95, 6.80]
CANDLE_RANGE = 5.0          # beyond this the candle's falloff is below one gouraud step

CLOSED_DOORS = {"Front door", "Front office door", "Cellar door", "Back office door",
                "Second floor office door"}
OPEN_DOORS = {"Lumber-room door (open)", "Sitting-room door (open)", "Bedroom door (open)",
              "Scrooge's heavy door (open)"}
# trim: thin things fixed to a wall. The map floats them a set gap (2 cm) off the wall; the game
# sorts each just after the wall behind it, so they never z-fight with it
TRIM_WORDS = (" skirting", " dado rail", " cornice", " frame", " bar", " window board", " shutter",
              " architrave", "Fanlight bar", " wall string", " raised boards")
# meshes built face by face in the map (wound the right way, no box to orient): every face kept
EXACT = (" raised boards",)
# small solids whose every face shows (except the bottom): a newel's top and cap are small but seen
KEEP_ALL = ("Newel", "Disused bell")
# small parts the thin-thing filter would drop, but whose absence shows (floating seats, tables
# with no legs): their sides are kept
SMALL_PARTS = (" leg", " post", " back rail", "Elbow table foot", "Old fire-guard", "Bell spring bracket")
# details the game leaves out (they read as stray blocks at the Saturn's size)
GAME_SKIP = ("Saucepan", "Dead ash", "Cold grate", "Fire-guard bar")

THIN_TRIM = (" dado rail", " skirting", " cornice", " wall string", " architrave", " window board lip")
GAME_COLL = "Game versions (simple, for the Saturn)"
LAND_Y_MAP = 6.50                             # front edge of the stair flights (build_map.LAND_Y)
MAX_WHOLE = 1.6                               # a one-quad face longer than this is cut on the grid
HAS_GAME_VERSION = ("Scrooge's chair",)       # drawn from its simple game version instead
SKIP_COLL = {"Labels (plans)"}
FINISH_WORDS = (" wall ", " floor", " ceiling", "floor landing", "boards", "paper", "panelling",
                "Dutch tiles", "Firebox throat", "limewash", " lining", " reveal", " threshold")
FURNITURE = ["Scrooge's chair", "Chair opposite", "Elbow table", "Writing table", "Sofa", "Bed ",
             "Mattress", "Bolster", "Tester", "Closet", "Washing-stand", "Old shoe", "Fish-basket",
             "Old fire-guard", "Fire-guard", "Lumber-room chimney breast", "Chimney breast (",
             "Surround jamb", "Hob ", "Newel", "Dressing-gown", "Plain stone surround",
             "Cold hearth"] + sorted(OPEN_DOORS)      # open door leaves block the way too


def base(name):
    return re.sub(r"\.\d{3}$", "", name)


def coll_of(ob):
    return ob.users_collection[0].name if ob.users_collection else ""


def world_polys(ob):
    mw = ob.matrix_world
    me = ob.data
    vs = [mw @ v.co for v in me.vertices]
    out = []
    for p in me.polygons:
        pts = [vs[i] for i in p.vertices]
        n = (mw.to_3x3() @ p.normal).normalized()
        out.append((pts, n, p.area * abs(mw.determinant()) ** (2 / 3)))
    return out, vs


def dims(vs):
    lo = Vector((min(v.x for v in vs), min(v.y for v in vs), min(v.z for v in vs)))
    hi = Vector((max(v.x for v in vs), max(v.y for v in vs), max(v.z for v in vs)))
    return lo, hi


ADAPT = float(os.environ.get("ADAPT", "0"))   # e.g. 1.5: fine quads only within this of the candle
_CAND = None


def candle_points():
    """Everywhere the flame can be (from walkmesh.py's walk.json), as a numpy array."""
    global _CAND
    if _CAND is None:
        import numpy as np
        w = json.load(open(os.path.join(OUT, "walk.json")))
        _CAND = np.array(w["cand_samples"])
    return _CAND


def split_rows(pts, n, grid):
    """Adaptive: split on the coarse world grid (2 x grid), then split a coarse cell into 2 x 2
    fine ones if the candle can get within ADAPT of it. Both grids are world-aligned, so fine and
    coarse quads share edges (with T-junctions where they meet)."""
    if not ADAPT:
        return split_poly(pts, n, grid)
    import numpy as np
    coarse = split_poly(pts, n, grid * 2)
    cp = candle_points()
    out = []
    for q in coarse:
        Q = np.array([list(v) for v in q])
        lo, hi = Q.min(axis=0), Q.max(axis=0)
        d = np.maximum(np.maximum(lo - cp, 0), cp - hi)
        near = (np.einsum("ij,ij->i", d, d) < ADAPT * ADAPT).any()
        sz = hi - lo
        if near and sz.max() > grid + 0.05:
            out += split_poly([Vector(v) for v in q], n, grid)
        else:
            out.append(q)
    return out


def split_poly(pts, n, grid, zorg=0.0):
    """Split a planar polygon on a world-aligned grid (for axis-aligned planes) or on its own
    grid (otherwise). Returns quads as 4 corner lists. Rectangles split exactly; other shapes are
    approximated by their bounding rectangle in-plane."""
    a = max(range(3), key=lambda i: abs(n[i]))
    rect = len(pts) == 4 and all(sum(abs(pts[k][i] - pts[(k + 1) % 4][i]) > 1e-4 for i in range(3)) == 1
                                 for k in range(4))
    if abs(n[a]) > 0.999 and rect:             # axis-aligned rectangle: world grid
        u, v = [(i) for i in range(3) if i != a]
        us = [p[u] for p in pts]
        vs = [p[v] for p in pts]
        c = sum(p[a] for p in pts) / len(pts)

        def cuts(lo, hi, org):
            k0, k1 = math.floor((lo - org) / grid + 1e-6), math.ceil((hi - org) / grid - 1e-6)
            xs = [lo] + [org + k * grid for k in range(k0 + 1, k1) if lo + 0.05 < org + k * grid < hi - 0.05] + [hi]
            return xs
        cu = cuts(min(us), max(us), zorg if u == 2 else 0.0)
        cv = cuts(min(vs), max(vs), zorg if v == 2 else 0.0)
        quads = []
        for i in range(len(cu) - 1):
            for j in range(len(cv) - 1):
                q = []
                for (uu, vv) in ((cu[i], cv[j]), (cu[i + 1], cv[j]), (cu[i + 1], cv[j + 1]), (cu[i], cv[j + 1])):
                    p = [0.0, 0.0, 0.0]
                    p[a], p[u], p[v] = c, uu, vv
                    q.append(p)
                quads.append(q)
        return quads
    # general: in-plane basis from the longest edge
    e = max(((pts[(i + 1) % len(pts)] - pts[i]) for i in range(len(pts))), key=lambda w: w.length)
    bu = e.normalized()
    bv = n.cross(bu).normalized()
    o = pts[0]
    uv = [((p - o).dot(bu), (p - o).dot(bv)) for p in pts]
    u0, u1 = min(t[0] for t in uv), max(t[0] for t in uv)
    v0, v1 = min(t[1] for t in uv), max(t[1] for t in uv)
    nu, nv = max(1, math.ceil((u1 - u0) / grid - 0.06)), max(1, math.ceil((v1 - v0) / grid - 0.06))
    quads = []
    for i in range(nu):
        for j in range(nv):
            q = []
            for (di, dj) in ((i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)):
                uu = u0 + (u1 - u0) * di / nu
                vv = v0 + (v1 - v0) * dj / nv
                q.append(list(o + bu * uu + bv * vv))
            quads.append(q)
    return quads


def classify(ob):
    """'finish' | 'stair' | 'door' | 'hull' | 'skip'"""
    n = base(ob.name)
    c = coll_of(ob)
    if c in SKIP_COLL or n.endswith(" night"):
        return "skip"
    if c.startswith("Structure"):
        return "slab" if "slab" in n else "skip"
    if c.startswith("Ceilings"):
        return "finish"
    if n in CLOSED_DOORS or n in OPEN_DOORS:
        return "door"
    if " tread " in n or " riser " in n or n.endswith(" soffit") or " string" in n:
        return "stair"
    if any(n.startswith(g) for g in GAME_SKIP):
        return "skip"
    if any(n.startswith(g) for g in HAS_GAME_VERSION) and c != GAME_COLL:
        return "skip"                       # the detailed version: the game draws the simple one
    if n.startswith("Lumber-room chimney breast"):
        return "skip"                       # masonry under its limewash cladding
    if n.startswith("Chimney breast (") or "firebox back" in n.lower():
        return "skip"                       # covered by paper / panelling / tiles planes
    if any(w in n for w in FINISH_WORDS) or n.endswith(" glass"):
        return "finish"
    return "hull"


def kept_polys():
    """The game's surfaces from the map: (pts, normal, obj, kind, mat, coll, whole, grid)."""
    for ob in bpy.data.objects:
        if ob.type != "MESH":
            continue
        kind = classify(ob)
        if kind == "skip":
            continue
        polys, vs = world_polys(ob)
        n = base(ob.name)
        lo, hi = dims(vs)
        exact = any(w in n for w in EXACT)
        if kind in ("hull", "door", "stair") and not exact:
            # solids: face normals point away from the middle (some of the map's transformed boxes,
            # the door leaves in walls along y, come out inside-out)
            mid = (lo + hi) / 2
            polys = [(pts, nn if (sum(pts, Vector()) / len(pts) - mid).dot(nn) >= 0 else -nn, area)
                     for (pts, nn, area) in polys]
        keep = []
        if kind in ("finish", "slab"):
            for (pts, nn, area) in polys:
                if area < 0.002:
                    continue
                if kind == "slab":
                    # a slab only shows its edge over the stair well and, inside the stair hall
                    # (where there's no ceiling finish), its underside; the rest is behind finishes
                    c = sum(pts, Vector()) / len(pts)
                    well_edge = nn.y > 0.9 and abs(c.y - LAND_Y_MAP) < 0.06
                    stair_ceiling = nn.z < -0.9 and c.x < 4.0 and c.y > 4.9
                    if not (well_edge or stair_ceiling):
                        continue
                keep.append((pts, nn))
        elif kind == "stair":
            asc = Vector((0, 1, 0)) if " A " in n else Vector((0, -1, 0))
            for (pts, nn, area) in polys:
                if " tread " in n and nn.z > 0.9:
                    keep.append((pts, nn))
                elif " riser " in n and nn.dot(asc) < -0.9:
                    keep.append((pts, nn))
                elif n.endswith(" soffit") and nn.z < -0.3:
                    keep.append((pts, nn))
                elif " string" in n and abs(nn.x) > 0.9:
                    keep.append((pts, nn))
        elif kind == "door":
            # the whole slab (its edges show the door's thickness), but not its underside
            keep = [(p, nn) for (p, nn, area) in polys if area >= 0.002 and nn.z > -0.9]
        elif exact:
            keep = [(p, nn) for (p, nn, area) in polys if area >= 0.0005]
        else:                                # prop hull: skip thin and tiny things (texture detail)
            d = sorted([hi.x - lo.x, hi.y - lo.y, hi.z - lo.z])
            small = any(w in n for w in SMALL_PARTS)
            if small and d[2] >= 0.08 and d[0] >= 0.01:
                # legs, posts, rails: their sides (and a top if it's big enough to see)
                keep = [(p, nn) for (p, nn, area) in polys if area >= 0.002 and nn.z > -0.9
                        and (abs(nn.z) < 0.5 or area >= 0.004)]
                polys = []
            elif not any(w in " " + n for w in THIN_TRIM) and (d[2] < 0.10 or d[1] < 0.07 or d[0] < 0.015):
                continue
            thin = any(w in " " + n for w in THIN_TRIM)
            if not polys:
                pass
            elif len(polys) <= 6 and any(n.startswith(k) for k in KEEP_ALL):
                keep = [(p, nn) for (p, nn, area) in polys if area >= 0.002 and nn.z > -0.9]
            elif len(polys) <= 6 and thin:
                # thin trim (dado rails, cornices...) keeps its faces but the tiny ends, the one
                # facing down (skirting, rails) or up (cornices, hidden against the ceiling)
                up_hidden = " cornice" in n
                keep = [(p, nn) for (p, nn, area) in polys if area >= 0.004
                        and (nn.z < 0.9 if up_hidden else nn.z > -0.9)]
            elif len(polys) <= 6:
                amax = max(area for (_, _, area) in polys)
                keep = [(p, nn) for (p, nn, area) in polys if area >= 0.02 and nn.z > -0.9
                        and (d[0] >= 0.035 or area >= 0.25 * amax)]
            else:                            # complex shape: its bounding box (5 faces)
                bx = [Vector((x, y, z)) for z in (lo.z, hi.z) for y in (lo.y, hi.y) for x in (lo.x, hi.x)]
                fc = [((0, 1, 3, 2), (0, 0, -1)), ((4, 6, 7, 5), (0, 0, 1)), ((0, 4, 5, 1), (0, -1, 0)),
                      ((2, 3, 7, 6), (0, 1, 0)), ((0, 2, 6, 4), (-1, 0, 0)), ((1, 5, 7, 3), (1, 0, 0))]
                under = any(n.startswith(k) for k in KEEP_ALL)      # seen from below (the bell)
                keep = [([bx[i] for i in f], Vector(nv)) for (f, nv) in fc if nv[2] > -0.9 or under]
        grid = GRID_CEIL if "ceiling" in n.lower() else GRID
        mat = ob.material_slots[0].material.name if ob.material_slots and ob.material_slots[0].material else ""
        if kind == "slab":
            mat = "Painted panelling / joinery (drab)"   # a slab's edge shows as a painted fascia
        whole0 = kind in ("hull", "door") or " tread " in n or " riser " in n
        if any(w in " " + n for w in TRIM_WORDS):
            whole0 = False                   # trim is cut on the grid like walls (no long quads)
        is_trim = any(w in " " + n for w in TRIM_WORDS)
        for (pts, nn) in keep:
            whole, g = whole0, grid
            if is_trim:
                g = MAX_WHOLE                # long trim: 1.6 m pieces, enough to keep projection sane
            elif whole and kind != "door":
                ext = max((pts[(i + 1) % len(pts)] - pts[i]).length for i in range(len(pts)))
                if ext > MAX_WHOLE:
                    whole, g = False, MAX_WHOLE
            yield pts, nn, n, kind, mat, coll_of(ob), whole, g, ob.name


def export():
    quads, obstacles = [], []
    groups = {}
    for ob in bpy.data.objects:
        if ob.type != "MESH":
            continue
        n = base(ob.name)
        # furniture footprints, grouped (before the skip: the chimney breast blocks but isn't drawn)
        g = next((f for f in FURNITURE if n.startswith(f)), None)
        if g and " architrave" not in n and " lining" not in n:
            vs = [ob.matrix_world @ v.co for v in ob.data.vertices]
            lo, hi = dims(vs)
            lvl = max(L for L in LEVELS if L <= lo.z + 0.05)
            groups.setdefault((g, lvl, coll_of(ob)), []).extend([(v.x, v.y) for v in vs])
    for (pts, nn, n, kind, mat, c, whole, grid, _oid) in kept_polys():
        parts = split_poly(pts, nn, 10.0) if whole else split_rows(pts, nn, grid)
        for q in parts:
            quads.append({"p": [[round(c2, 4) for c2 in v] for v in q], "n": [round(c2, 4) for c2 in nn],
                          "obj": n, "kind": kind, "mat": mat, "coll": c})
    # balustrades: one cut-out panel per flight, between string and handrail
    for ob in bpy.data.objects:
        n = base(ob.name)
        if ob.type == "MESH" and n.endswith(" handrail") and n.startswith("Flight"):
            lo, hi = dims([ob.matrix_world @ v.co for v in ob.data.vertices])
            x = (lo.x + hi.x) / 2
            asc_up = " A " in n
            y0, y1 = lo.y, hi.y
            zb0, zb1 = (lo.z - 0.85, hi.z - 0.9) if asc_up else (hi.z - 0.9, lo.z - 0.85)
            q = [[x, y0, zb0], [x, y1, zb1], [x, y1, zb1 + 0.88], [x, y0, zb0 + 0.88]]
            quads.append({"p": q, "n": [1, 0, 0], "obj": n.replace("handrail", "balustrade"), "kind": "cutout",
                          "mat": "balusters", "coll": "Staircase"})
    for (g, lvl, c), pts in groups.items():
        obstacles.append({"name": g.strip(" ("), "level": lvl, "coll": c, "pts": pts})
    with open(os.path.join(OUT, "geom.json"), "w") as f:
        json.dump({"quads": quads, "obstacles": obstacles}, f)
    print("EXPORT", len(quads), "quads", len(obstacles), "obstacle groups")


def _grid_cuts(lo, hi, grid):
    """Cut positions along one world axis: the interval ends plus world grid lines inside it."""
    k0, k1 = math.floor(lo / grid + 1e-6), math.ceil(hi / grid - 1e-6)
    return [lo] + [k * grid for k in range(k0 + 1, k1) if lo + 0.05 < k * grid < hi - 0.05] + [hi]


def face_record(pts, n, whole, grid):
    """A game face: origin o, edges U and V (a parallelogram, U x V along the normal), and the
    cut positions along each (metres from o, ascending, first 0 and last |U| or |V|).
    Axis-aligned rectangles cut on the world grid; anything else on its own grid."""
    a = max(range(3), key=lambda i: abs(n[i]))
    rect = len(pts) == 4 and all(sum(abs(pts[k][i] - pts[(k + 1) % 4][i]) > 1e-4 for i in range(3)) == 1
                                 for k in range(4))
    if abs(n[a]) > 0.999 and rect:
        if a == 2:                                   # floors: U +x, V +y; ceilings: U +x, V -y
            ua, us, va, vs = 0, 1, 1, (1 if n[2] > 0 else -1)
        else:                                        # walls: V up, U = up x n (to the right, seen from the front)
            va, vs = 2, 1
            un = Vector((0, 0, 1)).cross(Vector((round(n[0]), round(n[1]), 0)))
            ua = 0 if abs(un.x) > 0.5 else 1
            us = 1 if un[ua] > 0 else -1
        lo = [min(p[i] for p in pts) for i in range(3)]
        hi = [max(p[i] for p in pts) for i in range(3)]
        o = [0.0, 0.0, 0.0]
        o[a] = sum(p[a] for p in pts) / len(pts)
        o[ua] = lo[ua] if us > 0 else hi[ua]
        o[va] = lo[va] if vs > 0 else hi[va]
        U, V = [0.0] * 3, [0.0] * 3
        U[ua] = us * (hi[ua] - lo[ua])
        V[va] = vs * (hi[va] - lo[va])

        def cuts(axis, sign, g):
            c = [lo[axis], hi[axis]] if whole else _grid_cuts(lo[axis], hi[axis], g)
            d = [x - lo[axis] for x in c] if sign > 0 else [hi[axis] - x for x in reversed(c)]
            return [round(x, 4) for x in d]
        return dict(o=o, U=U, V=V, cu=cuts(ua, us, grid), cv=cuts(va, vs, grid), axis=a)
    # a parallelogram (sloped strings, soffits, handrails, turned doors): exactly, U along its
    # longest sides
    if len(pts) == 4 and (pts[0] + pts[2] - pts[1] - pts[3]).length < 1e-3:
        e01, e03 = pts[1] - pts[0], pts[3] - pts[0]
        o, U, V = pts[0], e01, e03
        if e03.length > e01.length:
            U, V = e03, e01
        if U.cross(V).dot(n) < 0:                    # keep U x V along the normal
            o, U = o + U, -U
        lu, lv = U.length, V.length
        nu = 1 if whole else max(1, math.ceil(lu / grid - 0.06))
        nv = 1 if whole else max(1, math.ceil(lv / grid - 0.06))
        return dict(o=list(o), U=list(U), V=list(V),
                    cu=[round(lu * i / nu, 4) for i in range(nu + 1)],
                    cv=[round(lv * j / nv, 4) for j in range(nv + 1)], axis=-1)
    # general plane: in-plane basis from the longest edge
    e = max(((pts[(i + 1) % len(pts)] - pts[i]) for i in range(len(pts))), key=lambda w: w.length)
    bu = e.normalized()
    bv = n.normalized().cross(bu).normalized()
    p0 = pts[0]
    uv = [((p - p0).dot(bu), (p - p0).dot(bv)) for p in pts]
    u0, u1 = min(t[0] for t in uv), max(t[0] for t in uv)
    v0, v1 = min(t[1] for t in uv), max(t[1] for t in uv)
    o = p0 + bu * u0 + bv * v0
    lu, lv = u1 - u0, v1 - v0
    nu = 1 if whole else max(1, math.ceil(lu / grid - 0.06))
    nv = 1 if whole else max(1, math.ceil(lv / grid - 0.06))
    return dict(o=list(o), U=list(bu * lu), V=list(bv * lv),
                cu=[round(lu * i / nu, 4) for i in range(nu + 1)], cv=[round(lv * j / nv, 4) for j in range(nv + 1)],
                axis=-1)


def faces():
    """faces.json: the game's faces (grids) and the materials' texture / colour sources."""
    out = []
    for (pts, nn, n, kind, mat, c, whole, grid, oid) in kept_polys():
        r = face_record(pts, nn, whole, grid)
        trim = any(w in " " + n for w in TRIM_WORDS)
        r.update(n=[round(x, 5) for x in nn], obj=n, kind=kind, mat=mat, coll=c, trim=trim)
        r["_pts"] = [list(p) for p in pts]
        r["_oid"] = oid
        r["o"] = [round(x, 5) for x in r["o"]]
        r["U"] = [round(x, 5) for x in r["U"]]
        r["V"] = [round(x, 5) for x in r["V"]]
        out.append(r)
    # Trim rule: each trim object belongs to the wall (or glass) face it's fixed to; it moves 2 cm
    # proud of that face, and the game sorts it just after it (never through other walls).
    walls = [(i, r) for i, r in enumerate(out) if (r["kind"] == "finish" and r["axis"] >= 0) or r["kind"] == "door"]
    by_obj = {}
    for i, r in enumerate(out):
        if r["trim"]:
            by_obj.setdefault(r["_oid"], []).append(i)
    n_parented = 0
    for oid, fs in by_obj.items():
        allp = [Vector(p) for i in fs for p in out[i]["_pts"]]

        def span(a):
            ds = [p.dot(a) for p in allp]
            return max(ds) - min(ds)
        # walls the object lies flat against: it is thinnest along the wall's normal (a short
        # skirting piece by a corner used to pick the side wall)
        cands = []
        for wi, w in walls:
            wn = Vector(w["n"])
            Uh, Vh = Vector(w["U"]).normalized(), Vector(w["V"]).normalized()
            if span(wn) <= min(span(Uh), span(Vh)) + 1e-4:
                cands.append((wi, w, wn))

        def over(pt, w, wn):
            """distance in front of the wall, if pt lies over it (with a margin), else None"""
            d = (pt - Vector(w["o"])).dot(wn)
            if not (-0.01 <= d <= 0.15):
                return None
            o, U, V = Vector(w["o"]), Vector(w["U"]), Vector(w["V"])
            u, v = (pt - o).dot(U.normalized()), (pt - o).dot(V.normalized())
            if -0.12 <= u <= U.length + 0.12 and -0.12 <= v <= V.length + 0.12:
                return d
            return None
        # each face sorts with the wall under its own middle (a frame's middle is over its hole),
        # falling back to the wall under the object's middle
        lo = Vector((min(p.x for p in allp), min(p.y for p in allp), min(p.z for p in allp)))
        hi = Vector((max(p.x for p in allp), max(p.y for p in allp), max(p.z for p in allp)))
        obj_best = min(((d, wi) for wi, w, wn in cands for d in [over((lo + hi) / 2, w, wn)] if d is not None),
                       default=(None, None))[1]
        got = False
        for i in fs:
            fc = sum((Vector(p) for p in out[i]["_pts"]), Vector()) / len(out[i]["_pts"])
            best = min(((d, wi) for wi, w, wn in cands for d in [over(fc, w, wn)] if d is not None),
                       default=(None, obj_best))[1]
            if best is not None:
                out[i]["parent"] = best
                got = True
        n_parented += got
    for r in out:
        r.pop("_pts", None)
        r.pop("_oid", None)
    print("TRIM", len(by_obj), "trim objects,", n_parented, "pieces fixed to a wall")
    mats = {}
    for m in bpy.data.materials:
        tex, col = None, list(m.diffuse_color)[:3]
        if m.use_nodes and m.node_tree:
            for nd in m.node_tree.nodes:
                if nd.type == "TEX_IMAGE" and nd.image:
                    tex = os.path.splitext(nd.image.name)[0]
        mats[m.name] = dict(tex=tex, rgb=[round(x, 4) for x in col], scale=float(m.get("uv_scale", 1.0)))
    with open(os.path.join(OUT, "faces.json"), "w") as f:
        json.dump({"faces": out, "materials": mats}, f)
    print("FACES", len(out), "faces,", sum((len(r["cu"]) - 1) * (len(r["cv"]) - 1) for r in out), "quads")


def face_vertices(r):
    """A face's grid vertices, row by row (the order the game uses)."""
    o, U, V = Vector(r["o"]), Vector(r["U"]), Vector(r["V"])
    lu, lv = U.length, V.length
    return [o + U * (cu / lu) + V * (cv / lv) for cv in r["cv"] for cu in r["cu"]]


def occluder_bvh(furniture=False):
    verts, polys = [], []
    for ob in bpy.data.objects:
        if ob.type != "MESH" or coll_of(ob) in SKIP_COLL:
            continue
        n = base(ob.name)
        c = coll_of(ob)
        solid = (c.startswith("Structure") or n in CLOSED_DOORS or n.endswith(" glass")
                 or n.startswith("Chimney breast (") or "firebox back" in n.lower()
                 or n.startswith("Half landing") and "baluster" not in n and "rail" not in n
                 or n.endswith(" soffit") or " riser " in n or " tread " in n or n == "Closet"
                 or "shutter (closed)" in n)
        if furniture and any(n.startswith(f) for f in FURNITURE):
            solid = True
        if not solid:
            continue
        mw = ob.matrix_world
        k = len(verts)
        verts.extend([mw @ v.co for v in ob.data.vertices])
        polys.extend([[k + i for i in p.vertices] for p in ob.data.polygons])
    print("occluders:", len(polys), "polys")
    return BVHTree.FromPolygons(verts, polys, epsilon=0.0)


def clear(bvh, a, b):
    d = b - a
    L = d.length
    if L < 1e-4:
        return True
    hit = bvh.ray_cast(a, d / L, L - 0.02)
    return hit[0] is None


def pvs():
    t0 = time.time()
    with open(os.path.join(OUT, "geom.json")) as f:
        quads = json.load(f)["quads"]
    with open(os.path.join(OUT, "walk.json")) as f:
        walk = json.load(f)
    bvh = occluder_bvh()
    Q = []
    for q in quads:
        P = [Vector(v) for v in q["p"]]
        n = Vector(q["n"])
        c = sum(P, Vector()) / 4
        pts = [c + n * 0.01] + [c + (v - c) * 0.85 + n * 0.01 for v in P]
        Q.append((c, n, pts))
    eye_vis = []
    for s in walk["eye_samples"]:
        e = Vector(s)
        vis = []
        for qi, (c, n, pts) in enumerate(Q):
            if (e - c).dot(n) <= 0.0 and n.length > 0:
                continue                      # back-facing (cut-outs are two-sided)
            if any(clear(bvh, e, p) for p in pts):
                vis.append(qi)
        eye_vis.append(vis)
    print("eye samples done", round(time.time() - t0, 1), "s")
    # game vertices: quad corners, welded at 1 cm
    vidx, verts, qverts = {}, [], []
    for q in quads:
        ids = []
        for v in q["p"]:
            key = tuple(round(c * 100) for c in v)
            if key not in vidx:
                vidx[key] = len(verts)
                verts.append(Vector(v))
            ids.append(vidx[key])
        qverts.append(ids)
    vnorm = [Vector() for _ in verts]
    for q, ids in zip(quads, qverts):
        for i in ids:
            vnorm[i] += Vector(q["n"])
    probe = [v + (n.normalized() * 0.02 if n.length > 0 else Vector()) for v, n in zip(verts, vnorm)]
    cand_vis = []
    for s in walk["candle_samples"]:
        c = Vector(s)
        vis = [i for i, p in enumerate(probe) if (p - c).length < CANDLE_RANGE and clear(bvh, c, p)]
        cand_vis.append(vis)
    print("candle samples done", round(time.time() - t0, 1), "s")
    with open(os.path.join(OUT, "vis.json"), "w") as f:
        json.dump({"eye_vis": eye_vis, "cand_vis": cand_vis, "num_verts": len(verts), "qverts": qverts}, f)


def levelvis():
    """levelvis.json, for the game level:
      eye[k]: faces visible from eye sample k (any of 5 points on any of its quads)
      cand[k]: vertices (global index, faces.json order) the candle sample k sees within range.
    The candle also casts shadows from furniture; the eye visibility doesn't use furniture (a
    conservative PVS)."""
    t0 = time.time()
    fdat = json.load(open(os.path.join(OUT, "faces.json")))["faces"]
    walk = json.load(open(os.path.join(OUT, "walk.json")))
    bvh = occluder_bvh()
    bvh_c = occluder_bvh(furniture=True)
    fpts, verts, vprobe = [], [], []
    for r in fdat:
        n = Vector(r["n"])
        vs = face_vertices(r)
        nu1 = len(r["cu"])
        pts = []
        for j in range(len(r["cv"]) - 1):
            for i in range(nu1 - 1):
                q = [vs[j * nu1 + i], vs[j * nu1 + i + 1], vs[(j + 1) * nu1 + i + 1], vs[(j + 1) * nu1 + i]]
                c = sum(q, Vector()) / 4
                pts += [c + n * 0.01] + [c + (v - c) * 0.85 + n * 0.01 for v in q]
        fc = sum(vs, Vector()) / len(vs)
        fpts.append((Vector(r["o"]), n, pts))
        for v in vs:
            verts.append(v)
            vprobe.append(v + n * 0.02 + (fc - v).normalized() * 0.01)
    eye = []
    for s_ in walk["eye_samples"]:
        e = Vector(s_)
        vis = [fi for fi, (o, n, pts) in enumerate(fpts)
               if (e - o).dot(n) > 0 and any(clear(bvh, e, p) for p in pts)]
        eye.append(vis)
    print("eye samples done", round(time.time() - t0, 1), "s")
    cand = []
    for s_ in walk["cand_samples"]:
        c = Vector(s_)
        cand.append([i for i, p in enumerate(vprobe) if (p - c).length < CANDLE_RANGE and clear(bvh_c, c, p)])
    print("candle samples done", round(time.time() - t0, 1), "s")
    with open(os.path.join(OUT, "levelvis.json"), "w") as f:
        json.dump({"eye": eye, "cand": cand, "num_verts": len(verts)}, f)


if MODE == "export":
    export()
elif MODE == "pvs":
    pvs()
elif MODE == "faces":
    faces()
elif MODE == "levelvis":
    levelvis()
