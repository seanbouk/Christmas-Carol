"""Candle-lit texture samples: how each material might look on the Saturn at different texture
resolutions and colour depths, without building the game. A wall seen face-on, lit the way the game
lights it: the candle at each vertex of the 0.8 m grid (falloff, exposure curve 31 L / (L + knee),
candle colour, night ambient), the VDP1's additive gouraud on 5-bit texels, 320 x 224 pixels.

    python tools/level/texture_samples.py [out_dir]

Writes one sheet per viewing distance (rows: materials; columns: variants) and a close-up sheet:
  24 / 16-bit  the game today (24 texels per metre, 15-bit colour)
  30 / 16-bit  the most that fits in VDP1 VRAM at 15-bit colour
  48 / 16-bit  double resolution, full colour (doesn't fit: for comparison)
  48 / 16 col  double resolution, 16 colours per material (4-bit, its own palette: fits)
It's a sketch of the game's look, not the game: no bounce, no shadows, one flat wall.
"""
import json
import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "build", "texture_samples"))
os.makedirs(OUT, exist_ok=True)
CFG = json.load(open(os.path.join(ROOT, "tools", "level", "level.json")))
TEX = os.path.join(ROOT, "docs", "map", "textures")

TEX_K = 22.0
MIN_MEAN = float(CFG.get("min_mean", 0.12))
CONTRAST = float(CFG.get("texture_contrast", 1.0))
FOCAL, SW, SH = 197, 320, 224
CANDLE_RGB = (256, 140, 55)          # main.c CANDLE_RGB (Q8)
AMBIENT = (102, 123, 184)            # main.c _ambient (Q12)
KNEE = 2600                          # main.c EXPOSURE_KNEE
L1M = 7000                           # candle light 1 m away, face-on (Q12): calibrated by eye to the emulator
GRID = 0.8

# (label, texture, repeat in metres, the book / period note)
MATERIALS = [
    ("Sitting-room paper (green damask)", "wallpaper_sitting", 0.53),
    ("Hall and stair paper (ochre stripe)", "wallpaper_hall", 0.53),
    ("Bedroom paper (verditer blue sprig)", "wallpaper_bedroom", 0.53),
    ("Lumber-room limewash (red ochre, purplish)", "limewash_plaster", 1.4),
    ("Panelling paint (drab)", "panelling_paint", 1.1),
    ("Door paint (dark brown)", "door_paint", 1.0),
    ("Floorboards (deal)", "floorboards", 1.3),
    ("Stone flags (hall)", "stone_flags", 1.4),
    ("Portland stone (surround)", "portland_stone", 0.8),
    ("Delft tiles", "delft_tiles", 0.39),
    ("Bed hangings (dark blue wool)", "fabric_green_wool", 0.6),
    ("Chairs (oxblood)", "fabric_oxblood", 0.5),
]
VARIANTS = [("24 texels/m, 16-bit", 24, None), ("30 texels/m, 16-bit", 30, None),
            ("48 texels/m, 16-bit (won't fit)", 48, None), ("48 texels/m, 16 colours", 48, 16)]


def albedo(tex, period, density):
    """as build_level.mat_image: linear albedo, prefiltered to ~4 px per texel, dark materials lifted"""
    im = Image.open(os.path.join(TEX, tex + ".png")).convert("RGB")
    px = max(8, int(round(period * density * 4)))
    a = (np.asarray(im.resize((px, px), Image.LANCZOS), np.float64) / 255.0) ** 2.2
    luma = float((a.reshape(-1, 3) @ np.array([0.3, 0.59, 0.11])).mean())
    gain = min(4.0, max(1.0, MIN_MEAN / max(luma, 1e-4)))
    if CONTRAST != 1.0:
        mean = a.reshape(-1, 3).mean(0)
        a = mean + (a - mean) * CONTRAST
    return a * gain


def texels(tex, period, density, w_m, h_m, colours):
    """the wall's texels (5-bit, doubled as the game stores them), w_m x h_m metres"""
    img = albedo(tex, period, density)
    nu, nv = int(math.ceil(w_m * density)), int(math.ceil(h_m * density))
    h, w = img.shape[:2]
    u = (np.arange(nu) + 0.5) / density
    v = (np.arange(nv) + 0.5) / density
    x = ((u / period * w - 0.5) % w).astype(int)
    y = ((v / period * h - 0.5) % h).astype(int)
    t = np.clip(np.round(img[y][:, x] * TEX_K * 2), 0, 31)
    if colours:
        t = quantise(t, colours)
    return t


def quantise(t, k, iters=12):
    """k colours (k-means in 5-bit RGB), each texel snapped to its nearest"""
    p = t.reshape(-1, 3)
    rng = np.random.default_rng(1)
    c = p[rng.choice(len(p), k, replace=False)].astype(float)
    for _ in range(iters):
        lab = np.argmin(((p[:, None, :] - c[None]) ** 2).sum(-1), 1)
        for i in range(k):
            if (lab == i).any():
                c[i] = p[lab == i].mean(0)
    c = np.round(c)
    lab = np.argmin(((p[:, None, :] - c[None]) ** 2).sum(-1), 1)
    return c[lab].reshape(t.shape)


