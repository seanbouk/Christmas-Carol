# Notes and to-dos

## Performance pass (before adding much more)
- Busy views (~350 quads) take 33–34 ms on the master, just over the 30 fps budget, so they drop to 20 fps.
- Biggest stage is quad building (~20 ms). Ideas: cheaper per-vertex lighting (refresh the candle's direct light less often far from the candle), a tighter loop, fewer cache misses.
- **SCU DSP:** could run the vertex transform (~5–8 ms) in parallel with the master. Small program/data RAM, fed by DMA, about half the CPU clock. Worth trying once the quad loop is tidy.
- **Fewer quads:** patches are a fixed 0.4 m everywhere. Larger patches where the light is smooth (ceilings, the far sides of walls), or adaptive subdivision in the bake, would cut quads and vertices.
- **Light colour:** the bounce sim runs R, G and B separately. One "white" channel plus an overall tint would cut the slave's work by about 2/3 if we need it back (at the cost of colour bleed between surfaces).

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

## Decided
- x2 VDP1 brightness halved by VDP2 colour calculation is the shading system.
- VDP1 runs in variable mode capped at 30 Hz (the auto mode cut off nearest quads on heavy frames).
- Scope for the scene: the front door we enter through and the interior only. No yard, alley or street.
