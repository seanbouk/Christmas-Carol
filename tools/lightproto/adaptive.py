"""Adaptive quad experiment: how coarse can the visible quads get before the lighting suffers?

Truth: lighting on a fine lattice (~8 cm) on every surface, for ~60 candle positions covering
everywhere the candle can go (direct light with ray-cast visibility, plus the bounce sim).

Schemes compared:
  * uniform grids (0.4 m is what the Saturn build uses now)
  * adaptive: split a quad (midpoint, longer side first) while its straight-line gouraud ramp
    misses the truth by more than a tolerance at ANY candle position, within min/max sizes.

Error is in on-screen 5-bit steps after the x2/VDP2 system (so 0.5 = one half-step, the finest
the display can show), taking the material colour into account. T-junctions (a small quad's
corner on a big quad's edge) take the big edge's interpolated value, as we'd do on the Saturn.

Faces are pre-split at material boundaries (dado rail, firebox soot) because an untextured quad
has one colour, like an artist's edge loop.

Writes out/adaptive/: results.md, compare_*.png, walk.gif.
"""
import math
import os
import sys
import time

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(__file__))
import bake as bakemod  # noqa: E402
from raycast import Quads, first_hit, occluded  # noqa: E402
from run import World, Lighting, build_dll, TEX_K, AMBIENT, CANDLE, light_scale  # noqa: E402
from scene import flat_albedo, ROOM  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUT = os.path.join(ROOT, "out", "adaptive")
LAT = 0.1                    # truth lattice spacing upper bound (metres)
CANDLE_Y, CANDLE_I, CANDLE_R = 1.20, 1.7, 0.06
SW, SH = 320, 224
SAMPLES = np.array([[1, 1, 1], [1, -1, -1], [-1, 1, -1], [-1, -1, 1]]) / math.sqrt(3) * CANDLE_R * 0.8


# ------------------------------------------------------------------ geometry
def presplit(faces):
    """Split faces along material boundaries (one colour per untextured quad)."""
    out = []
    for idx, f in enumerate(faces):
        lines = {}
        if f["mat"] == "wall":
            lines = {1: [0.84, 0.96]}                                  # dado rail band
            if f["axis"] == 2 and abs(f["coord"]) < 1e-6:
                lines = {1: [0.84, 0.96, 1.10], 0: [2.05, 2.95]}       # + firebox soot
        cu = [c for ax, cs in lines.items() if ax == f["ua"] for c in cs]
        cv = [c for ax, cs in lines.items() if ax == f["va"] for c in cs]
        (lu, lv), (hu, hv) = f["lo"], f["hi"]
        us = [lu] + sorted(c for c in cu if lu + 1e-6 < c < hu - 1e-6) + [hu]
        vs = [lv] + sorted(c for c in cv if lv + 1e-6 < c < hv - 1e-6) + [hv]
        for a, b in zip(us, us[1:]):
            for c, d in zip(vs, vs[1:]):
                g = dict(f)
                g["lo"], g["hi"], g["orig"] = (a, c), (b, d), idx
                out.append(g)
    return out


