#!/bin/sh
# Game level from the reference map, end to end (plan step 3). From the repo root:
#   sh tools/level/run_level.sh
# Needs build/level/walk.json and route.json from the walk-mesh stage (sh tools/level/run.sh).
# Settings: tools/level/level.json (texture density, untextured materials).
set -e
BLENDER="${BLENDER:-/c/Program Files/Blender Foundation/Blender 5.2/blender.exe}"
MAP=docs/map/scrooges_house_map.blend
OUT=build/level
export PYTHONIOENCODING=utf-8
blender_run() { "$BLENDER" --background --factory-startup "$MAP" --python tools/level/blender_level.py -- "$@"; }
[ -f $OUT/walk.json ] || { echo "run sh tools/level/run.sh first (walk mesh)"; exit 1; }
blender_run faces $OUT | grep FACES          # faces as grids, materials
blender_run levelvis $OUT | grep done        # PVS and candle visibility (ray casts)
blender_run bounce $OUT | grep BOUNCE         # bounce patches, clusters and links (after levelvis: seen faces only)
python tools/level/arm_model.py                # the arm, hand and chamberstick (gen/arm_mesh.h)
python tools/level/prompts.py                  # interactions and their prompt panels (gen/prompts.h)
python tools/level/flames.py                   # fire, candle, grate and coal sprites (gen/flames.h)
python tools/level/build_level.py $OUT saturn/level/gen
MSYS_NO_PATHCONV=1 wsl -d Ubuntu-24.04 -- bash saturn/build.sh level
