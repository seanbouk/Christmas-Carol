"""The front end: the loading screen (the logo) and the title (the door knocker, Scrooge's face reflected
in it, PRESS START), both in VDP2's hi-res mode, 640x448 interlaced.

    python tools/front/build_front.py [preview_dir]

Art (docs/front; placeholders are drawn when a file is missing, into docs/front/placeholder):
  - logo.png: the loading screen. 4:3, square pixels, any size (at least 1408x1056 is best), on black.
  - door.png: the title: the door and its knocker. 4:3, square pixels, the same framing rules.
  - mirror.png: the same size as door.png: where the knocker's polished brass shows Scrooge's face.
    White mirror, black not; grey edges are fine (they fade the reflection into the brass).
  - mirror_height.png (optional): the polished part's shape as a height map (white nearest you). Without
    it the mirror is taken as a dome over its white area.
Every picture is squeezed to 640x448 (the Saturn's pixels are narrower than tall: a 4:3 picture fills the
TV) and cut to 256 colours. Keep text and anything important inside the middle 90% (TVs crop the edges),
and avoid single-pixel horizontal lines (interlace makes them flicker).

Writes saturn/level/cd/FRONT.DAT and saturn/level/gen/front_data.h. FRONT.DAT: the logo (palette, pattern
names, cells), then the title (the door's palette, pattern names and cells; the reflection's tables;
the two faces; their palettes). See front_data.h for the layout.
"""
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
ART = os.path.join(ROOT, "docs", "front")
PH = os.path.join(ART, "placeholder")
SRC = os.path.join(ART, "source")
W, H = 640, 448                       # the screen (hi-res A: the game's own clock)
CW, CH = W // 8, H // 8               # in cells (80 x 56)
MW = 1600                             # placeholder masters: 1600 x 1200, square pixels
MH = 1200
TEXT_N = 16                           # door palette entries kept for PRESS START (its fade)
TEXT0 = 256 - TEXT_N
FACE = 256                            # the faces: 256 x 256, 5-bit luminance


def rgb555(c):
    r, g, b = (int(np.clip(round(v / 255 * 31), 0, 31)) for v in c)
    return 0x8000 | (b << 10) | (g << 5) | r


# ---------------------------------------------------------------- placeholders
def placeholder_logo():
    im = Image.new("RGB", (MW, MH), (0, 0, 0))
    d = ImageDraw.Draw(im)
    big = ImageFont.truetype("C:/Windows/Fonts/georgiab.ttf", 150)
    small = ImageFont.truetype("C:/Windows/Fonts/georgia.ttf", 46)
    for txt, f, y, col in [("SEAN OF EARTH", big, 470, (236, 226, 200)), ("(placeholder logo)", small, 690, (120, 110, 96))]:
        w = d.textlength(txt, font=f)
        d.text(((MW - w) / 2, y), txt, font=f, fill=col)
    return im


def placeholder_door():
    """a dark green panelled street door at night, a brass knocker: a backplate, a polished dome (the
    mirror) and a ring below it; a street lamp's warm light from the upper left"""
    rng = np.random.default_rng(3)
    yy, xx = np.mgrid[0:MH, 0:MW].astype(float)
    grain = rng.standard_normal((MH // 4, MW)).repeat(4, 0)
    from scipy.ndimage import gaussian_filter
    grain = gaussian_filter(grain, 2)
    base = np.array([28, 46, 38], float)
    img = base[None, None, :] * (1 + 0.10 * grain[..., None])
    # panels: raised fields with bevels
    for (x0, y0, x1, y1) in [(150, 60, 720, 560), (880, 60, 1450, 560), (150, 700, 720, 1140), (880, 700, 1450, 1140)]:
        inside = (xx >= x0) & (xx < x1) & (yy >= y0) & (yy < y1)
        img[inside] *= 1.12
        for e, s in [((xx >= x0) & (xx < x0 + 14) & inside, 1.5), ((yy >= y0) & (yy < y0 + 14) & inside, 1.45),
                     ((xx >= x1 - 14) & inside, 0.55), ((yy >= y1 - 14) & inside, 0.5)]:
            img[e] *= s
    # lamp light: brighter upper left, falling off
    light = 0.55 + 0.9 * np.exp(-(((xx - 200) / 1100) ** 2 + ((yy - 100) / 900) ** 2))
    img *= light[..., None]
    brass = np.array([200, 150, 70], float)
    cx, cy, R = 800, 520, 190
    # backplate: a rounded oval
    bp = (((xx - cx) / 290) ** 2 + ((yy - (cy + 130)) / 420) ** 2) <= 1
    shade = 0.45 + 0.4 * np.clip(1 - ((xx - cx + 150) ** 2 + (yy - cy + 200) ** 2) / 600 ** 2, 0, 1)
    img[bp] = (brass[None, :] * shade[bp][:, None] * 0.8)
    # the ring hanging below the dome (a torus seen face on)
    r = np.hypot((xx - cx) / 1.0, (yy - (cy + 330)) / 1.0)
    ring = np.abs(r - 170) < 26
    rs = np.clip(1 - np.abs(r - 170) / 26, 0, 1)
    img[ring] = brass[None, :] * (0.35 + 0.75 * rs[ring][:, None]) * shade[ring][:, None] * 1.4
    # the dome's rim
    d = np.hypot(xx - cx, yy - cy)
    rim = (d >= R) & (d < R + 22)
    img[rim] = brass[None, :] * (0.5 + 0.5 * shade[rim][:, None]) * 0.9
    mirror = np.clip((R - d) / 3.0, 0, 1)
    door = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))
    return door, Image.fromarray((mirror * 255).astype(np.uint8))


