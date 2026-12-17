"""Build the game level from the map exports (plan step 3).

  python tools/level/build_level.py build/level saturn/level/gen

Reads (from build/level, made by tools/level/run_level.sh):
  faces.json     the game's faces as grids, and the materials (blender_level.py faces)
  levelvis.json  what each eye sample sees, what each candle sample lights (blender_level.py levelvis)
  walk.json      walk mesh polygons, levels, links, sample positions (walkmesh.py)
  route.json     the scripted walk through the house (walkmesh.py)
Writes level_data.c / level_data.h for saturn/level, and a summary.

Settings (build-time, see level.json next to this script):
  density: texels per metre (24 for now); rows run at exactly this, a quad's width is rounded to a
           multiple of 8 texels (a VDP1 rule), so horizontal density is quantised.
  flat:    materials drawn without a texture (gouraud only).
"""
import json
import math
import os
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
SRC, OUT = sys.argv[1], sys.argv[2]
os.makedirs(OUT, exist_ok=True)
CFG = json.load(open(os.path.join(HERE, "level.json")))
DENSITY = float(CFG["density"])
FLAT = set(CFG["flat"])
MIN_MEAN = float(CFG.get("min_mean", 0.12))
TEX_CONTRAST = float(os.environ.get("TEX_CONTRAST", CFG.get("texture_contrast", 1.0)))   # 1 = as painted   # darkest a textured material's mean albedo may be
TEX_K = 22.0                     # texel5 = albedo * TEX_K, as the room (tools/lightproto/run.py)
Q = 1024                         # positions Q10
GRID = 0.8
COLS_PER_M = 8 * round(GRID * DENSITY / 8) / GRID   # a full 0.8 m quad is a whole number of 8-texel groups
# texture resolution per material (texels per metre), else DENSITY: the walls finer than the rest
DENS_BY_MAT = CFG.get("density_by_material", {})
# colours per material: 16 = 4-bit texels with a palette of the material's own (4 x smaller than
# 15-bit, so the resolution goes further; the gouraud light is added per pixel as before); 0 = 15-bit
PALETTE = int(CFG.get("palette_colours", 16))


def dens_of(mat):
    return float(DENS_BY_MAT.get(mat, DENSITY))


def cpm_of(d):
    """columns per metre: a full 0.8 m quad is a whole number of 16-texel groups (4-bit rows then
    start on 8-byte boundaries, as the VDP1 needs)"""
    return 16 * max(1, round(GRID * d / 16)) / GRID
LUT_SIZE = 4096
CANDLE_RADIUS = 0.06


def to_game(p):
    """map (x east, y north, z up) -> game (x, y up, z = -north): right-handed, y up"""
    return np.array([p[0], p[2], -p[1]])


# ------------------------------------------------------------------ inputs
fj = json.load(open(os.path.join(SRC, "faces.json")))
faces, mats = fj["faces"], fj["materials"]
lv = json.load(open(os.path.join(SRC, "levelvis.json")))
walk = json.load(open(os.path.join(SRC, "walk.json")))
route = json.load(open(os.path.join(SRC, "route.json")))


def face_verts(r):
    if "quad" in r:                  # a whole four-cornered face that isn't a parallelogram
        return [np.array(q) for q in r["quad"]]
    o, U, V = np.array(r["o"]), np.array(r["U"]), np.array(r["V"])
    lu, lv_ = np.linalg.norm(U), np.linalg.norm(V)
    return [o + U * (cu / lu) + V * (cv / lv_) for cv in r["cv"] for cu in r["cu"]]


# global vertex index of each face's first vertex in faces.json order (levelvis uses it)
src_vbase = np.cumsum([0] + [len(r["cu"]) * len(r["cv"]) for r in faces])

# Order faces by cell (then height, position): a candle sample mostly lights its own room, so the
# vertices it sees form a short window of the vertex list.
sys.path.insert(0, HERE)
from walkmesh import CELLS, cell_of   # noqa: E402


def face_key(k):
    vs = np.array(face_verts(faces[k]))
    c = vs.mean(0)
    cell = cell_of(c[0], c[1], c[2])
    return (cell if cell is not None else len(CELLS), round(c[2], 1), round(c[0], 1), round(c[1], 1), k)


# faces no eye sample ever sees (behind closed doors, above the second-floor landing, ...) are left out
seen = set(f for s_ in lv["eye"] for f in s_)
order = sorted((k for k in range(len(faces)) if k in seen), key=face_key)
print(f"faces never seen from anywhere you can stand: {len(faces) - len(order)} of {len(faces)} left out")
vremap = {}
vpos, vface, fvstart, fqstart, fnu, fnv, fnorm, fd = [], [], [0], [0], [], [], [], []
quads = []                       # (face, iu, iv, verts[4])
for nf, k in enumerate(order):
    r = faces[k]
    vs = face_verts(r)
    nu1, nv1 = len(r["cu"]), len(r["cv"])
    base = len(vpos)
    for li, v in enumerate(vs):
        vremap[int(src_vbase[k]) + li] = base + li
        vpos.append(to_game(v))
        vface.append(nf)
    for j in range(nv1 - 1):
        for i in range(nu1 - 1):
            a = base + j * nu1 + i
            quads.append((nf, i, j, [a, a + 1, a + nu1 + 1, a + nu1]))   # A B C D (A->B = U, A->D = V)
    fvstart.append(len(vpos))
    fqstart.append(len(quads))
    fnu.append(nu1 - 1)
    fnv.append(nv1 - 1)
    n = to_game(r["n"])
    n /= np.linalg.norm(n)
    fnorm.append(n)
    fd.append(float(n @ to_game(r["o"])))
vpos = np.array(vpos)
NF, NV, NQ = len(order), len(vpos), len(quads)
print(f"faces {NF}, vertices {NV}, quads {NQ}")

# ------------------------------------------------------------------ textures: shared tiling strips
img_cache = {}


def mat_image(name, period, dens=DENSITY):
    """the material's tileable image, prefiltered to ~4 px per texel at dens, linear albedo"""
    key = (name, period, dens)
    if key not in img_cache:
        m = mats[name]
        im = Image.open(os.path.join(ROOT, "docs", "map", "textures", m["tex"] + ".png")).convert("RGB")
        px = max(8, int(round(period * dens * 4)))
        im = im.resize((px, px), Image.LANCZOS)
        a = (np.asarray(im, np.float64) / 255.0) ** 2.2
        # 5-bit texels can't show detail in very dark materials (door paint averages ~1/31), so
        # lift them to a minimum mean brightness; per-material gains in level.json override this
        luma = float((a.reshape(-1, 3) @ np.array([0.3, 0.59, 0.11])).mean())
        gain = CFG.get("gain", {}).get(name, min(4.0, max(1.0, MIN_MEAN / max(luma, 1e-4))))
        if TEX_CONTRAST != 1.0:            # calmer textures: the light's gradients read through them
            mean = a.reshape(-1, 3).mean(0)
            a = mean + (a - mean) * TEX_CONTRAST
        img_cache[key] = (a * gain)[::-1]  # row 0 = v 0 (Blender's v runs up)
    return img_cache[key]


def snap_period(s):
    """the repeat, nudged so the 0.8 m grid holds a whole number of repeats (or the repeat a whole
    number of grid cells): full-size quads then all need the same columns"""
    cands = [GRID / k for k in range(1, 9)] + [GRID * k for k in range(2, 5)]
    return min(cands, key=lambda c: abs(math.log(c / s)))


def sample(img, period, u, v):
    """bilinear, tiling; u, v in metres along the image's axes"""
    h, w = img.shape[:2]
    x = (np.asarray(u) / period * w - 0.5) % w
    y = (np.asarray(v) / period * h - 0.5) % h
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
    fx, fy = (x - x0)[..., None], (y - y0)[..., None]
    x1, y1 = (x0 + 1) % w, (y0 + 1) % h
    return (img[y0, x0] * (1 - fx) * (1 - fy) + img[y0, x1] * fx * (1 - fy)
            + img[y1, x0] * (1 - fx) * fy + img[y1, x1] * fx * fy)


# a six-panel door's panel rows, bottom to top: medium bottom panels, a wide lock rail (the knob is
# on it), tall middle panels, a narrow frieze rail and short top panels (as a real Georgian door)
DOOR_ROWS = lambda h, rail: [(h * 0.13, h * 0.42), (h * 0.50, h * 0.80), (h * 0.845, h - rail)]


