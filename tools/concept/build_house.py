"""Concept model of Scrooge's house (SketchUp-level), built headless in Blender.

    blender --background --python tools/concept/build_house.py -- <output_dir>

Writes scrooges_house.blend, scrooges_house.fbx and preview PNGs. Layout follows
docs/research/scrooges-house.md: a c.1670-1730 City merchant's house let as offices, with a
wine-merchant's cellar, a very wide open-well staircase, and Scrooge's chambers on the first floor.

Axes: x across the front (0..W), y from front (0) to back (D), z up. Metres.
"""
import math
import os
import sys

import bpy

OUT = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else os.getcwd()
os.makedirs(OUT, exist_ok=True)

W, D = 8.0, 10.0               # footprint
EXT = 0.45                     # brick outer wall
INT = 0.15                     # partitions
SLAB = 0.25                    # floor thickness
LEVELS = {                     # floor level (top of slab)
    "cellar": -2.6, "ground": 0.0, "first": 3.3, "second": 6.8, "third": 9.9, "roof": 12.6,
}
STAIR = dict(x0=0.0, x1=4.0, y0=5.5, y1=10.0)   # stair hall
LANDING_Y = 6.4                                  # floor landings run y0..LANDING_Y
HALF_LANDING_Y = 9.0                             # half landings run HALF_LANDING_Y..y1

# ------------------------------------------------------------------ scene setup
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.unit_settings.system = "METRIC"

COLLS = {}


def coll(name, parent=None):
    if name not in COLLS:
        c = bpy.data.collections.new(name)
        (parent or scene.collection).children.link(c) if parent is None else parent.children.link(c)
        COLLS[name] = c
    return COLLS[name]


MATS = {}


def mat(name, rgb, alpha=1.0):
    if name in MATS:
        return MATS[name]
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    bsdf = m.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (*rgb, 1.0)
        bsdf.inputs["Alpha"].default_value = alpha
        bsdf.inputs["Roughness"].default_value = 0.8
    m.diffuse_color = (*rgb, alpha)
    if alpha < 1.0:
        if hasattr(m, "surface_render_method"):
            m.surface_render_method = "BLENDED"
        if hasattr(m, "blend_method"):
            try:
                m.blend_method = "BLEND"
            except TypeError:
                pass
        if hasattr(m, "use_backface_culling"):
            m.use_backface_culling = False
    MATS[name] = m
    return m


M = dict(
    brick_shell=mat("Brick (outer, see-through)", (0.45, 0.16, 0.10), 0.18),
    roof=mat("Roof slate (see-through)", (0.18, 0.19, 0.22), 0.18),
    slab=mat("Floor boards", (0.36, 0.24, 0.14)),
    slab_ghost=mat("Floor (other storeys, see-through)", (0.36, 0.24, 0.14), 0.30),
    partition=mat("Panelled partition", (0.40, 0.33, 0.22)),
    partition_ghost=mat("Partition (offices, see-through)", (0.40, 0.33, 0.22), 0.22),
    stair=mat("Stair timber", (0.30, 0.18, 0.09)),
    stone=mat("Stone", (0.62, 0.60, 0.56)),
    tiles=mat("Dutch tiles (blue on white)", (0.55, 0.62, 0.80)),
    iron=mat("Iron", (0.08, 0.08, 0.09)),
    glass=mat("Glass", (0.55, 0.70, 0.80), 0.35),
    door=mat("Door (heavy)", (0.18, 0.10, 0.06)),
    fabric_red=mat("Fabric red", (0.45, 0.10, 0.08)),
    fabric_green=mat("Bed curtains", (0.15, 0.26, 0.18)),
    wood=mat("Furniture wood", (0.28, 0.16, 0.08)),
    cask=mat("Casks", (0.42, 0.26, 0.12)),
    brass=mat("Brass", (0.75, 0.58, 0.22)),
    candle=mat("Tallow", (0.95, 0.90, 0.75)),
    cellar=mat("Cellar brick", (0.30, 0.20, 0.15)),
    figure=mat("Scale figure", (0.85, 0.85, 0.85)),
    label=mat("Label", (1.0, 0.92, 0.55)),
)


