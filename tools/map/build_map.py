"""Reference map of the scene's route through Scrooge's house, built headless in Blender.

    blender --background --factory-startup --python tools/map/build_map.py -- docs/map

Route: just inside the front door -> hall -> wide open-well staircase -> first-floor landing ->
Scrooge's heavy door -> lobby -> sitting-room (bedroom and lumber-room off it). The stair carries
on up to a second-floor landing and into darkness. Office interiors, the cellar and the outside
are not modelled (closed doors only).

Detail is deliberately higher than the game (mouldings, panelled doors, sashes, turned balusters)
but the rooms are sparsely furnished, with the props Dickens names (see
docs/research/scrooges-house.md) plus a few plausible additions.

Axes: x across the house from the left party wall, y from the front wall to the back, z up (m).
Outputs: scrooges_house_map.blend, scrooges_house_map.fbx (textures in ./textures), previews/.
"""
import math
import os
import sys

import bpy

OUT = os.path.abspath(sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else ".")
TEX = os.path.join(OUT, "textures")
PREV = os.path.join(OUT, "previews")
os.makedirs(PREV, exist_ok=True)

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene

# ------------------------------------------------------------------ levels and plan
G0, G1 = 0.0, 3.05          # ground floor: floor, ceiling
F0, F1 = 3.30, 6.50         # first floor
S0, S1 = 6.80, 9.60         # second floor (stair hall only)
HALF1, HALF2 = 1.65, 4.95   # half-landing levels
DEEPER = 0.60               # the house was made 0.6 m deeper (2026-12-08) for a usable first-floor landing
BACK = 10.0 + DEEPER        # back wall centre line
BACK_IN = BACK - 0.225      # inner face of the back wall
LAND_Y = 5.90 + DEEPER      # front edge of the stair flights (landings run 4.975..LAND_Y)
HALF_Y = 8.50 + DEEPER      # front edge of the half-landings
WELL_X0, WELL_X1 = 1.925, 2.275
BAYS = [1.20, 3.07, 4.93, 6.80]

# ------------------------------------------------------------------ collections / materials
COLL = {}


def coll(name):
    if name not in COLL:
        c = bpy.data.collections.new(name)
        scene.collection.children.link(c)
        COLL[name] = c
    return COLL[name]


MATS = {}


def mat(name, tex=None, rgb=(0.5, 0.5, 0.5), rough=0.75, scale=1.0, emit=None, alpha=1.0, metal=0.0):
    """scale: metres per texture repeat (used for world-space UVs)."""
    if name in MATS:
        return MATS[name]
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Metallic"].default_value = metal
    if tex:
        img = bpy.data.images.load(os.path.join(TEX, tex + ".png"), check_existing=True)
        node = nt.nodes.new("ShaderNodeTexImage")
        node.image = img
        node.location = (-400, 200)
        nt.links.new(node.outputs["Color"], bsdf.inputs["Base Color"])
    else:
        bsdf.inputs["Base Color"].default_value = (*rgb, 1)
    if emit:
        bsdf.inputs["Emission Color"].default_value = (*emit[0], 1)
        bsdf.inputs["Emission Strength"].default_value = emit[1]
    if alpha < 1:
        bsdf.inputs["Alpha"].default_value = alpha
        if hasattr(m, "surface_render_method"):
            m.surface_render_method = "BLENDED"
    m.diffuse_color = (*rgb, alpha)
    m["uv_scale"] = scale
    MATS[name] = m
    return m


M = dict(
    wp_sitting=mat("Wallpaper: sitting-room (green damask)", "wallpaper_sitting", scale=0.53),
    wp_hall=mat("Wallpaper: hall and stair (ochre stripe)", "wallpaper_hall", scale=0.8),   # twice the old repeat (its fine stripes shimmered)
    wp_bed=mat("Wallpaper: bedroom (verditer blue sprig)", "wallpaper_bedroom", scale=0.53),
    lime=mat("Limewash (lumber-room, red-ochre)", "limewash_plaster", scale=1.4),
    ceiling=mat("Ceiling plaster (smoke-stained)", "ceiling_plaster", scale=1.6),
    boards=mat("Floorboards (deal)", "floorboards", scale=1.3),
    flags=mat("Stone flags (hall)", "stone_flags", scale=1.4),
    panel=mat("Painted panelling / joinery (drab)", "panelling_paint", scale=1.1),
    door=mat("Door paint (dark brown)", "door_paint", scale=1.0),
    portland=mat("Portland stone", "portland_stone", scale=0.8),
    mahog=mat("Mahogany (handrail)", "mahogany", rough=0.4, scale=0.6),
    oak=mat("Oak (stair treads)", "oak_tread", rough=0.5, scale=0.9),
    tiles=mat("Delft tiles (Scripture)", "delft_tiles", rough=0.25, scale=0.39),
    oxblood=mat("Fabric: oxblood (chairs)", "fabric_oxblood", scale=0.5),
    greenwool=mat("Fabric: dark blue wool (bed hangings)", "fabric_green_wool", scale=0.6),
    charcoal=mat("Wool: charcoal (coat, sofa)", "wool_charcoal", scale=0.5),
    structure=mat("Wall structure (brick/plaster core)", rgb=(0.32, 0.28, 0.25), rough=0.9),
    iron=mat("Iron (blackened)", rgb=(0.04, 0.04, 0.045), rough=0.6, metal=0.6),
    brass=mat("Brass", rgb=(0.72, 0.52, 0.22), rough=0.35, metal=1.0),
    glass=mat("Window glass (night)", rgb=(0.03, 0.04, 0.07), rough=0.05, alpha=0.6),
    night=mat("Night beyond the window", rgb=(0.005, 0.007, 0.015), rough=1.0),
    tallow=mat("Tallow", rgb=(0.86, 0.80, 0.62), rough=0.6),
    coal=mat("Coal", rgb=(0.02, 0.02, 0.02), rough=0.9),
    ember=mat("Embers (low fire)", rgb=(0.3, 0.06, 0.0), emit=((1.0, 0.35, 0.08), 6.0)),
    flesh_bread=mat("Bread crust", rgb=(0.55, 0.35, 0.15), rough=0.8),
    cheese=mat("Cheese", rgb=(0.85, 0.72, 0.38), rough=0.6),
    pewter=mat("Pewter / basin", rgb=(0.55, 0.55, 0.52), rough=0.4, metal=0.8),
    leather=mat("Old leather (shoes, ledger)", rgb=(0.18, 0.10, 0.06), rough=0.7),
    wicker=mat("Wicker (fish-baskets)", "wicker", scale=0.3, rough=0.9),
    # the edges of the doors' raised stiles and rails: plain and darker (flat colour in the game)
    door_boards=mat("Door paint (raised boards)", rgb=(0.07, 0.048, 0.036), rough=0.6),
    feather=mat("Quill feather", rgb=(0.85, 0.83, 0.78), rough=0.7),
    ink=mat("Ink pot (black glaze)", rgb=(0.02, 0.02, 0.03), rough=0.2),
    gown=mat("Dressing-gown (sprite)", "dressing_gown", scale=1.0),
    portrait=mat("Portrait of Marley (sprite)", "portrait_marley", scale=1.0),
    belle=mat("Portrait of Belle (sprite)", "portrait_belle", scale=1.0),
    # posters: flat pictures fixed in place (tools/map/make_props.py)
    **{f"prop_{n}": mat(f"{t} (sprite)", f"prop_{n}", scale=1.0) for n, t in (
        ("spoon", "Spoon"), ("slippers", "Slippers"), ("shoe", "Old shoe"), ("key", "Big key"),
        ("watch", "Repeater watch"), ("poker", "Poker"), ("bell", "Bell on its spring"),
        ("nightcap_top", "Nightcap (crown)"), ("nightcap_tail", "Nightcap (tail)"), ("towel", "Towel"),
        ("closet_door", "Closet door"), ("shutters", "Shutters (closed)"), ("sign", "Brass plate"))},
    label=mat("Label", rgb=(1.0, 0.85, 0.3), emit=((1.0, 0.85, 0.3), 2.0)),
)

# sprites: a picture with transparency round it, drawn on one plane (the game skips its clear texels)
for _m in [M["gown"], M["portrait"], M["belle"]] + [v for k, v in M.items() if k.startswith("prop_")]:
    _m["sprite"] = 1
    _nt = _m.node_tree
    _img = next(nd for nd in _nt.nodes if nd.type == "TEX_IMAGE")
    _nt.links.new(_img.outputs["Alpha"], _nt.nodes.get("Principled BSDF").inputs["Alpha"])
    if hasattr(_m, "surface_render_method"):
        _m.surface_render_method = "DITHERED"

# ------------------------------------------------------------------ mesh helpers (world coords)


def finish_mesh(name, verts, faces, material, collection):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.update(calc_edges=True)
    me.materials.append(material)
    s = float(material.get("uv_scale", 1.0))
    uv = me.uv_layers.new(name="UVMap")
    for poly in me.polygons:
        n = poly.normal
        ax = max(range(3), key=lambda i: abs(n[i]))
        a, b = [(1, 2), (0, 2), (0, 1)][ax]
        for li in poly.loop_indices:
            co = me.vertices[me.loops[li].vertex_index].co
            uv.data[li].uv = (co[a] / s, co[b] / s)
    ob = bpy.data.objects.new(name, me)
    collection.objects.link(ob)
    return ob


def quad_mesh(name, quads, material, collection, xf=None):
    """A mesh of quads, each wound anticlockwise seen from the side it faces (local coords). If
    xf mirrors, the winding is reversed so the faces still point the right way."""
    flip = False
    if xf:
        o = xf((0, 0, 0))
        ex, ey, ez = [[a - b for a, b in zip(xf(e), o)] for e in ((1, 0, 0), (0, 1, 0), (0, 0, 1))]
        det = (ex[0] * (ey[1] * ez[2] - ey[2] * ez[1]) - ex[1] * (ey[0] * ez[2] - ey[2] * ez[0])
               + ex[2] * (ey[0] * ez[1] - ey[1] * ez[0]))
        flip = det < 0
    verts, faces = [], []
    for q in quads:
        k = len(verts)
        verts += [xf(p) if xf else p for p in q]
        faces.append((k, k + 1, k + 2, k + 3) if not flip else (k + 3, k + 2, k + 1, k))
    return finish_mesh(name, verts, faces, material, collection)


def rect_quad(axis, at, a0, a1, b0, b1, sign):
    """An axis-aligned rectangle (plane axis = at; a, b the other two axes in x, y, z order)
    wound to face +axis (sign 1) or -axis (sign -1)."""
    def P(a, b):
        p = [0.0, 0.0, 0.0]
        i = "xyz".index(axis)
        ja, jb = [k for k in range(3) if k != i]
        p[i], p[ja], p[jb] = at, a, b
        return tuple(p)
    q = [P(a0, b0), P(a1, b0), P(a1, b1), P(a0, b1)]
    # anticlockwise about +axis for (a, b) in cyclic order; y's other axes are (x, z), which is
    # clockwise about +y, so flip for y
    pos = (sign > 0) != (axis == "y")
    return q if pos else q[::-1]


