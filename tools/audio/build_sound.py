"""The level's sound bank: footsteps (cut from the BBC library recordings in private/sfx/bbc, which stay
out of git), floorboard and tread creaks (real recordings: Freesound, CC0, in private/sfx/fs; see
CREAKS), and Scrooge's barks (docs/audio/barks, tools/audio/barks.json). Nothing is synthesised: a
synthetic hollow layer rang like a xylophone, and the synthetic squeaks were the likely high whine (2026-12-14).

    python tools/audio/build_sound.py [preview_dir]

Writes saturn/level/cd/SNDRES.DAT and SOUND.DAT and saturn/level/gen/sound.h:
  - SNDRES.DAT, the resident bank: signed 8-bit PCM at 22050 Hz, loaded through low work RAM (after LEVEL.DAT)
    into sound RAM at boot (footsteps by surface, creaks);
  - SOUND.DAT, the lines: IMA ADPCM (4-bit) at 11025 Hz, each starting on a CD sector. It stays on the disc:
    a line is read when it's spoken into the same place in low work RAM (the longest must fit), and decoded
    from there into a looping 16-bit buffer in sound RAM a little ahead of the play position.
With a preview_dir, writes WAVs of each set and a walk-through mock-up for listening.
"""
import json
import os
import sys

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, sosfilt

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import carol                                    # the ending's music box (tools/audio/carol.py)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
BBC = os.path.join(ROOT, "private", "sfx", "bbc")
BARKS = os.path.join(ROOT, "docs", "audio", "barks")
CFG = json.load(open(os.path.join(ROOT, "tools", "audio", "barks.json"), encoding="utf-8"))
SCENE = json.load(open(os.path.join(ROOT, "tools", "audio", "scene.json"), encoding="utf-8"))
SCENE_DIR = os.path.join(ROOT, "docs", "audio", "scene")
SR = 22050                 # the resident bank
VSR = 11025                # the barks
SND_LWRAM_OFF = 0x68000    # where SNDRES.DAT passes through and the line being spoken is read to (LEVEL.DAT is below it)
SECTOR = 2048              # each line starts on a CD sector of SOUND.DAT
VBUF_BYTES = (0x100000 - SND_LWRAM_OFF - SECTOR) // 2 // SECTOR * SECTOR   # two line buffers, then a sector
SRAM_RES = 0x20000         # the resident bank's place in sound RAM (the voice ring is below it)
SILENT_TAIL = 64           # zero samples after each one: a slot left playing past its sample's end
                           # sang a tone at half its rate (Mednafen, 2026-12-14), so it loops here


def load(path, sr):
    import librosa
    y, _ = librosa.load(path, sr=sr, mono=True)
    return y.astype(np.float64)


def hp(y, f, sr=SR):
    return sosfilt(butter(2, f, "highpass", fs=sr, output="sos"), y)


def lp(y, f, sr=SR):
    return sosfilt(butter(2, f, "lowpass", fs=sr, output="sos"), y)


def loudness(x, sr=SR):
    """RMS over its loudest 50 ms"""
    w = int(0.05 * sr)
    return np.sqrt(np.convolve(x ** 2, np.ones(w) / w, "valid").max())


def level(v):
    """a set of sounds to one loudness (their median), peaks softly limited under full scale"""
    v = [x / np.abs(x).max() for x in v]
    target = np.median([loudness(x) for x in v])
    out = []
    for x in v:
        y = x * (target / loudness(x))
        if np.abs(y).max() > 0.95:                     # only the quiet ones raised that far: limit
            y = np.tanh(y * 1.5) / np.tanh(1.5) * 0.95 / max(1.0, np.abs(np.tanh(y * 1.5) / np.tanh(1.5)).max())
        out.append(y)
    return out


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


