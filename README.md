# A Christmas Carol: Sega Saturn

A small Saturn homebrew Christmas card. Scrooge comes home, climbs the stairs by candlelight, stirs the fire, and meets Marley's ghost. It's first person and should run on real hardware.

The point of the tech is **soft, bouncing light done entirely with VDP1 per-vertex gouraud**:

- The static scene has a simplified **lighting model**: quad patches that receive light, grouped into coarse clusters that send it. The patch-to-cluster transfer weights (form factors) are **baked offline**.
- **Master SH-2:** each frame, direct light from the live lights (candle, flickering fire, bobbing ghost) to the visual vertices, then turning light values into gouraud offsets.
- **Slave SH-2:** propagates bounce light through the baked links whenever it can (`src/lighting/`). Bounce light changes slowly, so it doesn't need to keep pace with the frame rate.

## Layout

| Path | What |
|---|---|
| `src/lighting/` | Fixed-point propagation core (portable C, no floats). Built for the PC prototype now and for the slave SH-2 later. |
| `tools/lightproto/` | PC prototype: test scene, offline bake, VDP1-style preview renderer. |
| `data/` | Bake output (generated, not committed). |
| `out/` | Prototype renders (generated). |

## Lighting prototype

Needs Python 3 with numpy and Pillow, and `gcc` (clang works) on PATH.

```
python tools/lightproto/bake.py    # -> data/room_light.npz
python tools/lightproto/run.py     # -> out/*.png, out/*.gif
```

## Saturn build

Toolchain: SH-2 GCC 14 built with [libyaul-build-scripts](https://github.com/yaul-org/libyaul-build-scripts) and [libyaul](https://github.com/yaul-org/libyaul), all inside WSL (Ubuntu). `~/.yaul.env` points at `~/x-tools/sh2eb-elf`.

```
python tools/lightproto/export_c.py                         # baked data -> saturn/lightdemo/gen/
wsl -- bash saturn/build.sh lightdemo                       # -> build/saturn/lightdemo.iso/.cue
wsl -- bash saturn/shots.sh build/saturn/lightdemo.cue out/shots   # headless Yabause screenshots
```

`saturn/lightdemo` shows the room's floor from above as VDP1 gouraud quads, one per lighting patch. The slave runs `lt_sweep()` on the full room data non-stop. A candle switches on and off every 4 s (or on the A button), and the screen shows the slave's sweep rate.

For accurate testing use Mednafen (needs a Saturn BIOS dumped from your own console, e.g. `mpr-17933.bin` in its `firmware/` folder; never commit it) or real hardware. Yabause's built-in BIOS emulation is only a smoke test.

## What the prototype established

- **Cost:** about 890 patches, 160 clusters and 39k links make up ~180 KiB of baked data. Running unoptimised, the slave manages **~19 sweeps/s in Mednafen** (fairly accurate, with a real BIOS) and ~23 in Yabause. Still to confirm on hardware. That's already plenty, and the inner loop hasn't been optimised at all yet (8-bit cluster indices, unrolling, data placement).
- **VDP1 gouraud adds, it doesn't multiply.** A naive offset (`16 × light`) crushes everything dark to black. Two rules make it work:
  1. **Mean-aware offsets:** per vertex, `offset = mean_texel × (light − 1)`, where the mean comes from that polygon's texture. The add then equals a multiply at the texture's average colour.
  2. **Texture averages ≤ 16 (out of 31):** an offset can only darken by 16 steps, so anything brighter can never reach black.
- **Remaining limit:** texture *detail* doesn't fade in darkness the way it would with a true multiply, so keep textures low-contrast.
