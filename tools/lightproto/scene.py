"""Test scene for the lighting prototype: a stand-in for Scrooge's sitting room.

Everything is axis-aligned boxes, so every surface is a quad, which matches VDP1's native primitive.
Units are metres. y is up. The fireplace is on the z=0 wall; the camera looks at it from near z=4.5.
"""
import os

import numpy as np

# Face record: normal axis, plane coordinate, normal sign, the two in-plane axes (u, v),
# their bounds, and a material name.


def box(lo, hi, mat, inward=False, skip=()):
    """Faces of an axis-aligned box. inward=True gives room walls (normals point inside).
    skip lists faces to leave out, e.g. '-y' for a face resting on the floor."""
    faces = []
    for axis in range(3):
        for side, sgn in ((0, -1), (1, +1)):
            name = "-+"[side] + "xyz"[axis]
            if name in skip:
                continue
            ua, va = [a for a in range(3) if a != axis]
            faces.append(dict(
                axis=axis,
                coord=float(hi[axis] if side else lo[axis]),
                sign=-sgn if inward else sgn,
                ua=ua, va=va,
                lo=(float(lo[ua]), float(lo[va])),
                hi=(float(hi[ua]), float(hi[va])),
                mat=mat,
                name=name,
            ))
    return faces


ROOM = (5.0, 2.8, 4.5)
EPS = 1e-4


def _subtract(rect, hole):
    """Rectangle minus rectangle -> list of up to 4 rectangles. Rects are (u0, v0, u1, v1)."""
    u0, v0, u1, v1 = rect
    h0, k0, h1, k1 = max(u0, hole[0]), max(v0, hole[1]), min(u1, hole[2]), min(v1, hole[3])
    if h1 - h0 <= EPS or k1 - k0 <= EPS:
        return [rect]
    out = []
    if k0 - v0 > EPS: out.append((u0, v0, u1, k0))      # below the hole
    if v1 - k1 > EPS: out.append((u0, k1, u1, v1))      # above
    if h0 - u0 > EPS: out.append((u0, k0, h0, k1))      # left
    if u1 - h1 > EPS: out.append((h1, k0, u1, k1))      # right
    return out


def _cut_hidden(faces, solids):
    """Remove every part of a face that another solid box sits on or passes through.
    Hidden overlaps break painter's sorting (hidden bits get drawn over visible ones), waste
    VDP1 time, and leave patch grids misaligned with the real edges."""
    out = []
    for f in faces:
        a, c, sgn = f["axis"], f["coord"], f["sign"]
        rects = [(f["lo"][0], f["lo"][1], f["hi"][0], f["hi"][1])]
        for owner, (lo, hi) in enumerate(solids):
            if owner == f.get("owner"):
                continue
            touching = abs(lo[a] - c) < EPS if sgn > 0 else abs(hi[a] - c) < EPS
            through = lo[a] + EPS < c < hi[a] - EPS
            if not (touching or through):
                continue
            hole = (lo[f["ua"]], lo[f["va"]], hi[f["ua"]], hi[f["va"]])
            rects = [r for rect in rects for r in _subtract(rect, hole)]
        for r in rects:
            g = dict(f)
            g["lo"], g["hi"] = (r[0], r[1]), (r[2], r[3])
            out.append(g)
    return out


def build_scene(cupboard_gap=0.0):
    """cupboard_gap: pull the cupboard off the left wall by this much (metres)."""
    W, H, D = ROOM
    f = []
    solids = []

    def solid(lo, hi, mat, skip=()):
        faces = box(lo, hi, mat, skip=skip)
        for face in faces:
            face["owner"] = len(solids)
        solids.append((lo, hi))
        f.extend(faces)

    room = box((0, 0, 0), (W, H, D), "room", inward=True)
    for face in room:  # pick materials per room face
        face["mat"] = {"-y": "floor", "+y": "ceiling"}.get(face["name"], "wall")
    f += room

    # Fireplace on the z=0 wall, centred on x=2.5. The firebox sits between the pillars.
    solid((1.70, 0.00, 0.00), (2.05, 1.10, 0.40), "stone", skip=("-z", "-y"))   # left pillar
    solid((2.95, 0.00, 0.00), (3.30, 1.10, 0.40), "stone", skip=("-z", "-y"))   # right pillar
    solid((1.60, 1.10, 0.00), (3.40, 1.30, 0.48), "stone", skip=("-z",))        # mantel / lintel
    solid((1.80, 1.30, 0.00), (3.20, H, 0.34), "wall", skip=("-z", "+y"))       # chimney breast
    solid((1.55, 0.00, 0.40), (3.45, 0.05, 0.85), "stone", skip=("-y",))        # hearth slab

    # Table to the right, with legs, so there's an "under the car" shadow.
    solid((3.30, 0.72, 2.00), (4.40, 0.77, 2.80), "wood")
    for lx, lz in ((3.34, 2.04), (4.31, 2.04), (3.34, 2.71), (4.31, 2.71)):
        solid((lx, 0.0, lz), (lx + 0.05, 0.72, lz + 0.05), "wood", skip=("-y",))

    # Scrooge's armchair on the left, facing +x (towards the fire, roughly).
    solid((0.90, 0.00, 1.00), (1.50, 0.45, 1.60), "fabric", skip=("-y",))
    solid((0.75, 0.00, 1.00), (0.90, 1.10, 1.60), "fabric", skip=("-y",))

    # Cupboard against the left wall.
    g = cupboard_gap
    solid((0.00 + g, 0.00, 2.60), (0.50 + g, 1.90, 3.80), "wardrobe", skip=("-x", "-y"))

    # Floor, walls and ceiling also lose the parts covered by furniture.
    return _apply_edges(_cut_hidden(f, solids))


