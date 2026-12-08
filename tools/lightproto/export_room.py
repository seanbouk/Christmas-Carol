"""Export everything the Saturn room program needs as C arrays: geometry, lighting links,
a baked visibility grid for the hand-held candle, and lookup tables.

Writes saturn/room/gen/room_data.{c,h}. Positions are Q10 (1024 = 1 m).
"""
import math
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from run import World, TEX_K  # noqa: E402
from raycast import occluded  # noqa: E402
from scene import ROOM, albedo  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUT = os.environ.get("LP_OUT") or os.path.join(ROOT, "saturn", "room", "gen")   # LP_OUT: test variants

Q = 1024
# Flame height: held low by default; C (held) raises it. Visibility is baked at both heights and
# blended by how far the candle is raised.
CANDLE_Y_LO = 1.35
CANDLE_Y_HI = 1.65
CANDLE_RADIUS = 0.06
GRID_STEP = 0.5          # candle-visibility grid; 0.25 m looked the same in the room (A/B 2026-12-08)
GRID_X0, GRID_Z0 = 0.0, 0.0
LUT_SIZE = 4096            # falloff LUT indexed by distance^2 in 1/64 m^2
TEX_BUDGET = 360 * 1024    # bytes of VDP1 VRAM for quad textures (RGB 16-bit)
TEX_MAX_DENSITY = 32       # texels per metre at most

# Furniture footprints the player can't walk into (x0, z0, x1, z1), before padding.
OBSTACLES = [
    (3.30, 2.00, 4.40, 2.80),   # table
    (0.75, 1.00, 1.50, 1.60),   # chair
    (0.00, 2.60, 0.50, 3.80),   # cupboard
    (1.55, 0.00, 3.45, 0.85),   # fireplace + hearth
]
PLAYER_RADIUS = 0.30


def carray(ctype, name, arr, per_line=16):
    arr = np.asarray(arr).reshape(-1)
    body = "\n".join("    " + ", ".join(str(int(v)) for v in arr[i:i + per_line]) + ","
                     for i in range(0, len(arr), per_line))
    return f"const {ctype} {name}[{len(arr)}] = {{\n{body}\n}};\n"


def bake_visibility(world, candle_y):
    """Soft visibility (0..3) from each candle grid point to each vertex."""
    W, _, D = ROOM
    gx = int(round((W - GRID_X0) / GRID_STEP)) + 1
    gz = int(round((D - GRID_Z0) / GRID_STEP)) + 1
    o = world.vprobe
    nv = len(o)
    samples = world.light_samples * CANDLE_RADIUS * 0.8
    vis = np.zeros((gz, gx, nv), np.uint8)
    for iz in range(gz):
        for ix in range(gx):
            c = np.array([GRID_X0 + ix * GRID_STEP, candle_y, GRID_Z0 + iz * GRID_STEP])
            lp = c[None, None] + samples[:, None]            # (S,1,3)
            v = (lp - o[None]).reshape(-1, 3)
            dist = np.linalg.norm(v, axis=1)
            d = v / np.maximum(dist, 1e-6)[:, None]
            oo = np.tile(o, (len(samples), 1))
            blocked = occluded(oo, d, dist - 1e-3, world.quads).reshape(len(samples), nv)
            vis[iz, ix] = np.round((1 - blocked.mean(0)) * 3).astype(np.uint8)
    return gx, gz, vis


def pack2(vis):
    """Pack 2-bit values, 4 per byte, low bits first, per grid cell."""
    gz, gx, nv = vis.shape
    stride = (nv + 3) // 4
    padded = np.zeros((gz, gx, stride * 4), np.uint8)
    padded[..., :nv] = vis
    p = padded.reshape(gz, gx, stride, 4)
    return stride, (p[..., 0] | (p[..., 1] << 2) | (p[..., 2] << 4) | (p[..., 3] << 6)).astype(np.uint8)


