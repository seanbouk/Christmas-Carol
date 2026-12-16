"""The player's arm, hand and chamberstick: a low-poly model in the Virtua Fighter 2 manner (lofted
rings and blocks, gouraud-lit), built in the two poses the game blends (held low and raised).

    python tools/level/arm_model.py [preview.png]

Writes saturn/level/gen/arm_mesh.h (positions and normals for both poses, quads, their colours and
face normals, how far each vertex follows the hand's offsets) and, given a path, a preview from the
eye in both poses. The flame's position in each pose comes from saturn/level/main.c (CANDLE_H_*,
ARM_FLAME_*), so the candle always ends at the flame.

Body frame, metres: x right, y up (from the eye), z forward.
"""
import math
import os
import re
import sys

import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MAIN = open(os.path.join(ROOT, "saturn", "level", "main.c"), encoding="utf-8").read()


def define(name):
    return int(re.search(r"#define %s\s+\(?(-?\d+)" % name, MAIN).group(1))


EYE_H = define("EYE_H") / 1024
POSES = [((define("ARM_FLAME_R_LO") / 1024, define("CANDLE_H_LO") / 1024 - EYE_H, define("ARM_FLAME_F_LO") / 1024)),
         ((define("ARM_FLAME_R_HI") / 1024, define("CANDLE_H_HI") / 1024 - EYE_H, define("ARM_FLAME_F_HI") / 1024))]

# colours: 5-bit, at most 8 (the game doubles them; above that the add-only gouraud can't darken)
SLEEVE = (8, 8, 8)          # white nightshirt (the coat would be ~ (3, 3, 3), the gown (8, 2, 2))
CUFF = (8, 8, 8)
FLESH = (8, 6, 4)
BRASS = (7, 7, 7)           # pewter, not brass: a miser's chamberstick, and neutral enough to take the room's colours
                            # (the add-only gouraud can't put blue or green into a yellow base)
TALLOW = (8, 8, 6)
GLOW_DEPTH = 0.035          # the candle's top this deep glows when it's lit (wax lit from within)...
GLOW_FULL = 0.015           # ... fully over its top 1.5 cm (the flame sprite covers the very top)


def unit(v):
    v = np.asarray(v, float)
    return v / np.linalg.norm(v)


class Mesh:
    def __init__(self):
        self.v, self.n, self.w, self.q, self.c, self.d = [], [], [], [], [], []
        self.g = []                           # glow (0..1): lit from within by the flame (the wax's top)

    def vert(self, p, n, w=1.0, direct=1.0):
        self.v.append(np.asarray(p, float))
        self.n.append(unit(n))
        self.w.append(w)
        self.d.append(direct)                 # how much of the flame's direct light it takes
        self.g.append(0.0)
        return len(self.v) - 1

    def quad(self, a, b, c, d, col):
        """a b c d anticlockwise seen from outside"""
        self.q.append((a, b, c, d))
        self.c.append(col)

    def flat(self, pts, col, w=1.0):
        """a flat quad of its own vertices (its face normal), pts anticlockwise from outside"""
        P = [np.asarray(p, float) for p in pts]
        n = np.cross(P[1] - P[0], P[3] - P[0]) + np.cross(P[2] - P[1], P[0] - P[1])
        self.quad(*[self.vert(p, n, w) for p in P], col)

    def loft(self, rings, col, cap_start=False, cap_end=False, ws=None):
        """rings: [(centre, axis, side, radius)] with k sides each; smooth normals round the ring"""
        k = None
        idx = []
        for ri, (c, ax, side, r, sides) in enumerate(rings):
            k = sides
            ax = unit(ax)
            s = unit(np.asarray(side) - np.dot(side, ax) * ax)
            t = np.cross(ax, s)
            row = []
            rs_, rt_ = (r, r) if np.isscalar(r) else r
            for j in range(k):
                a = 2 * math.pi * (j + 0.5) / k
                d = s * math.cos(a) * rs_ + t * math.sin(a) * rt_
                nrm = s * math.cos(a) / rs_ + t * math.sin(a) / rt_     # an ellipse's normal
                row.append(self.vert(np.asarray(c) + d, nrm, 1.0 if ws is None else ws[ri]))
            idx.append(row)
        self.last_rings = idx
        for i in range(len(idx) - 1):
            for j in range(k):
                j1 = (j + 1) % k
                self.quad(idx[i][j], idx[i][j1], idx[i + 1][j1], idx[i + 1][j], col)
        for end, flip in ((cap_start, True), (cap_end, False)):
            if not end:
                continue
            ri = 0 if flip else len(rings) - 1
            c, ax, side, r, sides = rings[ri]
            ax = unit(ax) * (-1 if flip else 1)
            ring = [self.v[i] for i in idx[ri]]
            if flip:
                ring = ring[::-1]
            # a polygon as quads: (0,1,2,3), (0,3,4,5), ...  for even k
            for m in range(1, k - 2, 2):
                self.flat([ring[0], ring[m], ring[m + 1], ring[m + 2]], col)

    def block(self, centre, ax_u, ax_v, ax_w, hu, hv, hw, col, w=1.0):
        """a box along three (orthogonal) axes, half-sizes hu, hv, hw: eight shared corners with
        rounded normals (a Virtua Fighter box: gouraud smooths its edges), six faces"""
        c = np.asarray(centre, float)
        U, V, W = unit(ax_u) * hu, unit(ax_v) * hv, unit(ax_w) * hw
        idx = {}
        for su in (-1, 1):
            for sv in (-1, 1):
                for sw in (-1, 1):
                    p = c + su * U + sv * V + sw * W
                    idx[(su, sv, sw)] = self.vert(p, p - c, w)
        faces = [((1, -1, -1), (1, 1, -1), (1, 1, 1), (1, -1, 1)), ((-1, -1, 1), (-1, 1, 1), (-1, 1, -1), (-1, -1, -1)),
                 ((-1, 1, -1), (-1, 1, 1), (1, 1, 1), (1, 1, -1)), ((-1, -1, 1), (-1, -1, -1), (1, -1, -1), (1, -1, 1)),
                 ((-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)), ((1, -1, -1), (-1, -1, -1), (-1, 1, -1), (1, 1, -1))]
        for f in faces:
            ids = [idx[k] for k in f]
            pts = [self.v[i] for i in ids]
            n = np.cross(pts[1] - pts[0], pts[3] - pts[0])
            if np.dot(n, np.mean(pts, 0) - c) < 0:        # wind outwards whatever the axes' handedness
                ids = ids[::-1]
            self.quad(*ids, col)


