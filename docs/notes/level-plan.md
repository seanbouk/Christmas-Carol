# Plan: from one room to the whole route

This follows the walk-mesh / cells prototype (`docs/experiments/walkmesh`). The steps are in order; each one ends with something running on the Saturn.

## 1. Raise the candle with C (in the current room): done 2026-12-08
- **Heights:** the flame is held lower by default, at **1.35 m** (now 1.50 m). **Hold C** to raise it (decided 2026-12-08) to **1.65 m**, just above the eye, a little further forward (0.42 → 0.50 m) and out to the right (0.17 → 0.24 m). It eases up and down over ~0.25 s (smoothstep).
- **Arm:** the forearm pivots at the elbow, and the hand, candle and flame lerp between two poses. Arm faces are culled each frame rather than once at init (16 faces, so it's cheap).
- **Light:** the candle position follows the raise. The visibility grid gets two layers (low, raised), blended by the raise amount, so shadows move as you lift it. A raised candle throws light up the walls and casts longer shadows from furniture across the floor.
- **Grid spacing A/B (0.5 m vs 0.25 m):** no visible difference in the room (only ~5% of vertices change by more than a quarter, all at soft shadow edges), so **0.5 m it is** (decided 2026-12-08). The room's grid drops from 176 KiB to 48 KiB, and the whole route fits at ~185 KiB.

## 2. Performance pass (before the level grows): first pass done 2026-12-08
- **Result:** the room went from 28 to 12.5 ms per frame; a 0.4 m stress room (~280 quads, worst 347) runs in 22.5 ms (worst 27.3). Details and measuring in `todo.md`.
- **Target:** ~450 quads in a 33 ms frame. The worst views in the route are 300–435 quads; today 350 takes ~33 ms.
- SCU DSP for the vertex transform, cheaper per-vertex lighting, a tighter quad loop (already in `todo.md`).
- **Portal-rectangle culling:** a quad in another cell is drawn only if it falls inside the doorway's screen rectangle.

## 3. Level pipeline (Blender map → game level)
The prototype's export becomes the real one.
- **First pass running (2026-12-08):** `sh tools/level/run_level.sh` builds `saturn/level` (`build/saturn/level.bat`): the whole route from the reference map, playing the scripted walk (D-pad to walk yourself, kept on the walk mesh; START goes back to the route).
  - 1,072 faces as grids, 2,598 quads, 6,702 vertices (uniform 0.8 m quads, no hidden-face cut yet).
  - **Textures** come from the map's own tileable images (`docs/map/textures`), cut into shared strips: 231 strips + 210 one-off textures (sloped faces) = **156 KiB at 24 texels/m**. Each material's repeat is nudged to divide the 0.8 m grid, so full quads line up. Settings in `tools/level/level.json` (density, untextured materials).
  - **PVS** per walk polygon (faces, plus the neighbours' sets); **candle shadows** per walk level on the 0.5 m grid, two heights, 1 bit per vertex stored in 32-vertex chunks: 135 KiB. All level data ~450 KiB.
  - Candle + ambient only (no bounce until step 5); the arm is held still in view so it never swings into the camera on the stairs.
  - Mostly 27-30 fps along the route; one view near the heavy door dips to ~19 (VDP1-bound).
- **First play-through fixes (2026-12-08):**
  - House 0.6 m deeper (a ~1.5 m first-floor landing); every door you can walk through stands open, Scrooge's included (no door links). Open door leaves block the walk mesh.
  - Doors: one quad per side with a six-panel texture; architraves drawn; very dark materials (door paint, mahogany) lifted to a minimum brightness (`min_mean` in level.json) so 5-bit texels keep detail. Fixed inside-out door boxes (they were culled and missing from the PVS: the black doorways).
  - Trim (skirting, rails, cornices, window frames, sills, shutters, architraves) sits 1 cm proud and sorts 0.3 m nearer: no z-fighting with the wall behind.
  - Sloped parts (handrails, strings, soffits) exported as exact parallelograms (they were bounding rectangles, so ends didn't meet the newels).
  - PVS from a 0.25 m grid of eye samples plus every walk polygon's centre.
  - **Near walls were VDP1-bound (9 fps):** quads close to the camera project far off screen and the VDP1 pays for every pixel. Quads over 300 px, or across the near plane, are now drawn as pieces (8-texel columns x bands of rows, using column copies of the strips built in VRAM at boot), off-screen pieces dropped; near-plane quads wholly out of view are rejected first. 24-30 fps along the route, 30 in the views that were worst.
- **Second play-through fixes (2026-12-08):** split quads no longer stretch one texture column across the door (the "zoom" at one distance); strafe as fast as walking; stair wall strings moved out of the wall (they z-fought it) and count as trim; newels taller with caps, handrails run into them; windows rebuilt (plastered reveals, sill inside the hole, a lip in front, a four-piece frame); back office door removed; lumber-room breast drawn as its limewash cladding only (the masonry boxes z-fought it); the side chair moved against the wall left of the chimney breast, facing the room; the wing chair has a simple game version of rotated boxes (collection "Game versions", hidden in renders); thin trim (dado rails, cornices) kept; slab edges painted.
  - Work RAM is nearly full (~590 KiB of level data in the program): next big data goes to low work RAM, loaded from the disc.
- **Third round (2026-12-08):** construction rules written down (`level-rules.md`): trim sorts with its wall, long faces cut at 1.6 m, open doors back against walls, slabs only where they show, plaster unbroken past slabs. Walk-mesh movement ported (slides along edges, crosses portals). The candle's four powers: C lift, B push, Z out, X wave. Textures and candle visibility moved to `cd/LEVEL.DAT` in low work RAM.
  - Still to do in this step: adaptive quads, hidden-face cutting, balustrade cut-outs, the production map.
- **Fourth round (2026-12-09), finishes made consistent:**
  - Walls run floor to ceiling behind the skirting, dado and cornice; panelling and paper meet behind the dado. The rooms are whole with the trim hidden (new viewer toggle).
  - The 2 cm trim gap is now built into the map (it was added by the exporter, which left empty space behind trim and pushed small pieces off the wrong wall). In concave corners, trim on walls along x stops a trim depth short of the walls along y. Skirting, dado and cornice stop at each opening's architrave.
  - Openings: linings run out to meet the floating architraves; doorways at floor level have thresholds; the hall arch has architraves; the front door's transom runs from the fanlight glass to the front of the frame, with its underside lined.
  - Stairs: wall strings are raised and float like other trim, and the treads stop at them. The soffit meets the bottom of both strings (there was a gap to see the steps through). Half-landings have a ceiling underneath. Newel tops and caps are drawn.
  - The viewer keeps the view in its address (copy the link to return to a spot) and takes toggles in the query (`?showtrim=0&bright=5`).
  - VDP1 VRAM: textures 419 KiB with column copies. The texture area now takes exactly that (dropping 60 KiB of padding made it fit again), leaving about 40 KiB free. More texture needs per-cell uploads or a lower density.
- **Fifth round (2026-12-09):**
  - Openings: linings and window reveals run out to the front of the architrave and are its inner side. The architrave is just its front and outer faces (no seam, fewer quads). Window sills are part of the reveal (whole without trim), with the lip as trim. Thresholds cover only the wall's thickness (they overlapped the room floors and z-fought).
  - Doors: a whole slab (edges drawn, 4-5 cm), with raised stiles, rails and muntins on both faces (flat colour, no texture memory) and the panels painted on the slab. The boards sort with their slab like trim.
  - Furniture legs, chair backs and fire-guard posts are kept (the thin-thing filter dropped them, leaving floating seats and table tops). The saucepan, dead ash and cold grate are left out of the game.
  - Props: the sofa moved 15 cm clear of the writing table; the fish-baskets moved out of the lumber-room door's swing and given a (procedural) wicker texture; the top hat removed (Scrooge's open door swung through it); the half-landing rail runs into its newels; the lumber-room breast is limewashed to the floor, with skirting, and a raised hearth.
  - Stair strings and door boards sort like trim but stay visible with the viewer's trim toggle off (they are structure).
  - Each trim face now sorts with the wall under its own middle (a frame's middle is over its hole).
- **Simplify** for the game: one quad per tread and per riser; architraves, door panels and mouldings baked into textures; props as simple hulls (the chairs, bed and curtains baked onto simple shapes, as discussed).
- **Adaptive quads:** 0.8 m where the candle can come within ~1.5 m, 1.6 m elsewhere, on one shared world grid (this also fixes the misaligned cut strips noted in `todo.md`). Hidden quads are cut using the visibility pass.
- **Outputs:** cells, walk mesh (with door links), a PVS bitset per walk polygon, and candle visibility per cell.
- **Textures, to fit VDP1 VRAM:**
  - Papers, boards, flags and panelling become shared tiling strips one quad wide. A quad can start its texture at any row of a strip, so lengths can vary freely.
  - Ceilings, glass and slab edges are untextured (gouraud only; you never look up).
  - Treads, risers and doors each share one texture.
  - Unique bakes only where they matter.
  - **Texture density is a build setting**, like the quad split in `split.json`: one default (**24 texels/m for now**, decided 2026-12-08) plus per-material and per-surface overrides (e.g. 32 for hero surfaces). Changing it is a rebuild, not a code change. Estimated at ~300–500 KiB for the whole route at 24. If it doesn't fit, upload each cell's set to VRAM by DMA when you cross a portal.
- **Production map:** you get involved here, with lower-contrast, dirtier textures.
- **Sixth round (2026-12-09):** viewer moves follow the camera (pitch too). Doors: boards 2.5-3 cm proud, textured fronts, dark flat edges. Stairs: no nosing (riser and tread meet), wall string in line with the skirting and nothing facing the wall, string tops drawn. Chimney breasts in `room_finish` (wall finish cut behind them, banded sides and front, trim wrapping round); lumber-room fire opening lined (cheeks, throat, back, hearth). Corner trim meets exactly. Finishes are one-face objects (the bell was a "finish" because its name had "floor" in it). Props keep every face; two culls (faces pressed against something; faces no standing eye sees) take out the hidden ones: 4273 -> 3580 quads, textures 392 -> 344 KiB in VDP1 VRAM. Side chair: rails between the posts, back raked. Top hat back on the first peg (coat gone); dressing-gown a sprite (transparent texels now on for textured quads).

## 4. Runtime: moving through the house
- Walk-mesh movement in fixed point:
  - point-in-convex-polygon tests;
  - crossing portal edges;
  - sliding along walls.
  This replaces the box obstacles.
- **Stairs feel like a ramp** (decided 2026-12-08): smoothed eye height, no step bob. The view tilts smoothly with the stairs (tunable, can be turned off).
- **The heavy door:** press A facing it → fade out → bolt sound → fade in on the other side.
- **The stair above Scrooge's floor** (decided 2026-12-08): walkable part way, then blocked. You stop on the 5th tread of the next flight (a build setting) and look up into a stretch of stair you can't light well with the candle: the half-landing is ~2 m from the flame, the top landing ~3–4 m.
- **Start:** just inside the front door, as the title screen (the VDP2 door) clears.
- Cells are drawn far to near through the portal graph, then bucket-sorted within each cell.

- **Portal culling: done 2026-12-09.** Rooms (the stair hall split by floor) and the openings between them (doorways, the arch, the stair well through each slab) are in `walkmesh.py` (`ROOMS`, `PORTALS`). Each frame the game follows the openings it can see from your room; a face outside your room is drawn only inside the screen rectangle of a room reached (four planes through the eye, the same test as the frustum). Faces in an opening belong to both rooms.
- **Whole-route survey (2026-12-09, `saturn/survey.sh`):** plays the scripted route once, every frame, and reports the frame-rate split, mean times and the worst spots. Route of 1,119 frames, master CPU only (the slave is idle until the bounce returns):

  | | 30 fps frames | 20 fps | slower | mean quads | mean CPU | worst |
  |---|---|---|---|---|---|---|
  | before portals | 556 | 455 | 98 | 282 | 35.0 ms | 677 quads, 68 ms |
  | with portals | 577 | 475 | 67 | 251 | 32.4 ms | ~480 quads, ~55 ms |

  The house is small and open: from the landing or the lobby you see through two or three doorways, so portals cut ~11% on average and the worst spots by about a third. Exact occlusion (ray casts, offline) would give a mean of ~199 quads and a worst of ~420, so there's little left to win by culling. The cost is ~0.1 ms per drawn quad on the master (transform ~45%, quads ~55%); the VDP1 isn't the limit (~1 ms wait).

- **Both CPUs draw (2026-12-10).** Each face belongs to one CPU (`level_face_cpu`, from `build_level.py`: a trim face goes with the wall it sorts against, so neither CPU reads the other's vertices; groups handed out in spatial order to whichever has fewer quads). Each frame the master sets up the frustum, portals and gouraud half, notifies the slave (libyaul's polling entry: one job per notify), and both transform, cull, light and write commands for their own faces into their own half of the command slots and their own depth buckets. The slave purges its cache first; the master reads what the slave wrote (bucket heads, links, gouraud tables) uncached when it chains the list far to near.

  | | 30 fps frames | 20 fps | slower | mean CPU | CPU over 30 ms | worst |
  |---|---|---|---|---|---|---|
  | master only | 577 | 475 | 67 | 32.4 ms | 629 | ~55 ms |
  | both CPUs | 965 | 129 | 25 | 21.8 ms | 56 | ~39 ms |

  The slave is now busy for most of each frame, so the bounce (step 5) can't have it to itself: it needs a cheaper scheme (precomputed bounce, or the slave's spare time). Still in reserve: hand-written SH-2 for the transform and quad loops (est. 1.3-1.5x).

## 5. Lighting at the scale of the house
- **Bounce on a coarser grid than the visuals:** 1.6 m patches and 3.2 m clusters per cell. Visual vertices already map to lighting nodes, so this keeps link memory and sweep time near today's room.
- **The slave sweeps only the active cells:** where you are, plus the cell holding the dominant light. Other cells keep their last values and fade towards ambient.
- **Candle direct light:** per vertex, as now, using that cell's visibility table (0.5 m, two heights, blended).
- **The fire** then **the ghost**: same machinery, each in its own cell.

- **Bounce in the slave's spare time: first version 2026-12-10.** `blender_level.py bounce` (after `levelvis`) puts 1.6 m patches on the big faces you can see (557 patches, 276 clusters of 3.2 m), bakes each patch's links to the clusters it gathers from (256 cosine-weighted rays, blocked by every game face, 32 links at most, ~19 on average), and gives every game vertex the patches it reads (the ones it touches on a patched face, else the nearest two in view facing the same way). In the game the slave, after drawing its share, runs `src/lighting` in small steps until the next frame's job: the candle's direct light into the patches (4 samples each, shadowed like their nearest vertex), the clusters, then the gather. Both CPUs add the average of a vertex's patches when they light it.
  - Over the route: ~17 sweeps/s (12-21 by view; the room demo had ~33 with the whole slave). Frame rate: 918 of 1,119 frames at 30 fps (965 without bounce), mean master 23.9 ms (21.8): the per-vertex bounce reads and the slave's memory traffic.
  - Physically the bounce is faint here (one candle, dark paint, light averaged over 1.6 m patches: mostly under the night ambient), so `BOUNCE_GAIN` lifts it 8x for now (a build setting; 16x reads like a lit room).
  - The arm gets the bounce too: an ambient cube (6 world directions) gathered from patches within 6 m in the rooms you can see, 1/8 of them per frame on the master, in a rolling sum (each frame replaces its slice) that the arm eases towards by 1/4 a frame (`PROBE_SLICES`, `PROBE_EASE`). It first swapped in a whole sum every 8 frames, which read as steps. A whole gather every frame costs ~10 ms: 546 of 1,119 route frames at 30 fps against 890.
  - Look chosen from a comparison sheet (2026-12-10), all five steps together: bounce colours 1.8x more saturated and 1.3x lighter (`bounce_saturation`, `bounce_lift`), texture contrast 0.7 (`texture_contrast`, all in `tools/level/level.json`), candle brighter and more orange (`CANDLE_I8` 560, `CANDLE_RGB` 256,140,55) and a brighter exposure (`EXPOSURE_KNEE` 2600) in `saturn/level/main.c`. Still 30 fps in the sitting room with ~16 sweeps/s.
  - Next: the fire as a second light (the same patches), active-room sweeps if the rate needs it, then the dial (the slave's share of the faces) if bounce needs more time.
- **Geometry back to basics (2026-12-12):** no trim (skirting, dado rails, cornices, architraves, stair wall strings, window board lips); doors a single painted face; fire surrounds flush with their breasts and hearths set into the floor; the wingback, sofa, bed and closet each one merged hull; the stair hall's roof slab and the half-landing boxes no longer drawn behind their finishes; wall rows from each floor. 3,663 quads to 2,297. Over the route: 1,062 of 1,111 frames at 30 fps (890 of 1,119 before), 15 slower than 20 fps, mean master 17.4 ms (25.5), none over 30 ms; bounce 26 sweeps/s (17).
- **16-colour textures and finer walls (2026-12-12):** every material 4-bit with a 16-colour palette of its own (the gouraud added per pixel as before), the papers at 96 texels/m, panelling 48, the rest 24; 424 KiB of VDP1 VRAM. Route: 1,105 of 1,111 frames at 30 fps, none under 20, mean master 17.6 ms. See `colour-and-resolution.md`.
- **Flames and the fire (2026-12-12):** an animated flame sprite (`tools/level/flames.py`: 8 frames, 16x32, 4-bit colour bank through VDP2 CRAM, sprite register 1, so full brightness) for the candle (drawn last, as before), the grate (five tongues once the fire is lit) and the candle's reflection in each window pane (mirrored across the glass, drawn where the eye's line to the mirrored flame crosses the pane, dim, sized by the mirrored distance). The grate's tongues and the reflections are depth-sorted: linked into the depth buckets with the level's quads (`_fx`, FX_MAX slots after the slave's). The fire is a second light, flickering (embers until X: Light): baked per vertex (`level_vert_fire`: cos / d^2 at intensity 256, out through the opening or in the firebox, within 5.5 m) and scaled at run time, and added to the sitting-room's bounce patches. Route: 1,076 frames at 30 fps, none under 20 (1,082 without the fire). Prompts: the interaction nearest the middle of the view wins; reach 2.6 m (chair), 3.6 m (fire).
- **Fixes (2026-12-12):** the fire lights on B (and B pushes the candle forward, towards it); the candle's flame trails (a damped spring leans its tip against the flame's motion seen in view, stretching with speed); window reflections out to 16 m of mirrored distance and never smaller than a 4-pixel glint (they popped in at 6 m); the chamberstick is pewter (the add-only gouraud can't put green or blue into a yellow base, so the brass never showed the room's colours); the HUD shows the pad's bits and the hold (Mednafen here: A numpad 1, B 2, C 3, X 4, Y 5, Z 6).
- **Candle and fire told apart (2026-12-12):** the candle a dimmer, warmer white (`CANDLE_I8` 480, `CANDLE_RGB` 256,196,128), the fire stronger and orange (620 lit, 110 as embers). The fire's tongues bigger and each its own size, speed and phase, with the coals' glow at their foot (a soft blob, the flame sprite's ninth frame; dim as embers too). The candle flame's trail a quarter as strong; its reflections lean the other way. The pan's top takes none of the flame's direct light (11 cm under it, any share swamped the bounce): it shows the room's colour like the candle.
- **Marley's ghost (2026-12-12):** A: Observe on the portrait, from the chair, calls him (once). He comes in at the heavy door, glides (0.6 m/s, a slight bob) across the lobby, through the sitting-room door (the fire leaps up: intensity and flames for a second or so) and sits in the chair across the fire. Two fal sprites after Leech (standing, seated: pigtail, the kerchief round his jaw, the chain of cash-boxes, keys, padlocks and purses), 4-bit in a livid blue (`tools/level/flames.py`), on a quad facing you, depth-sorted with the scene (so furniture and the arm pass in front) and drawn meshed (the VDP1's dither, its phase flipped each frame: a soft half at 30 fps; VDP1 half-transparency would be halved with the scene by the VDP2 to a dim quarter). He casts a pulsing blue light: per vertex (per face distance and the falloff, unshadowed, within 3.5 m) and into the bounce. Snuff is Z, relight B. Test builds: `-DTEST_GHOST_T=<vblanks>`, `-DTEST_FIRE_LIT`, `-DTEST_CANDLE_OUT`.
- **The fire, the grate, the candle (2026-12-12):** the grate's boxes are gone from the game (hobs, bars, coals, embers: `GAME_SKIP`); instead an iron grate front and a heap of coal (fal, keyed off green, `tools/level/flames.py`) on world quads in the opening, depth-sorted with the flames between them. Both are drawn through VDP2 CRAM, so their colours change at run time: cold iron and black coal until it's lit, then blended towards their lit colours (the coal ~60%, its crevices brightest; the iron a warm sheen) with the fire's flicker. No fire light at all until it's lit. The candle's flame has its own frames and colours (blue at the foot, pale yellow, a little orange at the tip); its reflections lean the same way as it. Seated, with the fire lit, looking at it: B Snuff / Light (the candle out: no light, no flame, no reflections; relit from the fire). Route: 1,084 frames at 30 fps, none under 20.
- **Seated (2026-12-12):** turning limited to 75 degrees either side of the fire; up and down look up and down (-32 to +28 degrees). What you look at chooses the prompt: turned past 40 degrees, Stand (up on that side of the chair: `stand_left` / `stand_right`); the fire (B: Light) or Marley's portrait (A: Observe, the ghost's cue: a flag for now), whichever is within 20 degrees of the view's middle. Interactions have a `when`: standing, seated or both. Route: 1,075 frames at 30 fps, none under 20.
- **The pan's top** lights as if concave: its rim normals lean 70 degrees in (bounce from across the room, little from the ceiling) and it takes 35% of the flame's direct light (`arm_direct`).
- **Proximity prompts (2026-12-12):** interactions in `tools/level/level.json` (where, reach, button, label; a seat's eye position and what it faces). `tools/level/prompts.py` pre-renders each label as a small panel (button disc + serif label) in a 16-colour palette, cut into 8x8 cells (`gen/prompts.h`). The game shows it on VDP2 NBG2 (bank 2, priority 7: over the scene, under the flame): the panel's colours blend with the scene (colour calculation per dot by the CRAM MSB, ratio 9), the text and button solid. It sits above the thing on screen (never down over the arm). Hold the button: the bar fills over a second (a quarter to drain), then the action. First two: Scrooge's chair (A: Sit / Stand: the eye in the chair, facing the fire, at seated height; no walking while seated) and the fire (X: Light: a flag for now, for the flames). Test builds: `-DPR_TEST_HELD=<button>`, `-DPR_TEST_FILL=<0..256>`.
- **The arm (2026-12-12):** a Virtua Fighter-style model from `tools/level/arm_model.py` (generated `gen/arm_mesh.h`, both poses): white nightshirt sleeve and frilled cuff, a blocky hand through the finger ring of a brass chamberstick (drip pan, socket, tallow candle). 176 vertices, 96 quads; per frame the quads facing the eye are kept, only their vertices lit (flame + room probe) and projected, and drawn far to near. Held further out and more central so the chamberstick shows held low. Route: 1,097 of 1,111 frames at 30 fps, none under 20; the arm costs ~4 ms of the master's time (mean 21.8 ms). Then a proper hand: a palm tapering to the knuckles, the fingers as a two-segment mitten curled through the ring, a two-segment thumb on the tab (234 vertices, 118 quads): 1,087 frames at 30 fps, none under 20, mean master 23.5 ms (~6 ms for the arm; next to win back: light it on the slave, or bake its lighting per pose).

## Memory sketch (estimates)
| where | what | size |
|---|---|---|
| High work RAM (1 MiB) | code, ~1,800 quads / ~3,000 vertices, walk mesh, PVS bitsets, coarse bounce links | ~400 KiB |
| Low work RAM (1 MiB) | candle visibility (all cells, 2 heights) + texture staging | ~185 + ~500 KiB |
| VDP1 VRAM (512 KiB) | command tables, gouraud tables, ~360 KiB of textures | full |

## Decided (2026-12-08)
- C is hold-to-raise.
- Stairs are smooth, like a ramp: no step bob.
- 24 texels/m for now, exposed as a build setting in step 3.
- The stair above Scrooge's floor is walkable part way, then blocked, leaving a dark stretch beyond the candle.
- Candle shadow grid: 0.5 m (the A/B showed no visible difference).
- What blocks it: a hole in the stair itself (impassable disrepair, decided 2026-12-08). Steps 6–8 of that flight have rotted away in the map, and the walk mesh stops on the 5th tread.
