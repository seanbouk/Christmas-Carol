"""The level's sound bank: footsteps (cut from the BBC library recordings in private/sfx/bbc, which stay
out of git), a hollow layer under them, floorboard squeaks (synthesised), and Scrooge's barks
(docs/audio/barks, tools/audio/barks.json).

    python tools/audio/build_sound.py [preview_dir]

Writes saturn/level/cd/SNDRES.DAT and SOUND.DAT and saturn/level/gen/sound.h. Both files load
into low work RAM after LEVEL.DAT, one after the other into the same place:
  - SNDRES.DAT, the resident bank: signed 8-bit PCM at 22050 Hz, copied into sound RAM at boot (footsteps by
    surface, their hollow layers, squeaks);
  - SOUND.DAT, the barks (they stay): IMA ADPCM (4-bit) at 11025 Hz, decoded by the game into a looping 16-bit buffer in
    sound RAM a little ahead of the play position, so a line can be any length.
With a preview_dir, writes WAVs of each set and a walk-through mock-up for listening.
"""
import json
import os
import sys

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, sosfilt, fftconvolve

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
BBC = os.path.join(ROOT, "private", "sfx", "bbc")
BARKS = os.path.join(ROOT, "docs", "audio", "barks")
CFG = json.load(open(os.path.join(ROOT, "tools", "audio", "barks.json"), encoding="utf-8"))
SR = 22050                 # the resident bank
VSR = 11025                # the barks
SND_LWRAM_OFF = 0x68000    # SOUND.DAT's place in low work RAM (LEVEL.DAT is below it)
SRAM_RES = 0x20000         # the resident bank's place in sound RAM (the voice ring is below it)
RNG = np.random.default_rng(1843)


def load(path, sr):
    import librosa
    y, _ = librosa.load(path, sr=sr, mono=True)
    return y.astype(np.float64)


def hp(y, f, sr=SR):
    return sosfilt(butter(2, f, "highpass", fs=sr, output="sos"), y)


def lp(y, f, sr=SR):
    return sosfilt(butter(2, f, "lowpass", fs=sr, output="sos"), y)


# ---------------------------------------------------------------- footsteps
def steps(path, n, min_gap, length, pre=0.012, skip_start=0.0, want="loud"):
    """the n cleanest single steps of a recording: onsets at least min_gap apart, each cut to
    `length` seconds with a short fade-out; the loudest (nearest the microphone) are kept, in the
    order they were walked, so neighbours alternate feet"""
    import librosa
    y = load(path, SR)
    on = librosa.onset.onset_detect(y=y, sr=SR, units="samples", backtrack=True, delta=0.08)
    env = np.abs(y)
    picked = []
    for o in on:
        if o < skip_start * SR:
            continue
        pk = env[o:o + int(0.06 * SR)].max()
        if picked and o - picked[-1][0] < min_gap * SR:
            if pk > picked[-1][1]:
                picked[-1] = (o, pk)
            continue
        picked.append((o, pk))
    L = int(length * SR)
    good = [(o, pk) for (o, pk) in picked if o - int(pre * SR) >= 0 and o + L < len(y)]
    # nothing else in the window but this step (the next one starts after it)
    good = [g for i, g in enumerate(good) if i + 1 >= len(good) or good[i + 1][0] - g[0] > L * 0.9]
    level = np.array([pk for _, pk in good])
    order = np.argsort(-level)[:n]
    keep = sorted(order)
    out = []
    fade = np.ones(L)
    fl = int(0.08 * SR)
    fade[-fl:] = np.linspace(1, 0, fl) ** 2
    for i in keep:
        o = good[i][0] - int(pre * SR)
        s = hp(y[o:o + L], 60) * fade
        s[: int(0.004 * SR)] *= np.linspace(0, 1, int(0.004 * SR))
        out.append(s)
    return out


def hollow_ir(modes, decay, seconds=0.35):
    """a cavity under boards: a few low modes ringing down"""
    t = np.arange(int(seconds * SR)) / SR
    ir = np.zeros_like(t)
    for f, d in zip(modes, decay):
        ir += np.sin(2 * np.pi * f * t + RNG.uniform(0, 6.28)) * np.exp(-t / d)
    ir[:int(0.003 * SR)] *= np.linspace(0, 1, int(0.003 * SR))
    return ir / np.abs(ir).sum() * 40


