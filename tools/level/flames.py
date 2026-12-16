"""Fire and flame sprites, drawn by the VDP1 in 4-bit colour-bank mode through VDP2 CRAM (sprite
register 1, priority 7): they skip the scene's halving and burn at full brightness, and their colours
can change at run time (the coal and grate glow as the fire takes).

    python tools/level/flames.py [preview.png]

  fire     8 frames, 16 x 32: the grate's flames (heat: red edges to a white-yellow core)
  candle   8 frames, 16 x 32: slimmer; blue at the foot, pale yellow almost all the way up, a little
           orange at the tip (coloured by place in the flame, not heat)
  grate    the iron grate's front (fal, keyed off green), 64 x 36
  coal     the heap of coal behind it (fal, keyed), 64 x 24
  ghost    Marley (fal, lit on black), 130 high: front, ~45 degrees turned, pointing, pointing out;
           each the whole figure (blacks clear) and its highlights alone
  phantoms the spirits outside the window (fal sheet), 48 high for the tallest, one dim blue layer
Each sprite's index 0 is clear. Palettes: fire, fire dim (reflections), candle, candle dim, and the
grate's and coal's cold and lit colours (the game blends between them).

Writes saturn/level/gen/flames.h.
"""
import math
import os
import sys

import numpy as np
from PIL import Image

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SRC = os.path.join(ROOT, "docs", "map", "textures", "source")
W, H, FRAMES = 16, 32, 8
KEYS = [(0.0, (10, 1, 0)), (0.30, (26, 6, 0)), (0.55, (31, 14, 1)), (0.78, (31, 24, 5)), (1.0, (31, 31, 22))]


def ramp(t):
    for (a, ca), (b, cb) in zip(KEYS, KEYS[1:]):
        if t <= b:
            f = (t - a) / (b - a)
            return tuple(round(x + (y - x) * f) for x, y in zip(ca, cb))
    return KEYS[-1][1]


def frame(k, slim=1.0):
    """heat 0..1 per texel, s (0 tip .. 1 base) and r (0 middle .. 1 edge): a teardrop, its upper part
    licking side to side"""
    ph = 2 * math.pi * k / FRAMES
    img, sv, rv = np.zeros((H, W)), np.zeros((H, W)), np.zeros((H, W))
    tip = 0.04 + 0.05 * (0.5 + 0.5 * math.sin(ph * 2 + 1.3))
    for y in range(H):
        v = (y + 0.5) / H
        if v < tip:
            continue
        s = (v - tip) / (1 - tip)
        wid = slim * 0.46 * math.sin(math.pi * min(1.0, s / 0.8) * 0.5) ** 0.9 * max(0.0, 1 - max(0.0, s - 0.78) * 4.2)
        lick = (1 - s) ** 1.6 * (0.16 * math.sin(ph + s * 5.0) + 0.06 * math.sin(2 * ph + s * 11.0)) * slim
        for x in range(W):
            u = (x + 0.5) / W - 0.5 - lick
            if wid <= 0 or abs(u) >= wid:
                continue
            r = abs(u) / wid
            img[y, x] = max(0.02, min(1.0, (1 - r ** 1.6) * (0.35 + 0.65 * s ** 0.6) * 1.15))
            sv[y, x], rv[y, x] = s, r
    return img, sv, rv


def pack(idx):
    out = []
    for row in idx:
        out += [(int(row[i]) << 4) | int(row[i + 1]) for i in range(0, idx.shape[1], 2)]
    return out


