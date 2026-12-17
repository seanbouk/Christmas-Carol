"""The Coventry Carol as the ending's music: a music box on the SCSP, played tracker-style.

Used by build_sound.py (the bank, the note list and the reverb into SNDRES.DAT and gen/sound.h);
run alone it writes a preview of the whole chain, DSP included, to private/music/carol_preview.wav:

    python tools/audio/carol.py

- Samples: one tine every 6 semitones, signed 8-bit at 22050 Hz: the pluck (a click and the high,
  out-of-tune partials of a steel tine) then a loop of the steady tone. The slot's envelope does the
  ring's decay (lower tines ring longer), its pitch the notes between.
- Notes: from docs/audio/carols/cov.xml (the public-domain arrangement on Wikipedia), an octave up,
  the tune loudest; each starts on a vblank, the box running down over the last phrase.
- Reverb: a small room on the effects DSP (four damped combs, an allpass each side), fed from the
  music's slots only (MIXS 0), out through EFREG 14 (left) and 15 (right).
"""
import collections
import math
import os

import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SR = 22050
ROOTS = [56, 62, 68, 74, 80, 86]
BPM = 66
RIT_FROM = 48                           # quarters: from here the box runs down...
RIT = 0.55                              # ... to this much of its speed by the end
VOL_TUNE = 20                           # the tune's loudness, Q8: its loudest notes ~22 dB under the voices (VO is 256)
VOL_INNER = 0.42                        # the inner voices and the bass, of the tune's
VOL_BASS = 0.62
VBL = 59.94


def tine(m):
    """a tine sample (int8) for midi note m, its loop start and length"""
    f = 440 * 2 ** ((m - 69) / 12)
    att = int(0.12 * SR)
    # the loop: a whole number of cycles, nearly a whole number of samples (pitch error under 2 cents)
    k = min(range(8, 400), key=lambda k: abs(k * SR / f - round(k * SR / f)) / (k * SR / f) + (k * SR / f > 900) * 9)
    ln = round(k * SR / f)
    t = np.arange(att + ln) / SR
    steady = np.sin(2 * np.pi * f * t) + 0.10 * np.sin(2 * np.pi * 2 * f * t)
    y = steady.copy()
    y[:att] += 0.22 * np.sin(2 * np.pi * 6.27 * f * t[:att]) * np.exp(-t[:att] / 0.09) * (6.27 * f < 10000)
    y[:att] += 0.07 * np.sin(2 * np.pi * 17.55 * f * t[:att]) * np.exp(-t[:att] / 0.025) * (17.55 * f < 10000)
    c = int(SR * 0.004)
    rng = np.random.default_rng(m)
    y[:c] += 0.15 * rng.standard_normal(c) * np.exp(-np.arange(c) / (SR * 0.0008))
    pcm = np.clip(np.round(y / np.abs(y).max() * 127), -128, 127).astype(np.int8)
    return pcm, att, ln


def ring_s(f):
    """the tine's ring: seconds to fall 1/e"""
    return 3.2 * (440 / f) ** 0.6


# the SCSP's decay: (rate 2R, KRS off) the time to fall 96 dB, ms (as Mednafen and MAME have it)
DR_MS = [100000, 100000, 118200, 101300, 88600, 78800, 59100, 50700, 44300, 39400, 29600, 25300, 22200, 19700,
         14800, 12700, 11100, 9850, 7390, 6330, 5540, 4920, 3700, 3170, 2770, 2460, 1850, 1580, 1390, 1230, 920,
         790, 690, 610, 460, 390, 340, 300, 230, 190, 170, 150, 110, 95, 85, 75, 57, 47, 42, 37, 28, 24, 21, 18,
         14, 12, 11, 9.2, 7.1, 6.0, 5.3, 4.6, 3.5, 3.0, 2.7, 2.3]


def d1r_for(f):
    want = 96 / (20 * math.log10(math.e) / ring_s(f)) * 1000     # ms to fall 96 dB
    return min(range(1, 32), key=lambda r: abs(math.log(DR_MS[min(63, 2 * r)] / want)))


def octfns(rate):
    r = rate / 44100
    oc = math.floor(math.log2(r))
    fns = round((r / 2 ** oc - 1) * 1024)
    if fns == 1024:
        oc, fns = oc + 1, 0
    return ((oc & 0xF) << 11) | fns


def notes():
    from music21 import converter
    s = converter.parse(os.path.join(ROOT, "docs", "audio", "carols", "cov.xml")).expandRepeats()
    end = float(s.highestTime)
    by = collections.defaultdict(dict)                 # offset -> midi -> vol
    for pi, p in enumerate(s.parts):
        on = collections.defaultdict(list)
        for n in p.flatten().notes:
            for pt in n.pitches:
                on[float(n.offset)].append(pt.midi + 12)
        for off, ns in on.items():
            for m in ns:
                v = (1.0 if m == max(ns) else VOL_INNER) if pi == 0 else (VOL_BASS if m == min(ns) else VOL_INNER)
                by[off][m] = max(by[off].get(m, 0), v)

    def sec(q):
        b = 60 / BPM
        if q <= RIT_FROM:
            return q * b
        x = (q - RIT_FROM) / (end - RIT_FROM)
        k = 1 - RIT
        return RIT_FROM * b + b * (end - RIT_FROM) * (-math.log(1 - k * min(x, 1)) / k)
    ev = []
    for off in sorted(by):
        for m, v in sorted(by[off].items(), key=lambda kv: -kv[1]):
            ev.append((round(sec(off) * VBL), m, v))
    return ev


