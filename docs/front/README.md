# The front end: loading screen and title

Built by `python tools/front/build_front.py [preview_dir]` into `saturn/level/cd/FRONT.DAT` and `gen/front_data.h`; shown by `saturn/level/front.c`.

## The flow

1. **Loading screen:** the logo, while the level loads behind it (fades in and out).
2. **Title:** the front door at night and its knocker, with Scrooge's face reflected in the knocker's black glass boss and PRESS START pulsing. We're looking through his eyes: his head sways and leans a little all the time, the door moves with it, and the reflection slides and warps over the curved brass.
3. **START:** Marley's face takes the reflection's place in a few flickers (Scrooge, Marley, Scrooge...), with its own dismal green light ("like a bad lobster in a dark cellar"), and holds; then everything fades to black, Marley's glow last.
4. **The door** opens and slams in the dark (BBC library), and the game fades up on the hall: "Pooh, pooh!"

## Screen mode

VDP2's highest resolution: **704 x 448, interlaced** (two fields of 224 lines), 256 colours per layer. The Saturn's pixels in this mode are narrower than tall (about 0.85:1), so a 4:3 picture squeezed to 704 x 448 fills a TV correctly. The build does the squeeze.

The 704-wide modes run the Saturn on its faster clock, and the SMPC's clock change resets everything but the main CPU, the sound chip included. So the title is silent and the sound is set up after it (`main.c`), in the black before the door.

## Art to supply (in `docs/front/`)

All PNG, **4:3, square pixels, at least 1408 x 1056** (twice the screen; bigger is fine). Keep anything that matters inside the middle 90% (TVs crop the edges). Avoid one-pixel-thin horizontal lines and sharp horizontal edges in fine detail: interlace makes them flicker (the build softens vertically a little). Up to 256 colours survive (the build quantises with dithering), so gradients are fine.

- **`logo.png`**: the loading screen, on black.
- **`door.png`**: the title's door and knocker, the full frame. PRESS START is drawn over it at 86% of the way down, so leave that strip quiet (a dark part of the door is best).
- **`mirror.png`**: the same size as `door.png`: white where the knocker is glossy enough to show his face, black elsewhere, grey at the edges to fade it out. This area can be any shape. A boss, a dome or the curve of a lion's face all work; a convex one works best, because it's a convex mirror's warp that sells it.
- **`mirror_height.png`** (optional): the same size: the polished part's shape as a height map, white nearest you. Without it the mirror is taken as a dome over its white area. With it, the reflection follows the real shape (a lion's brow, nose and cheeks would each bend it differently).

**The gloss:** whatever `door.png` shows inside the mirror (the sky's glint across the top of the black glass, say) is *added* over the faces, in 7 levels and in its own hue, so draw the glossy part as it would look reflecting nothing but the sky: black where nothing shines. Below a faint floor (`GLOSS_FLOOR`) it counts as black. It costs nothing at run time: the levels are the reflection palette's 7 ramps.

Now in use: the logo and door from Gemini (Dec 2026), the mirror cut from the door's black boss (a circle, centre 1166.5, 878, radius 202 in the 2336 x 1752 original).

Limits: the mirror's bounding box must fit 64 KiB of cells (about 250 x 250 screen pixels: a third of the screen's width), and the door must come to under 5,120 unique 8 x 8 cells (it's 4,928 for a full screen of detail, so any picture fits). The logo and the title are each read into the same 600 KiB of low work RAM in turn, so each must fit there on its own.

Without these files the build draws placeholders (`docs/front/placeholder`).

## Faces

- **Scrooge:** `docs/front/source/scrooge_face_fal.png` (fal, nano-banana-2: a placeholder; a real face, or one painted in the game's style, would go in the same place). The build crops his face, flips it (it's a reflection) and fades its edges to black.
- **Marley:** the ghost's head from `docs/map/textures/source/ghost_float_fal.png`.

## Testing

`wsl -d Ubuntu-24.04 -- bash saturn/frontshots.sh TAG COUNT INTERVAL FIRST_DELAY -DTEST_FRONT=240` builds with START pressed by itself 240 vblanks into the title and grabs screenshots (640 x 448). Test builds (`bench.sh`, `sndrec.sh`) skip the front end unless given `-DTEST_FRONT`; `-DNO_FRONT` skips it in any build.
