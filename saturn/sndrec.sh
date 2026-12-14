#!/usr/bin/env bash
# Record a Saturn build's sound headless in Mednafen.
# Usage (from Windows): wsl -d Ubuntu-24.04 -- bash saturn/sndrec.sh <program> <tag> <seconds> [extra cflags...]
#   builds like bench.sh (into ~/xmas-bench) and writes build/bench/<tag>.wav (boot takes ~16 s of it)
set -euo pipefail
PROGRAM="$1"; TAG="$2"; SECS="$3"; shift 3
REPO="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$HOME/xmas-bench"
source "$HOME/.yaul.env"
mkdir -p "$WORK"
rsync -a --delete --exclude build/ "$REPO/saturn/$PROGRAM/" "$WORK/$PROGRAM/"
cp "$REPO"/src/lighting/*.c "$REPO"/src/lighting/*.h "$WORK/$PROGRAM/"
touch "$WORK/$PROGRAM"/gen/* "$WORK/$PROGRAM"/*.c
EXTRA_CFLAGS="-DBENCH_TAG=\\\"$TAG\\\" $*" make -C "$WORK/$PROGRAM" -j"$(nproc)" >/dev/null
OUT="$REPO/build/bench"; mkdir -p "$OUT"
TMP="$(mktemp -d)"
cp "$WORK/$PROGRAM/$PROGRAM.iso" "$WORK/$PROGRAM/$PROGRAM.cue" "$TMP/"
env -u WAYLAND_DISPLAY SDL_AUDIODRIVER=dummy xvfb-run -a -s "-screen 0 320x224x24" \
  timeout -s INT "$SECS" /usr/games/mednafen -sound 1 -sound.driver sdl -soundrecord "$TMP/out.wav" -video.fs 0 -ss.xscale 1 -ss.yscale 1 \
  "$TMP/$PROGRAM.cue" >/dev/null 2>&1 || true
cp "$TMP/out.wav" "$OUT/$TAG.wav"
rm -rf "$TMP"
echo "$OUT/$TAG.wav"