def art(name, make):
    for d in (ART, PH):
        p = os.path.join(d, name)
        if os.path.exists(p) and d == ART:
            return Image.open(p), False
    os.makedirs(PH, exist_ok=True)
    out = make()
    return out, True


# ---------------------------------------------------------------- screens
def squeeze(im, resample=Image.LANCZOS):
    """a 4:3 square-pixel picture to the screen's 640x448 (its pixels narrower than tall), with a touch of
    vertical softening against interlace flicker"""
    im = im.convert("RGB").resize((W, H * 2), resample).resize((W, H), Image.BOX)
    return im


def quantise(im, n, transparent_mask=None):
    """indices 1..n (0 stays transparent where the mask says), and the palette"""
    q = im.quantize(colors=n, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.FLOYDSTEINBERG)
    idx = np.asarray(q).astype(np.int32) + 1
    pal = np.array(q.getpalette()[:3 * n]).reshape(-1, 3)
    if transparent_mask is not None:
        idx[transparent_mask] = 0
    return idx, pal


def cells(idx, cpd_off):
    """unique 8x8 cells (8 bpp) and the 2-word pattern names for a 640x448 picture on a 128x64-cell
    plane (two pages); blank cells share one"""
    uniq, data, pnd = {}, bytearray(), np.zeros((64, 128), np.uint32)
    for cy in range(CH):
        for cx in range(CW):
            c = idx[cy * 8:cy * 8 + 8, cx * 8:cx * 8 + 8].astype(np.uint8).tobytes()
            if c not in uniq:
                uniq[c] = len(uniq)
                data += c
            pnd[cy, cx] = (cpd_off + uniq[c] * 64) >> 5
    blank = bytes(64)
    if blank not in uniq:
        uniq[blank] = len(uniq)
        data += blank
    b = (cpd_off + uniq[blank] * 64) >> 5
    for cy in range(64):
        for cx in range(128):
            if cy >= CH or cx >= CW:
                pnd[cy, cx] = b
    # two 64x64 pages side by side, each page row-major
    pages = np.concatenate([pnd[:, :64].ravel(), pnd[:, 64:].ravel()])
    return bytes(data), pages.astype(">u4").tobytes(), len(uniq)


def palette_words(pal, first=0):
    words = [0] * 256
    for i, c in enumerate(pal):
        words[first + i] = rgb555(c)
    return np.array(words, ">u2").tobytes()


# ---------------------------------------------------------------- the reflection
def face(path, box, flip, gamma=1.0):
    im = Image.open(path).convert("L").crop(box).resize((FACE, FACE), Image.LANCZOS)
    a = np.asarray(im).astype(float) / 255
    if flip:
        a = a[:, ::-1]                                   # a mirror shows you the other way round
    a = a ** gamma
    # fade the picture's edges to black: beyond them the reflection is the night behind him
    y, x = np.mgrid[0:FACE, 0:FACE] / (FACE - 1) * 2 - 1
    a *= np.clip((0.92 - np.hypot(x, y)) / 0.3, 0, 1)
    return np.clip(np.round(a * 31), 0, 31).astype(np.uint8)


