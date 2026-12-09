#!/usr/bin/env bash
# Performance over the whole route: a -DSURVEY build plays the scripted route once, every frame
# (however slow), then shows the frame-rate split, mean times and the worst spots on the HUD.
# Usage (from Windows): wsl -d Ubuntu-24.04 -- bash saturn/survey.sh [tag] [extra cflags...]
#   writes build/bench/<tag>.png
set -euo pipefail
TAG="${1:-survey}"
shift || true
REPO="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$HOME/xmas-survey"
source "$HOME/.yaul.env"
mkdir -p "$WORK"
rsync -a --delete --exclude build/ "$REPO/saturn/level/" "$WORK/level/"
cp "$REPO"/src/lighting/*.c "$REPO"/src/lighting/*.h "$WORK/level/" 2>/dev/null || true
touch "$WORK/level"/gen/* "$WORK/level"/*.c
EXTRA_CFLAGS="-DSURVEY $*" make -C "$WORK/level" -j"$(nproc)" >/dev/null
OUT="$REPO/build/bench"
mkdir -p "$OUT"
# boot ~16 s, then the route (1120 frames) at 20-30 fps: allow 75 s
bash "$REPO/saturn/shots.sh" "$WORK/level/level.cue" "$OUT/tmp-$TAG" 1 1 95 >/dev/null
mv "$OUT/tmp-$TAG/shot1.png" "$OUT/$TAG.png"
rmdir "$OUT/tmp-$TAG"
echo "$OUT/$TAG.png"