class FaceLattice:
    def __init__(self, f, world):
        self.f = f
        (lu, lv), (hu, hv) = f["lo"], f["hi"]
        self.lu, self.lv, self.wu, self.wv = lu, lv, hu - lu, hv - lv
        self.Nu = 2 ** max(0, math.ceil(math.log2(max(self.wu / LAT, 1.0))))
        self.Nv = 2 ** max(0, math.ceil(math.log2(max(self.wv / LAT, 1.0))))
        self.du, self.dv = self.wu / self.Nu, self.wv / self.Nv
        us = lu + np.arange(self.Nu + 1) * self.du
        vs = lv + np.arange(self.Nv + 1) * self.dv
        pts = np.zeros((self.Nv + 1, self.Nu + 1, 3))
        pts[..., f["axis"]] = f["coord"]
        pts[..., f["ua"]] = us[None, :]
        pts[..., f["va"]] = vs[:, None]
        self.pts = pts
        n = np.zeros(3)
        n[f["axis"]] = f["sign"]
        self.n = n
        inset = min(0.02, 0.25 * self.wu, 0.25 * self.wv)
        pr = pts.copy()
        pr[..., f["ua"]] = np.clip(pr[..., f["ua"]], lu + inset, hu - inset)
        pr[..., f["va"]] = np.clip(pr[..., f["va"]], lv + inset, hv - inset)
        self.probe = pr + n * 0.003
        self.m = np.clip(flat_albedo(f["mat"], pts.reshape(-1, 3)).reshape(pts.shape) * TEX_K, 0, 31)
        # bilinear weights into the ORIGINAL face's lighting-patch vertex grid (for bounce light)
        o = f["orig"]
        of = world.faces[o]
        nu_p, nv_p, _, vbase = world.data["face_info"][o]
        (olu, olv), (ohu, ohv) = of["lo"], of["hi"]
        gu = (pts[..., f["ua"]] - olu) / (ohu - olu) * nu_p
        gv = (pts[..., f["va"]] - olv) / (ohv - olv) * nv_p
        iu = np.clip(np.floor(gu), 0, nu_p - 1).astype(int)
        iv = np.clip(np.floor(gv), 0, nv_p - 1).astype(int)
        a, b = np.clip(gu - iu, 0, 1), np.clip(gv - iv, 0, 1)
        v00 = vbase + iv * (nu_p + 1) + iu
        self.ind_idx = np.stack([v00, v00 + 1, v00 + nu_p + 1, v00 + nu_p + 2], -1)
        self.ind_w = np.stack([(1 - a) * (1 - b), a * (1 - b), (1 - a) * b, a * b], -1)


class Lab:
    """One scene variant: lattices, lighting machinery and the truth for many candle positions."""

    def __init__(self, name, scene_kwargs, lib):
        self.name = name
        npz = os.path.join(ROOT, "data", f"room_light_{name}.npz")
        bakemod.bake(scene_kwargs=scene_kwargs, out=npz)
        self.world = World(npz=npz, scene_kwargs=scene_kwargs)
        self.lt = Lighting(self.world.data, lib)
        self.pfaces = presplit(self.world.faces)
        self.pquads = Quads(self.pfaces)
        self.lats = [FaceLattice(f, self.world) for f in self.pfaces]
        self.offsets = np.cumsum([0] + [(l.Nv + 1) * (l.Nu + 1) for l in self.lats])
        self.probe = np.concatenate([l.probe.reshape(-1, 3) for l in self.lats])
        self.normal = np.concatenate([np.repeat(l.n[None], (l.Nv + 1) * (l.Nu + 1), 0) for l in self.lats])
        print(f"[{name}] {len(self.pfaces)} faces after material splits, {len(self.probe)} lattice points")

    def scale_at(self, cpos):
        """Light scale S (1 = texture as painted) at every lattice point for one candle position."""
        light = {"pos": np.asarray(cpos, float), "colour": CANDLE, "intensity": CANDLE_I, "radius": CANDLE_R}
        # bounce: same machinery as the Saturn build (converged)
        dv = self.world.direct_vertices([light])
        self.lt.reset()
        self.lt.set_direct(self.world.patch_from_vertices(dv))
        self.lt.sweep(10)
        vind = self.world.v_from_p @ self.lt.indirect_f()
        # direct at lattice points, with soft visibility
        o, n = self.probe, self.normal
        vis = np.zeros(len(o))
        for s in SAMPLES:
            lp = light["pos"] + s
            v = lp - o
            dist = np.linalg.norm(v, axis=1)
            vis += ~occluded(o, v / dist[:, None], dist - 1e-3, self.pquads)
        vis /= len(SAMPLES)
        v = light["pos"] - o
        d2 = (v * v).sum(1)
        cos = np.clip((v * n).sum(1) / np.sqrt(d2), 0, 1)
        direct = (CANDLE_I * cos * vis / (d2 + CANDLE_R ** 2))[:, None] * CANDLE[None]
        ind = np.concatenate([(vind[l.ind_idx] * l.ind_w[..., None]).sum(-2).reshape(-1, 3) for l in self.lats])
        return light_scale(direct + ind + AMBIENT[None]).astype(np.float32)

    def per_face(self, S):
        """Split a (..., N, 3) array into per-face (..., Nv+1, Nu+1, 3) views."""
        return [S[..., a:b, :].reshape(S.shape[:-2] + (l.Nv + 1, l.Nu + 1, 3))
                for l, a, b in zip(self.lats, self.offsets[:-1], self.offsets[1:])]


