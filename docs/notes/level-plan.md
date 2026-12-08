# Plan: from one room to the whole route

This follows the walk-mesh / cells prototype (`docs/experiments/walkmesh`). The steps are in order; each one ends with something running on the Saturn.

## 1. Raise the candle with C (in the current room)
- **Heights:** the flame is held lower by default, at **1.35 m** (now 1.50 m). **Hold C** to raise it to **1.65 m**, just above the eye, and a little further forward (0.42 → 0.50 m). It eases up and down over ~0.25 s (smoothstep).
- **Arm:** the forearm pivots at the elbow, and the hand, candle and flame lerp between two poses. Arm faces are culled each frame rather than once at init (16 faces, so it's cheap).
- **Light:** the candle position follows the raise. The visibility grid gets two layers (low, raised), blended by the raise amount, so shadows move as you lift it. A raised candle throws light up the walls and casts longer shadows from furniture across the floor.
- **Test at the same time:** grid spacing 0.5 m vs 0.25 m, side by side (a build flag). The whole route can only afford 0.5 m (209 KiB for both heights), so we need to see whether the shadows still read.

## 2. Performance pass (before the level grows)
- **Target:** ~450 quads in a 33 ms frame. The worst views in the route are 300–435 quads; today 350 takes ~33 ms.
- SCU DSP for the vertex transform, cheaper per-vertex lighting, a tighter quad loop (already in `todo.md`).
- **Portal-rectangle culling:** a quad in another cell is drawn only if it falls inside the doorway's screen rectangle.

## 3. Level pipeline (Blender map → game level)
The prototype's export becomes the real one.
- **Simplify** for the game: one quad per tread and per riser; architraves, door panels and mouldings baked into textures; props as simple hulls (the chairs, bed and curtains baked onto simple shapes, as discussed).
- **Adaptive quads:** 0.8 m where the candle can come within ~1.5 m, 1.6 m elsewhere, on one shared world grid (this also fixes the misaligned cut strips noted in `todo.md`). Hidden quads are cut using the visibility pass.
- **Outputs:** cells, walk mesh (with door links), a PVS bitset per walk polygon, and candle visibility per cell.
- **Textures, to fit VDP1 VRAM:**
  - Papers, boards, flags and panelling become shared tiling strips one quad wide. A quad can start its texture at any row of a strip, so lengths can vary freely.
  - Ceilings, glass and slab edges are untextured (gouraud only; you never look up).
  - Treads, risers and doors each share one texture.
  - Unique bakes only where they matter.
  - **24 texels/m by default** (more period-looking, too), 32 for hero surfaces. Estimated at ~300–500 KiB for the whole route. If it doesn't fit, upload each cell's set to VRAM by DMA when you cross a portal.
- **Production map:** you get involved here, with lower-contrast, dirtier textures.

## 4. Runtime: moving through the house
- Walk-mesh movement in fixed point:
  - point-in-convex-polygon tests;
  - crossing portal edges;
  - sliding along walls.
  This replaces the box obstacles.
- **Eye height:** smoothed follow of the floor height. Optional step bob (off by default).
- **Auto pitch on stairs** (on by default, tunable).
- **The heavy door:** press A facing it → fade out → bolt sound → fade in on the other side.
- **Start:** just inside the front door, as the title screen (the VDP2 door) clears.
- Cells are drawn far to near through the portal graph, then bucket-sorted within each cell.

## 5. Lighting at the scale of the house
- **Bounce on a coarser grid than the visuals:** 1.6 m patches and 3.2 m clusters per cell. Visual vertices already map to lighting nodes, so this keeps link memory and sweep time near today's room.
- **The slave sweeps only the active cells:** where you are, plus the cell holding the dominant light. Other cells keep their last values and fade towards ambient.
- **Candle direct light:** per vertex, as now, using that cell's visibility table (0.5 m, two heights, blended).
- **The fire** then **the ghost**: same machinery, each in its own cell.

## Memory sketch (estimates)
| where | what | size |
|---|---|---|
| High work RAM (1 MiB) | code, ~2,000 quads / ~3,000 vertices, walk mesh, PVS bitsets, coarse bounce links | ~400 KiB |
| Low work RAM (1 MiB) | candle visibility (all cells, 2 heights) + texture staging | ~210 + ~500 KiB |
| VDP1 VRAM (512 KiB) | command tables, gouraud tables, ~360 KiB of textures | full |

## Open questions
- C: hold to raise (proposed), or a toggle?
- Stairs: is auto pitch welcome? It looks ~19° up the flight going up, and down going down. Step bob: on or off?
- Texture density: 24 texels/m as the default?
- The flight above Scrooge's floor: walkable into the dark as a dead end, or blocked?
