"""Walk mesh prototype for the multi-floor route (PC side, before the Saturn port).

Builds the walk mesh from the plan (rooms, thresholds, stair flights) and the furniture footprints
the Blender export found, then:
  - shrinks it by the player radius, so runtime collision is "stay inside the convex polygon"
  - splits each piece into convex polygons and links neighbours (portal edges), across levels
    only where the heights meet (stair ends)
  - runs the runtime movement algorithm: a scripted route (A* + line-of-walk smoothing) through
    the whole house, then a long random "fuzz" walk checking it never leaves the mesh or the
    house and never jumps between floors
  - eye height smoothing / step bob / auto pitch on the stairs, and the raised candle (C)
  - writes walk.json (eye and candle sample points for the Blender visibility pass) and plots

  python tools/level/walkmesh.py build/level docs/experiments/walkmesh
"""
import heapq
import json
import math
import os
import random
import sys

import numpy as np
import shapely
from shapely.geometry import MultiPolygon, Point, Polygon, box
from shapely.ops import unary_union

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

BUILD = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "build/level")
DOCS = os.path.abspath(sys.argv[2] if len(sys.argv) > 2 else "docs/experiments/walkmesh")
os.makedirs(DOCS, exist_ok=True)

R = 0.22                     # player radius
EYE = 1.60
CANDLE_LOW, CANDLE_HIGH = 1.35, 1.65      # flame height above the floor: default / raised (C)
CANDLE_FWD_LOW, CANDLE_FWD_HIGH = 0.42, 0.50
CANDLE_RIGHT = 0.17
SPEED = 1.2                  # m/s, as the room demo
DT = 1 / 30
EPS = 1e-6

# ---------------------------------------------------------------- the plan (from build_map.py)
G0, F0, S0 = 0.0, 3.30, 6.80
HALF1, HALF2 = 1.65, 4.95
DEEPER = 0.60                # the house is 0.6 m deeper (build_map.py)
LAND_Y = 5.90 + DEEPER
HALF_Y = 8.50 + DEEPER
BACK_IN = 9.775 + DEEPER
WELL_X0, WELL_X1 = 1.925, 2.275
FLOOR_LEVELS = {"ground": G0, "half1": HALF1, "first": F0, "half2": HALF2, "second": S0}

FLAT = {   # level -> list of free rectangles (x0, y0, x1, y1): rooms + door thresholds through walls
    "ground": [(0.225, 0.225, 2.925, 4.825),            # hall
               (0.40, 4.80, 2.80, 5.00),                # arch threshold
               (0.225, 4.975, 3.925, LAND_Y),           # stair hall, foot of the stairs
               (WELL_X0, LAND_Y - 0.01, 3.925, 7.60 + DEEPER)],  # under flight B while there's headroom
    "half1": [(0.225, HALF_Y, 3.925, BACK_IN)],
    "first": [(0.225, 4.975, 3.925, LAND_Y),            # landing
              (0.60, 4.80, 1.60, 5.00),                 # Scrooge's door (open)
              (0.225, 2.975, 2.325, 4.825),             # lobby
              (0.225, 0.225, 2.325, 2.825),             # lumber-room
              (0.70, 2.80, 1.50, 3.00),                 # lumber door
              (2.475, 0.225, 7.775, 4.825),             # sitting-room
              (2.30, 3.40, 2.50, 4.30),                 # sitting-room door
              (4.075, 4.975, 7.775, BACK_IN),           # bedroom
              (5.40, 4.80, 6.30, 5.00)],                # bedroom door
}
FLIGHTS = [  # name, x0, x1, y at bottom, y at top, level at bottom, level at top
    ("ground A", 0.225, WELL_X0, LAND_Y, HALF_Y, "ground", "half1"),
    ("ground B", WELL_X1, 3.925, HALF_Y, LAND_Y, "half1", "first"),
    ("first A", 0.225, WELL_X0, LAND_Y, HALF_Y, "first", "half2"),
]
# The stair above Scrooge's floor is walkable only part way: you stop on the 5th tread and look up
# into the rest of the stair hall (half-landing, second floor), beyond the candle's reach.
FLIGHT_STOP = {"first A": 5}
RISERS = 10
DOOR_LINKS = [  # closed doors you pass with a fade: (name, side A point, side B point, level)
    # none: every door you can walk through stands open (2026-12-08)
]
START = ((1.25, 0.75), "ground")           # just inside the front door

CELLS = [  # name, x0, y0, x1, y1, z0, z1 (the game's cells; quads and samples are binned by these)
    ("hall", -0.3, -0.3, 3.0, 4.9, -0.5, 3.3),
    ("stair (ground)", -0.3, 4.9, 4.0, 10.3 + DEEPER, -0.5, 3.29),
    ("stair (first)", -0.3, 4.9, 4.0, 10.3 + DEEPER, 3.29, 6.79),
    ("stair (second)", -0.3, 4.9, 4.0, 10.3 + DEEPER, 6.79, 10.0),
    ("lobby", -0.3, 2.9, 2.4, 4.9, 3.29, 6.79),
    ("lumber-room", -0.3, -0.3, 2.4, 2.9, 3.29, 6.79),
    ("sitting-room", 2.4, -0.3, 8.3, 4.9, 3.29, 6.79),
    ("bedroom", 4.0, 4.9, 8.3, 10.3 + DEEPER, 3.29, 6.79),
]


