#!/bin/bash
# roundtrip_movies.sh <movie library> <workdir> [extra scan flags...]
#
# Proves the movie engine fixes a library and can undo it perfectly:
#   0  snapshot the library (relative path + size of every file and folder, sorted)
#   1  scan  -> r1     (python3 -B -m plexfixer scan <lib> --no-open --out r1 --cache-dir cache
#                       --no-fixes --4k-only --ffprobe <ffprobe> [extra scan flags])
#   2  apply r1 --yes  (stage 1: duplicates, junk, samples, leftovers to the holding folder)
#   3  scan  -> r2
#   4  tidy  r2 --yes  (stage 2: tidy names and collection folders)
#   5  scan  -> r3     and check r3 proposes nothing more (no automatic clean-up left,
#                       tidy dry run renames nothing; folders_to_tidy / review items are listed)
#   6  analyse what the engine did with every item (manifest.json next to the library, if any)
#   7  undo the tidy run, then the clean-up run (run folders are in "_Plex Fixer Holding"
#      next to the library)
#   8  compare the listing with the snapshot: must be identical -> PASS / FAIL
#
# Everything goes into a new folder <workdir>/movies-<stamp>/ (logs, listings, r1 r2 r3,
# r1-fresh = an untouched copy of the first report for loading in the app, findings.txt).
# Every engine call is capped with perl alarm. The library must not be under /Volumes.
# Engine: $PLEXFIXER_ENGINE_DIR (default: the project folder two levels up).
# JSON_PROGRESS=1 runs every engine call the way the Mac app does (--json-progress) and checks
# that stdout carries only JSON event lines.
# Exit code: 0 PASS, 1 FAIL, 2 usage.
set -uo pipefail

