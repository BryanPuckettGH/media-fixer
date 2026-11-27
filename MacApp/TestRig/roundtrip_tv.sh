#!/bin/bash
# roundtrip_tv.sh <TV library> <workdir> [extra scan flags...]
#
# Proves the TV engine (python3 -B -m plexfixer.tv) fixes a TV library and can undo it:
#   0  snapshot the library (relative path + size of every file and folder, sorted)
#   1  scan  -> r1    (plexfixer.tv scan <lib> --out r1 --ffprobe <ffprobe> [extra scan flags])
#   2  apply r1 --yes (clean-up + Plex names in one go; run folder "<stamp> tv" in the holding
#                      folder next to the library)
#   3  scan  -> r2;   if r2 still plans automatic changes, apply r2 --yes once more (WARN:
#                      the engine needed a second pass)
#   4  scan  -> r3    and check it plans nothing automatic any more (dry-run apply: 0 items)
#   5  analyse what the engine did with every item (manifest.json next to the library, if any)
#   6  undo the runs, newest first (and the first one twice: undo must be idempotent)
#   7  compare the listing with the snapshot: must be identical -> PASS / FAIL
#
# Output goes to <workdir>/tv-<stamp>/ (logs, listings, r1..r3, r1-fresh, findings-tv.txt).
# Every engine call is capped with perl alarm. Engine: $PLEXFIXER_ENGINE_DIR (default: project).
# Exit code: 0 PASS, 1 FAIL, 2 usage (or the TV engine is not there yet).
set -uo pipefail