# Portal culling (the game): rooms, the stair hall one room from the hall's arch to the top, and the
# openings between them as boxes (map x0, y0, z0, x1, y1, z1: the hole through the wall, a little
# grown). Each frame the game finds which rooms you can see through which openings, and where on
# the screen; faces of other rooms are drawn only inside that part of the screen.
ROOMS = ["hall", "stair (ground)", "stair (first)", "stair (second)", "lobby", "lumber-room", "sitting-room",
         "bedroom"]
CELL_ROOM = [0, 1, 2, 3, 4, 5, 6, 7]          # CELLS index -> ROOMS index
_PM = 0.02
_WELL = (0.225 - _PM, 6.50 - _PM, 3.925 + _PM, 10.375 + _PM)   # the stair well's opening in the slabs
PORTALS = [  # room a, room b, box
    (0, 1, (0.40 - _PM, 4.825 - _PM, 0.0 - _PM, 2.80 + _PM, 4.975 + _PM, 2.70 + _PM)),     # hall arch
    (2, 4, (0.60 - _PM, 4.825 - _PM, 3.30 - _PM, 1.60 + _PM, 4.975 + _PM, 5.60 + _PM)),    # Scrooge's door
    (4, 5, (0.70 - _PM, 2.825 - _PM, 3.30 - _PM, 1.50 + _PM, 2.975 + _PM, 5.40 + _PM)),    # lumber-room door
    (4, 6, (2.325 - _PM, 3.40 - _PM, 3.30 - _PM, 2.475 + _PM, 4.30 + _PM, 5.55 + _PM)),    # sitting-room door
    (6, 7, (5.40 - _PM, 4.825 - _PM, 3.30 - _PM, 6.30 + _PM, 4.975 + _PM, 5.55 + _PM)),    # bedroom door
    # the stair well, through the first and second floors
    (1, 2, (_WELL[0], _WELL[1], 3.05 - _PM, _WELL[2], _WELL[3], 3.30 + _PM)),
    (2, 3, (_WELL[0], _WELL[1], 6.50 - _PM, _WELL[2], _WELL[3], 6.80 + _PM)),
]


def rooms_of_box(lo, hi, grow=0.01):
    """bitmask of the rooms whose cells a box overlaps (faces in an opening belong to both sides)"""
    m = 0
    for i, (n, x0, y0, x1, y1, z0, z1) in enumerate(CELLS):
        if (lo[0] < x1 + grow and hi[0] > x0 - grow and lo[1] < y1 + grow and hi[1] > y0 - grow
                and lo[2] < z1 + grow and hi[2] > z0 - grow):
            m |= 1 << CELL_ROOM[i]
    return m


def cell_of(x, y, z):
    for i, (n, x0, y0, x1, y1, z0, z1) in enumerate(CELLS):
        if x0 <= x < x1 and y0 <= y < y1 and z0 <= z < z1:
            return i
    return -1


# ---------------------------------------------------------------- build
def load_obstacles():
    g = json.load(open(os.path.join(BUILD, "geom.json")))
    obs = {k: [] for k in FLOOR_LEVELS}
    named = {k: [] for k in FLOOR_LEVELS}
    for o in g["obstacles"]:
        lvl = min(FLOOR_LEVELS, key=lambda k: abs(FLOOR_LEVELS[k] - o["level"]))
        hull = shapely.MultiPoint(o["pts"]).convex_hull
        if hull.geom_type != "Polygon":       # flat things (a surround flush with its breast): a sliver
            hull = hull.buffer(0.02, cap_style=3)
        obs[lvl].append(hull)
        named[lvl].append((o["name"], hull))
    return obs, named


def clean(geom):
    if geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom] if geom.area > 1e-4 else []
    return [p for p in geom.geoms if isinstance(p, Polygon) and p.area > 1e-4]


class Piece:
    """A 2D region with one height function z = a*x + b*y + c."""
    def __init__(self, name, poly, plane, level):
        self.name, self.poly, self.plane, self.level = name, poly, plane, level


