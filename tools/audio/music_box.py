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
