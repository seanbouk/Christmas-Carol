"""Marley's talking mouth: the half-open mouth of ghost_point_half_fal (its one fal edit) put into each
of his standing views (front, turned 30, 60, 90), so his jaw can work while he speaks. The pointing
pictures were made from the front view, so the mouths line up; each view's mouth is found by matching
the closed one, and the open one feathered in over it (an ellipse round the mouth only: the eyes and
the rest stay the view's own). Writes docs/map/textures/source/ghost_<view>_talk.png.

    python tools/level/marley_talk.py
"""
import os
import numpy as np
from PIL import Image

S = os.path.join(os.path.dirname(__file__), "..", "..", "docs", "map", "textures", "source")
L = lambda n: np.asarray(Image.open(os.path.join(S, n + ".png")).convert("RGB")).astype(float)
VIEWS = ["ghost_float_fal", "ghost_rt30", "ghost_rt60", "ghost_rt90"]
X0, X1, Y0, Y1 = 425, 520, 160, 230          # the mouth and round it, in the pointing pictures
CX, CY, RX, RY = 472, 196, 40, 27            # the open mouth's patch: an ellipse, feathered

closed, half = L("ghost_point_fal"), L("ghost_point_half_fal")
tpl = closed[Y0:Y1, X0:X1].mean(-1)
tpl = tpl - tpl.mean()
yy, xx = np.mgrid[:closed.shape[0], :closed.shape[1]]
for n in VIEWS:
    im = L(n)
    g = im.mean(-1)
    best = (-2, 0, 0)
    for dy in range(-40, 41):
        for dx in range(-60, 61):
            p = g[Y0 + dy:Y1 + dy, X0 + dx:X1 + dx]
            a = p - p.mean()
            c = (a * tpl).sum() / np.sqrt((a * a).sum() * (tpl * tpl).sum())
            if c > best[0]:
                best = (c, dx, dy)
    _, dx, dy = best
    r = np.sqrt(((xx - CX - dx) / RX) ** 2 + ((yy - CY - dy) / RY) ** 2)
    m = np.clip((1.25 - r) / 0.35, 0, 1)[..., None]
    out = im * (1 - m) + np.roll(np.roll(half, dy, 0), dx, 1) * m
    Image.fromarray(out.astype(np.uint8)).save(os.path.join(S, n.replace("_fal", "") + "_talk.png"))
    print(n, "mouth at", (dx, dy), "match %.3f" % best[0])
