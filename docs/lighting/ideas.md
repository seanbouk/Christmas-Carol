# Lighting: ideas for future games (Dec 2026)

These build on this game's radiance system ([README.md](README.md)). None of them is started. Each needs a spike first.

---

## 1. Spacecraft corridors: lights as forced nodes

**Pitch.** A ship or station of long corridors, with a cassette-futurism look (*Alien*, 1979: chunky CRTs, keyboards, the "used future"). Lights switch on and off around you. A panel comes on at the far end of a corridor and its glow only just reaches you.

**Mechanism.** An emitter is a cluster whose output is forced to a colour, ignoring its inputs. The bounce gather does the rest, so each light costs nothing beyond a write. Hundreds of switchable lights are fine.
- The emitting surface itself is drawn unhalved on sprite register 1, as the flames are. It reads as glowing because it's brighter than anything lit can be.
- When a light turns on, its glow settles over a few sweeps. That looks like a fluorescent tube warming up, which is a feature here.

**Why the gut feel is right for panels and tellies.** They really are area lights, and the radiance graph does area lights natively: soft and directional (cos at both ends), shadowed by the bake. Sharp shadows are the thing it can't do. Anything softer than about one patch size looks right.

**Catches to test in the spike:**
- **The top-K cut kills faint, distant light.**
  - Problem: a light far down a corridor has a tiny form factor, so it's exactly the link the 32-link cap throws away (and the rescale hands its share to near clusters). Faint distant glow is the whole effect, so it disappears.
  - Fix: hierarchical clusters, the classic hierarchical-radiosity move. Bigger clusters further away, or links kept by distance band rather than strength alone.
- **The emitter needs its own cluster, sized to the panel.** Faces under `BP_MIN_AREA` get no patches today, so a small telly needs a minimum emitter size or a special case.
- **Ray length is capped at 40 m.** Raise it for long corridors.
- **Light round corners travels one hop per sweep.** A light behind two corners takes 2–3 sweeps to arrive, which is fine (see idea 2).
- **BOUNCE_GAIN (8×) was tuned for a candle-lit house.** With bright emitters, rethink gain and exposure from scratch.
- **The room is the light.** There's no strong direct light here, so contrast comes entirely from occlusion. Narrow corridors, alcoves, pipes and bulkheads give it plenty of places the light doesn't reach.

**Spike:** one corridor (~30 m) with an L-bend and a row of switchable panels. Compare the 32-link cap against a distance-banded selection.

---

## 2. Spend the spare speed: more fidelity, bigger spaces

The bounce runs at 17–26 sweeps/s on leftover time. If it settles over about a second, at ~4 bounces, the graph could be about **5× bigger on today's leftover time**, and more with the slave dedicated (prototype rate: ~0.75M links/s).

What actually limits it:
- **Memory.** Links are 4 bytes each (u16 cluster + Q15 weight), so 200k links would be 800 KB of 2 MB work RAM.
  - Savings: 8-bit cluster indices with per-region bases, 8-bit weights (a log scale is fine for form factors), fewer links per patch with hierarchical clusters.
- **Vertex sampling.** Finer patches only show if the vertex grid (the gouraud resolution) is as fine.
  - The house uses 0.8 m quads with 1.6 m patches. Halving both is about 4× the vertices, a VDP1/master cost, not a bounce cost.
- **Streaming between areas.** A bigger world wants a link set per area, loaded with its geometry, plus a seam strategy (shared border clusters held at their last value).

Suggested split for a sequel: the same density across much more space (idea 1), rather than finer detail in the same house. The softness is part of the look.

---

## 3. A true multiply towards black (one light near the camera)

**Pitch.** A game lit only by what you carry (candle, medieval torch, X-Files flashlight). The textures hold the colour of that light at full strength, and the lighting takes them all the way down to true black. It's lit by a radiance graph plus a light near the camera: local, dynamic light, soft shadows from static objects, and ambient occlusion that comes for free from the bake.

**What it fixes.** The VDP1's gouraud *adds* to a texture rather than multiplying it. Dark areas get darker, but texture detail doesn't fade, so textures must be low-contrast. A multiply removes that rule.

**The mechanism.** This replaces gouraud shading, not adds to it:
- A brightness per quad (from the radiance graph and the near light) sets how much of the quad survives the VDP2's colour calculation against the black back screen.
- The back screen isn't one of the regular scroll layers, so the overlay is free.
- This is close to what Sega suggests for depth fog. Here it's driven by real light instead of distance.

**This game already uses half of it.** The whole scene is halved by sprite colour calculation at ratio 16/32 against the black back screen (`_set_double` in `saturn/level/main.c`).

**What the VDP2 manual says (checked):**
- **The ratio is chosen through a sprite's colour-calculation bits.** They select one of **8 sprite ratio registers**, each a 5-bit ratio (32 steps, in 1/32s).
  - Sources: VDP2 User's Manual, ch. 9 *Sprite Data* and ch. 12 *Color Calculation*. Mirrored at infochunk.com/saturn/segahtml_en/hard/vdp2/hon/ (p09_10, p09_20, p09_21, p12_10–14).
- **Only palette (colour bank) sprites carry those bits.** How many depends on the sprite type (3, 2, 1 or none); missing bits count as 0, and in some types they share bits with the dot colour.
- **RGB sprites always use register 0**, and the game's current textures are RGB.
- So each quad becomes a colour-bank sprite with its ratio bits set in its colour bank word (the flames already do this, on sprite register 1). That means the brightness is **per quad, flat**, chosen from **8 levels at a time**.
  - Each of the 8 registers can be reset every frame to any of the 32 steps, so the 8 levels can follow what's in view.
  - In sprite types where the ratio bits overlap the dot colour, the texture itself could vary the level per texel. That's an odd corner, possibly useful for baked detail like darkened cracks.
- **VDP1 gouraud doesn't work on palette sprites anyway**, so going this way means dropping gouraud, as intended.

**What that means for the look:**
- **The steps between quads show** unless the quads are small or the light changes slowly across them.
  - Light varies slowly, so 8 well-chosen levels, re-picked each frame for the view, should be enough, but it's the thing to test.
  - A rough form of dither is possible: alternate a quad's level between frames, or between neighbouring quads.
- **Palette textures (4 or 8-bit):** less VRAM than today's 15-bit texels, so there's room for more texture resolution.
- **The flame and other lights** stay unhalved, on a register set to full.

**The alternative to compare against: darkened palette banks.**
- Keep N darkened copies of each palette in CRAM, and let a quad's brightness pick the bank.
- That's also a true multiply, flat per quad, with up to 32 levels instead of 8. It uses no colour calculation, so the VDP2 blend stays free for other things (glass, fog, panels).
- The cost is CRAM: 2048 colours, so for example 64 colours × 32 levels.

**Spike.** Do it on the PC first, as `tools/level/texture_samples.py` does: a lit corridor drawn with (a) today's gouraud, (b) 8 re-picked ratio levels per quad and (c) 32 palette banks per quad, at 0.4 m and 0.8 m quads. No Saturn build is needed to judge the look.