def reflection_tables(mirror, height, gloss):
    """for each pixel of the mirror's bounding box of cells: where it looks in the face (du, dv from the
    face's middle, at rest), how far that moves as your head moves (k), and the gloss added over it
    (0-6; 7: not mirror). A convex mirror: the normal from the height map; your eye straight in front."""
    m = mirror.astype(float) / 255
    ys, xs = np.nonzero(m > 0.02)
    x0, x1 = (xs.min() // 8) * 8, (xs.max() // 8 + 1) * 8
    y0, y1 = (ys.min() // 8) * 8, (ys.max() // 8 + 1) * 8
    hgt = height.astype(float) / 255
    # normals: the height's slope (in screen pixels, the x step widened for the narrow pixels)
    par = (4 / 3) / (W / H)                              # a pixel's width over its height
    gy, gx = np.gradient(hgt * 40)
    gx = gx / par
    n = np.stack([-gx, -gy, np.ones_like(hgt)], -1)
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    # looking straight in, the reflection goes back out at twice the surface's tilt: that's where in
    # the face (as seen from the knocker) it lands
    rx, ry = 2 * n[..., 0] * n[..., 2], 2 * n[..., 1] * n[..., 2]
    span = 1.10                                          # the face's half-width, in reflected-direction units
    du = np.clip(np.round(rx / span * 127), -127, 127)
    dv = np.clip(np.round(ry / span * 127), -127, 127)
    # your head moving shifts it more where the surface is steep (the edges): k 8..31
    k = np.clip(np.round(8 + 23 * (1 - n[..., 2]) * 3), 8, 31)
    # the gloss: whatever the door art shows inside the mirror (the sky's glint on it) is added over the
    # face, in 7 levels (0: none), ordered-dithered between them
    bayer = np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]) / 16
    th = np.tile(bayer, (H // 4, W // 4))
    g = np.clip(gloss / GLOSS_TOP, 0, 1) ** (1 / GLOSS_GAMMA) * 6
    sh = np.clip(np.floor(g + th), 0, 6)
    sh = np.where(m > 0.5, sh, 7)
    # mixed edge pixels: ordered dither between mirror and not (a blend, at this resolution)
    sh = np.where((m > 0.02) & (m <= 0.5) & (m * 2 > th), np.clip(np.floor(g + th), 0, 6), sh)
    box = (slice(y0, y1), slice(x0, x1))
    w = (sh[box].astype(np.uint8) & 7) | (k[box].astype(np.uint8) << 3)
    # stored cell by cell, each cell's rows in turn (the order the VRAM holds them)
    cw, ch = (x1 - x0) // 8, (y1 - y0) // 8

    def by_cells(a):
        a = a.reshape(ch, 8, cw, 8).transpose(0, 2, 1, 3)
        return a.reshape(-1)
    tab = np.stack([by_cells(du[box].astype(np.int8).view(np.uint8)), by_cells(dv[box].astype(np.int8).view(np.uint8)),
                    by_cells(w)], -1).reshape(-1)
    return tab.tobytes(), (x0, y0, cw, ch), m > 0.5


GLOSS_TOP = 200.0                     # door-art luminance taken as the brightest gloss level
GLOSS_GAMMA = 1.6                     # levels spaced for the faint glints
GLOSS_FLOOR = 22.0                    # door-art luminance below this inside the mirror is the glass, not gloss
BLACK_PCT = 2.0                       # the door's darkest, this percentile up (below it: noise)


def refl_palette(ghost, gloss_rgb, black):
    """32 + gloss * 32 + luminance: the black glass carrying the face's light (Scrooge's warm in the
    lamplight; Marley's his own dismal light, "like a bad lobster in a dark cellar"), the sky's glint
    added over it"""
    words = [0] * 256
    for s in range(7):
        add = gloss_rgb * (s / 6) ** GLOSS_GAMMA * GLOSS_TOP / 255   # gloss_rgb: its hue, brightest part 1
        for l in range(32):
            f = (l / 31) ** 1.1
            if ghost:
                # the teal, its highlights lifting to a pale mint: more of the photograph's range shows
                c = np.array([0.62, 0.95, 0.80]) * f * 1.0 + np.array([0.30, 0.08, 0.18]) * max(0.0, f - 0.55) / 0.45
            else:
                c = np.array([1.0, 0.80, 0.58]) * f * 0.85
            c = black / 255 + c * (1 - black / 255)              # from the door's black, not 0
            words[32 + s * 32 + l] = rgb555(np.clip(c + add, 0, 1) * 255)
    return np.array(words, ">u2").tobytes()


# ---------------------------------------------------------------- build
def main():
    preview = sys.argv[1] if len(sys.argv) > 1 else None
    logo, ph_logo = art("logo.png", placeholder_logo)
    if ph_logo:
        logo.save(os.path.join(PH, "logo.png"))
    door_src = os.path.join(ART, "door.png")
    if os.path.exists(door_src):
        door = Image.open(door_src)
        mirror_m = Image.open(os.path.join(ART, "mirror.png"))
        ph_door = False
    else:
        door, mirror_m = placeholder_door()
        door.save(os.path.join(PH, "door.png")); mirror_m.save(os.path.join(PH, "mirror.png"))
        ph_door = True
    hpath = os.path.join(ART, "mirror_height.png")

    # the logo
    lidx, lpal = quantise(squeeze(logo), 255)
    lcells, lpnd, ln = cells(lidx, 0)
    # the door, with PRESS START over it
    d = squeeze(door)
    mir = np.asarray(squeeze(mirror_m.convert("RGB")).convert("L"))
    if os.path.exists(hpath):
        hgt = np.asarray(squeeze(Image.open(hpath).convert("RGB")).convert("L")).astype(float)
    else:
        # a dome over the mirror: height from the distance to its edge
        from scipy.ndimage import distance_transform_edt
        par = (4 / 3) / (W / H)
        dist = distance_transform_edt(mir > 127, sampling=(1.0, par))
        r = dist.max()
        hgt = np.sqrt(np.clip(1 - ((r - dist) / r) ** 2, 0, 1)) * 255
    # the gloss: the door art's own light inside the mirror, and its hue
    da = np.asarray(d).astype(float)
    gl = np.clip(da.max(-1) - GLOSS_FLOOR, 0, None) * (mir > 127)     # (the black glass's own grain: none)
    gw = gl[..., None] * (gl[..., None] > 30)
    gloss_rgb = (da * gw).sum((0, 1)) / max(gw.sum(), 1e-6) if gw.sum() > 0 else np.ones(3) * 200
    gloss_rgb = gloss_rgb / gloss_rgb.max()
    tab, (rx0, ry0, rcw, rch), is_mirror = reflection_tables(mir, hgt, gl)
    didx, dpal = quantise(d, TEXT0 - 1, transparent_mask=is_mirror)
    # the glass's black: the door's own darkest, as the Saturn shows it (RGB555), the darkest 2% of
    # it set aside as noise; the reflection is lifted from it, so it isn't blacker than the door
    shown = np.round(np.asarray(dpal, float) / 255 * 31) * 255 / 31
    door_px = shown[didx[(didx >= 1) & ~is_mirror] - 1]
    lum = door_px @ np.array([0.299, 0.587, 0.114])
    t = np.percentile(lum, BLACK_PCT)
    black = door_px[np.abs(lum - t) <= 4].mean(0)
    # PRESS START: its own 16 entries (the game fades them), drawn into the door's bottom panel
    txt = Image.new("L", (W, H), 0)
    dr = ImageDraw.Draw(txt)
    f = ImageFont.truetype("C:/Windows/Fonts/georgiab.ttf", 26)
    s = "PRESS START"
    tw = dr.textlength(s, font=f)
    ty = round(H * 0.86)
    dr.text(((W - tw) / 2, ty), s, font=f, fill=255)
    t = np.asarray(txt.resize((W, H * 2)).resize((W, H), Image.BOX)).astype(int)
    lev = np.round(t / 255 * (TEXT_N - 1)).astype(int)
    didx = np.where(lev > 0, TEXT0 + lev, didx)
    # the text's ramp blends to the door's colour where it's drawn (the average there)
    under = np.array(d)[t > 0].mean(0) if (t > 0).any() else np.zeros(3)
    text_rgb = np.array([236, 226, 200])
    dcells, dpnd, dn = cells(didx, 0)
    # the faces
    sface = face(os.path.join(SRC, "scrooge_face_fal.png"), (250, 230, 830, 810), True, 0.9)
    mface = face(os.path.join(SRC, "marley_face_fal.png"), (212, 170, 812, 770), True, 1.0)

    blobs = [("LOGO_PAL", palette_words(lpal, 1)), ("LOGO_PND", lpnd), ("LOGO_CPD", lcells),
             ("DOOR_PAL", palette_words(dpal, 1)), ("DOOR_PND", dpnd), ("DOOR_CPD", dcells),
             ("REFL_TAB", tab), ("FACE_S", sface.tobytes()), ("FACE_M", mface.tobytes()),
             ("REFL_PAL_S", refl_palette(False, gloss_rgb, black)), ("REFL_PAL_M", refl_palette(True, gloss_rgb, black))]
    dat, L = bytearray(), ["/* generated by tools/front/build_front.py: the front end (cd/FRONT.DAT) */",
                           "#ifndef FRONT_DATA_H", "#define FRONT_DATA_H"]
    logo_end = None
    for name, b in blobs:
        while len(dat) % 2048:
            dat.append(0)
        if name == "DOOR_PAL":
            logo_end = len(dat)
        L.append(f"#define FR_{name}_OFF {len(dat)}")
        L.append(f"#define FR_{name}_SIZE {len(b)}")
        dat += b
    L += [f"#define FR_LOGO_BYTES {logo_end}   /* the logo: read first */",
          f"#define FR_DAT_SIZE {len(dat)}",
          f"#define FR_REFL_X {rx0}", f"#define FR_REFL_Y {ry0}", f"#define FR_REFL_CW {rcw}", f"#define FR_REFL_CH {rch}",
          f"#define FR_TEXT0 {TEXT0}", f"#define FR_TEXT_N {TEXT_N}",
          "/* PRESS START's colour at full, and the door's under it (the text fades between them) */",
          f"static const uint8_t fr_text_rgb[2][3] = {{ {{ {', '.join(str(int(v)) for v in text_rgb)} }}, {{ {', '.join(str(int(v)) for v in under)} }} }};",
          "#endif"]
    open(os.path.join(ROOT, "saturn", "level", "cd", "FRONT.DAT"), "wb").write(dat)
    open(os.path.join(ROOT, "saturn", "level", "gen", "front_data.h"), "w", newline="\n").write("\n".join(L) + "\n")
    print(f"front: logo {ln} cells{' (placeholder)' if ph_logo else ''}, door {dn} cells{' (placeholder)' if ph_door else ''}, "
          f"mirror {rcw}x{rch} cells at {rx0},{ry0}; glass black {black.round().astype(int).tolist()}; FRONT.DAT {len(dat) // 1024} KiB")
    assert dn * 64 <= 0x50000, "the door's cells overrun its VRAM (A0, A1 and B0 up to 0x50000)"
    assert ln * 64 <= 0x50000
    assert rcw * rch * 64 <= 0x10000 - 0x800, "the mirror's cells overrun B1"
    assert FR_FIT(logo_end) and FR_FIT(len(dat) - logo_end), "FRONT.DAT doesn't fit in low work RAM below the sound's keep-alive sector"
    if preview:
        os.makedirs(preview, exist_ok=True)
        lp = np.zeros((256, 3)); lp[1:len(lpal) + 1] = lpal
        Image.fromarray(lp[lidx].astype(np.uint8)).save(os.path.join(preview, "logo.png"))
        dp = np.zeros((256, 3)); dp[1:len(dpal) + 1] = dpal
        for i in range(TEXT_N):
            dp[TEXT0 + i] = under + (text_rgb - under) * i / (TEXT_N - 1)
        img = dp[didx]
        # the reflection at rest, as the game draws it
        t3 = np.frombuffer(tab, np.uint8).reshape(-1, 3)
        pal = np.frombuffer(refl_palette(False, gloss_rgb, black), ">u2")
        out = np.zeros((rch * 8, rcw * 8, 3))
        i = 0
        for cy in range(rch):
            for cx in range(rcw):
                for yy in range(8):
                    for xx in range(8):
                        du, dv, w = int(np.int8(t3[i, 0])), int(np.int8(t3[i, 1])), int(t3[i, 2]); i += 1
                        if (w & 7) == 7:
                            continue
                        lum = sface[(128 + dv) & 255, (128 + du) & 255]
                        c = int(pal[32 + (w & 7) * 32 + lum])
                        out[cy * 8 + yy, cx * 8 + xx] = [(c & 31) * 8, ((c >> 5) & 31) * 8, ((c >> 10) & 31) * 8]
        sub = img[ry0:ry0 + rch * 8, rx0:rx0 + rcw * 8]
        hole = didx[ry0:ry0 + rch * 8, rx0:rx0 + rcw * 8] == 0
        sub[hole] = out[hole]
        Image.fromarray(img.astype(np.uint8)).resize((W, H * 2), Image.NEAREST).save(os.path.join(preview, "title.png"))
        print("previews ->", preview)


def FR_FIT(n):
    # the logo, then the title, each read to 0x68000: clear of the sector the sound reads to keep the
    # drive spinning (after its two line buffers: saturn/level/audio.c), which may come while the title waits
    return n <= 2 * ((0x100000 - 0x68000 - 2048) // 2 // 2048 * 2048)


if __name__ == "__main__":
    main()
