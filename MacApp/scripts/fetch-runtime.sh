#!/bin/bash
# fetch-runtime.sh - downloads the runtime that build-app.sh bundles into Media Fixer.app, so a
# Mac with no Homebrew and no Command Line Tools needs nothing else:
#
#   * CPython 3.12 for Apple silicon and Intel   (astral-sh/python-build-standalone, "install_only_stripped")
#   * ffprobe for Apple silicon and Intel         (ffmpeg.martin-riedl.de release build)
#
#   MacApp/scripts/fetch-runtime.sh [CACHE_DIR]
#
# CACHE_DIR defaults to $PLEXFIXER_RUNTIME_CACHE, else $TMPDIR/mediafixer-runtime. It must be outside
# the project (nothing downloaded here is ever committed). Layout afterwards:
#
#   CACHE_DIR/python-arm64/     bin/python3, lib/...      (extracted, ready to copy)
#   CACHE_DIR/python-x86_64/
#   CACHE_DIR/ffprobe-arm64     (single-architecture executable)
#   CACHE_DIR/ffprobe-x86_64
#   CACHE_DIR/READY             marker: the pinned versions that were verified and extracted
#
# Every download is checked against a pinned SHA-256 and the script stops on any mismatch.
# Already-downloaded files that match are reused, so running it twice is quick.
# To upgrade, change the pinned values below (the sha256 values come from the release's SHA256SUMS
# file / the .sha256 file next to each ffprobe download) and run it again.

set -euo pipefail

# ---- Pinned versions --------------------------------------------------------------------------
PBS_TAG="20261124"
PBS_PYTHON="3.12.16"
PBS_BASE="https://github.com/astral-sh/python-build-standalone/releases/download/$PBS_TAG"
PBS_ARM64_FILE="cpython-$PBS_PYTHON+$PBS_TAG-aarch64-apple-darwin-install_only_stripped.tar.gz"
PBS_ARM64_SHA="9d6d9d0d85feda3f9cb4eb3e048f0fed21ed280feda087927eaa4fbc7124826f"
PBS_X86_FILE="cpython-$PBS_PYTHON+$PBS_TAG-x86_64-apple-darwin-install_only_stripped.tar.gz"
PBS_X86_SHA="6d7ef4efa1adf65f312e6e865040ce03ef8a4bd7e1b45415193295c9ffc0dbdd"

FF_BASE="https://ffmpeg.martin-riedl.de/download/macos"
FF_VERSION="9.1"
FF_ARM64_URL="$FF_BASE/arm64/1795207104_9.1/ffprobe.zip"
FF_ARM64_SHA="6ef2df5f575042923a28537ab37adf936f28bf3e7b85de23a1447ed447ec1dbd"
FF_X86_URL="$FF_BASE/amd64/1795212433_9.1/ffprobe.zip"
FF_X86_SHA="41ca7b7cba7992e33f1da3f1bf54db8ec103a4d387b1bfac3162062e8b1074ad"

# ---- Setup ------------------------------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"
# normpath PATH: repeated slashes collapsed, no trailing slash, and for an absolute path the longest
# part that exists resolved with cd -P (same as build-app.sh), so "$TMPDIR/x" ("...T//x") is "...T/x".
normpath() {
    local p rest="" head
    p="$(printf '%s' "$1" | tr -s '/')"
    [ "$p" = "/" ] || p="${p%/}"
    case "$p" in
        /*) ;;
        *) printf '%s' "$p"; return 0 ;;   # relative: rejected below
    esac
    head="$p"
    while [ -n "$head" ] && [ ! -d "$head" ]; do
        rest="/${head##*/}$rest"
        head="${head%/*}"
    done
    [ -n "$head" ] || head="/"
    head="$(cd -P "$head" 2>/dev/null && pwd -P)" || head="${p%"$rest"}"
    head="${head%/}$rest"
    printf '%s' "${head:-/}"
}
CACHE="$(normpath "${1:-${PLEXFIXER_RUNTIME_CACHE:-${TMPDIR:-/tmp}/mediafixer-runtime}}")"
STAMP="python $PBS_PYTHON ($PBS_TAG); ffprobe $FF_VERSION; $PBS_ARM64_SHA $PBS_X86_SHA $FF_ARM64_SHA $FF_X86_SHA"

die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
say() { printf '%s\n' "$*"; }