def door_shade(across, up, w, h, heavy):
    """Six-panel door (as build_map.door_leaf): brightness factor at (across, up) metres on a leaf
    w x h. The leaf is one flat face (build_map.door_flat), so the panels are painted in: recessed
    a little darker, with a shadow along the top and one side of each and a lit edge opposite."""
    rail = 0.13 if heavy else 0.11
    cols = [(rail, w / 2 - 0.04), (w / 2 + 0.04, w - rail)]
    rows = DOOR_ROWS(h, rail)
    f = np.ones_like(across)
    b = 0.025                                        # the bevel round each panel
    for (u0, u1) in cols:
        for (v0, v1) in rows:
            inside = (across > u0) & (across < u1) & (up > v0) & (up < v1)
            f = np.where(inside, 0.78, f)
            shade = inside & ((up > v1 - b) | (across < u0 + b))
            lit = inside & ~shade & ((up < v0 + b) | (across > u1 - b))
            f = np.where(shade, 0.5, f)
            f = np.where(lit, 1.15, f)
    return f


SPRITE_DENSITY = 40.0            # texels per metre on a sprite (a picture: finer than the walls)
sprite_cache = {}


def sprite_image(name, w, h):
    """a sprite material's picture, filtered down to w x h texels (the whole face): linear albedo
    (row 0 = the top) and its opaque mask"""
    if (name, w, h) not in sprite_cache:
        m = mats[name]
        src = Image.open(os.path.join(ROOT, "docs", "map", "textures", m["tex"] + ".png")).convert("RGBA")
        im = np.asarray(src.resize((w, h), Image.BOX)).astype(np.float64)
        al = im[..., 3:] / 255.0
        # un-premultiply: the box filter mixed the clear texels' colour into the edges
        pm = np.asarray(Image.fromarray((np.asarray(src).astype(np.float64)[..., :3]
                                         * (np.asarray(src)[..., 3:] / 255.0)).astype(np.uint8)).resize((w, h), Image.BOX))
        rgb = pm.astype(np.float64) / np.maximum(al, 1e-3)
        a = (np.clip(rgb, 0, 255) / 255.0) ** 2.2
        mask = im[..., 3] >= 128
        luma = float((a[mask] @ np.array([0.3, 0.59, 0.11])).mean()) if mask.any() else 1.0
        gain = CFG.get("gain", {}).get(name, min(4.0, max(1.0, MIN_MEAN / max(luma, 1e-4))))
        sprite_cache[(name, w, h)] = (a * gain, mask)
    return sprite_cache[(name, w, h)]


# turned faces in these materials share one texture per size (an even paint: nothing to line up)
SHARE_ANY = {"Door paint (dark brown)"}


def to_t5(alb):
    return np.clip(np.round(alb * TEX_K * 2), 0, 31).astype(np.uint16)    # doubled (x2/VDP2)


strips = {}                      # key -> dict(data (rows, W) uint16, rows)
# door knobs (tools/map/build_map.py: each door's knob, map metres), painted into the doors' textures
_kp = os.path.join(ROOT, "docs", "map", "knobs.json")
KNOBS = {}
for _k in (json.load(open(_kp)) if os.path.exists(_kp) else []):
    KNOBS.setdefault(_k["door"], []).append(_k["at"])
quad_tex = [None] * NQ           # (strip key, start row, rows) | None
quad_col = np.zeros((NQ, 3), np.uint8)
# 1: trim, sorts with its wall; 2: an open door leaf (turned), sorts by its nearest corner
quad_bias = np.array([1 if faces[order[q[0]]].get("trim") else
                      2 if faces[order[q[0]]]["kind"] == "door" and faces[order[q[0]]]["axis"] < 0 else 0
                      for q in quads], np.uint8)
# Trim sorts with the wall quad behind it: for each trim quad, the parent face's quad under its middle.
new_of = {k: nf for nf, k in enumerate(order)}
quad_parent = np.full(NQ, 0xFFFF, np.uint16)
for qi, (nf, i, j, vq) in enumerate(quads):
    r = faces[order[nf]]
    if "parent" not in r or r["parent"] not in new_of:
        continue
    pr = faces[r["parent"]]
    c = np.mean([vpos[v] for v in vq], axis=0)              # game coords
    c = np.array([c[0], -c[2], c[1]])                        # back to map coords
    o, U, V = np.array(pr["o"]), np.array(pr["U"]), np.array(pr["V"])
    lu, lv_ = np.linalg.norm(U), np.linalg.norm(V)
    u, v = (c - o) @ (U / lu), (c - o) @ (V / lv_)
    iu = int(np.clip(np.searchsorted(pr["cu"], u) - 1, 0, len(pr["cu"]) - 2))
    jv = int(np.clip(np.searchsorted(pr["cv"], v) - 1, 0, len(pr["cv"]) - 2))
    pf = new_of[r["parent"]]
    quad_parent[qi] = fqstart[pf] + jv * fnu[pf] + iu
# Wall mounts (sprites: pictures, the gown) sort after every wall quad they touch, edges included:
# the VDP1 draws a shared edge with both quads, so a neighbouring wall quad drawn later painted over
# a mount's edge row. level_quad_mount: offset into level_mount_parents ([n, quad...]), or 0xFFFF.
quad_mount = np.full(NQ, 0xFFFF, np.uint16)
mount_parents = []
mount_entry = {}
for qi, (nf, i, j, vq) in enumerate(quads):
    r = faces[order[nf]]
    if "sprite" not in r["obj"] or "parent" not in r or r["parent"] not in new_of:
        continue
    if nf not in mount_entry:
        pr = faces[r["parent"]]
        o, U, V = np.array(pr["o"]), np.array(pr["U"]), np.array(pr["V"])
        lu, lv_ = np.linalg.norm(U), np.linalg.norm(V)
        P = np.array(r["_pts"]) if "_pts" in r else None
        mo, mU, mV = np.array(r["o"]), np.array(r["U"]), np.array(r["V"])
        corners = [mo, mo + mU, mo + mV, mo + mU + mV]
        us = [(c - o) @ (U / lu) for c in corners]
        vs_ = [(c - o) @ (V / lv_) for c in corners]
        u0, u1, v0, v1 = min(us) - 1e-3, max(us) + 1e-3, min(vs_) - 1e-3, max(vs_) + 1e-3
        pf = new_of[r["parent"]]
        lst = [fqstart[pf] + jj * fnu[pf] + ii
               for jj in range(len(pr["cv"]) - 1) for ii in range(len(pr["cu"]) - 1)
               if pr["cu"][ii] <= u1 and pr["cu"][ii + 1] >= u0 and pr["cv"][jj] <= v1 and pr["cv"][jj + 1] >= v0]
        mount_entry[nf] = len(mount_parents)
        # (bit 15 of the count: on a window's glass, a sash; it sorts a bucket nearer still, in front
        # of the candle's reflection in the pane, which goes a bucket in front of the glass)
        mount_parents += [len(lst) | (0x8000 if pr["obj"].endswith(" glass") else 0)] + lst
    quad_mount[qi] = mount_entry[nf]
print(f"mounts: {len(mount_entry)} faces, {len(mount_parents)} parent words")
print(f"trim: {int((quad_parent != 0xFFFF).sum())} of {int((quad_bias == 1).sum())} trim quads sort with their wall; "
      f"{int((quad_bias == 2).sum())} open-door quads sort by their nearest corner")
unique = []                      # per-quad textures for non-axis faces


def strip_rows_needed(period, dens=DENSITY):
    return int(math.ceil((period + GRID) * dens)) + 1