def box(name, x0, y0, z0, x1, y1, z1, material, collection, xf=None):
    x0, x1 = min(x0, x1), max(x0, x1)
    y0, y1 = min(y0, y1), max(y0, y1)
    z0, z1 = min(z0, z1), max(z0, z1)
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
         (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    if xf:
        v = [xf(p) for p in v]
    f = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    return finish_mesh(name, v, f, material, collection)


def plane(name, axis, at, u0, u1, v0, v1, normal_sign, material, collection):
    """Axis-aligned rectangle; axis 'x' means the plane x=at spanning y(u), z(v), etc."""
    if axis == "x":
        v = [(at, u0, v0), (at, u1, v0), (at, u1, v1), (at, u0, v1)]
    elif axis == "y":
        v = [(u0, at, v0), (u1, at, v0), (u1, at, v1), (u0, at, v1)]
    else:
        v = [(u0, v0, at), (u1, v0, at), (u1, v1, at), (u0, v1, at)]
    f = [(0, 1, 2, 3)]
    ob = finish_mesh(name, v, f, material, collection)
    # orient the normal the requested way
    n = ob.data.polygons[0].normal
    idx = {"x": 0, "y": 1, "z": 2}[axis]
    if (n[idx] > 0) != (normal_sign > 0):
        ob.data.polygons[0].flip()
        ob.data.update()
    return ob


def cyl(name, cx, cy, z0, z1, r, material, collection, seg=16, r1=None, xf=None, axis="z"):
    r1 = r if r1 is None else r1
    v, f = [], []
    for k in range(seg):
        a = 2 * math.pi * k / seg
        c, s = math.cos(a), math.sin(a)
        if axis == "z":
            v.append((cx + r * c, cy + r * s, z0))
            v.append((cx + r1 * c, cy + r1 * s, z1))
        elif axis == "x":   # cx=y centre, cy=z centre, z0..z1 along x
            v.append((z0, cx + r * c, cy + r * s))
            v.append((z1, cx + r1 * c, cy + r1 * s))
        else:               # axis y: cx=x centre, cy=z centre, z0..z1 along y
            v.append((cx + r * c, z0, cy + r * s))
            v.append((cx + r1 * c, z1, cy + r1 * s))
    for k in range(seg):
        a, b = 2 * k, 2 * ((k + 1) % seg)
        f.append((a, b, b + 1, a + 1))
    f.append(tuple(2 * k for k in range(seg))[::-1])
    f.append(tuple(2 * k + 1 for k in range(seg)))
    if xf:
        v = [xf(p) for p in v]
    return finish_mesh(name, v, f, material, collection)


def lathe(name, cx, cy, z0, profile, material, collection, seg=12):
    """Turned shape: profile = [(height, radius), ...] from z0 up."""
    v, f = [], []
    n = len(profile)
    for (h, r) in profile:
        for k in range(seg):
            a = 2 * math.pi * k / seg
            v.append((cx + r * math.cos(a), cy + r * math.sin(a), z0 + h))
    for i in range(n - 1):
        for k in range(seg):
            a, b = i * seg + k, i * seg + (k + 1) % seg
            f.append((a, b, b + seg, a + seg))
    f.append(tuple(range(seg))[::-1])
    f.append(tuple((n - 1) * seg + k for k in range(seg)))
    return finish_mesh(name, v, f, material, collection)


def prism(name, pts2d, axis, a0, a1, material, collection):
    """Extrude a 2D polygon (in the plane perpendicular to axis) from a0 to a1."""
    n = len(pts2d)
    v = []
    for a in (a0, a1):
        for (p, q) in pts2d:
            v.append({"x": (a, p, q), "y": (p, a, q), "z": (p, q, a)}[axis])
    f = [tuple(range(n))[::-1], tuple(range(n, 2 * n))]
    for i in range(n):
        j = (i + 1) % n
        f.append((i, j, j + n, i + n))
    return finish_mesh(name, v, f, material, collection)


def hexa(name, pts, material, collection, xf=None):
    """Any 8-cornered solid: 4 bottom corners then 4 top corners (same order as box())."""
    v = [xf(q) for q in pts] if xf else list(pts)
    f = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    return finish_mesh(name, v, f, material, collection)


def loft_square(name, cx, cy, levels, material, collection, xf=None):
    """Square-section loft: levels = [(z, dy, half_width), ...] bottom to top (cabriole legs)."""
    v, f = [], []
    for (z, dy, h) in levels:
        for (sx, sy) in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            v.append((cx + sx * h, cy + dy + sy * h, z))
    n = len(levels)
    for i in range(n - 1):
        for k in range(4):
            a, b = i * 4 + k, i * 4 + (k + 1) % 4
            f.append((a, b, b + 4, a + 4))
    f.append((3, 2, 1, 0))
    f.append(tuple((n - 1) * 4 + k for k in range(4)))
    if xf:
        v = [xf(q) for q in v]
    return finish_mesh(name, v, f, material, collection)


def sheet(name, rows, material, collection):
    """A grid surface from rows of points (each row a list of xyz), e.g. pleated curtains."""
    v = [q for row in rows for q in row]
    m = len(rows[0])
    f = []
    for i in range(len(rows) - 1):
        for j in range(m - 1):
            a = i * m + j
            f.append((a, a + 1, a + m + 1, a + m))
    return finish_mesh(name, v, f, material, collection)


def solid(name, boxes, collection, xf=None):
    """Axis-aligned boxes (x0, y0, z0, x1, y1, z1, material) merged into one closed hull: only the
    faces between the solid and the air, merged into the largest rectangles (no buried or doubled
    faces to z-fight). One mesh per material, named "<name> (solid, <material>)"; xf places it."""
    xs = sorted({round(c, 5) for b in boxes for c in (b[0], b[3])})
    ys = sorted({round(c, 5) for b in boxes for c in (b[1], b[4])})
    zs = sorted({round(c, 5) for b in boxes for c in (b[2], b[5])})
    ax = (xs, ys, zs)
    mats = []
    occ = {}
    for i in range(len(xs) - 1):
        cx = (xs[i] + xs[i + 1]) / 2
        for j in range(len(ys) - 1):
            cy = (ys[j] + ys[j + 1]) / 2
            for k in range(len(zs) - 1):
                cz = (zs[k] + zs[k + 1]) / 2
                for b in boxes:
                    if b[0] < cx < b[3] and b[1] < cy < b[4] and b[2] < cz < b[5]:
                        if b[6] not in mats:
                            mats.append(b[6])
                        occ[(i, j, k)] = mats.index(b[6])
                        break
    quads = {m: [] for m in range(len(mats))}
    names = "xyz"
    for a in range(3):
        ua, va = [t for t in range(3) if t != a]
        nu, nv = len(ax[ua]) - 1, len(ax[va]) - 1
        for p in range(len(ax[a])):
            for sg in (-1, 1):
                # face at plane p facing sg: the cell on the -sg side filled, the +sg side empty
                grid = {}
                for iu in range(nu):
                    for iv in range(nv):
                        def cell(q):
                            c = [0, 0, 0]
                            c[a], c[ua], c[va] = q, iu, iv
                            return occ.get(tuple(c))
                        inside = cell(p - 1) if sg > 0 else cell(p)
                        outside = cell(p) if sg > 0 else cell(p - 1)
                        if inside is not None and outside is None:
                            grid[(iu, iv)] = inside
                done = set()
                for iu in range(nu):
                    for iv in range(nv):
                        if (iu, iv) not in grid or (iu, iv) in done:
                            continue
                        m = grid[(iu, iv)]
                        ok = lambda u_, v_: (u_, v_) in grid and grid[(u_, v_)] == m and (u_, v_) not in done
                        v1 = iv
                        while v1 + 1 < nv and ok(iu, v1 + 1):
                            v1 += 1
                        u1 = iu
                        while u1 + 1 < nu and all(ok(u1 + 1, t) for t in range(iv, v1 + 1)):
                            u1 += 1
                        for uu in range(iu, u1 + 1):
                            for vv in range(iv, v1 + 1):
                                done.add((uu, vv))
                        quads[m].append(rect_quad(names[a], ax[a][p], ax[ua][iu], ax[ua][u1 + 1],
                                                  ax[va][iv], ax[va][v1 + 1], sg))
    for m, qs in quads.items():
        if qs:
            quad_mesh(f"{name} (solid, {mats[m].name})", qs, mats[m], collection, xf)


def subtract(rect, hole):
    u0, v0, u1, v1 = rect
    h0, k0, h1, k1 = max(u0, hole[0]), max(v0, hole[1]), min(u1, hole[2]), min(v1, hole[3])
    if h1 - h0 <= 1e-6 or k1 - k0 <= 1e-6:
        return [rect]
    out = []
    if k0 > v0 + 1e-6: out.append((u0, v0, u1, k0))
    if v1 > k1 + 1e-6: out.append((u0, k1, u1, v1))
    if h0 > u0 + 1e-6: out.append((u0, k0, h0, k1))
    if u1 > h1 + 1e-6: out.append((h1, k0, u1, k1))
    return out


def cut(rects, holes):
    for (a, b, c, d) in holes:
        rects = [r for rr in rects for r in subtract(rr, (a, c, b, d))]
    return rects


def rot_z(cx, cy, ang):
    c, s = math.cos(ang), math.sin(ang)
    return lambda p: (cx + p[0] * c - p[1] * s, cy + p[0] * s + p[1] * c, p[2])


# ------------------------------------------------------------------ structure
C_STRUCT = coll("Structure (walls, floors)")
C_CEIL_G = coll("Ceilings: ground floor")
C_CEIL_F = coll("Ceilings: first floor")
C_CEIL_S = coll("Ceilings: stair hall top")
C_HALL = coll("Hall (ground floor)")
C_STAIR = coll("Staircase")
C_LOBBY = coll("Lobby (first floor)")
C_SIT = coll("Sitting-room")
C_BED = coll("Bedroom")
C_LUMBER = coll("Lumber-room")
C_PROPS = coll("Props (from the book)")
C_DOORS = coll("Doors and windows")
C_LABELS = coll("Labels (plans)")


def wall(name, axis, at, u0, u1, z0, z1, thick, openings=(), collection=None):
    rects = cut([(u0, z0, u1, z1)], openings)
    for i, (a, c, b, d) in enumerate(rects):
        if axis == "x":
            box(f"{name} {i}", a, at - thick / 2, c, b, at + thick / 2, d, M["structure"], collection or C_STRUCT)
        else:
            box(f"{name} {i}", at - thick / 2, a, c, at + thick / 2, b, d, M["structure"], collection or C_STRUCT)


# openings (u0, u1, z0, z1)
FRONT_DOOR = (0.70, 1.75, G0, 2.42)
FANLIGHT = (0.70, 1.75, 2.48, 2.80)          # in the same doorcase as the door, over a transom
# Georgian head line: windows run from a low sill to just under the cornice frieze
WIN_F = lambda b: (b - 0.50, b + 0.50, F0 + 0.60, F0 + 2.80)
STAIR_WIN = lambda z: (1.50, 2.60, z + 0.95, z + 2.75)
BED_WIN = (5.40, 6.40, F0 + 0.80, F0 + 2.70)
ARCH = (0.40, 2.80, G0, 2.70)
HEAVY_DOOR = (0.60, 1.60, F0, F0 + 2.30)
OFFICE2_DOOR = (0.60, 1.60, S0, S0 + 2.25)
HALL_OFFICE_DOOR = (1.80, 2.80, G0, G0 + 2.25)
CELLAR_DOOR = (5.40 + DEEPER, 6.20 + DEEPER, G0, G0 + 2.05)
LUMBER_DOOR = (0.70, 1.50, F0, F0 + 2.10)
SIT_DOOR = (3.40, 4.30, F0, F0 + 2.25)
BED_DOOR = (5.40, 6.30, F0, F0 + 2.25)

# Finishes and trim (docs/notes/level-rules.md): finishes sit E proud of the structure; trim floats
# GAP proud of its finish (a known, reliable distance, so the Saturn never z-fights it); the parts
# that meet trim (door linings, window reveals and boards) run out GAP to meet it
E = 0.002
GAP = 0.02
# 2026-12-12: the game has no trim (skirting, dado rails, cornices, architraves, stair wall strings,
# window board lips): z sorting and quad count matter more than hiding joints. TRIM = True puts it back.
TRIM = False
GRID = 0.8                                  # the game's wall grid (tools/level): rows from each floor
ARCHI_W, ARCHI_D = 0.08, 0.035              # door architraves: width, depth (proud of skirting and dado)
WIN_ARCHI_W = 0.07
SURROUND = {}                                # opening -> width of the architrave round it
for _o in (FRONT_DOOR, FANLIGHT, HALL_OFFICE_DOOR, CELLAR_DOOR, HEAVY_DOOR, OFFICE2_DOOR, LUMBER_DOOR,
           SIT_DOOR, BED_DOOR):
    SURROUND[_o] = ARCHI_W
for _o in [WIN_F(b) for b in BAYS] + [STAIR_WIN(HALF1), STAIR_WIN(HALF2), BED_WIN]:
    SURROUND[_o] = WIN_ARCHI_W
SURROUND[ARCH] = 0.06                        # the hall arch (narrower: it sits close to the hall's side wall)


def surround(o):
    """An opening grown by its architrave: where skirting, dado rails and cornices stop."""
    w = SURROUND.get(tuple(o), 0.0)
    return (o[0] - w, o[1] + w, o[2], o[3] + w)

# party walls, front and back
wall("Left party wall", "y", 0.0, -0.225, BACK + 0.225, -0.3, S1 + 0.3, 0.45)
wall("Right party wall", "y", 8.0, -0.225, BACK + 0.225, -0.3, F1 + 0.3, 0.45)
wall("Front wall", "x", 0.0, 0.0, 8.0, -0.3, F1 + 0.3, 0.45,
     [FRONT_DOOR, FANLIGHT] + [WIN_F(b) for b in BAYS])
wall("Back wall", "x", BACK, 0.0, 8.0, -0.3, S1 + 0.3, 0.45,
     [STAIR_WIN(HALF1), STAIR_WIN(HALF2), BED_WIN])
# partitions (0.15 thick)
wall("Hall / front office", "y", 3.0, 0.225, 4.9, G0, F0, 0.15, [HALL_OFFICE_DOOR])
wall("Hall / stair hall", "x", 4.9, 0.225, 4.0, G0, F0, 0.15, [ARCH])
wall("Stair hall / back office", "y", 4.0, 4.9, BACK_IN, G0, F0, 0.15, [CELLAR_DOOR])
wall("Landing / lobby", "x", 4.9, 0.225, 4.0, F0, S0, 0.15, [HEAVY_DOOR])
wall("Sitting-room / bedroom", "x", 4.9, 4.0, 7.775, F0, F1, 0.15, [BED_DOOR])
wall("Stair hall / bedroom", "y", 4.0, 4.9, BACK_IN, F0, S1, 0.15)
wall("Lobby / lumber-room", "x", 2.9, 0.225, 2.4, F0, F1, 0.15, [LUMBER_DOOR])
wall("Lobby, lumber / sitting-room", "y", 2.4, 0.225, 4.9, F0, F1, 0.15, [SIT_DOOR])
wall("Second floor landing / office", "x", 4.9, 0.225, 4.0, S0, S1, 0.15, [OFFICE2_DOOR])
# floors (with the stair well cut out above ground)
box("Ground slab", -0.225, -0.225, -0.3, 8.225, BACK + 0.225, G0, M["structure"], C_STRUCT)
well = (0.225, LAND_Y, 3.925, BACK_IN)
# slabs stop at the inner wall faces: running them into the walls put a band across any window
# that rises past a floor level (the half-landing windows)
for i, (a, b, c, d) in enumerate(cut([(0.225, 0.225, 7.775, BACK_IN)], [(well[0], well[2], well[1], well[3])])):
    box(f"First floor slab {i}", a, b, G1, c, d, F0, M["structure"], C_STRUCT)
for i, (a, b, c, d) in enumerate(cut([(0.225, 4.9, 4.0, BACK_IN)], [(well[0], well[2], well[1], well[3])])):
    box(f"Second floor slab (stair hall) {i}", a, b, F1 + 0.0, c, d, S0, M["structure"], C_STRUCT)
box("Stair hall roof slab", 0.0, 4.9, S1, 4.0, BACK, S1 + 0.3, M["structure"], C_STRUCT)

# ------------------------------------------------------------------ room finishes


def room_finish(name, x0, y0, x1, y1, z0, z1, wall_mat, collection, floor_mat, ceil_coll,
                panel_mat=None, openings=None, dado=0.95, skirt=0.18, cornice=0.12, floor=True, ceiling=True,
                trim_holes=None, breasts=None, floor_holes=()):
    """Walls run the full height, floor to ceiling, behind the skirting, dado rail and cornice (the
    room is whole without its trim). Trim floats GAP off the wall. In a concave corner the trim on
    the walls along y (W, E) runs to the other wall's finish and the trim on the walls along x
    (S, N) stops against its front, so the two meet without crossing or a gap. Trim stops at each
    opening's architrave.
    breasts: {"W" or "E": [(b0, b1, depth, openings, trim_holes)]}, chimney breasts standing out
    from that wall over y = b0..b1: the wall's finish stops at their sides, their sides and front
    are finished like the wall (the same bands, so the same quads), and the trim runs round them
    (round each outside corner the front's trim runs on past the corner, over the side's trim end)."""
    openings = openings or {}
    trim_holes = trim_holes or {}
    breasts = breasts or {}
    e = E
    if panel_mat:     # the panelling and the paper meet behind the middle of the dado rail
        top = z0 + dado + 0.025
        if not TRIM:  # no rail to hide the join: on the game's grid line nearest the rail (no extra row)
            top = z0 + max(1, round((dado + 0.025) / GRID)) * GRID
        bands = [(z0, top, panel_mat), (top, z1, wall_mat)]
    else:
        bands = [(z0, z1, wall_mat)]
    trims = [("skirting", z0, z0 + skirt, 0.022)]
    if panel_mat or dado:
        trims.append(("dado rail", z0 + dado, z0 + dado + 0.05, 0.03))
    trims.append(("cornice", z1 - cornice, z1, 0.07))
    if not TRIM:
        trims = []

    def finish(tag, ax, at, u0, u1, sg, holes):
        for bi, (b0, b1, bm) in enumerate(bands):
            for i, (a, c, b, d) in enumerate(cut([(u0, b0, u1, b1)], holes)):
                plane(f"{name} {tag} wall {bi}.{i}", ax, at, a, b, c, d, sg, bm, collection)

    def run(tag, ax, at, sg, a0, a1, holes):
        """each trim along a finish plane (axis ax at at, facing sg), over a0..a1 along it; a0, a1
        may depend on the trim's depth (a function of it)"""
        for (tname, h0, h1, proud) in trims:
            depth = GAP + proud
            lo, hi = a0(depth), a1(depth)
            for i, (a, c, b, d) in enumerate(cut([(lo, h0, hi, h1)], holes)):
                if b - a < 0.03:
                    continue                 # a sliver between an architrave and a corner
                if ax == "y":
                    box(f"{name} {tag} {tname} {i}", a, at + sg * GAP, c, b, at + sg * depth, d, M["panel"], collection)
                else:
                    box(f"{name} {tag} {tname} {i}", at + sg * GAP, a, c, at + sg * depth, b, d, M["panel"], collection)

    sides = {   # (plane axis, at, u0, u1, normal sign)
        "S": ("y", y0 + e, x0, x1, +1), "N": ("y", y1 - e, x0, x1, -1),
        "W": ("x", x0 + e, y0, y1, +1), "E": ("x", x1 - e, y0, y1, -1),
    }
    for side, (ax, at, u0, u1, sg) in sides.items():
        ops = list(openings.get(side, []))
        holes = [surround(o) for o in ops] + list(trim_holes.get(side, []))
        for (b0, b1, _d, _o, _h) in breasts.get(side, []):
            ops.append((b0 - e, b1 + e, z0 - 1.0, z1 + 1.0))       # the breast covers the wall here
            holes.append((b0 - e, b1 + e, z0 - 1.0, z1 + 1.0))
        finish(side, ax, at, u0, u1, sg, ops)
        if ax == "y":   # S, N: each trim stops against the front of the same trim on the W / E walls
            run(side, ax, at, sg, lambda dp: u0 + e + dp, lambda dp: u1 - e - dp, holes)
        else:           # W, E: run to the S / N walls' finish
            run(side, ax, at, sg, lambda dp: u0 + e, lambda dp: u1 - e, holes)
        # chimney breasts on this wall
        X = x0 if side == "W" else x1                  # the wall's structure face
        for k, (b0, b1, D, bops, bholes) in enumerate(breasts.get(side, [])):
            fx = X + sg * (D + e)                      # the breast's front finish
            finish(f"breast {k} front", "x", fx, b0 - e, b1 + e, sg, bops)
            xa, xb = sorted((X + sg * e, fx))
            finish(f"breast {k} side", "y", b0 - e, xa, xb, -1, [])
            finish(f"breast {k} side", "y", b1 + e, xa, xb, +1, [])
            # front: past both corners by its depth, over the ends of the sides' trim
            run(f"breast {k} front", "x", fx, sg, lambda dp: b0 - e - dp, lambda dp: b1 + e + dp,
                [surround(o) for o in bops] + list(bholes))
            # sides: from the front of the wall's trim to the back of the front's trim
            for (yy, ys) in ((b0 - e, -1), (b1 + e, +1)):
                if sg > 0:
                    run(f"breast {k} side", "y", yy, ys, lambda dp: X + e + dp, lambda dp: fx + GAP, [])
                else:
                    run(f"breast {k} side", "y", yy, ys, lambda dp: fx - GAP, lambda dp: X - e - dp, [])
    if floor:    # floor_holes (x0, x1, y0, y1): hearths, the foot of a chimney breast
        for i, (a, c, b, d) in enumerate(cut([(x0, y0, x1, y1)], [(h[0], h[1], h[2], h[3]) for h in floor_holes])):
            plane(f"{name} floor{'' if i == 0 else f' {i}'}", "z", z0 + e, a, b, c, d, +1, floor_mat, collection)
    if ceiling:
        plane(f"{name} ceiling", "z", z1 - e, x0, x1, y0, y1, -1, M["ceiling"], ceil_coll)


# chimney breasts (part of their rooms' finishes): the sitting-room's on the right party wall, the
# lumber-room's little one on the left party wall
FX = 7.775                   # wall face
BX = FX - 0.45               # chimney breast front face
FY0, FY1 = 1.60, 3.50        # breast
OY0, OY1 = 2.10, 3.00        # fire opening
OZ1 = F0 + 0.95
LX = 0.225                   # left party wall face
lby0, lby1, loy0, loy1, loz = 0.95, 2.25, 1.30, 1.90, F0 + 0.75
# without trim the surrounds are stone faces flush with the breast, its full width (no paper behind
# them, no narrow strips beside them), up to these heights; the sitting-room's mantel shelf sits on top
SURR_TOP, SHELF_TOP = OZ1 + 0.26, OZ1 + 0.31
LSURR_TOP = F0 + 1.05
room_finish("Hall", 0.225, 0.225, 2.925, 4.825, G0, G1, M["wp_hall"], C_HALL, M["flags"], C_CEIL_G,
            panel_mat=M["panel"],
            openings={"S": [FRONT_DOOR, FANLIGHT] if TRIM else [(FRONT_DOOR[0], FRONT_DOOR[1], G0, FANLIGHT[3])],
                      "E": [HALL_OFFICE_DOOR], "N": [ARCH]})
# stair hall: one tall space, wallpaper above a dado at ground level only (stair walls plain papered)
room_finish("Stair hall", 0.225, 4.975, 3.925, BACK_IN, G0, S1, M["wp_hall"], C_STAIR, M["flags"], C_CEIL_S,
            panel_mat=None, dado=0, cornice=0.14,
            # floor slabs only meet the walls along the landings (y < LAND_Y); the back wall and the
            # well run uninterrupted, so nothing crosses the half-landing windows
            # the plaster runs straight past the landing slabs (a hole there showed the slab's end)
            openings={"S": [ARCH, HEAVY_DOOR, OFFICE2_DOOR],
                      "E": [CELLAR_DOOR],
                      "N": [STAIR_WIN(HALF1), STAIR_WIN(HALF2)]},
            # the skirting runs into the foot of flight A's wall string, which takes over up the stair
            trim_holes={"W": [(LAND_Y, HALF_Y, G0 - 1.0, G0 + 1.0)]})
for lvl, zz in (("first", F0), ("second", S0)):    # landing floors, with skirtings
    plane(f"{lvl} floor landing", "z", zz + 0.002, 0.225, 3.925, 4.975, LAND_Y, +1, M["boards"], C_STAIR)
    if not TRIM:
        continue
    sd = E + GAP + 0.022                         # skirting front, off the structure face
    box(f"{lvl} landing skirting W", 0.225 + E + GAP, 4.975, zz, 0.225 + sd, LAND_Y, zz + 0.18, M["panel"], C_STAIR)
    box(f"{lvl} landing skirting E", 3.925 - sd, 4.975, zz, 3.925 - E - GAP, LAND_Y, zz + 0.18, M["panel"], C_STAIR)
    door_u = HEAVY_DOOR if lvl == "first" else OFFICE2_DOOR
    for (a, b) in ((0.225 + sd, door_u[0] - ARCHI_W), (door_u[1] + ARCHI_W, 3.925 - sd)):
        box(f"{lvl} landing skirting S", a, 4.975 + E + GAP, zz, b, 4.975 + sd, zz + 0.18, M["panel"], C_STAIR)
room_finish("Lobby", 0.225, 2.975, 2.325, 4.825, F0, F1, M["wp_sitting"], C_LOBBY, M["boards"], C_CEIL_F,
            panel_mat=M["panel"], openings={"N": [HEAVY_DOOR], "E": [SIT_DOOR], "S": [LUMBER_DOOR]})
room_finish("Lumber-room", 0.225, 0.225, 2.325, 2.825, F0, F1, M["lime"], C_LUMBER, M["boards"], C_CEIL_F,
            panel_mat=None, dado=0, openings={"S": [WIN_F(BAYS[0])], "N": [LUMBER_DOOR]},
            breasts={"W": [(lby0, lby1, 0.32, [(loy0, loy1, F0, loz)] if TRIM else [(lby0 - 0.01, lby1 + 0.01, F0 - 1.0, LSURR_TOP)],
                            [(loy0 - 0.14, loy1 + 0.14, F0 - 1.0, loz + 0.15)])]},
            floor_holes=() if TRIM else [(LX, LX + 0.62, lby0 - E, lby1 + E)])
room_finish("Sitting-room", 2.475, 0.225, 7.775, 4.825, F0, F1, M["wp_sitting"], C_SIT, M["boards"], C_CEIL_F,
            panel_mat=M["panel"],
            openings={"S": [WIN_F(b) for b in BAYS[1:]], "W": [SIT_DOOR], "N": [BED_DOOR]},
            # the trim stops at the stone surround and runs under the mantel shelf
            breasts={"E": [(FY0, FY1, 0.45, [(OY0, OY1, F0, OZ1)] if TRIM else [(FY0 - 0.01, FY1 + 0.01, F0 - 1.0, SHELF_TOP)],
                            [(OY0 - 0.24, OY1 + 0.24, F0 - 1.0, OZ1 + 0.31)])]},
            floor_holes=() if TRIM else [(BX - 0.45, FX, FY0 - E, FY1 + E)])
room_finish("Bedroom", 4.075, 4.975, 7.775, BACK_IN, F0, F1, M["wp_bed"], C_BED, M["boards"], C_CEIL_F,
            panel_mat=None, openings={"S": [BED_DOOR], "N": [BED_WIN]},
            # the dado rail stops at the dressing-gown's sides (it hangs over it; a sprite can't sort
            # reliably against trim sharing its wall)
            trim_holes={"W": [(5.75 - 0.32, 5.75 + 0.32, F0 + 0.90, F0 + 1.05)]})

# ------------------------------------------------------------------ doors and windows


# a six-panel door's panel rows, bottom to top: medium bottom panels, a wide lock rail (the knob is
# on it), tall middle panels, a narrow frieze rail and short top panels (as a real Georgian door)
DOOR_ROWS = lambda h, rail: [(h * 0.13, h * 0.42), (h * 0.50, h * 0.80), (h * 0.845, h - rail)]


def door_flat(name, w, h, xf, material, collection, faces=((0.001, 1), (-0.001, -1))):
    """The game's door leaf: a single face each way it can be seen, paper thin, its panels painted
    in (tools/level/build_level.py door_shade). faces: (offset along the leaf's normal, facing)."""
    quad_mesh(name, [rect_quad("y", t, 0, w, 0, h, sd) for (t, sd) in faces], material, collection, xf)


def door_leaf(name, w, h, t, xf, material, collection, heavy=False):
    """Six-panel door leaf in local coords: u across (0..w), v up (0..h), t thickness centred.
    Built like a game door: a whole slab (the panels are its faces, painted in), with raised
    stiles, rails and muntins on both faces, each side one mesh: the boards' fronts and the
    edges round each panel."""
    B = 0.025 if not heavy else 0.03                 # how far the boards stand off the slab (an inch or so)
    box(name, 0, -t / 2, 0, w, t / 2, h, material, collection, xf)
    rail = 0.11 if not heavy else 0.13
    cols = [(rail, w / 2 - 0.04), (w / 2 + 0.04, w - rail)]
    rows = DOOR_ROWS(h, rail)
    # boards (u0, u1, v0, v1): stiles, rails between them, muntin pieces between the rails
    boards = [(0, rail, 0, h), (w - rail, w, 0, h)]
    rv = [(0, rows[0][0]), (rows[0][1], rows[1][0]), (rows[1][1], rows[2][0]), (rows[2][1], h)]
    boards += [(rail, w - rail, a, b) for (a, b) in rv]
    boards += [(cols[0][1], cols[1][0], a, b) for (a, b) in rows]
    for sd in (-1, 1):
        t0, t1 = sd * t / 2, sd * (t / 2 + B)
        # local axes (u, t, v) = (x, y, z): fronts face sd along t. The fronts are painted like the
        # slab; the edges are a plain darker colour, so the boards' depth reads
        quad_mesh(f"{name} raised boards {'AB'[sd > 0]}", [rect_quad("y", t1, u0, u1, v0, v1, sd)
                                                            for (u0, u1, v0, v1) in boards], material, collection, xf)
        q = []
        tl, th = min(t0, t1), max(t0, t1)
        for (u0, u1) in cols:                        # the edges round each panel face into it
            for (v0, v1) in rows:
                q.append(rect_quad("x", u0, tl, th, v0, v1, +1))
                q.append(rect_quad("x", u1, tl, th, v0, v1, -1))
                q.append(rect_quad("z", v0, u0, u1, tl, th, +1))
                q.append(rect_quad("z", v1, u0, u1, tl, th, -1))
        # the stiles' outer edges and the top and bottom rails' ends carry the slab's edges out
        q.append(rect_quad("x", 0, tl, th, 0, h, -1))
        q.append(rect_quad("x", w, tl, th, 0, h, +1))
        q.append(rect_quad("z", h, 0, w, tl, th, +1))
        quad_mesh(f"{name} raised board edges {'AB'[sd > 0]}", q, M["door_boards"], collection, xf)


def linings(name, axis, at, opening, wall_t, c, head_z=None, ext=None):
    """The painted boards lining an opening through a wall: both jambs and the head, the full
    thickness of the wall (the game doesn't draw the wall's own masonry), running out past each
    wall face to the front of the architrave, so they are its inner side too (no seam, fewer
    quads). A doorway at floor level gets a threshold."""
    u0, u1, z0, z1 = opening
    hz = z1 if head_z is None else head_z
    if ext is None:
        ext = GAP + ARCHI_D if TRIM else 0.0   # out to the front of the architrave: its inner side
    w0, w1 = at - wall_t / 2, at + wall_t / 2
    a0, a1 = w0 - E - ext, w1 + E + ext
    if any(abs(z0 - f) < 1e-6 for f in (G0, F0, S0)):
        # the threshold covers the wall's thickness only (the room floors run to the wall faces)
        fm = M["flags"] if z0 == G0 else M["boards"]
        if axis == "x":
            plane(f"{name} threshold", "z", z0 + E, u0, u1, w0, w1, +1, fm, c)
        else:
            plane(f"{name} threshold", "z", z0 + E, w0, w1, u0, u1, +1, fm, c)
    if axis == "x":                                   # wall along x (plane y = at)
        plane(f"{name} jamb", "x", u0 + 0.001, a0, a1, z0, hz, +1, M["panel"], c)
        plane(f"{name} jamb", "x", u1 - 0.001, a0, a1, z0, hz, -1, M["panel"], c)
        plane(f"{name} head", "z", hz - 0.001, u0, u1, a0, a1, -1, M["panel"], c)
    else:                                             # wall along y (plane x = at)
        plane(f"{name} jamb", "y", u0 + 0.001, a0, a1, z0, hz, +1, M["panel"], c)
        plane(f"{name} jamb", "y", u1 - 0.001, a0, a1, z0, hz, -1, M["panel"], c)
        plane(f"{name} head", "z", hz - 0.001, a0, a1, u0, u1, -1, M["panel"], c)


def frame_quads(axis, nf, sd, u0, u1, z0, hz, w, depth, sides=("L", "R", "T")):
    """A picture-frame architrave round an opening, as its front and outer faces only (the
    opening's linings or reveals form its inner side). axis: the wall runs along x ("x", plane
    y = const) or y; nf: where the frame starts off the wall; sd: which way it faces."""
    n0, n1 = nf, nf + sd * depth
    nlo, nhi = min(n0, n1), max(n0, n1)
    wa = "y" if axis == "x" else "x"                 # the wall's normal axis
    ua = "x" if axis == "x" else "y"                 # along the wall
    q = []
    fronts = [(u0 - w, u0, z0, hz + w), (u1, u1 + w, z0, hz + w), (u0, u1, hz, hz + w)]
    for (a0, a1, b0, b1) in fronts:
        q.append(rect_quad(wa, n1, a0, a1, b0, b1, sd) if wa == "y" else rect_quad(wa, n1, a0, a1, b0, b1, sd))
    # outer sides (facing away along the wall) and the top
    def side(at_u, s_):
        if ua == "x":
            return rect_quad("x", at_u, nlo, nhi, z0, hz + w, s_)
        return rect_quad("y", at_u, nlo, nhi, z0, hz + w, s_)
    if "L" in sides:
        q.append(side(u0 - w, -1))
    if "R" in sides:
        q.append(side(u1 + w, +1))
    if "T" in sides:
        if ua == "x":
            q.append(rect_quad("z", hz + w, u0 - w, u1 + w, nlo, nhi, +1))
        else:
            q.append(rect_quad("z", hz + w, nlo, nhi, u0 - w, u1 + w, +1))
    return q


def architraves(name, axis, at, opening, wall_t, c, hz, w=ARCHI_W):
    """The architrave on both faces of an opening, floating GAP off the wall finish: front and
    outer faces only; the linings run out to its front and form its inner side."""
    u0, u1, z0, _ = opening
    if not TRIM:
        return
    for sd in (-1, 1):
        nf = at + sd * (wall_t / 2 + E + GAP)
        quad_mesh(f"{name} architrave", frame_quads(axis, nf, sd, u0, u1, z0, hz, w, ARCHI_D), M["panel"], c)


KNOBS = []                                        # door knobs (written to knobs.json)


def place_door(name, axis, at, opening, wall_t, open_angle=0.0, hinge_end=0, heavy=False, collection=None,
               knocker=False, bolts=0, head_z=None, seen=0):
    """Door in a wall opening. axis 'x' = wall runs along x (plane y=at); open_angle in radians,
    swinging towards +normal of the plane. seen (+1 / -1): a closed door seen from that side only:
    without trim it's a face flush with that side's wall finish, filling the hole (no linings);
    seen 0 keeps it in the middle of the wall, lined (the front door's deep reveal)."""
    c = collection or C_DOORS
    u0, u1, z0, z1 = opening
    w, h = u1 - u0, z1 - z0
    t = 0.05 if heavy else 0.04                       # the slab; raised boards add 2.5-3 cm a side
    hb = t / 2 + (0.03 if heavy else 0.025)           # half the leaf's thickness, boards included
    if not TRIM:
        hb = 0.001                                    # paper thin
    hu = u0 if hinge_end == 0 else u1
    sgn = 1 if hinge_end == 0 else -1
    a = open_angle
    # the leaf turns as a solid (width W, thickness T, perpendicular). A closed leaf sits in the
    # middle of the wall; an open one is hung at the wall face on the side it opens to, set into
    # the opening just enough that its back clears the lining and architrave as it swings past
    # 90 degrees (it used to turn about the middle of the wall, half buried in the jamb)
    W = (sgn * math.cos(a), math.sin(a))
    T = (-sgn * math.sin(a), math.cos(a))
    if a == 0.0:
        pu, pn = hu, at
    else:
        side = 1 if math.sin(a) > 0 else -1
        past = abs(a) - math.pi / 2                   # how far it swings past square to the wall
        proud = E + GAP + ARCHI_D if TRIM else E
        inset = hb if past <= 0 else (hb * math.cos(past) + (proud + hb * math.sin(past)) * math.tan(past))
        pu, pn = hu + sgn * inset, at + side * wall_t / 2

    def xf(p):
        lu, lt, lv = p[0], p[1], p[2]
        du = lu * W[0] + lt * T[0]
        dn = lu * W[1] + lt * T[1]
        if axis == "x":
            return (pu + du, pn + dn, z0 + lv)
        return (pn + dn, pu + du, z0 + lv)
    # its knob, painted into the leaf's texture by the game's build (tools/level/build_level.py)
    KNOBS.append(dict(door=name, at=[round(v, 4) for v in xf((w - 0.09, 0.0, h * 0.46))]))
    if TRIM:
        door_leaf(name, w, h, t, xf, M["door"], c, heavy)
    elif a != 0.0:
        door_flat(name, w, h, xf, M["door"], c)
    elif seen:
        hb = wall_t / 2 + E                           # flush with the seen side's wall finish
        door_flat(name, w, h, xf, M["door"], c, faces=((seen * hb, seen),))
    else:
        door_flat(name, w, h, xf, M["door"], c, faces=((0.0, 1),))
    if TRIM or a != 0.0 or not seen:
        linings(f"{name} lining", axis, at, opening, wall_t, c, head_z)
    architraves(name, axis, at, opening, wall_t, c, z1 if head_z is None else head_z)
    if open_angle == 0.0:
        # rim lock and knob on the seen face (+normal unless seen says otherwise)
        if seen < 0:
            at, hb = at - 2 * hb - 0.03, hb
        lu = u1 - 0.12 if hinge_end == 0 else u0 + 0.12
        for b in range(bolts):
            zb = z0 + (h - 0.25 if b == 0 else 0.25)
            if axis == "x":
                box(f"{name} bolt {b}", lu - 0.05, at + hb, zb - 0.02, lu + 0.10, at + hb + 0.02, zb + 0.02, M["iron"], c)
            else:
                box(f"{name} bolt {b}", at + hb, lu - 0.05, zb - 0.02, at + hb + 0.02, lu + 0.10, zb + 0.02, M["iron"], c)
        if knocker:
            # the back of the knocker: a plate with its screws and nuts (the book: "nothing on the
            # back of the door, except the screws and nuts that held the knocker on")
            cu = (u0 + u1) / 2
            box(f"{name} knocker backplate", cu - 0.07, at + hb, z0 + 1.45, cu + 0.07, at + hb + 0.006, z0 + 1.65, M["iron"], c)
            for k, (du, dz) in enumerate(((-0.045, 0.06), (0.045, 0.06), (-0.045, -0.06), (0.045, -0.06))):
                cyl(f"{name} knocker nut {k}", cu + du, z0 + 1.55 + dz, at + hb + 0.006, at + hb + 0.024, 0.014,
                    M["iron"], c, seg=6, axis="y")


def place_window(name, opening, wall_y, inner_sign, collection, shutters_closed=False):
    """Sash window (six over six) in the front/back wall, with folded shutters and a window board.
    inner_sign: +1 if the room is on the +y side of the wall."""
    u0, u1, z0, z1 = opening
    yf = wall_y - inner_sign * 0.10       # frame plane, set back towards the outside
    yi = wall_y + inner_sign * 0.225      # inner face of the wall
    yg = yi + inner_sign * (E + GAP)      # where the floating trim starts
    ya = yg + inner_sign * ARCHI_D        # the front of the trim: reveals and sill run out to it
    if not TRIM:
        ya = yi + inner_sign * E          # no trim: the reveals stop at the wall finish
    c = collection
    zm = (z0 + z1) / 2
    if shutters_closed:
        # (nothing behind closed shutters: no night, glass, frame or bars; the reveals start at them)
        yf = yi - inner_sign * 0.06
    else:
        plane(f"{name} night", "y", wall_y - inner_sign * 0.22, u0, u1, z0, z1, inner_sign, M["night"], c)
        plane(f"{name} glass", "y", yf, u0, u1, z0, z1, inner_sign, M["glass"], c)
        tb = 0.035
        for (a, b, cc, d) in ((u0, u1, z0, z0 + 0.06), (u0, u1, z1 - 0.06, z1), (u0, u1, zm - 0.03, zm + 0.03),
                              (u0, u0 + 0.06, z0, z1), (u1 - 0.06, u1, z0, z1)):
            box(f"{name} frame", a, yf - 0.03, cc, b, yf + 0.03, d, M["panel"], c)
        for half in ((z0, zm), (zm, z1)):            # glazing bars: 3 wide x 2 high per sash
            for k in (1, 2):
                uu = u0 + (u1 - u0) * k / 3
                box(f"{name} bar", uu - tb / 2, yf - 0.015, half[0], uu + tb / 2, yf + 0.015, half[1], M["panel"], c)
            zz = (half[0] + half[1]) / 2
            box(f"{name} bar", u0, yf - 0.015, zz - tb / 2, u1, yf + 0.015, zz + tb / 2, M["panel"], c)
    # reveals: the hole's sides and head, plastered, from the frame to the room
    # the hole is lined all round (sides, head and the sill), out to the front of the trim, so it is
    # whole without the trim and the trim's inner sides are the reveals themselves
    r0, r1 = min(yf, ya), max(yf, ya)
    plane(f"{name} reveal L", "x", u0 + 0.001, r0, r1, z0, z1, +1, M["panel"], c)
    plane(f"{name} reveal R", "x", u1 - 0.001, r0, r1, z0, z1, -1, M["panel"], c)
    plane(f"{name} reveal head", "z", z1 - 0.001, u0, u1, r0, r1, -1, M["panel"], c)
    plane(f"{name} reveal sill", "z", z0 + 0.001, u0, u1, r0, r1, +1, M["panel"], c)
    # trim: a lip under the sill's front, a little wider, and the frame's front and outer faces
    if TRIM:
        box(f"{name} window board lip", u0 - 0.09, yg, z0 - 0.06, u1 + 0.09, ya + inner_sign * 0.025, z0 - 0.002,
            M["panel"], c)
    if TRIM:
            quad_mesh(f"{name} architrave", frame_quads("x", yg, inner_sign, u0, u1, z0, z1, WIN_ARCHI_W, ARCHI_D),
                  M["panel"], c)
    if not shutters_closed:
        for (sa, sb) in ((u0, u0 + 0.05), (u1 - 0.05, u1)):
            box(f"{name} shutter", sa, yf + inner_sign * 0.05, z0, sb, yi, z1, M["panel"], c)
    else:
        # closed: one picture of the two leaves across the opening (tools/map/make_props.py), nothing behind it
        plane(f"{name} closed shutters sprite", "y", yi - inner_sign * 0.06, u0, u1, z0, z1, inner_sign,
              M["prop_shutters"], c)


# hall: front door (closed, bolted, with the knocker's nuts showing), fanlight, office doors
place_door("Front door", "x", 0.0, FRONT_DOOR, 0.45, heavy=True, collection=C_HALL, knocker=True, bolts=2,
           head_z=FANLIGHT[3])
# the transom runs from the fanlight glass to the front of the architrave; its underside is lined
_tf = 0.225 + E + GAP + ARCHI_D if TRIM else 0.225 + E
box("Front door transom", FRONT_DOOR[0], -0.05, FRONT_DOOR[3], FRONT_DOOR[1], _tf, FANLIGHT[2], M["panel"], C_HALL)
if TRIM:
    plane("Front door transom lining", "z", FRONT_DOOR[3] - 0.001, FRONT_DOOR[0], FRONT_DOOR[1], -0.05, _tf, -1,
          M["panel"], C_HALL)
plane("Fanlight glass", "y", -0.05, *FANLIGHT[:2], *FANLIGHT[2:], +1, M["glass"], C_HALL)
plane("Fanlight night", "y", -0.20, *FANLIGHT[:2], *FANLIGHT[2:], +1, M["night"], C_HALL)
for k in range(1, 6):
    uu = FANLIGHT[0] + (FANLIGHT[1] - FANLIGHT[0]) * k / 6
    box("Fanlight bar", uu - 0.012, -0.06, FANLIGHT[2], uu + 0.012, -0.04, FANLIGHT[3], M["panel"], C_HALL)
place_door("Front office door", "y", 3.0, HALL_OFFICE_DOOR, 0.15, collection=C_HALL, seen=-1)
# a brass plate on it, and the big key of the front door on its nail beside the door
plane("Office door plate sprite", "x", 3.0 - 0.075 - E - 0.012, 2.30 - 0.15, 2.30 + 0.15, G0 + 1.40, G0 + 1.52, -1,
      M["prop_sign"], C_HALL)
plane("Big key sprite", "y", 0.225 + E + 0.01, 2.00, 2.20, G0 + 1.30, G0 + 1.52, +1, M["prop_key"], C_HALL)
linings("Hall arch lining", "x", 4.9, ARCH, 0.15, C_HALL)
architraves("Hall arch", "x", 4.9, ARCH, 0.15, C_HALL, ARCH[3], w=SURROUND[ARCH])
place_door("Cellar door", "y", 4.0, CELLAR_DOOR, 0.15, collection=C_STAIR, seen=-1)
place_door("Second floor office door", "x", 4.9, OFFICE2_DOOR, 0.15, collection=C_STAIR, seen=1)
# Scrooge's heavy door: standing open into the lobby (every door you can walk through is open)
place_door("Scrooge's heavy door (open)", "x", 4.9, HEAVY_DOOR, 0.15, open_angle=-math.radians(100), heavy=True,
           collection=C_LOBBY)
# inside his chambers the doors stand open so the rooms read together
# open doors stand back against the wall where there's room (less in the way, nothing to snag on)
# (not right back against the wall: a leaf close to a wall z-fights it on the Saturn)
place_door("Lumber-room door (open)", "x", 2.9, LUMBER_DOOR, 0.15, open_angle=-math.radians(135), hinge_end=1, collection=C_LOBBY)
place_door("Sitting-room door (open)", "y", 2.4, SIT_DOOR, 0.15, open_angle=math.radians(110), collection=C_SIT)
place_door("Bedroom door (open)", "x", 4.9, BED_DOOR, 0.15, open_angle=math.radians(135), collection=C_BED)
# windows
for b in BAYS[1:]:
    place_window(f"Sitting-room window {b:.1f}", WIN_F(b), 0.0, +1, C_SIT)
place_window("Lumber-room window", WIN_F(BAYS[0]), 0.0, +1, C_LUMBER, shutters_closed=True)
place_window("Bedroom window", BED_WIN, BACK, -1, C_BED)
place_window("Stair window (first half-landing)", STAIR_WIN(HALF1), BACK, -1, C_STAIR)
place_window("Stair window (second half-landing)", STAIR_WIN(HALF2), BACK, -1, C_STAIR)

# ------------------------------------------------------------------ staircase
RISE_N = 10


def flight(name, x0, x1, y_bottom, y_top, z_bottom, z_top, collection, broken=()):
    """broken: step indices that have rotted away (no tread, no riser, a hole in the soffit)."""
    n = RISE_N
    run = (y_top - y_bottom) / n
    rise = (z_top - z_bottom) / n
    d = 1 if y_top > y_bottom else -1
    # strings: the wall string floats GAP off the wall finish like other trim, as thick as the
    # skirting (its face in line with the skirtings'), and the treads and risers stop at it; both
    # strings run from just under the risers' roots to well above the treads
    st = 0.022
    if x0 < 1.0:                                    # wall on the left (flight A)
        wall_xs, well_xs = x0 + E + GAP, x1
        sx0, sx1 = wall_xs + st, x1                 # steps run from the wall string to the well
        if not TRIM:
            sx0 = x0 + E                            # no wall string: from the wall finish
        fx0, fx1 = x0, x1 + st                      # soffit: wall to the well string's outer face
    else:                                           # wall on the right (flight B)
        wall_xs, well_xs = x1 - E - GAP - st, x0 - st
        sx0, sx1 = x0, wall_xs
        if not TRIM:
            sx1 = x1 - E
        fx0, fx1 = x0 - st, x1
    under = 0.03                                    # string bottom and soffit: this far under the root line
    for s in range(n):
        if s in broken:
            continue
        ya = y_bottom + run * s
        yb = ya + run
        zr0, zr1 = z_bottom + rise * s, z_bottom + rise * (s + 1)
        # no nosing: the riser runs up to the tread's top and the tread back to the next riser's
        # face, so the game's riser fronts and tread tops meet edge to edge (watertight)
        box(f"{name} riser {s}", sx0, ya - d * 0.012, zr0, sx1, ya + d * 0.012, zr1, M["panel"], collection)
        box(f"{name} tread {s}", sx0, ya - d * 0.012, zr1 - 0.03, sx1, yb - d * 0.012, zr1, M["oak"], collection)
    for xs, nm in ((wall_xs, "wall string"), (well_xs, "well string")) if TRIM else ((well_xs, "well string"),):
        pts = [(y_bottom, z_bottom - under), (y_top, z_top - under),
               (y_top, z_top + rise + 0.15), (y_bottom, z_bottom + rise + 0.15)]
        prism(f"{name} {nm}", pts, "x", xs, xs + st, M["panel"], collection)
    # plastered soffit, in pieces either side of any hole
    spans = [(0, n)]
    if broken:
        b0, b1 = min(broken), max(broken) + 1
        spans = [(0, b0), (b1, n)]
    for (k0, k1) in spans:
        if k1 <= k0:
            continue
        ya, yb = y_bottom + run * k0, y_bottom + run * k1
        za, zb = z_bottom + rise * k0, z_bottom + rise * k1
        # the soffit's underside meets the bottom of both strings (no gap to see the steps through)
        sp = [(ya, za - under), (yb, zb - under), (yb, zb - under + 0.02), (ya, za - under + 0.02)]
        prism(f"{name} soffit", sp, "x", fx0, fx1, M["ceiling"], collection)
    # balusters on the well side, one per tread, and the mahogany handrail
    well_x = x1 - 0.06 if x1 < 2.1 else x0 + 0.06
    prof = [(0.0, 0.022), (0.10, 0.022), (0.12, 0.016), (0.30, 0.026), (0.42, 0.030), (0.52, 0.018),
            (0.80, 0.014), (0.86, 0.020), (0.90, 0.020)]
    for s in range(n):
        if s in broken:
            continue
        y = y_bottom + run * (s + 0.5)
        z = z_bottom + rise * (s + 1)
        lathe(f"{name} baluster {s}", well_x, y, z, prof, M["mahog"], collection)
    za, zb = z_bottom + rise + 0.90, z_top + 0.90
    # run 5 cm into the newel post at each end
    ext = 0.05 * d
    slope = (zb - za) / (y_top - y_bottom)
    ya_, yb_ = y_bottom - ext, y_top + ext
    za_, zb_ = za - slope * ext, zb + slope * ext
    hp = [(ya_, za_), (yb_, zb_), (yb_, zb_ + 0.065), (ya_, za_ + 0.065)]
    prism(f"{name} handrail", hp, "x", well_x - 0.035, well_x + 0.035, M["mahog"], collection)


def newel(name, x, y, z, collection):
    # tall enough that the handrail (0.97-1.13 m above the step it starts from) runs into it
    box(name, x - 0.05, y - 0.05, z, x + 0.05, y + 0.05, z + 1.15, M["mahog"], collection)
    box(name + " cap", x - 0.065, y - 0.065, z + 1.15, x + 0.065, y + 0.065, z + 1.20, M["mahog"], collection)


for lo, hi, zm, label_ in ((G0, F0, HALF1, "ground"), (F0, S0, HALF2, "first")):
    c = C_STAIR
    # the stair above Scrooge's floor has rotted through: steps 6-8 are gone (impassable)
    flight(f"Flight {label_} A", 0.225, WELL_X0, LAND_Y, HALF_Y, lo, zm, c,
           broken=(5, 6, 7) if label_ == "first" else ())
    box(f"Half landing {label_}", 0.225, HALF_Y, zm - 0.20, 3.925, BACK_IN, zm, M["structure"], c)
    plane(f"Half landing {label_} ceiling", "z", zm - 0.20 - E, 0.225, 3.925, HALF_Y, BACK_IN, -1, M["ceiling"], c)
    plane(f"Half landing {label_} boards", "z", zm + 0.002, 0.225, 3.925, HALF_Y, BACK_IN, +1, M["boards"], c)
    flight(f"Flight {label_} B", WELL_X1, 3.925, HALF_Y, LAND_Y, zm, hi, c)
    newel(f"Newel {label_} foot", WELL_X0 - 0.05, LAND_Y - 0.05, lo, c)
    newel(f"Newel {label_} turn A", WELL_X0 - 0.05, HALF_Y, zm, c)
    newel(f"Newel {label_} turn B", WELL_X1 + 0.05, HALF_Y, zm, c)
    newel(f"Newel {label_} head", WELL_X1 + 0.05, LAND_Y - 0.05, hi, c)
    # balustrade along the half-landing's well edge
    for k in range(4):
        lathe(f"Half landing {label_} baluster {k}", WELL_X0 + 0.06 + k * 0.08, HALF_Y + 0.02, zm,
              [(0.0, 0.016), (0.40, 0.024), (0.85, 0.014), (0.90, 0.018)], M["mahog"], c)
    # runs 2 cm into each newel, centred on them
    box(f"Half landing {label_} rail", WELL_X0 - 0.02, HALF_Y - 0.035, zm + 0.90, WELL_X1 + 0.02, HALF_Y + 0.035,
        zm + 0.965, M["mahog"], c)

# disrepair on the upper flight: one tread still hangs by its wall end into the hole; jagged stubs
# of two others stay on the wall string
_run, _rise = (HALF_Y - LAND_Y) / RISE_N, (HALF2 - F0) / RISE_N
_y5, _z5 = LAND_Y + _run * 5, F0 + _rise * 6
hexa("Flight first A broken tread (hanging)",
     [(0.225, _y5, _z5 - 0.03), (0.225, _y5 + _run, _z5 - 0.03), (1.30, _y5 + _run + 0.05, _z5 - 0.55),
      (1.30, _y5 + 0.05, _z5 - 0.55),
      (0.225, _y5, _z5), (0.225, _y5 + _run, _z5), (1.30, _y5 + _run + 0.05, _z5 - 0.52),
      (1.30, _y5 + 0.05, _z5 - 0.52)], M["oak"], C_STAIR)
for k, (s_, w_) in enumerate(((6, 0.22), (7, 0.12))):
    ya = LAND_Y + _run * s_
    za = F0 + _rise * (s_ + 1)
    box(f"Flight first A splintered stub {k}", 0.225, ya, za - 0.03, 0.225 + w_, ya + _run * 0.8, za, M["oak"], C_STAIR)

# ------------------------------------------------------------------ sitting-room fireplace (right party wall)
cs = C_SIT
# the breast is masonry around a real fire opening (the firebox sits inside it)
box("Chimney breast (left of opening)", BX, FY0, F0, FX, OY0, F1, M["structure"], cs)
box("Chimney breast (right of opening)", BX, OY1, F0, FX, FY1, F1, M["structure"], cs)
box("Chimney breast (over the opening)", BX, OY0, OZ1, FX, OY1, F1, M["structure"], cs)
box("Firebox back", FX - 0.08, OY0, F0, FX, OY1, OZ1, M["structure"], cs)
# (the breast's paper, panelling and trim are part of the sitting-room's finish)
# Portland stone bolection surround and mantel
if TRIM:
    box("Surround jamb L", BX - 0.06, OY0 - 0.22, F0, BX - E, OY0, OZ1, M["portland"], cs)
    box("Surround jamb R", BX - 0.06, OY1, F0, BX - E, OY1 + 0.22, OZ1, M["portland"], cs)
    box("Surround lintel", BX - 0.06, OY0 - 0.22, OZ1, BX - E, OY1 + 0.22, OZ1 + 0.24, M["portland"], cs)
    box("Surround bolection roll", BX - 0.09, OY0 - 0.24, OZ1 + 0.18, BX - 0.06, OY1 + 0.24, OZ1 + 0.24, M["portland"], cs)
    box("Mantel shelf", BX - 0.16, OY0 - 0.32, OZ1 + 0.26, BX - E, OY1 + 0.32, OZ1 + 0.31, M["portland"], cs)
    box("Hearth stone", BX - 0.45, OY0 - 0.35, F0, BX - E, OY1 + 0.35, F0 + 0.03, M["portland"], cs)
else:
    # the breast's face below the shelf is the stone surround (the paper stops above the shelf)
    plane("Surround jamb L", "x", BX - E, FY0 - E, OY0, F0, SURR_TOP, -1, M["portland"], cs)
    plane("Surround jamb R", "x", BX - E, OY1, FY1 + E, F0, SURR_TOP, -1, M["portland"], cs)
    plane("Surround lintel", "x", BX - E, OY0, OY1, OZ1, SURR_TOP, -1, M["portland"], cs)
    # the shelf runs a little past the breast's sides (its ends clear of their paper)
    box("Mantel shelf", BX - 0.16, FY0 - 0.04, SURR_TOP, BX - E, FY1 + 0.04, SHELF_TOP, M["portland"], cs)
    # hearth and the firebox floor, set into the boards (the floor has a hole for them)
    plane("Hearth stone", "z", F0 + E, BX - 0.45, BX - E, FY0 - E, FY1 + E, +1, M["portland"], cs)
    plane("Hearth stone (firebox)", "z", F0 + E, BX - E, FX - 0.08, OY0, OY1, +1, M["portland"], cs)
# firebox lined with Dutch tiles ("paved all round with quaint Dutch tiles")
plane("Dutch tiles, back", "x", FX - 0.08, OY0, OY1, F0, OZ1, -1, M["tiles"], cs)
plane("Dutch tiles, left cheek", "y", OY0 + 0.001, BX, FX - 0.08, F0, OZ1, +1, M["tiles"], cs)
plane("Dutch tiles, right cheek", "y", OY1 - 0.001, BX, FX - 0.08, F0, OZ1, -1, M["tiles"], cs)
plane("Firebox throat (soot)", "z", OZ1 - 0.002, BX, FX - 0.08, OY0, OY1, -1, M["coal"], cs)
# hob grate: a barred basket between two iron hobs, a low fire, the saucepan of gruel on the hob
gx0, gx1 = BX + 0.04, FX - 0.12
box("Hob (left)", gx0, OY0 + 0.01, F0, gx1, OY0 + 0.20, F0 + 0.38, M["iron"], cs)
box("Hob (right)", gx0, OY1 - 0.20, F0, gx1, OY1 - 0.01, F0 + 0.38, M["iron"], cs)
box("Grate bottom", gx0 + 0.02, OY0 + 0.20, F0 + 0.12, gx1, OY1 - 0.20, F0 + 0.16, M["iron"], cs)
for k in range(5):
    zz = F0 + 0.18 + k * 0.045
    box(f"Grate bar {k}", gx0, OY0 + 0.20, zz, gx0 + 0.015, OY1 - 0.20, zz + 0.012, M["iron"], cs)
box("Coals (a handful)", gx0 + 0.03, OY0 + 0.24, F0 + 0.16, gx1 - 0.03, OY1 - 0.24, F0 + 0.22, M["coal"], cs)
for k, (dy, dz) in enumerate(((0.32, 0.0), (0.42, 0.02), (0.52, 0.0), (0.38, 0.03))):
    box(f"Ember {k}", gx0 + 0.06, OY0 + dy, F0 + 0.21 + dz, gx0 + 0.12, OY0 + dy + 0.05, F0 + 0.24 + dz, M["ember"], cs)
# (the saucepan of gruel is a billboard on the hearth, tools/level/level.json; its spoon a poster by it)
plane("Spoon sprite", "z", F0 + 0.004, BX - 0.62, BX - 0.44, OY0 - 0.40, OY0 - 0.28, +1, M["prop_spoon"], cs)
# his slippers by the fender
plane("Slippers sprite", "z", F0 + 0.004, BX - 0.55, BX - 0.30, OY1 + 0.12, OY1 + 0.42, +1, M["prop_slippers"], cs)
cyl("Brass candlestick (mantel)", BX - 0.08, OY1 + 0.20, OZ1 + 0.31, OZ1 + 0.48, 0.02, M["brass"], C_PROPS)
cyl("Candlestick base", BX - 0.08, OY1 + 0.20, OZ1 + 0.31, OZ1 + 0.33, 0.045, M["brass"], C_PROPS)
cyl("Spare candle", BX - 0.08, OY1 + 0.20, OZ1 + 0.48, OZ1 + 0.62, 0.012, M["tallow"], C_PROPS)
# old Marley's portrait over the mantel, in its gilt frame (these were his chambers): a picture
# mounted on the breast, 3 cm proud of the paper (a wall mount: drawn just after the wall behind it)
plane("Portrait of Marley sprite", "x", BX - E - 0.03, 2.55 - 0.31, 2.55 + 0.31, 4.82, 5.635, -1, M["portrait"], cs)
# the disused bell, high up, on its coiled spring, wired up towards the top floor
# (a poster: it swings in the wall's plane, as a sprite turns)
plane("Disused bell sprite", "x", FX - E - 0.01, 4.15 - 0.14, 4.15 + 0.14, F1 - 1.00, F1 - 0.44, -1, M["prop_bell"], cs)
cyl("Bell wire", FX - 0.03, 4.15, F1 - 0.50, F1, 0.004, M["iron"], C_PROPS, seg=6)

# ------------------------------------------------------------------ furniture and props


def chair_wing(name, cx, cy, ang, c):
    """English wing armchair, c.1740. Built the way it's made: a back and two sides (each side is
    the arm and wing in one upholstered panel) standing on the seat frame, sides flush with the
    seat rail and running down to its bottom edge; loose cushion; rolled, outscrolled arms;
    cabriole front legs on pad feet, plain raked back legs. Local coords: front at -y."""
    R = rot_z(cx, cy, ang)
    z = F0
    wf, wb, d = 0.80, 0.72, 0.70             # outer width at front / back, depth (slight splay)
    yf, yb = -d / 2, d / 2
    rail = z + 0.20                          # bottom of the seat rail (legs below)
    st = z + 0.40                            # top of the seat frame
    side_t = 0.085                           # thickness of each side panel
    U = M["oxblood"]

    def half_w(y):                           # outer half-width at depth y (splayed seat)
        return (wf + (wb - wf) * (y - yf) / d) / 2

    # seat frame
    hexa(f"{name} seat frame", [(-wf / 2, yf, rail), (wf / 2, yf, rail), (wb / 2, yb, rail), (-wb / 2, yb, rail),
                                (-wf / 2, yf, st), (wf / 2, yf, st), (wb / 2, yb, st), (-wb / 2, yb, st)], U, c, R)
    # back: shaped crest, raked, between the sides
    bi = wb / 2 - side_t
    n = 9
    prof = [(-bi, st)]
    for k in range(n + 1):
        x = -bi + 2 * bi * k / n
        prof.append((x, z + 1.08 + 0.09 * (1 - (x / bi) ** 2) + 0.02 * math.cos(math.pi * x / bi)))
    prof.append((bi, st))
    v = []
    for yy in (yb - 0.15, yb):
        for (x, zz) in prof:
            t = (zz - st) / (z + 1.2 - st)
            v.append((x, yy + 0.12 * t, zz))
    m = len(prof)
    f = [tuple(range(m))[::-1], tuple(range(m, 2 * m))]
    for i in range(m):
        j = (i + 1) % m
        f.append((i, j, j + m, i + m))
    finish_mesh(f"{name} back", [R(q) for q in v], f, U, c)
    # cushion, inside the sides
    ci = side_t + 0.01
    hexa(f"{name} cushion", [(-wf / 2 + ci, yf + 0.01, st), (wf / 2 - ci, yf + 0.01, st), (wb / 2 - ci, yb - 0.14, st),
                             (-wb / 2 + ci, yb - 0.14, st),
                             (-wf / 2 + ci + 0.025, yf + 0.035, st + 0.09), (wf / 2 - ci - 0.025, yf + 0.035, st + 0.09),
                             (wb / 2 - ci - 0.025, yb - 0.165, st + 0.09), (-wb / 2 + ci + 0.025, yb - 0.165, st + 0.09)], U, c, R)
    # sides: one panel each (arm + wing), from the seat rail's bottom edge up; outline in side view
    side = [(yf + 0.01, rail), (yf + 0.01, z + 0.63), (yf + 0.30, z + 0.66), (yf + 0.36, z + 0.80),
            (yf + 0.43, z + 0.92), (yf + 0.52, z + 1.00), (yb - 0.06, z + 1.03), (yb + 0.02, z + 1.00),
            (yb + 0.02, rail)]
    for sd in (-1, 1):
        verts = []
        for inner in (False, True):
            for (yy, zz) in side:
                lift = max(0.0, zz - st) / (z + 1.05 - st)
                flare = 0.035 * lift + 0.02 * lift * (yb - yy) / d       # leans out slightly, more at the front top
                x = sd * (half_w(yy) + flare - (side_t if inner else 0.0))
                verts.append((x, yy + 0.08 * lift * (1 if yy > yf + 0.40 else 0.0), zz))
        k = len(side)
        f = [tuple(range(k))[::-1], tuple(range(k, 2 * k))]
        for i in range(k):
            j = (i + 1) % k
            f.append((i, j, j + k, i + k))
        finish_mesh(f"{name} side {sd} (arm and wing)", [R(q) for q in verts], f, U, c)
        # rolled arm along the top of the arm, ending in an outscrolled front
        segs = 10
        rx = sd * (half_w(yf + 0.15) - side_t / 2 + 0.02)
        rings = []
        for yy in (yf + 0.30, yf - 0.005):
            for kk in range(segs):
                a = 2 * math.pi * kk / segs
                rings.append((rx + 0.052 * math.cos(a), yy, z + 0.66 + 0.052 * math.sin(a)))
        fr = [((kk), (kk + 1) % segs, (kk + 1) % segs + segs, kk + segs) for kk in range(segs)]
        fr += [tuple(range(segs))[::-1], tuple(segs + kk for kk in range(segs))]
        finish_mesh(f"{name} rolled arm {sd}", [R(q) for q in rings], fr, U, c)
        sc = []
        for yy in (yf - 0.015, yf + 0.025):
            for kk in range(segs):
                a = 2 * math.pi * kk / segs
                sc.append((rx + sd * 0.025 + 0.068 * math.cos(a), yy, z + 0.645 + 0.068 * math.sin(a)))
        finish_mesh(f"{name} arm scroll {sd}", [R(q) for q in sc], fr, U, c)
    # legs: cabriole at the front, raked square legs behind, side stretchers
    for sx in (-1, 1):
        lx = sx * (wf / 2 - 0.07)
        loft_square(f"{name} cabriole leg", lx, yf + 0.07,
                    [(z + 0.0, -0.025, 0.030), (z + 0.03, -0.020, 0.018), (z + 0.07, 0.012, 0.016),
                     (z + 0.13, 0.010, 0.022), (z + 0.18, -0.028, 0.034), (z + 0.20, -0.012, 0.036)],
                    M["mahog"], c, R)
        cyl(f"{name} pad foot", lx, yf + 0.045, z, z + 0.018, 0.034, M["mahog"], c, seg=10, xf=R)
        bx_ = sx * (wb / 2 - 0.05)
        loft_square(f"{name} back leg", bx_, yb - 0.05, [(z, 0.06, 0.020), (z + 0.20, 0.0, 0.026)], M["mahog"], c, R)
        ax_, bxx = sx * (wf / 2 - 0.07), sx * (wb / 2 - 0.05)
        hexa(f"{name} stretcher", [(ax_ - 0.012, yf + 0.07, z + 0.08), (ax_ + 0.012, yf + 0.07, z + 0.08),
                                   (bxx + 0.012, yb - 0.05, z + 0.08), (bxx - 0.012, yb - 0.05, z + 0.08),
                                   (ax_ - 0.012, yf + 0.07, z + 0.105), (ax_ + 0.012, yf + 0.07, z + 0.105),
                                   (bxx + 0.012, yb - 0.05, z + 0.105), (bxx - 0.012, yb - 0.05, z + 0.105)],
             M["mahog"], c, R)


C_GAME = coll("Game versions (simple, for the Saturn)")


def chair_wing_game(name, cx, cy, ang):
    """The wing chair as the game draws it: seat, back, two sides (arm and wing), as rotated boxes
    whose faces export exactly. tools/level uses this instead of the detailed chair."""
    R = rot_z(cx, cy, ang)
    z = F0
    U = M["oxblood"]
    bx = [(-0.40, -0.35, z + 0.18, 0.40, 0.35, z + 0.46, U), (-0.31, 0.20, z + 0.46, 0.31, 0.36, z + 1.15, U)]
    for sd in (-1, 1):
        x0, x1 = sorted((sd * 0.31, sd * 0.40))
        bx.append((x0, -0.35, z + 0.46, x1, 0.36, z + 0.66, U))       # arm
        bx.append((x0, 0.02, z + 0.66, x1, 0.36, z + 1.05, U))        # wing
    for sx in (-1, 1):
        for sy in (-1, 1):
            bx.append((sx * 0.33 - 0.025, sy * 0.28 - 0.025, z, sx * 0.33 + 0.025, sy * 0.28 + 0.025, z + 0.18,
                       M["mahog"]))
    solid(name, bx, C_GAME, R)


def chair_side(name, cx, cy, ang, c):
    xf = rot_z(cx, cy, ang)
    zs = F0 + 0.47                                   # the seat's top: the back leans back above it
    rake = lambda p: xf((p[0], p[1] + max(0.0, p[2] - zs) * 0.14, p[2]))
    box(f"{name} seat", -0.24, -0.22, F0 + 0.42, 0.24, 0.22, zs, M["oxblood"], c, xf)
    for (lx, ly) in ((-0.21, -0.19), (0.21, -0.19), (-0.21, 0.19), (0.21, 0.19)):
        box(f"{name} leg", lx - 0.02, ly - 0.02, F0, lx + 0.02, ly + 0.02, F0 + 0.42, M["mahog"], c, xf)
    for sx in (-0.21, 0.21):
        box(f"{name} back post", sx - 0.02, 0.17, zs, sx + 0.02, 0.21, F0 + 1.00, M["mahog"], c, rake)
    for zz in (F0 + 0.70, F0 + 0.92):                # the rails stop at the posts' inner faces
        box(f"{name} back rail", -0.19, 0.175, zz, 0.19, 0.205, zz + 0.06, M["mahog"], c, rake)


cp = C_PROPS
# Scrooge's chair before the fire, and the one opposite where Marley sits
chair_wing("Scrooge's chair", BX - 1.45, OY0 - 0.40, math.radians(122), cs)        # faces the fire
chair_wing_game("Scrooge's chair (game)", BX - 1.45, OY0 - 0.40, math.radians(122))
# his nightcap over the chair's arm: its crown on the arm's top, its tail and tassel down the outside
_arm = rot_z(BX - 1.45, OY0 - 0.40, math.radians(122))
quad_mesh("Nightcap sprite (crown)", [rect_quad("z", F0 + 0.668, 0.27, 0.44, -0.30, -0.06, +1)], M["prop_nightcap_top"], cs, _arm)
quad_mesh("Nightcap sprite (tail)", [rect_quad("x", 0.412, -0.26, -0.08, F0 + 0.42, F0 + 0.665, +1)], M["prop_nightcap_tail"], cs, _arm)
# against the bedroom wall, just right of its door (as Scrooge sees it), turned to face his chair
chair_side("Chair opposite (Marley sits here)", 6.85, 4.45, math.radians(-19.5), cs)
# small table at his elbow (on the side away from the fire)
tx, ty = BX - 2.05, OY0 - 0.95
cyl("Elbow table top", tx, ty, F0 + 0.68, F0 + 0.71, 0.28, M["mahog"], cs, seg=24)
cyl("Elbow table pillar", tx, ty, F0 + 0.10, F0 + 0.68, 0.035, M["mahog"], cs)
for k in range(3):
    a = 2 * math.pi * k / 3
    box(f"Elbow table foot {k}", -0.02, 0.0, F0, 0.02, 0.28, F0 + 0.10, M["mahog"], cs, rot_z(tx, ty, a))
# writing table under the left window
wx, wy = BAYS[1], 0.80
box("Writing table top", wx - 0.45, wy - 0.30, F0 + 0.72, wx + 0.45, wy + 0.30, F0 + 0.76, M["mahog"], cs)
for (lx, ly) in ((-0.40, -0.25), (0.40, -0.25), (-0.40, 0.25), (0.40, 0.25)):
    box("Writing table leg", wx + lx - 0.025, wy + ly - 0.025, F0, wx + lx + 0.025, wy + ly + 0.025, F0 + 0.72, M["mahog"], cs)
# the sofa ("nobody under the sofa") against the lobby wall
sx0 = 2.475 + 0.10            # 10 cm off the wall (its back z-fought the paper; and it throws a shadow)
# (0.15 m along from where it was: it clipped the writing table)
_sofa = [(sx0 + 0.02, 1.15, F0 + 0.16, sx0 + 0.72, 2.85, F0 + 0.44, M["charcoal"]),
         (sx0 + 0.02, 1.15, F0 + 0.44, sx0 + 0.20, 2.85, F0 + 0.95, M["charcoal"])]
for yy in (1.15, 2.71):
    _sofa.append((sx0 + 0.02, yy, F0 + 0.44, sx0 + 0.72, yy + 0.14, F0 + 0.66, M["charcoal"]))
for (lx, ly) in ((0.06, 1.19), (0.66, 1.19), (0.06, 2.81), (0.66, 2.81)):
    _sofa.append((sx0 + lx - 0.025, ly - 0.025, F0, sx0 + lx + 0.025, ly + 0.025, F0 + 0.16, M["mahog"]))
solid("Sofa", _sofa, cs)

# lobby: coat pegs by the heavy door, his great-coat and hat
box("Peg rail", 0.227, 3.30, F0 + 1.70, 0.25, 4.60, F0 + 1.80, M["mahog"], C_LOBBY)
for py in (3.55, 4.05):
    cyl("Peg", 0.25, F0 + 1.75, py - 0.0, py + 0.0, 0.015, M["mahog"], C_LOBBY, axis="x") if False else \
        box("Peg", 0.25, py - 0.015, F0 + 1.73, 0.33, py + 0.015, F0 + 1.77, M["mahog"], C_LOBBY)
# his top hat on the first peg (the great-coat went; the second peg is where his open door swings)
# hung by its brim on the peg, crown out into the room and tipped a little down; six-sided
_tip = math.radians(12)
_d = (math.cos(_tip), 0.0, -math.sin(_tip))          # the hat's axis, brim to crown
_e1, _e2 = (0.0, 1.0, 0.0), (math.sin(_tip), 0.0, math.cos(_tip))
_hc = (0.25 + 0.012, 3.55, F0 + 1.70)                # brim centre, against the peg's end


def hat_part(name, h0, h1, r0, r1):
    """a six-sided frustum along the hat's axis, faces as quads (caps in two halves)"""
    P = lambda u, v, h: tuple(_hc[i] + u * _e1[i] + v * _e2[i] + h * _d[i] for i in range(3))
    ring = lambda h, r: [P(r * math.cos(k * math.pi / 3), r * math.sin(k * math.pi / 3), h) for k in range(6)]
    v = ring(h0, r0) + ring(h1, r1)
    f = [(3, 2, 1, 0), (0, 5, 4, 3), (6, 7, 8, 9), (9, 10, 11, 6)]
    f += [(k, (k + 1) % 6, (k + 1) % 6 + 6, k + 6) for k in range(6)]
    finish_mesh(name, v, f, M["charcoal"], C_LOBBY)


hat_part("Top hat brim", 0.0, 0.02, 0.17, 0.17)
hat_part("Top hat crown", 0.02, 0.18, 0.095, 0.105)

# bedroom: four-poster with curtains, the closet, the dressing-gown hanging "in a suspicious attitude"
# 10 cm off the wall (its head z-fought the headcloth behind it)
bx0, bx1, by0, by1 = 5.60, 7.62, 7.30 + DEEPER, 8.90 + DEEPER
CO = 0.13                    # the curtains hang this far out from the bed's sides and foot (they z-fought
                             # the posts and frame at 5 cm), the valance and tester's edge just outside them
# one solid: frame, mattress, bolster, posts and tester (overlapping boxes z-fought on the Saturn)
_bed = [(bx0, by0, F0 + 0.25, bx1, by1, F0 + 0.50, M["mahog"]),
        (bx0 + 0.03, by0 + 0.03, F0 + 0.50, bx1 - 0.03, by1 - 0.03, F0 + 0.72, M["greenwool"]),
        (bx1 - 0.40, by0 + 0.10, F0 + 0.72, bx1 - 0.10, by1 - 0.10, F0 + 0.86, M["ceiling"]),
        (bx0 - CO - 0.03, by0 - CO - 0.03, F0 + 2.30, bx1 + 0.06, by1 + CO + 0.03, F0 + 2.45, M["greenwool"])]
for (px, py) in ((bx0, by0), (bx1, by0), (bx0, by1), (bx1, by1)):
    _bed.append((px - 0.045, py - 0.045, F0, px + 0.045, py + 0.045, F0 + 2.30, M["mahog"]))
solid("Bed", _bed, C_BED)
def tied_curtain(name, px, py, ux, uy, nx, ny, tie, w_top, w_tie, w_bot, folds, depth, coll_):
    """Gathered curtain hanging from the tester rail at a post: (u) runs along the rail away from
    the post, (n) is the pleat depth direction. It's pinched in tight at the tie-back and falls
    in folds to the floor, an hourglass of pleats."""
    zt, zb = F0 + 2.28, F0 + 0.02
    prof = [(zt, w_top, depth), (tie + 0.55, (w_top + w_tie) / 2, depth * 0.85), (tie + 0.12, w_tie * 1.15, depth * 0.45),
            (tie, w_tie, depth * 0.3), (tie - 0.10, w_tie * 1.35, depth * 0.5), (zb + 0.45, w_bot * 0.85, depth * 0.85),
            (zb, w_bot, depth)]
    cols = folds * 2 + 1
    rows = []
    for (zz, w, dp) in prof:
        row = []
        for j in range(cols):
            sacross = j / (cols - 1) * w
            off = dp * (0.5 if j % 2 else -0.5) * (1.0 - 0.3 * (j / (cols - 1)))
            row.append((px + ux * sacross + nx * off, py + uy * sacross + ny * off, zz))
        rows.append(row)
    sheet(name, rows, M["greenwool"], coll_)
    # tie-back cord
    box(f"{name} tie-back", px + min(0, ux * w_tie) - 0.02, py + min(0, uy * w_tie) - 0.02, tie - 0.015,
        px + max(0, ux * w_tie) + 0.02, py + max(0, uy * w_tie) + 0.02, tie + 0.015, M["brass"], coll_)


# foot posts: curtains drawn tight back to the posts, along the sides and across the foot
tied_curtain("Bed curtain, foot left side", bx0 + 0.03, by0 - CO, 1, 0, 0, 1, F0 + 1.05, 0.55, 0.10, 0.32, 6, 0.07, C_BED)
tied_curtain("Bed curtain, foot right side", bx0 + 0.03, by1 + CO, 1, 0, 0, 1, F0 + 1.05, 0.55, 0.10, 0.32, 6, 0.07, C_BED)
tied_curtain("Bed curtain, foot (left half)", bx0 - CO, by0 + 0.03, 0, 1, 1, 0, F0 + 1.05, 0.45, 0.09, 0.28, 5, 0.06, C_BED)
tied_curtain("Bed curtain, foot (right half)", bx0 - CO, by1 - 0.03, 0, -1, 1, 0, F0 + 1.05, 0.45, 0.09, 0.28, 5, 0.06, C_BED)
# head posts: hanging more loosely beside the bolster
tied_curtain("Bed curtain, head left", bx1 - 0.03, by0 - CO, -1, 0, 0, 1, F0 + 1.15, 0.50, 0.22, 0.34, 6, 0.07, C_BED)
tied_curtain("Bed curtain, head right", bx1 - 0.03, by1 + CO, -1, 0, 0, 1, F0 + 1.15, 0.50, 0.22, 0.34, 6, 0.07, C_BED)
# headcloth against the wall, softly pleated
hc = []
for zz in (F0 + 2.28, F0 + 0.55):
    hc.append([(FX - 0.01 - (0.025 if j % 2 else 0.0), by0 + (by1 - by0) * j / 16, zz) for j in range(17)])
sheet("Bed headcloth", hc, M["greenwool"], C_BED)
# pleated valance round the tester
for (ax, a0, a1, fixed, out) in (("y", bx0 - CO, bx1, by0 - CO - 0.04, -1), ("y", bx0 - CO, bx1, by1 + CO + 0.04, +1),
                                 ("x", by0 - CO, by1 + CO, bx0 - CO - 0.04, -1)):
    nseg = int((a1 - a0) / 0.06)
    rows = []
    for zz in (F0 + 2.44, F0 + 2.16):
        row = []
        for j in range(nseg + 1):
            t = a0 + (a1 - a0) * j / nseg
            o = out * (0.018 if j % 2 else 0.0)
            row.append((t, fixed + o, zz) if ax == "y" else (fixed + o, t, zz))
        rows.append(row)
    sheet("Bed valance", rows, M["greenwool"], C_BED)
# a small portrait of Belle beside the door, "a fair young girl in a mourning-dress" (Stave 2): the
# girl he gave up for gain, kept where only he would see it
plane("Portrait of Belle sprite", "y", 4.975 + E + 0.02, 6.85 - 0.17, 6.85 + 0.17, F0 + 1.65, F0 + 2.105, +1, M["belle"], C_BED)
# the closet: a door let into the wall (a poster)
plane("Closet door sprite", "x", 4.075 + E + 0.01, 9.0 + DEEPER, 9.75 + DEEPER, F0, F0 + 2.0, +1, M["prop_closet_door"], C_BED)
# a washstand against the same wall: jug and basin on it (a billboard, level.json), a towel on its rail
_ws = [(4.075 + E, 7.55, F0 + 0.78, 4.55, 8.25, F0 + 0.82, M["mahog"])]
for (lx, ly) in ((4.10, 7.58), (4.50, 7.58), (4.10, 8.20), (4.50, 8.20)):
    _ws.append((lx - 0.02, ly - 0.02, F0, lx + 0.02, ly + 0.02, F0 + 0.78, M["mahog"]))
_ws.append((4.075 + E, 7.55, F0 + 0.20, 4.55, 8.25, F0 + 0.23, M["mahog"]))          # undershelf
solid("Washstand", _ws, C_BED)
plane("Towel sprite", "x", 4.55 + 0.012, 7.62, 7.90, F0 + 0.50, F0 + 0.80, +1, M["prop_towel"], C_BED)
# the bedside table at the bed's head, his repeater on it
solid("Bedside table", [(7.25, 7.28, F0 + 0.68, 7.65, 7.66, F0 + 0.71, M["mahog"]),
                        (7.28, 7.31, F0, 7.62, 7.63, F0 + 0.68, M["mahog"])], C_BED)
plane("Repeater watch sprite", "z", F0 + 0.714, 7.37, 7.53, 7.40, 7.56, +1, M["prop_watch"], C_BED)
# the dressing-gown is a sprite: a picture of it (transparent round it) on a plane just in front of
# the dado rail, which stops behind it (see the bedroom's finish)
# (its picture's proportions: 0.60 x 1.45 m, hung from the hook at its top)
plane("Dressing-gown sprite", "x", 4.075 + E + (0.06 if TRIM else 0.02), 6.02 - 0.30, 6.02 + 0.30, F0 + 0.55, F0 + 2.00, +1,
      M["gown"], C_BED)

# lumber-room: "Old fire-guard, old shoes, two fish-baskets, washing-stand on three legs, and a poker."
# Its story: these chambers "had once belonged to his deceased partner", so this was Marley's
# bedchamber. Scrooge lets it go cold and fills it with things he won't throw away. Its little
# fireplace on the party wall is dead; the fire-guard still stands before it and the poker leans
# on its jamb, because they belong to it. The washing-stand is left over from when someone slept
# here, the worn shoes are pushed under it, the fish-baskets are stacked in a corner "in case".
# Shutters closed. The one unheated room on the route.
cl = C_LUMBER
box("Lumber-room chimney breast (left of grate)", LX, lby0, F0, LX + 0.32, loy0, F1, M["structure"], cl)
box("Lumber-room chimney breast (right of grate)", LX, loy1, F0, LX + 0.32, lby1, F1, M["structure"], cl)
box("Lumber-room chimney breast (over the grate)", LX, loy0, loz, LX + 0.32, loy1, F1, M["structure"], cl)
box("Lumber-room firebox back", LX, loy0, F0, LX + 0.06, loy1, loz, M["coal"], cl)
# (the breast's limewash and skirting are part of the lumber-room's finish)
for yy, sg in ((loy0 + 0.001, +1), (loy1 - 0.001, -1)):
    plane("Lumber-room fire opening cheek", "y", yy, LX + 0.06, LX + 0.32, F0, loz, sg, M["coal"], cl)
plane("Lumber-room fire opening throat", "z", loz - 0.001, LX + 0.06, LX + 0.32, loy0, loy1, -1, M["coal"], cl)
plane("Lumber-room fire back", "x", LX + 0.06, loy0, loy1, F0, loz, +1, M["coal"], cl)
if TRIM:
    box("Plain stone surround jamb", LX + 0.322, loy0 - 0.14, F0, LX + 0.362, loy0, loz, M["portland"], cl)
    box("Plain stone surround jamb", LX + 0.322, loy1, F0, LX + 0.362, loy1 + 0.14, loz, M["portland"], cl)
    box("Plain stone surround head", LX + 0.322, loy0 - 0.14, loz, LX + 0.362, loy1 + 0.14, loz + 0.15, M["portland"], cl)
    box("Cold hearth", LX + 0.362, loy0 - 0.2, F0, LX + 0.62, loy1 + 0.2, F0 + 0.04, M["portland"], cl)
    plane("Lumber-room hearth in the opening", "z", F0 + 0.04, LX + 0.06, LX + 0.322, loy0, loy1, +1, M["portland"], cl)
else:
    _lf = LX + 0.32 + E                       # the breast's face: the surround, flush, its full width
    plane("Plain stone surround jamb L", "x", _lf, lby0 - E, loy0, F0, LSURR_TOP, +1, M["portland"], cl)
    plane("Plain stone surround jamb R", "x", _lf, loy1, lby1 + E, F0, LSURR_TOP, +1, M["portland"], cl)
    plane("Plain stone surround head", "x", _lf, loy0, loy1, loz, LSURR_TOP, +1, M["portland"], cl)
    plane("Cold hearth", "z", F0 + E, _lf, LX + 0.62, lby0 - E, lby1 + E, +1, M["portland"], cl)
    plane("Lumber-room hearth in the opening", "z", F0 + E, LX + 0.06, _lf, loy0, loy1, +1, M["portland"], cl)
box("Cold grate (empty)", LX + 0.10, loy0 + 0.08, F0 + 0.10, LX + 0.26, loy1 - 0.08, F0 + 0.13, M["iron"], cl)
for k in range(4):
    zz = F0 + 0.15 + k * 0.05
    box(f"Cold grate bar {k}", LX + 0.25, loy0 + 0.08, zz, LX + 0.26, loy1 - 0.08, zz + 0.01, M["iron"], cl)
box("Dead ash", LX + 0.11, loy0 + 0.10, F0 + 0.13, LX + 0.25, loy1 - 0.10, F0 + 0.15, M["structure"], cl)
# the old fire-guard still stands before the dead grate
fgx = LX + 0.66
for yy in (loy0 - 0.12, loy1 + 0.095):
    box("Old fire-guard post", fgx, yy, F0, fgx + 0.025, yy + 0.025, F0 + 0.55, M["iron"], cl)
box("Old fire-guard top rail", fgx, loy0 - 0.12, F0 + 0.525, fgx + 0.025, loy1 + 0.12, F0 + 0.55, M["iron"], cl)
for k in range(9):
    yy = loy0 - 0.10 + k * 0.10
    box("Fire-guard bar", fgx + 0.004, yy, F0 + 0.02, fgx + 0.02, yy + 0.012, F0 + 0.53, M["iron"], cl)
box("Old fire-guard rail", fgx, loy0 - 0.12, F0 + 0.30, fgx + 0.025, loy1 + 0.12, F0 + 0.325, M["iron"], cl)
# the poker leans on the surround's jamb
plane("Poker sprite", "x", LX + 0.32 + E + 0.01, loy1 + 0.04, loy1 + 0.30, F0, F0 + 0.78, +1, M["prop_poker"], cl)
# the washing-stand on three legs in the corner by the window, worn shoes pushed beneath it
wsx, wsy = 1.95, 0.55
for k in range(3):
    a = 2 * math.pi * k / 3 + 0.4
    box(f"Washing-stand leg {k}", -0.015, 0.15, F0, 0.015, 0.18, F0 + 0.80, M["mahog"], cl, rot_z(wsx, wsy, a))
cyl("Washing-stand ring (basin long gone)", wsx, wsy, F0 + 0.78, F0 + 0.82, 0.20, M["mahog"], cl, seg=20)
cyl("Washing-stand undershelf", wsx, wsy, F0 + 0.30, F0 + 0.32, 0.14, M["mahog"], cl, seg=20)
plane("Old shoe sprite", "z", F0 + 0.004, wsx - 0.22, wsx + 0.08, wsy + 0.10, wsy + 0.30, +1, M["prop_shoe"], cl)
# two fish-baskets, stacked askew in the far corner, "in case"
cyl("Fish-basket", 0.55, 2.52, F0, F0 + 0.28, 0.22, M["wicker"], cl, r1=0.26)
tilt = lambda q: (q[0] + (q[2] - F0 - 0.28) * 0.15, q[1], q[2])
cyl("Fish-basket (stacked)", 0.52, 2.50, F0 + 0.28, F0 + 0.53, 0.20, M["wicker"], cl, r1=0.24, xf=tilt)


# ------------------------------------------------------------------ labels for the plans


def label(text, x, y, z, size, rot=0.0):
    cu = bpy.data.curves.new(text, type="FONT")
    cu.body = text
    cu.size = size
    cu.align_x = "CENTER"
    cu.align_y = "CENTER"
    ob = bpy.data.objects.new("Label: " + text.replace("\n", " "), cu)
    ob.location = (x, y, z + 0.01)
    ob.rotation_euler = (0, 0, rot)
    ob.data.materials.append(M["label"])
    C_LABELS.objects.link(ob)


label("HALL\n(stone flags)", 1.6, 3.2, G0, 0.22)
label("FRONT DOOR", 1.25, 0.55, G0, 0.13)
label("STAIRS UP", 1.1, 7.2 + DEEPER, G0, 0.16, math.pi / 2)
label("cellar door", 3.70, 5.8 + DEEPER, G0, 0.10, math.pi / 2)
label("office (closed)", 3.55, 2.3, G0, 0.10, math.pi / 2)
label("office (closed)", 3.70, 8.05 + DEEPER, G0, 0.10, math.pi / 2)
label("LANDING", 2.0, 5.4, F0, 0.16)
label("LOBBY", 1.2, 3.75, F0, 0.18)
label("LUMBER-ROOM", 1.25, 1.8, F0, 0.16)
label("SITTING-ROOM", 4.6, 3.3, F0, 0.26)
label("BEDROOM", 5.2, 6.4, F0, 0.22)

# ------------------------------------------------------------------ lights and cameras
world = bpy.data.worlds.new("World")
world.use_nodes = True
bg = world.node_tree.nodes.get("Background")
scene.world = world

LIGHTS = []


def point(name, loc, rgb, watts, radius=0.03):
    ld = bpy.data.lights.new(name, "POINT")
    ld.color = rgb
    ld.energy = watts
    ld.shadow_soft_size = radius
    ob = bpy.data.objects.new(name, ld)
    ob.location = loc
    scene.collection.objects.link(ob)
    LIGHTS.append(ob)
    return ob


fire = point("Fire glow (low fire)", (BX + 0.25, (OY0 + OY1) / 2, F0 + 0.30), (1.0, 0.45, 0.15), 25.0, 0.1)
candle = point("Candle (carried)", (0, 0, 0), (1.0, 0.62, 0.30), 18.0, 0.015)
moon = []
for i, b in enumerate(BAYS[1:]):
    ad = bpy.data.lights.new(f"Moonlight {i}", "AREA")
    ad.color = (0.55, 0.65, 1.0)
    ad.energy = 6.0
    ad.size = 1.0
    ob = bpy.data.objects.new(f"Moonlight {i}", ad)
    ob.location = (b, -0.30, F0 + 1.9)
    ob.rotation_euler = (math.radians(-70), 0, 0)
    scene.collection.objects.link(ob)
    moon.append(ob)

ROUTE = [  # name, eye position, look-at target
    ("01 inside the front door", (1.25, 0.75, 1.60), (1.55, 6.5, 1.35)),
    ("02 back of the front door", (1.70, 3.60, 1.60), (1.22, 0.25, 1.45)),
    ("03 foot of the stairs", (1.15, 5.15, 1.60), (1.05, 9.0 + DEEPER, 2.6)),
    ("04 half-landing", (1.10, 9.30 + DEEPER, HALF1 + 1.60), (3.0, 6.0 + DEEPER, F0 + 1.0)),
    ("05 landing, Scrooge's door", (3.20, 5.60, F0 + 1.60), (1.10, 4.90, F0 + 1.15)),
    ("05b the rotten stair up", (1.15, 6.55 + DEEPER, F0 + 0.66 + 1.60), (1.00, 8.6 + DEEPER, F0 + 1.0)),
    ("06 lobby", (1.10, 4.55, F0 + 1.60), (2.40, 3.50, F0 + 1.10)),
    ("07 sitting-room from the door", (2.80, 4.10, F0 + 1.60), (7.60, 2.50, F0 + 0.80)),
    ("08 by the fire", (5.40, 1.00, F0 + 1.50), (7.20, 3.40, F0 + 0.80)),
    ("09 into the bedroom", (5.95, 5.25, F0 + 1.60), (6.70, 8.60 + DEEPER, F0 + 0.90)),
    ("10 lumber-room", (1.10, 2.75, F0 + 1.60), (1.35, 0.50, F0 + 0.50)),
    ("11 the fireside chairs", (4.70, 2.55, F0 + 1.35), (7.00, 2.40, F0 + 0.55)),
    ("12 Scrooge's chair, side", (5.85, 0.45, F0 + 1.10), (5.90, 1.80, F0 + 0.55)),
]


def look_at(ob, target):
    from mathutils import Vector
    d = Vector(target) - ob.location
    ob.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()


cams = []
for name, eye, tgt in ROUTE:
    cd = bpy.data.cameras.new(name)
    cd.lens = 18
    cd.clip_start = 0.05
    ob = bpy.data.objects.new("Camera " + name, cd)
    ob.location = eye
    look_at(ob, tgt)
    scene.collection.objects.link(ob)
    cams.append((name, ob, eye, tgt))

engines = [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items]
scene.render.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in engines else "BLENDER_EEVEE"
try:
    scene.eevee.taa_render_samples = 48
    scene.eevee.use_shadows = True
    scene.eevee.use_raytracing = True
except Exception:
    pass
scene.view_settings.view_transform = "AgX" if "AgX" in [t.identifier for t in
                                                         bpy.types.ColorManagedViewSettings.bl_rna.properties["view_transform"].enum_items] else "Filmic"
scene.render.image_settings.file_format = "JPEG"
scene.render.image_settings.quality = 88

# save + export before rendering
import json as _json                                       # noqa: E402
_json.dump(KNOBS, open(os.path.join(OUT, "knobs.json"), "w"), indent=1)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "scrooges_house_map.blend"), compress=True)
fonts = [o for o in bpy.data.objects if o.type == "FONT"]
for ob in fonts:
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = ob
    ob.select_set(True)
    bpy.ops.object.convert(target="MESH")
