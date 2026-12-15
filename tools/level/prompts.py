"""Proximity prompts ("A  Sit"): the interactions from tools/level/level.json and the prompt panels
the game shows on VDP2 NBG2 (over the 3D scene, with real translucency).

    python tools/level/prompts.py [preview.png]

Each label is pre-rendered as a small panel (button + label, anti-aliased), drawn straight in a
16-colour palette: index 0 clear, the panel's colours flagged for VDP2 colour calculation (the
CRAM MSB: blended with the scene behind), the text and button solid. Panels are cut into 8x8 cells
(shared where they repeat). The bottom row carries the hold bar: interior cells come in nine
variants, 0 to 8 pixels filled from the left.

Writes saturn/level/gen/prompts.h. Positions are in the map's coordinates (metres: x across, y
back, z up); the game converts them.
"""
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CFG = json.load(open(os.path.join(ROOT, "tools", "level", "level.json"), encoding="utf-8"))
IA = list(CFG.get("interactions", []))
def _rooms_mask(r):
    """the rooms a prompt shows from (level_wp_room ids 0..7: a number or a list), as bits; none given: all"""
    if r is None:
        return 255
    rs = r if isinstance(r, list) else [r]
    assert all(0 <= x < 8 for x in rs)
    return sum(1 << x for x in rs)


# Scrooge's look-at lines (tools/audio/barks.json): "Look" on A, standing, at each of their places
BARKS = json.load(open(os.path.join(ROOT, "tools", "audio", "barks.json"), encoding="utf-8"))
for _k, _l in enumerate(BARKS["look"]):
    _pts = _l["at"] if isinstance(_l["at"][0], list) else [_l["at"]]
    for _j, _p in enumerate(_pts):
        IA.append({"id": f"look_{_l['id']}" + (f"_{_j}" if len(_pts) > 1 else ""), "label": "Look", "button": "A",
                   "at": _p, "reach": _l["reach"], "look": _k, "rooms": _rooms_mask(_l.get("room"))})
FONT = ImageFont.truetype("C:/Windows/Fonts/georgiab.ttf", 11)
LETTER = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 9)

# palette: (r, g, b) 0..31, blend flag
CLEAR, PANEL, EDGE, TRACK = 0, 1, 2, 3
TEXT = [4, 5, 6, 7]                   # text coverage, light to full
BTN, BTN_EDGE, BTN_LETTER = 8, 9, 10
FILL, FILL_HI = 11, 12
PAL = {
    CLEAR: ((0, 0, 0), False),
    PANEL: ((2, 2, 3), True),          # near black, translucent: the scene darkens behind it
    EDGE: ((9, 7, 5), True),           # a warm rim
    TRACK: ((5, 4, 3), True),
    4: ((11, 10, 8), False), 5: ((17, 15, 12), False), 6: ((23, 21, 17), False), 7: ((30, 28, 23), False),
    BTN: ((26, 24, 19), False), BTN_EDGE: ((14, 12, 9), False), BTN_LETTER: ((3, 3, 4), False),
    FILL: ((31, 19, 6), False), FILL_HI: ((31, 27, 14), False),
}
H = 24                                 # panel height: two rows for the label, one for the bar
BAR_Y = 18                             # the bar's two rows of pixels


