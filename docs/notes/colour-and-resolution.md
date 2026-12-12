# Colour and texture resolution

A reference for deciding colours and texture resolution (2026-12-12). The book is
`docs/research/scrooges-house.md`, the materials are in `tools/map/build_map.py` (`M`) and
`tools/map/make_textures.py`, and the numbers come from `MATREPORT=1 python tools/level/build_level.py`
(written to `build/level/matreport.json`).

## What the book tells us

Dickens gives light and darkness, not paint colours. Everything he says about colour indoors:

- **Darkness is the scene's colour.** *"Darkness is cheap, and Scrooge liked it."* *"Half-a-dozen gas-lamps out of the street wouldn't have lighted the entry too well, so you may suppose that it was pretty dark with Scrooge's dip."* The rooms are *"a gloomy suite"*.
- **The light is a tallow dip** (cheap, smoky, warm and dim) **and a very low coal fire**: *"a very low fire indeed... such a handful of fuel"*. Its flame *"leaped up"* when Marley comes in. Outside, other people's candles are *"ruddy smears upon the palpable brown air"*.
- **Outside is brown fog and black.** *"The fog and frost so hung about the black old gateway"*; the yard is too dark to see.
- **The knocker's face has its own sickly light**: *"a dismal light about it, like a bad lobster in a dark cellar"*, and its colour is *"livid"* (a bruised, bluish grey).
- **The fireplace tiles** are *"quaint Dutch tiles, designed to illustrate the Scriptures"*. The period says Delft blue (or manganese purple) on white.
- Things named without a colour: the sofa, the table, the bed's curtains, the dressing-gown *"in a suspicious attitude"*, the fire-guard, the poker, the gruel.

So nothing in the text fixes a wall, floor or fabric colour. The book's palette is: **black, brown, warm candle-and-ember orange, a livid ghost light, and Delft blue**. Keeping the house dark and letting the warm light carry the colour is the truest thing we can do. Wall colours are ours to choose, within what a 1720s house let as offices in 1843 would plausibly have.

## Where each colour comes from

TEXT: the book says so. PERIOD: plausible for the house and date (`scrooges-house.md` §3). OURS: chosen for the game.

| Surface | Colour now | Basis |
|---|---|---|
| Candle | warm orange (`CANDLE_RGB` 256,140,55) | TEXT: a tallow dip; "ruddy" candles |
| Fire, embers | orange-red, low | TEXT: "a very low fire" |
| Night through windows, the ambient | blue-black (`_ambient`) | TEXT: dark, fog; the faint blue is OURS (it lets shapes read) |
| Delft tiles | blue and white | TEXT (Dutch tiles, Scripture) + PERIOD (Delft blue) |
| Portland stone surround | pale stone | PERIOD (an early-18th-century stone surround) |
| Panelling and joinery | drab (dull brown-grey paint) | PERIOD: panelled rooms; drab was the common joinery colour |
| Doors | dark brown paint | PERIOD (brown paint or graining) |
| Floors | deal boards upstairs, stone flags in the hall | PERIOD |
| Hall and stair paper | ochre stripe | OURS (period-plausible). Gives the **yellow** bounce |
| Sitting-room and lobby paper | green damask | OURS (period-plausible). Gives the **green** bounce |
| Bedroom paper | verditer blue sprig (since 2026-12-12; was blue-grey) | OURS: verditer blue was a favourite 18th-century paper. Gives the **blue** bounce |
| Lumber-room walls | red-ochre limewash leaning to purple (since 2026-12-12; was white) | OURS: the cheap red distemper of lesser rooms; Marley's old chamber, let go. Gives the **red** bounce |
| Bed hangings | dark blue wool (since 2026-12-12; was green) | OURS (period: wool moreen bed hangings), darker than the bedroom paper |
| Chairs | oxblood | OURS |
| Sofa | charcoal wool | OURS |
| Dressing-gown | red | OURS |

Each room has one clear colour so the candle's bounce reads on the arm: yellow in the hall and on the stairs, green in the sitting-room and lobby, blue in the bedroom, red in the lumber-room. The tints are in `make_textures.py` (`TINT`), so they're easy to change.

## Now (2026-12-12, second pass)

- **Every material is 16 colours with its own palette** (4-bit texels, `palette_colours` in `level.json`). The palette only picks each texel's colour; the gouraud light is still added per pixel on top, in the Saturn's 15-bit colour, exactly as before. Sprites (the dressing-gown) stay 15-bit for their clear texels.
- **The walls are finer:** the three wallpapers at 96 texels per metre (4 times), the panelling and joinery at 48 (twice), everything else at 24 (`density_by_material`).
- VDP1 VRAM: 424 KiB of textures with column copies, of ~460 KiB. **Faster than before**: over the route 1,105 of 1,111 frames at 30 fps (1,062 at 15-bit), none slower than 20; the VDP1 reads a quarter of the data per texel.
- What's left (~35 KiB) would take, say, the doors or floors to 48. Dropping the column copies for the papers (the near-quad splitting would then cut only rows on them) would free about another 80 KiB.

## Third pass (2026-12-12)

