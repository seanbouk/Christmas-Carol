# Notes and to-dos

The plan for the whole route (candle raise on C, performance pass, level pipeline, walk mesh, lighting at scale) is in [level-plan.md](level-plan.md), from the walk-mesh experiment in `docs/experiments/walkmesh`.

## Performance pass (step 2 of the level plan, 2026-12-08)
Measure with `saturn/bench.sh` (see the script header): a `-DBENCH` build holds 8 fixed views and prints average stage times. `GEN=build/gen_stress` runs the same room cut into 0.4 m quads (`tools/lightproto/split_stress.json`), which draws ~280 quads per view like the busiest views of the house. Times are on Mednafen at 26.85 MHz (the 320-wide clock; the HUD used to assume 28.6 MHz and read ~7% low).

| | quads/view | before | after |
|---|---|---|---|
| room | ~118 (worst 149) | 28.2 ms | 12.5 ms (worst 15.3) |
| stress room | ~279 (worst 347) | - | 22.5 ms (worst 27.3) |

What changed:
- **Arm:** the probe gathers a quarter of the clusters per frame (64-bit maths cut to one product per cluster); the arm's view-space pose and flame light are baked per pose at init and blended, re-projected only while the candle moves. 6.7 -> 1.3 ms.
- **Face cull:** frustum planes in world space against each face's box (was 8 projected corners per face, and it kept faces with a corner behind the camera, whose quads were then drawn). Faces wholly in view skip per-quad tests.
- **Transform:** each face's vertices are a grid: full transform for the first row and column only, the rest by additions. One 16-byte vertex record (depth, screen xy, light), two stores per vertex.
- **Quads go straight into VDP1 commands** with 32-bit stores; depth order comes from the commands' jump links (no copying). Note: `vdp1_sync_cmdt_list_put(list, 0)` uploads to VRAM + 0, not to `_vram.cmdt_base` (VRAM + 0x20): links count from VRAM + 0.
- **Lighting:** per-face candle facing, per-vertex cache of the 8 shadow samples (tagged by grid cell) with per-frame weighted-sum tables, the candle maths inlined, bounce read through the cache after a per-line purge.

Still to do / options:
- ~450 quads would be ~33 ms at the current ~0.07 ms per quad. Next levers: hand-scheduled SH-2 asm for the transform and quad fill, or the SCU DSP for the transform.
- The light slice (direct light for the bounce) scales with bounce patches; it shrinks once the bounce runs on a coarse grid (plan step 5).
- **Portal-rectangle culling** needs real cells and doorways: do it with the walk mesh / level runtime (steps 3-4).
- The VDP1 itself takes ~19 ms per frame in the room (CPU waits ~6 ms for it): fill rate, not quad count. Watch it as views get busier.

## Rendering issues to fix
- Occasional 1-pixel seam cracks between quads (VDP1 edges aren't watertight). Grow each quad by ~1 px or overlap edges.
- Near-plane handling slides corners along an edge instead of properly clipping, which distorts quads right up against the camera. VDP1's ±1000 px coordinate clamp also bends huge near quads.
- T-junctions where cut faces meet with different vertex grids (possible cracks and lighting seams).
- Untextured quads get only a few gouraud steps on dark materials (x2/VDP2 doubled them). Textures will hide most of the banding.

## Status (2026-12-07): coarse quads + textures
- Quads are 0.8 m (ceiling 1.6 m), set in `tools/lightproto/split.json` along with edge loops. Room: 368 quads / 904 verts (was 941 / 1625).
- Every quad has its own baked texture (32 texels/m, 252 KiB RGB in VDP1 VRAM), drawn as a distorted sprite with gouraud.
- Demo walk: a solid 30 fps, ~20 ms master, ~105-170 quads drawn, bounce ~33 sweeps/s.
- Sharp texture changes must still be quad edges (the add-only gouraud uses the quad's average colour); otherwise bright texels in a mixed quad don't darken enough. Handled by edge loops in split.json.
- The ceiling is the brightest material, so it can't reach black under x2/VDP2 (a pale band at the top of the view). A darker, smoke-stained ceiling would fix it.

## Lessons from the arm test (2026-12-07)
- **x2/VDP2 caps VDP1 at 50% brightness.** Anything that must be bright (flame, ghost glow) is drawn with palette pixels on sprite priority 7, which VDP2 doesn't colour-calculate (rooms and objects use priority 6). Flame colours live at CRAM 0x100.
- **Base colour <= 16 in VDP1's doubled space** for anything that must go dark *and* keep colour: above that, dim light clamps all three channels to the same grey. Moving objects use colours <= 8 before doubling.
- **Moving objects get room bounce from an ambient-cube probe:** six directional buckets gathered each frame from the slave's cluster radiosity (about 130 clusters). Cheap, and it works for the ghost later.
- Under a warm candle, green walls bounce fairly neutral light. Strong colour bleed needs either strongly coloured surfaces near the object or a whiter light.

## Level build: things to fix before the real map
- **Cut faces get their own grid origin.** The hidden-face cut breaks a wall into arbitrary strips (e.g. a thin band at mantel height), and each strip starts its own 0.8 m grid, so rows don't line up with the wall above and below. Fix in the build: snap every piece of a plane to one shared world grid, and merge slivers into neighbours.

## Ideas to come back to
- **Simplify the geometry (noted 2026-12-10):** consider losing some trim (skirting, dado, cornice, frames) to buy either frame rate or room for more interesting props sitting around. Not for now; weigh it once the lighting and final performance are known.

## Decided
- x2 VDP1 brightness halved by VDP2 colour calculation is the shading system.
- VDP1 runs in variable mode capped at 30 Hz (the auto mode cut off nearest quads on heavy frames).
- Scope for the scene: the front door we enter through and the interior only. No yard, alley or street.