# ---------------------------------------------------------------- the reverb (effects DSP)
DSP_SR = 44100
COMBS = [1116, 1188, 1277, 1356]       # delays (samples)
APS = [556, 441]
BASES = [0, 1200, 2500, 3900, 5400, 6100]      # each line's place in the ring (words, RBL 8K)
RT60 = 1.1
DAMP = 0.35
GIN = 0.35
AP_G = 0.5


def coefs():
    g = [10 ** (-3 * d / (DSP_SR * RT60)) for d in COMBS]
    c = [1 - DAMP, DAMP] + g + [GIN, 0.25, -0.25, AP_G, -AP_G, 4095 / 4096, 0.0]
    return c                    # 0: 1-d, 1: d, 2..5: g, 6: gin, 7: +q, 8: -q, 9: ap, 10: -ap, 11: one, 12: zero


C_1D, C_D, C_G0, C_GIN, C_Q, C_NQ, C_AP, C_NAP, C_ONE, C_ZERO = 0, 1, 2, 6, 7, 8, 9, 10, 11, 12


def madrs():
    """0..3: the combs' writes, 4..7 their reads; 8, 9: the allpasses' writes, 10, 11 their reads"""
    m = [0] * 32
    for i, d in enumerate(COMBS):
        m[i], m[4 + i] = BASES[i], BASES[i] + d
    for j, d in enumerate(APS):
        m[8 + j], m[10 + j] = BASES[4 + j], BASES[4 + j] + d
    return m


def step(**f):
    d = dict(TRA=0, TWT=0, TWA=0, XSEL=0, YSEL=0, IRA=0, IWT=0, IWA=0, TABLE=0, MWT=0, MRD=0, EWT=0, EWA=0,
             ADRL=0, FRCL=0, SHIFT=0, YRL=0, NEGB=0, ZERO=0, BSEL=0, NOFL=1, COEF=0, MASA=0, ADREB=0, NXADR=0)
    d.update(f)
    return d


def program():
    """the steps; memory reads and writes on odd steps only, a read's value taken into MEMS two steps on"""
    P = []

    def keep():
        return step(YSEL=1, COEF=C_ZERO, BSEL=1)                    # ACC = 0 + ACC: a pad that changes nothing

    def at_odd(s):
        if len(P) % 2 == 0:
            P.append(keep())
        P.append(s)

    def mac(**f):
        P.append(step(YSEL=1, **f))
    # read the six lines' outputs: MEMS 0..3 the combs, 4, 5 the allpasses
    reads = [4, 5, 6, 7, 10, 11]
    for k, ma in enumerate(reads):
        s = step(MRD=1, MASA=ma)
        if k:
            s.update(IWT=1, IWA=k - 1)
        at_odd(s)
    at_odd(step(IWT=1, IWA=len(reads) - 1))
    # each comb: its damping filter f (TEMP 2i, last sample's at 2i+1), then x*gin + g*f back in
    for i in range(4):
        tf = 2 * i
        mac(XSEL=1, IRA=i, COEF=C_1D, ZERO=1)                       # y (1-d)
        mac(XSEL=0, TRA=tf + 1, COEF=C_D, BSEL=1)                   # + f' d
        P.append(step(TWT=1, TWA=tf, ZERO=1))                       # f
        mac(XSEL=0, TRA=tf, COEF=C_G0 + i, ZERO=1)                  # g f
        mac(XSEL=1, IRA=0x20, COEF=C_GIN, BSEL=1)                   # + x gin
        at_odd(step(MWT=1, MASA=i))
    # each side: the combs summed (left all +, right alternating), through its allpass
    for side in range(2):
        tv = 16 + 2 * side
        for i in range(4):
            neg = side == 1 and i % 2 == 1
            mac(XSEL=1, IRA=i, COEF=C_NQ if neg else C_Q, ZERO=1 if i == 0 else 0, BSEL=0 if i == 0 else 1)
        mac(XSEL=1, IRA=4 + side, COEF=C_AP, BSEL=1)                # v = s + g b
        at_odd(step(MWT=1, MASA=8 + side, TWT=1, TWA=tv))           # write v (and keep it)
        mac(XSEL=1, IRA=4 + side, COEF=C_ONE, ZERO=1)               # b
        mac(XSEL=0, TRA=tv, COEF=C_NAP, BSEL=1)                     # - g v
        P.append(step(EWT=1, EWA=14 + side, ZERO=1))
    assert len(P) <= 128
    return P