def build_pieces():
    obs, named = load_obstacles()
    pieces = []
    blocked = {k: unary_union(v).buffer(R, join_style="mitre") if v else Polygon() for k, v in obs.items()}
    free = {k: unary_union([box(*r) for r in rects]) for k, rects in FLAT.items()}
    for k in FLAT:
        walk = free[k].buffer(-R, join_style="mitre").difference(blocked[k])
        for i, p in enumerate(clean(walk)):
            pieces.append(Piece(f"{k} {i}", p, (0.0, 0.0, FLOOR_LEVELS[k]), k))
    for (name, x0, x1, yb, yt, lb, lt) in FLIGHTS:
        zb, zt = FLOOR_LEVELS[lb], FLOOR_LEVELS[lt]
        d = 1 if yt > yb else -1
        slope = (zt - zb) / (yt - yb)
        xa, xb = x0 + R, x1 - R
        ye = yb + (yt - yb) * FLIGHT_STOP[name] / RISERS - d * R if name in FLIGHT_STOP else yt
        pieces.append(Piece(f"flight {name}", box(xa, min(yb, ye), xb, max(yb, ye)),
                            (0.0, slope, zb - slope * yb), f"flight {name}"))
        # the r-wide strips that join the ramp to the shrunk landings, held at landing height
        ends = ((yb, lb, zb),) if name in FLIGHT_STOP else ((yb, lb, zb), (yt, lt, zt))
        for (yy, lvl, zz) in ends:
            dd = -d if yy == yb else d
            strip = box(xa, min(yy, yy + dd * R), xb, max(yy, yy + dd * R)).difference(blocked[lvl])
            for i, p in enumerate(clean(strip)):
                pieces.append(Piece(f"flight {name} end {lvl} {i}", p, (0.0, 0.0, zz), lvl))
    return pieces, free, named


def convex_split(poly):
    """Constrained triangulation, then Hertel-Mehlhorn: drop diagonals while the result stays convex."""
    poly = shapely.set_precision(poly, 1e-4)
    tris = [list(t.exterior.coords)[:3] for t in shapely.constrained_delaunay_triangles(poly).geoms]
    polys = [[(round(x, 4), round(y, 4)) for (x, y) in t] for t in tris]
    polys = [p if signed_area(p) > 0 else p[::-1] for p in polys if abs(signed_area(p)) > 1e-7]

    def is_convex(p):
        n = len(p)
        for i in range(n):
            a, b, c = p[i], p[(i + 1) % n], p[(i + 2) % n]
            if (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]) < -1e-9:
                return False
        return True

    changed = True
    while changed:
        changed = False
        best = None
        edges = {}
        for pi, p in enumerate(polys):
            for i in range(len(p)):
                edges.setdefault((p[i], p[(i + 1) % len(p)]), (pi, i))
        for (a, b), (pi, i) in edges.items():
            if (b, a) not in edges:
                continue
            pj, j = edges[(b, a)]
            if pj <= pi:
                continue
            P, Qp = polys[pi], polys[pj]
            # merge: walk P from b around to a, then Q from a around to b
            ia = P.index(a)
            ib = P.index(b)
            ja = Qp.index(a)
            m = [P[(ib + k) % len(P)] for k in range(len(P))]              # b ... a
            m += [Qp[(ja + k) % len(Qp)] for k in range(1, len(Qp) - 1)]   # after a ... before b
            m = drop_collinear(m)
            if is_convex(m):
                area = abs(signed_area(m))
                if best is None or area > best[0]:
                    best = (area, pi, pj, m)
        if best:
            _, pi, pj, m = best
            polys = [p for k, p in enumerate(polys) if k not in (pi, pj)] + [m]
            changed = True
    return polys


def signed_area(p):
    return 0.5 * sum(p[i][0] * p[(i + 1) % len(p)][1] - p[(i + 1) % len(p)][0] * p[i][1] for i in range(len(p)))


def drop_collinear(p):
    out = []
    n = len(p)
    for i in range(n):
        a, b, c = p[i - 1], p[i], p[(i + 1) % n]
        if abs((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])) > 1e-9:
            out.append(b)
    return out