# ---------------------------------------------------------------- creaks
FS = os.path.join(ROOT, "private", "sfx", "fs")
# Freesound, all CC0 (checked on each page 2026-12-14), the HQ previews: (sound id, author, title)
CREAKS = [(502504, "Rudmer_Rotteveel", "Wood Creak Single V2"), (502505, "Rudmer_Rotteveel", "Wood Creak Single V1"),
          (502511, "Rudmer_Rotteveel", "Wood Creak Single V3"), (506665, "Rudmer_Rotteveel", "Wood Creak Single V10"),
          (802580, "qubodup", "Creaking Floorboards 08"), (502507, "Rudmer_Rotteveel", "Creaking Wood 4 Steps")]


def creaks(path, most=4, longest=0.70):
    """the creaks in a recording: stretches louder than an eighth of its peak (gaps under 80 ms
    bridged), each from 15 ms before to 120 ms after, at most `longest` seconds, faded out"""
    y = load(path, SR)
    y = lp(hp(y, 140), 7000)
    hop = 128
    env = np.array([np.sqrt(np.mean(y[i:i + 512] ** 2)) for i in range(0, len(y) - 512, hop)])
    on = env > env.max() / 8
    segs, st, gap = [], None, 0
    for i, a in enumerate(on):
        if a:
            if st is None: st = i
            gap = 0
        elif st is not None:
            gap += 1
            if gap * hop > 0.08 * SR:
                segs.append((st, i - gap)); st = None
    if st is not None: segs.append((st, len(on) - 1))
    out = []
    for (a, b) in segs:
        o0 = max(0, a * hop - int(0.015 * SR))
        o1 = min(len(y), min(b * hop + 512 + int(0.12 * SR), o0 + int(longest * SR)))
        if o1 - o0 < int(0.12 * SR):
            continue
        c = y[o0:o1].copy()
        fl = min(int(0.10 * SR), len(c) // 3)
        c[-fl:] *= np.linspace(1, 0, fl) ** 2
        c[:int(0.003 * SR)] *= np.linspace(0, 1, int(0.003 * SR))
        out.append(c)
    out.sort(key=lambda c: -np.abs(c).max())
    return out[:most]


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


def mouth(lid, line):
    """Marley's jaw while he speaks a line: open (1) or shut (0) for each 30th of a second of `line`
    (the processed line as the game plays it), one syllable to an opening. The syllables are found in
    the dry take (docs/audio/scene/<id>.mp3: the reverb smears them): the voice band's level every
    10 ms, its peaks (4 dB above the dips either side, 80 ms apart at least) the syllables' nuclei,
    each held open while within 7 dB of its peak and shut at the dip between two. The dry take is
    found in the line by matching the two envelopes, and the jaw leads the sound by a frame (it opens
    before the voice comes out)."""
    from scipy.signal import find_peaks
    dry = hp(load(os.path.join(SCENE_DIR, lid + ".mp3"), VSR), 90, VSR)
    band = lp(hp(dry, 250, VSR), 2500, VSR)
    hop = VSR // 100
    def env(x):
        e = np.sqrt(np.convolve(x ** 2, np.ones(3 * hop) / (3 * hop), "same")[::hop])
        return e
    ed = env(band)
    el = env(lp(hp(line.astype(np.float64) / 32768, 250, VSR), 2500, VSR))
    # where the dry take sits in the line (the reverb's swell comes first)
    a, b = ed / (ed.max() + 1e-9), el / (el.max() + 1e-9)
    best, lag = -1, 0
    for k in range(0, max(1, len(b) - len(a) + 1)):
        c = float(np.dot(a, b[k:k + len(a)]))
        if c > best:
            best, lag = c, k
    db = 20 * np.log10(ed + 1e-9)
    top = db.max()
    pk, _ = find_peaks(db, prominence=4, distance=8, height=top - 28)
    is_open = np.zeros(len(db), bool)
    for i, p in enumerate(pk):
        lo = pk[i - 1] + int(np.argmin(db[pk[i - 1]:p])) + 1 if i else 0
        hi = p + int(np.argmin(db[p:pk[i + 1]])) if i + 1 < len(pk) else len(db)
        l = p
        while l > lo and db[l - 1] > db[p] - 7:
            l -= 1
        r = p
        while r + 1 < hi and db[r + 1] > db[p] - 7:
            r += 1
        is_open[l:r + 1] = True
        if i:
            is_open[lo - 1] = False                # shut at the dip between syllables
    n = -(-len(line) * 30 // VSR)
    fr = np.zeros(n, bool)
    for f in range(n):
        t0, t1 = f * 100 // 30 - lag + 3, (f + 1) * 100 // 30 - lag + 3     # (+3: a frame's lead)
        seg = is_open[max(0, t0):max(0, min(len(is_open), t1))]
        fr[f] = len(seg) > 0 and seg.mean() >= 0.5
    print(f"  mouth {lid}: dry take {lag / 100:.2f} s in (match {best / (np.linalg.norm(a) * np.linalg.norm(b[lag:lag + len(a)]) + 1e-9):.2f}), "
          f"{len(pk)} syllables")
    return fr


# ---------------------------------------------------------------- the scene's effects
def bell_bang():
    """The disused bell (Freesound 397621, laft2k, CC0: a servant's bell): "it swung so softly in the
    outset that it scarcely made a sound; but soon it rang out loudly, and so did every bell in the
    house" - three soft strikes, then the full ring, the house's other bells joining (the same bell,
    retuned, duller, further off), all cut dead at BELL_CUT, when the orb becomes Marley in the doorway:
    the bang (523783 and the tail of 608070, BennettFilmTeacher, CC0). 22050 Hz, int16."""
    import librosa
    y = load(os.path.join(FS, "397621.mp3"), SR)
    y = y / np.abs(y).max()
    out = np.zeros(int((BELL_CUT + 2.6) * SR))

    def put(x, t, g):
        o = int(t * SR)
        n = min(len(x), len(out) - o)
        out[o:o + n] += x[:n] * g

    on = [0.05, 0.23, 0.37]                                    # its first strikes (onsets)
    for k, (t, g) in enumerate([(0.0, 0.22), (0.55, 0.34), (0.95, 0.5)]):
        a = int(max(0, on[k] - 0.005) * SR)
        x = y[a:a + int(0.6 * SR)].copy()
        x[-int(0.2 * SR):] *= np.linspace(1, 0, int(0.2 * SR))
        put(x, t, g)
    ring = y[int(0.04 * SR):int(1.45 * SR)]
    ring = np.concatenate([ring, ring])                        # rung on, past where the recording stops
    put(ring, 1.2, 1.0)
    for t, f, g, cut in [(1.45, 0.89, 0.42, 3000), (1.62, 1.12, 0.3, 2500), (1.8, 0.8, 0.3, 2000), (1.95, 1.25, 0.22, 1800)]:
        x = librosa.resample(ring, orig_sr=SR, target_sr=int(SR / f))   # played back at f times the pitch
        put(lp(x, cut), t, g)
    c = int(BELL_CUT * SR)
    # louder and louder till they stop (the recording dies away within its loop): ride its level up
    # a ramp, -14 dB at the full ring's start to -8 at the cut (by 50 ms windows, gain at most x4)
    w = int(0.05 * SR)
    a0 = int(1.2 * SR)
    env = np.array([np.sqrt(np.mean(out[i:i + w] ** 2)) + 1e-6 for i in range(a0, c, w)])
    want = 10 ** (np.linspace(-14, -8, len(env)) / 20) * np.abs(out[:c]).max()
    g = np.clip(want / env, 0.5, 4.0)
    g = np.convolve(np.pad(g, 2, mode="edge"), np.ones(5) / 5, "valid")
    gs = np.interp(np.arange(a0, c), np.arange(a0, c, w) + w // 2, g)
    out[a0:c] *= gs
    out[c - int(0.008 * SR):c] *= np.linspace(1, 0, int(0.008 * SR))
    out[c:] = 0
    out[:c] *= 0.9 / np.abs(out[:c]).max()
    b1 = load(os.path.join(FS, "523783.mp3"), SR)
    b2 = load(os.path.join(FS, "608070.mp3"), SR)[: int(2.6 * SR)]
    bang = np.zeros(int(2.6 * SR))
    bang[:len(b1)] += b1 / np.abs(b1).max()
    bang[:len(b2)] += 0.55 * b2 / np.abs(b2).max()
    bang[-int(0.9 * SR):] *= np.linspace(1, 0, int(0.9 * SR)) ** 2
    bang = np.tanh(bang * 1.3)
    bang *= 0.97 / np.abs(bang).max()
    out[c:c + len(bang)] = bang[:len(out) - c]
    return np.clip(np.round(out * 32767), -32768, 32767).astype(np.int16)


SCREAM_SPEED = 0.80        # slower: lower and heavier (an older, bigger man's cry), -3.9 semitones
SCREAM_SWELL = 0.9         # his reverse reverb swells up into it over this long (s)


def scream():
    """Marley's frightful cry: the Wilhelm scream (Freesound 813308, qubodup, CC0, cut from craigsmith's
    CC0 transfer of the original session, S38-01), made big: slowed (lower, manlier), doubled (two
    copies a few cents either side and a few tens of ms late: a chorus of the one voice), a sub layer an
    octave down for weight, then his own reverse reverb (tools/audio/reverse_reverb.py) so it swells up
    out of nothing like his lines and rings on after. Returns (22050 Hz int16, the vblank the cry
    itself starts at: the jaw drops with it)."""
    import subprocess, tempfile, librosa
    y = load(os.path.join(FS, "813308.mp3"), 44100)[: int(1.2 * 44100)]
    y[-int(0.15 * 44100):] *= np.linspace(1, 0, int(0.15 * 44100))
    def speed(x, f):                               # played slower: longer and lower
        return np.interp(np.arange(0, len(x) - 1, f), np.arange(len(x)), x)
    base = speed(y, SCREAM_SPEED)
    n = int(len(base) * 1.1)
    mix = np.zeros(n)
    mix[:len(base)] += base
    for f, ms, g in ((SCREAM_SPEED * 0.991, 19, 0.55), (SCREAM_SPEED * 1.009, 31, 0.55)):    # +-15 cents
        d = speed(y, f)[: n - int(ms * 44.1)]
        mix[int(ms * 44.1):int(ms * 44.1) + len(d)] += g * d
    sub = librosa.effects.pitch_shift(base, sr=44100, n_steps=-12)
    mix[:len(sub)] += 0.35 * lp(sub, 1200, 44100)
    mix = 0.95 * mix / np.abs(mix).max()
    t = tempfile.mkdtemp()
    wavfile.write(os.path.join(t, "in.wav"), 44100, (mix * 32767).astype(np.int16))
    subprocess.run([sys.executable, os.path.join(ROOT, "tools", "audio", "reverse_reverb.py"), os.path.join(t, "in.wav"),
                    os.path.join(t, "out.wav"), "0.9", str(SCREAM_SWELL), "0.6", "0.3"], check=True, capture_output=True)
    sr, w = wavfile.read(os.path.join(t, "out.wav"))
    w = w.astype(np.float64).mean(1) / 32768
    w = librosa.resample(w, orig_sr=sr, target_sr=SR)
    # (the cry starts where the dry voice was laid in: the swell's length and 0.3 s of the pad later)
    cry = int((SCREAM_SWELL + 0.3) * SR) + int(np.argmax(np.abs(mix) > 0.1) * SR / 44100)
    a = np.abs(w)
    on = max(0, int(np.argmax(a > a.max() * 10 ** (-50 / 20))) - int(0.02 * SR))
    off = len(a) - int(np.argmax(a[::-1] > a.max() * 10 ** (-50 / 20)))
    w = w[on:off]
    w[-int(0.3 * SR):] *= np.linspace(1, 0, int(0.3 * SR))
    w *= 0.95 / np.abs(w).max()
    return np.clip(np.round(w * 32767), -32768, 32767).astype(np.int16), round((cry - on) / SR * 60)


def door():
    """Scrooge's front door: opened, and slammed behind him (BBC Sound Effects Library, '12 Front door,
    unlock, open, close', 10.0 to 14.6 s: the opening and the slam). 22050 Hz, int16."""
    y = load(os.path.join(BBC, "12 Front door, unlock, open, close.mp3"), SR)[int(10.0 * SR):int(14.6 * SR)]
    y[:int(0.05 * SR)] *= np.linspace(0, 1, int(0.05 * SR))
    y[-int(0.4 * SR):] *= np.linspace(1, 0, int(0.4 * SR))
    y *= 0.95 / np.abs(y).max()
    return np.clip(np.round(y * 32767), -32768, 32767).astype(np.int16)


def door_slam():
    """when the slam lands in door(): its first 10 ms past half the clip's peak (vblanks, 60 a second)"""
    d = np.abs(door().astype(float))
    fr = int(0.01 * SR)
    i = next(i for i in range(0, len(d) - fr, fr) if d[i:i + fr].max() > d.max() * 0.5)
    return int(i / SR * 60)


# ---------------------------------------------------------------- the title's wind
WIND_SR = 7350             # 65535 samples at most (a slot's loop end is 16-bit): 8.9 s. Wind lives under 3 kHz
WIND_XF = 1.5              # seconds of crossfade where the loop meets itself
WIND = [("11 low pitched wind.mp3", 24.0, 1.0)]         # (file, from, weight): one gust, swelling and
                                                        # falling back, its ends level (picked 2026-12-16;
                                                        # "13 high pitched wind" with a whistle was too whistly)


def wind():
    """the wind on the title: city wind (a low moan round buildings: no leaves, no whistle), from the
    BBC library's wind volume. A seamless loop of signed 8-bit at WIND_SR, as loud
    as it can be (the game sets its level)"""
    n = 65535
    x = int(WIND_XF * WIND_SR)
    mix = np.zeros(n + x)
    for name, t0, w in WIND:
        y = load(os.path.join(BBC, name), WIND_SR)[int(t0 * WIND_SR):int(t0 * WIND_SR) + n + x]
        y = lp(hp(y, 70, WIND_SR), 3000, WIND_SR)
        mix += y / np.sqrt(np.mean(y ** 2)) * w
    a = np.sin(np.linspace(0, np.pi / 2, x))            # equal power: the tail fades into the head
    out = mix[:n].copy()
    out[:x] = mix[:x] * a + mix[n:n + x] * np.cos(np.linspace(0, np.pi / 2, x))
    out *= 0.95 / np.abs(out).max()
    return out


BELL_CUT = 2.5             # seconds: the bell stops and the bang comes (EV_ORB in saturn/level/main.c)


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
    # each step to the same loudness (the game adds a little variety of its own). By peak they were up
    # to 7 dB apart, and the creaks 13: the loudest creaks drowned the next step (2026-12-15)
    for k, v in sets.items():
        sets[k] = level(v)
    sets["creak"] = []
    for (sid, _who, _title) in CREAKS:
        sets["creak"] += creaks(os.path.join(FS, f"{sid}.mp3"), 3 if sid == 502507 else 1)
    sets["creak"] = level(sets["creak"])

    order = ["stone", "board", "stair_up", "stair_down", "creak"]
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
            res += pcm + bytes(SILENT_TAIL)     # the slot loops on this silence once the sample's played
    while len(res) % 16:
        res.append(0)
    assert len(res) <= 0x80000 - SRAM_RES - 0x10000, "the resident bank leaves room for a reverb ring"
    # the title's wind after it (loaded with it; it plays before the game's sounds are wanted)
    wind_off = len(res)
    wpcm = np.clip(np.round(wind() * 127), -128, 127).astype(np.int8)
    res += wpcm.tobytes()
    while len(res) % 16:
        res.append(0)
    # the ending's music box: its tines after the wind (tools/audio/carol.py)
    car_tab = []
    for r in carol.ROOTS:
        pcm, att, ln = carol.tine(r)
        while len(res) % 2:
            res.append(0)
        car_tab.append((len(res), att, att + ln, r))
        res += pcm.tobytes()
    while len(res) % 16:
        res.append(0)
    assert SRAM_RES + len(res) <= 0x7C000, "the bank, the wind and the music box overrun the effects DSP's ring"

    # barks: auto lines, then each look line's takes
    bark_ids = ([b["id"] for b in CFG["auto"]] + [f"{l['id']}_{k}" for l in CFG["react"] for k in range(len(l["texts"]))]
                + [f"{l['id']}_{k}" for l in CFG["look"] for k in range(len(l["texts"]))])
    btab, bdat = [], bytearray()

    def add(x, rate):
        btab.append((len(bdat), len(x), rate))
        bdat.extend(ima_encode(x))
        while len(bdat) % SECTOR:
            bdat.append(0)

    for bid in bark_ids:
        add(bark(os.path.join(BARKS, bid + ".mp3")), VSR)
    # Marley's scene (tools/audio/scene.json): the bell and its bang, then the lines in order (Marley's
    # with their reverb), the scream; effects at 22050 Hz (the bell's ring is above the voices' 5.5 kHz)
    scene_ids = ["bell"]
    mouths = {}                                     # scene step: his jaw, frame by frame
    add(bell_bang(), SR)
    for l in SCENE["lines"]:
        scene_ids.append(l["id"])
        if l["who"] == "fx":
            scr, scream_at = scream()
            add(scr, SR)
        else:
            x = bark(os.path.join(SCENE_DIR, l["id"] + ("_fx" if l["who"] == "M" else "") + ".mp3"))
            add(x, VSR)
            if l["who"] == "M" and not l.get("fx"):          # (the godly ones: he's gone, unseen)
                mouths[len(scene_ids) - 2] = mouth(l["id"], x)
    # the front door opening and slamming, in the dark between the title and the game
    door_id = len(btab)
    add(door(), SR)
    dat = bytes(bdat)
    cd = os.path.join(ROOT, "saturn", "level", "cd")
    open(os.path.join(cd, "SNDRES.DAT"), "wb").write(bytes(res))
    open(os.path.join(cd, "SOUND.DAT"), "wb").write(dat)

    # header
    q = lambda v: round(v * 1024)
    L = ["/* generated by tools/audio/build_sound.py: the level's sound bank (cd/SOUND.DAT) */",
         "#ifndef SOUND_DATA_H", "#define SOUND_DATA_H",
         f"#define SND_DAT_SIZE {len(dat)}", f"#define SND_LWRAM_OFF 0x{SND_LWRAM_OFF:X}", f"#define SND_VBUF_BYTES {VBUF_BYTES}",
         f"#define SND_RES_SIZE {len(res)}", f"#define SND_SILENT_TAIL {SILENT_TAIL}", f"#define SND_SRAM_RES 0x{SRAM_RES:X}",
         f"#define SND_NSMP {len(table)}", f"#define SND_NBARK {len(btab)}",
         f"#define SND_WIND_OFF {wind_off}   /* the title's wind: in the bank, a loop of signed 8-bit */",
         f"#define SND_WIND_LEN {len(wpcm)}", f"#define SND_WIND_RATE {WIND_SR}",
         f"#define SND_DOOR_SLAM {door_slam()}   /* vblanks into the door: the slam (the wind stops) */"]
    for k in order:
        L.append(f"#define SND_{k.upper()} {first[k]}")
        L.append(f"#define SND_{k.upper()}_N {len(sets[k])}")
    L.append("/* resident samples: byte offset in the bank (and in sound RAM from SND_SRAM_RES), length (8-bit, 22050 Hz) */")
    L.append("static const uint32_t snd_smp[SND_NSMP][2] = { " + ", ".join(f"{{ {o}, {n} }}" for o, n in table) + " };")
    L.append("/* lines: byte offset in SOUND.DAT (a whole number of sectors), samples (IMA ADPCM), rate (Hz) */")
    L.append("static const uint32_t snd_bark[SND_NBARK][3] = { " + ", ".join(f"{{ {o}, {n}, {r} }}" for o, n, r in btab) + " };")
    L.append("enum { " + ", ".join(f"BARK_{b.upper()} = {i}" for i, b in enumerate(bark_ids)) + " };")
    # the scene: each step's line, the silence before it (vblanks), what it waits for (0 nothing, 1 Marley
    # sat, 2 you at the window) and what follows it (0 nothing, 1 Marley sits, 2 he screams: the jaw
    # drops, he points)
    n0 = len(bark_ids)
    L.append(f"#define SCENE_BELL {n0}")
    L.append(f"#define SND_DOOR {door_id}   /* the front door, opened and slammed (the title's end) */")
    rows = []
    for k, l in enumerate(SCENE["lines"]):
        after = {None: 0, "sat": 1, "window": 2}[l.get("after")]
        then = {None: 0, "sit": 1, "point": 2}[l.get("then")]
        rows.append(f"{{ {n0 + 1 + k}, {round(l['gap'] * 60)}, {after}, {then} }}")
    L.append(f"#define SCENE_N {len(rows)}")
    L.append("static const uint16_t scene_step[SCENE_N][4] = { " + ", ".join(rows) + " };   /* line, gap, after, then */")
    L.append(f"#define SND_SCREAM_AT {scream_at}   /* vblanks into the scream: the cry itself (after his reverb's swell) */")
    # Marley's jaw: for each step, its first bit and how many (30 fps frames; 0: none), then the bits
    bits, rows = [], []
    for k in range(len(SCENE["lines"])):
        fr = mouths.get(k)
        rows.append(f"{{ {len(bits)}, {0 if fr is None else len(fr)} }}")
        if fr is not None:
            bits += [bool(v) for v in fr]
    by = [sum(1 << j for j in range(8) if i + j < len(bits) and bits[i + j]) for i in range(0, max(8, len(bits)), 8)]
    L.append("/* Marley's jaw as he speaks: each step's first bit and its frames (30 a second, from the line's start;")
    L.append(" * 0: no jaw), and the bits (1 open, a byte's lowest bit first) */")
    L.append("static const uint16_t scene_mouth[SCENE_N][2] = { " + ", ".join(rows) + " };")
    L.append(f"static const uint8_t snd_mouth[{len(by)}] = {{ " + ", ".join(str(v) for v in by) + " };")
    # automatic barks: kind (0 start, 1 walked, 2 box, 3 room, 4 all three rooms seen, 5 the fire lit), box in game
    # coordinates (Q10: x, y up, z = -map y; min, max), room
    kinds = {"start": 0, "walked": 1, "box": 2, "room": 3, "rooms_seen": 4, "fire": 5}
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
    n = len(CFG["auto"])
    for l in CFG["react"]:
        L.append(f"#define SND_REACT_{l['id'].upper()} {n}   /* {len(l['texts'])} takes */")
        n += len(l["texts"])
    look_first = []
    for l in CFG["look"]:
        nt = len(l["texts"])
        look_first.append((n, nt, 0 if l.get("repeat") else min(2, nt)))
        n += nt
    L.append(f"#define SND_NLOOK {len(look_first)}")
    L.append("/* look lines: the first take, how many, and the presses before the prompt goes (0: never; its takes in turn) */")
    L.append("static const uint8_t snd_look[SND_NLOOK][3] = { " + ", ".join(f"{{ {a}, {b}, {c} }}" for a, b, c in look_first) + " };")
    # rooms' insides (map metres -> Q10 game x, z): how far you are from a wall (floorboards ring
    # deeper out in the open, dull by a wall); doorways (worn boards, creakier)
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
    # the ending's music box (tools/audio/carol.py)
    L.append("/* the music box: its tines (byte offset in the bank, loop start, loop end: samples, 8-bit, 22050 Hz) */")
    L.append(f"#define CAROL_NSMP {len(car_tab)}")
    L.append("static const uint32_t carol_smp[CAROL_NSMP][3] = { " + ", ".join(f"{{ {o}, {a}, {e} }}" for o, a, e, _ in car_tab) + " };")
    cev = []
    for vb, m, v in carol.notes():
        k = min(range(len(car_tab)), key=lambda i: abs(car_tab[i][3] - m))
        rate = carol.SR * 2 ** ((m - car_tab[k][3]) / 12)
        f = 440 * 2 ** ((m - 69) / 12)
        pan = max(-3, min(3, round((m - 70) / 6)))
        cev.append((vb, k, tl[max(1, round(v * carol.VOL_TUNE))], carol.octfns(rate), carol.d1r_for(f), pan))
    L.append("/* its notes: vblank from the start, tine, TL, OCT|FNS, D1R (the ring's decay), pan */")
    L.append("typedef struct { uint16_t vb; uint8_t smp, tl; uint16_t octfns; uint8_t d1r; int8_t pan; } carol_ev_t;")
    L.append(f"#define CAROL_NEV {len(cev)}")
    L.append("static const carol_ev_t carol_ev[CAROL_NEV] = { " + ", ".join(f"{{ {a}, {b}, {c}, {d}, {e}, {g} }}" for a, b, c, d, e, g in cev) + " };")
    L.append("/* its reverb: the effects DSP's coefficients, ring addresses and program (MPRO, 4 words a step) */")
    L.append("static const uint16_t carol_coef[64] = { " + ", ".join(map(str, carol.coef_words())) + " };")
    L.append("static const uint16_t carol_madrs[32] = { " + ", ".join(map(str, carol.madrs())) + " };")
    prog = [w for st in carol.program() for w in carol.encode(st)]
    L.append(f"#define CAROL_MPRO_N {len(prog)}")
    L.append("static const uint16_t carol_mpro[CAROL_MPRO_N] = { " + ", ".join(map(str, prog)) + " };")
    L.append("#endif")
    out = os.path.join(ROOT, "saturn", "level", "gen", "sound.h")
    open(out, "w", newline="\n").write("\n".join(L) + "\n")
    print(f"sound: resident {len(res) // 1024} KiB ({len(table)} samples), barks {len(bdat) // 1024} KiB "
          f"({len(btab)} lines, {sum(n / r for _, n, r in btab):.0f} s); SOUND.DAT {len(dat) // 1024} KiB -> {out}")
    longest = max((n + 1) // 2 for _, n, _r in btab)
    assert longest + SECTOR <= VBUF_BYTES, f"the longest line does not fit its buffer ({longest} > {VBUF_BYTES})"
    assert SND_LWRAM_OFF + len(res) <= 0x100000

    if preview:
        os.makedirs(preview, exist_ok=True)
        for k in order:
            gap = np.zeros(int(0.25 * SR))
            y = np.concatenate([np.concatenate([s, gap]) for s in sets[k]])
            wavfile.write(os.path.join(preview, k + ".wav"), SR, (y * 32767 * 0.9).astype(np.int16))
        wavfile.write(os.path.join(preview, "scream.wav"), SR, scr)
        wavfile.write(os.path.join(preview, "wind_x3.wav"), WIND_SR, (np.tile(wpcm.astype(float) / 128, 3) * 32767 * 0.9).astype(np.int16))
        # a walk: stone, then boards, then up the stairs with creaks
        walk = np.zeros(int(18 * SR))
        t = 0.3
        for i in range(6):
            s = sets["stone"][i % 6]
            o = int(t * SR); walk[o:o + len(s)] += s * 0.6; t += 0.7
        for i in range(8):
            s = sets["board"][i % 6]
            o = int(t * SR); walk[o:o + len(s)] += s * 0.55
            if i == 4:
                q_ = sets["creak"][1]; o2 = o + int(0.07 * SR); walk[o2:o2 + len(q_)] += q_ * 0.3
            t += 0.62
        for i in range(8):
            s = sets["stair_up"][i % 6]
            o = int(t * SR); walk[o:o + len(s)] += s * 0.6
            if i in (2, 5):
                q_ = sets["creak"][(5 + i) % len(sets["creak"])]; o2 = o + int(0.09 * SR); walk[o2:o2 + len(q_)] += q_ * 0.3
            t += 0.8
        walk = walk / np.abs(walk).max() * 0.9
        wavfile.write(os.path.join(preview, "walk_mockup.wav"), SR, (walk * 32767).astype(np.int16))
        for bid, (o, n, _r) in zip(bark_ids[:3], btab[:3]):
            x = ima_decode(dat[o:o + (n + 1) // 2], n)
            wavfile.write(os.path.join(preview, f"bark_{bid}_adpcm.wav"), VSR, x)
        print("previews ->", preview)


if __name__ == "__main__":
    main()
