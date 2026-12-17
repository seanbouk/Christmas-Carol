"""Music-box renders of the carols, to audition for the ending.

    python tools/audio/music_box.py

Reads docs/audio/carols/*.xml (MusicXML, converted with python-ly from the public-domain LilyPond
scores in Wikipedia's articles on each carol) and writes private/music/*_music_box.wav (git-ignored).
"""
import sys, collections, numpy as np
from music21 import converter
from scipy.signal import fftconvolve, butter, sosfilt
import soundfile as sf

SR = 44100
rng = np.random.default_rng(7)
detune = {}

def tine(f, vel, dur_s):
    n = int(SR * min(6.0, dur_s + 3.5))
    t = np.arange(n) / SR
    d0 = 3.2 * (440 / f) ** 0.6                       # low tines ring longer
    if f not in detune:
        detune[f] = rng.normal(0, 4)                  # cents: a worn comb, each tine a touch off
    out = np.zeros(n)
    for c in (detune[f] - 2.5, detune[f] + 2.5):      # two tines a note, beating
        ff = f * 2 ** (c / 1200)
        out += np.sin(2 * np.pi * ff * t) * np.exp(-t / d0)
        out += 0.12 * np.sin(2 * np.pi * 2 * ff * t) * np.exp(-t / (d0 * 0.25))
        out += 0.22 * np.sin(2 * np.pi * 6.27 * ff * t) * np.exp(-t / 0.09) * (6.27 * ff < 16000)
        out += 0.07 * np.sin(2 * np.pi * 17.55 * ff * t) * np.exp(-t / 0.025) * (17.55 * ff < 18000)
    click = rng.standard_normal(int(SR * 0.004)) * np.exp(-np.arange(int(SR * 0.004)) / (SR * 0.0008))
    out[:len(click)] += 0.15 * click
    return out * vel / 2