def _apply_edges(faces):
    """Cut faces along the edge loops in split.json (sharp texture/material changes must be
    quad edges, because the add-only gouraud works from each quad's average colour)."""
    import json
    with open(os.environ.get("LP_SPLIT") or os.path.join(os.path.dirname(__file__), "split.json")) as fh:
        edges = json.load(fh).get("edges", {})
    axes = {"x": 0, "y": 1, "z": 2}
    out = []
    for f in faces:
        rule = edges.get(f["mat"], {})
        cu, cv = [], []
        for ax_name, coords in rule.items():
            ax = axes.get(ax_name)
            if ax == f["ua"]:
                cu += coords
            elif ax == f["va"]:
                cv += coords
        (lu, lv), (hu, hv) = f["lo"], f["hi"]
        us = [lu] + sorted(c for c in cu if lu + 1e-6 < c < hu - 1e-6) + [hu]
        vs = [lv] + sorted(c for c in cv if lv + 1e-6 < c < hv - 1e-6) + [hv]
        for a, b in zip(us, us[1:]):
            for c, d in zip(vs, vs[1:]):
                g = dict(f)
                g["lo"], g["hi"] = (a, c), (b, d)
                out.append(g)
    return out


# ---------------------------------------------------------------- materials (albedo 0..1)

def _hash(i):
    x = np.sin(i * 12.9898 + 78.233) * 43758.5453
    return x - np.floor(x)


def flat_albedo(mat, p):
    """One flat colour per material zone (no texture detail), for untextured quads.
    Averaging the detailed texture per patch made every quad a slightly different colour,
    which read as a grid of big texels."""
    y, x, z = p[:, 1], p[:, 0], p[:, 2]
    out = np.empty((len(p), 3))
    if mat == "wall":
        out[:] = (0.20, 0.44, 0.22)                         # wallpaper
        out[y < 0.9] = (0.33, 0.21, 0.12)                   # panelling
        out[np.abs(y - 0.9) < 0.06] = (0.42, 0.28, 0.15)    # rail
        firebox = (z < 0.01) & (x > 2.05) & (x < 2.95) & (y < 1.10)
        out[firebox] = (0.10, 0.09, 0.08)
    else:
        flat = {"floor": (0.42, 0.27, 0.15), "ceiling": (0.72, 0.69, 0.62), "stone": (0.55, 0.53, 0.50),
                "wood": (0.34, 0.21, 0.11), "fabric": (0.48, 0.13, 0.11), "wardrobe": (0.56, 0.11, 0.08)}
        out[:] = flat.get(mat, (0.5, 0.5, 0.5))
    return out


def albedo(mat, p):
    """Procedural albedo for points p (N,3). Returns (N,3) in 0..1."""
    x, y, z = p[:, 0], p[:, 1], p[:, 2]
    n = len(p)
    out = np.empty((n, 3))
    if mat == "floor":
        board = np.floor(z / 0.18)
        tone = 0.80 + 0.35 * _hash(board)
        grain = 0.92 + 0.08 * np.sin(x * 9.0 + board * 3.1)
        gap = (np.abs(z / 0.18 - np.round(z / 0.18)) < 0.04)
        c = np.array([0.46, 0.30, 0.17])
        out[:] = c * (tone * grain)[:, None]
        out[gap] *= 0.35
    elif mat == "wall":
        stripe = (np.floor((x + z) / 0.12) % 2) == 0
        out[:] = np.array([0.17, 0.40, 0.19])
        out[stripe] = np.array([0.23, 0.48, 0.25])
        dado = y < 0.9
        out[dado] = np.array([0.33, 0.21, 0.12]) * (0.9 + 0.1 * np.sin(x * 20 + z * 20))[dado, None]
        rail = np.abs(y - 0.9) < 0.03
        out[rail] = np.array([0.42, 0.28, 0.15])
        # soot on the back of the firebox
        firebox = (z < 0.01) & (x > 2.05) & (x < 2.95) & (y < 1.10)
        out[firebox] = np.array([0.10, 0.09, 0.08])
    elif mat == "ceiling":
        out[:] = np.array([0.72, 0.69, 0.62])
    elif mat == "stone":
        bx = np.floor(x / 0.25 + np.floor(y / 0.12) * 0.5) + np.floor(z / 0.25) * 7
        by = np.floor(y / 0.12)
        out[:] = np.array([0.55, 0.53, 0.50]) * (0.85 + 0.25 * _hash(bx * 3.7 + by))[:, None]
    elif mat == "wood":
        out[:] = np.array([0.34, 0.21, 0.11]) * (0.85 + 0.15 * np.sin((x + z) * 30 + y * 5))[:, None]
    elif mat == "wardrobe":
        out[:] = np.array([0.56, 0.11, 0.08]) * (0.85 + 0.15 * np.sin((x + z) * 30 + y * 5))[:, None]
    elif mat == "fabric":
        out[:] = np.array([0.48, 0.13, 0.11]) * (0.9 + 0.1 * np.sin(x * 60) * np.sin(z * 60))[:, None]
    else:
        out[:] = 0.5
    return np.clip(out, 0.0, 1.0)
