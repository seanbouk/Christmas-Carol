"""Marley's voice: a heavy, wet reverse reverb (the reverb swells up into each word from nothing,
then a shorter forward tail after it).

Usage: python reverse_reverb.py <in audio> <out.wav> [wet 0-1 (0.75)] [swell seconds (2.5)] [dry 0-1] [duck 0-1]
  dry: the untouched voice laid over the top (clarity); duck: how far the reverb dips under the voice
  while he speaks (it swells back in the gaps). Leave both out for the original all-wet mix.
Reverses the line, convolves it with a long decaying stereo noise tail (a dark cathedral room),
reverses it back, and mixes it under the dry voice; ffmpeg does the decoding.
"""
import subprocess, sys, tempfile, os
import numpy as np
from scipy.io import wavfile
from scipy.signal import fftconvolve, butter, sosfilt

src, out = sys.argv[1], sys.argv[2]
wet = float(sys.argv[3]) if len(sys.argv) > 3 else 0.75
swell = float(sys.argv[4]) if len(sys.argv) > 4 else 2.5
dry_lvl = float(sys.argv[5]) if len(sys.argv) > 5 else None
duck = float(sys.argv[6]) if len(sys.argv) > 6 else 0.0
SR = 44100

tmp = os.path.join(tempfile.mkdtemp(), "in.wav")
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", src, "-ac", "1", "-ar", str(SR), tmp], check=True)
x = wavfile.read(tmp)[1].astype(np.float64) / 32768


def tail(seconds, seed, dark=3500):
    """a stereo room tail: noise decaying 60 dB over its length, darker as it goes"""
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    t = np.arange(n) / SR
    env = 10 ** (-3 * t / seconds)
    ir = rng.standard_normal((n, 2)) * env[:, None]
    lo = sosfilt(butter(2, dark, fs=SR, output="sos"), ir, axis=0)
    mix = np.clip(t / seconds * 1.5, 0, 1)[:, None]          # the high end dies first
    ir = ir * (1 - mix) + lo * mix
    ir[: int(0.012 * SR)] *= np.linspace(0, 1, int(0.012 * SR))[:, None]
    return ir / np.sqrt((ir ** 2).sum(axis=0))


pad = int((swell + 0.3) * SR)
dry = np.concatenate([np.zeros(pad), x, np.zeros(int(2.0 * SR))])
rev = dry[::-1]
ir = tail(swell, 1)
pre = np.stack([fftconvolve(rev, ir[:, c])[: len(rev)] for c in range(2)], 1)[::-1]   # swells into each word
post = np.stack([fftconvolve(dry, tail(1.6, 2)[:, c])[: len(dry)] for c in range(2)], 1)   # and a tail after
pre = sosfilt(butter(2, 180, "highpass", fs=SR, output="sos"), pre, axis=0)       # no boom
norm = lambda v: v / (np.abs(v).max() + 1e-9)
if dry_lvl is None:
    y = (1 - wet) * 0.9 * dry[:, None] + wet * norm(pre) * 0.8 + wet * 0.35 * norm(post)
else:
    # the voice on top, a little presence (2-4 kHz) to cut through; the reverb ducked under its
    # envelope (fast down, slow back up), so the swell leads into each word and fills the gaps
    pres = sosfilt(butter(2, [2000, 4500], "bandpass", fs=SR, output="sos"), dry)
    voice = norm(dry + 0.5 * pres)
    env = np.abs(voice)
    k = int(0.03 * SR)
    env = np.convolve(env, np.ones(k) / k, "same")
    env = env / (env.max() + 1e-9)
    g = np.zeros_like(env)
    att, rel = np.exp(-1 / (0.01 * SR)), np.exp(-1 / (0.35 * SR))
    for i in range(1, len(env)):
        c = att if env[i] > g[i - 1] else rel
        g[i] = c * g[i - 1] + (1 - c) * env[i]
    dk = (1 - duck * np.clip(g * 3, 0, 1))[:, None]
    y = dry_lvl * voice[:, None] + wet * dk * (norm(pre) * 0.8 + 0.35 * norm(post))
y = 0.95 * y / np.abs(y).max()
wavfile.write(out, SR, (y * 32767).astype(np.int16))
print("wrote", out, "%.1f s" % (len(y) / SR))