def render(xml, out, bpm, transpose, rit_from, rit=0.55, lead=0.25):
    s = converter.parse(xml).expandRepeats()
    end = float(s.highestTime)
    ev = []
    for pi, p in enumerate(s.parts):
        by = collections.defaultdict(list)
        for n in p.flatten().notes:
            for pt in n.pitches:
                by[float(n.offset)].append((pt.midi, float(n.quarterLength)))
        for off, ns in by.items():
            top = max(m for m, _ in ns)
            for m, ql in ns:
                vel = (1.0 if m == top else 0.42) if pi == 0 else (0.62 if m == min(x for x, _ in ns) else 0.36)
                ev.append((off, m + transpose, ql, vel))
    # time: steady, then slowing over the last phrase like a box running down
    def sec(q):
        b = 60 / bpm
        if q <= rit_from:
            return q * b
        x = (q - rit_from) / (end - rit_from)
        # tempo falls linearly to rit of itself: integrate 1/tempo
        k = 1 - rit
        return rit_from * b + b * (end - rit_from) * (-np.log(1 - k * min(x, 1)) / k)
    total = sec(end) + 5
    mix = np.zeros(int(SR * total))
    for off, m, ql, vel in ev:
        f = 440 * 2 ** ((m - 69) / 12)
        st = sec(off) + lead + rng.normal(0, 0.006)   # a little mechanical slop
        w = tine(f, vel * (0.95 + 0.1 * rng.random()), sec(off + ql) - sec(off))
        i = int(st * SR)
        mix[i:i + len(w)] += w[:len(mix) - i]
    # the box's sound: thin bottom, a resonance in the lid
    mix = sosfilt(butter(2, 180, 'hp', fs=SR, output='sos'), mix)
    mix += 0.35 * sosfilt(butter(2, [700, 1600], 'bp', fs=SR, output='sos'), mix)
    # a small panelled room at night
    n = int(SR * 2.2)
    ir = rng.standard_normal((n, 2)) * np.exp(-np.arange(n) / (SR * 0.32))[:, None]
    ir = sosfilt(butter(1, 4000, 'lp', fs=SR, output='sos'), ir, axis=0)
    ir[:int(SR * 0.012)] = 0
    wet = np.stack([fftconvolve(mix, ir[:, c])[:len(mix)] for c in range(2)], 1)
    wet /= np.abs(wet).max()
    dry = mix / np.abs(mix).max()
    y = 0.75 * dry[:, None] + 0.38 * wet
    nz = np.nonzero(np.abs(y).max(1) > 1e-3)[0]
    y = y[:nz[-1] + SR // 2]
    y = y / np.abs(y).max() * 0.85
    sf.write(out, y.astype(np.float32), SR, subtype='PCM_16')
    print(out, round(len(y) / SR, 1), 's')

import os
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
src, d = os.path.join(ROOT, "docs", "audio", "carols"), os.path.join(ROOT, "private", "music")
os.makedirs(d, exist_ok=True)
render(src + '/grym.xml', d + '/god_rest_ye_music_box.wav', bpm=88, transpose=12, rit_from=92)
render(src + '/cov.xml', d + '/coventry_carol_music_box.wav', bpm=66, transpose=12, rit_from=48)


# ---------------------------------------------------------------- as the Saturn's sound chip would play it
# A tracker-style render: a handful of tine samples (one every 6 semitones) in sound RAM, each the pluck
# (click and the high, inharmonic partials) then a short loop of the steady tone, pitched by the slot and
# decayed by its envelope; notes started on vblanks by the SH-2 from a note list. No two-tine beating
# (one slot a note). Writes the dry chip sound and the same through a room (the effects DSP, if we wrote
# it a reverb).
CHIP_SR = 22050
ROOTS = [57, 63, 69, 75, 81]


def chip_sample(m):
    f = 440 * 2 ** ((m - 69) / 12)
    att = int(0.12 * CHIP_SR)
    # the loop: a whole number of cycles whose length is nearly a whole number of samples
    best = min(range(4, 40), key=lambda k: abs(k * CHIP_SR / f - round(k * CHIP_SR / f)) / k)
    ln = round(best * CHIP_SR / f)
    n = att + ln
    t = np.arange(n) / CHIP_SR
    y = np.sin(2 * np.pi * f * t) + 0.10 * np.sin(2 * np.pi * 2 * f * t)        # steady: the envelope decays it
    y += 0.22 * np.sin(2 * np.pi * 6.27 * f * t) * np.exp(-t / 0.09) * (6.27 * f < 11000)
    y += 0.07 * np.sin(2 * np.pi * 17.55 * f * t) * np.exp(-t / 0.025) * (17.55 * f < 11000)
    c = int(CHIP_SR * 0.004)
    y[:c] += 0.15 * rng.standard_normal(c) * np.exp(-np.arange(c) / (CHIP_SR * 0.0008))
    # the loop's end meets its start (the tone, the partials gone by then)
    y[att:] = np.sin(2 * np.pi * f * t[att:]) + 0.10 * np.sin(2 * np.pi * 2 * f * t[att:])
    y = np.round(y / 1.6 * 32767).astype(np.int16)
    return y, att, f, ln


def chip(xml, out, bpm, transpose, rit_from, rit=0.55):
    s = converter.parse(xml).expandRepeats()
    end = float(s.highestTime)
    smp = {r: chip_sample(r) for r in ROOTS}
    mem = sum(len(v[0]) * 2 for v in smp.values())
    ev = []
    for pi, p in enumerate(s.parts):
        by = collections.defaultdict(list)
        for n in p.flatten().notes:
            for pt in n.pitches:
                by[float(n.offset)].append(pt.midi)
        for off, ns in by.items():
            for m in set(ns):
                vel = (1.0 if m == max(ns) else 0.42) if pi == 0 else (0.62 if m == min(ns) else 0.36)
                ev.append((off, m + transpose, vel))

    def sec(q):
        b = 60 / bpm
        if q <= rit_from:
            return q * b
        x = (q - rit_from) / (end - rit_from)
        k = 1 - rit
        return rit_from * b + b * (end - rit_from) * (-np.log(1 - k * min(x, 1)) / k)
    total = sec(end) + 4
    mix = np.zeros(int(SR * total))
    for off, m, vel in ev:
        root = min(ROOTS, key=lambda r: abs(r - m))
        y, att, f0, ln = smp[root]
        st = round(sec(off) * 60) / 60 + 0.25               # on a vblank
        f = 440 * 2 ** ((m - 69) / 12)
        dur = min(4.0, 3.2 * (440 / f) ** 0.6 * 5)
        n = int(dur * SR)
        pos = np.arange(n) * (CHIP_SR / SR) * 2 ** ((m - root) / 12)      # the slot's phase step
        pos = np.where(pos >= att, att + (pos - att) % ln, pos)
        i0 = np.floor(pos).astype(int); fr = pos - i0
        i1 = np.where(i0 + 1 >= att + ln, att, i0 + 1)
        w = (y[i0] * (1 - fr) + y[i1] * fr) / 32768
        tt = np.arange(n) / SR
        w *= np.exp(-tt / (3.2 * (440 / f) ** 0.6)) * vel / 2      # the envelope (dB-linear, as the chip's)
        i = int(st * SR)
        mix[i:i + n] += w[:len(mix) - i]
    mix = sosfilt(butter(2, 180, 'hp', fs=SR, output='sos'), mix)
    nz = np.nonzero(np.abs(mix) > 1e-3)[0]
    mix = mix[:nz[-1] + SR // 2]
    dry = mix / np.abs(mix).max() * 0.85
    sf.write(out + '_dry.wav', np.stack([dry, dry], 1).astype(np.float32), SR, subtype='PCM_16')
    n = int(SR * 2.2)
    ir = rng.standard_normal((n, 2)) * np.exp(-np.arange(n) / (SR * 0.32))[:, None]
    ir = sosfilt(butter(1, 4000, 'lp', fs=SR, output='sos'), ir, axis=0)
    ir[:int(SR * 0.012)] = 0
    wet = np.stack([fftconvolve(mix, ir[:, c])[:len(mix)] for c in range(2)], 1)
    y2 = 0.75 * (mix / np.abs(mix).max())[:, None] + 0.38 * wet / np.abs(wet).max()
    sf.write(out + '_reverb.wav', (y2 / np.abs(y2).max() * 0.85).astype(np.float32), SR, subtype='PCM_16')
    print(out, f"chip samples: {len(ROOTS)}, {mem} bytes of sound RAM (16-bit)")


chip(src + '/cov.xml', d + '/coventry_carol_chip', bpm=66, transpose=12, rit_from=48)