def build(flame):
    """the whole arm for one pose; flame: (x, y, z) in the body frame"""
    m = Mesh()
    F = np.array(flame)
    up = np.array([0.0, 1.0, 0.0])
    # elbow: low, right and back (it rises less than the hand when the candle is raised)
    E = np.array([F[0] + 0.17, -0.55 + 0.5 * (F[1] + 0.10), F[2] - 0.20])
    # chamberstick: candle under the flame, socket, drip pan; the handle points back to the hand.
    # The socket stands on the pan; the candle stands in the socket, from its mouth up (it went down
    # inside the socket, where the depth sort put the hidden wax in front of the brass), and a brass
    # ring closes the socket's mouth round it
    top = F - up * 0.014                             # the wick's foot
    pan = top - up * 0.107                           # pan's top surface (as before)
    lip = 0.003                                      # the pan's top raised a touch (it showed a gap)
    sock = pan + up * 0.026                          # the socket's mouth: the candle's foot
    PAN_R = 0.069                                    # the pan's top edge (2 px wider than it was at rest)
    toh = unit([0.8, 0.0, -1.0])                     # towards the hand: right and back, level
    side = np.cross(up, toh)
    c0 = len(m.v)
    # the candle, with a ring 3 cm down: the glow (the flame lighting the wax from within) fades over it
    m.loft([(sock, up, toh, 0.012, 6), (top - up * GLOW_DEPTH, up, toh, 0.0115, 6),
            (top - up * GLOW_FULL, up, toh, 0.0112, 6), (top, up, toh, 0.011, 6)], TALLOW, cap_end=True)
    cand_foot = m.last_rings[0]
    for i in range(c0, len(m.v)):
        d = np.dot(top - m.v[i], up)
        m.g[i] = float(np.clip((GLOW_DEPTH - d) / (GLOW_DEPTH - GLOW_FULL), 0, 1))
    m.loft([(pan + up * lip, up, toh, 0.017, 6), (sock, up, toh, 0.016, 6)], BRASS, cap_end=False)
    mouth = m.last_rings[1]
    for j in range(6):                               # the socket's mouth: brass, round the wax
        j1 = (j + 1) % 6
        m.quad(mouth[j], mouth[j1], cand_foot[j1], cand_foot[j], BRASS)
    m.loft([(pan - up * 0.014, up, toh, 0.058, 8), (pan + up * lip, up, toh, PAN_R, 8)], BRASS, cap_start=True)
    # the pan's top, lit as if concave: each rim normal leans 70 degrees in towards the middle (so the
    # right edge takes the bounce from the left, and so on, little from the ceiling), and the flame's
    # direct light kept off it entirely (only 11 cm under the flame, any share of it swamped the bounce).
    # Its rim on the side's top edge exactly (it sat 2 mm in and 1 mm up: a sliver showed between)
    rim = []
    for j in range(8):
        a = 2 * math.pi * (j + 0.5) / 8
        dvec = side * math.cos(a) + np.cross(up, side) * math.sin(a)
        nrm = -dvec * math.sin(math.radians(70)) + up * math.cos(math.radians(70))
        rim.append(m.vert(pan + dvec * PAN_R + up * lip, nrm, 1.0, 0.0))
    for k in range(1, 7, 2):
        m.quad(rim[0], rim[k], rim[k + 1], rim[k + 2], BRASS)
    # the handle: a flat tab out from the pan's rim, and the finger ring under its end
    t0 = pan + toh * 0.060 - up * 0.004
    m.block(t0 + toh * 0.030, toh, side, up, 0.030, 0.014, 0.004, BRASS)
    ring = t0 + toh * 0.052 - up * 0.020
    m.loft([(ring - side * 0.007, side, up, 0.016, 6), (ring + side * 0.007, side, up, 0.016, 6)], BRASS)
    # the hand (a right hand, Virtua Fighter style): a palm tapering from the wrist to the knuckles,
    # the fingers as a mitten in two segments curled through the ring and under the tab, and the
    # thumb in two segments laid along the tab's top. Rounded sections; gouraud does the rest.
    K = ring + toh * 0.026 + up * 0.012               # the knuckles, just behind the ring
    fa = unit(K - E)                                  # the forearm's line, into the hand
    hu = unit(up - np.dot(up, fa) * fa)              # the hand's up (back of the hand)
    hs = np.cross(fa, hu)                             # across the hand
    Wp = K - fa * 0.078                               # the heel of the hand
    m.loft([(Wp, fa, hs, (0.034, 0.020), 6), (Wp + fa * 0.040, fa, hs, (0.040, 0.019), 6),
            (K, fa, hs, (0.041, 0.015), 6)], FLESH)
    d1 = unit(-hu * 0.85 + fa * 0.35)                 # fingers: down through the ring...
    f1 = K + d1 * 0.034
    m.loft([(K - d1 * 0.004, d1, hs, (0.039, 0.014), 6), (f1, d1, hs, (0.036, 0.013), 6)], FLESH)
    d2 = unit(-fa * 0.85 - hu * 0.35)                 # ... and curled back under the tab
    f2 = f1 + d2 * 0.026
    m.loft([(f1 - d2 * 0.004, d2, hs, (0.035, 0.012), 6), (f2, d2, hs, (0.031, 0.010), 6)], FLESH,
           cap_end=True)
    t1a = Wp + fa * 0.030 + hu * 0.012 + hs * 0.026   # thumb: from the heel's inner side...
    dt1 = unit(fa * 0.8 + hu * 0.25 - hs * 0.35)
    t1b = t1a + dt1 * 0.034
    m.loft([(t1a, dt1, hu, (0.013, 0.011), 6), (t1b, dt1, hu, (0.012, 0.010), 6)], FLESH)
    dt2 = unit(fa * 0.9 - hs * 0.2 - hu * 0.15)       # ... over onto the tab
    m.loft([(t1b - dt2 * 0.003, dt2, hu, (0.012, 0.010), 6), (t1b + dt2 * 0.026, dt2, hu, (0.010, 0.008), 6)],
           FLESH, cap_end=True)
    Wr = Wp - fa * 0.018                              # the wrist, behind the heel of the hand
    roll = hu
    m.loft([(Wr - fa * 0.020, fa, roll, 0.031, 6), (Wr + fa * 0.024, fa, roll, 0.030, 6)], FLESH)   # into the heel: no seam
    cuff0 = Wr - fa * 0.012                          # the frilled cuff flares back over the wrist
    m.loft([(cuff0 - fa * 0.040, fa, roll, 0.046, 8), (cuff0 - fa * 0.034, fa, roll, 0.052, 8),
            (cuff0, fa, roll, 0.040, 8)], CUFF)
    mid = cuff0 + (E - cuff0) * 0.5 - up * 0.02       # a baggy sleeve sags
    m.loft([(E, fa, roll, 0.058, 8), (mid, fa, roll, 0.060, 8), (cuff0 - fa * 0.038, fa, roll, 0.046, 8)],
           SLEEVE, ws=[0.35, 0.7, 1.0])
    return m


