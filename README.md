# A Christmas Carol: Sega Saturn

A small Saturn homebrew Christmas card. Scrooge comes home, climbs the stairs by candlelight, stirs the fire, and meets Marley's ghost. It's first person and runs on real hardware.

The point of the tech is **soft, bouncing light done entirely with VDP1 per-vertex gouraud**:

- **Baked light transfer:** the house has a simplified lighting model, with patches that receive light and coarse clusters that send it. How much light gets from each cluster to each patch (the form factors) is **baked offline**.
- **Master SH-2:** each frame, direct light from the live lights (the candle you carry, the flickering fire, Marley) to the vertices in view. Candle shadows come from baked visibility, and the light values become gouraud offsets.
- **Slave SH-2:** draws its share of the faces, then spends whatever time it has left passing light through the baked links. Each pass is one more bounce.

How it works, what it cost, and how to reuse it: **[docs/lighting/README.md](docs/lighting/README.md)**. Ideas for future games built on it: **[docs/lighting/ideas.md](docs/lighting/ideas.md)**.

## Playing it

- **In a browser:** the itch.io page (below), or `python tools/web/serve.py` locally.
- **Emulators:** `build/saturn/level.cue`. Mednafen is the accurate one; it needs a Saturn BIOS dumped from your own console, e.g. `mpr-17933.bin` in its `firmware/` folder, and the BIOS must never be committed. Double-clicking `build/saturn/level.bat` opens the disc in Mednafen. Yabause's built-in BIOS emulation is only a smoke test.
- **Real Saturn:** `build/saturn/sat/level.bin` and its `.cue` (raw 2352-byte sectors) for a Satiator or other optical drive emulator.

| Pad | |
|---|---|
| D-pad | walk and turn (seated: look up and down) |
| L / R | step sideways |
| A | sit, stand, look (hold) |
| B | push the candle forward; light things |
| C | raise the candle |
| Y | wave the candle |
| Z | hold the candle out to the side; snuff it |
| START | start |

## Building

