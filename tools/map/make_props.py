"""Props: the pictures for the posters (flat pictures fixed in the world) and the billboards (pictures
that turn to face you) - all local work on the fal sheets, plus a few painted here.

    python tools/map/make_props.py

  docs/map/textures/source/props_floor_fal.png  spoon, slippers, old shoe, key, repeater watch, poker
                                                (seen from about 60 degrees above), 3 x 2 on green
  docs/map/textures/source/props_side_fal.png   saucepan of gruel, jug and basin, oil lamp, bell on its
                                                spring, nightcap, towel, 3 x 2 on green
  painted here: the closet door, the lumber-room's closed shutters, the brass plate on the office door

Writes docs/map/textures/prop_*.png (RGBA: clear round each).
"""
import os

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from scipy import ndimage

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SRC = os.path.join(ROOT, "docs", "map", "textures", "source")
OUT = os.path.join(ROOT, "docs", "map", "textures")

FLOOR = ["spoon", "slippers", "shoe", "key", "watch", "poker"]
SIDE = ["saucepan", "jug_basin", "oil_lamp", "bell", "nightcap", "towel"]


def cut(sheet, k, cols=3, rows=2, margin=22, clean=True):
    """cell k of a sheet on green: the green keyed out (and its spill), the object's pieces kept
    (anything a twentieth the size of the biggest: not the sheet's numbers), cropped to them"""
    im = np.asarray(Image.open(os.path.join(SRC, sheet)).convert("RGB")).astype(float)
    h, w = im.shape[0] // rows, im.shape[1] // cols
    a = im[(k // cols) * h:(k // cols + 1) * h, (k % cols) * w:(k % cols + 1) * w].copy()
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    obj = ~((g > r + margin) & (g > b + margin))
    if clean:
        obj = ndimage.binary_opening(obj, iterations=1)
    lab, n = ndimage.label(obj)
    if n == 0:
        raise SystemExit(f"nothing in {sheet} cell {k}")
    sizes = ndimage.sum(obj, lab, range(1, n + 1))
    keep = np.isin(lab, 1 + np.where(sizes >= sizes.max() / 20)[0])
    # (a dark label digit is small and apart from the object: dropped with the specks)
    if clean:
        keep = ndimage.binary_erosion(keep, iterations=1)               # eat the green fringe
    a[..., 1] = np.minimum(g, np.maximum(r, b) * 1.06)                  # despill
    ys, xs = np.where(keep)
    out = np.dstack([np.clip(a, 0, 255), keep * 255.0])[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    return Image.fromarray(out.astype(np.uint8), "RGBA")


def panels(f, across, up, cols, rows, b=0.025):
    """raised-and-fielded panels painted in (as the game's doors): darker inside, a shadow along the
    top and one side of each, a lit edge opposite"""
    for (u0, u1) in cols:
        for (v0, v1) in rows:
            inside = (across > u0) & (across < u1) & (up > v0) & (up < v1)
            f = np.where(inside, 0.80, f)
            shade = inside & ((up > v1 - b) | (across < u0 + b))
            lit = inside & ~shade & ((up < v0 + b) | (across > u1 - b))
            f = np.where(shade, 0.52, f)
            f = np.where(lit, 1.15, f)
    return f


def painted(tex, w_m, h_m, ppm, cols, rows, edge=0.012):
    """a painted board w x h metres at ppm pixels a metre, from a texture, with panels and a dark edge"""
    W, H = round(w_m * ppm), round(h_m * ppm)
    base = Image.open(os.path.join(OUT, tex)).convert("RGB")
    t = np.asarray(base.resize((max(W, 64), max(H, 64)))).astype(float)[:H, :W]
    across, up = np.meshgrid((np.arange(W) + 0.5) / ppm, h_m - (np.arange(H) + 0.5) / ppm)
    f = panels(np.ones((H, W)), across, up, cols, rows)
    e = (across < edge) | (across > w_m - edge) | (up < edge) | (up > h_m - edge)
    f = np.where(e, 0.35, f)
    return t * f[..., None], across, up


def knob(img, across, up, u, v, r=0.028):
    """a brass knob (and a keyhole under it) painted on"""
    d = np.hypot(across - u, up - v)
    on = d < r
    hl = np.clip(1 - np.hypot(across - u + r * 0.35, up - v - r * 0.35) / r, 0, 1)
    brass = np.array([150, 112, 38]) * (0.55 + 0.45 * (1 - d / r))[..., None] + np.array([90, 80, 40]) * hl[..., None]
    img = np.where(on[..., None], brass, img)
    kh = (np.abs(across - u) < 0.005) & (up < v - r * 1.6) & (up > v - r * 3.2)
    return np.where(kh[..., None], np.array([14, 10, 8]), img)


SASHES = {"sash": (1.0, 2.2), "sash_stair": (1.1, 1.8), "sash_bed": (1.0, 1.9)}     # the windows' sizes (m)


def sash(w_m, h_m, ppm=200):
    """a sash window's woodwork, six over six, the panes clear: the frame round it, the two sashes'
    meeting rails thick across the middle, glazing bars 3 x 2 in each sash; painted drab, each piece
    lit from above (a pale top edge, a dark lower one) so it reads as moulded wood, not a flat grid"""
    W, H = round(w_m * ppm), round(h_m * ppm)
    base = Image.open(os.path.join(OUT, "panelling_paint.png")).convert("RGB")
    t = np.asarray(base.resize((max(W, 64), max(H, 64)))).astype(float)[:H, :W]
    across, up = np.meshgrid((np.arange(W) + 0.5) / ppm, h_m - (np.arange(H) + 0.5) / ppm)
    wood = np.zeros((H, W), bool)
    shade = np.ones((H, W))
    FR, BOT, MEET, BAR = 0.06, 0.08, 0.10, 0.032      # frame, bottom rail, meeting rails (both), bars
    zm = h_m / 2

    def piece(a0, a1, u0, u1):
        """a rectangle of wood (across a0..a1, up u0..u1): lit top, shadowed under, darker right"""
        nonlocal wood, shade
        on = (across >= a0) & (across < a1) & (up >= u0) & (up < u1)
        wood |= on
        e = 0.008
        shade = np.where(on & (up > u1 - e), 1.45, shade)
        shade = np.where(on & (up < u0 + e), 0.45, shade)
        shade = np.where(on & (across > a1 - e) & (up >= u0 + e) & (up <= u1 - e), 0.7, shade)
    for (a0, a1, u0, u1) in ((0, FR, 0, h_m), (w_m - FR, w_m, 0, h_m), (0, w_m, h_m - FR, h_m), (0, w_m, 0, BOT),
                             (0, w_m, zm - MEET / 2, zm + MEET / 2)):
        piece(a0, a1, u0, u1)
    for (lo, hi) in ((BOT, zm - MEET / 2), (zm + MEET / 2, h_m - FR)):
        for k in (1, 2):
            c = FR + (w_m - 2 * FR) * k / 3
            piece(c - BAR / 2, c + BAR / 2, lo, hi)
        c = (lo + hi) / 2
        piece(FR, w_m - FR, c - BAR / 2, c + BAR / 2)
    # the meeting rails: two (the upper sash's in front), a dark line between
    shade = np.where(wood & (np.abs(up - zm) < 0.004), 0.3, shade)
    img = t * shade[..., None] * 0.9
    return Image.fromarray(np.dstack([np.clip(img, 0, 255), wood * 255.0]).astype(np.uint8))


def main():
    out = {}
    for k, n in enumerate(FLOOR):
        out[n] = cut("props_floor_fal.png", k)
    for k, n in enumerate(SIDE):
        # (pure chroma green: a strict key keeps the lamp's pale green glass; no cleaning, so the
        # bell's thin spring stays)
        out[n] = cut("props_side_fal.png", k, margin=70, clean=False)
    out.pop("nightcap")                        # (replaced: a simpler one, below)
    # props_more_fal.png (2 x 2): a plain slumped nightcap, an inkpot and quill, a writing pad, a top hat
    for k, n in enumerate(["nightcap", "inkpot", "pad", "top_hat"]):
        out[n] = cut("props_more_fal.png", k, cols=2, rows=2, margin=70, clean=False)
    # the big key hangs from a hook: turned to hang straight down (its ring at the top), a hook drawn in
    key = out["key"].rotate(45, resample=Image.BICUBIC, expand=True)
    a = np.asarray(key)
    ys, xs = np.where(a[..., 3] > 40)
    key = key.crop((xs.min(), ys.min(), xs.max() + 1, ys.max() + 1))
    hook_h = key.height // 6
    k2 = Image.new("RGBA", (key.width, key.height + hook_h), (0, 0, 0, 0))
    k2.alpha_composite(key, (0, hook_h))
    d = ImageDraw.Draw(k2)
    ring_x = int(np.mean(np.where(np.asarray(key)[: key.height // 5, :, 3] > 40)[1]))
    w_ = max(3, key.width // 10)
    d.rectangle((ring_x - w_ // 2, 0, ring_x + w_ // 2, hook_h + key.height // 14), fill=(38, 34, 30, 255))
    d.ellipse((ring_x - w_, 0, ring_x + w_, w_ * 2), fill=(30, 27, 24, 255))
    out["key"] = k2
    # the closet door: a plain two-panel door let into the wall, its edge dark, a brass knob
    img, ac, up = painted("door_paint.png", 0.75, 2.0, 200, [(0.10, 0.65)], [(0.12, 0.88), (1.00, 1.86)])
    img = knob(img, ac, up, 0.75 - 0.09, 0.95)
    out["closet_door"] = Image.fromarray(np.dstack([np.clip(img, 0, 255), np.full(img.shape[:2], 255.0)]).astype(np.uint8))
    # the lumber-room's shutters, closed: two leaves of two panels each, a crack of night between
    img, ac, up = painted("panelling_paint.png", 1.0, 2.2, 160, [(0.07, 0.44), (0.56, 0.93)],
                          [(0.10, 1.02), (1.18, 2.10)])
    img = np.where((np.abs(ac - 0.5) < 0.012)[..., None], np.array([6.0, 6.0, 9.0]), img)
    out["shutters"] = Image.fromarray(np.dstack([np.clip(img, 0, 255), np.full(img.shape[:2], 255.0)]).astype(np.uint8))
    # the brass plate on the office door
    W, H = 240, 96
    pl = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(pl)
    d.rounded_rectangle((0, 0, W - 1, H - 1), 10, fill=(150, 112, 40, 255), outline=(70, 50, 15, 255), width=4)
    d.rounded_rectangle((10, 10, W - 11, H - 11), 6, outline=(190, 150, 70, 255), width=2)
    try:
        font = ImageFont.truetype("georgiab.ttf", 30)
    except OSError:
        font = ImageFont.load_default()
    for (txt, y) in (("COUNTING", 30), ("HOUSE", 66)):
        tw = d.textlength(txt, font=font)
        d.text(((W - tw) / 2, y), txt, font=font, fill=(45, 30, 8, 255), anchor="ls")
    for sx in (20, W - 20):
        d.ellipse((sx - 5, H // 2 - 5, sx + 5, H // 2 + 5), fill=(80, 60, 20, 255))
    out["sign"] = pl
    # the sash windows' woodwork, in front of each pane (the candle's reflection is behind it)
    for n, (w_m, h_m) in SASHES.items():
        out[n] = sash(w_m, h_m)
    for n, im in out.items():
        im.save(os.path.join(OUT, f"prop_{n}.png"))
    print("props:", ", ".join(f"{n} {im.size[0]}x{im.size[1]}" for n, im in out.items()))


if __name__ == "__main__":
    main()