def candle_positions():
    W, _, D = ROOM
    blocked = [(-0.1, 2.5, 0.65, 3.95), (1.45, -0.1, 3.55, 0.95), (0.7, 0.9, 1.6, 1.7)]  # cupboard, fireplace, chair
    pos = []
    for x in np.arange(0.4, W - 0.35, 0.5):
        for z in np.arange(0.4, D - 0.35, 0.5):
            if not any(a <= x <= c and b <= z <= d for a, b, c, d in blocked):
                pos.append((x, CANDLE_Y, z))
    return pos


# ------------------------------------------------------------------ subdivision schemes
def bilinear_block(c00, c01, c10, c11, nj, ni):
    tu = np.linspace(0, 1, ni)[None, None, :, None]
    tv = np.linspace(0, 1, nj)[None, :, None, None]
    return ((1 - tu) * (1 - tv) * c00[:, None, None] + tu * (1 - tv) * c01[:, None, None] +
            (1 - tu) * tv * c10[:, None, None] + tu * tv * c11[:, None, None])


def cell_error(Sf, m, j0, j1, i0, i1, pct=100):
    """Worst error inside the cell for each candle position, then the pct-th percentile over
    positions (100 = the single worst position)."""
    blk = Sf[:, j0:j1 + 1, i0:i1 + 1]
    interp = bilinear_block(Sf[:, j0, i0], Sf[:, j0, i1], Sf[:, j1, i0], Sf[:, j1, i1], j1 - j0 + 1, i1 - i0 + 1)
    per_pos = (np.abs(blk - interp) * m[None, j0:j1 + 1, i0:i1 + 1]).reshape(len(blk), -1).max(1)
    return float(np.percentile(per_pos, pct))


def adaptive(lat, Sf, tol, min_s, max_s, pct=100):
    leaves, stack = [], [(0, lat.Nv, 0, lat.Nu)]
    while stack:
        j0, j1, i0, i1 = stack.pop()
        su, sv = (i1 - i0) * lat.du, (j1 - j0) * lat.dv
        need = max(su, sv) > max_s + 1e-9 or cell_error(Sf, lat.m, j0, j1, i0, i1, pct) > tol
        axis = None
        if need:
            for ax, s, r in sorted((("u", su, i1 - i0), ("v", sv, j1 - j0)), key=lambda t: -t[1]):
                if r >= 2 and s / 2 >= min_s - 1e-9:
                    axis = ax
                    break
        if axis is None:
            leaves.append((j0, j1, i0, i1))
        elif axis == "u":
            mid = (i0 + i1) // 2
            stack += [(j0, j1, i0, mid), (j0, j1, mid, i1)]
        else:
            mid = (j0 + j1) // 2
            stack += [(j0, mid, i0, i1), (mid, j1, i0, i1)]
    return leaves


ZONES = {
    "zoned A": {"ceiling": 1.6, "wall": 0.8, "floor": 0.8, "other": 0.5},
    "zoned B": {"ceiling": 2.0, "wall": 1.2, "floor": 0.8, "other": 0.6},
}


def zoned(lat, zone):
    mat = lat.f["mat"]
    h = zone.get(mat, zone["other"])
    return uniform(lat, h)


def uniform(lat, h):
    nu, nv = max(1, round(lat.wu / h)), max(1, round(lat.wv / h))
    iu = sorted(set(round(k * lat.Nu / nu) for k in range(nu + 1)))
    iv = sorted(set(round(k * lat.Nv / nv) for k in range(nv + 1)))
    return [(a, b, c, d) for a, b in zip(iv, iv[1:]) for c, d in zip(iu, iu[1:])]