Toolchain: SH-2 GCC 14 built with [libyaul-build-scripts](https://github.com/yaul-org/libyaul-build-scripts) and [libyaul](https://github.com/yaul-org/libyaul), all inside WSL (Ubuntu 24.04). `~/.yaul.env` points at `~/x-tools/sh2eb-elf`. The PC side needs Python 3 (numpy, Pillow) and Blender 5.2.

```
wsl -d Ubuntu-24.04 -- bash saturn/build.sh level    # -> build/saturn/level.iso/.cue, build/saturn/sat/level.bin/.cue
```

`build.sh` only compiles. It uses the generated data in `saturn/level/gen/` and `saturn/level/cd/`, which is git-ignored. Regenerate that when its inputs change:

| What changed | Run |
|---|---|
| The map or the walk mesh | `sh tools/level/run.sh` (walk mesh, once), then `sh tools/level/run_level.sh`: faces, visibility, the bounce bake, the arm, prompts, flames, level data, and the build |
| The map's model, textures or props | `python tools/map/make_textures.py`, `python tools/map/make_props.py`, Blender `tools/map/build_map.py` (see [docs/map](docs/map/README.md)), then `run_level.sh` |
| The arm, the prompts, the flames | `tools/level/arm_model.py`, `prompts.py`, `flames.py` |
| The logo and title | `python tools/front/build_front.py` ([docs/front](docs/front/README.md)) |
| Sound | `python tools/audio/build_sound.py` |

**Sound needs recordings that aren't in the repo.** The footsteps are cut from the BBC sound effects library, which can't be redistributed. They live in git-ignored `private/sfx/bbc`, and the built `.DAT`s are git-ignored too.

**Testing:**
- `saturn/bench.sh level <tag> [-D...]` builds a test copy, boots it headless in Mednafen and saves a screenshot to `build/bench/<tag>.png`. Useful defines:
  - `HOLD_WP`, `HOLD_YAW`, `HOLD_FWD` and `HOLD_PITCH` freeze the camera.
  - `NO_HUD` hides the debug line.
  - `BOUNCE_GAIN=0` turns the bounce off.
  - For showing how it works:
    - `TEST_FLAT` gives the textures unlit, and `TEST_NO_HALF` skips the VDP2 halving.
    - `TEST_NO_SHADOW` lights the candle unshadowed, `TEST_NO_DIRECT` shows the candle by its bounce alone, and `TEST_SWEEPS=n` holds the bounce after n sweeps.
    - `TEST_TINT=1..5` colours each quad by its CPU, the quad itself, its patch, its cluster or its depth.
    - `TEST_NO_PROMPT` hides the prompts, and `TEST_NO_TEXT` hides PRESS START, for clean shots.
- `saturn/survey.sh` times the whole route: survey and bench builds walk it by themselves when nobody touches the pad, and START goes back to it (`AUTO_WALK`; the game itself just starts inside the front door).
- After any test build, rebuild the normal disc.

## In a browser (the itch.io page)

`tools/web/` is the game's itch.io page: the disc runs in [EmulatorJS](https://emulatorjs.org/) on a PVM, with the controls traced from the pad to the keys.
- EmulatorJS's Yabause core needs no BIOS.
- The page has a CRT filter toggle: soft scanlines, a little horizontal blur and bloom.
- The page maps the keyboard itself, two keys to every pad button:
  - The d-pad is on WASD or the arrows.
  - The face and shoulder buttons are on the numpad or the keys around J K L, each laid out as the pad: A B C on 1 2 3 / J K L, Y Z a row up, L R a row up again.
- EmulatorJS's own Saturn button labels are wrong: the page maps by the RetroPad slots the Yabause core actually reads (see `SAT` in `index.html`).
- The Disc button downloads `christmas-carol-saturn.zip`: the iso/cue for emulators, the bin/cue for real Saturns, and a readme.

```
python tools/web/serve.py          # build/web, served on http://127.0.0.1:8765
python tools/web/serve.py --zip    # ... and build/web-itch/christmas-carol-itch.zip to upload
```

The pad photo is Evan-Amos's (public domain, Wikimedia Commons).

## Layout

| Path | What |
|---|---|
| `saturn/level/` | The game: `main.c` (frame, lighting, sorting, interactions), `front.c` (logo and title), `audio.c`. Generated data in `gen/` and `cd/`. |
| `src/lighting/` | The bounce core: portable fixed-point C, no floats. |
| `tools/level/` | The level pipeline: Blender export, walk mesh, visibility and bounce bakes, level data, the arm, flames, prompts. |
| `tools/map/`, `docs/map/` | The reference map of Scrooge's house (Blender), its textures and props. |
| `tools/front/`, `docs/front/` | The logo and title. |
| `tools/audio/`, `docs/audio/` | The sound bank, Marley's lines and reverb, the music box carol. |
| `tools/web/` | The itch.io page. |
| `tools/lightproto/`, `saturn/lightdemo/`, `saturn/room/` | The first prototypes (below). |
| `docs/lighting/` | How the lighting works, and ideas for what's next. |
| `docs/notes/` | The plan, rules, to-dos and design notes from the build. |
| `docs/research/`, `docs/concept/`, `docs/experiments/` | Research on the house, the first concept model, the walk-mesh and adaptive-quad experiments. |

## The prototypes

Before the house, the lighting was proved in one room:

- **`tools/lightproto/`:** the PC prototype. A test room, the offline bake (numpy) and a VDP1-style preview renderer.

  ```
  python tools/lightproto/bake.py    # -> data/room_light.npz
  python tools/lightproto/run.py     # -> out/*.png, out/*.gif
  ```
- **`saturn/lightdemo`:** the room's floor from above as gouraud quads, with the slave sweeping non-stop.
  - Build: `python tools/lightproto/export_c.py`, then `build.sh lightdemo`.
- **`saturn/room`:** the first first-person room, walking with the candle at 30 fps.
  - Build: `bake.py`, `export_room.py`, then `build.sh room`.

What they established (about 890 patches, 160 clusters and 39k links ran at ~19 sweeps/s; the rules for making additive gouraud look like light; the SH-2 shift rule) is written up in [docs/lighting/README.md](docs/lighting/README.md).