bpy.ops.export_scene.fbx(filepath=os.path.join(OUT, "scrooges_house_map.fbx"), use_selection=False,
                         object_types={"MESH", "LIGHT", "CAMERA"}, apply_unit_scale=True,
                         path_mode="RELATIVE", axis_forward="-Z", axis_up="Y")


def set_mode(mood):
    if mood:
        bg.inputs["Color"].default_value = (0.003, 0.004, 0.008, 1)
        bg.inputs["Strength"].default_value = 1.0
        for l in LIGHTS:
            l.hide_render = False
        for m_ in moon:
            m_.hide_render = False
    else:
        bg.inputs["Color"].default_value = (0.85, 0.85, 0.85, 1)
        bg.inputs["Strength"].default_value = 1.6
        for l in LIGHTS:
            l.hide_render = l is not fire
        for m_ in moon:
            m_.hide_render = True


C_GAME.hide_render = True        # the game versions never appear in the reference renders
C_LABELS.hide_render = True
scene.render.resolution_x, scene.render.resolution_y = 1280, 720
for name, ob, eye, tgt in cams:
    scene.camera = ob
    from mathutils import Vector
    fwd = (Vector(tgt) - Vector(eye)).normalized()
    right = fwd.cross(Vector((0, 0, 1))).normalized()
    candle.location = Vector(eye) + fwd * 0.45 + right * 0.17 + Vector((0, 0, -0.10))
    for mood in (True, False):
        set_mode(mood)
        scene.render.filepath = os.path.join(PREV, f"{name.replace(' ', '_').replace(',', '')}_{'candle' if mood else 'neutral'}.jpg")
        bpy.ops.render.render(write_still=True)

