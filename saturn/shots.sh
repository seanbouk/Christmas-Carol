#!/usr/bin/env bash
# Boot a Saturn build headless and grab screenshots.
# Usage (WSL): bash saturn/shots.sh build/saturn/room.cue OUTDIR [count] [interval] [first_delay]
#   EMU=mednafen (default): accurate; needs ~/.mednafen/firmware/mpr-17933.bin; boot ~15 s
#   EMU=yabause: emulated BIOS, no BIOS file needed; a smoke test only
set -uo pipefail
CUE="$(realpath "$1")"
OUT="$(realpath -m "$2")"
COUNT="${3:-6}"
INTERVAL="${4:-1.5}"
EMU="${EMU:-mednafen}"
if [ "$EMU" = mednafen ]; then FIRST="${5:-16}"; else FIRST="${5:-1.5}"; fi
mkdir -p "$OUT"
TMP="$(mktemp -d)"
# the cue and the image it names (an .iso, or a raw .bin)
cp "$(dirname "$CUE")/$(sed -n 's/^FILE "\(.*\)".*/\1/p' "$CUE" | tr -d '\r')" "$CUE" "$TMP/"
rm -f "$OUT"/shot*.png
DISC="$TMP/$(basename "$CUE")"

if [ "$EMU" = mednafen ]; then
  # SCALE x scale (default 1) in a 320x224 (times SCALE) window, so the root window is the Saturn screen
  # (SCALE=2 to see the 704x448 front end: it's drawn into 640x448)
  S="${SCALE:-1}"
  CMD=(/usr/games/mednafen -sound 0 -video.fs 0 -ss.xscale "$S" -ss.yscale "$S" -ss.stretch 0 -ss.videoip 0 -ss.special none -ss.shader none "$DISC")
  GEOM="$((320 * S))x$((224 * S))"
  SCREEN="$((320 * S))x$((224 * S))x24"
else
  CMD=(yabause -a -nb -ns --iso="$DISC")
  GEOM="640x448+0+52"
  SCREEN="800x600x24"
fi

env -u WAYLAND_DISPLAY SDL_AUDIODRIVER=dummy xvfb-run -a -s "-screen 0 $SCREEN" bash -c '
  out="$1"; count="$2"; interval="$3"; first="$4"; geom="$5"; shift 5
  "$@" >/dev/null 2>&1 &
  pid=$!
  sleep "$first"
  for i in $(seq 1 "$count"); do
    import -window root -crop "$geom" +repage "$out/shot$i.png"
    sleep "$interval"
  done
  kill $pid
' _ "$OUT" "$COUNT" "$INTERVAL" "$FIRST" "$GEOM" "${CMD[@]}"
rm -rf "$TMP"
ls "$OUT"