class WalkMesh:
    def __init__(self, pieces):
        self.polys, self.plane, self.level, self.piece = [], [], [], []
        for pc in pieces:
            for cp in convex_split(pc.poly):
                self.polys.append(np.array(cp, float))
                self.plane.append(pc.plane)
                self.level.append(pc.level)
                self.piece.append(pc.name)
        self.n = len(self.polys)
        self.links = [dict() for _ in range(self.n)]     # poly -> {edge index: [(nbr, t0, t1)]}
        self._link()

    def z(self, i, x, y):
        a, b, c = self.plane[i]
        return a * x + b * y + c

    def _link(self):
        segs = []
        for i, p in enumerate(self.polys):
            for e in range(len(p)):
                segs.append((i, e, p[e], p[(e + 1) % len(p)]))
        self.num_portals = 0
        for (i, e, a, b) in segs:
            d = b - a
            L = np.hypot(*d)
            u = d / L
            for (j, f, c, dd) in segs:
                if j == i:
                    continue
                # collinear and opposite direction?
                if abs(np.cross(u, c - a)) > 2e-3 or abs(np.cross(u, dd - a)) > 2e-3:
                    continue
                t0, t1 = sorted([np.dot(c - a, u), np.dot(dd - a, u)])
                lo, hi = max(0.0, t0), min(L, t1)
                if hi - lo < 0.02:
                    continue
                pa, pb = a + u * lo, a + u * hi
                if abs(self.z(i, *pa) - self.z(j, *pa)) > 0.02 or abs(self.z(i, *pb) - self.z(j, *pb)) > 0.02:
                    continue          # overlapping in plan, different floors
                self.links[i].setdefault(e, []).append((j, lo / L, hi / L))
                self.num_portals += 1
        self.num_portals //= 2

    def contains(self, i, p, tol=1e-6):
        q = self.polys[i]
        for e in range(len(q)):
            a, b = q[e], q[(e + 1) % len(q)]
            if (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) < -tol:
                return False
        return True

    def locate(self, p, level=None, z=None):
        best = None
        for i in range(self.n):
            if level is not None and self.level[i] != level:
                continue
            if self.contains(i, p, 1e-4):
                dz = 0 if z is None else abs(self.z(i, *p) - z)
                if best is None or dz < best[0]:
                    best = (dz, i)
        return None if best is None else best[1]

    def move(self, i, p, delta):
        """The runtime step: move p by delta inside poly i, crossing portals and sliding along
        walls. Returns (poly, new point, crossed portals, slid)."""
        p = np.array(p, float)
        rem = np.array(delta, float)
        slid = False
        crossed = 0
        for _ in range(8):
            if np.hypot(*rem) < 1e-7:
                break
            q = self.polys[i]
            # first edge the segment p -> p+rem leaves through
            tmin, emin = 1.0, -1
            for e in range(len(q)):
                a, b = q[e], q[(e + 1) % len(q)]
                ed = b - a
                nrm = np.array([ed[1], -ed[0]])            # outward (polys are CCW)
                den = np.dot(nrm, rem)
                if den <= 1e-12:
                    continue
                t = np.dot(nrm, a - p) / den
                if t < tmin:
                    tmin, emin = max(t, 0.0), e
            if emin < 0:
                p = p + rem
                break
            a, b = q[emin], q[(emin + 1) % len(q)]
            hit = p + rem * tmin
            L = np.hypot(*(b - a))
            s = np.dot(hit - a, b - a) / (L * L)
            nxt = None
            for (j, s0, s1) in self.links[i].get(emin, []):
                if s0 - 1e-6 <= s <= s1 + 1e-6:
                    nxt = j
                    break
            if nxt is not None:
                i = nxt
                p = hit
                rem = rem * (1 - tmin)
                crossed += 1
                continue
            # wall: keep the part of the motion along the edge
            p = hit
            u = (b - a) / L
            rem = u * np.dot(rem * (1 - tmin), u)
            slid = True
            # nudge inside so the next test starts from within
            nrm = np.array([u[1], -u[0]])
            p = p - nrm * 1e-6
        return i, p, crossed, slid


# ---------------------------------------------------------------- route following
def centroid(poly):
    return poly.mean(axis=0)


def portal_points(wm, i, j):
    for e, lst in wm.links[i].items():
        for (k, s0, s1) in lst:
            if k == j:
                a, b = wm.polys[i][e], wm.polys[i][(e + 1) % len(wm.polys[i])]
                return a + (b - a) * s0, a + (b - a) * s1
    return None


def astar(wm, start, goal, gp):
    def h(i):
        return np.hypot(*(centroid(wm.polys[i]) - gp))
    openq = [(h(start), 0.0, start, -1)]
    came, cost = {}, {start: 0.0}
    while openq:
        _, g, i, parent = heapq.heappop(openq)
        if i in came:
            continue
        came[i] = parent
        if i == goal:
            break
        for e, lst in wm.links[i].items():
            for (j, s0, s1) in lst:
                c = g + np.hypot(*(centroid(wm.polys[i]) - centroid(wm.polys[j])))
                if c < cost.get(j, 1e9):
                    cost[j] = c
                    heapq.heappush(openq, (c + h(j), c, j, i))
    if goal not in came:
        return None
    path = [goal]
    while came[path[-1]] != -1:
        path.append(came[path[-1]])
    return path[::-1]


def straight_ok(wm, i, p, q):
    j, r, _, slid = wm.move(i, p, np.array(q) - np.array(p))
    return (not slid) and np.hypot(*(r - q)) < 1e-4


def route_points(wm, i0, p0, i1, p1):
    path = astar(wm, i0, i1, np.array(p1))
    assert path is not None, "no path"
    pts = []
    for a, b in zip(path, path[1:]):
        pa, pb = portal_points(wm, a, b)
        # stay away from the portal's ends: aim for the middle 60%
        pts.append(((pa + pb) / 2, a))
    pts.append((np.array(p1), i1))
    return pts