def view(p, wide=1.0):
    """body frame -> view (pitched as the game poses it) -> screen; wide < 1 widens the view"""
    pc, ps = define("ARM_PITCH_COS") / 65536, define("ARM_PITCH_SIN") / 65536
    x, y, z = p
    vy, vz = y * pc - z * ps, y * ps + z * pc
    f = define("FOCAL") * wide
    return x * f / vz + 160, -vy * f / vz + 112, vz


def preview(path):
    from PIL import Image, ImageDraw
    sheets = []
    for flame, wide in ((POSES[0], 1.0), (POSES[1], 1.0), (POSES[0], 0.5), (POSES[1], 0.5)):
        m = build(flame)
        im = Image.new("RGB", (320, 224), (30, 28, 34))
        d = ImageDraw.Draw(im)
        Fl = np.array(flame)
        order = []
        for qi, q in enumerate(m.q):
            P = [m.v[i] for i in q]
            n = np.cross(P[1] - P[0], P[3] - P[0])
            if np.dot(n, P[0]) >= 0:                  # facing away from the eye
                continue
            order.append((sum(view(p, wide)[2] for p in P), qi))
        for _, qi in sorted(order, reverse=True):
            q = m.q[qi]
            P = [m.v[i] for i in q]
            shade = []
            for i in q:
                L = Fl - m.v[i]
                dist = np.linalg.norm(L)
                shade.append(0.45 + 0.55 * max(0.0, np.dot(m.n[i], L / dist)) * min(1.0, 0.03 / dist ** 2))
            s = sum(shade) / 4
            col = tuple(int(min(255, c * 2 * 8.2 * s)) for c in m.c[qi])
            d.polygon([view(p, wide)[:2] for p in P], fill=col, outline=None)
        fx, fy, _ = view(Fl, wide)
        d.polygon([(fx, fy - 14), (fx + 4, fy), (fx, fy + 4), (fx - 4, fy)], fill=(255, 200, 80))
        sheets.append(im)
    S = Image.new("RGB", (640 * 2 + 8, 448 * 2 + 8), (0, 0, 0))
    for i, im in enumerate(sheets):
        S.paste(im.resize((640, 448), Image.NEAREST), ((i % 2) * 648, (i // 2) * 456))
    S.save(path)
    print("preview", path)


def export():
    ms = [build(f) for f in POSES]
    a, b = ms
    assert len(a.v) == len(b.v) and a.q == b.q
    NV, NQ = len(a.v), len(a.q)
    lines = ["/* generated by tools/level/arm_model.py: the arm, hand and chamberstick */",
             "#ifndef ARM_MESH_H", "#define ARM_MESH_H", f"#define ARM_NV {NV}", f"#define ARM_NQ {NQ}"]

    def arr(name, ctype, rows):
        lines.append(f"static const {ctype} {name}[] = {{")
        lines.append(",\n".join("    " + ", ".join(str(int(x)) for x in r) for r in rows))
        lines.append("};")
    arr("arm_pos", "int16_t", [np.round(v * 1024) for m in ms for v in m.v])
    arr("arm_nrm", "int16_t", [np.round(n * 4096) for m in ms for n in m.n])
    qn = []
    for m in ms:
        for q in m.q:
            P = [m.v[i] for i in q]
            qn.append(np.round(unit(np.cross(P[1] - P[0], P[3] - P[0]) + np.cross(P[2] - P[1], P[0] - P[1])) * 4096))
    arr("arm_qnrm", "int16_t", qn)
    arr("arm_follow", "uint16_t", [[round(w * 256)] for w in a.w])
    arr("arm_direct", "uint8_t", [[min(255, round(dd * 255))] for dd in a.d])
    arr("arm_glow", "uint8_t", [[min(255, round(g * 255))] for g in a.g])
    arr("arm_quads", "uint8_t", a.q)
    arr("arm_cols", "uint8_t", a.c)
    lines.append("#endif")
    out = os.path.join(ROOT, "saturn", "level", "gen", "arm_mesh.h")
    open(out, "w", newline="\n").write("\n".join(lines) + "\n")
    print(f"arm: {NV} vertices, {NQ} quads -> {out}")


if __name__ == "__main__":
    export()
    if len(sys.argv) > 1:
        preview(sys.argv[1])