# plans: orthographic from above with ceilings and upper parts hidden
set_mode(False)
for l in LIGHTS:
    l.hide_render = True
C_LABELS.hide_render = False
plan_cam = bpy.data.cameras.new("plan")
plan_cam.type = "ORTHO"
plan_cam.ortho_scale = 11.0
po = bpy.data.objects.new("Camera plan", plan_cam)
po.location = (4.0, 5.0, 30.0)
scene.collection.objects.link(po)
scene.camera = po
scene.render.resolution_x, scene.render.resolution_y = 1000, 1200
hide_for = {
    "ground": [C_CEIL_G, C_CEIL_F, C_CEIL_S, C_LOBBY, C_SIT, C_BED, C_LUMBER],
    "first": [C_CEIL_F, C_CEIL_S],
}
# objects above each cut height are hidden per object
for lvl, cut_z in (("ground", G1 - 0.05), ("first", F1 - 0.05)):
    hidden = []
    for ob in bpy.data.objects:
        if ob.type in ("MESH", "FONT", "CURVE"):
            zs = [(ob.matrix_world @ v.co).z for v in ob.data.vertices] if ob.type == "MESH" else [ob.location.z]
            if min(zs) > cut_z or (ob.type == "MESH" and "ceiling" in ob.name.lower() and max(zs) > cut_z - 0.3):
                ob.hide_render = True
                hidden.append(ob)
            elif ob.type == "MESH" and max(zs) > cut_z:
                # tall things (walls) stay; they read as the cut
                pass
    scene.render.filepath = os.path.join(PREV, f"plan_{lvl}_floor.jpg")
    bpy.ops.render.render(write_still=True)
    for ob in hidden:
        ob.hide_render = False
C_LABELS.hide_render = True
import json as _json                                       # noqa: E402
_json.dump(KNOBS, open(os.path.join(OUT, "knobs.json"), "w"), indent=1)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "scrooges_house_map.blend"), compress=True)
try:
    os.remove(os.path.join(OUT, "scrooges_house_map.blend1"))
except OSError:
    pass
print("DONE", len(bpy.data.objects), "objects")
