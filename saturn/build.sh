#!/usr/bin/env bash
# Build a Saturn program in WSL. Usage (from Windows): wsl -d Ubuntu-24.04 -- bash saturn/build.sh [program]
#
# The repo path has a space in it, which make can't cope with, so this mirrors the sources
# into ~/xmas-build, builds there, and copies the .iso/.cue back to build/saturn/.
set -euo pipefail
PROGRAM="${1:-lightdemo}"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$HOME/xmas-build"

source "$HOME/.yaul.env"

mkdir -p "$WORK"
rsync -a --delete --exclude build/ "$REPO/saturn/$PROGRAM/" "$WORK/$PROGRAM/"
cp "$REPO"/src/lighting/*.c "$REPO"/src/lighting/*.h "$WORK/$PROGRAM/"
# rsync keeps mtimes and make has no header dependencies: rebuild everything (counts in gen/ size main.c's arrays)
touch "$WORK/$PROGRAM"/*.c "$WORK/$PROGRAM"/gen/* 2>/dev/null || true

make -C "$WORK/$PROGRAM" -j"$(nproc)"

mkdir -p "$REPO/build/saturn"
cp "$WORK/$PROGRAM/$PROGRAM.iso" "$WORK/$PROGRAM/$PROGRAM.cue" "$REPO/build/saturn/"
# and a raw bin/cue (MODE1/2352) for the Satiator and other ODEs: build/saturn/sat/
python3 "$REPO/tools/saturn/iso2bin.py" "$REPO/build/saturn/$PROGRAM.iso"
# Double-click launcher for Windows (Mednafen location can be overridden with MEDNAFEN_EXE)
MEDNAFEN_EXE="${MEDNAFEN_EXE:-C:\\Users\\Sean\\tools\\mednafen\\mednafen.exe}"
printf '@echo off\r\nstart "" "%s" "%%~dp0%s.cue"\r\n' "$MEDNAFEN_EXE" "$PROGRAM" > "$REPO/build/saturn/$PROGRAM.bat"
echo "built: build/saturn/$PROGRAM.cue (double-click build/saturn/$PROGRAM.bat to run); for the Satiator: build/saturn/sat/$PROGRAM.bin + .cue"