# ---------------------------------------------------------------- eye height / pitch
class Eye:
    """Smoothed eye height: critically damped follow of floor height, plus optional step bob,
    and auto pitch from the slope ahead."""
    def __init__(self, z, bob=0.0):
        self.z, self.v = z, 0.0
        self.pitch = -8.0
        self.bob = bob
        self.phase = 0.0

    def update(self, floor_z, slope_ahead, moved, on_stairs, dt=DT, tau=0.10):
        w = 2.0 / tau
        x = self.z - floor_z
        acc = -w * w * x - 2 * w * self.v
        self.v += acc * dt
        self.z += self.v * dt
        b = 0.0
        if on_stairs and self.bob > 0:
            self.phase += moved / (2.6 / RISERS)       # one bob per tread
            b = self.bob * abs(math.sin(math.pi * self.phase))
        target_pitch = -8.0 + math.degrees(math.atan(slope_ahead)) * 0.6
        self.pitch += (target_pitch - self.pitch) * min(1.0, dt / 0.35)
        return self.z + EYE - b


# ---------------------------------------------------------------- main
def main():
    pieces, free, named = build_pieces()
    wm = WalkMesh(pieces)
    nverts = sum(len(p) for p in wm.polys)
    print(f"walk mesh: {len(pieces)} pieces, {wm.n} convex polys, {nverts} verts, {wm.num_portals} portals")

    # connectivity: every poly reachable from the start (through the door link)
    links = {i: set() for i in range(wm.n)}
    for i in range(wm.n):
        for lst in wm.links[i].values():
            for (j, _, _) in lst:
                links[i].add(j)
    door_polys = []
    for (name, a, b, lvl) in DOOR_LINKS:
        ia, ib = wm.locate(a, lvl), wm.locate(b, lvl)
        assert ia is not None and ib is not None, name
        links[ia].add(ib)
        links[ib].add(ia)
        door_polys.append((name, ia, ib, a, b))
    i0 = wm.locate(START[0], START[1])
    seen, stack = {i0}, [i0]
    while stack:
        k = stack.pop()
        for j in links[k]:
            if j not in seen:
                seen.add(j)
                stack.append(j)
    unreachable = [wm.piece[i] for i in range(wm.n) if i not in seen]
    print("unreachable polys:", len(unreachable), sorted(set(unreachable)))

    # ------------------------------------------------ scripted route through the house
    KEY = [  # (point, level, action)
        ((1.25, 0.75), "ground", "start: inside the front door"),
        ((1.60, 4.20), "ground", "hall"),
        ((1.10, 5.45), "ground", "foot of the stairs"),
        ((1.10, 9.20 + DEEPER), "half1", "half-landing"),
        ((3.10, 5.80), "first", "landing"),
        ((1.00, 6.80 + DEEPER), "flight first A", "up the next stair until it's blocked"),
        ((1.10, 5.40), "first", "at Scrooge's door"),
        ((1.10, 3.50), "first", "lobby"),
        ((4.50, 2.50), "first", "sitting-room"),
        ((4.40, 1.90), "first", "by the fire"),
        ((5.85, 6.20), "first", "bedroom"),
        ((5.00, 3.20), "first", "back to the sitting-room"),
        ((1.30, 1.80), "first", "lumber-room"),
    ]
    p = np.array(KEY[0][0])
    i = wm.locate(p, KEY[0][1])
    eye_smooth, eye_bob = Eye(wm.z(i, *p)), Eye(wm.z(i, *p), bob=0.0)
    trace = []
    yaw = 0.0
    t = 0.0
    frames_slid = 0
    candle_raise = 0.0
    events = []
    for (kp, lvl, label) in KEY[1:]:
        if kp == "door":
            # fade out, teleport through, fade in: half a second each way
            name, ia, ib, a, b = door_polys[0]
            assert i == ia or wm.contains(ia, p, 1e-3)
            i, p = ib, np.array(b, float)
            yaw = math.atan2(-1.0, 0.0)
            for _ in range(int(1.0 / DT)):
                t += DT
            eye_smooth.z = eye_bob.z = wm.z(i, *p)
            events.append((t, label))
            continue
        target_i = wm.locate(kp, lvl)
        pts = route_points(wm, i, p, target_i, np.array(kp))
        k = 0
        guard = 0
        while k < len(pts):
            guard += 1
            assert guard < 5000, f"stuck going to {label}"
            # look ahead: aim for the farthest route point reachable in a straight line
            far = k
            for m in range(len(pts) - 1, k, -1):
                if straight_ok(wm, i, p, pts[m][0]):
                    far = m
                    break
            aim = pts[far][0]
            d = aim - p
            dist = np.hypot(*d)
            if dist < 0.03:
                k = far + 1
                continue
            yaw_t = math.atan2(d[1], d[0])
            dy = (yaw_t - yaw + math.pi) % (2 * math.pi) - math.pi
            yaw += max(-math.radians(150) * DT, min(math.radians(150) * DT, dy))   # turn rate
            step = min(dist, SPEED * DT) * max(0.0, math.cos(dy))
            mv = np.array([math.cos(yaw), math.sin(yaw)]) * step
            i, p, crossed, slid = wm.move(i, p, mv)
            frames_slid += slid
            fz = wm.z(i, *p)
            # slope ahead: probe 0.7 m along the view with the same walk-mesh step, so the view
            # tilts before the first tread and levels off before the landing
            pj, pq, _, _ = wm.move(i, p, np.array([math.cos(yaw), math.sin(yaw)]) * 0.7)
            dist_p = max(0.2, np.hypot(*(pq - p)))
            slope = (wm.z(pj, *pq) - fz) / dist_p
            on_st = wm.level[i].startswith("flight")
            # C button: raise the candle on the stairs and in the lumber-room (scripted here)
            want = 1.0 if (on_st or label == "lumber-room") else 0.0
            candle_raise += max(-DT / 0.25, min(DT / 0.25, want - candle_raise))
            ez = eye_smooth.update(fz, slope, step, on_st)
            ebz = eye_bob.update(fz, slope, step, on_st)
            ease = candle_raise * candle_raise * (3 - 2 * candle_raise)
            ch = CANDLE_LOW + (CANDLE_HIGH - CANDLE_LOW) * ease
            trace.append(dict(t=t, x=p[0], y=p[1], floor=fz, eye=ez, eye_bob=ebz, pitch=eye_smooth.pitch,
                              poly=i, level=wm.level[i], candle=eye_smooth.z + ch, raise_=ease,
                              cell=cell_of(p[0], p[1], fz + 1.0)))
            t += DT
        events.append((t, label))
    print(f"route: {t:.1f} s walking, {len(trace)} frames, slid on {frames_slid} frames")

    # ------------------------------------------------ fuzz walk: random driving for a long time
    # The check is exact: the player's circle (radius R) must stay inside the house footprint of
    # its level (rooms, thresholds, the flight it is on) and clear of every furniture hull.
    house, furn = {}, {}
    for k in FLAT:
        house[k] = unary_union([free[k]] + [box(f[1], min(f[3], f[4]), f[2], max(f[3], f[4]))
                                            for f in FLIGHTS if k in (f[5], f[6])])
        furn[k] = unary_union([h for (_, h) in named[k]]) if named[k] else Polygon()
    for f in FLIGHTS:
        # a flight's ends meet its landings, so its circle may overlap them
        house[f"flight {f[0]}"] = unary_union([box(f[1], min(f[3], f[4]), f[2], max(f[3], f[4])),
                                               house.get(f[5], Polygon()), house.get(f[6], Polygon())])
        furn[f"flight {f[0]}"] = Polygon()
    rng = random.Random(1)
    starts = [((1.25, 0.75), "ground"), ((1.1, 9.2), "half1"), ((3.1, 5.5), "first"), ((1.1, 3.5), "first"),
              ((4.5, 2.5), "first"), ((5.9, 6.2), "first"), ((1.0, 6.6), "flight first A"), ((1.3, 1.8), "first")]
    bad = 0
    maxdz = 0.0
    cell_time = {}
    poly_visits = set()
    N = 0
    PER = 20000
    for (sp, slv) in starts:
        p = np.array(sp, float)
        i = wm.locate(p, slv)
        yaw = rng.uniform(0, 6.28)
        fz_prev = wm.z(i, *p)
        for f in range(PER):
            N += 1
            if f % 45 == 0:
                turn = rng.uniform(-3, 3)
                fwd = rng.choice([1.0, 1.0, 1.0, 0.5, -0.6, 0.0])
                side = rng.choice([0.0, 0.0, 0.8, -0.8])
            if door_polys:
                name, ia, ib, a, b = door_polys[0]
                if i in (ia, ib) and rng.random() < 0.01:
                    i, p = (ib, np.array(b, float)) if i == ia else (ia, np.array(a, float))
                    fz_prev = wm.z(i, *p)
            yaw += turn * DT
            mv = (np.array([math.cos(yaw), math.sin(yaw)]) * fwd +
                  np.array([math.sin(yaw), -math.cos(yaw)]) * side) * SPEED * DT
            i, p, crossed, slid = wm.move(i, p, mv)
            poly_visits.add(i)
            fz = wm.z(i, *p)
            maxdz = max(maxdz, abs(fz - fz_prev))
            fz_prev = fz
            inside = wm.contains(i, p, 1e-4)
            body = Point(p).buffer(R - 0.005, 8)
            lvl = wm.level[i]
            ok = inside and house[lvl].contains(body) and not furn[lvl].intersects(body)
            if not ok:
                bad += 1
            c = cell_of(p[0], p[1], fz + 1.0)
            cell_time[c] = cell_time.get(c, 0) + 1
    print(f"fuzz: {N} frames ({N * DT / 60:.0f} min) from {len(starts)} starts, {bad} bad frames, "
          f"max floor change/frame {maxdz * 100:.1f} cm, visited {len(poly_visits)}/{wm.n} polys")

    # ------------------------------------------------ samples for the visibility pass
    eye_samples, eye_meta = [], []
    cand_samples, cand_meta = [], []
    for k in range(wm.n):
        poly = Polygon(wm.polys[k])
        x0, y0, x1, y1 = poly.bounds
        # a 0.25 m grid plus the polygon's centre, so even small polygons get their own samples
        cands = [tuple(np.array(poly.centroid.coords[0]))]
        for gx in np.arange(math.floor(x0 / 0.25) * 0.25 + 0.125, x1, 0.25):
            for gy in np.arange(math.floor(y0 / 0.25) * 0.25 + 0.125, y1, 0.25):
                cands.append((gx, gy))
        for (gx, gy) in cands:
            if wm.contains(k, (gx, gy), 0.0):
                z = wm.z(k, gx, gy)
                eye_samples.append([gx, gy, z + EYE])
                eye_meta.append(dict(poly=k, cell=cell_of(gx, gy, z + 1.0)))
    # candle positions: anywhere the flame can be, i.e. the walk area grown by the arm's reach
    reach = math.hypot(CANDLE_FWD_HIGH, CANDLE_RIGHT)
    by_level = {}
    for pc in pieces:
        by_level.setdefault(pc.level, []).append(pc)
    for lvl, pcs in by_level.items():
        area = unary_union([pc.poly for pc in pcs]).buffer(reach)
        if not lvl.startswith("flight"):
            area = area.intersection(free[lvl].buffer(-0.05))
        else:
            fl = next(f for f in FLIGHTS if f"flight {f[0]}" == lvl)
            area = area.intersection(box(fl[1] + 0.05, min(fl[3], fl[4]), fl[2] - 0.05, max(fl[3], fl[4])))
        pl = pcs[0].plane
        x0, y0, x1, y1 = area.bounds
        for gx in np.arange(math.floor(x0 / 0.5) * 0.5, x1, 0.5):
            for gy in np.arange(math.floor(y0 / 0.5) * 0.5, y1, 0.5):
                if area.contains(Point(gx, gy)):
                    z = pl[0] * gx + pl[1] * gy + pl[2]
                    for hname, h in (("low", CANDLE_LOW), ("high", CANDLE_HIGH)):
                        cand_samples.append([gx, gy, z + h])
                        cand_meta.append(dict(level=lvl, h=hname, cell=cell_of(gx, gy, z + 1.0)))
    cand_area = sum(1 for m in cand_meta if m["h"] == "low") * 0.25
    print(f"samples: {len(eye_samples)} eye (0.5 m), {len(cand_samples)} candle (0.5 m, 2 heights); "
          f"candle area {cand_area:.0f} m^2")

    json.dump({"eye_samples": eye_samples, "eye_meta": eye_meta, "cand_samples": cand_samples,
               "cand_meta": cand_meta, "candle_samples": cand_samples,
               "walk": {"polys": [p.tolist() for p in wm.polys], "plane": wm.plane, "level": wm.level,
                        "links": [{str(e): v for e, v in L.items()} for L in wm.links]},
               "stats": dict(pieces=len(pieces), polys=wm.n, verts=nverts, portals=wm.num_portals,
                             unreachable=len(unreachable), route_s=t, route_frames=len(trace),
                             route_slid=frames_slid, fuzz_frames=N, fuzz_bad=bad,
                             fuzz_maxdz_cm=maxdz * 100, fuzz_polys=len(poly_visits),
                             cand_area=cand_area)},
              open(os.path.join(BUILD, "walk.json"), "w"))
    json.dump({"trace": trace, "events": events}, open(os.path.join(BUILD, "route.json"), "w"))

    # ------------------------------------------------ plots
    plot_plan(wm, free, named, trace, door_polys)
    plot_stairs(trace, events)
    print("plots written to", DOCS)