case "$CACHE/" in
    /*) ;;
    *) die "Please give an absolute cache folder (got '$CACHE')." ;;
esac
case "$CACHE/" in
    "$PROJECT_DIR/"* | *"/Mobile"?"Documents/"* | *"/Library/CloudStorage/"*)
        die "'$CACHE' is inside the project or a cloud-synced folder. Use a local folder (PLEXFIXER_RUNTIME_CACHE)." ;;
esac
for tool in curl shasum tar unzip perl; do
    command -v "$tool" >/dev/null 2>&1 || die "'$tool' was not found."
done

mkdir -p "$CACHE/downloads"

if [ -f "$CACHE/READY" ] && [ "$(cat "$CACHE/READY")" = "$STAMP" ] \
    && [ -x "$CACHE/python-arm64/bin/python3" ] && [ -x "$CACHE/python-x86_64/bin/python3" ] \
    && [ -x "$CACHE/ffprobe-arm64" ] && [ -x "$CACHE/ffprobe-x86_64" ]; then
    say "Runtime already fetched and verified in $CACHE"
    exit 0
fi

sha_of() { shasum -a 256 "$1" | awk '{ print $1 }'; }

# fetch URL DEST EXPECTED_SHA: download unless DEST already matches; stop on any mismatch.
fetch() {
    local url="$1" dest="$2" want="$3" rc=0
    if [ -f "$dest" ] && [ "$(sha_of "$dest")" = "$want" ]; then
        say "  have  $(basename "$dest")"
        return 0
    fi
    rm -f "$dest" "$dest.part"
    say "  fetch $url"
    perl -e 'alarm shift; exec @ARGV' 700 curl --fail --silent --show-error --location --max-time 600 \
        --retry 2 --output "$dest.part" "$url" || rc=$?
    [ "$rc" -eq 0 ] || { rm -f "$dest.part"; die "Download failed (exit $rc): $url"; }
    local got
    got="$(sha_of "$dest.part")"
    if [ "$got" != "$want" ]; then
        rm -f "$dest.part"
        die "SHA-256 mismatch for $url
       expected $want
       got      $got"
    fi
    mv "$dest.part" "$dest"
}

say "Fetching the Media Fixer runtime into $CACHE"
fetch "$PBS_BASE/$(printf '%s' "$PBS_ARM64_FILE" | sed 's/+/%2B/')" "$CACHE/downloads/python-arm64.tar.gz" "$PBS_ARM64_SHA"
fetch "$PBS_BASE/$(printf '%s' "$PBS_X86_FILE" | sed 's/+/%2B/')" "$CACHE/downloads/python-x86_64.tar.gz" "$PBS_X86_SHA"
fetch "$FF_ARM64_URL" "$CACHE/downloads/ffprobe-arm64.zip" "$FF_ARM64_SHA"
fetch "$FF_X86_URL" "$CACHE/downloads/ffprobe-x86_64.zip" "$FF_X86_SHA"

rm -f "$CACHE/READY"
for arch in arm64 x86_64; do
    tmp="$CACHE/extract-$arch"
    rm -rf "$tmp" "$CACHE/python-$arch" "$CACHE/ffprobe-$arch"
    mkdir -p "$tmp"
    perl -e 'alarm shift; exec @ARGV' 300 tar -xzf "$CACHE/downloads/python-$arch.tar.gz" -C "$tmp" \
        || die "Could not unpack the $arch Python."
    [ -x "$tmp/python/bin/python3" ] || die "The $arch Python archive has no python/bin/python3."
    mv "$tmp/python" "$CACHE/python-$arch"
    rm -rf "$tmp"
    mkdir -p "$tmp"
    perl -e 'alarm shift; exec @ARGV' 120 unzip -q -o "$CACHE/downloads/ffprobe-$arch.zip" -d "$tmp" \
        || die "Could not unpack the $arch ffprobe."
    [ -f "$tmp/ffprobe" ] || die "The $arch ffprobe archive has no ffprobe file."
    mv "$tmp/ffprobe" "$CACHE/ffprobe-$arch"
    chmod 755 "$CACHE/ffprobe-$arch"
    rm -rf "$tmp"
    # The downloads carry a quarantine flag only if a browser made them; curl does not, but be sure.
    xattr -cr "$CACHE/python-$arch" "$CACHE/ffprobe-$arch" 2>/dev/null || true
done

# Right architecture inside each file?
lipo -archs "$CACHE/ffprobe-arm64" | grep -qx arm64 || die "ffprobe-arm64 is not an arm64 binary."
lipo -archs "$CACHE/ffprobe-x86_64" | grep -qx x86_64 || die "ffprobe-x86_64 is not an x86_64 binary."
lipo -archs "$CACHE/python-arm64/bin/python3.12" | grep -qx arm64 || die "python-arm64 is not an arm64 binary."
lipo -archs "$CACHE/python-x86_64/bin/python3.12" | grep -qx x86_64 || die "python-x86_64 is not an x86_64 binary."

printf '%s' "$STAMP" >"$CACHE/READY"
say "Runtime ready: Python $PBS_PYTHON (arm64 + x86_64), ffprobe $FF_VERSION (arm64 + x86_64)"
