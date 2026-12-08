"""Blender stage of the walk-mesh / cells prototype. Run headless:

  blender --background --factory-startup docs/map/scrooges_house_map.blend --python tools/level/blender_level.py -- export build/level
  blender ... --python tools/level/blender_level.py -- pvs build/level

export: reads the reference map and writes geom.json:
  - quads: an estimate of the *game* geometry (finish planes, stairs as tread + riser, door
    leaves, prop hulls) split on a world grid like the game's split.json
  - obstacles: 2D convex hulls of furniture groups, per floor level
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
                "Second floor office door", "Scrooge's heavy door"}
OPEN_DOORS = {"Lumber-room door (open)", "Sitting-room door (open)", "Bedroom door (open)"}
SKIP_COLL = {"Labels (plans)"}
FINISH_WORDS = (" wall ", " floor", " ceiling", "floor landing", "boards", "paper", "panelling",
                "Dutch tiles", "Firebox throat", "limewash")
FURNITURE = ["Scrooge's chair", "Chair opposite", "Elbow table", "Writing table", "Sofa", "Bed ",
             "Mattress", "Bolster", "Tester", "Closet", "Washing-stand", "Old shoe", "Fish-basket",
             "Old fire-guard", "Fire-guard", "Lumber-room chimney breast", "Chimney breast (",
             "Surround jamb", "Hob ", "Newel", "Dressing-gown", "Plain stone surround",
             "Cold hearth"]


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
    if " architrave" in n or n.endswith(" cap"):
        return "skip"                       # baked into the wall / door / newel texture
    if n.startswith("Chimney breast (") or "firebox back" in n.lower():
        return "skip"                       # covered by paper / panelling / tiles planes
    if any(w in n for w in FINISH_WORDS) or n.endswith(" glass"):
        return "finish"
    return "hull"


def export():
    quads, obstacles = [], []
    groups = {}
    for ob in bpy.data.objects:
        if ob.type != "MESH":
            continue
        kind = classify(ob)
        polys, vs = world_polys(ob)
        n = base(ob.name)
        lo, hi = dims(vs)
        # furniture footprints, grouped (before the skip: the chimney breast blocks but isn't drawn)
        g = next((f for f in FURNITURE if n.startswith(f)), None)
        if g:
            lvl = max(L for L in LEVELS if L <= lo.z + 0.05)
            groups.setdefault((g, lvl, coll_of(ob)), []).extend([(v.x, v.y) for v in vs])
        if kind == "skip":
            continue
        keep = []
        if kind in ("finish", "slab"):
            for (pts, nn, area) in polys:
                if area < 0.002:
                    continue
                if kind == "slab" and abs(nn.z) > 0.1:
                    continue                 # slab top/bottom are covered by floor/ceiling finishes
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
            big = sorted(polys, key=lambda t: -t[2])[:2]
            keep = [(p, nn) for (p, nn, _) in big]
        else:                                # prop hull: skip thin and tiny things (texture detail)
            d = sorted([hi.x - lo.x, hi.y - lo.y, hi.z - lo.z])
            if d[2] < 0.10 or d[1] < 0.07 or d[0] < 0.015:
                continue
            if len(polys) <= 6:
                amax = max(area for (_, _, area) in polys)
                keep = [(p, nn) for (p, nn, area) in polys if area >= 0.02 and nn.z > -0.9
                        and (d[0] >= 0.035 or area >= 0.25 * amax)]
            else:                            # complex shape: its bounding box (5 faces)
                bx = [Vector((x, y, z)) for z in (lo.z, hi.z) for y in (lo.y, hi.y) for x in (lo.x, hi.x)]
                fc = [((0, 1, 3, 2), (0, 0, -1)), ((4, 6, 7, 5), (0, 0, 1)), ((0, 4, 5, 1), (0, -1, 0)),
                      ((2, 3, 7, 6), (0, 1, 0)), ((0, 2, 6, 4), (-1, 0, 0)), ((1, 5, 7, 3), (1, 0, 0))]
                keep = [([bx[i] for i in f], Vector(nv)) for (f, nv) in fc if nv[2] > -0.9]
        grid = GRID_CEIL if "ceiling" in n.lower() else GRID
        mat = ob.material_slots[0].material.name if ob.material_slots and ob.material_slots[0].material else ""
        for (pts, nn) in keep:
            whole = kind == "hull" or " tread " in n or " riser " in n
            parts = split_poly(pts, nn, 10.0) if whole else split_rows(pts, nn, grid)
            for q in parts:
                quads.append({"p": [[round(c, 4) for c in v] for v in q], "n": [round(c, 4) for c in nn],
                              "obj": n, "kind": kind, "mat": mat, "coll": coll_of(ob)})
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


def occluder_bvh():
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


if MODE == "export":
    export()
elif MODE == "pvs":
    pvs()