def main():
    t0 = time.time()
    world = World()
    d = world.data
    faces = world.faces
    fi = d["face_info"]                       # nu, nv, patch_base, vert_base
    nf, nv, np_ = len(faces), len(world.vpos), len(d["patch_cluster"])

    face_vert_start = list(fi[:, 3]) + [nv]
    face_quad_start = list(fi[:, 2]) + [np_]
    face_axis = [f["axis"] for f in faces]
    face_sign = [f["sign"] for f in faces]
    face_coord = [round(f["coord"] * Q) for f in faces]
    vert_face = np.zeros(nv, np.uint8)
    for k in range(nf):
        vert_face[face_vert_start[k]:face_vert_start[k + 1]] = k

    corners = d["patch_corners"]               # v00, v10, v01, v11
    quad_verts = corners[:, [0, 1, 3, 2]]      # VDP1 order A, B, C, D
    # One texture per quad, baked from the procedural materials over exactly that quad's patch
    # of surface (VDP1 sprites show their whole texture, there are no UVs). Texels are stored at
    # double brightness for the x2/VDP2 system. The quad's mean colour drives the gouraud.
    pf = d["patch_face"]
    vpos = world.vpos
    lens = []
    for q in range(np_):
        f = faces[pf[q]]
        a, b, c = vpos[corners[q, 0]], vpos[corners[q, 1]], vpos[corners[q, 2]]   # v00, v10, v01
        lens.append((np.linalg.norm(b - a), np.linalg.norm(c - a)))
    lens = np.array(lens)
    density = min(TEX_MAX_DENSITY, math.sqrt(TEX_BUDGET / 2 / (lens[:, 0] * lens[:, 1]).sum()) * 0.9)
    tex_chunks, tex_off, tex_w, tex_h, means = [], [], [], [], []
    off = 0
    for q in range(np_):
        f = faces[pf[q]]
        lu, lv = lens[q]
        w = int(min(504, max(8, 8 * math.ceil(lu * density / 8))))
        h = int(min(255, max(4, round(lv * density))))
        a, b, c = vpos[corners[q, 0]], vpos[corners[q, 1]], vpos[corners[q, 2]]
        tx = (np.arange(w) + 0.5) / w
        ty = (np.arange(h) + 0.5) / h
        pts = a[None, None] + tx[None, :, None] * (b - a)[None, None] + ty[:, None, None] * (c - a)[None, None]
        alb = albedo(f["mat"], pts.reshape(-1, 3)).reshape(h, w, 3)
        t5 = np.clip(np.round(alb * TEX_K * 2), 0, 31).astype(np.uint16)          # doubled
        rgb = 0x8000 | (t5[..., 2] << 10) | (t5[..., 1] << 5) | t5[..., 0]
        tex_chunks.append(rgb.ravel())
        tex_off.append(off)
        tex_w.append(w)
        tex_h.append(h)
        means.append(t5.reshape(-1, 3).mean(0) / 2)                              # back to x1 units
        off += w * h
    tex = np.concatenate(tex_chunks).astype(np.uint16)
    quad_colour = np.clip(np.round(np.array(means)), 0, 31).astype(np.uint8)
    print(f"textures: {density:.1f} texels/m, {tex.size * 2 // 1024} KiB")

    adj = np.full((nv, 4), 0xFFFF, np.uint16)
    fill = np.zeros(nv, int)
    for p in range(np_):
        for v in corners[p]:
            adj[v, fill[v]] = p
            fill[v] += 1

    # Clusters (the bounce senders): centre, normal and area, so moving objects (Scrooge's
    # arm, later the ghost) can gather the slave's bounce light into a light probe.
    ncl = int(d["nclusters"])
    pc = d["patch_cluster"]
    pcen = world.vpos[corners].mean(axis=1)
    parea = np.array([np.linalg.norm(world.vpos[c[1]] - world.vpos[c[0]]) *
                      np.linalg.norm(world.vpos[c[2]] - world.vpos[c[0]]) for c in corners])
    carea = np.zeros(ncl)
    np.add.at(carea, pc, parea)
    ccen = np.zeros((ncl, 3))
    np.add.at(ccen, pc, pcen * parea[:, None])
    ccen /= np.maximum(carea, 1e-9)[:, None]
    cl_face = np.zeros(ncl, int)
    cl_face[pc] = d["patch_face"]
    cl_axis = np.array([faces[k]["axis"] for k in cl_face], np.uint8)
    cl_sign = np.array([faces[k]["sign"] for k in cl_face], np.int8)

    # two layers, low then raised; the 0.5 m test grid is every other sample of this 0.25 m one
    gx, gz, vis_lo = bake_visibility(world, CANDLE_Y_LO)
    _, _, vis_hi = bake_visibility(world, CANDLE_Y_HI)
    stride, packed_lo = pack2(vis_lo)
    _, packed_hi = pack2(vis_hi)
    packed = np.concatenate([packed_lo.ravel(), packed_hi.ravel()])

    r2 = CANDLE_RADIUS ** 2
    d2 = (np.arange(LUT_SIZE) + 0.5) / 64.0
    lut = np.clip(np.round(65536.0 / (np.sqrt(d2) * (d2 + r2))), 0, 2**31 - 1).astype(np.int64)

    # light-probe gather LUT: 1/(pi d^4) * 2^20, d clamped to >= 0.3 m, indexed like the falloff LUT
    d2p = np.maximum((np.arange(LUT_SIZE) + 0.5) / 64.0, 0.09)
    probe_lut = np.clip(np.round(2 ** 20 / (np.pi * d2p * d2p)), 0, 2 ** 31 - 1).astype(np.int64)

    sin_table = np.round(np.sin(np.arange(1024) * 2 * np.pi / 1024) * 16384).astype(np.int16)

    pad = PLAYER_RADIUS
    obst = np.array([[round((a - pad) * Q), round((b - pad) * Q), round((c + pad) * Q), round((e + pad) * Q)]
                     for a, b, c, e in OBSTACLES])

    os.makedirs(OUT, exist_ok=True)
    arrays = [
        # lighting system
        ("uint32_t", "room_link_start", d["link_start"]),
        ("uint16_t", "room_link_cluster", d["link_cluster"]),
        ("int16_t", "room_link_weight", d["link_weight"]),
        ("uint16_t", "room_patch_cluster", d["patch_cluster"]),
        ("int16_t", "room_patch_share", d["patch_share"]),
        ("int16_t", "room_patch_albedo", d["patch_albedo"]),
        # geometry
        ("int16_t", "room_vert_pos", np.round(world.vpos * Q).astype(np.int32)),
        ("uint8_t", "room_vert_face", vert_face),
        ("uint16_t", "room_vert_patches", adj),
        ("uint8_t", "room_face_axis", face_axis),
        ("int8_t", "room_face_sign", face_sign),
        ("int16_t", "room_face_coord", face_coord),
        ("uint16_t", "room_face_vert_start", face_vert_start),
        ("uint16_t", "room_face_quad_start", face_quad_start),
        ("uint8_t", "room_face_nu", fi[:, 0]),   # quads across; a face's vertices are (nu+1) x (nv+1), row by row
        ("uint8_t", "room_face_nv", fi[:, 1]),
        ("uint16_t", "room_quad_verts", quad_verts),
        ("uint8_t", "room_quad_colour", quad_colour),
        ("uint16_t", "room_tex", tex),
        ("uint32_t", "room_quad_tex_off", np.array(tex_off, np.uint32)),
        ("uint16_t", "room_quad_tex_w", np.array(tex_w, np.uint16)),
        ("uint8_t", "room_quad_tex_h", np.array(tex_h, np.uint8)),
        ("int16_t", "room_obstacles", obst),
        ("int16_t", "room_cluster_pos", np.round(ccen * Q).astype(np.int32)),
        ("uint8_t", "room_cluster_axis", cl_axis),
        ("int8_t", "room_cluster_sign", cl_sign),
        ("uint16_t", "room_cluster_area", np.clip(np.round(carea * 256), 1, 65535).astype(np.uint32)),   # Q8 m^2
        # candle
        ("uint8_t", "room_candle_vis", packed),
        ("int32_t", "room_candle_falloff", lut),
        ("int32_t", "room_probe_lut", probe_lut),
        # maths
        ("int16_t", "room_sin", sin_table),
    ]
    with open(os.path.join(OUT, "room_data.h"), "w") as f:
        f.write("/* Generated by tools/lightproto/export_room.py; do not edit. */\n")
        f.write("#ifndef ROOM_DATA_H\n#define ROOM_DATA_H\n#include <stdint.h>\n\n")
        defs = dict(ROOM_NUM_PATCHES=np_, ROOM_NUM_CLUSTERS=int(d["nclusters"]),
                    ROOM_NUM_LINKS=len(d["link_cluster"]), ROOM_NUM_VERTS=nv, ROOM_NUM_FACES=nf,
                    ROOM_NUM_QUADS=np_, ROOM_NUM_OBSTACLES=len(OBSTACLES),
                    ROOM_W=round(ROOM[0] * Q), ROOM_H=round(ROOM[1] * Q), ROOM_D=round(ROOM[2] * Q),
                    ROOM_PLAYER_RADIUS=round(PLAYER_RADIUS * Q),
                    ROOM_CANDLE_Y_LO=round(CANDLE_Y_LO * Q), ROOM_CANDLE_Y_HI=round(CANDLE_Y_HI * Q),
                    ROOM_GRID_X0=round(GRID_X0 * Q),
                    ROOM_GRID_Z0=round(GRID_Z0 * Q), ROOM_GRID_STEP=round(GRID_STEP * Q),
                    ROOM_MAX_GRID=int(fi[:, :2].max()) + 1, ROOM_GRID_NX=gx, ROOM_GRID_NZ=gz, ROOM_VIS_STRIDE=stride, ROOM_FALLOFF_SIZE=LUT_SIZE,
                    ROOM_TEX_BYTES=int(tex.size * 2))
        for k, v in defs.items():
            f.write(f"#define {k} {v}\n")
        f.write("\n")
        for ctype, name, arr in arrays:
            f.write(f"extern const {ctype} {name}[{np.asarray(arr).size}];\n")
        f.write("\n#endif\n")
    with open(os.path.join(OUT, "room_data.c"), "w") as f:
        f.write('/* Generated by tools/lightproto/export_room.py; do not edit. */\n#include "room_data.h"\n\n')
        for ctype, name, arr in arrays:
            f.write(carray(ctype, name, arr))
    size = sum(np.asarray(a).size * {"uint8_t": 1, "int8_t": 1, "int16_t": 2, "uint16_t": 2,
                                     "int32_t": 4, "uint32_t": 4}[t] for t, _, a in arrays)
    print(f"wrote {OUT}: {nv} verts, {np_} quads, {nf} faces, vis grid {gx}x{gz} "
          f"({packed.size // 1024} KiB), total ~{size // 1024} KiB, {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
