# How the lighting works

This is the game's baked bounce light: how it works, where the code is, and what it cost to get right. It shipped on real hardware (Dec 2026). It's written to be reused: start here for any future game with baked bounce light on the Saturn (or anything similarly weak).

## How it works
- **Nodes:**
  - *Patches* (~1.6 m squares on the big faces) receive light.
  - *Clusters* (~3.2 m blocks of patches on one face) send it.
  - Glass, trim, props and faces under 0.3 m² get none; vertices on those borrow the nearest patches.
- **Bake (offline, Blender):** `tools/level/blender_level.py` `bounce()`.
  - 256 cosine-weighted rays from random points on each patch, against a BVH of every drawn face.
  - A hit on the front of a patched face adds 1/256 to that cluster. Back faces and unpatched faces absorb the ray.
  - Cosine weighting makes the hit fraction the form factor directly. Distance, angle and occlusion all come for free.
  - Keep the 32 strongest links per patch, then rescale them to the original total.
  - The weights are Q15 (`level_bp_link_weight`). Packing is in `tools/level/build_level.py` (search "bounce light").
- **Runtime (slave SH-2, in its spare time):** `_bounce_step()` in `saturn/level/main.c`; core in `src/lighting/lighting.c` (portable fixed point).
  1. Direct light into each patch: 4 samples, each shadowed by its nearest vertex's baked candle visibility.
  2. Cluster out = area-weighted mean over its patches of (direct + indirect) × albedo.
  3. Gather: patch indirect = Σ link weight × cluster out.
  - Each sweep adds one bounce.
  - Vertices average up to 4 patches, × BOUNCE_GAIN (8×, artistic).
  - The arm reads the clusters as an ambient cube (area·cos/πd², worked out directly).
- **Original prototype:** `tools/lightproto/` (the bake in numpy, plus a VDP1-style preview renderer).

## Numbers (final house)
- Size: 519 patches, 260 clusters, 10,736 links (~43 KB of link data).
- Speed: 17–26 sweeps/s on the slave, using *only the time left after its share of drawing*.
- The prototype, slave dedicated to it: 39k links at ~19 sweeps/s, so roughly 0.75M links/s.
- Conclusion: far faster than needed. Memory (4 bytes per link), not CPU, is the limit if you scale up.

## Lessons that cost time
- **VDP1 gouraud adds, it doesn't multiply.**
  - Use mean-aware offsets: `offset = mean_texel × (light − 1)`.
  - Keep texture averages ≤ 16/31 so they can reach black.
  - Texture detail doesn't fade in the dark, so keep textures low-contrast.
- **The scene is halved through the VDP2.** Sprite colour calculation at ratio 16/32 against a black back screen (`_set_double` in main.c). Textures are stored brighter, which gives gouraud more headroom.
  - Flames and highlights use a colour bank on sprite register 1 (priority 7), so they escape the halving and burn brighter than anything lit.
- **The SH-2 has no barrel shifter:** signed `>> n` becomes a slow helper call.
  - Hot code uses only unsigned shifts, signed `>> 16` and the high word of 32×32→64 multiplies.
  - That alone took the frame from 12 to 30 fps.
- **Candle shadows:** baked visibility per vertex for a grid of candle positions (from walk.json), in two layers (low and raised), blended by flame height.
- **Gouraud tables:** write them directly after `vdp1_sync_wait()`, in two alternating VRAM halves. Queuing them on DMA let the VDP1 draw with stale tables.
- **Testing:** use Mednafen (real BIOS) or hardware. Yabause's HLE BIOS is only a smoke test.

## Knobs if you need more or less
`BP_PATCH`, `BP_CLUSTER`, `BP_RAYS`, `BP_MAX_LINKS`, `BP_MIN_AREA` (blender_level.py). Ray length is capped at 40 m.

Ideas for what to do next with it: [ideas.md](ideas.md).