def keyed(name, w, h, margin=40):
    """a fal picture on flat green: keyed, cropped to what's left, resized; indices 1..15 by brightness
    (quantiles, so all fifteen are used), 0 clear"""
    a = np.asarray(Image.open(os.path.join(SRC, name)).convert("RGB")).astype(float)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    keep = ~((g > r + margin) & (g > b + margin))
    ys, xs = np.where(keep)
    a, keep = a[ys.min():ys.max() + 1, xs.min():xs.max() + 1], keep[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    lum = a @ np.array([0.3, 0.59, 0.11])
    im = Image.fromarray(np.clip(lum, 0, 255).astype(np.uint8)).resize((w, h), Image.BOX)
    al = Image.fromarray((keep * 255).astype(np.uint8)).resize((w, h), Image.BOX)
    L, A = np.asarray(im).astype(float), np.asarray(al) >= 128
    q = np.quantile(L[A], np.linspace(0, 1, 16)[1:-1]) if A.any() else np.zeros(14)
    return np.where(A, 1 + np.searchsorted(q, L), 0).astype(np.uint8)


# Marley's sprites: (source, its vapour-free copy, crop x0, x1). The fal pictures share scale and
# the head (its middle at x 450), so a crop at the same scale (8.556 source pixels a texel) keeps
# him the same size in each; the game puts the head over his place.
GHOST_Y = (49, 1160)
GHOST_PX = 616 / 72
GHOST_SPRITES = [("float_fal", 210, 826),       # front
                 ("rt30", 210, 826),            # body turned ~30 degrees (the game mirrors it)
                 ("rt60", 210, 826),            # ... ~60
                 ("rt90", 210, 826),            # ... 90: in profile (the head still to you)
                 ("point_fal", 190, 874),       # front, pointing past you (at the window)
                 ("point_jaw_fal", 190, 874),   # ... his jaw dropped, the mouth a black hole
                 ("point_half_fal", 190, 874),  # ... the jaw half open (on its way down)
                 ("float_talk", 210, 826),      # the views again, the mouth half open (talking:
                 ("rt30_talk", 210, 826),       # tools/level/marley_talk.py)
                 ("rt60_talk", 210, 826),
                 ("rt90_talk", 210, 826)]
GHOST_CHAIN = {"float_talk": "float_fal", "rt30_talk": "rt30", "rt60_talk": "rt60", "rt90_talk": "rt90"}


def ghost_layers(name, chain, x0, x1, lo=72, hi=242, clear=0.20, hi1=0.78, hi2=0.90, waist=560):
    """a fal figure lit on black, for a Pepper's-ghost look: the levels crushed (lo..hi to 0..1), then
    the dark below `clear` cut out (index 0), the middle in 13 steps (1-13: drawn half-transparent)
    and the highlights in two (14 near white, 15 white). Below the waist, the hanging chain (where the
    figure and `chain`, the same picture with the vapour taken out, are both bright) keeps levels
    nearer the raw picture's, so it isn't lost with the vapour. Returns (all, highlights only): the
    second is drawn opaque over the first."""
    y0, y1 = GHOST_Y
    w = round((x1 - x0) / GHOST_PX)
    a = np.asarray(Image.open(os.path.join(SRC, name)).convert("L")).astype(float)[y0:y1, x0:x1]
    c = np.asarray(Image.open(os.path.join(SRC, chain)).convert("L")).astype(float)[y0:y1, x0:x1]
    h = round((y1 - y0) / GHOST_PX)
    low = np.clip((np.arange(a.shape[0])[:, None] + y0 - waist) / 80, 0, 1) * np.ones_like(a)
    down = lambda v: np.asarray(Image.fromarray(np.clip(v, 0, 255).astype(np.uint8)).resize((w, h), Image.BOX)).astype(float)
    L = np.clip((down(a) - lo) / (hi - lo), 0, 1)
    Lc = np.clip((down(np.minimum(a, c)) - 30) / (235 - 30), 0, 1) * (down(low * 255) / 255)
    L = np.maximum(L, np.minimum(Lc, hi2 - 0.01))     # (the chain at most near white)
    mid = np.clip(1 + np.floor((L - clear) / (hi1 - clear) * 13), 1, 13)
    idx = np.where(L < clear, 0, np.where(L >= hi2, 15, np.where(L >= hi1, 14, mid))).astype(np.uint8)
    return idx, np.where(idx >= 14, idx, 0).astype(np.uint8)


def phantom_sprites(name, rows, cuts, lo=60, hi=235, clear=0.18, tallest_m=1.75):
    """the figures of a fal sheet on black, cut apart at `cuts` (x: where the columns are darkest), each cropped and
    scaled by one factor (the tallest `rows` texels high, widths rounded up to 8); indices 1-15 by
    crushed brightness, 0 clear. Returns the sprites and each one's world height (Q10 m)."""
    a = np.asarray(Image.open(os.path.join(SRC, name)).convert("L")).astype(float)
    from scipy import ndimage
    cuts = [0] + list(cuts) + [a.shape[1]]
    # each figure is the pieces (connected, a little dilated so a chain's links hold together) whose
    # middles fall between its cuts: no slivers of its neighbours at its edges
    lab, n = ndimage.label(ndimage.binary_dilation(a > 60, iterations=3), np.ones((3, 3)))
    mid = ndimage.center_of_mass(np.ones_like(a), lab, range(1, n + 1))
    owner = np.zeros(n + 1, int) - 1
    for k, (_, cx) in enumerate(mid):
        owner[k + 1] = int(np.searchsorted(cuts, cx) - 1)
    boxes, keep = [], []
    for f, (x0, x1) in enumerate(zip(cuts, cuts[1:])):
        m = (owner[lab] == f) & (lab > 0)
        ys, xs = np.where(m & (a > 100))
        boxes.append((xs.min(), ys.min(), xs.max() + 1, ys.max() + 1))
        keep.append(m)
    tall = max(b[3] - b[1] for b in boxes)
    k = rows / tall
    out, size = [], []
    for (x0, y0, x1, y1), m in zip(boxes, keep):
        h = max(8, round((y1 - y0) * k))
        w = max(8, -(-round((x1 - x0) * k) // 8) * 8)
        im = Image.fromarray((a * m)[y0:y1, x0:x1].astype(np.uint8)).resize((w, h), Image.BOX)
        L = np.clip((np.asarray(im).astype(float) - lo) / (hi - lo), 0, 1)
        out.append(np.where(L < clear, 0, np.clip(1 + np.floor((L - clear) / (1 - clear) * 15), 1, 15)).astype(np.uint8))
        size.append(round(tallest_m * (y1 - y0) / tall * 1024))
    return out, size


def rgb555(c):
    return (min(31, round(c[2])) << 10) | (min(31, round(c[1])) << 5) | min(31, round(c[0]))


def main():
    fire = []
    for k in range(FRAMES):
        img, _, _ = frame(k)
        fire.append(np.where(img > 0, np.clip(np.round(1 + img * 14), 1, 15), 0).astype(np.uint8))
    fire_cols = [(0, 0, 0)] + [ramp((i - 1) / 14) for i in range(1, 16)]
    # the candle's, by place: 1-3 blue (the foot), 4-6 orange (the tip), 7-15 pale yellow
    candle = []
    for k in range(FRAMES):
        img, sv, rv = frame(k, slim=0.72)
        idx = np.zeros((H, W), np.uint8)
        on = img > 0
        foot = on & (sv > 0.86)
        tipz = on & ~foot & ((sv < 0.16) | ((sv < 0.4) & (rv > 0.8)))
        body = on & ~foot & ~tipz
        idx[foot] = np.clip(np.round(1 + (1 - rv[foot]) * 2), 1, 3)
        idx[tipz] = np.clip(np.round(4 + sv[tipz] / 0.4 * 2), 4, 6)
        idx[body] = np.clip(np.round(7 + img[body] * 8), 7, 15)
        candle.append(idx)
    candle_cols = [(0, 0, 0), (5, 7, 22), (9, 13, 29), (15, 19, 31), (31, 12, 2), (31, 17, 4), (31, 22, 8)]
    candle_cols += [(31, 25 + 6 * t, 12 + 14 * t) for t in np.linspace(0, 1, 9)]
    grate = keyed("grate_fal.png", 64, 36)
    coal = keyed("coal_fal.png", 64, 24)
    # Marley's ghost (fal, after Leech; no legs: he floats, his chain hanging like a tail), a Pepper's
    # ghost: the blacks cut out, the middle half-transparent (a VDP1 palette), the highlights drawn
    # again over it, opaque and at full brightness (a colour bank: near white with a blue tint, white).
    # Views (front, ~45 degrees turned: the game mirrors it) and the pointing poses, the head always to us.
    views = [ghost_layers(f"ghost_{n}.png", f"ghost_{GHOST_CHAIN.get(n, n)}_chain.png", x0, x1) for n, x0, x1 in GHOST_SPRITES]
    ghost = views[0][0]
    # the phantoms outside the window (fal sheet: seven figures, the last the living woman and her
    # infant on a doorstep), cut apart at the black between them, all at one scale; one layer each,
    # drawn opaque in a dim blue (a colour bank: the night beyond is black)
    phantoms, ph_size = phantom_sprites("phantoms_fal.png", 48, (256, 520, 840, 1080, 1312))
    # the woman and her infant on a doorstep below, lit by the one gas lamp on the wall above her
    # (fal: the lamp, her, the child and a little step and pavement; all else black): warm
    phantoms, ph_size = phantoms[:5], ph_size[:5]
    woman, woman_size = phantom_sprites("woman_lamp_fal.png", 56, (), lo=18, hi=230, clear=0.10, tallest_m=2.3)
    phantoms.append(woman[0]); ph_size.append(woman_size[0])
    ghost_cols = [(0, 0, 0)] * 14 + [(20, 25, 31), (30, 31, 31)]
    # the half-transparent pass's VDP1 palette (15-bit, MSB set; the scene's colours are stored
    # doubled, so these are too: pale, near white at the top)
    ghost_lut = [(0, 0, 0)] + [(min(31, (3 + i * 1.35) * 2.1), min(31, (6 + i * 1.45) * 2.1), min(31, (13 + i * 1.3) * 2.2))
                               for i in range(15)]
    # the bell's orb: a soft round glow, blue-white at the heart
    yy, xx = np.mgrid[0:16, 0:16]
    r2 = ((xx + 0.5) / 16 * 2 - 1) ** 2 + ((yy + 0.5) / 16 * 2 - 1) ** 2
    orb = np.where(r2 < 1, np.clip(np.round(1 + np.clip(1 - r2, 0, 1) ** 1.2 * 14), 1, 15), 0).astype(np.uint8)
    orb_cols = [(0, 0, 0)] + [(2 + i * 2.0, 5 + i * 1.8, 14 + i * 1.2) for i in range(15)]
    # the grate: iron greys; lit, a warm sheen. The coal: cold, black with grey edges; lit, its darkest
    # (the crevices) glow brightest, the lumps a deep red, their edges orange
    grate_cold = [(0, 0, 0)] + [(1 + i * 0.5, 1 + i * 0.5, 1.2 + i * 0.5) for i in range(15)]
    grate_lit = [(0, 0, 0)] + [(2 + i * 1.6, 1 + i * 0.7, 0.5 + i * 0.25) for i in range(15)]
    coal_cold = [(0, 0, 0)] + [(0.5 + i * 0.55, 0.5 + i * 0.55, 0.6 + i * 0.55) for i in range(15)]
    coal_lit = [(0, 0, 0)] + [ramp(max(0.0, 0.95 - i * 0.12)) if i < 5 else
                              ((10 + (i - 5) * 1.5, 1 + (i - 5) * 0.6, 0) if i < 12 else (28, 10 + (i - 12) * 3, 1))
                              for i in range(15)]
    # two blobs: fl_tex, always in VDP1 VRAM after the level's textures; fl_marley (his sprites), put
    # there only while he's about, over textures that can't be seen from the sitting-room
    blob, mblob, offs = [], [], {}
    for name, frames_ in (("FIRE", fire), ("CANDLE", candle), ("GRATE", [grate]), ("COAL", [coal]),
                          ("ORB", [orb])) + tuple((f"GS{k}", [v[0]]) for k, v in enumerate(views)) + \
            tuple((f"GH{k}", [v[1]]) for k, v in enumerate(views)) + tuple((f"PH{k}", [p]) for k, p in enumerate(phantoms)):
        b = mblob if name[:2] in ("GS", "GH") else blob
        b += [0] * (-len(b) % 8)             # the VDP1 addresses a sprite in 8-byte steps: start each on one
        offs[name] = len(b)                  # (a sprite 4 bytes off showed its last 8 columns first)
        for f in frames_:
            b += pack(f)
    L = ["/* generated by tools/level/flames.py: fire and flame sprites (4-bit, colour bank via VDP2 CRAM) */",
         "#ifndef FLAMES_H", "#define FLAMES_H", f"#define FL_W {W}", f"#define FL_H {H}", f"#define FL_FRAMES {FRAMES}",
         f"#define FL_FRAME_BYTES {W * H // 2}",
         f"#define FL_OFF_FIRE {offs['FIRE']}", f"#define FL_OFF_CANDLE {offs['CANDLE']}",
         f"#define FL_OFF_GRATE {offs['GRATE']}", f"#define FL_GRATE_W {grate.shape[1]}", f"#define FL_GRATE_H {grate.shape[0]}",
         f"#define FL_OFF_COAL {offs['COAL']}", f"#define FL_COAL_W {coal.shape[1]}", f"#define FL_COAL_H {coal.shape[0]}",
         f"#define FL_GHOST_H {ghost.shape[0]}", f"#define FL_GS_N {len(views)}",
         "/* Marley's sprites (in fl_marley): offset of the whole figure, of its highlights, width, the head's middle (Q8 across) */",
         "static const uint32_t fl_gs[][4] = { " + ", ".join(
             f"{{ {offs[f'GS{k}']}, {offs[f'GH{k}']}, {v[0].shape[1]}, {round((450 - GHOST_SPRITES[k][1]) / (GHOST_SPRITES[k][2] - GHOST_SPRITES[k][1]) * 256)} }}"
             for k, v in enumerate(views)) + " };",
         f"#define FL_PH_N {len(phantoms)}",
         "/* the phantoms: offset, width, height (texels), world height (Q10 m) */",
         "static const uint32_t fl_ph[][4] = { " + ", ".join(
             f"{{ {offs[f'PH{k}']}, {p.shape[1]}, {p.shape[0]}, {ph_size[k]} }}" for k, p in enumerate(phantoms)) + " };",
         f"#define FL_OFF_ORB {offs['ORB']}",
         f"#define FL_TEX_BYTES {len(blob)}", f"#define FL_MARLEY_BYTES {len(mblob)}",
         "static const uint8_t fl_marley[] __attribute__((aligned(4))) = {",
         ",\n".join("    " + ", ".join(str(v) for v in mblob[i:i + 16]) for i in range(0, len(mblob), 16)),
         "};",
         "static const uint8_t fl_tex[] = {",
         ",\n".join("    " + ", ".join(str(v) for v in blob[i:i + 16]) for i in range(0, len(blob), 16)),
         "};"]

    def pal(name, cols, scale=1.0):
        L.append(f"static const uint16_t {name}[16] = {{ " +
                 ", ".join(f"0x{rgb555(tuple(c * scale for c in col)):04X}" for col in cols) + " };")
    pal("fl_cram_fire", fire_cols)
    pal("fl_cram_fire_dim", fire_cols, 0.6)
    pal("fl_cram_candle", candle_cols)
    pal("fl_cram_candle_dim", candle_cols, 0.6)
    pal("fl_cram_grate_cold", grate_cold)
    pal("fl_cram_grate_lit", grate_lit)
    pal("fl_cram_coal_cold", coal_cold)
    pal("fl_cram_coal_lit", coal_lit)
    pal("fl_cram_ghost", ghost_cols)
    pal("fl_cram_orb", orb_cols)
    pal("fl_cram_phantom", [(0, 0, 0)] + [(1.5 + i * 0.95, 3 + i * 1.15, 7 + i * 1.45) for i in range(15)])
    # the living, by gaslight: the woman warm and dim; the lamp's iron dark, its flame a pale yellow
    pal("fl_cram_woman", [(0, 0, 0)] + [(1.5 + i * 1.75, 1 + i * 1.35, 0.3 + i * 0.6) for i in range(13)] +
        [(29, 25, 12), (31, 30, 20)])
    L.append("static const uint16_t fl_lut_ghost[16] = { " +
             ", ".join(f"0x{(0x8000 | rgb555(c)) if i else 0:04X}" for i, c in enumerate(ghost_lut)) + " };")
    L.append("#endif")
    out = os.path.join(ROOT, "saturn", "level", "gen", "flames.h")
    open(out, "w", newline="\n").write("\n".join(L) + "\n")
    print(f"flames: fire and candle {FRAMES} frames, grate {grate.shape[1]}x{grate.shape[0]}, coal "
          f"{coal.shape[1]}x{coal.shape[0]}: {len(blob)} bytes -> {out}")
    if len(sys.argv) > 1:
        def show(idx, cols):
            return Image.fromarray(np.array([[[min(255, int(c * 8)) for c in cols[i]] for i in row] for row in idx], np.uint8))
        tiles = [show(f, fire_cols) for f in fire[:4]] + [show(f, candle_cols) for f in candle[:4]]
        S = Image.new("RGB", (1120, H * 5 + 420), (60, 50, 40))
        for k, t in enumerate(tiles):
            S.paste(t.resize((W * 5, H * 5), Image.NEAREST), (k * (W + 2) * 5, 0))
        y = H * 5 + 10
        for k, (g, gh) in enumerate(views):
            S.paste(show(g, ghost_lut).resize((g.shape[1] * 2, g.shape[0] * 2), Image.NEAREST), (340 + k * 170, H * 5 + 10))
        phc = [(0, 0, 0)] + [(1.5 + i * 0.95, 3 + i * 1.15, 7 + i * 1.45) for i in range(15)]
        x = 0
        for p in phantoms:
            S.paste(show(p, phc).resize((p.shape[1] * 2, p.shape[0] * 2), Image.NEAREST), (680 + x, H * 5 + 290))
            x += p.shape[1] * 2 + 6
        for idx, a, b in ((grate, grate_cold, grate_lit), (coal, coal_cold, coal_lit)):
            S.paste(show(idx, a).resize((idx.shape[1] * 5, idx.shape[0] * 5), Image.NEAREST), (0, y))
            S.paste(show(idx, b).resize((idx.shape[1] * 5, idx.shape[0] * 5), Image.NEAREST), (idx.shape[1] * 5 + 20, y))
            y += idx.shape[0] * 5 + 10
        S.save(sys.argv[1])


if __name__ == "__main__":
    main()