def tjunction_spec(leaves):
    """T-vertices: corners lying strictly inside a longer leaf edge. Returns ordered fix list."""
    L = np.array(leaves)
    corners = {(j, i) for (j0, j1, i0, i1) in leaves for j in (j0, j1) for i in (i0, i1)}
    fixes = []
    for (j, i) in corners:
        best = None
        h = (((L[:, 0] == j) | (L[:, 1] == j)) & (L[:, 2] < i) & (i < L[:, 3]))
        for k in np.nonzero(h)[0]:
            ln = L[k, 3] - L[k, 2]
            if best is None or ln > best[3]:
                best = ((j, L[k, 2]), (j, L[k, 3]), (i - L[k, 2]) / ln, ln)
        v = (((L[:, 2] == i) | (L[:, 3] == i)) & (L[:, 0] < j) & (j < L[:, 1]))
        for k in np.nonzero(v)[0]:
            ln = L[k, 1] - L[k, 0]
            if best is None or ln > best[3]:
                best = ((L[k, 0], i), (L[k, 1], i), (j - L[k, 0]) / ln, ln)
        if best:
            fixes.append(((j, i),) + best)
    fixes.sort(key=lambda t: -t[4])
    return fixes, len(corners)


def apply_fixes(Sf, fixes):
    S = Sf.copy()
    for (j, i), A, B, t, _ in fixes:
        S[..., j, i, :] = (1 - t) * S[..., A[0], A[1], :] + t * S[..., B[0], B[1], :]
    return S


def evaluate(lab, Sfaces, scheme):
    """Build leaves per face for a scheme; error stats over all lattice points and positions."""
    kind, params = scheme
    total_q = total_v = 0
    errs, weights, layouts = [], [], []
    for lat, Sf in zip(lab.lats, Sfaces):
        if kind == "adaptive":
            leaves = adaptive(lat, Sf, *params)
        elif kind == "zoned":
            leaves = zoned(lat, ZONES[params[0]])
        else:
            leaves = uniform(lat, *params)
        fixes, nverts = tjunction_spec(leaves)
        Sfix = apply_fixes(Sf, fixes)
        interp = np.empty_like(Sf)
        for (j0, j1, i0, i1) in leaves:
            interp[:, j0:j1 + 1, i0:i1 + 1] = bilinear_block(Sfix[:, j0, i0], Sfix[:, j0, i1], Sfix[:, j1, i0],
                                                             Sfix[:, j1, i1], j1 - j0 + 1, i1 - i0 + 1)
        e = (np.abs(Sf - interp) * lat.m[None]).max(-1)       # (P, Nv+1, Nu+1), worst channel
        errs.append(e.reshape(len(e), -1))
        weights.append(np.full(e.shape[1] * e.shape[2], lat.du * lat.dv))
        total_q += len(leaves)
        total_v += nverts
        layouts.append((leaves, fixes))
    E = np.concatenate(errs, axis=1)
    Wt = np.concatenate(weights)[None].repeat(len(E), 0)
    order = np.argsort(E.ravel())
    cw = np.cumsum(Wt.ravel()[order])
    cw /= cw[-1]
    pct = lambda q: float(E.ravel()[order][np.searchsorted(cw, q)])
    stats = dict(quads=total_q, verts=total_v, mean=float((E * Wt).sum() / Wt.sum()),
                 p95=pct(0.95), p99=pct(0.99), max=float(E.max()),
                 over1=float((Wt * (E > 1.0)).sum() / Wt.sum()))
    return stats, layouts


# ------------------------------------------------------------------ rendering
class View:
    def __init__(self, lab, pos, target, hfov=78):
        pos = np.array(pos, float)
        fwd = np.array(target, float) - pos
        fwd /= np.linalg.norm(fwd)
        right = np.cross(fwd, [0, 1, 0])
        right /= np.linalg.norm(right)
        up = np.cross(right, fwd)
        th = math.tan(math.radians(hfov) / 2)
        xs = ((np.arange(SW) + 0.5) / SW * 2 - 1) * th
        ys = (1 - (np.arange(SH) + 0.5) / SH * 2) * th * SH / SW
        X, Y = np.meshgrid(xs, ys)
        d = fwd[None] + X.reshape(-1, 1) * right[None] + Y.reshape(-1, 1) * up[None]
        d /= np.linalg.norm(d, axis=1, keepdims=True)
        o = np.repeat(pos[None], len(d), 0)
        t, q, _ = first_hit(o, d, lab.pquads)
        p = o + d * t[:, None]
        self.face = q
        self.fu = np.zeros(len(q))
        self.fv = np.zeros(len(q))
        for k in np.unique(q[q >= 0]):
            m = q == k
            lat = lab.lats[k]
            f = lat.f
            self.fu[m] = (p[m, f["ua"]] - lat.lu) / lat.wu * lat.Nu
            self.fv[m] = (p[m, f["va"]] - lat.lv) / lat.wv * lat.Nv
        self.pos, self.fwd, self.right, self.up, self.th = pos, fwd, right, up, th
        self.depth = t

    def project(self, p):
        v = np.asarray(p) - self.pos
        z = v @ self.fwd
        if z <= 0.05:
            return None
        return ((v @ self.right / z / self.th + 1) / 2 * SW,
                (1 - v @ self.up / z / (self.th * SH / SW)) / 2 * SH)


