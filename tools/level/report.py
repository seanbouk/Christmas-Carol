"""Cells / PVS / budgets report for the walk-mesh prototype.

  python tools/level/report.py build/level docs/experiments/walkmesh

Reads geom.json (game-quad estimate), walk.json (walk mesh + samples) and vis.json (ray results)
and works out:
  - which quads are ever visible (the rest are cut, like the room's hidden-face cut)
  - each cell's potentially visible set (PVS)
  - quads the renderer would draw per view: cell PVS + frustum, worst case over 16 headings
  - candle-shadow data: per candle sample, 2 bits for each vertex its cell's candle set holds
  - texture memory: unique bakes vs shared tiling textures
"""
import json
import math
import os
import sys
from collections import Counter, defaultdict

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, os.path.dirname(__file__))
from walkmesh import CELLS, cell_of, FLAT, FLIGHTS  # noqa: E402

BUILD = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "build/level")
DOCS = os.path.abspath(sys.argv[2] if len(sys.argv) > 2 else "docs/experiments/walkmesh")

FOCAL, W, H = 197.0, 320, 224
HFOV = math.atan(W / 2 / FOCAL)
VFOV = math.atan(H / 2 / FOCAL)
PITCH = math.radians(-8)
NEAR = 0.15
HEADINGS = 16
TEXELS = 32                     # per metre, as the room
VRAM_TEX = 360 * 1024           # VDP1 VRAM left for textures
GRID = 0.8

geom = json.load(open(os.path.join(BUILD, "geom.json")))
walk = json.load(open(os.path.join(BUILD, "walk.json")))
vis = json.load(open(os.path.join(BUILD, "vis.json")))
quads = geom["quads"]
NQ = len(quads)
P = np.array([q["p"] for q in quads])                 # (NQ, 4, 3)
C = P.mean(axis=1)
RAD = np.linalg.norm(P - C[:, None], axis=2).max(axis=1)
AREA = np.linalg.norm(np.cross(P[:, 1] - P[:, 0], P[:, 3] - P[:, 0]), axis=1)
qcell = np.array([cell_of(c[0], c[1], c[2]) for c in C])
eye = np.array(walk["eye_samples"])
eye_cell = np.array([m["cell"] for m in walk["eye_meta"]])
NC = len(CELLS)
cname = [c[0] for c in CELLS]

ever = np.zeros(NQ, bool)
for v in vis["eye_vis"]:
    ever[v] = True
print(f"quads exported {NQ}, ever visible {ever.sum()} ({100 * ever.mean():.0f}%)")

# ---------------------------------------------------------------- cells and PVS
pvs = [np.zeros(NQ, bool) for _ in range(NC)]
for s, v in enumerate(vis["eye_vis"]):
    pvs[eye_cell[s]][v] = True
cell_quads = [int(((qcell == c) & ever).sum()) for c in range(NC)]
pvs_cells = []
for c in range(NC):
    seen = Counter(qcell[pvs[c]])
    pvs_cells.append({cname[k]: n for k, n in seen.items() if k >= 0})


def frustum_mask(e, yaw, pitch=PITCH):
    f = np.array([math.cos(yaw) * math.cos(pitch), math.sin(yaw) * math.cos(pitch), math.sin(pitch)])
    r = np.array([math.sin(yaw), -math.cos(yaw), 0.0])
    u = np.cross(r, f)
    d = C - e
    z = d @ f
    x = d @ r
    y = d @ u
    ok = z > NEAR - RAD
    # sphere vs side planes
    for (a, comp, half) in ((x, 0, HFOV), (y, 1, VFOV)):
        cs, sn = math.cos(half), math.sin(half)
        ok &= (a * cs - z * sn) < RAD       # right / top
        ok &= (-a * cs - z * sn) < RAD      # left / bottom
    return ok


eye_poly = np.array([m["poly"] for m in walk["eye_meta"]])
npoly = len(walk["walk"]["polys"])
pvs_poly = [np.zeros(NQ, bool) for _ in range(npoly)]
for s, v in enumerate(vis["eye_vis"]):
    pvs_poly[eye_poly[s]][v] = True
