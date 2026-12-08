#!/bin/sh
# Walk-mesh / cells prototype, end to end (about a minute). From the repo root:
#   sh tools/level/run.sh
# Two geometry variants: 0.8 m quads everywhere (as the room test), and adaptive: 1.6 m quads,
# split to 0.8 m only where the candle can come within 1.5 m (the proposal).
set -e
BLENDER="${BLENDER:-/c/Program Files/Blender Foundation/Blender 5.2/blender.exe}"
MAP=docs/map/scrooges_house_map.blend
OUT=build/level
DOC=docs/experiments/walkmesh
export PYTHONIOENCODING=utf-8
blender_run() { "$BLENDER" --background --factory-startup "$MAP" --python tools/level/blender_level.py -- "$@"; }
for v in "0:_uniform" "1.5:"; do
  ad=$(echo "$v" | cut -d: -f1); tag=$(echo "$v" | cut -d: -f2)
  ADAPT=0 blender_run export $OUT | grep EXPORT                 # obstacles for the walk mesh
  python tools/level/walkmesh.py $OUT $DOC
  ADAPT=$ad blender_run export $OUT | grep EXPORT               # game quads (adaptive needs walk.json)
  blender_run pvs $OUT | grep done
  TAG=$tag python tools/level/report.py $OUT $DOC > /dev/null
  echo "== variant adapt=$ad -> $DOC/results$tag.md"
done