def _lattice_sample(A, fu, fv):
    """Bilinear sample of a (Nv+1, Nu+1, C) array at fractional lattice coords."""
    Nv, Nu = A.shape[0] - 1, A.shape[1] - 1
    i = np.clip(np.floor(fu).astype(int), 0, max(Nu - 1, 0))
    j = np.clip(np.floor(fv).astype(int), 0, max(Nv - 1, 0))
    a = np.clip(fu - i, 0, 1)[:, None]
    b = np.clip(fv - j, 0, 1)[:, None]
    i1, j1 = np.minimum(i + 1, Nu), np.minimum(j + 1, Nv)
    return ((1 - a) * (1 - b) * A[j, i] + a * (1 - b) * A[j, i1] + (1 - a) * b * A[j1, i] + a * b * A[j1, i1])


def render(lab, view, Sfaces1, layouts=None, edges=False):
    """Sfaces1: per-face (Nv+1, Nu+1, 3) scales for one candle position.
    layouts None -> per-pixel truth; else VDP1 x2/VDP2 simulation of the scheme's quads."""
    val = np.zeros((SH * SW, 3))
    cell_id = np.full(SH * SW, -1)
    for k in np.unique(view.face[view.face >= 0]):
        m = view.face == k
        lat, Sf = lab.lats[k], Sfaces1[k]
        fu, fv = view.fu[m], view.fv[m]
        if layouts is None:
            mm = _lattice_sample(lat.m, fu, fv)
            val[m] = np.clip(mm * _lattice_sample(Sf, fu, fv), 0, 31)
            continue
        leaves, fixes = layouts[k]
        Sfix = apply_fixes(Sf, fixes)
        out = np.zeros((m.sum(), 3))
        ids = np.full(m.sum(), -1)
        for li, (j0, j1, i0, i1) in enumerate(leaves):
            inside = (fu >= i0 - 1e-6) & (fu <= i1 + 1e-6) & (fv >= j0 - 1e-6) & (fv <= j1 + 1e-6) & (ids < 0)
            if not inside.any():
                continue
            ids[inside] = li
            mc = lat.m[(j0 + j1) // 2, (i0 + i1) // 2]                 # one colour per quad
            m2 = np.minimum(31, np.round(mc * 2))
            g = [np.clip(np.round(16 + m2 * (Sfix[jj, ii] - 1)), 0, 31)
                 for jj, ii in ((j0, i0), (j0, i1), (j1, i0), (j1, i1))]
            tu = ((fu[inside] - i0) / max(i1 - i0, 1))[:, None]
            tv = ((fv[inside] - j0) / max(j1 - j0, 1))[:, None]
            gi = np.round((1 - tu) * (1 - tv) * g[0] + tu * (1 - tv) * g[1] + (1 - tu) * tv * g[2] + tu * tv * g[3])
            out[inside] = np.clip(m2 + gi - 16, 0, 31) / 2.0           # VDP1 add, then VDP2 halve
        val[m] = out
        cell_id[m] = ids + k * 100000
    rgb = (np.clip(val, 0, 31) * 255 / 31).astype(np.uint8).reshape(SH, SW, 3)
    if edges and layouts is not None:
        cid = cell_id.reshape(SH, SW)
        e = np.zeros((SH, SW), bool)
        e[:, 1:] |= cid[:, 1:] != cid[:, :-1]
        e[1:, :] |= cid[1:, :] != cid[:-1, :]
        rgb[e] = (rgb[e] * 0.3 + np.array([255, 230, 80]) * 0.7).astype(np.uint8)
    return rgb


def tile(rgb, label, view=None, cpos=None, scale=2):
    im = Image.fromarray(rgb)
    if view is not None and cpos is not None:
        pr = view.project(cpos)
        if pr:
            d = ImageDraw.Draw(im)
            d.ellipse([pr[0] - 2, pr[1] - 3, pr[0] + 2, pr[1] + 1], fill=(255, 220, 140))
    im = im.resize((SW * scale, SH * scale), Image.NEAREST)
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 8 + 6 * len(label), 15], fill=(0, 0, 0))
    d.text((4, 2), label, fill=(255, 255, 255))
    return im


