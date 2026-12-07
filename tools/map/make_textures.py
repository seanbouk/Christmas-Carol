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


def main():
    os.makedirs(OUT, exist_ok=True)
    for i, (name, (src, q, contrast, sat, grime, size)) in enumerate(TEXTURES.items()):
        img = Image.open(os.path.join(SRC, src + ".png")).convert("RGB")
        if q is not None:
            img = quadrant(img, q)
        img = img.resize((size, size), Image.LANCZOS)
        a = np.asarray(img).astype(float)
        a = seamless(a)
        a = grade(a, contrast, sat, grime, seed=i)
        Image.fromarray(a.astype(np.uint8)).save(os.path.join(OUT, name + ".png"))
    # Delft tiles: a 3x3 panel, used as-is (tiles repeat at their own joints)
    d = Image.open(os.path.join(SRC, "delft_tiles.png")).convert("RGB").resize((768, 768), Image.LANCZOS)
    d = Image.fromarray(grade(np.asarray(d).astype(float), 0.9, 0.9, 0.06, 99).astype(np.uint8))
    d.save(os.path.join(OUT, "delft_tiles.png"))
    print("wrote", len(TEXTURES) + 1, "textures to", OUT)


if __name__ == "__main__":
    main()
