# Audio

## How it works (2026-12-14)

- **No sound driver.** The SH-2 drives the SCSP directly: `saturn/level/audio.c`. The 68000 is halted at boot. Everything is one-shot samples plus one streamed voice. The usual alternative is a driver on the 68000 (SGL's, or a homebrew one), with the SH-2 sending it commands; it would free a little SH-2 time (the ADPCM decode) but adds a second program and a command protocol. With a handful of register writes a frame, direct is simpler for now.
- **The DSP is stopped at boot** (`audio_hw_init`). Halting the 68000 leaves the effects DSP running the BIOS's program (the boot jingle's reverb), which kept writing its echo ring over sound RAM 0x30000–0x3FFFF. Every board and stairs-up sample stored there came out as a held level with a high whine on it (found 2026-12-14). Its ring now sits idle at 0x78000.
- **Sound RAM (512 KiB):**
  - 0x00000–0x1FFFF: the voice ring. 64 K samples at 11025 Hz, 16-bit, played on a loop by slot 0.
  - 0x20000–: the resident bank, 262 KiB of signed 8-bit at 22050 Hz (footsteps, creaks). Each sample is followed by 64 zeros; a slot plays its sample once, then loops on the zeros.
  - 0x78000–0x7BFFF: the DSP's ring (idle). The top 64 KiB is kept free for reverb.
- **Lines stream from the disc** (2026-12-15). They're IMA ADPCM, 4-bit at 11025 Hz (5.5 KB a second), in `cd/SOUND.DAT`, each starting on a sector. Nothing of them is held in memory between lines, so there's no limit on how many: Marley's scene (about 8 minutes) fits as easily as a bark.
  - When a line is asked for, the CD block reads its sectors (partition 0, as `cd_block_sectors_read` uses it) into low work RAM at 0x68000, up to four sectors a frame without waiting. The drive gives about 27 times what a line needs.
  - It starts once 1.5 s of it is in (or all of it), and is decoded into the ring about 0.5 s ahead of where it's playing, never past what's arrived.
  - Measured in Mednafen: a line plays 0.25 s after it's asked for (the 40 ms of breath trimmed in front of it included), whole, every quarter-second matching the source.
  - A new line replaces the one being spoken, but waits for the old one's read to finish (a fraction of a second at most), so none of the old line's sectors can land in it.
  - The longest line must fit in low work RAM above 0x68000 (608 KiB, about 110 s); `build_sound.py` checks.
  - Not yet handled: on real hardware the drive spins down after a few idle minutes, and the first line after that would wait about a second for it to spin up. The emulator doesn't show it.