def grid(tiles, cols):
    w, h = tiles[0].size
    rows = (len(tiles) + cols - 1) // cols
    out = Image.new("RGB", (w * cols, h * rows))
    for i, t in enumerate(tiles):
        out.paste(t, ((i % cols) * w, (i // cols) * h))
    return out


# ------------------------------------------------------------------ main
def main():
    os.makedirs(OUT, exist_ok=True)
    t0 = time.time()
    lib = build_dll()
    labs = {"base": Lab("base", {}, lib), "gap": Lab("gap", {"cupboard_gap": 0.08}, lib)}
    positions = candle_positions()
    print(f"{len(positions)} candle positions")

    truth = {}
    for name, lab in labs.items():
        S = np.stack([lab.scale_at(p) for p in positions])            # (P, N, 3)
        truth[name] = lab.per_face(S)
        print(f"[{name}] truth done {time.time() - t0:.0f}s")

    MIN, MAX = 0.2, 1.6
    schemes = [
        ("uniform 0.4 (current)", ("uniform", (0.4,))),
        ("uniform 0.6", ("uniform", (0.6,))),
        ("uniform 0.8", ("uniform", (0.8,))),
        ("uniform 1.2", ("uniform", (1.2,))),
        ("adaptive tol 0.5", ("adaptive", (0.5, MIN, MAX))),
        ("adaptive tol 1.0", ("adaptive", (1.0, MIN, MAX))),
        ("adaptive tol 1.5", ("adaptive", (1.5, MIN, MAX))),
        ("adaptive tol 2.0", ("adaptive", (2.0, MIN, MAX))),
        ("adaptive tol 1.0, min 0.4", ("adaptive", (1.0, 0.4, MAX))),
        ("adaptive tol 1.0, max 3.0", ("adaptive", (1.0, MIN, 3.0))),
        ("adaptive p90 tol 1.0", ("adaptive", (1.0, MIN, MAX, 90))),
        ("adaptive p90 tol 2.0", ("adaptive", (2.0, MIN, MAX, 90))),
        ("adaptive p75 tol 1.0", ("adaptive", (1.0, MIN, MAX, 75))),
        ("adaptive p90 tol 1.0, min 0.4", ("adaptive", (1.0, 0.4, MAX, 90))),
        ("zoned A (ceil 1.6, walls+floor 0.8, furniture 0.5)", ("zoned", ("zoned A",))),
        ("zoned B (ceil 2.0, walls 1.2, floor 0.8, furniture 0.6)", ("zoned", ("zoned B",))),
    ]
    results, layouts = [], {}
    for label, sc in schemes:
        st, lay = evaluate(labs["base"], truth["base"], sc)
        results.append((label, st))
        layouts[label] = lay
        print(f"  {label:28s} quads {st['quads']:5d} verts {st['verts']:5d} mean {st['mean']:.2f} "
              f"p95 {st['p95']:.2f} p99 {st['p99']:.2f} max {st['max']:.2f} >1step {st['over1'] * 100:.1f}%")
    gap_results, gap_layouts = [], {}
    for label in ("uniform 0.4 (current)", "adaptive tol 1.0", "adaptive p90 tol 1.0"):
        sc = dict(schemes)[label]
        st, lay = evaluate(labs["gap"], truth["gap"], sc)
        gap_results.append((label, st))
        gap_layouts[label] = lay

    with open(os.path.join(OUT, "results.md"), "w") as f:
        f.write("| scheme | quads | vertices | mean err | 95th pct | 99th pct | max | area > 1 step |\n")
        f.write("|---|---|---|---|---|---|---|---|\n")
        for label, st in results:
            f.write(f"| {label} | {st['quads']} | {st['verts']} | {st['mean']:.2f} | {st['p95']:.2f} | "
                    f"{st['p99']:.2f} | {st['max']:.2f} | {st['over1'] * 100:.1f}% |\n")
        f.write("\nCupboard pulled 8 cm off the wall:\n\n| scheme | quads | vertices | mean | 95th | max |\n|---|---|---|---|---|---|\n")
        for label, st in gap_results:
            f.write(f"| {label} | {st['quads']} | {st['verts']} | {st['mean']:.2f} | {st['p95']:.2f} | {st['max']:.2f} |\n")
        f.write(f"\nErrors are in on-screen 5-bit steps (0.5 = the x2/VDP2 half-step). {len(positions)} candle "
                f"positions, worst case per quad over all of them.\n")

    # ---- comparison renders
    base = labs["base"]
    views = {
        "room": ((2.5, 1.6, 4.25), (2.5, 0.85, 0.0), (3.0, CANDLE_Y, 2.6)),
        "cupboard": ((2.3, 1.6, 3.0), (0.0, 0.9, 3.25), (1.15, CANDLE_Y, 2.9)),
        "chair": ((3.9, 1.6, 0.9), (1.0, 0.5, 1.6), (1.95, CANDLE_Y, 1.9)),
    }
    show = ["uniform 0.4 (current)", "uniform 0.8", "adaptive p90 tol 1.0", "adaptive p90 tol 2.0"]
    for vname, (cam, tgt, cpos) in views.items():
        view = View(base, cam, tgt)
        S1 = base.per_face(base.scale_at(cpos)[None])
        S1 = [s[0] for s in S1]
        q = dict(results)
        tiles = [tile(render(base, view, S1), "truth (per pixel)", view, cpos)]
        tiles += [tile(render(base, view, S1, layouts[s]), f"{s}: {q[s]['quads']} quads", view, cpos) for s in show]
        tiles.append(tile(render(base, view, S1, layouts["adaptive p90 tol 1.0"], edges=True), "adaptive p90 tol 1.0: edges", view, cpos))
        grid(tiles, 3).save(os.path.join(OUT, f"compare_{vname}.png"))
        print(f"  rendered {vname}")

    # cupboard flush vs gap
    gap = labs["gap"]
    cam, tgt, cpos = views["cupboard"]
    tiles = []
    for lab, lays, nm in ((base, layouts, "flush"), (gap, gap_layouts, "8cm gap")):
        view = View(lab, cam, tgt)
        S1 = [s[0] for s in lab.per_face(lab.scale_at(cpos)[None])]
        tiles.append(tile(render(lab, view, S1), f"{nm}: truth", view, cpos))
        tiles.append(tile(render(lab, view, S1, lays["adaptive tol 1.0"]), f"{nm}: adaptive tol 1.0", view, cpos))
        tiles.append(tile(render(lab, view, S1, lays["adaptive tol 1.0"], edges=True), f"{nm}: edges", view, cpos))
    grid(tiles, 3).save(os.path.join(OUT, "cupboard_gap.png"))

    # walking candle: swimming check
    cam, tgt, _ = views["room"]
    view = View(base, cam, tgt)
    frames = []
    for i in range(36):
        a = i / 36 * 2 * math.pi
        cpos = (2.5 + 1.5 * math.cos(a), CANDLE_Y, 2.3 + 1.3 * math.sin(a))
        S1 = [s[0] for s in base.per_face(base.scale_at(cpos)[None])]
        q = dict(results)
        t = [tile(render(base, view, S1), "truth", view, cpos, 1)]
        for nm in ("uniform 0.4 (current)", "uniform 0.8", "uniform 1.2", "adaptive p90 tol 1.0",
                   "zoned B (ceil 2.0, walls 1.2, floor 0.8, furniture 0.6)"):
            t.append(tile(render(base, view, S1, layouts[nm]), f"{nm.split(' (')[0]}: {q[nm]['quads']}q", view, cpos, 1))
        frames.append(grid(t, 3))
        print(f"  walk {i + 1}/36", end="\r")
    frames[0].save(os.path.join(OUT, "walk.gif"), save_all=True, append_images=frames[1:], duration=90, loop=0)
    print(f"\ndone in {time.time() - t0:.0f}s -> {OUT}")


if __name__ == "__main__":
    main()
