#!/bin/bash
# make_messy_library.sh <dest> [--replace] [--movies-only | --tv-only] [--no-pad] [--mixed]
#
# Builds a realistic MESSY Plex test library with REAL tiny video files (ffmpeg; main videos and
# episodes are padded with sparse zeros to 50-200 MB apparent size, no disk space; --no-pad = off):
#   <dest>/Movies       ~40 movie videos + junk, samples, subtitles, .nfo, artwork, duplicates ...
#   <dest>/TV Shows     ~30 episodes + junk, samples, specials, a daily show, duplicates ...
#   --mixed (or MIXED=1): Movies/ also gets TV that belongs in TV Shows (a show folder, a season
#   folder, a loose S01E02 file) and decoy movies (Se7en, 2001), for plexfixer.split.
#   <dest>/EXPECTED.md  what a perfect tool should do with every item
#   <dest>/manifest.json  the same, machine readable (used by the round-trip scripts)
#
# --replace rebuilds <dest> when it is an earlier test-rig library (it has a .testrig marker).
# Never use a folder under /Volumes or inside the project: the generator refuses both.
# Base clips are cached in $TESTRIG_CACHE (default: <scratchpad>/testrig/cache), so a rebuild
# takes a few seconds. The whole run is capped at 10 minutes.
#
# Example:
#   MacApp/TestRig/make_messy_library.sh "$SCRATCH/testrig/lib1" --replace
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
if [ -n "${TESTRIG_SCRATCH:-}" ]; then
  SCRATCH="$TESTRIG_SCRATCH"
else
  SCRATCH="${TMPDIR:-/tmp}"
fi
CACHE="${TESTRIG_CACHE:-$SCRATCH/testrig/cache}"

if [ $# -lt 1 ] || [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  sed -n '2,19p' "$0" | grep '^#' | sed 's/^# \{0,1\}//'
  exit 2
fi

PY="${PYTHON:-}"
if [ -z "$PY" ]; then
  for c in /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
    if [ -x "$c" ]; then PY="$c"; break; fi
  done
fi
[ -n "$PY" ] || { echo "python3 was not found" >&2; exit 2; }

export PYTHONDONTWRITEBYTECODE=1
EXTRA=()
if [ "${MIXED:-}" = "1" ]; then EXTRA+=(--mixed); fi
exec perl -e 'alarm shift; exec @ARGV' 600 "$PY" -B "$HERE/messy_library.py" "$@" ${EXTRA[@]+"${EXTRA[@]}"} --cache "$CACHE"
