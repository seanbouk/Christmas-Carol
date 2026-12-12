"""Turn the fal source images into map textures (all local, no further fal calls).

  * split the 2x2 material sheets into separate swatches
  * make each one seamless (half-offset copy cross-faded through a cosine window)
  * lower contrast / saturation to taste, and add a little low-frequency grime

Sources: docs/map/textures/source/*.png  ->  docs/map/textures/*.png
"""
import math
import os

import numpy as np
from PIL import Image, ImageFilter

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SRC = os.path.join(ROOT, "docs", "map", "textures", "source")
OUT = os.path.join(ROOT, "docs", "map", "textures")

# name: (source, quadrant or None, contrast, saturation, grime, size)
TEXTURES = {
    "wallpaper_sitting": ("wallpaper_sitting", None, 0.80, 0.85, 0.10, 1024),
    "wallpaper_hall":    ("wallpaper_hall", None, 0.55, 0.70, 0.12, 1024),
    "wallpaper_bedroom": ("wallpaper_bedroom", None, 0.80, 0.85, 0.10, 1024),
    "floorboards":       ("sheet_a", (0, 0), 0.85, 0.85, 0.12, 512),
    "stone_flags":       ("sheet_a", (1, 0), 0.80, 0.80, 0.10, 512),
    "panelling_paint":   ("sheet_a", (0, 1), 0.85, 0.85, 0.10, 512),
    "door_paint":        ("sheet_a", (1, 1), 0.85, 0.90, 0.08, 512),
    "portland_stone":    ("sheet_b", (0, 0), 0.80, 0.80, 0.08, 512),
    "ceiling_plaster":   ("sheet_b", (1, 0), 0.75, 0.80, 0.10, 512),
    "limewash_plaster":  ("sheet_b", (0, 1), 0.70, 0.70, 0.12, 512),
    "mahogany":          ("sheet_b", (1, 1), 0.90, 0.90, 0.05, 512),
    "fabric_oxblood":    ("sheet_c", (0, 0), 0.80, 0.85, 0.08, 512),
    "fabric_green_wool": ("sheet_c", (1, 0), 0.85, 0.85, 0.08, 512),
    "wool_charcoal":     ("sheet_c", (0, 1), 0.90, 0.90, 0.05, 512),
    "oak_tread":         ("sheet_c", (1, 1), 0.85, 0.85, 0.10, 512),
}

# recoloured towards a target (sRGB mean colour, strength), keeping the pattern and grain: each room
# one clear colour, so the candle's bounce reads on the arm (2026-12-12). Period colours: the bedroom
# a verditer-blue paper (a favourite 18th-century paper colour), the lumber-room a red-ochre
# limewash (the cheap red distemper of lesser rooms; Marley's old chamber, let go), nudged towards
# purple; the bed's wool hangings a darker blue than the bedroom paper
TINT = {
    "wallpaper_bedroom": ((88, 128, 166), 0.85),
    "limewash_plaster": ((118, 50, 66), 0.85),       # red ochre leaning to purple (was 126, 56, 40)
    "fabric_green_wool": ((44, 52, 84), 0.9),         # the bed's hangings: a darker blue than the paper
}


def tint(a, target, strength):
    lum = a @ np.array([0.299, 0.587, 0.114])
    rel = lum / max(lum.mean(), 1e-3)
    t = np.array(target, float)[None, None, :] * rel[..., None]
    return np.clip(a * (1 - strength) + t * strength, 0, 255)


