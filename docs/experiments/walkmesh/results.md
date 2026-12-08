# Walk mesh and cells: results

## Walk mesh
- 18 pieces → **93 convex polygons**, 359 vertices, 93 portal edges (about 4784 bytes at runtime).
- All polygons reachable from the front door (through Scrooge's door as a fade link): yes.
- Scripted route, front door to the lumber-room by way of every room: 33 s at 1.2 m/s, 0 frames sliding on walls.
- Fuzz test: 160000 frames (89 min) of random driving from 8 starts: **0 frames** where the player's circle left the house or touched furniture; largest floor change in one frame 3.6 cm (so no jumps between floors).

## Geometry (estimate of the game's quads, from the reference map)
- Exported 2522 candidate quads; **1962 are ever visible** from the walk mesh; the rest are hidden faces and get cut.
- For scale: the test room is 368 quads.

| cell | own quads | PVS quads (drawn candidates) | cells in its PVS |
|---|---|---|---|
| hall | 156 | 419 | stair (ground) 171, hall 153, stair (first) 80, stair (second) 15 |
| stair (ground) | 301 | 748 | stair (ground) 297, stair (first) 184, hall 141, stair (second) 126 |
| stair (first) | 307 | 718 | stair (first) 289, stair (ground) 213, stair (second) 189, hall 27 |
| stair (second) | 200 | 466 | stair (first) 197, stair (second) 192, stair (ground) 77 |
| lobby | 88 | 540 | sitting-room 274, lumber-room 126, lobby 88, bedroom 13, stair (second) 5 |
| lumber-room | 160 | 281 | lumber-room 159, lobby 58, sitting-room 32, stair (second) 5 |
| sitting-room | 418 | 787 | sitting-room 418, bedroom 212, lobby 72, lumber-room 39, stair (second) 5 |
| bedroom | 282 | 641 | sitting-room 300, bedroom 282, lobby 27, lumber-room 16 |

## Quads drawn per view (cell PVS, then frustum cull; worst of 16 headings per spot)
- Renderer (cell PVS + frustum): median 279, 90th percentile 410, **worst 561**.
- **Per walk-polygon PVS** + frustum: median 229, 90th percentile 323, **worst 435**. One visibility bitset per walk polygon: 22 KiB.
- Truly visible + frustum (a lower bound): median 180, worst 305.
- Today: ~105–170 quads drawn in the room demo; 350 quads cost ~33 ms (over the 30 fps budget) before the performance pass.
- Worst spots: bedroom (7.2, 9.2, eye 4.9 m): 561; bedroom (6.8, 9.2, eye 4.9 m): 559; sitting-room (7.2, 0.8, eye 4.9 m): 547; bedroom (6.2, 9.2, eye 4.9 m): 546; bedroom (5.8, 9.2, eye 4.9 m): 544

| cell | worst drawn (cell PVS) | worst drawn (poly PVS) | median (poly PVS) |
|---|---|---|---|
| hall | 322 | 338 | 269 |
| stair (ground) | 395 | 295 | 183 |
| stair (first) | 346 | 252 | 164 |
| stair (second) | 204 | 199 | 144 |
| lobby | 344 | 329 | 296 |
| lumber-room | 184 | 113 | 92 |
| sitting-room | 547 | 374 | 243 |
| bedroom | 561 | 435 | 301 |

## Candle shadows (visibility from the flame to each vertex)
- Candle samples at 0.5 m over everywhere the flame can be (88 m²), two heights (low 1.35 m, raised 1.65 m): 708 samples, 4759 game vertices.
- Dense per cell (2 bits per vertex in the cell's candle set): **209 KiB** at 0.5 m; 835 KiB at today's 0.25 m.
- Sparse (only vertices the candle reaches, 16 bits each): 836 KiB at 0.5 m.
- Candle set per cell (vertices): hall 704, stair (ground) 1257, stair (first) 1273, stair (second) 681, lobby 1023, lumber-room 775, sitting-room 1686, bedroom 1057

## Texture memory (VDP1 VRAM, ~360 KiB for textures)
- Visible surface: 717 m². Unique bake for every quad at 32 texels/m: **1433 KiB**, about 4.0× VRAM.
- Shared tiling strips for papers, boards, flags, limewash, panelling and ceilings (4 variants, one quad wide, cropped along their length by start address), unique bakes for the rest: **1016 KiB** (266 strips + 749 unique); at 24 texels/m 571 KiB.
| cell | unique bakes, 32 texels/m | shared strips, 32/m | shared strips, 24/m |
|---|---|---|---|
| hall | 297 | 278 | 156 |
| stair (ground) | 556 | 424 | 239 |
| stair (first) | 519 | 417 | 234 |
| stair (second) | 345 | 268 | 151 |
| lobby | 400 | 353 | 198 |
| lumber-room | 200 | 214 | 120 |
| sitting-room | 598 | 496 | 279 |
| bedroom | 524 | 448 | 252 |

- Surface by material (m²): Wallpaper: hall and stair (ochre stripe) 157, Ceiling plaster (smoke-stained) 88, Painted panelling / joinery (drab) 83, Floorboards (deal) 68, Wallpaper: sitting-room (green damask) 49, Wallpaper: bedroom (blue-grey sprig) 44, Door paint (dark brown) 34, Stone flags (hall) 30, Limewash plaster (lumber-room) 28, Wall structure (brick/plaster core) 28, Fabric: green wool (bed curtains) 26, Oak (stair treads) 19, Mahogany (handrail) 16, Window glass (night) 15, Fabric: oxblood (chairs) 9, balusters 9, Wool: charcoal (coat, sofa) 5, Portland stone 3, Iron (blackened) 2, Dressing-gown (faded red) 2, Delft tiles (Scripture) 2, Wicker (fish-baskets) 1, Old leather (shoes, ledger) 0, Coal 0, Ink pot (black glaze) 0, Pewter / basin 0, Brass 0