- **Effects** use slots 1–23, round robin; the oldest is taken when all are busy. Delays are counted in vblanks: creaks come a beat after the step, as the weight goes on.
- **Build:** `python tools/audio/build_sound.py [preview_dir]` writes `cd/SNDRES.DAT`, `cd/SOUND.DAT` and `gen/sound.h`. `python tools/level/prompts.py` adds the "Look" prompts from `tools/audio/barks.json`.
- **Sources:**
  - Footsteps come from the BBC Sound Effects Library (the company's licence, on the shared Drive): volumes 55 and 56, cut into single steps.
  - The raw files live in `private/sfx/bbc` and aren't committed (this repo is public). Neither are the built `.DAT`s.
  - Creaks are real recordings from Freesound, all CC0 (listed in `build_sound.py` CREAKS), in `private/sfx/fs`.
  - Nothing is synthesised any more. A synthetic hollow layer under boards and treads rang like a xylophone, and synthetic squeaks sounded wrong; both went on 2026-12-14.
- **Test:**
  - `wsl -d Ubuntu-24.04 -- bash saturn/sndrec.sh level TAG SECONDS [cflags]` records Mednafen's output to `build/bench/TAG.wav`. Boot takes about 15 s of it.
  - `-DTEST_SND` plays a step hard left, one hard right, one centred, then a long line.
  - Pan was checked this way: −15 gives the left channel only, +15 the right only.
  - `-DTEST_SND_RUN=N` (with `-DHOLD_WP=3 -DHOLD_YAW=0`) plays a run of one set through every slot: 0/1 stone (fixed or varied pitch), 2 creaks, 3/4 stairs up (loud, quiet), 5 stairs down, 6 boards. That's how the DSP bug was found: look for a tone at half the sample rate (about 11 kHz) and a DC level between steps.

## Footsteps

- **Stride:** a step every 0.56 m on the flat, one a tread (0.26 m) on the stairs. Each foot has its own recordings, one pan step (3 dB) to its side: the feet are close together, below the ears.
- **Surface** comes from where you are:
  - stone on the ground floor (hall and stair hall);
  - wooden treads on any sloped walk polygon, with separate recordings for going up and going down;
  - boards everywhere else upstairs, landings included.
- **Hollow:** the stairs are recorded on real wooden stairs, hollower than the dead-room boards. On boards, out in the room they play up to 5% lower and a little louder than by a wall (1.2 m out is the most), where they sit on it.
- **Creaks:**
  - Each board is 0.15 × 2.4 m with staggered joints, and gets a hash from its position. Each tread gets a hash from its height.
  - The hash decides whether it creaks, which of the 8 creaks it gets, and its pitch (within 6%), so the same boards always creak the same way.
  - About 4% of boards in the open creak, rising to about 35% within a metre of a doorway, and a quarter of the treads.

## Barks

`tools/audio/barks.json`, voiced by `fal_tts.py` with voice `6qeNQsdtB4bQfCycAs6Z`.

- **The voice:** this is a re-design seeded from `scrooge_2`'s take. fal saves only the first preview of a design, so `scrooge_2` itself can't be reused. This one is saved, so every new line uses it: the voice won't change again.
- **Automatic lines** play once each, queued if he's still talking:
  - "Pooh, pooh!" at the start;
  - "Darkness is cheap" after 1.5 m;
  - the hearse at the foot of the stairs;
  - "...Pooh" on the half-landing;
  - "Before I shut that door" on the first-floor landing;
  - "Humbug!" at the holes in the upper flight;
  - the room names in the sitting-room, bedroom and lumber-room;
  - "All as they should be" once all three have been named;
  - the low fire when he lights it.
- **Reactions:** snuffing the candle and relighting it each get a line the first time and the second ("There. No sense burning it for nothing" / "Darker. And cheaper."; "Tallow costs money. Oil costs more." / "Every light in this house costs money."), then nothing. They don't cut into a line.
- **Look (A):** the office plate, the front-door key, the hall lamp by the front door, his hat and the rotten stair. The first press gives the muttered take, the second the sharp one, then the prompt goes. A Look line cuts off whatever he was saying.
- **Look upstairs** (2026-12-15), from `barks-walkaround.md`. Here the second take often moves on rather than repeating sharper:
  - sitting-room: the gruel (then the spoon), the slippers (then nightcap and bed), the writing table (nobody under it; then balancing his books), the sofa, the bell, the Dutch tiles (then Marley's head on every one);
  - bedroom: the bed, the closet, the dressing-gown, the watch, the jug and basin, Belle ("Hm.", and nothing more);
  - lumber-room: the junk (fire-guard, shoes, fish-baskets, washing-stand: one line, from any of them, then "And a poker."), the shutters.
  - Each of these shows only from its own room, so none shows through a wall.
  - The tiles share the fire's spot, so the fire's Light prompt comes first; once it's lit, the tiles take its place. The nightcap has none of its own (it's on the chair, where Sit is); the slippers line names it.
- **Not done:** "Locked. Double-locked." His door stands open in the game, so there's no moment for it yet.

## Front/back and up/down: what the Saturn can do

The SCSP gives each of its 32 voices:
- a level (0.375 dB steps);
- a pan (15 steps of 3 dB on the far side; `audio_play_at` maps the bearing through the constant-power law, so 30 degrees off is 8 dB down on the far side and 90 degrees is one side only);
- a pitch (so Doppler is possible);
- an LFO (tremolo or vibrato);
- a send to its effects DSP. The DSP runs a 128-step program with a delay ring in sound RAM; it's where Saturn games got their reverb, and it can also run filters.

There's **no filter per voice**, so muffling a sound means either the DSP bus or a pre-filtered copy of the sample.

What we could do, roughly in order of value:
**Decided (2026-12-14): reverb for the room you're in, plus stereo pan, is all this demo needs.** Sound always comes from near you, so occlusion and the rest wait for another project.

1. **Reverb per space** (DSP), the biggest gain. The stone hall and stairwell would be long and bright, the rooms short and dead, the lumber-room boxy. It makes every step say where you are, and survives mono.
2. **Occlusion through rooms and floors.** We already have the room/portal graph. A sound in a room you can't see would be quieter, duller (DSP lowpass, or a muffled copy) and wetter. That's how up/down reads: the chain coming up from the cellar thick and boomy through the floor, the bell above thin through the ceiling. No pitch tricks are needed.
3. **Behind you:** slightly quieter and duller than in front. This is a weak cue on its own, but it helps with the other two. Proper front/back cues (HRTF) are out of reach and fall apart on speakers anyway.
4. **Distance:** level falling as 1/d (already in `audio_play_at`), plus a more reverberant mix further away.

## Mono (the PVM)

- **Stereo comes first** (the user's call, 2026-12-14): pans follow the real bearing, hard at the sides, even though a hard-panned sound loses about 9 dB in a mono sum (measured: centred 0.079 per channel, hard-panned 0.057 on one). Never use phase or Haas widening, which cancels in mono.
- **Rely on the mono-safe cues:** reverb, occlusion and level carry space on the PVM.
- **A mono setting** (all pans 0) is cheap to add. We could also follow the Saturn's own stereo/mono setting, if the BIOS keeps it somewhere we can read; not yet checked.
- **Testing:** the emulator's stereo is the reference for now. Every test recording above also gets a mono sum check.