def render(tex, period, density, colours, dist, candle):
    """the screen: a wall dist metres away, face-on; candle (x, y, z): offset from the eye, metres
    (x right, y up, z towards the wall)"""
    ppm = FOCAL / dist
    w_m, h_m = SW / ppm, SH / ppm
    t = texels(tex, period, density, w_m + 0.1, h_m + 0.1, colours)
    m = np.clip(np.round(t.reshape(-1, 3).mean(0) / 2), 0, 31)          # the quad's mean (level_quad_colour)
    # vertex light on the 0.8 m grid (world-aligned: the eye at x = 0.37, y = 1.55 on the wall)
    ex, ey = 0.37, 1.55
    gx = np.arange(math.floor((ex - w_m / 2) / GRID), math.ceil((ex + w_m / 2) / GRID) + 1) * GRID
    gy = np.arange(math.floor((ey - h_m / 2) / GRID), math.ceil((ey + h_m / 2) / GRID) + 1) * GRID
    cx, cy, cz = ex + candle[0], ey + candle[1], dist - candle[2]      # candle: cz in front of the wall
    X, Y = np.meshgrid(gx, gy)
    d2 = (X - cx) ** 2 + (Y - cy) ** 2 + cz ** 2
    L = L1M * (cz / np.sqrt(d2)) / (d2 + 0.06 ** 2)                       # cos / d^2
    scale = np.stack([31 * (L * CANDLE_RGB[k] / 256 + AMBIENT[k]) / (L * CANDLE_RGB[k] / 256 + AMBIENT[k] + KNEE)
                      for k in range(3)], -1)
    scale = np.floor(scale)
    g = np.clip(np.floor(16 + m * (scale - 16) / 16), 0, 31)              # main.c _g_lut
    # per screen pixel: the wall point, its texel, the gouraud bilinear between grid vertices
    sx, sy = np.meshgrid(np.arange(SW) + 0.5, np.arange(SH) + 0.5)
    wx = ex + (sx - SW / 2) / ppm
    wy = ey - (sy - SH / 2) / ppm
    tu = np.clip(((wx - (ex - w_m / 2)) * density).astype(int), 0, t.shape[1] - 1)
    tv = np.clip(((wy - (ey - h_m / 2)) * density).astype(int), 0, t.shape[0] - 1)
    tx = t[tv, tu]
    fx = (wx - gx[0]) / GRID
    fy = (wy - gy[0]) / GRID
    ix, iy = np.clip(fx.astype(int), 0, len(gx) - 2), np.clip(fy.astype(int), 0, len(gy) - 2)
    ax, ay = (fx - ix)[..., None], (fy - iy)[..., None]
    gg = (g[iy, ix] * (1 - ax) * (1 - ay) + g[iy, ix + 1] * ax * (1 - ay) + g[iy + 1, ix] * (1 - ax) * ay
          + g[iy + 1, ix + 1] * ax * ay)
    px = np.clip(tx + np.floor(gg) - 16, 0, 31)                           # VDP1: additive gouraud
    return (px * 255 / 31 + 0.5).astype(np.uint8)                         # as the emulator shows it


def sheet(name, dist, candle, crop=None, scale=2):
    """rows: materials, columns: variants"""
    cw, ch = (crop[2] - crop[0], crop[3] - crop[1]) if crop else (SW, SH)
    lab_w, head = 230, 26
    W = lab_w + len(VARIANTS) * (cw * scale + 6)
    H = head + len(MATERIALS) * (ch * scale + 6)
    S = Image.new("RGB", (W, H), (24, 24, 24))
    D = ImageDraw.Draw(S)
    for j, (vl, _, _) in enumerate(VARIANTS):
        D.text((lab_w + j * (cw * scale + 6) + 4, 7), vl, fill=(230, 230, 230))
    for i, (ml, tex, period) in enumerate(MATERIALS):
        y = head + i * (ch * scale + 6)
        D.text((6, y + ch * scale // 2 - 6), ml, fill=(230, 230, 230))
        for j, (_, dens, cols) in enumerate(VARIANTS):
            im = Image.fromarray(render(tex, period, dens, cols, dist, candle))
            if crop:
                im = im.crop(crop)
            S.paste(im.resize((cw * scale, ch * scale), Image.NEAREST), (lab_w + j * (cw * scale + 6), y))
    S.save(os.path.join(OUT, name))
    print("wrote", os.path.join(OUT, name))


if __name__ == "__main__":
    # the candle held low and to the right, half a metre ahead of the eye
    sheet("wall_1m.png", 1.0, (0.25, -0.35, 0.45), scale=1)
    sheet("wall_2m5.png", 2.5, (0.25, -0.35, 0.45), scale=1)
    sheet("closeup_0m6.png", 0.6, (0.25, -0.30, 0.30), crop=(120, 72, 200, 152), scale=4)