for qi, (nf, i, j, vq) in enumerate(quads):
    r = faces[order[nf]]
    m = mats.get(r["mat"], dict(tex=None, rgb=[0.5, 0.5, 0.5], scale=1.0))
    if m["tex"] is None or r["mat"] in FLAT:
        quad_col[qi] = np.clip(np.round(np.array(m["rgb"]) * TEX_K), 0, 31)
        continue
    if m.get("sprite"):
        # a picture across the whole face (no tiling), its clear texels transparent (0x0000)
        lu, lv_ = np.linalg.norm(r["U"]), np.linalg.norm(r["V"])
        u0, u1 = r["cu"][i] / lu, r["cu"][i + 1] / lu
        v0, v1 = r["cv"][j] / lv_, r["cv"][j + 1] / lv_
        sd = float(DENS_BY_MAT.get(r["mat"], SPRITE_DENSITY))
        img, mask = sprite_image(r["mat"], max(8, round(lu * sd)), max(2, round(lv_ * sd)))
        W = int(min(496, max(16, 16 * round((u1 - u0) * lu * sd / 16))))
        H = int(min(255, max(2, round((v1 - v0) * lv_ * sd))))
        ih, iw = mask.shape
        xs = np.clip(((u0 + (np.arange(W) + 0.5) / W * (u1 - u0)) * iw).astype(int), 0, iw - 1)
        # V runs up the face; the picture's row 0 is its top
        ys = np.clip(((1.0 - (v0 + (np.arange(H) + 0.5) / H * (v1 - v0))) * ih).astype(int), 0, ih - 1)
        data = to_t5(img[ys][:, xs])
        mk = mask[ys][:, xs]
        key = ("unique", qi)
        strips[key] = dict(data=data, rows=H, period=1.0, mask=mk)
        quad_tex[qi] = (key, 0, H)
        quad_col[qi] = np.clip(np.round(data[mk].mean(0) / 2 if mk.any() else 0), 0, 31)
        continue
    if r["kind"] == "door" and min(np.linalg.norm(r["U"]), np.linalg.norm(r["V"])) < 0.1:
        # a door slab's edges: the raised boards' flat colour (no texture memory for slivers)
        mb = mats.get("Door paint (raised boards)", m)
        quad_col[qi] = np.clip(np.round(np.array(mb["rgb"]) * TEX_K), 0, 31)
        continue
    period = snap_period(m["scale"])
    dm = dens_of(r["mat"])
    dens = dm * (1.25 if r["kind"] == "door" else 1.0)          # doors a little finer, so the panels read
    img = mat_image(r["mat"], period, dens)
    o, U, V = np.array(r["o"]), np.array(r["U"]), np.array(r["V"])
    Uh, Vh = U / np.linalg.norm(U), V / np.linalg.norm(V)
    u0, u1 = r["cu"][i], r["cu"][i + 1]
    v0, v1 = r["cv"][j], r["cv"][j + 1]
    qu, qv = u1 - u0, v1 - v0
    cpm = cpm_of(dens)
    W = int(min(496, max(16, 16 * round(qu * cpm / 16))))
    H = int(min(255, max(2, round(qv * dens))))
    nmap = np.array(r["n"])
    ax = int(np.argmax(np.abs(nmap)))
    a_, b_ = [(1, 2), (0, 2), (0, 1)][ax]          # Blender's world UV axes for this face
    q0 = o + Uh * u0 + Vh * v0
    if r["axis"] >= 0 and r["kind"] != "door":
        # axis-aligned: U and V are world axes, so the strip's columns depend only on where along
        # U the quad starts (mod the repeat) and its width; rows tile along V.
        ua = int(np.argmax(np.abs(Uh)))
        us = float(np.sign(Uh[ua]))
        va = int(np.argmax(np.abs(Vh)))
        # columns are a fixed size (1 / cpm), starting at a whole column of the repeat
        du = 1.0 / cpm
        ustart = q0[ua] if us > 0 else q0[ua]
        pcols = max(1, int(round(period / du)))
        lone = len(r["cu"]) == 2 and len(r["cv"]) == 2    # a one-quad face: nothing to line up with
        phase = 0 if lone else int(round((us * ustart) / du)) % pcols
        key = (r["mat"], ax, ua, us, va, W, phase)
        def gen(R, ua=ua, us=us, va=va, W=W, phase=phase, du=du, q0=q0, img=img, period=period, a_=a_, b_=b_,
                dens=dens):
            cols = (np.arange(W) + 0.5) * du
            P = np.zeros((R, W, 3))
            for ri in range(R):
                pts = np.tile(q0, (W, 1))
                pts[:, ua] = us * phase * du + us * cols
                pts[:, va] = (ri + 0.5) / dens
                P[ri] = sample(img, period, pts[:, a_], pts[:, b_])
            return to_t5(P)
        prow = period * dens
        start = 0 if lone else int(round((q0[va] % period) * dens)) % max(1, int(round(prow)))
        if key not in strips:
            R = max(strip_rows_needed(period, dens), start + H)
            strips[key] = dict(data=gen(R), rows=R, period=period, gen=gen)
        st = strips[key]
        if start + H > st["rows"]:                  # a taller quad than the strip so far: make it longer
            st["rows"] = start + H
            st["data"] = st["gen"](st["rows"])
        st["used"] = max(st.get("used", 0), start + H)
        quad_tex[qi] = (key, start, H)
        win = st["data"][start:start + H]
    if r["kind"] == "door":
        # door leaves: one quad each side, painted panels drawn in
        ii, jj = np.meshgrid((np.arange(W) + 0.5) / W, (np.arange(H) + 0.5) / H)
        pts = q0 + Uh * (ii[..., None] * qu) + Vh * (jj[..., None] * qv)
        alb = sample(img, period, pts[..., a_], pts[..., b_])
        if abs(Uh[2]) > 0.7:                        # U runs up the door (turned leaves)
            up, across, hgt, wid = ii * qu, jj * qv, qu, qv
            if Uh[2] < 0:
                up = hgt - up
        else:
            up, across, hgt, wid = jj * qv, ii * qu, qv, qu
            if Vh[2] < 0:
                up = hgt - up
        heavy = "heavy" in r["obj"] or r["obj"] == "Front door"
        alb = alb * door_shade(across, up, wid, hgt, heavy)[..., None]
        # its brass knob and a keyhole under it, painted in where the map put it (knobs.json)
        kmask = np.zeros(alb.shape[:2], bool)
        nrm = np.array(r["n"], float)
        for kb in KNOBS.get(r["obj"], []):
            d = pts - np.array(kb)
            dn = d @ nrm
            dpl = np.sqrt(np.maximum((d * d).sum(-1) - dn * dn, 0))
            near = np.abs(dn) < 0.4
            on = near & (dpl < 0.035)
            hl = np.clip(1 - np.hypot(np.sqrt(np.maximum(dpl ** 2 - d[..., 2] ** 2, 0)), d[..., 2] - 0.012) / 0.03, 0, 1)
            brass = np.array([0.30, 0.19, 0.045]) * (0.55 + 0.45 * (1 - dpl / 0.035))[..., None]                 + np.array([0.35, 0.30, 0.12]) * hl[..., None]
            alb = np.where(on[..., None], brass, alb)
            hor = np.sqrt(np.maximum(dpl ** 2 - d[..., 2] ** 2, 0))
            kh = near & (hor < 0.007) & (d[..., 2] < -0.05) & (d[..., 2] > -0.09)
            alb = np.where(kh[..., None], 0.004, alb)
            kmask |= on | kh
        data = to_t5(alb)
        key = ("unique", qi)
        strips[key] = dict(data=data, rows=H, period=period, knob=kmask)
        quad_tex[qi] = (key, 0, H)
        win = data
    elif r["axis"] < 0 and r["mat"] in SHARE_ANY:
        # turned boards on the open doors: one texture per size, shared
        key = ("any", r["mat"], W, H)
        if key not in strips:
            ii, jj = np.meshgrid((np.arange(W) + 0.5) / W * qu, (np.arange(H) + 0.5) / H * qv)
            strips[key] = dict(data=to_t5(sample(img, period, ii, jj)), rows=H, period=period)
        quad_tex[qi] = (key, 0, H)
        win = strips[key]["data"]
    elif r["axis"] < 0:
        # sloped or turned faces (soffits, strings, open doors): a texture of its own
        ii, jj = np.meshgrid((np.arange(W) + 0.5) / W, (np.arange(H) + 0.5) / H)
        pts = q0 + Uh * (ii[..., None] * qu) + Vh * (jj[..., None] * qv)
        data = to_t5(sample(img, period, pts[..., a_], pts[..., b_]))
        key = ("unique", qi)
        strips[key] = dict(data=data, rows=H, period=period)
        quad_tex[qi] = (key, 0, H)
        win = data
    quad_col[qi] = np.clip(np.round(win.reshape(-1, 3).mean(0) / 2), 0, 31)

# trim each strip to the rows its quads use
for key, st in strips.items():
    if "used" in st:
        st["data"] = st["data"][:st["used"]]

# Billboards (level.json): pictures standing upright at points, turned to face you, lit as the arm is
# (main.c _props_update): a strip each, with a palette of its own (index 0 clear)
BILLS = CFG.get("billboards", [])
for b in BILLS:
    src = Image.open(os.path.join(ROOT, "docs", "map", "textures", b["image"] + ".png")).convert("RGBA")
    dens = float(b.get("density", 96))
    W = int(max(16, 16 * round(b["size"][0] * dens / 16)))
    H = int(max(2, round(b["size"][1] * dens)))
    im = np.asarray(src.resize((W, H), Image.BOX)).astype(np.float64)
    al = im[..., 3:] / 255.0
    pm = np.asarray(Image.fromarray((np.asarray(src).astype(np.float64)[..., :3]
                                     * (np.asarray(src)[..., 3:] / 255.0)).astype(np.uint8)).resize((W, H), Image.BOX))
    alb = (np.clip(pm.astype(np.float64) / np.maximum(al, 1e-3), 0, 255) / 255.0) ** 2.2
    mask = im[..., 3] >= 128
    luma = float((alb[mask] @ np.array([0.3, 0.59, 0.11])).mean()) if mask.any() else 1.0
    alb = alb * min(4.0, max(1.0, MIN_MEAN / max(luma, 1e-4)))
    strips[("bill", b["name"])] = dict(data=to_t5(alb), rows=H, period=1.0, mask=mask)