def quadrant(img, q):
    """One swatch of a 2x2 sheet, trimmed clear of the black gaps."""
    w, h = img.size
    x, y = q
    box = (x * w // 2, y * h // 2, (x + 1) * w // 2, (y + 1) * h // 2)
    cell = img.crop(box)
    a = np.asarray(cell.convert("L")).astype(float)
    # trim rows/columns that are mostly near-black (the gap)
    rows = np.where(a.mean(1) > 25)[0]
    cols = np.where(a.mean(0) > 25)[0]
    t = 6
    return cell.crop((cols[0] + t, rows[0] + t, cols[-1] - t, rows[-1] - t))


def seamless(a):
    """Cross-fade the image with its half-offset copy so the borders wrap."""
    h, w = a.shape[:2]
    rolled = np.roll(np.roll(a, h // 2, 0), w // 2, 1)
    wy = np.sin(np.linspace(0, math.pi, h))[:, None]
    wx = np.sin(np.linspace(0, math.pi, w))[None, :]
    m = (wy * wx) ** 0.6
    m = m[..., None]
    return a * m + rolled * (1 - m)


def grade(a, contrast, saturation, grime, seed):
    mean = a.mean(axis=(0, 1), keepdims=True)
    a = mean + (a - mean) * contrast
    lum = a.mean(axis=2, keepdims=True)
    a = lum + (a - lum) * saturation
    if grime > 0:
        rng = np.random.default_rng(seed)
        h, w = a.shape[:2]
        n = rng.random((h // 32 + 2, w // 32 + 2))
        n = np.asarray(Image.fromarray((n * 255).astype(np.uint8)).resize((w, h), Image.BICUBIC)).astype(float) / 255
        n = seamless(n[..., None])[..., 0]
        a = a * (1 - grime * n[..., None])
    return np.clip(a, 0, 255)


def wicker(size=256, seed=7):
    """Procedural wicker (no source image): horizontal weavers passing over and under upright
    stakes, each weaver rounded across, the crossings shaded, a little colour noise. Tiles."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:size, 0:size].astype(float)
    row_h, col_w = size / 16, size / 8
    row = np.floor(y / row_h)
    fy = (y % row_h) / row_h
    col = np.floor(x / col_w)
    fx = (x % col_w) / col_w
    over = ((row + col) % 2) == 0                    # the weaver passes over this stake
    round_y = np.sin(np.pi * fy) ** 0.6              # a weaver's round section
    dip = np.where(over, 1.0, 0.72 + 0.28 * np.abs(np.cos(np.pi * fx)))   # ducking under a stake
    shade = round_y * dip
    shade *= 0.85 + 0.15 * rng.random((16, 1)).repeat(row_h, 0).repeat(size, 1)[:size, :size]
    base = np.array([0.52, 0.41, 0.24]) * 255
    a = base[None, None, :] * (0.35 + 0.75 * shade[..., None])
    a += rng.normal(0, 6, a.shape)
    return np.clip(a, 0, 255)


def dressing_gown(w=160, h=276, seed=3):
    """The dressing-gown as a sprite (RGBA, transparent round it): hanging from its hook by the
    collar, shoulders sloping away, sleeves hanging at its sides, widening to an uneven hem, the
    front edge and a cord at the waist; faded red cloth (fabric_oxblood) with long hanging folds."""
    from PIL import ImageDraw
    k = 4                                            # drawn large, then reduced (smooth edges)
    W, H = w * k, h * k
    P = lambda u, v: (u * W, v * H)
    sil = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(sil)
    body = [P(0.44, 0.02), P(0.56, 0.02), P(0.62, 0.05), P(0.80, 0.15), P(0.86, 0.40), P(0.89, 0.75),
            P(0.91, 0.97), P(0.75, 0.99), P(0.62, 0.975), P(0.50, 0.99), P(0.36, 0.975), P(0.22, 0.995),
            P(0.09, 0.97), P(0.11, 0.75), P(0.14, 0.40), P(0.20, 0.15), P(0.38, 0.05)]
    d.polygon(body, fill=255)
    for sgn in (-1, 1):                              # sleeves, hanging a little apart from the body
        c = lambda u, v: P(0.5 + sgn * (u - 0.5), v)
        d.polygon([c(0.80, 0.15), c(0.90, 0.17), c(0.985, 0.52), c(0.97, 0.63), c(0.86, 0.64),
                   c(0.83, 0.40)], fill=255)
    d.rectangle([P(0.485, 0.0), P(0.515, 0.03)], fill=255)          # the hanging loop on the hook
    alpha = np.asarray(sil.resize((w, h), Image.LANCZOS)).astype(float) / 255.0
    # cloth: the oxblood fabric, faded, with vertical folds and shading
    cloth = Image.open(os.path.join(OUT, "fabric_oxblood.png")).convert("RGB").resize((w, w), Image.LANCZOS)
    cl = np.asarray(cloth).astype(float)
    cl = np.tile(cl, (h // w + 1, 1, 1))[:h]
    y, x = np.mgrid[0:h, 0:w].astype(float)
    u, v = x / w, y / h
    rng = np.random.default_rng(seed)
    folds = np.zeros_like(u)
    for f in range(9):                               # long folds, wider apart towards the hem
        c0 = rng.uniform(0.15, 0.85)
        folds += 0.12 * np.cos((u - c0) * (14 + 6 * rng.random()) * np.pi) * np.clip(v * 1.3 - 0.1, 0, 1)
    shade = 0.85 + folds
    shade *= 1.0 - 0.35 * np.clip(np.abs(u - 0.5) * 2 - 0.55, 0, 1)            # rounding off at the sides
    edge = (np.abs(u - 0.5 - 0.02 * (v > 0.12)) < 0.012) & (v > 0.06)           # the front edge
    lapel = (np.abs(np.abs(u - 0.5) - (0.16 - 0.5 * (v - 0.04))) < 0.014) & (v > 0.04) & (v < 0.32)
    shade = np.where(edge | lapel, shade * 0.55, shade)
    cord = (np.abs(v - 0.43 - 0.01 * np.sin(u * 12)) < 0.008) & (np.abs(u - 0.5) < 0.30)
    shade = np.where(cord, shade * 0.6, shade)
    knot = (np.hypot((u - 0.52) * w, (v - 0.43) * h) < 4) | ((np.abs(u - 0.52 - 0.03 * (v - 0.43) * 10) < 0.012)
                                                               & (v > 0.43) & (v < 0.58))
    shade = np.where(knot, shade * 0.6, shade)
    sleeve_gap = (np.abs(np.abs(u - 0.5) - 0.335) < 0.012) & (v > 0.2) & (v < 0.63)
    shade = np.where(sleeve_gap, shade * 0.6, shade)
    hook = (v < 0.035) & (np.abs(u - 0.5) < 0.02)
    rgb = cl * np.array([1.05, 0.92, 0.88]) * shade[..., None]
    rgb = np.where(hook[..., None], np.array([30.0, 28.0, 26.0]), rgb)
    rgb = np.clip(rgb, 0, 255)
    a = np.where(alpha > 0.5, 255, 0)                # hard-edged: the Saturn's pixels are on or off
    return np.dstack([rgb, a]).astype(np.uint8)


def keyed_gown():
    """the dressing-gown (fal, on flat green): green keyed out, spill removed, cropped to it"""
    a = np.asarray(Image.open(os.path.join(SRC, "dressing_gown_fal.png")).convert("RGB")).astype(float)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    green = (g > r + 30) & (g > b + 30)
    alpha = np.where(green, 0, 255).astype(np.uint8)
    alpha = np.asarray(Image.fromarray(alpha).filter(ImageFilter.MinFilter(3)))     # eat the green fringe
    a[..., 1] = np.minimum(g, np.maximum(r, b) * 1.05)                              # despill
    ys, xs = np.where(alpha > 0)
    out = np.dstack([np.clip(a, 0, 255).astype(np.uint8), alpha])[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    return Image.fromarray(out, "RGBA")


def framed_portrait():
    """Marley's portrait (fal): cropped to its frame (the pale wall round it trimmed off)"""
    im = Image.open(os.path.join(SRC, "portrait_marley_fal.png")).convert("RGB")
    a = np.asarray(im).astype(float).mean(2)
    cols = np.where((a < 200).mean(0) > 0.5)[0]
    rows = np.where((a < 200).mean(1) > 0.5)[0]
    t = 6                                    # a little inside, clear of the wall's last pale rows
    im = im.crop((cols[0] + t, rows[0] + t, cols[-1] + 1 - t, rows[-1] + 1 - t))
    a = np.asarray(im).astype(float).mean(2)
    b = im.height
    while b > im.height * 0.9 and a[b - 1].mean() > 135:   # the photo's pale wall under the frame
        b -= 1
    return im.crop((0, 0, im.width, b))


def main():
    os.makedirs(OUT, exist_ok=True)
    Image.fromarray(wicker().astype(np.uint8)).save(os.path.join(OUT, "wicker.png"))
    for i, (name, (src, q, contrast, sat, grime, size)) in enumerate(TEXTURES.items()):
        img = Image.open(os.path.join(SRC, src + ".png")).convert("RGB")
        if q is not None:
            img = quadrant(img, q)
        img = img.resize((size, size), Image.LANCZOS)
        a = np.asarray(img).astype(float)
        a = seamless(a)
        a = grade(a, contrast, sat, grime, seed=i)
        if name in TINT:
            a = tint(a, *TINT[name])
        Image.fromarray(a.astype(np.uint8)).save(os.path.join(OUT, name + ".png"))
    # Delft tiles: a 3x3 panel, used as-is (tiles repeat at their own joints)
    d = Image.open(os.path.join(SRC, "delft_tiles.png")).convert("RGB").resize((768, 768), Image.LANCZOS)
    d = Image.fromarray(grade(np.asarray(d).astype(float), 0.9, 0.9, 0.06, 99).astype(np.uint8))
    d.save(os.path.join(OUT, "delft_tiles.png"))
    gown = keyed_gown()
    gown.save(os.path.join(OUT, "dressing_gown.png"))
    port = framed_portrait()
    port.save(os.path.join(OUT, "portrait_marley.png"))
    belle = Image.open(os.path.join(SRC, "portrait_belle_fal.png")).convert("RGB")
    belle.crop((4, 4, belle.width - 4, belle.height - 4)).save(os.path.join(OUT, "portrait_belle.png"))
    print("gown", gown.size, "portrait", port.size)
    print("wrote", len(TEXTURES) + 1, "textures to", OUT)


if __name__ == "__main__":
    main()
