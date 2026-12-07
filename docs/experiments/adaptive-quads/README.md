# Experiment: how coarse can the quads be?

Script: `tools/lightproto/adaptive.py` (about 30 s). The full table is in `results_table.md`.

**Setup:** truth is the lighting on a fine lattice (~8 cm) on every surface, for 57 candle positions covering everywhere the candle can go in the test room. It includes direct light with ray-cast soft shadows and the bounce sim. Each scheme is rendered and scored the way VDP1 would draw it: per-corner gouraud, x2/VDP2, one flat colour per quad. Faces are pre-split at material lines (the dado rail, the firebox soot), and T-junction corners take the coarse edge's value. Error is in on-screen 5-bit steps; 0.5 is the finest step the display can show.

## Results

| scheme | quads | 95th pct error | 99th pct | area > 1 step |
|---|---|---|---|---|
| uniform 0.4 m (current) | 827 | 0.32 | 1.04 | 1.1% |
| uniform 0.6 m | 420 | 0.51 | 1.36 | 1.8% |
| adaptive (90% of candle positions, tol 1.0) | 533 | 0.57 | 1.24 | 1.7% |
| adaptive (worst candle position, tol 1.0) | 942 | 0.32 | 0.82 | 0.7% |
| uniform 0.8 m | 270 | 0.76 | 1.75 | 3.1% |
| zoned A (ceiling 1.6, walls/floor 0.8, furniture 0.5) | 291 | 1.03 | 2.23 | 5.2% |
| adaptive (90%, tol 2.0) | 328 | 0.87 | 1.69 | 3.9% |
| uniform 1.2 m | 195 | 1.17 | 2.22 | 6.6% |
| zoned B (ceiling 2.0, walls 1.2, floor 0.8, furniture 0.6) | 236 | 1.63 | 3.64 | 9.2% |

The maximum error (11–14 steps) is about the same for every scheme. It comes from the light pool right next to the candle, which no reasonable quad size captures. The percentiles are what matter.

## What we learned
1. **With a freely moving candle, splitting cleverly doesn't beat an even grid.** At equal quad counts, uniform grids match or beat adaptive subdivision. The candle can get close to almost any surface, so the density it needs is roughly the same everywhere it can reach. Scored on the worst candle position, adaptive splits nearly everything down to the minimum size (942 quads).
2. **Uniform 0.6 m halves the quads** (827 → 420), with errors that typically stay within the display's half-step. **0.8 m cuts them to a third** (270) and still looks close in stills.
3. **Coarse grids fail where the candle gets close to a surface:** the pool on the chimney breast loses its shape, and the shadow line under the mantel shelf disappears at 1.2 m (`walk_frames.jpg`, third row). At 0.8 m it softens but survives.
4. **Ceilings aren't free.** It's the brightest material, so its errors show most, and a candle 1.6 m below still throws a pool that 1.6–2 m quads can't follow.
5. **The cupboard gap barely matters for lighting** at this scale: a slightly darker sliver, about 80 more quads under the strict criterion. Choose it for looks, not light.
6. **Material changes need quad edges.** With flat-coloured quads, the dado rail and soot lines must be split explicitly, the way an artist's edge loop would.

## Implications for the real house
- Density should follow **how close the candle can get to each surface**, not the lighting on its own. Because the game is a route (hall → stairs → landing → chambers), the bake can sample candle positions along the route only. Surfaces the route never passes close to can then go coarse, which is exactly where adaptive splitting should start paying off. That's the next test.
- A sensible starting rule: about 0.5–0.6 m on surfaces within ~1 m of the route (the stair treads, the hall walls, the hearth area), and 1.0–1.2 m on surfaces the route never comes near.
- Textures should hide much of the remaining error. That's worth checking in the same prototype; it already has procedural textures.