def panel(button, label):
    """the panel as palette indices, width a whole number of cells"""
    tw = int(FONT.getlength(label))
    w = ((22 + tw + 8) + 7) // 8 * 8
    w = max(w, 48)
    im = np.full((H, w), CLEAR, np.uint8)
    im[1:H - 1, 1:w - 1] = PANEL
    im[0, 2:w - 2] = EDGE; im[H - 1, 2:w - 2] = EDGE
    im[2:H - 2, 0] = EDGE; im[2:H - 2, w - 1] = EDGE
    for (y, x) in ((1, 1), (1, w - 2), (H - 2, 1), (H - 2, w - 2)):
        im[y, x] = EDGE
    # the button: a disc with its letter
    disc = Image.new("L", (13, 13), 0)
    ImageDraw.Draw(disc).ellipse((0, 0, 12, 12), fill=255)
    d = np.asarray(disc) > 128
    ring = d & ~(np.asarray(disc.filter(ImageFilter.MinFilter(3))) > 128)
    by, bx = 2, 5
    im[by:by + 13, bx:bx + 13][d] = BTN
    im[by:by + 13, bx:bx + 13][ring] = BTN_EDGE
    lt = Image.new("L", (13, 13), 0)
    lw = LETTER.getlength(button)
    ImageDraw.Draw(lt).text(((13 - lw) / 2, 0.5), button, font=LETTER, fill=255)
    im[by:by + 13, bx:bx + 13][np.asarray(lt) > 110] = BTN_LETTER
    # the label, its anti-aliased coverage in four shades
    tx = Image.new("L", (w, 16), 0)
    ImageDraw.Draw(tx).text((22, 1), label, font=FONT, fill=255)
    cov = np.asarray(tx).astype(int)
    for lvl, idx in zip((40, 100, 160, 220), TEXT):
        im[:16][cov >= lvl] = idx
    # the bar's track over the interior cells (the end cells keep the rounded corners)
    im[BAR_Y:BAR_Y + 2, 8:w - 8] = TRACK
    return im