def box(name, x0, y0, z0, x1, y1, z1, material, collection):
    x0, x1 = min(x0, x1), max(x0, x1)
    y0, y1 = min(y0, y1), max(y0, y1)
    z0, z1 = min(z0, z1), max(z0, z1)
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
         (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    f = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    me = bpy.data.meshes.new(name)
    me.from_pydata(v, [], f)
    me.materials.append(material)
    ob = bpy.data.objects.new(name, me)
    collection.objects.link(ob)
    return ob


def cylinder(name, x, y, z, r, h, material, collection, axis="z", segments=16):
    bpy.ops.mesh.primitive_cylinder_add(vertices=segments, radius=r, depth=h, location=(x, y, z))
    ob = bpy.context.active_object
    ob.name = name
    if axis == "x":
        ob.rotation_euler = (0, math.pi / 2, 0)
    elif axis == "y":
        ob.rotation_euler = (math.pi / 2, 0, 0)
    ob.data.materials.append(material)
    for c in ob.users_collection:
        c.objects.unlink(ob)
    collection.objects.link(ob)
    return ob


def label(text, x, y, z, size, collection, rot_z=0.0):
    cu = bpy.data.curves.new(text, type="FONT")
    cu.body = text
    cu.size = size
    cu.align_x = "CENTER"
    cu.align_y = "CENTER"
    cu.extrude = 0.005
    ob = bpy.data.objects.new("Label: " + text.replace("\n", " "), cu)
    ob.location = (x, y, z + 0.02)
    ob.rotation_euler = (0, 0, rot_z)
    ob.data.materials.append(M["label"])
    collection.objects.link(ob)
    return ob


def subtract(rect, hole):
    u0, v0, u1, v1 = rect
    h0, k0, h1, k1 = max(u0, hole[0]), max(v0, hole[1]), min(u1, hole[2]), min(v1, hole[3])
    if h1 - h0 <= 1e-6 or k1 - k0 <= 1e-6:
        return [rect]
    out = []
    if k0 > v0: out.append((u0, v0, u1, k0))
    if v1 > k1: out.append((u0, k1, u1, v1))
    if h0 > u0: out.append((u0, k0, h0, k1))
    if u1 > h1: out.append((h1, k0, u1, k1))
    return out


def wall(name, axis, at, u0, u1, z0, z1, thick, material, collection, openings=()):
    """A wall along x (axis='x', at=y) or along y (axis='y', at=x), with rectangular
    openings given as (u0, u1, z0, z1)."""
    rects = [(u0, z0, u1, z1)]
    for (a, b, c, d) in openings:
        rects = [r for rr in rects for r in subtract(rr, (a, c, b, d))]
    t0, t1 = at - thick / 2, at + thick / 2
    for i, (a, c, b, d) in enumerate(rects):
        if axis == "x":
            box(f"{name} {i}", a, t0, c, b, t1, d, material, collection)
        else:
            box(f"{name} {i}", t0, a, c, t1, b, d, material, collection)


def sash(name, axis, at, u0, u1, z0, z1, collection, outer=True):
    """Glass pane plus a simple frame and meeting rail in an opening."""
    t = 0.04
    if axis == "x":
        box(name + " glass", u0, at - 0.01, z0, u1, at + 0.01, z1, M["glass"], collection)
        for zz in (z0, (z0 + z1) / 2, z1 - t):
            box(name + " rail", u0, at - 0.03, zz, u1, at + 0.03, zz + t, M["wood"], collection)
        for uu in (u0, (u0 + u1) / 2 - t / 2, u1 - t):
            box(name + " bar", uu, at - 0.03, z0, uu + t, at + 0.03, z1, M["wood"], collection)
    else:
        box(name + " glass", at - 0.01, u0, z0, at + 0.01, u1, z1, M["glass"], collection)
        for zz in (z0, (z0 + z1) / 2, z1 - t):
            box(name + " rail", at - 0.03, u0, zz, at + 0.03, u1, zz + t, M["wood"], collection)


# ------------------------------------------------------------------ collections
C_SHELL = coll("Outer shell, ground + first (see-through)")
C_SHELL_UP = coll("Outer shell, upper storeys (see-through)")
C_ROOF = coll("Roof (see-through)")
C_CELLAR = coll("Cellar: wine merchant")
C_GROUND = coll("Ground floor: hall + offices")
C_STAIR = coll("Staircase")
C_FIRST = coll("First floor: Scrooge's chambers")
C_FURN = coll("Scrooge's furniture")
C_UPPER = coll("Upper floors: offices + garret (see-through)")
C_LABELS = coll("Labels")

# ------------------------------------------------------------------ outer shell
BAYS = [1.2, 3.07, 4.93, 6.8]           # window centres across the front
WIN_W = 1.0


def front_openings(level):
    z = LEVELS[level]
    if level == "ground":
        ops = [(BAYS[0] - 0.55, BAYS[0] + 0.55, z, z + 2.7)]          # front door
        ops += [(b - WIN_W / 2, b + WIN_W / 2, z + 0.9, z + 2.8) for b in BAYS[1:]]
    elif level == "first":
        ops = [(b - WIN_W / 2, b + WIN_W / 2, z + 0.7, z + 3.0) for b in BAYS]   # tall principal floor
    elif level == "second":
        ops = [(b - WIN_W / 2, b + WIN_W / 2, z + 0.8, z + 2.6) for b in BAYS]
    else:
        ops = [(b - WIN_W / 2, b + WIN_W / 2, z + 0.8, z + 2.2) for b in BAYS]
    return ops


storeys = ["ground", "first", "second", "third"]
nxt = {"ground": "first", "first": "second", "second": "third", "third": "roof"}
for lv in storeys:
    z0, z1 = LEVELS[lv], LEVELS[nxt[lv]]
    ops = front_openings(lv)
    C_SHELL_LV = C_SHELL if lv in ("ground", "first") else C_SHELL_UP
    wall(f"Front wall {lv}", "x", 0.0, 0.0, W, z0, z1, EXT, M["brick_shell"], C_SHELL_LV, ops)
    for i, (a, b, c, d) in enumerate(ops):
        if lv == "ground" and i == 0:
            continue
        sash(f"Front sash {lv} {i}", "x", 0.0, a, b, c, d, C_SHELL_LV)
    back_ops = [(5.5, 6.5, z0 + 0.8, z0 + 2.6), (1.5, 2.5, z0 + 1.2, z0 + 2.8)]   # bedroom + stair window
    wall(f"Back wall {lv}", "x", D, 0.0, W, z0, z1, EXT, M["brick_shell"], C_SHELL_LV, back_ops)
    for i, (a, b, c, d) in enumerate(back_ops):
        sash(f"Back sash {lv} {i}", "x", D, a, b, c, d, C_SHELL_LV)
    wall(f"Left party wall {lv}", "y", 0.0, 0.0, D, z0, z1, EXT, M["brick_shell"], C_SHELL_LV)
    wall(f"Right party wall {lv}", "y", W, 0.0, D, z0, z1, EXT, M["brick_shell"], C_SHELL_LV)

# parapet + pitched roof (ridge parallel to the front)
zr = LEVELS["roof"]
box("Parapet", 0, -EXT / 2, zr, W, EXT / 2, zr + 0.9, M["brick_shell"], C_ROOF)
box("Roof leads", 0, 0, zr - 0.05, W, D, zr, M["roof"], C_ROOF)
for i, (ya, yb) in enumerate(((0.6, D / 2), (D - 0.2, D / 2))):
    me = bpy.data.meshes.new(f"Roof slope {i}")
    ridge = zr + 2.6
    v = [(0, ya, zr), (W, ya, zr), (W, yb, ridge), (0, yb, ridge)]
    me.from_pydata(v, [], [(0, 1, 2, 3)])
    me.materials.append(M["roof"])
    ob = bpy.data.objects.new(f"Roof slope {i}", me)
    C_ROOF.objects.link(ob)
box("Chimney stack (right)", W - 0.9, 2.0, zr, W, 3.6, zr + 4.0, M["brick_shell"], C_ROOF)

# ------------------------------------------------------------------ floors
def floor_slab(lv, material, collection, holes=()):
    z = LEVELS[lv]
    rects = [(0.0, 0.0, W, D)]
    for h in holes:
        rects = [r for rr in rects for r in subtract(rr, h)]
    for i, (x0, y0, x1, y1) in enumerate(rects):
        box(f"Floor {lv} {i}", x0, y0, z - SLAB, x1, y1, z, material, collection)


well = (STAIR["x0"], LANDING_Y, STAIR["x1"], HALF_LANDING_Y)     # stair opening in each floor
floor_slab("cellar", M["cellar"], C_CELLAR)
floor_slab("ground", M["slab"], C_GROUND)
floor_slab("first", M["slab"], C_FIRST, holes=[well])
floor_slab("second", M["slab_ghost"], C_UPPER, holes=[well])
floor_slab("third", M["slab_ghost"], C_UPPER, holes=[well])

# ------------------------------------------------------------------ cellar
zc = LEVELS["cellar"]
for x in (0.0, W):
    box("Cellar wall", x - EXT / 2, 0, zc, x + EXT / 2, D, 0, M["cellar"], C_CELLAR)
for y in (0.0, D):
    box("Cellar wall", 0, y - EXT / 2, zc, W, y + EXT / 2, 0, M["cellar"], C_CELLAR)
for row, y in enumerate((1.2, 2.6, 4.0, 7.0, 8.4)):
    for k in range(5):
        cylinder(f"Cask {row}-{k}", 4.6 + k * 0.72, y, zc + 0.42, 0.38, 1.0, M["cask"], C_CELLAR, axis="y")
box("Cellar steps (down from hall)", 0.3, 4.2, zc, 1.4, 5.4, 0.0, M["stone"], C_CELLAR)
box("Cellar flaps (to street)", 5.5, -0.3, -0.05, 6.8, 0.25, 0.02, M["iron"], C_CELLAR)

# ------------------------------------------------------------------ ground floor
zg, zg1 = LEVELS["ground"], LEVELS["first"]
wall("Hall wall", "y", 3.0, 0.0, STAIR["y0"], zg, zg1, INT, M["partition"], C_GROUND,
     openings=[(3.6, 4.6, zg, zg + 2.2)])                                   # office door
wall("Stair hall wall", "x", STAIR["y0"], 3.0, W, zg, zg1, INT, M["partition"], C_GROUND)
wall("Stair hall side", "y", STAIR["x1"], STAIR["y0"], D, zg, zg1, INT, M["partition"], C_GROUND,
     openings=[(7.0, 8.0, zg, zg + 2.2)])
box("Front door (with the knocker)", BAYS[0] - 0.55, -0.12, zg, BAYS[0] + 0.55, -0.04, zg + 2.7,
    M["door"], C_GROUND)
cylinder("Knocker (very large)", BAYS[0], -0.17, zg + 1.5, 0.16, 0.05, M["brass"], C_GROUND, axis="y")
box("Doorcase pediment", BAYS[0] - 0.8, -0.35, zg + 2.75, BAYS[0] + 0.8, -0.1, zg + 3.05, M["stone"], C_GROUND)
box("Cellar door", 1.45, 4.3, zg, 1.5, 5.3, zg + 2.0, M["door"], C_GROUND)

# ------------------------------------------------------------------ staircase (every storey)
RISE_HALF = None


def flight(name, x0, x1, y_bottom, y_top, z_bottom, z_top, steps, collection):
    for s in range(steps):
        t0 = s / steps
        t1 = (s + 1) / steps
        ya = y_bottom + (y_top - y_bottom) * t0
        yb = y_bottom + (y_top - y_bottom) * t1
        z = z_bottom + (z_top - z_bottom) * t1
        box(f"{name} step {s}", x0, ya, z_bottom, x1, yb, z, M["stair"], collection)
    # balusters + handrail on the well side
    well_x = x1 if x0 < 2.0 else x0
    for s in range(steps):
        t = (s + 0.5) / steps
        y = y_bottom + (y_top - y_bottom) * t
        z = z_bottom + (z_top - z_bottom) * (s + 1) / steps
        box(f"{name} baluster {s}", well_x - 0.02, y - 0.02, z, well_x + 0.02, y + 0.02, z + 0.9,
            M["stair"], collection)
    me = bpy.data.meshes.new(name + " handrail")
    za, zb = z_bottom + 0.9 + (z_top - z_bottom) / steps, z_top + 0.9
    v = [(well_x - 0.04, y_bottom, za), (well_x + 0.04, y_bottom, za),
         (well_x + 0.04, y_top, zb), (well_x - 0.04, y_top, zb)]
    me.from_pydata(v, [], [(0, 1, 2, 3)])
    me.materials.append(M["stair"])
    ob = bpy.data.objects.new(name + " handrail", me)
    collection.objects.link(ob)


chain = [("cellar", "ground"), ("ground", "first"), ("first", "second"), ("second", "third")]
for lo, hi in chain:
    if lo == "cellar":
        continue   # the cellar is reached by its own steps from the hall
    za, zb = LEVELS[lo], LEVELS[hi]
    zm = (za + zb) / 2
    c = C_STAIR if lo in ("ground", "first") else C_UPPER
    flight(f"Flight {lo}A", 0.1, 1.95, LANDING_Y, HALF_LANDING_Y, za, zm, 10, c)
    box(f"Half landing {lo}", 0.0, HALF_LANDING_Y, zm - 0.2, STAIR["x1"], D, zm, M["stair"], c)
    flight(f"Flight {lo}B", 2.05, 3.9, HALF_LANDING_Y, LANDING_Y, zm, zb, 10, c)

# ------------------------------------------------------------------ first floor: Scrooge's chambers
z1, z2 = LEVELS["first"], LEVELS["second"]
DOOR_H = 2.3
# landing/stair-hall front wall, with Scrooge's heavy door into his lobby
wall("Landing wall", "x", STAIR["y0"], 0.0, 4.0, z1, z2, INT, M["partition"], C_FIRST,
     openings=[(0.8, 1.9, z1, z1 + DOOR_H)])
box("Scrooge's heavy door (double-locked)", 0.8, STAIR["y0"] - 0.06, z1, 1.9, STAIR["y0"] + 0.06,
    z1 + DOOR_H, M["door"], C_FIRST)
wall("Stair hall side wall", "y", STAIR["x1"], STAIR["y0"], D, z1, z2, INT, M["partition"], C_FIRST)
# lobby / lumber-room / sitting-room partitions
wall("Lumber-room wall", "x", 3.0, 0.0, 2.5, z1, z2, INT, M["partition"], C_FIRST,
     openings=[(0.9, 1.7, z1, z1 + 2.1)])
wall("Sitting-room west wall", "y", 2.5, 0.0, STAIR["y0"], z1, z2, INT, M["partition"], C_FIRST,
     openings=[(4.0, 5.0, z1, z1 + DOOR_H)])
wall("Sitting-room back wall", "x", STAIR["y0"], 4.0, W, z1, z2, INT, M["partition"], C_FIRST,
     openings=[(5.0, 5.9, z1, z1 + DOOR_H)])
box("Bedroom closet", 6.9, 8.6, z1, W - 0.25, D - 0.25, z1 + 2.4, M["wood"], C_FIRST)

# sitting-room fireplace on the right-hand party wall
fx, fy = W - 0.23, 2.75
box("Chimney breast", fx - 0.55, fy - 1.0, z1, fx, fy + 1.0, z2, M["partition"], C_FIRST)
box("Fireplace surround (stone)", fx - 0.62, fy - 0.85, z1, fx - 0.55, fy + 0.85, z1 + 1.35, M["stone"], C_FIRST)
box("Fire opening (dark)", fx - 0.63, fy - 0.5, z1, fx - 0.2, fy + 0.5, z1 + 1.0, M["iron"], C_FIRST)
for side in (-1, 1):   # tiled cheeks, the Dutch Scripture tiles
    box(f"Dutch tiles cheek {side}", fx - 0.62, fy + side * 0.5 - (0.12 if side > 0 else 0),
        z1, fx - 0.2, fy + side * 0.5 + (0 if side > 0 else 0.12), z1 + 1.0, M["tiles"], C_FIRST)
box("Dutch tiles (back)", fx - 0.22, fy - 0.5, z1, fx - 0.2, fy + 0.5, z1 + 1.0, M["tiles"], C_FIRST)
box("Hearth stone", fx - 1.1, fy - 0.9, z1, fx - 0.55, fy + 0.9, z1 + 0.04, M["stone"], C_FIRST)
box("Hob grate", fx - 0.55, fy - 0.42, z1 + 0.2, fx - 0.3, fy + 0.42, z1 + 0.55, M["iron"], C_FIRST)
cylinder("Saucepan of gruel (on the hob)", fx - 0.45, fy + 0.3, z1 + 0.62, 0.08, 0.1, M["iron"], C_FURN)
box("Mantel shelf", fx - 0.7, fy - 0.95, z1 + 1.35, fx - 0.55, fy + 0.95, z1 + 1.42, M["stone"], C_FIRST)

# furniture
def chair(name, x, y, facing, material):
    s = 0.6
    box(name + " seat", x - s / 2, y - s / 2, z1 + 0.0, x + s / 2, y + s / 2, z1 + 0.45, material, C_FURN)
    dx, dy = {"+x": (-1, 0), "-x": (1, 0), "+y": (0, -1), "-y": (0, 1)}[facing]
    bx, by = x + dx * s / 2, y + dy * s / 2
    box(name + " back", bx - (0.06 if dx else s / 2), by - (0.06 if dy else s / 2), z1 + 0.45,
        bx + (0.06 if dx else s / 2), by + (0.06 if dy else s / 2), z1 + 1.15, material, C_FURN)


chair("Scrooge's armchair", fx - 1.6, fy - 1.0, "+x", M["fabric_red"])
chair("Chair opposite (where Marley sits)", fx - 1.6, fy + 1.1, "+x", M["wood"])
box("Table", fx - 2.6, fy - 1.6, z1, fx - 2.0, fy - 1.0, z1 + 0.72, M["wood"], C_FURN)
cylinder("Candle (tallow dip)", fx - 2.3, fy - 1.3, z1 + 0.82, 0.015, 0.2, M["candle"], C_FURN)
cylinder("Basin and spoon", fx - 2.45, fy - 1.15, z1 + 0.75, 0.07, 0.05, M["stone"], C_FURN)
box("Sofa", 2.7, 0.6, z1, 3.4, 2.6, z1 + 0.45, M["fabric_red"], C_FURN)
box("Sofa back", 2.6, 0.6, z1 + 0.45, 2.75, 2.6, z1 + 0.95, M["fabric_red"], C_FURN)
cylinder("Disused bell (wired to the garret)", W - 0.35, fy + 1.4, z2 - 0.5, 0.07, 0.1, M["brass"], C_FURN)
cylinder("Bell wire", W - 0.32, fy + 1.4, (z2 - 0.45 + LEVELS["roof"]) / 2, 0.006,
         LEVELS["roof"] - z2 + 0.45, M["iron"], C_FURN)
# bedroom
box("Four-poster bed", 4.6, 7.6, z1, 6.4, 9.7, z1 + 0.6, M["wood"], C_FURN)
for (px, py) in ((4.6, 7.6), (6.4, 7.6), (4.6, 9.7), (6.4, 9.7)):
    box("Bed post", px - 0.04, py - 0.04, z1, px + 0.04, py + 0.04, z1 + 2.2, M["wood"], C_FURN)
box("Bed canopy", 4.56, 7.56, z1 + 2.15, 6.44, 9.74, z1 + 2.25, M["fabric_green"], C_FURN)
box("Bed curtain (on rings)", 4.56, 7.56, z1 + 0.6, 4.6, 9.74, z1 + 2.15, M["fabric_green"], C_FURN)
box("Dressing-gown on its hook", 7.6, 6.0, z1 + 0.6, 7.7, 6.5, z1 + 1.9, M["fabric_red"], C_FURN)
# lumber-room
box("Old fire-guard", 0.3, 0.4, z1, 1.0, 0.45, z1 + 0.6, M["iron"], C_FURN)
cylinder("Fish-basket", 1.5, 0.6, z1 + 0.15, 0.25, 0.3, M["wood"], C_FURN)
cylinder("Fish-basket", 2.0, 0.7, z1 + 0.15, 0.22, 0.3, M["wood"], C_FURN)
box("Washing-stand on three legs", 0.4, 2.2, z1, 0.9, 2.7, z1 + 0.8, M["wood"], C_FURN)
cylinder("Poker", 1.2, 2.6, z1 + 0.4, 0.012, 0.8, M["iron"], C_FURN, axis="x")
# a person for scale, on the landing at Scrooge's door
cylinder("Scale figure (1.7 m)", 1.35, 6.0, z1 + 0.85, 0.22, 1.7, M["figure"], C_FURN)

# ------------------------------------------------------------------ upper floors (offices) + garret
for lv in ("second", "third"):
    za, zb = LEVELS[lv], LEVELS[nxt[lv]]
    wall(f"Office partition {lv}", "y", 3.0, 0.0, STAIR["y0"], za, zb, INT, M["partition_ghost"], C_UPPER,
         openings=[(4.0, 5.0, za, za + 2.2)])
    wall(f"Stair hall wall {lv}", "x", STAIR["y0"], 3.0, W, za, zb, INT, M["partition_ghost"], C_UPPER)

# ------------------------------------------------------------------ labels (lying on the floors)
L = C_LABELS
label("WINE MERCHANT'S CELLAR\n(casks)", 2.5, 2.0, LEVELS["cellar"], 0.28, L)
label("HALL", 1.5, 2.5, LEVELS["ground"], 0.3, L)
label("OFFICES\n(let)", 5.5, 2.8, LEVELS["ground"], 0.3, L)
label("OFFICES", 6.0, 7.8, LEVELS["ground"], 0.3, L)
label("STAIRCASE\n'a hearse broadwise'", 2.0, 5.95, LEVELS["first"] - 3.3 + 0.01, 0.2, L)
label("SITTING-ROOM", 4.6, 3.6, LEVELS["first"], 0.3, L)
label("BEDROOM", 5.5, 6.6, LEVELS["first"], 0.26, L)
label("LUMBER-\nROOM", 1.25, 1.6, LEVELS["first"], 0.24, L)
label("LOBBY", 1.25, 4.3, LEVELS["first"], 0.22, L)
label("LANDING", 2.0, 5.95, LEVELS["first"], 0.2, L)
label("OFFICES (let)", 5.5, 2.8, LEVELS["second"], 0.3, C_UPPER)
label("OFFICES (let)", 5.5, 2.8, LEVELS["third"], 0.3, C_UPPER)
label("GARRET: old servants' room\n(the bell's other end)", 4.0, 5.0, LEVELS["roof"], 0.25, C_UPPER)

# ------------------------------------------------------------------ lights, cameras, previews
def look_at(ob, target):
    from mathutils import Vector
    d = Vector(target) - ob.location
    ob.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()


sun = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", "SUN"))
sun.data.energy = 3.0
sun.rotation_euler = (math.radians(50), math.radians(10), math.radians(-30))
scene.collection.objects.link(sun)
world = bpy.data.worlds.new("World")
world.use_nodes = True
bg = world.node_tree.nodes.get("Background")
if bg:
    bg.inputs["Color"].default_value = (0.75, 0.78, 0.82, 1)
    bg.inputs["Strength"].default_value = 0.8
scene.world = world

cams = {
    "front_left": ((-13.0, -17.0, 16.0), (4.0, 5.0, 5.5)),
    "back_right": ((21.0, 25.0, 15.0), (4.0, 5.0, 5.0)),
    "scrooge_floor": ((15.0, -8.0, 13.0), (4.3, 4.6, 3.3)),
}
cam_objs = {}
for name, (loc, target) in cams.items():
    cd = bpy.data.cameras.new(name)
    cd.lens = 32
    ob = bpy.data.objects.new("Camera " + name, cd)
    ob.location = loc
    look_at(ob, target)
    scene.collection.objects.link(ob)
    cam_objs[name] = ob

# plan view of the first floor (upper floors hidden)
cd = bpy.data.cameras.new("plan_first")
cd.type = "ORTHO"
cd.ortho_scale = 11.5
ob = bpy.data.objects.new("Camera plan_first", cd)
ob.location = (W / 2, D / 2, LEVELS["first"] + 20)
ob.rotation_euler = (0, 0, 0)
scene.collection.objects.link(ob)
cam_objs["plan_first"] = ob

scene.render.resolution_x = 1280
scene.render.resolution_y = 800
engines = [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items]
scene.render.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in engines else (
    "BLENDER_EEVEE" if "BLENDER_EEVEE" in engines else "BLENDER_WORKBENCH")
try:
    scene.eevee.taa_render_samples = 16
except Exception:
    pass
scene.view_settings.view_transform = "Standard"
scene.render.image_settings.file_format = "JPEG"
scene.render.image_settings.quality = 88

# save + export before rendering (so a render failure costs nothing)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "scrooges_house.blend"))

# FBX needs meshes: convert text labels on a copy pass
for ob in [o for o in bpy.data.objects if o.type == "FONT"]:
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = ob
    ob.select_set(True)
    bpy.ops.object.convert(target="MESH")
bpy.ops.export_scene.fbx(filepath=os.path.join(OUT, "scrooges_house.fbx"), use_selection=False,
                         object_types={"MESH", "LIGHT", "CAMERA", "EMPTY"}, apply_unit_scale=True,
                         bake_space_transform=False, axis_forward="-Z", axis_up="Y")


def set_hidden(collection, hidden):
    collection.hide_render = hidden


for name, ob in cam_objs.items():
    scene.camera = ob
    section = name in ("plan_first", "scrooge_floor")
    for c in (C_UPPER, C_ROOF, C_SHELL_UP):
        set_hidden(c, section)
    if name == "plan_first":
        scene.render.resolution_x, scene.render.resolution_y = 940, 1100
    else:
        scene.render.resolution_x, scene.render.resolution_y = 1280, 800
    scene.render.filepath = os.path.join(OUT, f"preview_{name}.jpg")
    bpy.ops.render.render(write_still=True)
for c in (C_UPPER, C_ROOF, C_SHELL_UP):
    set_hidden(c, False)
# re-save with the label meshes so the .blend matches the FBX
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "scrooges_house.blend"), compress=True)
for leftover in ("scrooges_house.blend1",):
    try:
        os.remove(os.path.join(OUT, leftover))
    except OSError:
        pass
print("DONE", scene.render.engine, OUT)