LEVEL_COL = {"ground": "#c9b48a", "half1": "#9db8c9", "first": "#a8c99a", "half2": "#c9a0b8", "second": "#bbbbbb"}


def plot_plan(wm, free, named, trace, door_polys):
    fig, axes = plt.subplots(1, 3, figsize=(18, 9.5))
    groups = [("Ground floor + first flight", {"ground", "half1", "flight ground A"}, (0, 1.65)),
              ("Half-landing + flight up to the first floor", {"half1", "flight ground B"}, (1.65, 3.3)),
              ("First floor (Scrooge's chambers)", {"first", "flight first A", "half2", "flight first B",
                                                    "second"}, (3.3, 7.0))]
    for ax, (title, lv, zr) in zip(axes, groups):
        ax.set_title(title)
        ax.set_aspect("equal")
        ax.set_xlim(-0.2, 8.2)
        ax.set_ylim(-0.2, 10.2)
        for k, rects in FLAT.items():
            if k in lv:
                for r in rects:
                    ax.add_patch(plt.Rectangle((r[0], r[1]), r[2] - r[0], r[3] - r[1], fc="#f4f1ea", ec="#999", lw=0.5))
                for (nm, hull) in named[k]:
                    xs, ys = hull.exterior.xy
                    ax.fill(xs, ys, fc="#8a6d5a", alpha=0.6, ec="#5a3d2a")
        for i in range(wm.n):
            if wm.level[i] not in lv:
                continue
            q = wm.polys[i]
            col = LEVEL_COL.get(wm.level[i], "#e6c86e")
            ax.fill(q[:, 0], q[:, 1], fc=col, ec="#333", lw=0.6, alpha=0.85)
            for e, lst in wm.links[i].items():
                a, b = q[e], q[(e + 1) % len(q)]
                for (j, s0, s1) in lst:
                    pa, pb = a + (b - a) * s0, a + (b - a) * s1
                    cross = wm.level[j] != wm.level[i]
                    ax.plot([pa[0], pb[0]], [pa[1], pb[1]], color="#d22" if cross else "#2a6", lw=2.2 if cross else 0.8)
        for (name, ia, ib, a, b) in door_polys:
            if wm.level[ia] in lv:
                ax.annotate("", b, a, arrowprops=dict(arrowstyle="<->", color="#a0f", lw=2))
                ax.text(a[0] + 0.1, (a[1] + b[1]) / 2, "door link\n(fade)", color="#a0f", fontsize=8)
        tr = [s for s in trace if zr[0] - 0.01 <= s["floor"] <= zr[1] + 0.01 and s["level"] in lv]
        if tr:
            ax.plot([s["x"] for s in tr], [s["y"] for s in tr], ".", color="#1a3fa0", ms=1.2)
    from matplotlib.lines import Line2D
    axes[0].legend(handles=[Line2D([], [], color="#2a6", lw=1, label="portal (same level)"),
                            Line2D([], [], color="#d22", lw=2.2, label="stair joint (height changes)"),
                            Line2D([], [], color="#1a3fa0", marker=".", lw=0, label="scripted route"),
                            plt.Rectangle((0, 0), 1, 1, fc="#8a6d5a", alpha=0.6, label="furniture (from the map)")],
                   loc="lower right", fontsize=8)
    fig.suptitle(f"Walk mesh: {wm.n} convex polygons, shrunk by the player radius ({R} m). "
                 "Flights are ramps; floors overlap in plan but only join at the stair ends.")
    fig.tight_layout()
    fig.savefig(os.path.join(DOCS, "walkmesh_plan.png"), dpi=110)
    plt.close(fig)


