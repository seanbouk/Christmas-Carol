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

`saturn/room` is the first-person room: walk around carrying the candle, at 30 fps in Mednafen. Quad sizes and edge loops live in `tools/lightproto/split.json` (default 0.8 m), so re-splitting the map is a config change plus a rebuild. Every quad gets its own texture, baked from the procedural materials.

```
python tools/lightproto/bake.py
python tools/lightproto/export_room.py      # geometry, links, candle visibility grid, quad textures -> saturn/room/gen/
wsl -- bash saturn/build.sh room
```

Controls: D-pad up/down to walk, left/right to turn, L/R to strafe. With no input it walks a loop by itself; START goes back to that demo walk, or toggles the HUD while it's running. The HUD shows fps, bounce sweeps/s, quads drawn and per-stage master timings.

How a frame works:
- The master lights only vertices of quads that survive near-plane and screen culling. It refreshes the slave's per-patch candle light a quarter of the vertices at a time, since the slave only sweeps ~15–20×/s.
- Candle shadows come from a baked visibility grid: 21×19 candle positions at hand height, 2 bits per vertex, blended bilinearly.
- The slave sweeps the bounce light, then averages it onto vertices for the master.
- **SH-2 performance rule:** there's no barrel shifter, so signed `>> n` turns into a slow helper call. Hot code uses only unsigned shifts, signed `>> 16`, and the high word of 32×32→64 multiplies. That took the frame from 12 to 30 fps.
- Gouraud tables are written directly after `vdp1_sync_wait()`, alternating between two VRAM halves. Queuing them on the DMA queue let the VDP1 draw with stale tables.

For accurate testing use Mednafen (needs a Saturn BIOS dumped from your own console, e.g. `mpr-17933.bin` in its `firmware/` folder; never commit it) or real hardware. Yabause's built-in BIOS emulation is only a smoke test.

## What the prototype established

- **Cost:** about 890 patches, 160 clusters and 39k links make up ~180 KiB of baked data. Running unoptimised, the slave manages **~19 sweeps/s in Mednafen** (fairly accurate, with a real BIOS) and ~23 in Yabause. Still to confirm on hardware. That's already plenty, and the inner loop hasn't been optimised at all yet (8-bit cluster indices, unrolling, data placement).
- **VDP1 gouraud adds, it doesn't multiply.** A naive offset (`16 × light`) crushes everything dark to black. Two rules make it work:
  1. **Mean-aware offsets:** per vertex, `offset = mean_texel × (light − 1)`, where the mean comes from that polygon's texture. The add then equals a multiply at the texture's average colour.
  2. **Texture averages ≤ 16 (out of 31):** an offset can only darken by 16 steps, so anything brighter can never reach black.
- **Remaining limit:** texture *detail* doesn't fade in darkness the way it would with a true multiply, so keep textures low-contrast.

## In a browser (the itch.io page)

`tools/web/` is the game's itch.io page: the disc in [EmulatorJS](https://emulatorjs.org/) (its Yabause core needs no BIOS) on a PVM, with the controls traced from the pad to the keys. The page maps the keyboard itself, two keys to every pad button (WASD or the arrows; the numpad or the keys around J K L, each laid out as the pad: A B C on 1 2 3 / J K L, Y Z a row up, L R a row up again).

```
python tools/web/serve.py          # build/web, served on http://127.0.0.1:8765
python tools/web/serve.py --zip    # ... and build/web-itch/christmas-carol-itch.zip to upload
```

The pad photo is Evan-Amos's (public domain, Wikimedia Commons).