def hollow_layer(step_set, ir, lo=70, hi=900, n=3, length=0.26):
    """the ring of the cavity under a step: n of them (the game picks one by the step's index)"""
    out = []
    for s in step_set[:n]:
        h = fftconvolve(s, ir)[: int(length * SR)]
        h = lp(hp(h, lo), hi)
        fl = int(0.06 * SR)
        h[-fl:] *= np.linspace(1, 0, fl)
        out.append(h)
    return out


# ---------------------------------------------------------------- squeaks
def squeak(seed, kind):
    """stick-slip friction (a board on its nail, a tread on its riser): a train of pulses whose rate
    glides and jitters, each exciting the board's resonances. kind 0: a squeak (high, short);
    1: a groan (low, longer)"""
    r = np.random.default_rng(seed)
    dur = r.uniform(0.15, 0.26) if kind == 0 else r.uniform(0.30, 0.45)
    n = int(dur * SR)
    t = np.arange(n) / SR
    f0 = r.uniform(330, 620) if kind == 0 else r.uniform(85, 170)
    glide = r.uniform(-0.35, 0.45)
    f = f0 * (1 + glide * (t / dur) + 0.04 * np.sin(2 * np.pi * r.uniform(5, 11) * t))
    f *= 1 + 0.03 * np.cumsum(r.standard_normal(n)) / np.sqrt(n)
    ph = np.cumsum(f / SR)
    pulses = np.zeros(n)
    idx = np.nonzero(np.diff(np.floor(ph)) > 0)[0]
    pulses[idx] = r.uniform(0.5, 1.0, len(idx))
    # the grip comes and goes
    env = np.interp(t, np.linspace(0, dur, 7), r.uniform(0.3, 1.0, 7)) * np.minimum(1, t / 0.025) * np.minimum(1, (dur - t) / 0.06)
    pulses *= env
    out = np.zeros(n)
    modes = ([r.uniform(700, 900), r.uniform(1150, 1450), r.uniform(1900, 2400), r.uniform(2800, 3300)] if kind == 0
             else [r.uniform(220, 320), r.uniform(420, 560), r.uniform(700, 900), r.uniform(1200, 1500)])
    from scipy.signal import lfilter
    for i, fm in enumerate(modes):
        q = r.uniform(18, 40)
        w = 2 * np.pi * fm / SR
        rr = np.exp(-w / (2 * q))
        out += lfilter([1 - rr], [1, -2 * rr * np.cos(w), rr * rr], pulses) * (0.8 ** i)
    out = hp(out, 120)
    pad = np.zeros(int(0.01 * SR))
    return np.concatenate([pad, out])


# ---------------------------------------------------------------- IMA ADPCM
IMA_STEP = [7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66, 73, 80, 88,
            97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658,
            724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327, 3660,
            4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899, 15289, 16818,
            18500, 20350, 22385, 24623, 27086, 29794, 32767]
IMA_IDX = [-1, -1, -1, -1, 2, 4, 6, 8]


def ima_encode(x):
    """16-bit samples -> 4-bit codes, two a byte (the first in the high nibble); the decoder starts
    at predictor 0, index 0 (the game's sound.c mirrors this exactly)"""
    pred, idx = 0, 0
    codes = []
    for s in x:
        step = IMA_STEP[idx]
        d = int(s) - pred
        c = 0
        if d < 0:
            c = 8
            d = -d
        diff = step >> 3
        if d >= step:
            c |= 4; d -= step; diff += step
        if d >= step >> 1:
            c |= 2; d -= step >> 1; diff += step >> 1
        if d >= step >> 2:
            c |= 1; diff += step >> 2
        pred = pred - diff if c & 8 else pred + diff
        pred = max(-32768, min(32767, pred))
        idx = max(0, min(88, idx + IMA_IDX[c & 7]))
        codes.append(c)
    if len(codes) % 2:
        codes.append(0)
    return bytes((codes[i] << 4) | codes[i + 1] for i in range(0, len(codes), 2))