def plot_stairs(trace, events):
    # the stretch from the foot of the stairs to the landing
    t0 = next(s["t"] for s in trace if s["level"] == "flight ground A") - 1.0
    t1 = next(s["t"] for s in trace if s["level"] == "first" and s["t"] > t0 + 3) + 1.5
    tr = [s for s in trace if t0 <= s["t"] <= t1]
    ts = np.array([s["t"] for s in tr]) - t0
    fl = np.array([s["floor"] for s in tr])
    # real tread heights under the player (what a stepped camera would do)
    stepped = []
    for s in tr:
        if s["level"].startswith("flight"):
            frac = None
            for (name, x0, x1, yb, yt, lb, lt) in FLIGHTS:
                if s["level"] == f"flight {name}":
                    frac = (s["y"] - yb) / (yt - yb)
                    zb, zt = FLOOR_LEVELS[lb], FLOOR_LEVELS[lt]
            k = min(RISERS, max(0, math.ceil(frac * RISERS - 1e-9)))
            stepped.append(zb + (zt - zb) * k / RISERS)
        else:
            stepped.append(s["floor"])
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(12, 8), sharex=True, gridspec_kw=dict(height_ratios=[3, 1.3]))
    a1.plot(ts, np.array(stepped) + EYE, color="#bbb", lw=1, label="eye on the real treads (stepped)")
    a1.plot(ts, fl + EYE, color="#888", lw=1, ls="--", label="eye on the ramp (raw)")
    a1.plot(ts, [s["eye"] for s in tr], color="#1a3fa0", lw=1.8, label="smoothed eye (proposal)")
    a1.plot(ts, [s["candle"] for s in tr], color="#e0a000", lw=1.4, label="candle flame (raised with C on the stairs)")
    a1.set_ylabel("height (m)")
    a1.legend(fontsize=8, loc="upper left")
    a1.set_title("Climbing from the hall to the first-floor landing (scripted route, 30 fps)")
    a2.plot(ts, [s["pitch"] for s in tr], color="#2a6", lw=1.5)
    a2.axhline(-8, color="#999", lw=0.6, ls=":")
    a2.set_ylabel("view pitch (deg)")
    a2.set_xlabel("time (s)")
    a2.set_title("Auto pitch: looks up the flight going up, levels off on the landings (turning at the half-landing)", fontsize=9)
    fig.tight_layout()
    fig.savefig(os.path.join(DOCS, "stairs_profile.png"), dpi=110)
    plt.close(fig)


if __name__ == "__main__":
    main()