def strip_mat(k):
    if k[0] == "bill":
        return "Billboard: " + k[1]
    if k[0] == "unique":
        return faces[order[quads[k[1]][0]]]["mat"]
    if k[0] == "any":
        return k[1]
    return k[0]


# 16 colours per material: k-means over all its texels (5-bit, as stored), every texel snapped to
# its nearest; the quads' mean colours (the gouraud's reference) come from the snapped texels
palettes = []                    # [16 x 3] per palette
if PALETTE:
    by_mat = {}
    for k, st in strips.items():
        assert st["data"].shape[1] % 16 == 0, (k, st["data"].shape)
        by_mat.setdefault(strip_mat(k), []).append(k)
    rng = np.random.default_rng(5)
    for mname, ks in sorted(by_mat.items()):
        # a sprite: 15 colours from its opaque texels, index 0 clear (the VDP1 skips it)
        clear = "mask" in strips[ks[0]]
        ncol = PALETTE - (1 if clear else 0)
        if clear:
            allp = np.concatenate([strips[k]["data"][strips[k]["mask"]] for k in ks]).astype(np.float64)
        else:
            allp = np.concatenate([strips[k]["data"].reshape(-1, 3) for k in ks]).astype(np.float64)
        fit = allp[rng.choice(len(allp), min(len(allp), 30000), replace=False)]
        uniq = np.unique(fit, axis=0)
        c = uniq[rng.choice(len(uniq), min(ncol, len(uniq)), replace=False)].copy()
        for _ in range(15):
            lab = np.argmin(((fit[:, None, :] - c[None]) ** 2).sum(-1), 1)
            for i in range(len(c)):
                if (lab == i).any():
                    c[i] = fit[lab == i].mean(0)
        c = np.clip(np.round(c), 0, 31)
        # brass knobs on the doors: three of the palette's colours kept for them (they're a handful of
        # texels: left to the k-means they'd be lost in the browns)
        kn = [strips[k]["data"][strips[k]["knob"]] for k in ks if "knob" in strips[k] and strips[k]["knob"].any()]
        if kn and len(c) >= 8:
            kp = np.concatenate(kn).astype(np.float64)
            br = kp @ np.array([0.3, 0.59, 0.11])
            lab = np.argmin(((fit[:, None, :] - c[None]) ** 2).sum(-1), 1)
            least = np.argsort(np.bincount(lab, minlength=len(c)))[:3]
            for slot, q in zip(least, (0.2, 0.6, 0.95)):
                c[slot] = np.round(kp[np.argmin(np.abs(br - np.quantile(br, q)))])
        if len(c) < ncol:
            c = np.vstack([c, np.repeat(c[:1], ncol - len(c), 0)])
        pi = len(palettes)
        palettes.append(np.vstack([np.zeros((1, 3)), c]).astype(np.uint16) if clear else c.astype(np.uint16))
        for k in ks:
            d = strips[k]["data"]
            idx = np.argmin(((d.reshape(-1, 3)[:, None, :].astype(np.float64) - c[None]) ** 2).sum(-1), 1)
            idx = idx.reshape(d.shape[:2])
            if clear:
                idx = np.where(strips[k]["mask"], idx + 1, 0)
            strips[k]["idx"] = idx.astype(np.uint8)
            strips[k]["data"] = np.where(idx[..., None] > 0, np.vstack([np.zeros((1, 3)), c])[idx], 0).astype(d.dtype) if clear                 else c[idx].reshape(d.shape).astype(d.dtype)
            strips[k]["pal"] = pi | (0x80 if clear else 0)
    for qi, t in enumerate(quad_tex):
        if t is not None and "pal" in strips[t[0]]:
            key, start, H = t
            win = strips[key]["data"][start:start + H]
            if "mask" in strips[key]:
                mk = strips[key]["mask"][start:start + H]
                quad_col[qi] = np.clip(np.round(win[mk].mean(0) / 2 if mk.any() else 0), 0, 31)
            else:
                quad_col[qi] = np.clip(np.round(win.reshape(-1, 3).mean(0) / 2), 0, 31)
    assert len(palettes) <= 127               # bit 7 of level_quad_pal: index 0 clear (sprites)
    print(f"palettes: {len(palettes)} of {PALETTE} colours")


def strip_bytes(st):
    return st["data"].shape[0] * st["data"].shape[1] * (1 if "pal" in st else 4) // 2

if os.environ.get("COLREPORT"):
    tot = sum(st["data"].shape[0] * st["data"].shape[1] * 2 for st in strips.values())
    w16 = sum(st["data"].shape[0] * st["data"].shape[1] * 2 for st in strips.values() if st["data"].shape[1] >= 16)
    doors = sum(st["data"].shape[0] * st["data"].shape[1] * 2 for k, st in strips.items()
                if k[0] == "unique" and faces[order[quads[k[1]][0]]]["kind"] == "door")
    wide = sum(st["data"].shape[0] * st["data"].shape[1] * 2 for st in strips.values() if st["data"].shape[1] > 32)
    print(f"COL: total {tot//1024} KiB, W>=16 {w16//1024} KiB, doors {doors//1024} KiB, W>32 {wide//1024} KiB")
if os.environ.get("MATREPORT"):
    # per material: texture bytes, drawn area, quads (docs/notes/colour-and-resolution.md)
    rep_ = {}
    def _mat_of(k):
        if k[0] == "unique":
            return faces[order[quads[k[1]][0]]]["mat"]
        if k[0] == "any":
            return k[1]
        return k[0]
    for k, st in strips.items():
        d = rep_.setdefault(_mat_of(k), [0, 0.0, 0])
        d[0] += strip_bytes(st)
    for qi, (nf, i, j, vq) in enumerate(quads):
        r = faces[order[nf]]
        d = rep_.setdefault(r["mat"], [0, 0.0, 0])
        d[1] += (r["cu"][i + 1] - r["cu"][i]) * (r["cv"][j + 1] - r["cv"][j])
        d[2] += 1
    json.dump({m: dict(bytes=v[0], area=round(v[1], 2), quads=v[2], tex=mats.get(m, {}).get("tex"),
                       rgb=mats.get(m, {}).get("rgb"), flat=m in FLAT) for m, v in rep_.items()},
              open(os.path.join(SRC, "matreport.json"), "w"), indent=1)
    print("MATREPORT written")
# pack strips (offsets in 16-bit words): RGB1555 words, MSB set (no transparency); or 4-bit palette
# Swappable textures: strips no face seen from the sitting-room uses (nor from a walk polygon next to
# it: the PVS is made conservative the same way below). While Marley's in the sitting-room the game
# puts his sprites over them (they come back from work RAM when he's gone), so they're laid out last,
# in one run: [strips seen there][their column copies][swappable strips][their column copies].
from walkmesh import CELL_ROOM as _CELL_ROOM   # noqa: E402
_wm = walk["walk"]
_sit = set()
for k in range(len(_wm["polys"])):
    xy = np.array(_wm["polys"][k]).mean(0)
    a_, b_, c_ = _wm["plane"][k]
    cl = cell_of(xy[0], xy[1], a_ * xy[0] + b_ * xy[1] + c_ + 1.0)
    if cl is not None and cl >= 0 and _CELL_ROOM[cl] == 6:
        _sit.add(k)
_sit |= {nb for k in list(_sit) for lst in _wm["links"][k].values() for (nb, _t0, _t1) in lst}
_n2f = {k: nf for nf, k in enumerate(order)}
_seen_sit = set()
for s_, meta in zip(lv["eye"], walk["eye_meta"]):
    if meta["poly"] in _sit:
        _seen_sit |= {_n2f[f] for f in s_ if f in _n2f}
_key_seen = {}
for qi, t in enumerate(quad_tex):
    if t is not None:
        _key_seen[t[0]] = _key_seen.get(t[0], False) or (quads[qi][0] in _seen_sit)
swap_keys = [k for k in strips if not _key_seen.get(k, True)]
_sk = set(swap_keys)
strips = {**{k: v for k, v in strips.items() if k not in _sk}, **{k: strips[k] for k in swap_keys}}
print(f"swappable (not seen from the sitting-room): {len(swap_keys)} strips")