def ima_decode(b, n):
    pred, idx = 0, 0
    out = np.zeros(n, np.int16)
    for i in range(n):
        c = (b[i >> 1] >> 4) if i % 2 == 0 else (b[i >> 1] & 15)
        step = IMA_STEP[idx]
        diff = step >> 3
        if c & 4: diff += step
        if c & 2: diff += step >> 1
        if c & 1: diff += step >> 2
        pred = pred - diff if c & 8 else pred + diff
        pred = max(-32768, min(32767, pred))
        idx = max(0, min(88, idx + IMA_IDX[c & 7]))
        out[i] = pred
    return out


def bark(path):
    """a line, mono at 11025 Hz: silence trimmed (40 ms kept each end), levelled to the same loudness
    (speech RMS), peaks kept under full scale"""
    y = load(path, VSR)
    y = hp(y, 90, VSR)
    a = np.abs(y)
    thr = a.max() * 10 ** (-38 / 20)
    on = np.nonzero(a > thr)[0]
    k = int(0.04 * VSR)
    y = y[max(0, on[0] - k): on[-1] + k]
    loud = y[np.abs(y) > a.max() * 0.05]
    y = y * (0.16 / np.sqrt(np.mean(loud ** 2)))
    y = np.tanh(y * 1.2) / np.tanh(1.2)            # soft limit, no clipping
    y[:k // 2] *= np.linspace(0, 1, k // 2)
    y[len(y) - k // 2:] *= np.linspace(1, 0, k // 2)
    return np.clip(np.round(y * 32767 * 0.95), -32768, 32767).astype(np.int16)


# ---------------------------------------------------------------- build
def main():
    preview = sys.argv[1] if len(sys.argv) > 1 else None
    f = lambda n: os.path.join(BBC, n)
    sets = {}
    sets["stone"] = steps(f("56-01 stone walking 1 man.mp3"), 6, 0.45, 0.34)
    sets["board"] = steps(f("55-82 wood dead walking 1 man.mp3"), 6, 0.40, 0.30)
    up = steps(f("56-28 wooden stairs up 1 man.mp3"), 4, 0.55, 0.38) + steps(f("56-30 wooden stairs up 1 man.mp3"), 2, 0.55, 0.38)
    sets["stair_up"] = up[:6]
    sets["stair_down"] = steps(f("56-43 wooden stairs down 1 man.mp3"), 6, 0.28, 0.30)
    # each step to the same peak (the game sets loudness, with a little variety of its own)
    for k, v in sets.items():
        sets[k] = [s / np.abs(s).max() * 0.95 for s in v]
    floor_ir = hollow_ir([92, 141, 207, 288, 410], [0.055, 0.045, 0.035, 0.028, 0.02])
    stair_ir = hollow_ir([118, 176, 243, 331, 455, 610], [0.16, 0.12, 0.09, 0.07, 0.05, 0.04], 0.5)
    sets["hollow_board"] = hollow_layer(sets["board"], floor_ir)
    sets["hollow_up"] = hollow_layer(sets["stair_up"], stair_ir, 80, 1200, 3, 0.36)
    sets["hollow_down"] = hollow_layer(sets["stair_down"], stair_ir, 80, 1200, 3, 0.36)
    for k in ("hollow_board", "hollow_up", "hollow_down"):
        m = max(np.abs(s).max() for s in sets[k])
        sets[k] = [s / m * 0.95 for s in sets[k]]
    sets["squeak"] = [squeak(100 + i, 0) for i in range(5)] + [squeak(200 + i, 1) for i in range(3)]
    sets["squeak"] = [s / np.abs(s).max() * 0.95 for s in sets["squeak"]]

    order = ["stone", "board", "stair_up", "stair_down", "hollow_board", "hollow_up", "hollow_down", "squeak"]
    res = bytearray()
    table = []
    first = {}
    for k in order:
        first[k] = len(table)
        for s in sets[k]:
            pcm = np.clip(np.round(s * 127), -128, 127).astype(np.int8).tobytes()
            while len(res) % 2:
                res.append(0)
            table.append((len(res), len(pcm)))
            res += pcm
    while len(res) % 16:
        res.append(0)
    assert len(res) <= 0x80000 - SRAM_RES - 0x10000, "the resident bank leaves room for a reverb ring"

    # barks: auto lines, then each look line's takes
    bark_ids = [b["id"] for b in CFG["auto"]] + [f"{l['id']}_{k}" for l in CFG["look"] for k in range(len(l["texts"]))]
    btab, bdat = [], bytearray()
    for bid in bark_ids:
        x = bark(os.path.join(BARKS, bid + ".mp3"))
        a = ima_encode(x)
        btab.append((len(bdat), len(x)))
        bdat += a
        while len(bdat) % 4:
            bdat.append(0)
    dat = bytes(bdat)
    cd = os.path.join(ROOT, "saturn", "level", "cd")
    open(os.path.join(cd, "SNDRES.DAT"), "wb").write(bytes(res))
    open(os.path.join(cd, "SOUND.DAT"), "wb").write(dat)

    # header
    q = lambda v: round(v * 1024)
    L = ["/* generated by tools/audio/build_sound.py: the level's sound bank (cd/SOUND.DAT) */",
         "#ifndef SOUND_DATA_H", "#define SOUND_DATA_H",
         f"#define SND_DAT_SIZE {len(dat)}", f"#define SND_LWRAM_OFF 0x{SND_LWRAM_OFF:X}",
         f"#define SND_RES_SIZE {len(res)}", f"#define SND_SRAM_RES 0x{SRAM_RES:X}",
         f"#define SND_NSMP {len(table)}", f"#define SND_NBARK {len(btab)}"]
    for k in order:
        L.append(f"#define SND_{k.upper()} {first[k]}")
        L.append(f"#define SND_{k.upper()}_N {len(sets[k])}")
    L.append("/* resident samples: byte offset in the bank (and in sound RAM from SND_SRAM_RES), length (8-bit, 22050 Hz) */")
    L.append("static const uint32_t snd_smp[SND_NSMP][2] = { " + ", ".join(f"{{ {o}, {n} }}" for o, n in table) + " };")
    L.append("/* barks: byte offset in SOUND.DAT, samples (IMA ADPCM, 11025 Hz) */")
    L.append("static const uint32_t snd_bark[SND_NBARK][2] = { " + ", ".join(f"{{ {o}, {n} }}" for o, n in btab) + " };")
    L.append("enum { " + ", ".join(f"BARK_{b.upper()} = {i}" for i, b in enumerate(bark_ids)) + " };")
    # automatic barks: kind (0 start, 1 walked, 2 box, 3 room, 4 all three rooms seen, 5 sit), box in game
    # coordinates (Q10: x, y up, z = -map y; min, max), room
    kinds = {"start": 0, "walked": 1, "box": 2, "room": 3, "rooms_seen": 4, "sit": 5}
    L.append("typedef struct { uint8_t bark, kind, room; int32_t v; int16_t lo[3], hi[3]; } snd_auto_t;")
    rows = []
    for i, a in enumerate(CFG["auto"]):
        b = a.get("box", [0, 0, 0, 0, 0, 0])
        lo = (q(b[0]), q(b[2]), q(-b[4]))
        hi = (q(b[3]), q(b[5]), q(-b[1]))
        rows.append(f"    {{ {i}, {kinds[a['when']]}, {a.get('room', 255)}, {q(a.get('metres', 0))}, "
                    f"{{ {lo[0]}, {lo[1]}, {lo[2]} }}, {{ {hi[0]}, {hi[1]}, {hi[2]} }} }},  /* {a['id']} */")
    L.append(f"#define SND_NAUTO {len(rows)}")
    L.append("static const snd_auto_t snd_auto[SND_NAUTO] = {")
    L += rows
    L.append("};")
    # look lines: their first take (the muttered one) and the number of takes
    look_first, n = [], len(CFG["auto"])
    for l in CFG["look"]:
        look_first.append((n, len(l["texts"])))
        n += len(l["texts"])
    L.append(f"#define SND_NLOOK {len(look_first)}")
    L.append("static const uint8_t snd_look[SND_NLOOK][2] = { " + ", ".join(f"{{ {a}, {b} }}" for a, b in look_first) + " };")
    # rooms' insides (map metres -> Q10 game x, z): how far you are from a wall (floorboards ring
    # hollow out in the open, dull by a wall); board direction; doorways (worn, squeakier boards)
    ROOMS_IN = [(0.225, 0.225, 2.925, 4.825), (0.225, 4.975, 3.925, 10.375), (0.225, 4.975, 3.925, 10.375),
                (0.225, 4.975, 3.925, 10.375), (0.225, 2.975, 2.325, 4.825), (0.225, 0.225, 2.325, 2.825),
                (2.475, 0.225, 7.775, 4.825), (4.075, 4.975, 7.775, 10.375)]
    L.append("static const int16_t snd_room_in[8][4] = { " + ", ".join(
        f"{{ {q(x0)}, {q(-y1)}, {q(x1)}, {q(-y0)} }}" for (x0, y0, x1, y1) in ROOMS_IN) + " };   /* x0, z0, x1, z1 */")
    DOORS = [(1.6, 4.9, 0.0), (1.1, 4.9, 3.3), (1.1, 2.9, 3.3), (2.4, 3.85, 3.3), (5.85, 4.9, 3.3),
             (1.22, 0.4, 0.0), (2.6, 2.3, 0.0)]
    L.append(f"#define SND_NDOOR {len(DOORS)}")
    L.append("static const int16_t snd_door[SND_NDOOR][3] = { " + ", ".join(
        f"{{ {q(x)}, {q(z)}, {q(-y)} }}" for (x, y, z) in DOORS) + " };")
    # volume (Q8, 0..256) -> SCSP total level (attenuation, 0.375 dB a step; 255 = silent)
    tl = [255] + [min(255, round(-20 * np.log10(v / 256) / 0.375)) for v in range(1, 257)]
    L.append("static const uint8_t snd_tl[257] = { " + ", ".join(map(str, tl)) + " };")
    L.append("#endif")
    out = os.path.join(ROOT, "saturn", "level", "gen", "sound.h")
    open(out, "w", newline="\n").write("\n".join(L) + "\n")
    print(f"sound: resident {len(res) // 1024} KiB ({len(table)} samples), barks {len(bdat) // 1024} KiB "
          f"({len(btab)} lines, {sum(n for _, n in btab) / VSR:.0f} s); SOUND.DAT {len(dat) // 1024} KiB -> {out}")
    assert SND_LWRAM_OFF + len(dat) <= 0x100000, f"SOUND.DAT does not fit in low work RAM ({len(dat)})"

    if preview:
        os.makedirs(preview, exist_ok=True)
        for k in order:
            gap = np.zeros(int(0.25 * SR))
            y = np.concatenate([np.concatenate([s, gap]) for s in sets[k]])
            wavfile.write(os.path.join(preview, k + ".wav"), SR, (y * 32767 * 0.9).astype(np.int16))
        # a walk: stone, then boards mid-room with hollow, then up the stairs with a squeak
        walk = np.zeros(int(18 * SR))
        t = 0.3
        for i in range(6):
            s = sets["stone"][i % 6]
            o = int(t * SR); walk[o:o + len(s)] += s * 0.6; t += 0.7
        for i in range(8):
            s, h = sets["board"][i % 6], sets["hollow_board"][i % 3]
            o = int(t * SR); walk[o:o + len(s)] += s * 0.55; walk[o:o + len(h)] += h * 0.25 * (i / 7)
            if i == 4:
                q_ = sets["squeak"][1]; o2 = o + int(0.07 * SR); walk[o2:o2 + len(q_)] += q_ * 0.3
            t += 0.62
        for i in range(8):
            s, h = sets["stair_up"][i % 6], sets["hollow_up"][i % 3]
            o = int(t * SR); walk[o:o + len(s)] += s * 0.6; walk[o:o + len(h)] += h * 0.3
            if i in (2, 5):
                q_ = sets["squeak"][5 + i % 3]; o2 = o + int(0.09 * SR); walk[o2:o2 + len(q_)] += q_ * 0.3
            t += 0.8
        walk = walk / np.abs(walk).max() * 0.9
        wavfile.write(os.path.join(preview, "walk_mockup.wav"), SR, (walk * 32767).astype(np.int16))
        for bid, (o, n) in zip(bark_ids[:3], btab[:3]):
            x = ima_decode(dat[o:o + (n + 1) // 2], n)
            wavfile.write(os.path.join(preview, f"bark_{bid}_adpcm.wav"), VSR, x)
        print("previews ->", preview)


if __name__ == "__main__":
    main()