draw_pvs, draw_exact, draw_poly = [], [], []
for s, e in enumerate(eye):
    exact = np.zeros(NQ, bool)
    exact[vis["eye_vis"][s]] = True
    cellset = pvs[eye_cell[s]]
    polyset = pvs_poly[eye_poly[s]]
    best_p, best_e, best_q = 0, 0, 0
    for h in range(HEADINGS):
        fm = frustum_mask(e, 2 * math.pi * h / HEADINGS)
        best_p = max(best_p, int((fm & cellset).sum()))
        best_e = max(best_e, int((fm & exact).sum()))
        best_q = max(best_q, int((fm & polyset).sum()))
    draw_pvs.append(best_p)
    draw_exact.append(best_e)
    draw_poly.append(best_q)
draw_pvs, draw_exact, draw_poly = np.array(draw_pvs), np.array(draw_exact), np.array(draw_poly)
pvs_poly_bytes = npoly * ((int(ever.sum()) + 7) // 8)

# ---------------------------------------------------------------- candle visibility data
cmeta = walk["cand_meta"]
cvis = vis["cand_vis"]
cand_set = defaultdict(set)
for m, v in zip(cmeta, cvis):
    cand_set[m["cell"]].update(v)
bits_dense = sum(len(cand_set[m["cell"]]) * 2 for m in cmeta)
sparse_bytes = sum(len(v) * 2 for v in cvis)          # vertex index (12 bits) + 2-bit vis in 16 bits
n_low = sum(1 for m in cmeta if m["h"] == "low")

# ---------------------------------------------------------------- texture memory
mats = Counter()
full = Counter()
for k in np.nonzero(ever)[0]:
    q = quads[k]
    mats[q["mat"]] += AREA[k]
    e1 = np.linalg.norm(P[k, 1] - P[k, 0])
    e2 = np.linalg.norm(P[k, 3] - P[k, 0])
    full[q["mat"], abs(e1 - GRID) < 0.01 and abs(e2 - GRID) < 0.01] += 1
TILE_WORDS = ("Wallpaper", "panelling", "Ceiling", "Floorboards", "Stone flags", "Limewash")
TILE_MATS = {m for m in mats if any(wd in m for wd in TILE_WORDS)}
area_vis = AREA[ever].sum()
unique_bytes = area_vis * TEXELS * TEXELS * 2
# Sharing rule: tiling materials (papers, boards, flags, limewash, panelling, ceilings) are stored
# once as strips one quad wide (0.8 m, and 1.6 m for coarse quads) and 3.2 m long, in 4 variants.
# A quad whose width is a whole strip can point its character address at any row of the strip,
# so its other side may be any length (VDP1 has no UVs, but a start-address offset is a free crop
# along one axis). Quads cut short in both directions, and everything else, get unique bakes.
def tex_bytes(mask, texels):
    strips, uniq = set(), 0.0
    for k in np.nonzero(mask)[0]:
        q = quads[k]
        e1 = np.linalg.norm(P[k, 1] - P[k, 0])
        e2 = np.linalg.norm(P[k, 3] - P[k, 0])
        whole = [g for g in (GRID, 2 * GRID) if abs(e1 - g) < 0.01 or abs(e2 - g) < 0.01]
        if q["mat"] in TILE_MATS and whole:
            strips.add((q["mat"], whole[0]))
        else:
            uniq += AREA[k] * texels * texels * 2
    strip = sum(4 * (w * texels) * (3.2 * texels) * 2 for (_, w) in strips)
    return strip + uniq, strip, uniq


shared_total, shared_strips, shared_uniq = tex_bytes(ever, TEXELS)
shared24, _, _ = tex_bytes(ever, 24)
per_cell_unique = [AREA[pvs[c]].sum() * TEXELS * TEXELS * 2 for c in range(NC)]
per_cell_shared = [tex_bytes(pvs[c], TEXELS)[0] for c in range(NC)]
per_cell_shared24 = [tex_bytes(pvs[c], 24)[0] for c in range(NC)]

# ---------------------------------------------------------------- report
out = []
w = out.append
st = walk["stats"]
w("# Walk mesh and cells: results\n")
w("## Walk mesh")
w(f"- {st['pieces']} pieces → **{st['polys']} convex polygons**, {st['verts']} vertices, {st['portals']} portal edges "
  f"(about {st['polys'] * 24 + st['verts'] * 8 // 2 + st['portals'] * 12} bytes at runtime).")
w(f"- All polygons reachable from the front door (through Scrooge's door as a fade link): "
  f"{'yes' if st['unreachable'] == 0 else 'NO: ' + str(st['unreachable'])}.")
w(f"- Scripted route, front door to the lumber-room by way of every room: {st['route_s']:.0f} s at 1.2 m/s, "
  f"{st['route_slid']} frames sliding on walls.")
w(f"- Fuzz test: {st['fuzz_frames']} frames ({st['fuzz_frames'] / 1800:.0f} min) of random driving from 8 starts: "
  f"**{st['fuzz_bad']} frames** where the player's circle left the house or touched furniture; "
  f"largest floor change in one frame {st['fuzz_maxdz_cm']:.1f} cm (so no jumps between floors).\n")
w("## Geometry (estimate of the game's quads, from the reference map)")
w(f"- Exported {NQ} candidate quads; **{int(ever.sum())} are ever visible** from the walk mesh; the rest are hidden "
  "faces and get cut.")
w(f"- For scale: the test room is 368 quads.\n")
w("| cell | own quads | PVS quads (drawn candidates) | cells in its PVS |")
w("|---|---|---|---|")
for c in range(NC):
    if not (eye_cell == c).any():
        continue
    vis_cells = ", ".join(f"{k} {n}" for k, n in sorted(pvs_cells[c].items(), key=lambda t: -t[1]))
    w(f"| {cname[c]} | {cell_quads[c]} | {int(pvs[c].sum())} | {vis_cells} |")
w("")
w("## Quads drawn per view (cell PVS, then frustum cull; worst of 16 headings per spot)")
w(f"- Renderer (cell PVS + frustum): median {int(np.median(draw_pvs))}, 90th percentile {int(np.percentile(draw_pvs, 90))}, "
  f"**worst {int(draw_pvs.max())}**.")
w(f"- **Per walk-polygon PVS** + frustum: median {int(np.median(draw_poly))}, 90th percentile "
  f"{int(np.percentile(draw_poly, 90))}, **worst {int(draw_poly.max())}**. One visibility bitset per walk polygon: "
  f"{pvs_poly_bytes / 1024:.0f} KiB.")
w(f"- Truly visible + frustum (a lower bound): median {int(np.median(draw_exact))}, worst {int(draw_exact.max())}.")
w("- Today: ~105–170 quads drawn in the room demo; 350 quads cost ~33 ms (over the 30 fps budget) "
  "before the performance pass.")
worst = np.argsort(-draw_pvs)[:5]
w("- Worst spots: " + "; ".join(f"{cname[eye_cell[s]]} ({eye[s][0]:.1f}, {eye[s][1]:.1f}, eye {eye[s][2]:.1f} m): "
                                 f"{draw_pvs[s]}" for s in worst) + "\n")
per = defaultdict(list)
for s in range(len(eye)):
    per[eye_cell[s]].append(draw_pvs[s])
perq = defaultdict(list)
for s in range(len(eye)):
    perq[eye_cell[s]].append(draw_poly[s])
w("| cell | worst drawn (cell PVS) | worst drawn (poly PVS) | median (poly PVS) |")
w("|---|---|---|---|")
for c in sorted(per):
    w(f"| {cname[c]} | {max(per[c])} | {max(perq[c])} | {int(np.median(perq[c]))} |")
w("")
w("## Candle shadows (visibility from the flame to each vertex)")
w(f"- Candle samples at 0.5 m over everywhere the flame can be ({st['cand_area']:.0f} m²), two heights "
  f"(low 1.35 m, raised 1.65 m): {len(cmeta)} samples, {vis['num_verts']} game vertices.")
w(f"- Dense per cell (2 bits per vertex in the cell's candle set): **{bits_dense / 8 / 1024:.0f} KiB** at 0.5 m; "
  f"{bits_dense / 8 / 1024 * 4:.0f} KiB at today's 0.25 m.")
w(f"- Sparse (only vertices the candle reaches, 16 bits each): {sparse_bytes / 1024:.0f} KiB at 0.5 m.")
w("- Candle set per cell (vertices): " + ", ".join(f"{cname[c]} {len(cand_set[c])}" for c in sorted(cand_set) if c >= 0) + "\n")
w("## Texture memory (VDP1 VRAM, ~360 KiB for textures)")
w(f"- Visible surface: {area_vis:.0f} m². Unique bake for every quad at {TEXELS} texels/m: "
  f"**{unique_bytes / 1024:.0f} KiB**, about {unique_bytes / VRAM_TEX:.1f}× VRAM.")
w(f"- Shared tiling strips for papers, boards, flags, limewash, panelling and ceilings (4 variants, one quad wide, "
  f"cropped along their length by start address), unique bakes for the rest: **{shared_total / 1024:.0f} KiB** "
  f"({shared_strips / 1024:.0f} strips + {shared_uniq / 1024:.0f} unique); at 24 texels/m {shared24 / 1024:.0f} KiB.")
w("| cell | unique bakes, 32 texels/m | shared strips, 32/m | shared strips, 24/m |")
w("|---|---|---|---|")
for c in range(NC):
    if (eye_cell == c).any():
        w(f"| {cname[c]} | {per_cell_unique[c] / 1024:.0f} | {per_cell_shared[c] / 1024:.0f} | {per_cell_shared24[c] / 1024:.0f} |")
w("")
w("- Surface by material (m²): " + ", ".join(f"{m} {a:.0f}" for m, a in mats.most_common()))
w("")
TAG = os.environ.get("TAG", "")
open(os.path.join(DOCS, f"results{TAG}.md"), "w", encoding="utf-8").write("\n".join(out))
print("\n".join(out))

# ---------------------------------------------------------------- plot: worst drawn per spot
fig, axes = plt.subplots(1, 3, figsize=(18, 8.5))
groups = [("Ground floor", lambda z: z < 1.6 + 1.0), ("Stairs (between floors)", lambda z: 1.6 + 1.0 <= z < 3.3 + 1.55),
          ("First floor", lambda z: z >= 3.3 + 1.55)]
vmax = max(400, int(draw_pvs.max()))
for ax, (title, sel) in zip(axes, groups):
    ax.set_title(title)
    ax.set_aspect("equal")
    ax.set_xlim(-0.2, 8.2)
    ax.set_ylim(-0.2, 10.2)
    for k, rects in FLAT.items():
        for r in rects:
            ax.add_patch(plt.Rectangle((r[0], r[1]), r[2] - r[0], r[3] - r[1], fc="none", ec="#ccc", lw=0.5))
    m = np.array([sel(z) for z in eye[:, 2]])
    sc = ax.scatter(eye[m, 0], eye[m, 1], c=draw_poly[m], cmap="magma_r", vmin=0, vmax=vmax, s=60, edgecolors="k", linewidths=0.3)
    for s in np.nonzero(m)[0]:
        ax.text(eye[s, 0], eye[s, 1] + 0.18, str(draw_poly[s]), fontsize=5.5, ha="center")
fig.colorbar(sc, ax=axes, shrink=0.7, label="quads drawn, worst heading (walk-polygon PVS + frustum)")
fig.suptitle("Worst-case quads drawn from each spot on the walk mesh (0.5 m samples)")
fig.savefig(os.path.join(DOCS, f"draw_counts{TAG}.png"), dpi=110)
plt.close(fig)