# indices, four to a word, the leftmost texel in the top bits
tex_words, strip_off = [], {}
off = 0
for key, st in strips.items():
    d = st["data"]
    if "pal" in st:
        ix = st["idx"].astype(np.uint16)
        w = ((ix[:, 0::4] << 12) | (ix[:, 1::4] << 8) | (ix[:, 2::4] << 4) | ix[:, 3::4]).astype(np.uint16)
    else:
        w = (0x8000 | (d[..., 2] << 10) | (d[..., 1] << 5) | d[..., 0]).astype(np.uint16)
        if "mask" in st:                      # a sprite's clear texels: 0x0000, which the VDP1 skips
            w = np.where(st["mask"], w, 0).astype(np.uint16)
    strip_off[key] = off                      # (in level_tex, 16-bit words)
    tex_words.append(w.ravel())
    off += w.size
tex_split = min(strip_off[k] for k in _sk) if _sk else off   # (words: the swappable strips start here)
vram_off = {k: o for k, o in strip_off.items() if k not in _sk}   # in VDP1 VRAM (words): set below
# Column copies: the same strip as columns 8 bytes wide (8 texels at 15-bit, 16 at 4-bit), one after
# another, so the game can split a quad that's close to the camera into pieces (columns x bands of
# rows) and still map the texture exactly (a VDP1 sprite can start at any row, but not at a column).
# The game builds the column copies itself, in VDP1 VRAM after the strips (no copy in work RAM):
# level_colstrip lists (strip offset, row words, rows, copy offset, column words) in 16-bit words.
col_off = {}
colstrip = []
tex = np.concatenate(tex_words) if tex_words else np.zeros(0, np.uint16)
off = tex_split
swap_vram = None
for key, st in list(strips.items()) + [(None, None)]:
    if key is None or (key in _sk and swap_vram is None):
        if swap_vram is None:                 # the swappable strips, after the others' copies
            swap_vram = -(-off // 16) * 16    # (32-byte aligned: the strips and sprites put there)
            for k in swap_keys:
                vram_off[k] = swap_vram + strip_off[k] - tex_split
            off = swap_vram + (tex.size - tex_split)
        if key is None:
            break
    d = st["data"]
    lut = "pal" in st
    cols = d.shape[1] // (16 if lut else 8)
    # copies only of strips at least this wide (the big quads: near walls are what cost the VDP1)
    min_w = int(os.environ.get("COPY_MIN_W", CFG.get("column_copies_min_width", 0)))
    if CFG.get("column_copies", True) and "mask" not in st and d.shape[1] >= min_w and 2 <= cols <= (8 if lut else 6):
        rw = d.shape[1] // 4 if lut else d.shape[1]
        cw_ = 4                               # 8 bytes
        if not lut:
            cw_ = 8                           # 16 bytes: 8 texels
        col_off[key] = off
        colstrip += [strip_off[key], rw, d.shape[0], off, cw_]       # (from level_tex, to VRAM)
        off += d.shape[0] * rw
tex_total = off
quad_tex_word = np.full(NQ, 0xFFFFFFFF, np.uint64)
quad_col_word = np.zeros(NQ, np.uint64)       # column copies: srca << 16 | strip rows << 8 | start row
quad_pal = np.full(NQ, 0xFF, np.uint8)        # palette, 0xFF = 15-bit texels
for qi, t in enumerate(quad_tex):
    if t is None:
        continue
    key, start, H = t
    W = strips[key]["data"].shape[1]
    lut = "pal" in strips[key]
    if lut:
        quad_pal[qi] = strips[key]["pal"]
    byte_off = vram_off[key] * 2 + start * (W // 2 if lut else W * 2)
    assert byte_off % 8 == 0 or True
    srca = byte_off >> 3                      # VDP1 character address unit is 8 bytes
    if byte_off % 8:
        # start rows must land on 8-byte boundaries: W is a multiple of 8 texels (16 bytes) and
        # strips start aligned, so this never happens
        raise SystemExit("unaligned texture start")
    quad_tex_word[qi] = (srca << 16) | ((W >> 3) << 8) | H
    if key in col_off:
        R_ = strips[key]["data"].shape[0]
        assert R_ < 256 and start < 256
        quad_col_word[qi] = ((col_off[key] * 2 // 8) << 16) | (R_ << 8) | start
# billboards: game position of the foot (Q10), half width, height, texture word, palette, mean colour
# (5-bit x3, as the quads' gouraud reference), rooms it's in (as level_face_rooms), and for one flat
# to a wall its right (game x, z, Q14; 0, 0: it turns to face you), flags (1: it swings)
from walkmesh import rooms_of_box as _rob   # noqa: E402
bill_rows = []
for b in BILLS:
    key = ("bill", b["name"])
    st = strips[key]
    W, H = st["data"].shape[1], st["data"].shape[0]
    srca = (vram_off[key] * 2) >> 3
    mk = st["mask"]
    m = np.clip(np.round(st["data"][mk].mean(0) / 2 if mk.any() else 0), 0, 31).astype(int)
    for at in b["at"]:
        g = to_game(at)
        hw = b["size"][0] / 2
        rm = _rob(np.array(at) - [hw, hw, 0], np.array(at) + [hw, hw, b["size"][1]]) or (1 << 8) - 1
        rx = rz = 0
        if "wall" in b:                       # looking at the wall (along -n), its right is (-ny, nx)
            nx, ny = b["wall"]
            rx, rz = round(-ny * 16384), round(-nx * 16384)    # (map y -> game -z)
        bill_rows += [round(g[0] * Q), round(g[1] * Q), round(g[2] * Q), round(hw * Q), round(b["size"][1] * Q),
                      (srca << 16) | ((W >> 3) << 8) | H, int(st["pal"]), int(m[0] | (m[1] << 5) | (m[2] << 10)), int(rm),
                      rx, rz, 1 if b.get("swing") else 0]
print(f"billboards: {len(BILLS)} pictures, {len(bill_rows) // 12} placed")
n_strips = sum(1 for k in strips if k[0] != "unique")
if os.environ.get("TEXREPORT"):
    by = {}
    for key, st in strips.items():
        m = faces[order[quads[key[1]][0]]]["mat"] if key[0] == "unique" else key[0]
        kind = "unique" if key[0] == "unique" else "strip"
        b = by.setdefault((m, kind), [0, 0])
        b[0] += 1
        b[1] += st["data"].shape[0] * st["data"].shape[1] * 2
    for (m, kind), (n, b) in sorted(by.items(), key=lambda t: -t[1][1]):
        print(f"  {b // 1024:4d} KiB  {n:3d} {kind:6s}  {m}")
print(f"swap region: {(tex_total - swap_vram) * 2 // 1024} KiB of VDP1 VRAM from {swap_vram * 2}")
print(f"textures: {n_strips} strips + {len(strips) - n_strips} unique, {tex.size * 2 // 1024} KiB "
      f"at {DENSITY:g} texels/m; {tex_total * 2 // 1024} KiB in VDP1 VRAM with column copies of {len(col_off)} strips")

# ------------------------------------------------------------------ walk mesh, PVS
wm = walk["walk"]
NWP = len(wm["polys"])
level_names = sorted(set(m["level"] for m in walk["cand_meta"]))
wp_level = [level_names.index(lv_) if lv_ in level_names else 0 for lv_ in wm["level"]]
FW = (NF + 31) // 32
src_to_new_face = {k: nf for nf, k in enumerate(order)}
pvs = np.zeros((NWP, NF), bool)
for s_, meta in zip(lv["eye"], walk["eye_meta"]):
    for f in s_:
        pvs[meta["poly"], src_to_new_face[f]] = True
sampled = pvs.any(axis=1)
pvs2 = pvs.copy()
for k in range(NWP):                          # conservative: add the neighbours' sets
    for e, lst in wm["links"][k].items():
        for (nb, _t0, _t1) in lst:
            pvs2[k] |= pvs[nb]
pvs = pvs2
# a mount (a picture on a wall) is seen wherever its wall is: small ones slip between the eye samples
_nmount = 0
for nf, k in enumerate(order):
    pk = faces[k].get("parent")
    if pk is not None and pk in src_to_new_face:
        pvs[:, nf] |= pvs[:, src_to_new_face[pk]]
        _nmount += 1
print(f"PVS: walk polygons {NWP}, faces visible per polygon median {int(np.median(pvs.sum(1)))}, "
      f"max {pvs.sum(1).max()} of {NF}; {int((~sampled).sum())} polygons had no eye sample")
pvs_words = np.zeros((NWP, FW), np.uint32)
for k in range(NWP):
    for f in np.nonzero(pvs[k])[0]:
        pvs_words[k, f >> 5] |= np.uint32(1 << (f & 31))

# portals: for each polygon edge, the neighbours it opens onto and over which part (s0..s1 of the edge, Q12)
wp_pstart, wp_portal = [0], []
for k in range(NWP):
    for e in range(len(wm["polys"][k])):
        for (nb, s0, s1) in wm["links"][k].get(str(e), []):
            wp_portal += [nb, int(round(s0 * 4096)), int(round(s1 * 4096))]
        wp_pstart.append(len(wp_portal) // 3)
wp_vstart, wp_xz, wp_plane = [0], [], []
for k in range(NWP):
    for (x, y) in wm["polys"][k]:
        wp_xz += [x, -y]
    wp_vstart.append(len(wp_xz) // 2)
    a, b, c = wm["plane"][k]
    wp_plane += [a, -b, c]                    # floor y = a x + b' z + c in game coordinates

# ------------------------------------------------------------------ candle visibility per level
# Per walk level: a 0.5 m grid of candle samples (two heights). Each sample row (one height) is a
# bit per vertex, stored sparsely: the vertex list in 32-vertex chunks, a presence bitmap of the
# chunks (NCHW words), then one 32-bit mask per present chunk.
cand = lv["cand"]
cand_new = [sorted(vremap[v] for v in s_ if v in vremap) for s_ in cand]
levels = []
NCH = (NV + 31) // 32
NCHW = (NCH + 31) // 32
blob = []                                    # uint32 words
row_off = []
for L, name in enumerate(level_names):
    idx = [k for k, m in enumerate(walk["cand_meta"]) if m["level"] == name]
    pos = {}
    for k in idx:
        x, y, z = walk["cand_samples"][k]
        h = walk["cand_meta"][k]["h"]
        pos.setdefault((round(x / 0.5), round(y / 0.5)), {})[h] = k
    gx = [p[0] for p in pos]
    gy = [p[1] for p in pos]
    x0, x1, y0, y1 = min(gx), max(gx), min(gy), max(gy)
    nx, ny = x1 - x0 + 1, y1 - y0 + 1
    keys = sorted(pos)
    table = np.zeros((ny, nx), np.uint16)
    karr = np.array(keys)
    for iy in range(ny):
        for ix in range(nx):
            d = (karr[:, 0] - (x0 + ix)) ** 2 + (karr[:, 1] - (y0 + iy)) ** 2
            table[iy, ix] = int(np.argmin(d))
    sbase = len(row_off) // 2
    widths = []
    for kk in keys:
        for h in ("low", "high"):
            k = pos[kk].get(h, pos[kk].get("low"))
            masks = {}
            for v in cand_new[k]:
                masks[v >> 5] = masks.get(v >> 5, 0) | (1 << (v & 31))
            pres = [0] * NCHW
            for c in masks:
                pres[c >> 5] |= 1 << (c & 31)
            row_off.append(len(blob))
            blob += pres + [masks[c] for c in sorted(masks)]
            widths.append(len(masks))
    levels.append(dict(name=name, x0=x0 * 0.5, gz0=-(y0 * 0.5), nx=nx, ny=ny, sbase=sbase, table=table))
    print(f"candle level {name:16s}: grid {nx}x{ny}, {len(keys)} samples, chunks lit median "
          f"{int(np.median(widths))} max {max(widths)} of {NCH}")
print(f"candle visibility: {len(blob) * 4 // 1024} KiB (+ {len(row_off) * 4 // 1024} KiB of row offsets)")

# ------------------------------------------------------------------ route (camera path)
tr = route["trace"]
pts = np.array([[t["x"], t["y"]] for t in tr])
yaw = np.zeros(len(tr))
cur = None
LOOK = 15                                    # frames ahead: head towards where you'll be in 0.5 s
for i in range(len(tr)):
    j = min(len(tr) - 1, i + LOOK)
    d = pts[j] - pts[i]
    if np.hypot(*d) > 0.05:
        a = math.atan2(d[0], d[1])           # 0 = map north (+y) = game -z
        cur = a if cur is None else cur + ((a - cur + math.pi) % (2 * math.pi) - math.pi) * 0.25
    yaw[i] = cur if cur is not None else 0.0
route_rows = []
for t, a in zip(tr, yaw):
    route_rows += [round(t["x"] * Q), round(-t["y"] * Q), round(t["eye"] * Q),
                   int(round(a / (2 * math.pi) * 1024)) & 1023, int(round(t["pitch"] / 360 * 1024)),
                   int(round(t["raise_"] * 256)), t["poly"]]

# ------------------------------------------------------------------ write C
d2 = (np.arange(LUT_SIZE) + 0.5) / 64.0
falloff = np.clip(np.round(65536.0 / (np.sqrt(d2) * (d2 + CANDLE_RADIUS ** 2))), 0, 2 ** 31 - 1).astype(np.int64)
sin_table = np.round(np.sin(np.arange(1024) * 2 * math.pi / 1024) * 16384).astype(np.int32)
# The sitting-room fire's light at each vertex, baked (it never moves): what main.c's candle formula
# gives at intensity 256 (cos / d^2 by the falloff table), out through the fire opening only (or in
# the firebox), within 5.5 m. The game scales it by the fire's flickering intensity.
FIRE = np.array([7.47, 3.54, -2.55])          # game metres: map (7.47, 2.55, F0 + 0.24)
FIRE_OPEN_X, FIRE_BACK_X, FIRE_HALF, FIRE_REACH = 7.325, 7.775, 0.46, 5.5
fn_v = np.array(fnorm)[np.array(vface)]
dv = FIRE - vpos
nd_q = np.round((fn_v * dv).sum(1) * Q).astype(np.int64)
d2m = (dv ** 2).sum(1)
idx = np.floor(d2m * 64).astype(np.int64)
ok = ((vpos[:, 0] < FIRE_OPEN_X) | ((vpos[:, 0] < FIRE_BACK_X) & (np.abs(vpos[:, 2] - FIRE[2]) < FIRE_HALF)))
ok &= (vpos[:, 0] > FIRE[0] - FIRE_REACH) & (np.abs(vpos[:, 2] - FIRE[2]) < FIRE_REACH)
ok &= (nd_q > 0) & (idx < LUT_SIZE)
vert_fire = np.zeros(NV, np.int64)
vert_fire[ok] = ((256 * nd_q[ok] * 512) * (falloff[idx[ok]] * 2)) >> 32
vert_fire = np.clip(vert_fire, 0, 65535).astype(np.uint16)
print(f"fire: {int(ok.sum())} vertices lit by it, strongest {int(vert_fire.max())}")

fnorm = np.array(fnorm)
# Windows: the glass panes you can see, for the candle's reflection (main.c _fx_update): the pane's
# plane (game z), its extent (game x and y) and which way it faces the room, Q10
wins, win_face = [], []
for k in order:
    r = faces[k]
    if not r["obj"].endswith(" glass") or abs(r["n"][1]) < 0.9:
        continue
    o_, U_, V_ = np.array(r["o"]), np.array(r["U"]), np.array(r["V"])
    P = np.array([o_, o_ + U_, o_ + V_, o_ + U_ + V_])
    wins.append([round(-P[0][1] * Q), round(P[:, 0].min() * Q), round(P[:, 0].max() * Q),
                 round(P[:, 2].min() * Q), round(P[:, 2].max() * Q), -1 if r["n"][1] > 0 else 1])
    win_face.append(new_of[k])       # (its face: the game hides the panes while the phantoms pass)
print(f"windows: {len(wins)} panes for reflections")

arrays = [
    ("int16_t", "level_vert_pos", np.round(vpos * Q).astype(np.int32).ravel()),
    ("uint16_t", "level_vert_face", np.array(vface)),
    ("uint16_t", "level_vert_fire", vert_fire),
    ("uint16_t", "level_face_vert_start", np.array(fvstart)),
    ("uint16_t", "level_face_quad_start", np.array(fqstart)),
    ("uint8_t", "level_face_nu", np.array(fnu)),
    ("uint8_t", "level_face_nv", np.array(fnv)),
    ("int16_t", "level_face_n", np.round(fnorm * 16384).astype(np.int32).ravel()),       # Q14
    ("int32_t", "level_face_d", np.round(np.array(fd) * Q).astype(np.int64)),            # Q10
    ("uint16_t", "level_quad_verts", np.array([q[3] for q in quads]).ravel()),
    ("uint8_t", "level_quad_colour", quad_col.ravel()),
    ("uint32_t", "level_quad_tex", quad_tex_word.astype(np.uint64)),
    ("uint8_t", "level_quad_trim", quad_bias),
    ("uint16_t", "level_quad_parent", quad_parent),
    ("uint16_t", "level_quad_mount", quad_mount),
    ("uint16_t", "level_mount_parents", np.array(mount_parents or [0], np.uint16)),
    ("uint32_t", "level_quad_col", quad_col_word),
    ("uint32_t", "level_colstrip", np.array(colstrip, np.uint64)),
    ("uint8_t", "level_quad_pal", quad_pal),
    ("int16_t", "level_win", np.array(wins or [[0] * 6], np.int32).ravel()),
    ("uint16_t", "level_win_face", np.array(win_face or [0])),
    ("int32_t", "level_bill", np.array(bill_rows or [0] * 12, np.int64)),
    # (a sprite's index 0 is clear: its entry is never drawn)
    ("uint16_t", "level_clut", np.array([0x8000 | (int(c[2]) << 10) | (int(c[1]) << 5) | int(c[0])
                                         for pal in palettes for c in pal] or [0], np.uint16)),
    ("uint32_t", "level_pvs", pvs_words.ravel()),
    ("uint16_t", "level_wp_vstart", np.array(wp_vstart)),
    ("int16_t", "level_wp_xz", np.round(np.array(wp_xz) * Q).astype(np.int32)),
    ("int32_t", "level_wp_plane", np.round(np.array(wp_plane) * 65536).astype(np.int64)),  # Q16
    ("uint8_t", "level_wp_level", np.array(wp_level)),
    ("uint16_t", "level_wp_pstart", np.array(wp_pstart)),
    ("uint16_t", "level_wp_portal", np.array(wp_portal)),
    ("int16_t", "level_cl_grid", np.array([[round(L["x0"] * Q), round(L["gz0"] * Q), L["nx"], L["ny"]]
                                           for L in levels]).ravel()),
    ("uint16_t", "level_cl_sbase", np.array([L["sbase"] for L in levels])),
    ("uint32_t", "level_cl_row_off", np.array(row_off)),
    ("uint16_t", "level_cl_table_off", np.cumsum([0] + [L["nx"] * L["ny"] for L in levels])[:-1]),
    ("uint16_t", "level_cl_table", np.concatenate([L["table"].ravel() for L in levels])),
    ("int16_t", "level_route", np.array(route_rows)),
    ("int32_t", "level_falloff", falloff),
    ("int16_t", "level_sin", sin_table),
]


def carray(ctype, name, arr, per_line=16):
    arr = np.asarray(arr).ravel()
    body = ",\n".join("    " + ", ".join(str(int(x)) for x in arr[i:i + per_line])
                      for i in range(0, max(len(arr), 1), per_line)) if len(arr) else "    0"
    return f"const {ctype} {name}[{max(len(arr), 1)}] __aligned(4) = {{\n{body}\n}};\n"


# ------------------------------------------------------------------ portals (rooms and the openings between them)
from walkmesh import ROOMS, PORTALS, rooms_of_box, CELL_ROOM   # noqa: E402
face_rooms = []
for nf, k in enumerate(order):
    vs = np.array(face_verts(faces[k]))
    m = rooms_of_box(vs.min(0), vs.max(0))
    face_rooms.append(m if m else (1 << len(ROOMS)) - 1)
wp_room = []
for k in range(NWP):
    xy = np.array(wm["polys"][k]).mean(0)
    a, b, c = wm["plane"][k]
    cl = cell_of(xy[0], xy[1], a * xy[0] + b * xy[1] + c + 1.0)
    wp_room.append(CELL_ROOM[cl] if cl is not None and cl >= 0 else 0)
portal_rows = []
for (ra, rb, (x0, y0, z0, x1, y1, z1)) in PORTALS:
    g0, g1 = to_game((x0, y0, z0)), to_game((x1, y1, z1))
    lo, hi = np.minimum(g0, g1), np.maximum(g0, g1)
    portal_rows += [ra, rb] + [int(round(v * Q)) for v in lo] + [int(round(v * Q)) for v in hi]
print(f"portals: {len(PORTALS)} between {len(ROOMS)} rooms; faces in more than one room: "
      f"{sum(1 for m in face_rooms if bin(m).count('1') > 1)}")
arrays += [
    ("uint8_t", "level_face_rooms", np.array(face_rooms)),
    ("uint8_t", "level_wp_room", np.array(wp_room)),
    ("int16_t", "level_portal", np.array(portal_rows)),
]

# ------------------------------------------------------------------ bounce light (blender_level.py bounce)
from walkmesh import rooms_of_box   # noqa: E402
bj = json.load(open(os.path.join(SRC, "bounce.json")))
BP = bj["patches"]
NBP, NBC = len(BP), bj["nclusters"]


def q15(x):
    return np.clip(np.round(np.asarray(x, np.float64) * 32768), 0, 32767).astype(np.int32)


BP_SAT = float(os.environ.get("BP_SAT", CFG.get("bounce_saturation", 1.0)))   # bounce colours more vivid than the textures
BP_LIFT = float(os.environ.get("BP_LIFT", CFG.get("bounce_lift", 1.0)))       # ... and lighter
bp_alb, bp_n, bp_d, bp_samp, bp_svert, bp_area, bp_c, bp_room = [], [], [], [], [], [], [], []
for pp in BP:
    nf = new_of[pp["face"]]
    cols = quad_col[fqstart[nf]:fqstart[nf + 1]].astype(np.float64)
    alb = cols.mean(0) / TEX_K                                     # quad colour = albedo x TEX_K
    grey = float(alb @ np.array([0.3, 0.59, 0.11]))
    alb = (grey + (alb - grey) * BP_SAT) * BP_LIFT
    bp_alb.append(np.clip(alb, 0.0, 0.9))
    bp_c.append(to_game(pp["c"]))
    bp_room.append(rooms_of_box(pp["c"], pp["c"]) or 0xFF)
    n = to_game(pp["n"])
    n = n / np.linalg.norm(n)
    bp_n.append(n)
    bp_d.append(float(n @ to_game(pp["c"])))
    for (pt, gv) in pp["samples"]:
        bp_samp.append(to_game(pt))
        bp_svert.append(vremap.get(gv, 0xFFFF))
    bp_area.append(pp["area"])
bp_cl = np.array([pp["cluster"] for pp in BP])
carea = np.zeros(NBC)
np.add.at(carea, bp_cl, bp_area)
bp_share = np.array(bp_area) / carea[bp_cl]
vert_bp = np.full((NV, 4), 0xFFFF, np.int64)
for gv, lst in bj["vpatch"].items():
    nv_ = vremap.get(int(gv))
    if nv_ is not None:
        for i, pi in enumerate(lst[:4]):
            vert_bp[nv_, i] = pi
print(f"bounce: {NBP} patches, {NBC} clusters, {len(bj['link_cluster'])} links; "
      f"{int((vert_bp[:, 0] == 0xFFFF).sum())} vertices without a patch")
arrays += [
    ("uint32_t", "level_bp_link_start", np.array(bj["link_start"])),
    ("uint16_t", "level_bp_link_cluster", np.array(bj["link_cluster"])),
    ("int16_t", "level_bp_link_weight", q15(bj["link_weight"])),
    ("uint16_t", "level_bp_cluster", bp_cl),
    ("int16_t", "level_bp_share", q15(bp_share)),
    ("int16_t", "level_bp_albedo", q15(np.array(bp_alb)).ravel()),
    ("int16_t", "level_bp_n", np.round(np.array(bp_n) * 16384).astype(np.int32).ravel()),     # Q14
    ("int32_t", "level_bp_d", np.round(np.array(bp_d) * Q).astype(np.int64)),                  # Q10
    ("int16_t", "level_bp_samp", np.round(np.array(bp_samp) * Q).astype(np.int32).ravel()),   # 4 a patch, Q10
    ("uint16_t", "level_bp_svert", np.array(bp_svert)),
    ("uint16_t", "level_vert_bp", vert_bp.ravel()),
    ("int16_t", "level_bp_c", np.round(np.array(bp_c) * Q).astype(np.int32).ravel()),         # Q10
    ("uint16_t", "level_bp_area", np.clip(np.round(np.array(bp_area) * 256), 1, 65535).astype(np.int32)),   # Q8 m^2
    ("uint8_t", "level_bp_room", np.array(bp_room)),
]

# ------------------------------------------------------------------ the two CPUs' shares of the faces
# Each face is transformed, culled, lit and turned into commands by one CPU. A trim face goes with
# the wall face it sorts against (it reads that wall's depths), so neither CPU reads the other's
# vertices. Groups are handed out in the faces' order (by cell, then position) to whichever CPU has
# fewer quads so far, so any view splits about evenly.
grp = list(range(NF))


def _find(a):
    while grp[a] != a:
        grp[a] = grp[grp[a]]
        a = grp[a]
    return a


for nf, k in enumerate(order):
    pr = faces[k].get("parent")
    if pr is not None and pr in new_of:
        grp[_find(nf)] = _find(new_of[pr])
face_cpu = [0] * NF
gcpu, load = {}, [0, 0]
for nf in range(NF):
    g = _find(nf)
    if g not in gcpu:
        gcpu[g] = 0 if load[0] <= load[1] else 1
    face_cpu[nf] = gcpu[g]
    load[face_cpu[nf]] += fnu[nf] * fnv[nf]
print(f"CPUs: master {load[0]} quads, slave {load[1]} quads ({len(gcpu)} groups)")
arrays.append(("uint8_t", "level_face_cpu", np.array(face_cpu)))

defs = dict(LEVEL_NUM_BP=NBP, LEVEL_NUM_BC=NBC, LEVEL_NUM_BL=len(bj["link_cluster"]), LEVEL_NUM_ROOMS=len(ROOMS), LEVEL_NUM_PORTALS=len(PORTALS), LEVEL_NUM_FACES=NF, LEVEL_NUM_VERTS=NV, LEVEL_NUM_QUADS=NQ, LEVEL_NUM_WP=NWP,
            LEVEL_PVS_WORDS=FW, LEVEL_NUM_CL=len(levels), LEVEL_ROUTE_FRAMES=len(tr), LEVEL_ROUTE_STRIDE=7,
            LEVEL_TEX_BYTES=int(tex.size * 2), LEVEL_TEX_TOTAL=int(tex_total * 2),
            LEVEL_NUM_BILL=len(bill_rows) // 12, LEVEL_TEX_SPLIT=int(tex_split * 2), LEVEL_SWAP_VRAM=int(swap_vram * 2), LEVEL_SWAP_BYTES=int((tex_total - swap_vram) * 2), LEVEL_NUM_COLSTRIPS=len(col_off),
            LEVEL_NUM_PAL=len(palettes), LEVEL_NUM_WIN=len(wins),
            LEVEL_FIRE_X=int(round(FIRE[0] * Q)), LEVEL_FIRE_Y=int(round(FIRE[1] * Q)), LEVEL_FIRE_Z=int(round(FIRE[2] * Q)),
            LEVEL_FALLOFF_SIZE=LUT_SIZE,
            LEVEL_MAX_GRID=int(max(max(fnu), max(fnv)) + 1), LEVEL_CL_STEP=round(0.5 * Q),
            LEVEL_CL_CHUNKS=NCH, LEVEL_CL_PRES_WORDS=NCHW)
# Bulk data on the disc (LEVEL.DAT, loaded into low work RAM at boot): textures, then the candle
# visibility words. Big-endian, as the SH-2 reads it.
CD = os.path.join(os.path.dirname(OUT), "cd")
os.makedirs(CD, exist_ok=True)
tex_bytes = tex.astype(">u2").tobytes()
pad = (-len(tex_bytes)) % 16
clvis_bytes = np.array(blob, np.uint64).astype(">u4").tobytes()
with open(os.path.join(CD, "LEVEL.DAT"), "wb") as f:
    f.write(tex_bytes + bytes(pad) + clvis_bytes)
defs.update(LEVEL_DAT_TEX_OFF=0, LEVEL_DAT_CLVIS_OFF=len(tex_bytes) + pad,
            LEVEL_DAT_SIZE=len(tex_bytes) + pad + len(clvis_bytes))
with open(os.path.join(OUT, "level_data.h"), "w") as f:
    f.write("/* generated by tools/level/build_level.py */\n#ifndef LEVEL_DATA_H\n#define LEVEL_DATA_H\n"
            "#include <stdint.h>\n\n")
    for k, v in defs.items():
        f.write(f"#define {k} {v}\n")
    f.write("\n")
    for (ctype, name, arr) in arrays:
        f.write(f"extern const {ctype} {name}[{max(len(np.asarray(arr).ravel()), 1)}];\n")
    f.write("\n#endif\n")
with open(os.path.join(OUT, "level_data.c"), "w") as f:
    f.write('/* generated by tools/level/build_level.py */\n#include <sys/cdefs.h>\n#include "level_data.h"\n\n')
    for (ctype, name, arr) in arrays:
        f.write(carray(ctype, name, arr))
size = sum(np.asarray(a).size * {"int16_t": 2, "uint16_t": 2, "int32_t": 4, "uint32_t": 4, "uint8_t": 1}[t]
           for (t, _, a) in arrays)
# ------------------------------------------------------------------ browser viewer (same geometry as the Saturn)
def write_viewer():
    import base64
    import io
    keys = list(strips.keys())
    keys.sort(key=lambda k: -strips[k]["data"].shape[0])
    AW, x, y, shelf = 1024, 8, 0, 8          # 8x8 white block at (0, 0) for untextured quads
    place = {}
    for k in keys:
        h, w = strips[k]["data"].shape[:2]
        if x + w > AW:
            x, y, shelf = 0, y + shelf, 0
        place[k] = (x, y)
        x += w
        shelf = max(shelf, h)
    AH = y + shelf
    img = np.zeros((AH, AW, 4), np.uint8)
    img[0:8, 0:8] = 255
    for k, (px_, py_) in place.items():
        d = strips[k]["data"]
        img[py_:py_ + d.shape[0], px_:px_ + d.shape[1], :3] = np.clip(d.astype(np.int32) * 8, 0, 255)
        img[py_:py_ + d.shape[0], px_:px_ + d.shape[1], 3] = (strips[k]["mask"] * 255) if "mask" in strips[k] else 255
    buf = io.BytesIO()
    Image.fromarray(img).save(buf, "PNG", optimize=True)
    qd = []
    for qi, (nf, i, j, vq) in enumerate(quads):
        t = quad_tex[qi]
        rect = None
        if t is not None:
            key, start, H = t
            px_, py_ = place[key]
            rect = [px_, py_ + start, strips[key]["data"].shape[1], H]
        qd.append([vq, [int(c) for c in quad_col[qi]], rect,
                   -1 if quad_parent[qi] == 0xFFFF else int(quad_parent[qi]), nf])
    fd = [[faces[k]["obj"], faces[k]["kind"], faces[k]["mat"], bool(faces[k].get("trim"))] for k in order]
    walk_polys = []
    for k in range(NWP):
        a, b, c = wm["plane"][k]
        walk_polys.append([[round(x0, 3), round(a * x0 + b * y0 + c, 3), round(-y0, 3)] for (x0, y0) in wm["polys"][k]])
    r0 = route["trace"][0]
    data = dict(verts=[round(float(v), 3) for v in vpos.ravel()], quads=qd, faces=fd, walk=walk_polys,
                atlas="data:image/png;base64," + base64.b64encode(buf.getvalue()).decode(), atlas_w=AW, atlas_h=AH,
                white=[0, 0, 8, 8], start=[r0["x"], r0["eye"], -r0["y"], int(route_rows[3])],
                stats=f"{NF} faces, {NQ} quads, {NV} vertices; textures {tex.size * 2 // 1024} KiB at {DENSITY:g} texels/m")
    html = open(os.path.join(HERE, "viewer.html"), encoding="utf-8").read().replace("/*LEVEL_DATA*/", json.dumps(data, separators=(",", ":")))
    vdir = os.path.join(ROOT, "build", "level_viewer")
    os.makedirs(vdir, exist_ok=True)
    open(os.path.join(vdir, "index.html"), "w", encoding="utf-8").write(html)
    print(f"viewer: build/level_viewer/index.html ({len(html) // 1024} KiB)")


write_viewer()
print(f"wrote {OUT}: ~{size // 1024} KiB of data in the program; cd/LEVEL.DAT {defs['LEVEL_DAT_SIZE'] // 1024} KiB "
      f"(textures {len(tex_bytes) // 1024}, candle visibility {len(clvis_bytes) // 1024}) for low work RAM")
if os.environ.get("SPRITEDBG"):
    for qi, (nf, i, j, vq) in enumerate(quads):
        r = faces[order[nf]]
        if "sprite" in r["obj"]:
            t = quad_tex[qi]
            st = strips[t[0]] if t else None
            print("SPR", r["obj"][:34], "tex", None if t is None else (st["data"].shape, int(st["mask"].sum()) if "mask" in st else -1,
                  hex(int(quad_tex_word[qi])), int(quad_pal[qi])), "mount", int(level_quad_mount[qi]) if "level_quad_mount" in dir() else "?")