usage() { sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
[ $# -ge 2 ] || usage
case "${1:-}" in -h|--help) usage;; esac

HERE="$(cd "$(dirname "$0")" && pwd)"
PROJECT="$(cd "$HERE/../.." && pwd)"
ENGINE_DIR="${PLEXFIXER_ENGINE_DIR:-$PROJECT}"
LIB_IN="$1"; WORK_IN="$2"; shift 2
EXTRA_SCAN=("$@")

[ -d "$LIB_IN" ] || { echo "No such library folder: $LIB_IN" >&2; exit 2; }
LIB="$(cd "$LIB_IN" && pwd -P)"
case "$LIB" in /Volumes/*) echo "Refusing: $LIB is under /Volumes (real library)." >&2; exit 2;; esac
case "$LIB/" in "$PROJECT"/*) echo "Refusing: $LIB is inside the project folder." >&2; exit 2;; esac
mkdir -p "$WORK_IN" || exit 2
WORKROOT="$(cd "$WORK_IN" && pwd -P)"
case "$WORKROOT/" in "$LIB"/*) echo "Refusing: the workdir is inside the library." >&2; exit 2;; esac
case "$WORKROOT/" in "$PROJECT"/*) echo "Refusing: the workdir is inside the project folder." >&2; exit 2;; esac

PY="${PYTHON:-}"
if [ -z "$PY" ]; then
  for c in /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
    if [ -x "$c" ]; then PY="$c"; break; fi
  done
fi
FFPROBE="${FFPROBE:-}"
if [ -z "$FFPROBE" ]; then
  for c in /opt/homebrew/bin/ffprobe /usr/local/bin/ffprobe; do
    if [ -x "$c" ]; then FFPROBE="$c"; break; fi
  done
fi
[ -n "$PY" ] && [ -n "$FFPROBE" ] || { echo "python3 or ffprobe not found" >&2; exit 2; }

if [ ! -f "$ENGINE_DIR/plexfixer/tv/__main__.py" ] && [ ! -f "$ENGINE_DIR/plexfixer/tv/cli.py" ]; then
  echo "The TV engine (plexfixer/tv/__main__.py) is not in $ENGINE_DIR yet: nothing to test." >&2
  exit 2
fi

STAMP="$(date +%Y-%m-%d_%H-%M-%S)"
WORK="$WORKROOT/tv-$STAMP"
mkdir -p "$WORK/logs" "$WORK/home" "$WORK/cache"
HOLDING="$(dirname "$LIB")/_Plex Fixer Holding"
HELPER=(perl -e 'alarm shift; exec @ARGV' 300 "$PY" -B "$HERE/rt_helper.py")   # capped too
export PYTHONPATH="$ENGINE_DIR" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
export PLEXFIXER_HOME="$WORK/home"
unset PLEXFIXER_DEBUG
cd "$WORK" || exit 2

FAILS=()
WARNS=()
fail() { FAILS+=("$1"); echo "   FAIL: $1"; }
warn() { WARNS+=("$1"); echo "   WARN: $1"; }

# tv <seconds> <log name> <args...>: run plexfixer.tv the way the Mac app does (--json-progress),
# capped; stdout (must be JSON event lines only, checked) -> logs/<name>.jsonl, stderr -> .log
tv() {
  local secs="$1" name="$2"; shift 2
  local log="$WORK/logs/$name.log" rc
  echo "   \$ python3 -B -m plexfixer.tv $* --json-progress" > "$log"
  perl -e 'alarm shift; exec @ARGV' "$secs" "$PY" -B -m plexfixer.tv "$@" --json-progress \
    > "$WORK/logs/$name.jsonl" 2>> "$log" < /dev/null
  rc=$?
  if ! "${HELPER[@]}" check-jsonl "$WORK/logs/$name.jsonl" > "$WORK/logs/$name.jsoncheck" 2>&1; then
    fail "--json-progress contract broken in $name: $(head -1 "$WORK/logs/$name.jsoncheck")"
  fi
  echo "   exit $rc  (log: logs/$name.log; $(cut -c1-160 "$WORK/logs/$name.jsoncheck" | head -1))"
  tail -n "${TAIL_LINES:-10}" "$log" | sed 's/^/   | /'
  return $rc
}
listing() { "${HELPER[@]}" listing "$1" "$2" | sed 's/^/   /'; }
plan_of() { [ -f "$1/tv-plan.json" ] && echo "$1/tv-plan.json"; }
SCAN_FLAGS=(--ffprobe "$FFPROBE" --cache-dir "$WORK/cache" --no-open)
if [ ${#EXTRA_SCAN[@]} -gt 0 ]; then SCAN_FLAGS+=("${EXTRA_SCAN[@]}"); fi

# apply_run <report dir> <log name>: apply --yes, prints the run folder (or nothing)
RUNS=()
apply_run() {
  local rep="$1" name="$2" t0 run
  t0=$(date +%s)
  tv 300 "$name" apply "$rep" --yes || fail "plexfixer.tv apply $(basename "$rep") failed"
  run="$("${HELPER[@]}" json-done "$WORK/logs/$name.jsonl" 2>/dev/null || true)"
  [ -n "$run" ] || run="$("${HELPER[@]}" newest-run "$HOLDING" " tv" "$t0" 2>/dev/null || true)"
  if [ -n "$run" ] && [ -d "$run" ]; then
    RUNS+=("$run"); echo "   run folder: $run"
  else
    echo "   run folder: (none: nothing was changed)"
  fi
}

echo "Plex Fixer TV round trip"
echo "   library : $LIB"
echo "   holding : $HOLDING"
echo "   engine  : $ENGINE_DIR"
echo "   workdir : $WORK"

echo "== 0. snapshot"
listing "$LIB" "$WORK/listing-0-before.txt"
if [ -f "$(dirname "$LIB")/manifest.json" ] && [ "$(basename "$LIB")" = "TV Shows" ]; then
  "${HELPER[@]}" check-pristine "$(dirname "$LIB")/manifest.json" "TV Shows" "$WORK/listing-0-before.txt" \
    | sed 's/^/   /' || warn "the library is not as the test rig made it (an earlier run did not undo?)"
fi

echo "== 1. scan -> r1"
tv 600 01-scan-r1 scan "$LIB" --out "$WORK/r1" "${SCAN_FLAGS[@]}" || fail "tv scan r1 failed"
P1="$(plan_of "$WORK/r1")" || true
[ -n "${P1:-}" ] || { fail "r1/tv-plan.json missing"; echo "RESULT: FAIL"; exit 1; }
cp -R "$WORK/r1" "$WORK/r1-fresh"
"${HELPER[@]}" tv-plan-check "$P1" -v > "$WORK/logs/01-plan-r1.txt" 2>&1
grep -E "^summary|AUTO_|ANY_" "$WORK/logs/01-plan-r1.txt" | cut -c1-400 | sed 's/^/   /'

echo "== 2. apply r1 --yes"
apply_run "$WORK/r1" 02-apply-r1
listing "$LIB" "$WORK/listing-2-after-apply.txt"

echo "== 3. scan -> r2 (second pass only if needed)"
tv 600 03-scan-r2 scan "$LIB" --out "$WORK/r2" "${SCAN_FLAGS[@]}" || fail "tv scan r2 failed"
P2="$(plan_of "$WORK/r2")" || true
if [ -n "${P2:-}" ]; then
  if ! "${HELPER[@]}" tv-plan-check "$P2" -v > "$WORK/logs/03-plan-r2.txt" 2>&1; then
    grep -E "AUTO_" "$WORK/logs/03-plan-r2.txt" | sed 's/^/   /'
    warn "the first apply did not finish the job: r2 still plans automatic changes; applying r2 too"
    apply_run "$WORK/r2" 03b-apply-r2
  else
    echo "   r2 plans nothing automatic: one pass was enough"
  fi
fi
listing "$LIB" "$WORK/listing-3-after-apply.txt"
listing "$HOLDING" "$WORK/listing-3-holding.txt"

echo "== 4. scan -> r3 (must plan nothing automatic)"
tv 600 04-scan-r3 scan "$LIB" --out "$WORK/r3" "${SCAN_FLAGS[@]}" || fail "tv scan r3 failed"
P3="$(plan_of "$WORK/r3")" || true
if [ -n "${P3:-}" ]; then
  "${HELPER[@]}" tv-plan-check "$P3" -v > "$WORK/logs/04-plan-r3.txt" 2>&1 \
    || fail "r3 still plans automatic changes: $(grep -E '^AUTO_' "$WORK/logs/04-plan-r3.txt")"
  grep -E "^summary|AUTO_|ANY_" "$WORK/logs/04-plan-r3.txt" | cut -c1-400 | sed 's/^/   /'
  TAIL_LINES=6 tv 120 04b-apply-dryrun-r3 apply "$WORK/r3" > /dev/null
  "${HELPER[@]}" preview-count "$WORK/logs/04b-apply-dryrun-r3.jsonl" > "$WORK/logs/04b-preview-count.txt" 2>&1
  PREV=$(sed -n 's/^PREVIEW_ITEMS=//p' "$WORK/logs/04b-preview-count.txt")
  echo "   dry-run apply on r3 would change: ${PREV:-?} items"
  [ "${PREV:-x}" = "0" ] || [ "${PREV:-x}" = "?" ] || fail "apply on r3 would still change $PREV items"
  [ "${PREV:-x}" = "?" ] && warn "could not read the dry-run preview count (no --json-progress done event)"
  ANY=$(sed -n 's/^ANY_OPS_LEFT=//p' "$WORK/logs/04-plan-r3.txt")
  [ "${ANY:-0}" = "0" ] || warn "r3 still lists $ANY changes that need a look (review)"
fi

echo "== 5. what the engine did (findings)"
MANIFEST="$(dirname "$LIB")/manifest.json"
if [ -f "$MANIFEST" ]; then
  "${HELPER[@]}" analyze --manifest "$MANIFEST" --library "$LIB" --after-lib "$WORK/listing-3-after-apply.txt" \
    --after-holding "$WORK/listing-3-holding.txt" --r1 "$WORK/r1" --section tv --out "$WORK/findings-tv.txt" \
    > /dev/null 2>"$WORK/logs/05-analyze.err" || warn "analysis failed (see logs/05-analyze.err)"
  sed -n '1,10p' "$WORK/findings-tv.txt" 2>/dev/null | sed 's/^/   /'
  echo "   (full findings: $WORK/findings-tv.txt)"
else
  echo "   no manifest.json next to the library: skipped"
fi

echo "== 6. undo, newest run first"
if [ ${#RUNS[@]} -gt 0 ]; then
  for (( i=${#RUNS[@]}-1; i>=0; i-- )); do
    tv 300 "06-undo-$i" undo "${RUNS[$i]}" --yes || fail "undo of ${RUNS[$i]} failed"
  done
  TAIL_LINES=3 tv 300 06-undo-again undo "${RUNS[0]}" --yes > /dev/null \
    || fail "running undo a second time on ${RUNS[0]} failed (must be harmless)"
fi

echo "== 7. compare with the snapshot"
listing "$LIB" "$WORK/listing-7-after-undo.txt"
if "${HELPER[@]}" compare "$WORK/listing-0-before.txt" "$WORK/listing-7-after-undo.txt" > "$WORK/logs/07-compare.txt"; then
  sed 's/^/   /' "$WORK/logs/07-compare.txt"
else
  sed 's/^/   /' "$WORK/logs/07-compare.txt" | head -80
  fail "the TV library after undo is NOT identical to the snapshot"
fi
"${HELPER[@]}" compare-mtimes "$WORK/listing-0-before.txt" "$WORK/listing-7-after-undo.txt" > "$WORK/logs/07-mtimes.txt" \
  || warn "$(head -1 "$WORK/logs/07-mtimes.txt")"

echo "$WORK/r1-fresh" > "$WORKROOT/LATEST_TV_R1.txt"
echo
echo "Report folder to load in the app (untouched copy of the first TV scan): $WORK/r1-fresh"
if [ ${#WARNS[@]} -gt 0 ]; then
  echo "Warnings (${#WARNS[@]}):"; for w in "${WARNS[@]}"; do echo "  - $w"; done
fi
if [ ${#FAILS[@]} -eq 0 ]; then
  echo "RESULT: PASS (TV fix + converge + undo round trip)"
  exit 0
fi
echo "Failures (${#FAILS[@]}):"; for f in "${FAILS[@]}"; do echo "  - $f"; done
echo "RESULT: FAIL"
exit 1
