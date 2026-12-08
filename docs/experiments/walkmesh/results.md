# Walk mesh and cells: results

## Walk mesh
- 12 pieces → **81 convex polygons**, 315 vertices, 81 portal edges (about 4176 bytes at runtime).
- All polygons reachable from the front door (through Scrooge's door as a fade link): yes.
- Scripted route, front door to the lumber-room by way of every room: 36 s at 1.2 m/s, 0 frames sliding on walls.
- Fuzz test: 160000 frames (89 min) of random driving from 8 starts: **0 frames** where the player's circle left the house or touched furniture; largest floor change in one frame 3.3 cm (so no jumps between floors).

## Geometry (estimate of the game's quads, from the reference map)
- Exported 2405 candidate quads; **1795 are ever visible** from the walk mesh; the rest are hidden faces and get cut.
- For scale: the test room is 368 quads.

| cell | own quads | PVS quads (drawn candidates) | cells in its PVS |
|---|---|---|---|
| hall | 156 | 412 | stair (ground) 171, hall 153, stair (first) 78, stair (second) 10 |
| stair (ground) | 301 | 696 | stair (ground) 297, stair (first) 183, hall 141, stair (second) 75 |
| stair (first) | 265 | 533 | stair (first) 247, stair (ground) 201, stair (second) 69, hall 16 |
| lobby | 88 | 532 | sitting-room 274, lumber-room 126, lobby 88, bedroom 13, stair (second) 3 |
| lumber-room | 160 | 273 | lumber-room 159, lobby 58, sitting-room 32, stair (second) 3 |
| sitting-room | 418 | 772 | sitting-room 418, bedroom 207, lobby 72, lumber-room 39, stair (second) 3 |
| bedroom | 277 | 634 | sitting-room 300, bedroom 277, lobby 27, lumber-room 16 |

## Quads drawn per view (cell PVS, then frustum cull; worst of 16 headings per spot)
- Renderer (cell PVS + frustum): median 290, 90th percentile 413, **worst 558**.
- **Per walk-polygon PVS** + frustum: median 236, 90th percentile 328, **worst 434**. One visibility bitset per walk polygon: 18 KiB.
- Truly visible + frustum (a lower bound): median 189, worst 303.
- Today: ~105–170 quads drawn in the room demo; 350 quads cost ~33 ms (over the 30 fps budget) before the performance pass.
- Worst spots: bedroom (7.2, 9.2, eye 4.9 m): 558; bedroom (6.8, 9.2, eye 4.9 m): 557; bedroom (6.2, 9.2, eye 4.9 m): 544; bedroom (5.8, 9.2, eye 4.9 m): 542; sitting-room (7.2, 0.8, eye 4.9 m): 540

| cell | worst drawn (cell PVS) | worst drawn (poly PVS) | median (poly PVS) |
|---|---|---|---|
| hall | 322 | 338 | 269 |
| stair (ground) | 395 | 295 | 183 |
| stair (first) | 298 | 240 | 160 |
| lobby | 344 | 329 | 296 |
| lumber-room | 183 | 113 | 92 |
| sitting-room | 540 | 372 | 242 |
| bedroom | 558 | 434 | 299 |

## Candle shadows (visibility from the flame to each vertex)
- Candle samples at 0.5 m over everywhere the flame can be (79 m²), two heights (low 1.35 m, raised 1.65 m): 630 samples, 4609 game vertices.
- Dense per cell (2 bits per vertex in the cell's candle set): **185 KiB** at 0.5 m; 741 KiB at today's 0.25 m.
- Sparse (only vertices the candle reaches, 16 bits each): 750 KiB at 0.5 m.
- Candle set per cell (vertices): hall 704, stair (ground) 1247, stair (first) 1069, lobby 1015, lumber-room 771, sitting-room 1676, bedroom 1050

## Texture memory (VDP1 VRAM, ~360 KiB for textures)
- Visible surface: 700 m². Unique bake for every quad at 32 texels/m: **1400 KiB**, about 3.9× VRAM.
- Shared tiling strips for papers, boards, flags, limewash, panelling and ceilings (4 variants, one quad wide, cropped along their length by start address), unique bakes for the rest: **1065 KiB** (266 strips + 799 unique); at 24 texels/m 599 KiB.
| cell | unique bakes, 32 texels/m | shared strips, 32/m | shared strips, 24/m |
|---|---|---|---|
| hall | 296 | 318 | 179 |
| stair (ground) | 563 | 469 | 264 |
| stair (first) | 460 | 395 | 222 |
| lobby | 400 | 353 | 198 |
| lumber-room | 200 | 214 | 120 |
| sitting-room | 598 | 475 | 267 |
| bedroom | 524 | 427 | 240 |

- Surface by material (m²): Wallpaper: hall and stair (ochre stripe) 156, Ceiling plaster (smoke-stained) 88, Painted panelling / joinery (drab) 80, Floorboards (deal) 63, Wallpaper: sitting-room (green damask) 49, Wallpaper: bedroom (blue-grey sprig) 44, Door paint (dark brown) 33, Stone flags (hall) 30, Limewash plaster (lumber-room) 28, Wall structure (brick/plaster core) 28, Fabric: green wool (bed curtains) 26, Oak (stair treads) 16, Mahogany (handrail) 15, Window glass (night) 15, Fabric: oxblood (chairs) 9, balusters 7, Wool: charcoal (coat, sofa) 5, Portland stone 3, Iron (blackened) 2, Dressing-gown (faded red) 2, Delft tiles (Scripture) 2, Wicker (fish-baskets) 1, Old leather (shoes, ledger) 0, Coal 0, Ink pot (black glaze) 0, Pewter / basin 0, Brass 0
