#!/usr/bin/env bash
# Benchmark a Saturn program: build it with -DBENCH (fixed camera views, timing table on the HUD)
# into its own folder, boot it headless in Mednafen and screenshot the table.
# Usage (from Windows): wsl -d Ubuntu-24.04 -- bash saturn/bench.sh [program] [tag] [extra cflags...]
#   writes build/bench/<tag>.png (the user's normal build in build/saturn is left alone)
#   GEN=build/gen_stress: build against other generated data (the 0.4 m stress room, made with
#   LP_SPLIT=tools/lightproto/split_stress.json LP_NPZ=data/room_light_stress.npz LP_OUT=build/gen_stress,
#   bake.py then export_room.py)
set -euo pipefail
PROGRAM="${1:-room}"
TAG="${2:-bench}"
shift 2 || true
REPO="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$HOME/xmas-bench"

source "$HOME/.yaul.env"

mkdir -p "$WORK"
rsync -a --delete --exclude build/ "$REPO/saturn/$PROGRAM/" "$WORK/$PROGRAM/"
cp "$REPO"/src/lighting/*.c "$REPO"/src/lighting/*.h "$WORK/$PROGRAM/"
if [ -n "${GEN:-}" ]; then rsync -a --delete "$REPO/$GEN/" "$WORK/$PROGRAM/gen/"; fi
# rsync keeps source mtimes, so switching data sets can leave an older room_data.o in place: always rebuild it
touch "$WORK/$PROGRAM"/gen/* "$WORK/$PROGRAM"/*.c
EXTRA_CFLAGS="-DBENCH -DBENCH_TAG=\\\"$TAG\\\" $*" make -C "$WORK/$PROGRAM" -j"$(nproc)" >/dev/null

OUT="$REPO/build/bench"
mkdir -p "$OUT"
# boot ~16 s, then 8 views x 24 frames at 20-30 fps: ~8 s
bash "$REPO/saturn/shots.sh" "$WORK/$PROGRAM/$PROGRAM.cue" "$OUT/tmp-$TAG" 1 1 30 >/dev/null
mv "$OUT/tmp-$TAG/shot1.png" "$OUT/$TAG.png"
rmdir "$OUT/tmp-$TAG"
echo "$OUT/$TAG.png"