def encode(s):
    w0 = (s["TRA"] << 8) | (s["TWT"] << 7) | s["TWA"]
    w1 = (s["XSEL"] << 15) | (s["YSEL"] << 13) | (s["IRA"] << 6) | (s["IWT"] << 5) | s["IWA"]
    w2 = ((s["TABLE"] << 15) | (s["MWT"] << 14) | (s["MRD"] << 13) | (s["EWT"] << 12) | (s["EWA"] << 8)
          | (s["ADRL"] << 7) | (s["FRCL"] << 6) | (s["SHIFT"] << 4) | (s["YRL"] << 3) | (s["NEGB"] << 2)
          | (s["ZERO"] << 1) | s["BSEL"])
    w3 = (s["NOFL"] << 8) | (s["COEF"] << 9) | (s["MASA"] << 2) | (s["ADREB"] << 1) | s["NXADR"]
    return [w0, w1, w2, w3]


def coef_words():
    return [((round(c * 4096) if abs(c) < 1 else 4095) & 0x1FFF) << 3 for c in coefs()] + [0] * (64 - len(coefs()))


def simulate(x, rbl=8192):
    """the program run as MAME runs the SCSP's DSP (x: MIXS 0, 20-bit ints): the two outputs (16-bit)"""
    P = program()
    C = [((w >> 3) ^ 0x1000) - 0x1000 for w in coef_words()]
    M = madrs()
    ring = np.zeros(rbl, np.int64)
    temp = [0] * 128
    mems = [0] * 32
    out = np.zeros((len(x), 2))
    dec = 0
    sx = lambda v: ((v & 0xFFFFFF) ^ 0x800000) - 0x800000
    for n, xin in enumerate(x):
        acc, memval, ef = 0, 0, [0] * 16
        for k, s in enumerate(P):
            inputs = mems[s["IRA"]] if s["IRA"] < 32 else (int(xin) << 4 if s["IRA"] == 0x20 else 0)
            inputs = sx(inputs)
            if s["IWT"]:
                mems[s["IWA"]] = memval
                if s["IRA"] == s["IWA"]:
                    inputs = memval
            if s["ZERO"]:
                b = 0
            else:
                b = acc if s["BSEL"] else sx(temp[(s["TRA"] + dec) & 0x7F])
                if s["NEGB"]:
                    b = -b
            xv = inputs if s["XSEL"] else sx(temp[(s["TRA"] + dec) & 0x7F])
            y = C[s["COEF"]] if s["YSEL"] == 1 else 0
            shifted = max(-0x800000, min(0x7FFFFF, acc))
            acc = ((xv * y) >> 12) + b
            if s["TWT"]:
                temp[(s["TWA"] + dec) & 0x7F] = shifted
            if s["MRD"] or s["MWT"]:
                assert k & 1
                a = (M[s["MASA"]] + dec) & (rbl - 1)
                if s["MRD"]:
                    memval = sx(int(ring[a]) << 8)
                if s["MWT"]:
                    ring[a] = ((shifted >> 8) + 0x8000) % 0x10000 - 0x8000
            if s["EWT"]:
                ef[s["EWA"]] += shifted >> 8
        out[n] = ef[14], ef[15]
        dec = (dec - 1) % rbl
    return out


# ---------------------------------------------------------------- the preview: the chain, end to end
def preview(path):
    import soundfile as sf
    from scipy.signal import resample_poly
    samples = {r: tine(r) for r in ROOTS}
    ev = notes()
    total = ev[-1][0] / VBL + 6
    mix = np.zeros(int(total * 44100))
    for vb, m, v in ev:
        r = min(ROOTS, key=lambda r: abs(r - m))
        pcm, att, ln = samples[r]
        f = 440 * 2 ** ((m - 69) / 12)
        n = int(min(8.0, ring_s(f) * 4) * 44100)
        pos = np.arange(n) * (SR / 44100) * 2 ** ((m - r) / 12)
        pos = np.where(pos >= att, att + (pos - att) % ln, pos)
        i0 = pos.astype(int)
        w = pcm[np.minimum(i0, len(pcm) - 1)] / 128 * np.exp(-np.arange(n) / 44100 / ring_s(f)) * v * VOL_TUNE / 256
        i = int(vb / VBL * 44100)
        mix[i:i + n] += w[:len(mix) - i]
    x = np.round(mix * (1 << 19) * 0.5).astype(np.int64)            # MIXS (IMXL ~ -6 dB)
    print("simulating the DSP ...")
    wet = simulate(x) / 32768
    y = np.stack([mix, mix], 1) * 0.5 + wet * 0.5                     # EFSDL ~ -6 dB
    y = y / max(1e-9, np.abs(y).max()) * 0.5
    sf.write(path, y.astype(np.float32), 44100, subtype="PCM_16")
    print(path, f"{len(y) / 44100:.0f} s; wet peak {np.abs(wet).max():.3f}")


if __name__ == "__main__":
    print(len(program()), "DSP steps;", len(notes()), "notes;",
          sum(len(tine(r)[0]) for r in ROOTS), "bytes of samples")
    preview(os.path.join(ROOT, "private", "music", "carol_preview.wav"))