def cells(im):
    h, w = im.shape
    return [[im[r * 8:r * 8 + 8, c * 8:c * 8 + 8] for c in range(w // 8)] for r in range(h // 8)]


def main():
    labels = []
    for ia in IA:
        for key in ("label", "alt"):
            if ia.get(key):
                labels.append((ia["button"], ia[key]))
    labels = sorted(set(labels), key=labels.index)
    tiles, tile_of = [np.zeros((8, 8), np.uint8)], {}
    tile_of[tiles[0].tobytes()] = 0

    def tile(t):
        k = t.tobytes()
        if k not in tile_of:
            tile_of[k] = len(tiles)
            tiles.append(t.copy())
        return tile_of[k]
    maps, widths, images = [], [], []
    for (b, lab) in labels:
        im = panel(b, lab)
        images.append(im)
        cs = cells(im)
        maps.append([[tile(c) for c in row] for row in cs])
        widths.append(im.shape[1] // 8)
    # the bar's interior cell, 0..8 pixels filled from the left (the same for every panel)
    base = cells(images[0])[2][1]
    bar = []
    for k in range(9):
        t = base.copy()
        t[BAR_Y - 16:BAR_Y - 14, :k] = FILL
        t[BAR_Y - 16, :k] = FILL_HI
        bar.append(tile(t))
    # 4-bit cells: two pixels a byte, the left one in the high nibble
    data = []
    for t in tiles:
        for row in t:
            data += [(int(row[i]) << 4) | int(row[i + 1]) for i in range(0, 8, 2)]
    cram = []
    for i in range(16):
        (r, g, b), blend = PAL.get(i, ((0, 0, 0), False))
        cram.append((0x8000 if blend else 0) | (b << 10) | (g << 5) | r)
    lab_index = {lab: i for i, (_b, lab) in enumerate(labels)}
    btn_bit = {"A": "PERIPHERAL_DIGITAL_A", "B": "PERIPHERAL_DIGITAL_B", "C": "PERIPHERAL_DIGITAL_C",
               "X": "PERIPHERAL_DIGITAL_X", "Y": "PERIPHERAL_DIGITAL_Y", "Z": "PERIPHERAL_DIGITAL_Z"}
    L = ["/* generated by tools/level/prompts.py: interactions and their prompt panels (VDP2 NBG2) */",
         "#ifndef PROMPTS_H", "#define PROMPTS_H",
         f"#define PR_NTILES {len(tiles)}", f"#define PR_NPANELS {len(labels)}", f"#define PR_NIA {len(IA)}",
         "#define PR_ROWS 3"]
    L.append("static const uint16_t pr_cram[16] = { " + ", ".join(f"0x{c:04X}" for c in cram) + " };")
    L.append("static const uint8_t pr_tiles[] = {")
    L.append(",\n".join("    " + ", ".join(str(v) for v in data[i:i + 16]) for i in range(0, len(data), 16)))
    L.append("};")
    L.append("static const uint8_t pr_width[PR_NPANELS] = { " + ", ".join(map(str, widths)) + " };")
    L.append("static const uint16_t pr_map[PR_NPANELS][PR_ROWS][32] = {")
    for m in maps:
        L.append("    { " + ", ".join("{ " + ", ".join(map(str, row)) + " }" for row in m) + " },")
    L.append("};")
    L.append("static const uint16_t pr_bar[9] = { " + ", ".join(map(str, bar)) + " };")
    # interactions: position (map metres -> game Q10: x, z up -> y, -y -> z), reach, the label
    # panels, the button, and an optional seat (eye position and the point it faces)
    L.append("typedef struct { int16_t x, y, z; uint16_t reach; uint8_t panel, alt; uint16_t button;"
             " int16_t sx, sy, sz, fx, fz, lx, lz, rx, rz; uint8_t when, look, rooms; } pr_ia_t;"
             "   /* when: 0 standing, 1 seated, 2 both; look: Scrooge's line (gen/sound.h snd_look), or 255;"
             " rooms: the rooms it shows from (bit n: level_wp_room n) */")
    L.append("static const pr_ia_t pr_ia[PR_NIA] = {")
    for ia in IA:
        x, y, z = ia["at"]
        seat = ia.get("seat")
        face = ia.get("face", ia["at"])
        sx, sy, sz = (seat if seat else (0, 0, 0))
        lx, ly = ia.get("stand_left", (0, 0))
        rx, ry = ia.get("stand_right", (0, 0))
        when = {"standing": 0, "seated": 1, "both": 2}[ia.get("when", "standing")]
        L.append("    { %d, %d, %d, %d, %d, %d, %s, %d, %d, %d, %d, %d, %d, %d, %d, %d, %d, %d, %d },  /* %s */" % (
            round(x * 1024), round(z * 1024), round(-y * 1024), round(ia["reach"] * 1024),
            lab_index[ia["label"]], lab_index[ia["alt"]] if ia.get("alt") else 255, btn_bit[ia["button"]],
            round(sx * 1024), round(sz * 1024), round(-sy * 1024), round(face[0] * 1024), round(-face[1] * 1024),
            round(lx * 1024), round(-ly * 1024), round(rx * 1024), round(-ry * 1024), when, ia.get("look", 255), ia.get("rooms", 255), ia["id"]))
    L.append("};")
    L.append("enum { " + ", ".join(f"PR_IA_{ia['id'].upper()} = {i}" for i, ia in enumerate(IA)) + " };")
    L.append("#endif")
    out = os.path.join(ROOT, "saturn", "level", "gen", "prompts.h")
    open(out, "w", newline="\n").write("\n".join(L) + "\n")
    print(f"prompts: {len(labels)} panels, {len(tiles)} cells, {len(IA)} interactions -> {out}")
    if len(sys.argv) > 1:
        # preview over a mid-grey "scene", blended as the game would (panel ~70% over the scene)
        rows = []
        for im in images:
            rgb = np.zeros(im.shape + (3,))
            for i in range(16):
                (r, g, b), blend = PAL.get(i, ((0, 0, 0), False))
                rgb[im == i] = (r * 8, g * 8, b * 8)
            scene = np.full(im.shape + (3,), (90, 70, 50), float)
            a = np.zeros(im.shape)
            for i in range(16):
                a[im == i] = 0 if i == CLEAR else (0.7 if PAL.get(i, (0, False))[1] else 1.0)
            out_ = scene * (1 - a[..., None]) + rgb * a[..., None]
            rows.append(Image.fromarray(out_.astype(np.uint8)).resize((im.shape[1] * 4, im.shape[0] * 4), Image.NEAREST))
        Wd = max(r.width for r in rows)
        S = Image.new("RGB", (Wd + 16, sum(r.height + 8 for r in rows) + 8), (90, 70, 50))
        y = 8
        for r in rows:
            S.paste(r, (8, y)); y += r.height + 8
        S.save(sys.argv[1])


if __name__ == "__main__":
    main()
