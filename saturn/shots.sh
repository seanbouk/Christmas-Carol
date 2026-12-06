#!/usr/bin/env bash
# Boot a Saturn build headless in Yabause (emulated BIOS, so no BIOS file needed) and grab
# screenshots. A quick smoke test, not an accuracy check.
# Usage (WSL): bash saturn/shots.sh build/saturn/lightdemo.cue OUTDIR [count] [interval]
set -uo pipefail
CUE="$(realpath "$1")"
OUT="$(realpath -m "$2")"
COUNT="${3:-6}"
INTERVAL="${4:-1.5}"
mkdir -p "$OUT"
TMP="$(mktemp -d)"
cp "${CUE%.cue}.iso" "$CUE" "$TMP/"
rm -f "$OUT"/shot*.png

env -u WAYLAND_DISPLAY xvfb-run -a -s "-screen 0 800x600x24" bash -c '
  yabause -a -nb -ns --iso="$1" >/dev/null 2>&1 &
  pid=$!
  for i in $(seq 1 "$3"); do
    sleep "$4"
    import -window root -crop 640x448+0+52 "$2/shot$i.png"
  done
  kill $pid
' _ "$TMP/$(basename "$CUE")" "$OUT" "$COUNT" "$INTERVAL"
rm -rf "$TMP"
ls "$OUT"
