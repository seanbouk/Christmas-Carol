# Walk mesh and cells: results

## Walk mesh
- 18 pieces → **93 convex polygons**, 359 vertices, 93 portal edges (about 4784 bytes at runtime).
- All polygons reachable from the front door (through Scrooge's door as a fade link): yes.
- Scripted route, front door to the lumber-room by way of every room: 33 s at 1.2 m/s, 0 frames sliding on walls.
- Fuzz test: 160000 frames (89 min) of random driving from 8 starts: **0 frames** where the player's circle left the house or touched furniture; largest floor change in one frame 3.6 cm (so no jumps between floors).

## Geometry (estimate of the game's quads, from the reference map)
- Exported 2639 candidate quads; **2031 are ever visible** from the walk mesh; the rest are hidden faces and get cut.
- For scale: the test room is 368 quads.

| cell | own quads | PVS quads (drawn candidates) | cells in its PVS |
|---|---|---|---|
| hall | 161 | 421 | stair (ground) 172, hall 158, stair (first) 76, stair (second) 15 |
| stair (ground) | 304 | 760 | stair (ground) 300, stair (first) 180, hall 144, stair (second) 136 |
| stair (first) | 303 | 739 | stair (first) 289, stair (ground) 214, stair (second) 209, hall 27 |
| stair (second) | 222 | 486 | stair (second) 213, stair (first) 195, stair (ground) 78 |
| lobby | 99 | 580 | sitting-room 282, lumber-room 128, lobby 99, bedroom 13, stair (second) 5 |
| lumber-room | 162 | 303 | lumber-room 161, lobby 63, sitting-room 31, stair (second) 5 |
| sitting-room | 431 | 824 | sitting-room 431, bedroom 211, lobby 80, lumber-room 38, stair (second) 5 |
| bedroom | 279 | 650 | sitting-room 310, bedroom 279, lobby 29, lumber-room 15 |

## Quads drawn per view (cell PVS, then frustum cull; worst of 16 headings per spot)
- Renderer (cell PVS + frustum): median 282, 90th percentile 419, **worst 570**.
- **Per walk-polygon PVS** + frustum: median 232, 90th percentile 327, **worst 442**. One visibility bitset per walk polygon: 23 KiB.
- Truly visible + frustum (a lower bound): median 185, worst 320.
- Today: ~105–170 quads drawn in the room demo; 350 quads cost ~33 ms (over the 30 fps budget) before the performance pass.
- Worst spots: sitting-room (7.2, 0.8, eye 4.9 m): 570; bedroom (7.2, 9.2, eye 4.9 m): 568; bedroom (6.8, 9.2, eye 4.9 m): 566; bedroom (6.2, 9.2, eye 4.9 m): 553; bedroom (5.8, 9.2, eye 4.9 m): 549

| cell | worst drawn (cell PVS) | worst drawn (poly PVS) | median (poly PVS) |
|---|---|---|---|
| hall | 322 | 338 | 273 |
| stair (ground) | 395 | 295 | 185 |
| stair (first) | 347 | 253 | 171 |
| stair (second) | 205 | 200 | 147 |
| lobby | 357 | 342 | 305 |
| lumber-room | 186 | 113 | 92 |
| sitting-room | 570 | 390 | 250 |
| bedroom | 568 | 442 | 303 |

## Candle shadows (visibility from the flame to each vertex)
- Candle samples at 0.5 m over everywhere the flame can be (88 m²), two heights (low 1.35 m, raised 1.65 m): 708 samples, 4900 game vertices.
- Dense per cell (2 bits per vertex in the cell's candle set): **212 KiB** at 0.5 m; 848 KiB at today's 0.25 m.
- Sparse (only vertices the candle reaches, 16 bits each): 846 KiB at 0.5 m.
- Candle set per cell (vertices): hall 708, stair (ground) 1261, stair (first) 1303, stair (second) 708, lobby 1061, lumber-room 799, sitting-room 1722, bedroom 1063

## Texture memory (VDP1 VRAM, ~360 KiB for textures)
- Visible surface: 717 m². Unique bake for every quad at 32 texels/m: **1433 KiB**, about 4.0× VRAM.
- Shared tiling textures for papers, boards, flags, limewash, panelling and ceilings (4 variants each, 0.8 m tiles), unique bakes for everything else and every cut-down quad: **1228 KiB**.
- Per cell, unique bakes for its whole PVS: hall 297, stair (ground) 556, stair (first) 518, stair (second) 345, lobby 398, lumber-room 200, sitting-room 598, bedroom 524 KiB.
- Surface by material (m²): Wallpaper: hall and stair (ochre stripe) 157, Ceiling plaster (smoke-stained) 88, Painted panelling / joinery (drab) 83, Floorboards (deal) 68, Wallpaper: sitting-room (green damask) 49, Wallpaper: bedroom (blue-grey sprig) 44, Door paint (dark brown) 34, Stone flags (hall) 30, Limewash plaster (lumber-room) 28, Wall structure (brick/plaster core) 28, Fabric: green wool (bed curtains) 26, Oak (stair treads) 19, Mahogany (handrail) 16, Window glass (night) 15, Fabric: oxblood (chairs) 9, balusters 9, Wool: charcoal (coat, sofa) 5, Portland stone 3, Iron (blackened) 2, Dressing-gown (faded red) 2, Delft tiles (Scripture) 2, Wicker (fish-baskets) 1, Old leather (shoes, ledger) 0, Coal 0, Ink pot (black glaze) 0, Pewter / basin 0, Brass 0
