# Experiment: walk mesh, cells and portals for the multi-floor route

A PC prototype, as with the lighting: will the whole route (front door → stairs → Scrooge's door → his rooms) work as one level on the Saturn, and what does it cost? It uses the reference map (`docs/map`) as the level.

Run it (about a minute): `sh tools/level/run.sh`
- `tools/level/blender_level.py export` estimates the game's quads from the map and finds the furniture footprints.
- `tools/level/walkmesh.py` builds the walk mesh, then simulates the route and a long random walk.
- `blender_level.py pvs` casts rays: what each walk spot sees, and what each candle position lights.
- `tools/level/report.py` gives the budgets: `results.md` (adaptive quads, the proposal) and `results_uniform.md` (0.8 m everywhere, like the room test).

## How it works
- **Walk mesh.** Floors, landings and each flight (as a ramp) are built from the plan, minus the furniture footprints from the map. They are shrunk by the player radius (0.22 m) and split into **81 convex polygons** joined by portal edges.
  - Two floors that overlap in plan only join where their heights meet, at the stair ends. The flight from the hall sits right above the flight to the attic, but they never touch.
  - At runtime, collision is just "stay inside the current convex polygon". Cross a portal edge and you're in the neighbour; hit any other edge and you slide along it. That's about 100 lines of fixed-point C, and the data is about 5 KiB.
- **The stair above Scrooge's floor stops on its 5th tread** (decided): beyond it, the stair carries on into darkness the candle can't reach.
- **Scrooge's heavy door is a door link:** a fade-out, then you appear on the other side, so no door ever opens on screen. Closed doors also make perfect cell boundaries.
- **Cells:** hall, three stair-hall levels, lobby, lumber-room, sitting-room, bedroom. Each walk polygon stores a bitset of the quads it can ever see (its PVS, 22 KiB in all). The renderer draws the PVS, frustum-culls it, then depth-sorts as now.

![walk mesh](walkmesh_plan.png)

## Results
| | |
|---|---|
| Connectivity | all 81 polygons reachable from the front door |
| Scripted route through every room | 36 s (including up the blocked stair), never snagged on a wall |
| Random-walk test | 160,000 frames (89 min) from 8 starts: **0 frames** with the player's circle in a wall or furniture; largest floor change in one frame 3.6 cm (no jumping between floors) |
| Game quads (estimate, after simplifying: one quad per tread or riser, architraves baked) | **~1,800 visible**; the rest are hidden and cut |
| Quads to draw per view (worst of 16 headings per spot) | cell PVS: median 290, worst 558. **Walk-polygon PVS: median 236, 90% 328, worst 434.** Truly visible: worst 303 |
| Candle shadows, 2 heights (low + raised) | **185 KiB at 0.5 m spacing**; 741 KiB at today's 0.25 m |
| Textures, whole route | 1.4 MiB unique at 32 texels/m; ~1.0 MiB with shared tiling strips; ~570 KiB at 24 texels/m |

![quads drawn](draw_counts.png)

What the numbers say:
- **Movement and floors are solved.** The walk mesh handles stairs, overlapping floors, furniture and the door fade, cheaply and robustly.
- **Draw count is the CPU problem.** Typical views (~230 quads) are inside today's budget. The worst ones (bedroom and sitting-room corners, looking through the doorway between them; the hall looking up the stair hall) reach 300–435. Today 350 quads costs ~33 ms, so the performance pass has to come before the big level. Runtime **portal-rectangle culling** (skip any quad in another cell that falls outside the doorway's screen rectangle) brings the worst case towards the truly-visible 305.
- **Quad size by candle distance barely helps here** (−5%): the candle gets close to most walls somewhere on the route. The big savings are game simplifications: stairs as one quad per tread and riser (−170 quads), architraves and door panels baked into textures (−140), small box ends dropped.
- **Texture memory is the binding limit**, as expected. A plan that fits is below.
- **Candle shadows at 0.5 m spacing fit** (185 KiB in low work RAM, both heights). 0.25 m doesn't, so 0.5 m needs an A/B check in the room first.

![stairs](stairs_profile.png)

**Stairs:** a ramp with the eye smoothed, so the kinks at each end round off. No step bob (decided: stairs should feel like a ramp). Auto pitch looks about 19° up the flight while climbing, anticipating 0.7 m ahead, and levels off before the landing. The candle is raised on the stairs in this run to show the C button.

## Caveats
- The quad counts are an estimate from the reference map, not the production level. Props are counted as box hulls, and the chairs and bed are still detailed.
- Visibility is sampled at 0.5 m at eye height. A production PVS needs denser samples, plus a conservative margin.
- The draw counts assume the fixed −8° pitch. Auto pitch on the stairs shows more of the stair hall's upper walls.