usage() { sed -n '2,26p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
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

STAMP="$(date +%Y-%m-%d_%H-%M-%S)"
WORK="$WORKROOT/movies-$STAMP"
mkdir -p "$WORK/logs" "$WORK/home" "$WORK/cache"
HOLDING="$(dirname "$LIB")/_Plex Fixer Holding"
HELPER=(perl -e 'alarm shift; exec @ARGV' 300 "$PY" -B "$HERE/rt_helper.py")   # capped too
export PYTHONPATH="$ENGINE_DIR" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
export PLEXFIXER_HOME="$WORK/home"          # keeps reports/caches out of the project folder
unset PLEXFIXER_DEBUG
cd "$WORK" || exit 2

FAILS=()
WARNS=()
fail() { FAILS+=("$1"); echo "   FAIL: $1"; }
warn() { WARNS+=("$1"); echo "   WARN: $1"; }

# eng <seconds> <log name> <args...>: run the engine, capped, output to a log; prints the tail.
# With JSON_PROGRESS=1 (what the Mac app does) every call gets --json-progress: stdout goes to
# logs/<name>.jsonl and must hold ONLY JSON event lines (checked), human text goes to the log.
eng() {
  local secs="$1" name="$2"; shift 2
  local log="$WORK/logs/$name.log" rc
  echo "   \$ python3 -B -m plexfixer $*${JSON_PROGRESS:+ --json-progress}" > "$log"
  if [ "${JSON_PROGRESS:-}" = "1" ]; then
    perl -e 'alarm shift; exec @ARGV' "$secs" "$PY" -B -m plexfixer "$@" --json-progress \
      > "$WORK/logs/$name.jsonl" 2>> "$log" < /dev/null
    rc=$?
    if ! "${HELPER[@]}" check-jsonl "$WORK/logs/$name.jsonl" > "$WORK/logs/$name.jsoncheck" 2>&1; then
      fail "--json-progress contract broken in $name: $(head -1 "$WORK/logs/$name.jsoncheck")"
    fi
    echo "   exit $rc  (log: logs/$name.log; $(cut -c1-160 "$WORK/logs/$name.jsoncheck" | head -1))"
  else
    perl -e 'alarm shift; exec @ARGV' "$secs" "$PY" -B -m plexfixer "$@" >> "$log" 2>&1 < /dev/null
    rc=$?
    echo "   exit $rc  (log: logs/$name.log)"
  fi
  tail -n "${TAIL_LINES:-12}" "$log" | sed 's/^/   | /'
  return $rc
}
# run folder from the done event of a --json-progress run (empty when not in JSON mode)
done_run() { [ "${JSON_PROGRESS:-}" = "1" ] && "${HELPER[@]}" json-done "$WORK/logs/$1.jsonl" 2>/dev/null || true; }

listing() { "${HELPER[@]}" listing "$1" "$2" | sed 's/^/   /'; }
SCAN_FLAGS=(--no-open --cache-dir "$WORK/cache" --no-fixes --4k-only --ffprobe "$FFPROBE")
if [ ${#EXTRA_SCAN[@]} -gt 0 ]; then SCAN_FLAGS+=("${EXTRA_SCAN[@]}"); fi

echo "Plex Fixer movie round trip"
echo "   library : $LIB"
echo "   holding : $HOLDING"
echo "   engine  : $ENGINE_DIR"
echo "   workdir : $WORK"

echo "== 0. snapshot"
listing "$LIB" "$WORK/listing-0-before.txt"
if [ -f "$(dirname "$LIB")/manifest.json" ] && [ "$(basename "$LIB")" = "Movies" ]; then
  "${HELPER[@]}" check-pristine "$(dirname "$LIB")/manifest.json" "Movies" "$WORK/listing-0-before.txt" \
    | sed 's/^/   /' || warn "the library is not as the test rig made it (an earlier run did not undo?)"
fi

echo "== 1. scan -> r1"
eng 600 01-scan-r1 scan "$LIB" --out "$WORK/r1" "${SCAN_FLAGS[@]}" || fail "scan r1 failed"
[ -f "$WORK/r1/plan.json" ] || { fail "r1/plan.json missing"; echo "RESULT: FAIL"; exit 1; }
cp -R "$WORK/r1" "$WORK/r1-fresh"
"${HELPER[@]}" plan-check "$WORK/r1/plan.json" -v > "$WORK/logs/01-plan-r1.txt" 2>&1
grep -E "^summary|AUTO_|ANY_|FOLDERS|RENAMES" "$WORK/logs/01-plan-r1.txt" | sed 's/^/   /'

echo "== 2. apply r1 --yes"
T_APPLY=$(date +%s)
eng 300 02-apply-r1 apply "$WORK/r1" --yes || fail "apply r1 failed"
CLEANUP_RUN="$(done_run 02-apply-r1)"
[ -n "$CLEANUP_RUN" ] || CLEANUP_RUN="$("${HELPER[@]}" run-dir "$WORK/r1/apply-result.json" 2>/dev/null || true)"
[ -n "$CLEANUP_RUN" ] || CLEANUP_RUN="$("${HELPER[@]}" newest-run "$HOLDING" " cleanup" "$T_APPLY" 2>/dev/null || true)"
echo "   clean-up run: ${CLEANUP_RUN:-(none: nothing was moved)}"
listing "$LIB" "$WORK/listing-2-after-apply.txt"

echo "== 3. scan -> r2"
eng 600 03-scan-r2 scan "$LIB" --out "$WORK/r2" "${SCAN_FLAGS[@]}" || fail "scan r2 failed"
"${HELPER[@]}" plan-check "$WORK/r2/plan.json" -v > "$WORK/logs/03-plan-r2.txt" 2>&1
grep -E "^summary|AUTO_|ANY_|FOLDERS|RENAMES" "$WORK/logs/03-plan-r2.txt" | sed 's/^/   /'

echo "== 4. tidy r2 --yes"
T_TIDY=$(date +%s)
eng 300 04-tidy-r2 tidy "$WORK/r2" --yes || fail "tidy r2 failed"
TIDY_RUN="$(done_run 04-tidy-r2)"
[ -n "$TIDY_RUN" ] || TIDY_RUN="$("${HELPER[@]}" run-dir "$WORK/r2/tidy-result.json" 2>/dev/null || true)"
[ -n "$TIDY_RUN" ] || TIDY_RUN="$("${HELPER[@]}" newest-run "$HOLDING" " tidy" "$T_TIDY" 2>/dev/null || true)"
echo "   tidy run: ${TIDY_RUN:-(none: nothing was renamed)}"
listing "$LIB" "$WORK/listing-4-after-tidy.txt"
listing "$HOLDING" "$WORK/listing-4-holding.txt"

echo "== 5. scan -> r3 (must propose nothing more)"
eng 600 05-scan-r3 scan "$LIB" --out "$WORK/r3" "${SCAN_FLAGS[@]}" || fail "scan r3 failed"
if [ -f "$WORK/r3/plan.json" ]; then
  "${HELPER[@]}" plan-check "$WORK/r3/plan.json" -v > "$WORK/logs/05-plan-r3.txt" 2>&1
  grep -E "^summary|AUTO_|ANY_|FOLDERS|RENAMES" "$WORK/logs/05-plan-r3.txt" | sed 's/^/   /'
  AUTO_LEFT=$(sed -n 's/^AUTO_CLEANUP_LEFT=//p' "$WORK/logs/05-plan-r3.txt")
  ANY_LEFT=$(sed -n 's/^ANY_CLEANUP_LEFT=//p' "$WORK/logs/05-plan-r3.txt")
  FTT=$(sed -n 's/^FOLDERS_TO_TIDY=//p' "$WORK/logs/05-plan-r3.txt")
  if [ "${AUTO_LEFT:-x}" != "0" ]; then
    warn "r3 plan still lists $AUTO_LEFT automatic clean-up items: $(grep -E '^    hold \[(junk|sample|duplicate|leftover)/auto\]' "$WORK/logs/05-plan-r3.txt" | sed 's/^ *hold \[[a-z]*\/auto\] //; s/  (.*//' | tr '\n' ';' | cut -c1-400)"
  fi
  TAIL_LINES=8 eng 120 05b-apply-dryrun-r3 apply "$WORK/r3" > "$WORK/logs/05b.txt" 2>&1
  APPLY_LEFT=$(sed -n 's/^ *Total: \([0-9][0-9]*\) items.*/\1/p' "$WORK/logs/05b-apply-dryrun-r3.log" | head -1)
  TAIL_LINES=8 eng 120 05c-tidy-dryrun-r3 tidy "$WORK/r3" > "$WORK/logs/05c.txt" 2>&1
  TIDY_LEFT=$(sed -n 's/^ *\([0-9][0-9]*\)  movies get tidy names.*/\1/p' "$WORK/logs/05c-tidy-dryrun-r3.log" | head -1)
  echo "   apply dry run on r3 would move: ${APPLY_LEFT:-?} items; tidy dry run on r3 would rename: ${TIDY_LEFT:-?} movies"
  [ "${APPLY_LEFT:-x}" = "0" ] || fail "apply on r3 would still move ${APPLY_LEFT:-?} items"
  [ "${TIDY_LEFT:-x}" = "0" ] || fail "tidy on r3 would still rename ${TIDY_LEFT:-?} movies: stage 2 did not converge"
  BLOCKED=$(sed -n 's/^ *\([0-9][0-9]*\) more movies keep their names because something is in the way.*/\1/p' "$WORK/logs/05c-tidy-dryrun-r3.log" | head -1)
  if [ -n "$BLOCKED" ] && [ "$BLOCKED" != "0" ]; then
    fail "tidy on r3 is blocked for $BLOCKED movies that the plan still wants to rename: $(grep -A"$BLOCKED" 'something is in the way' "$WORK/logs/05c-tidy-dryrun-r3.log" | tail -n "$BLOCKED" | sed 's/^ *//' | tr '\n' ';' | cut -c1-300)"
  fi
  [ "${FTT:-x}" = "0" ] || warn "r3 summary folders_to_tidy=$FTT (movies the engine still wants to rename but leaves for a person: see findings)"
  [ "${ANY_LEFT:-x}" = "0" ] || warn "r3 still lists $ANY_LEFT clean-up items that need a look (review)"
fi

echo "== 6. what the engine did (findings)"
MANIFEST="$(dirname "$LIB")/manifest.json"
if [ -f "$MANIFEST" ]; then
  "${HELPER[@]}" analyze --manifest "$MANIFEST" --library "$LIB" --after-lib "$WORK/listing-4-after-tidy.txt" \
    --after-holding "$WORK/listing-4-holding.txt" --r1 "$WORK/r1" --r2 "$WORK/r2" --r3 "$WORK/r3" \
    --section movies --out "$WORK/findings.txt" > /dev/null 2>"$WORK/logs/06-analyze.err" \
    || warn "analysis failed (see logs/06-analyze.err)"
  sed -n '1,14p' "$WORK/findings.txt" 2>/dev/null | sed 's/^/   /'
  echo "   (full findings: $WORK/findings.txt)"
else
  echo "   no manifest.json next to the library: skipped"
fi

echo "== 7. undo tidy, then clean-up"
if [ -n "$TIDY_RUN" ]; then
  eng 300 07a-undo-tidy undo "$TIDY_RUN" --yes || fail "undo of the tidy run failed"
fi
if [ -n "$CLEANUP_RUN" ]; then
  eng 300 07b-undo-cleanup undo "$CLEANUP_RUN" --yes || fail "undo of the clean-up run failed"
fi
if [ -n "$TIDY_RUN" ]; then   # running undo again must be harmless
  TAIL_LINES=3 eng 300 07c-undo-tidy-again undo "$TIDY_RUN" --yes > /dev/null || fail "second undo of the tidy run failed"
fi

echo "== 8. compare with the snapshot"
listing "$LIB" "$WORK/listing-8-after-undo.txt"
if "${HELPER[@]}" compare "$WORK/listing-0-before.txt" "$WORK/listing-8-after-undo.txt" > "$WORK/logs/08-compare.txt"; then
  sed 's/^/   /' "$WORK/logs/08-compare.txt"
else
  sed 's/^/   /' "$WORK/logs/08-compare.txt" | head -80
  fail "the library after undo is NOT identical to the snapshot"
fi
"${HELPER[@]}" compare-mtimes "$WORK/listing-0-before.txt" "$WORK/listing-8-after-undo.txt" > "$WORK/logs/08-mtimes.txt" \
  || warn "$(head -1 "$WORK/logs/08-mtimes.txt")"

echo "$WORK/r1-fresh" > "$WORKROOT/LATEST_MOVIES_R1.txt"
echo
echo "Report folder to load in the app (untouched copy of the first scan): $WORK/r1-fresh"
echo "Findings: $WORK/findings.txt"
if [ ${#WARNS[@]} -gt 0 ]; then
  echo "Warnings (${#WARNS[@]}):"; for w in "${WARNS[@]}"; do echo "  - $w"; done
fi
if [ ${#FAILS[@]} -eq 0 ]; then
  echo "RESULT: PASS (fix + converge + undo round trip)"
  exit 0
fi
echo "Failures (${#FAILS[@]}):"; for f in "${FAILS[@]}"; do echo "  - $f"; done
echo "RESULT: FAIL"
exit 1
