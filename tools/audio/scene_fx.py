"""Marley's scene lines through his reverb (tools/audio/reverse_reverb.py): the wetter mix (the user's
pick, 2026-12-14) for his lines in the room, and a bigger, longer one ("godly") for his last two, heard
at the window after he's gone. Writes docs/audio/scene/<id>_fx.mp3 next to each raw take.

    python tools/audio/scene_fx.py
"""
import json, os, subprocess, sys, tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
D = os.path.join(ROOT, "docs", "audio", "scene")
PRESET = {None: ["0.85", "2.5", "0.6", "0.4"],        # wetter
          "godly": ["0.95", "4.5", "0.5", "0.2"]}      # vaster: a longer swell, the room all round him
for l in json.load(open(os.path.join(ROOT, "tools", "audio", "scene.json"), encoding="utf-8"))["lines"]:
    if l["who"] != "M":
        continue
    src = os.path.join(D, l["id"] + ".mp3")
    wav = os.path.join(tempfile.mkdtemp(), "fx.wav")
    subprocess.run([sys.executable, os.path.join(ROOT, "tools", "audio", "reverse_reverb.py"), src, wav] + PRESET[l.get("fx")], check=True)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", wav, "-b:a", "128k", os.path.join(D, l["id"] + "_fx.mp3")], check=True)
    print(l["id"], l.get("fx") or "wetter")