- Papers at 80 texels per metre (96 needed more memory than the column copies left room for), panelling 48, doors 48 (60 with their extra), Delft tiles 72, the chairs' oxblood 48, the gown 64 and Marley's portrait 80; the rest 24.
- **Column copies stay.** Without them near walls can only be split into rows: over the route 1,015 frames at 30 fps and 33 under 20, against 1,105 and none with them.
- The hall paper's repeat is doubled (0.8 m): the same design, broader stripes and vine (its fine stripes shimmered).
- VDP1 VRAM: **405 KiB of textures with copies, of ~460 KiB: ~55 KiB free** for Marley and the flames. Room to make more: sprites at 4-bit (index 0 clear) would be 4 times smaller; the floors could lose their copies; the hall paper back to 0.4 m repeat saves ~25 KiB.

## Doors and shadows

Open doors do block the candle (they're shadow casters like the furniture), and they block bounce. But the candle's shadows only exist at vertices, on the 0.8 m wall grid, and an open door's shadow is a narrow wedge mostly behind the door from where you stand, so it rarely darkens a vertex you can see. The sofa's shadow shows because it's big and low against the floor and wall. Sharper door shadows would need more vertices on the walls round the doorways.

## Texture resolution: what it cost at first (15-bit, all 24 texels per metre)

The textures live in VDP1 VRAM: 512 KiB, shared with the drawing commands (~29 KiB), the gouraud tables (16 KiB) and the colour tables (8 KiB). That leaves **~460 KiB for textures; they use ~283 KiB now** (~189 KiB of texels plus 8-texel column copies of the mid-width strips, which let near quads be split cleanly). Today's resolution is 24 texels per metre (`density` in `tools/level/level.json`), 15-bit colour.

Doubling resolution means 4 times the texels. What each material costs now (texels only, before the column copies), most expensive first:

| Material | Texture memory | Area drawn | Quads | Doubled would add |
|---|---|---|---|---|
| Door paint | 36 KiB | 26 m² | 23 | ~108 KiB |
| Bed curtains (green wool) | 30 KiB | 31 m² | 117 | ~90 KiB |
| Panelling / joinery | 29 KiB | 85 m² | 502 | ~87 KiB |
| Mahogany (handrails, posts, furniture) | 17 KiB | 14 m² | 300 | ~51 KiB |
| Lumber-room limewash | 17 KiB | 27 m² | 75 | ~51 KiB |
| Sitting-room paper | 8 KiB | 55 m² | 147 | ~24 KiB |
| Floorboards | 7 KiB | 67 m² | 151 | ~21 KiB |
| Hall and stair paper | 7 KiB | 183 m² | 379 | ~21 KiB |
| Portland stone | 6 KiB | 5 m² | 34 | ~18 KiB |
| Bedroom paper | 5 KiB | 54 m² | 103 | ~15 KiB |
| Sofa (charcoal) | 5 KiB | 5 m² | 35 | ~15 KiB |
| Stone flags | 4 KiB | 33 m² | 69 | ~12 KiB |
| Chairs (oxblood) | 3 KiB | 4 m² | 32 | ~9 KiB |
| Stair treads (oak) | 3 KiB | 13 m² | 71 | ~9 KiB |
| Dressing-gown | 3 KiB | 1 m² | 2 | ~9 KiB |
| Delft tiles | 1 KiB | 2 m² | 8 | ~3 KiB |
| Ceiling, glass, iron, coal and other small props | flat colour, no texture | | | 0 |

**The big surfaces are the cheapest to sharpen.** Wallpapers and floors repeat, so every wall in a paper shares the same strips of texture, whatever its area. Doubling the three papers, the floorboards and the flags would add roughly 95 KiB (more with column copies, ~140 KiB), which would fit at 15-bit colour without changing the format. That's most of what you see on screen.

**The expensive ones are faces with textures of their own:** doors (each leaf's panels are painted in), the pleated bed curtains (every pleat is turned a different way), the panelling and furniture faces, and the lumber-room walls (its breast and odd pieces don't share well). Doubling those needs the 16-colour format (below), or staying as they are.

Resolution doesn't cost CPU time. It does cost a little VDP1 drawing time on small, far-off quads (the VDP1 draws a textured quad as one line per texture row), and that's already well within budget at 30 fps.

### Options

1. **Double the big repeating surfaces only** (papers, floors, flags), 15-bit colour. Fits as things stand, roughly. A per-material density in `level.json`.
2. **16 colours per material (4-bit, each material its own palette)**: 4 times smaller, so the whole house at double resolution fits in about today's memory, and the VDP1 reads less while drawing. Each material keeps 16 colours of its own; in the samples that's hard to tell from full colour at the same resolution. About half a day's work in `build_level.py` and the renderer.
3. Both: 16 colours everywhere, then spend what's left on extra resolution where it shows.

## The samples

`python tools/level/texture_samples.py` writes `build/texture_samples/`:

- `wall_1m.png`: a wall 1 m away, `wall_2m5.png`: 2.5 m away, `closeup_0m6.png`: nose to the wall (zoomed 4x).
- Rows: the materials. Columns: 24 texels/m at 15-bit colour (the game today), 30 (the most that fits at 15-bit everywhere), 48 at 15-bit (double: won't fit everywhere), 48 with 16 colours per material (double: fits).

Each panel is a 320 x 224 Saturn frame of a wall face-on, lit the way the game lights it: the candle held low and to the right, light at each vertex of the 0.8 m grid through the exposure curve, candle colour and night ambient, then the VDP1's additive gouraud on 5-bit texels. No bounce, no shadows. Brightness is calibrated by eye to the emulator. It's a sketch of the look, not the game.
