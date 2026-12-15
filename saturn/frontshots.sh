#!/usr/bin/env bash
# The front end in Mednafen: build with TEST_FRONT (START presses itself after that many 30 fps frames
# of the title) and grab screenshots at 640x448.
# Usage (from Windows): wsl -d Ubuntu-24.04 -- bash saturn/frontshots.sh TAG COUNT INTERVAL FIRST_DELAY [cflags...]
#   writes build/bench/TAG_N.png
set -euo pipefail
TAG="$1"; COUNT="$2"; INTERVAL="$3"; FIRST="$4"; shift 4
REPO="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$HOME/xmas-bench"
source "$HOME/.yaul.env"
mkdir -p "$WORK"
rsync -a --delete --exclude build/ "$REPO/saturn/level/" "$WORK/level/"
cp "$REPO"/src/lighting/*.c "$REPO"/src/lighting/*.h "$WORK/level/"
touch "$WORK/level"/gen/* "$WORK/level"/*.c
EXTRA_CFLAGS="-DBENCH_TAG=\\\"$TAG\\\" $*" make -C "$WORK/level" -j"$(nproc)" >/dev/null
OUT="$REPO/build/bench"; mkdir -p "$OUT"
SCALE=2 bash "$REPO/saturn/shots.sh" "$WORK/level/level.cue" "$OUT/tmp-$TAG" "$COUNT" "$INTERVAL" "$FIRST" >/dev/null
for f in "$OUT/tmp-$TAG"/shot*.png; do n="$(basename "$f" .png)"; mv "$f" "$OUT/${TAG}_${n#shot}.png"; done
rmdir "$OUT/tmp-$TAG"
ls "$OUT/${TAG}"_*.png
