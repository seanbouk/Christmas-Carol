# Walk mesh and cells: results

## Walk mesh
- 12 pieces → **81 convex polygons**, 315 vertices, 81 portal edges (about 4176 bytes at runtime).
- All polygons reachable from the front door (through Scrooge's door as a fade link): yes.
- Scripted route, front door to the lumber-room by way of every room: 36 s at 1.2 m/s, 0 frames sliding on walls.
- Fuzz test: 160000 frames (89 min) of random driving from 8 starts: **0 frames** where the player's circle left the house or touched furniture; largest floor change in one frame 3.3 cm (so no jumps between floors).

## Geometry (estimate of the game's quads, from the reference map)
- Exported 2639 candidate quads; **1944 are ever visible** from the walk mesh; the rest are hidden faces and get cut.
- For scale: the test room is 368 quads.

| cell | own quads | PVS quads (drawn candidates) | cells in its PVS |
|---|---|---|---|
| hall | 161 | 421 | stair (ground) 172, hall 158, stair (first) 76, stair (second) 15 |
| stair (ground) | 304 | 760 | stair (ground) 300, stair (first) 180, hall 144, stair (second) 136 |
| stair (first) | 275 | 616 | stair (first) 261, stair (ground) 202, stair (second) 137, hall 16 |
| lobby | 99 | 580 | sitting-room 282, lumber-room 128, lobby 99, bedroom 13, stair (second) 5 |
| lumber-room | 162 | 303 | lumber-room 161, lobby 63, sitting-room 31, stair (second) 5 |
| sitting-room | 431 | 824 | sitting-room 431, bedroom 211, lobby 80, lumber-room 38, stair (second) 5 |
| bedroom | 279 | 650 | sitting-room 310, bedroom 279, lobby 29, lumber-room 15 |

## Quads drawn per view (cell PVS, then frustum cull; worst of 16 headings per spot)
- Renderer (cell PVS + frustum): median 293, 90th percentile 421, **worst 570**.
- **Per walk-polygon PVS** + frustum: median 243, 90th percentile 332, **worst 442**. One visibility bitset per walk polygon: 19 KiB.
- Truly visible + frustum (a lower bound): median 191, worst 320.
- Today: ~105–170 quads drawn in the room demo; 350 quads cost ~33 ms (over the 30 fps budget) before the performance pass.
- Worst spots: sitting-room (7.2, 0.8, eye 4.9 m): 570; bedroom (7.2, 9.2, eye 4.9 m): 568; bedroom (6.8, 9.2, eye 4.9 m): 566; bedroom (6.2, 9.2, eye 4.9 m): 553; bedroom (5.8, 9.2, eye 4.9 m): 549

| cell | worst drawn (cell PVS) | worst drawn (poly PVS) | median (poly PVS) |
|---|---|---|---|
| hall | 322 | 338 | 273 |
| stair (ground) | 395 | 295 | 185 |
| stair (first) | 316 | 253 | 163 |
| lobby | 357 | 342 | 305 |
| lumber-room | 186 | 113 | 92 |
| sitting-room | 570 | 390 | 250 |
| bedroom | 568 | 442 | 303 |

## Candle shadows (visibility from the flame to each vertex)
- Candle samples at 0.5 m over everywhere the flame can be (79 m²), two heights (low 1.35 m, raised 1.65 m): 630 samples, 4900 game vertices.
- Dense per cell (2 bits per vertex in the cell's candle set): **190 KiB** at 0.5 m; 761 KiB at today's 0.25 m.
- Sparse (only vertices the candle reaches, 16 bits each): 762 KiB at 0.5 m.
- Candle set per cell (vertices): hall 708, stair (ground) 1261, stair (first) 1180, lobby 1061, lumber-room 799, sitting-room 1722, bedroom 1063

## Texture memory (VDP1 VRAM, ~360 KiB for textures)
- Visible surface: 697 m². Unique bake for every quad at 32 texels/m: **1393 KiB**, about 3.9× VRAM.
- Shared tiling strips for papers, boards, flags, limewash, panelling and ceilings (4 variants, one quad wide, cropped along their length by start address), unique bakes for the rest: **861 KiB** (184 strips + 677 unique); at 24 texels/m 484 KiB.
| cell | unique bakes, 32 texels/m | shared strips, 32/m | shared strips, 24/m |
|---|---|---|---|
| hall | 297 | 237 | 134 |
| stair (ground) | 556 | 341 | 192 |
| stair (first) | 456 | 298 | 168 |
| lobby | 398 | 355 | 200 |
| lumber-room | 200 | 214 | 120 |
| sitting-room | 598 | 451 | 253 |
| bedroom | 524 | 403 | 227 |

- Surface by material (m²): Wallpaper: hall and stair (ochre stripe) 153, Ceiling plaster (smoke-stained) 88, Painted panelling / joinery (drab) 80, Floorboards (deal) 63, Wallpaper: sitting-room (green damask) 49, Wallpaper: bedroom (blue-grey sprig) 44, Door paint (dark brown) 33, Stone flags (hall) 30, Limewash plaster (lumber-room) 28, Wall structure (brick/plaster core) 28, Fabric: green wool (bed curtains) 26, Oak (stair treads) 16, Mahogany (handrail) 15, Window glass (night) 15, Fabric: oxblood (chairs) 9, balusters 7, Wool: charcoal (coat, sofa) 5, Portland stone 3, Iron (blackened) 2, Dressing-gown (faded red) 2, Delft tiles (Scripture) 2, Wicker (fish-baskets) 1, Old leather (shoes, ledger) 0, Coal 0, Ink pot (black glaze) 0, Pewter / basin 0, Brass 0
