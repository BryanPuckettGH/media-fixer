#!/bin/bash
# build-app.sh - builds "Media Fixer.app": the SwiftUI front end plus the bundled Python engine.
#
#   MacApp/scripts/build-app.sh [--install] [--dmg] [--open] [--personal-fixes] [--no-runtime]
#
#   (no flags)        build, assemble and sign the app in a staging folder outside any cloud-synced folder
#   --install         also copy it to /Applications/Media Fixer.app (only replaces an older Media Fixer)
#   --dmg             also make the disk images to share, each with the app, an Applications shortcut,
#                     "Read Me First.txt" and a background picture:
#                       dist/Media-Fixer.dmg         universal (Apple silicon and Intel; existing links use it)
#                       dist/Media-Fixer-arm64.dmg   Apple silicon only (about half the size)
#                       dist/Media-Fixer-x86_64.dmg  Intel only
#                     The per-chip images are made when both chip types are built; a one-chip build
#                     (PLEXFIXER_ARCHS=arm64) makes only Media-Fixer-arm64.dmg. Each image's Read Me
#                     names the chip it runs on. With --dmg (or PLEXFIXER_RELEASE_CHECK=1) the build
#                     stops when a chip type in PLEXFIXER_ARCHS fails to build, instead of quietly
#                     building this Mac's chip only, and older dist/Media-Fixer*.dmg files are moved
#                     aside (to $PLEXFIXER_SCRATCH/packaging/old-dmgs/) before the new ones are made.
#                     Before the images are made, a copy of each app this Mac can run is launched once
#                     (About window, test data folder) and its signature checked again (the release
#                     check). The check fails when the app crashes, cannot be launched, or (when you
#                     are logged in to the desktop) never draws its About window.
#   --open            launch the app when done (the /Applications copy when --install is given)
#   --personal-fixes  also bundle the project's fixes.json (your own corrections) as the app's
#                     starting fixes. Off by default, so public builds never contain it; with
#                     --dmg the images are named "Media Fixer (personal).dmg" (and -arm64, -x86_64).
#   --no-runtime      slim build: do not bundle Python and ffprobe (the app then needs Homebrew or the
#                     Command Line Tools on the Mac). By default fetch-runtime.sh downloads (once, pinned
#                     and checksummed) a standalone Python 3.12 and ffprobe for both chip types and they
#                     go into Contents/Resources/runtime, so a fresh Mac needs nothing else.
#
# Environment overrides (all optional):
#   PLEXFIXER_SCRATCH       work folder outside any cloud-synced folder (default: $TMPDIR/plexfixer-build)
#   PLEXFIXER_BUILD_DIR     SwiftPM --scratch-path (default: $PLEXFIXER_SCRATCH/build-release)
#   PLEXFIXER_PACKAGE_PATH  Swift package to build (default: MacApp/)
#   PLEXFIXER_DIST_DIR      where --dmg puts the disk image (default: <project>/dist)
#   PLEXFIXER_INSTALL_DIR   where --install puts the app (default: /Applications; e.g. ~/Applications)
#   PLEXFIXER_ARCHS         chip types to build (default "arm64 x86_64": Apple silicon and Intel)
#   PLEXFIXER_RUNTIME_CACHE where fetch-runtime.sh keeps its downloads (default: $TMPDIR/mediafixer-runtime)
#   PLEXFIXER_DMG_STYLE=0   skip the Finder window layout (plain disk image, no Finder scripting)
#   PLEXFIXER_RELEASE_CHECK 1 = always run the release check, 0 = never (default: with --dmg)
#   PLEXFIXER_RUNTIME_BUDGET_MB  fail when the universal app's runtime (Python + ffprobe, uncompressed)
#                           is bigger than this (default 240; a one-chip app gets 55% of it)
#   PLEXFIXER_DMG_BUDGET_MB fail when a finished disk image is bigger than this (default 120)
#   PLEXFIXER_RELEASE_CHECK_TIMEOUT  seconds the release-check launch may take (default 120)
#   PLEXFIXER_RELEASE_CHECK_GUI      1/0: whether a desktop session exists (default: ask launchctl)
#   PLEXFIXER_CRASH_REPORT_DIR       where macOS writes crash reports (default ~/Library/Logs/DiagnosticReports)
#
# Why a staging folder: a project in a cloud-synced folder gets file-provider
# extended attributes that break code signing, so the app is assembled and signed in $PLEXFIXER_SCRATCH.
# Every long step has a time limit (macOS has no `timeout`, so perl's alarm is used).

set -euo pipefail

APP_NAME="Media Fixer"
PRODUCT="MediaFixer"
BUNDLE_ID="com.southfloridamedia.mediafixer"
LEGACY_BUNDLE_IDS="com.southfloridamedia.plexfixer com.plexfixer.mac"   # earlier builds; --install may replace these too
README_NAME="Read Me First.txt"
LSREGISTER="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"

# Disk image window, in points. Keep in sync with MacApp/scripts/make-dmg-background.swift.
DMG_WINDOW_LEFT=200
DMG_WINDOW_TOP=120
DMG_WINDOW_WIDTH=660
DMG_WINDOW_HEIGHT=578   # 510-point design + 28-point title bar + 40 for the tab bar newer Finders show
DMG_ICON_SIZE=104
DMG_POSITIONS=(170 200 490 200 330 380)   # icon centres: app, Applications, Read Me

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
MACAPP_DIR="$(dirname "$SCRIPT_DIR")"
PROJECT_DIR="$(dirname "$MACAPP_DIR")"
PACKAGING_DIR="$MACAPP_DIR/Packaging"

# normpath PATH: PATH with repeated slashes collapsed and no trailing slash; for an absolute path,
# the longest part that exists is also resolved (cd -P: symbolic links such as /var -> /private/var).
# $TMPDIR ends with "/", so "$TMPDIR/x" gives "...T//x"; Python reports module paths in their
# normal form, so every path the script compares is normalised here first.
normpath() {
    local p rest="" head
    p="$(printf '%s' "$1" | tr -s '/')"
    [ "$p" = "/" ] || p="${p%/}"
    case "$p" in
        /*) ;;
        *) printf '%s' "$p"; return 0 ;;   # relative: left for the checks below to reject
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

DEFAULT_SCRATCH="$(normpath "${TMPDIR:-/tmp}")"
SCRATCH="$(normpath "${PLEXFIXER_SCRATCH:-$DEFAULT_SCRATCH/plexfixer-build}")"
PACKAGE_PATH="$(normpath "${PLEXFIXER_PACKAGE_PATH:-$MACAPP_DIR}")"
BUILD_DIR="$(normpath "${PLEXFIXER_BUILD_DIR:-$SCRATCH/build-release}")"
DIST_DIR="$(normpath "${PLEXFIXER_DIST_DIR:-$PROJECT_DIR/dist}")"
ARCHS="${PLEXFIXER_ARCHS:-arm64 x86_64}"
WORK="$SCRATCH/packaging"
STAGE="$WORK/stage"
APP="$STAGE/$APP_NAME.app"
INSTALL_DIR="$(normpath "${PLEXFIXER_INSTALL_DIR:-/Applications}")"
INSTALL_DEST="$INSTALL_DIR/$APP_NAME.app"

# ---------------------------------------------------------------------------------------------
say()  { printf '%s\n' "$*"; }
step() { printf '\n==> %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die()  { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

# bounded SECONDS COMMAND...: run COMMAND, stop it after SECONDS (exit status 142 = timed out).
bounded() {
    local secs="$1" rc=0
    shift
    perl -e 'alarm shift; exec { $ARGV[0] } @ARGV or die "cannot run $ARGV[0]: $!\n"' "$secs" "$@" || rc=$?
    if [ "$rc" -eq 142 ]; then
        warn "'$1' did not finish within $secs seconds and was stopped."
    fi
    return "$rc"
}

nap() { perl -e 'select(undef, undef, undef, $ARGV[0])' "$1"; }

# ver_gt A B: true when version A is greater than version B (major.minor.patch).
ver_gt() {
    awk -v a="$1" -v b="$2" 'BEGIN { split(a, x, "."); split(b, y, ".");
        for (i = 1; i <= 3; i++) { if (x[i] + 0 > y[i] + 0) exit 0; if (x[i] + 0 < y[i] + 0) exit 1 }
        exit 1 }'
}

usage() {
    sed -n '2,/^$/p' "${BASH_SOURCE[0]}" | sed -e 's/^# \{0,1\}//'
}

# Stops the script when INSTALL_DEST is something --install must not replace.
check_install_target() {
    local old_id
    if [ -L "$INSTALL_DEST" ]; then
        die "$INSTALL_DEST is a symbolic link; leaving it alone."
    fi
    if [ -e "$INSTALL_DEST" ]; then
        old_id="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$INSTALL_DEST/Contents/Info.plist" 2>/dev/null || true)"
        case " $BUNDLE_ID $LEGACY_BUNDLE_IDS " in
            *" ${old_id:-none} "*) ;;
            *) die "$INSTALL_DEST exists but is not Media Fixer (bundle id '${old_id:-none}'), so it was not replaced." ;;
        esac
        if pgrep -f "$INSTALL_DEST/Contents/MacOS/$PRODUCT" >/dev/null 2>&1; then
            die "Media Fixer is running. Quit it, then run this again."
        fi
    fi
    return 0
}

# BUILD_ARGS for `swift build`, for the chip types in $1.
set_build_args() {
    local arch
    BUILD_ARGS=(build -c release --package-path "$PACKAGE_PATH" --product "$PRODUCT" --scratch-path "$BUILD_DIR")
    for arch in $1; do
        BUILD_ARGS+=(--arch "$arch")
    done
}

# actool starts an "ibtoold" helper that keeps running after it. Stop the ones started since
# $1 (a list of the ibtoold process ids from before) once they are orphaned; an ibtoold that
# belongs to a running Xcode is left alone.
stop_new_ibtoold() {
    local pid
    for pid in $(pgrep -x ibtoold 2>/dev/null || true); do
        case "$1 " in *" $pid "*) continue ;; esac
        if [ "$(ps -o ppid= -p "$pid" 2>/dev/null | tr -d ' ')" = 1 ]; then
            kill "$pid" 2>/dev/null || true
        fi
    done
    return 0
}

# Compiles Assets.car with the app icon (CFBundleIconName), which Finder, the Dock, permission
# prompts and the Privacy & Security lists use. Fails when Xcode's actool is not available.
compile_icon_catalog() {
    local catalog="$WORK/Assets.xcassets" out="$WORK/assets-out" partial="$WORK/assets-partial.plist"
    local iconset="$WORK/Assets.xcassets/AppIcon.appiconset" images="" spec points scale name rc=0
    local ibtoold_before
    xcrun --find actool >/dev/null 2>&1 || return 1
    rm -rf "$catalog" "$out" "$partial"
    mkdir -p "$iconset" "$out"
    printf '{\n  "info" : { "author" : "xcode", "version" : 1 }\n}\n' >"$catalog/Contents.json"
    for spec in 16:1 16:2 32:1 32:2 128:1 128:2 256:1 256:2 512:1 512:2; do
        points="${spec%:*}"
        scale="${spec#*:}"
        name="icon_${points}x${points}"
        if [ "$scale" = 2 ]; then name="${name}@2x"; fi
        bounded 60 sips -z $((points * scale)) $((points * scale)) "$PACKAGING_DIR/AppIcon-1024.png" \
            --out "$iconset/$name.png" >/dev/null 2>&1 || return 1
        images="$images${images:+,}
    { \"filename\" : \"$name.png\", \"idiom\" : \"mac\", \"scale\" : \"${scale}x\", \"size\" : \"${points}x${points}\" }"
    done
    printf '{\n  "images" : [%s\n  ],\n  "info" : { "author" : "xcode", "version" : 1 }\n}\n' "$images" \
        >"$iconset/Contents.json"
    ibtoold_before=" $(pgrep -x ibtoold 2>/dev/null | tr '\n' ' ' || true)"
    bounded 300 xcrun actool --compile "$out" --platform macosx --minimum-deployment-target 14.0 \
        --app-icon AppIcon --output-partial-info-plist "$partial" "$catalog" >"$WORK/actool.log" 2>&1 || rc=$?
    nap 0.5
    stop_new_ibtoold "$ibtoold_before"
    [ "$rc" = 0 ] || return 1
    [ -f "$out/Assets.car" ] || return 1
    if [ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIconName' "$partial" 2>/dev/null || true)" != "AppIcon" ]; then
        warn "actool did not report the AppIcon icon name; check $partial."
    fi
    "${COPY[@]}" "$out/Assets.car" "$APP/Contents/Resources/Assets.car"
    rm -rf "$catalog" "$out"
    return 0
}

# check_dmg_layout check|fix DS_STORE: is the saved layout complete (see dmg-dsstore.py)?
check_dmg_layout() {
    if [ -z "$HOST_PY" ]; then   # no Python 3.9+: only check that the records exist
        LC_ALL=C grep -a -q bwsp "$2" && LC_ALL=C grep -a -q icvp "$2" && LC_ALL=C grep -a -q Iloc "$2"
        return
    fi
    bounded 60 "$HOST_PY" -B -I "$SCRIPT_DIR/dmg-dsstore.py" "$1" "$2" "$DMG_ICON_SIZE" \
        "$APP_NAME.app=${DMG_POSITIONS[0]},${DMG_POSITIONS[1]}" \
        "Applications=${DMG_POSITIONS[2]},${DMG_POSITIONS[3]}" \
        "$README_NAME=${DMG_POSITIONS[4]},${DMG_POSITIONS[5]}"
}

# Lays out the disk image window with Finder (the image is mounted at $1). Succeeds only when
# Finder has saved the window, the icon view (with background) and the icon positions.
style_dmg_window() {
    local mount="$1" i
    bounded 90 osascript "$SCRIPT_DIR/dmg-window.applescript" "$mount" "$APP_NAME.app" "$README_NAME" \
        background.tiff "$DMG_WINDOW_LEFT" "$DMG_WINDOW_TOP" "$DMG_WINDOW_WIDTH" "$DMG_WINDOW_HEIGHT" \
        "$DMG_ICON_SIZE" "${DMG_POSITIONS[@]}" >"$WORK/dmg-window.log" 2>&1 || return 1
    for i in $(seq 1 80); do   # Finder writes .DS_Store a moment after the window closes
        if [ -f "$mount/.DS_Store" ] && LC_ALL=C grep -a -q bwsp "$mount/.DS_Store" \
            && LC_ALL=C grep -a -q Iloc "$mount/.DS_Store"; then
            break
        fi
        nap 0.25
    done
    if [ ! -f "$mount/.DS_Store" ]; then
        echo "Finder did not save the layout (.DS_Store) within 20 seconds." >>"$WORK/dmg-window.log"
        return 1
    fi
    check_dmg_layout fix "$mount/.DS_Store" >>"$WORK/dmg-window.log" 2>&1
}

# sign_app APP: ad-hoc signs APP and checks the signature. Every Mach-O file in the runtime is
# signed on its own first (libraries and extension modules, then the executables). The app is then
# signed WITHOUT --deep, which would re-sign them all again and drop the entitlements below. The
# bundled python needs disable-library-validation: the hardened runtime otherwise refuses its ad-hoc
# signed extension modules. Ad-hoc on purpose: a personal "Apple Development" certificate does not
# help other Macs and can trigger keychain prompts.
sign_app() {
    local app="$1" runtime="$1/Contents/Resources/runtime" list="$WORK/runtime-macho.txt" f signed=0
    # Clear extended attributes (quarantine, Finder info) first.
    xattr -cr "$app" || warn "Some extended attributes could not be removed (the signature check below decides)."
    if [ -d "$runtime" ]; then
        : >"$list"
        while IFS= read -r f; do
            if file -b "$f" | grep -q 'Mach-O'; then
                printf '%s\n' "$f" >>"$list"
            fi
        done < <(find "$runtime" -type f \( -name '*.so' -o -name '*.dylib' -o -perm -u+x \))
        while IFS= read -r f; do   # libraries and modules first
            case "$f" in */bin/* | "$runtime"/ffprobe*) continue ;; esac
            bounded 120 codesign --force --sign - --options runtime "$f" >/dev/null 2>&1 || die "Could not sign $f."
            signed=$((signed + 1))
        done <"$list"
        while IFS= read -r f; do   # then the executables
            case "$f" in
                */bin/*) bounded 120 codesign --force --sign - --options runtime \
                    --entitlements "$PACKAGING_DIR/runtime.entitlements" "$f" >/dev/null 2>&1 || die "Could not sign $f." ;;
                "$runtime"/ffprobe*) bounded 120 codesign --force --sign - --options runtime "$f" >/dev/null 2>&1 \
                    || die "Could not sign $f." ;;
                *) continue ;;
            esac
            signed=$((signed + 1))
        done <"$list"
        say "Signed $signed Mach-O files in the runtime (ad-hoc, hardened runtime)."
        bounded 300 codesign --force --sign - --options runtime "$app" || die "Code signing failed."
    else
        bounded 300 codesign --force --deep --sign - --options runtime "$app" || die "Code signing failed."
    fi
    bounded 300 codesign --verify --deep --strict --verbose=2 "$app" || die "The signature of $app did not verify."
}

# thin_app SRC DEST ARCH: a copy of SRC for one chip type only: the other chip type's python is left
# out and the app binary and ffprobe are thinned with lipo. Then signed again.
thin_app() {
    local src="$1" dest="$2" arch="$3" other f archs
    case "$arch" in arm64) other="x86_64" ;; *) other="arm64" ;; esac
    rm -rf "$dest"
    mkdir -p "$(dirname "$dest")"
    bounded 600 "${COPY[@]}" "$src" "$dest" || die "Could not copy the app for the $arch build."
    rm -rf "$dest/Contents/Resources/runtime/python-$other" "$dest/Contents/Resources/runtime/ffprobe-$other"
    for f in "$dest/Contents/MacOS/$PRODUCT" "$dest/Contents/Resources/runtime/ffprobe"; do
        [ -f "$f" ] || continue
        archs=" $(lipo -archs "$f" 2>/dev/null || true) "
        case "$archs" in
            *" $arch "*) ;;
            *) die "$f has no $arch code (it has:$archs)." ;;
        esac
        case "$archs" in
            *" $other "*)
                bounded 120 lipo "$f" -thin "$arch" -output "$f.thin" || die "lipo could not thin $f to $arch."
                mv -f "$f.thin" "$f"
                chmod 755 "$f" ;;
        esac
    done
    sign_app "$dest"
}

# mb KILOBYTES: "12.3 MB"
mb() { awk -v k="$1" 'BEGIN { printf "%.1f MB", k / 1024 }'; }

# report_sizes APP LABEL BUDGET_MB: what each part of APP weighs; stops the build when the runtime
# is over BUDGET_MB.
report_sizes() {
    local app="$1" label="$2" budget_mb="$3" res="$1/Contents/Resources" f kb runtime_kb=0 total_kb
    say "Sizes ($label):"
    printf '  %-28s %10s\n' "app binary" "$(mb "$(du -sk "$app/Contents/MacOS" | cut -f1)")"
    printf '  %-28s %10s\n' "engine" "$(mb "$(du -sk "$res/engine" | cut -f1)")"
    if [ -d "$res/runtime" ]; then
        for f in "$res/runtime"/*; do
            [ -e "$f" ] || continue
            kb="$(du -sk "$f" | cut -f1)"
            printf '  %-28s %10s\n' "runtime/$(basename "$f")" "$(mb "$kb")"
        done
        runtime_kb="$(du -sk "$res/runtime" | cut -f1)"
    fi
    total_kb="$(du -sk "$app" | cut -f1)"
    printf '  %-28s %10s\n' "everything else" "$(mb $((total_kb - runtime_kb - $(du -sk "$app/Contents/MacOS" | cut -f1) - $(du -sk "$res/engine" | cut -f1))))"
    printf '  %-28s %10s\n' "app total" "$(mb "$total_kb")"
    if [ "$runtime_kb" -gt $((budget_mb * 1024)) ]; then
        die "The bundled runtime of the $label app is $(mb "$runtime_kb"), over its ${budget_mb} MB budget. Check what fetch-runtime.sh downloaded and what the pruning above keeps (or raise PLEXFIXER_RUNTIME_BUDGET_MB on purpose)."
    fi
}

# stop_release_copy: stops anything still running from the release-check copy.
RELEASE_COPY=""
stop_release_copy() {
    local pid
    [ -n "$RELEASE_COPY" ] || return 0
    for pid in $(pgrep -f "$RELEASE_COPY/Contents/MacOS/" 2>/dev/null || true); do kill "$pid" 2>/dev/null || true; done
    nap 1
    for pid in $(pgrep -f "$RELEASE_COPY/Contents/MacOS/" 2>/dev/null || true); do kill -9 "$pid" 2>/dev/null || true; done
    return 0
}

# has_gui_session: true when this login has a desktop (Aqua) session, so the app can draw windows.
has_gui_session() {
    case "${PLEXFIXER_RELEASE_CHECK_GUI:-auto}" in
        1) return 0 ;;
        0) return 1 ;;
    esac
    [ "$(launchctl managername 2>/dev/null || true)" = "Aqua" ]
}

# find_crash_report MARKER: prints the first crash report of $PRODUCT that macOS wrote after the
# file MARKER was made (ReportCrash names them MediaFixer-<date>.ips, older macOS *.crash).
find_crash_report() {
    local marker="$1" dir="${PLEXFIXER_CRASH_REPORT_DIR:-$HOME/Library/Logs/DiagnosticReports}" found
    [ -d "$dir" ] || return 1
    found="$(find "$dir" -maxdepth 1 -type f \( -name "$PRODUCT-*.ips" -o -name "${PRODUCT}_*.crash" -o -name "$PRODUCT-*.crash" \) \
        -newer "$marker" 2>/dev/null | head -n 1)"
    [ -n "$found" ] || return 1
    printf '%s\n' "$found"
}

# release_check APP LABEL: launch a copy of APP once, the way a user would (through Launch Services,
# with a test data folder so nothing of yours is read), let it open its About window and quit, then
# verify the copy's signature again. Running the app must not change a single file inside it: a
# __pycache__ written by the bundled python shows up as "file added" and breaks Gatekeeper.
# The launch itself is judged separately: `open` must succeed, no crash report may appear, and in a
# desktop session the About window snapshot must exist (an app that crashes on launch draws none).
release_check() {
    local app="$1" label="$2" dir="$WORK/release-check" out rc=0 shot=0 crash="" waited=0
    local limit="${PLEXFIXER_RELEASE_CHECK_TIMEOUT:-120}" crash_wait="${PLEXFIXER_CRASH_REPORT_WAIT:-15}"
    rm -rf "$dir"
    mkdir -p "$dir/home" "$dir/shots"
    RELEASE_COPY="$dir/$APP_NAME.app"
    bounded 600 ditto "$app" "$RELEASE_COPY" || die "Could not copy the $label app for the release check."
    : >"$dir/launch-marker"
    nap 1.1   # crash reports must be strictly newer than the marker, even on a one-second clock
    bounded "$limit" open -n -W --env PLEXFIXER_APP_SHOW=about --env "PLEXFIXER_APP_SNAPSHOT_DIR=$dir/shots" \
        --env "PLEXFIXER_HOME=$dir/home" --env PLEXFIXER_NO_UPDATE_CHECK=1 "$RELEASE_COPY" >"$dir/open.log" 2>&1 \
        || rc=$?
    stop_release_copy
    if ls "$dir/shots"/*.png >/dev/null 2>&1; then shot=1; fi

    # A crash report is written a few seconds after the crash: wait for one when the app quit
    # without drawing anything.
    crash="$(find_crash_report "$dir/launch-marker" || true)"
    if [ -z "$crash" ] && [ "$shot" = 0 ] && [ "$rc" != 142 ]; then
        while [ -z "$crash" ] && [ "$waited" -lt "$crash_wait" ]; do
            nap 1
            waited=$((waited + 1))
            crash="$(find_crash_report "$dir/launch-marker" || true)"
        done
    fi
    if [ -n "$crash" ]; then
        sed -n '1,40p' "$crash" >&2 2>/dev/null || true
        die "The $label app CRASHED during the release check. Crash report: $crash"
    fi
    case "$rc" in
        0) ;;
        142)
            if [ "$shot" = 1 ]; then
                warn "The $label app drew its About window but did not quit on its own within $limit seconds; it was stopped."
            elif has_gui_session; then
                die "The $label app did not draw its About window or quit within $limit seconds (it hung on launch); it was stopped. No crash report was found."
            else
                warn "The $label app did not quit on its own within $limit seconds and drew nothing (no desktop session?); it was stopped."
            fi ;;
        *)
            sed 's/^/  open: /' "$dir/open.log" >&2 || true
            die "macOS could not launch the $label app for the release check ('open' exited with status $rc, see above)." ;;
    esac
    if [ "$shot" = 0 ] && [ "$rc" = 0 ]; then
        if has_gui_session; then
            die "The $label app quit without drawing its About window during the release check. It most likely crashed on launch (no crash report turned up within $crash_wait seconds in ${PLEXFIXER_CRASH_REPORT_DIR:-~/Library/Logs/DiagnosticReports})."
        fi
        warn "The $label app did not draw its About window during the release check (no desktop session, so this was not treated as a failure)."
    fi

    out="$(bounded 300 codesign --verify --deep --strict --verbose=2 "$RELEASE_COPY" 2>&1)" \
        || { printf '%s\n' "$out" >&2; die "After one launch the $label app's signature no longer verifies (see above)."; }
    case "$out" in
        *"file added"* | *"file modified"* | *"file missing"*) printf '%s\n' "$out" >&2
            die "Launching the $label app once changed files inside it (see above)." ;;
    esac
    if [ -n "$(find "$RELEASE_COPY" -name '__pycache__' -print -quit)" ]; then
        die "Launching the $label app once wrote a __pycache__ folder into it: $(find "$RELEASE_COPY" -name '__pycache__' -print -quit)"
    fi
    if [ -x "$LSREGISTER" ]; then bounded 60 "$LSREGISTER" -u "$RELEASE_COPY" >/dev/null 2>&1 || true; fi
    rm -rf "$dir"
    RELEASE_COPY=""
    if [ "$shot" = 1 ]; then
        say "Release check ($label): launched once, drew its About window, no crash, still verifies, no __pycache__."
    else
        say "Release check ($label): launched once, no crash report, still verifies, no __pycache__ (About window not checked)."
    fi
}

# build_swift: builds $PRODUCT for $ARCHS. A plain build that fails for both chip types tries this
# Mac's own chip only; a release build (--dmg or PLEXFIXER_RELEASE_CHECK=1) stops instead, so a
# release can never quietly ship one chip type.
build_swift() {
    local native
    set_build_args "$ARCHS"
    if bounded 1800 swift "${BUILD_ARGS[@]}"; then return 0; fi
    native="$(uname -m)"
    [ "$ARCHS" != "$native" ] || die "The Swift build failed (see the messages above)."
    if [ "${STRICT_ARCHS:-0}" = 1 ]; then
        die "The Swift build for '$ARCHS' failed (see the messages above). A release build (--dmg or
       PLEXFIXER_RELEASE_CHECK=1) must contain every chip type, so it does not fall back to this Mac's
       own ($native). Fix the build, or set PLEXFIXER_ARCHS=$native on purpose for a one-chip build."
    fi
    warn "The build for '$ARCHS' failed. Trying this Mac's own chip type ($native) only;
         Macs with the other chip type will not be able to run this build."
    ARCHS="$native"
    set_build_args "$ARCHS"
    bounded 1800 swift "${BUILD_ARGS[@]}" || die "The Swift build failed (see the messages above)."
}

# check_built_archs BUILT: in a release build, every chip type asked for must be in the binary.
check_built_archs() {
    local built=" $1 " arch
    [ "${STRICT_ARCHS:-0}" = 1 ] || return 0
    for arch in $ARCHS; do
        case "$built" in
            *" $arch "*) ;;
            *) die "The app was built for '$1' but this release build asked for '$ARCHS' ($arch is missing)." ;;
        esac
    done
}

# move_aside_old_dmgs: moves the disk images of an earlier build ($DIST_DIR/$DMG_BASE*.dmg) into
# $WORK/old-dmgs/<time>/, so dist/ only ever holds images from this build (a stale per-chip image
# next to fresh ones could be uploaded by mistake). Nothing is deleted.
move_aside_old_dmgs() {
    local f dest="" moved=""
    [ -d "$DIST_DIR" ] || return 0
    for f in "$DIST_DIR/$DMG_BASE"*.dmg "$DIST_DIR/.$DMG_BASE"*.partial; do
        [ -e "$f" ] || [ -L "$f" ] || continue
        if [ -z "$dest" ]; then
            dest="$WORK/old-dmgs/$(date '+%Y-%m-%d %H.%M.%S')"
            mkdir -p "$dest" || die "Could not make $dest for the older disk images."
        fi
        mv -f "$f" "$dest/" || die "Could not move the older disk image $f out of $DIST_DIR."
        moved="$moved
         $(basename "$f")"
    done
    if [ -n "$moved" ]; then
        say "Moved the disk images of an earlier build to $dest:$moved"
    fi
    return 0
}

# write_dmg_readme DEST VARIANT: writes the disk image's Read Me for VARIANT (universal, arm64 or
# x86_64): the packaging Read Me with its @CHIP_NOTE@ line replaced by which Macs this image runs on.
write_dmg_readme() {
    local dest="$1" variant="$2" note universal="$DMG_BASE.dmg" arm="$DMG_BASE-arm64.dmg"
    case "$variant" in
        universal) note="   Nothing else. Media Fixer runs on any Mac with macOS 14 (Sonoma) or
   later, Apple silicon or Intel. Everything it needs is inside the app." ;;
        arm64) note="   A Mac with Apple silicon (M1 or newer) and macOS 14 (Sonoma) or
   later. This copy is for Apple silicon only: it does NOT run on Intel
   Macs. For an Intel Mac, or if you are not sure which chip your Mac
   has, use \"$universal\" instead (it runs on both).
   To check: Apple menu > About This Mac shows \"Chip: Apple M...\" on
   Apple silicon and \"Processor: ... Intel ...\" on an Intel Mac.
   Everything else it needs is inside the app." ;;
        x86_64) note="   An Intel Mac with macOS 14 (Sonoma) or later. This copy is for
   Intel Macs only. For a Mac with Apple silicon (M1 or newer), use
   \"$arm\" or \"$universal\" instead (\"$universal\"
   runs on both; use it if you are not sure which chip your Mac has).
   To check: Apple menu > About This Mac shows \"Chip: Apple M...\" on
   Apple silicon and \"Processor: ... Intel ...\" on an Intel Mac.
   Everything else it needs is inside the app." ;;
        *) die "write_dmg_readme: unknown variant '$variant'." ;;
    esac
    MF_CHIP_NOTE="$note" awk '
        /^[ \t]*@CHIP_NOTE@[ \t]*$/ { print ENVIRON["MF_CHIP_NOTE"]; found++; next }
        { print }
        END { exit found == 1 ? 0 : 1 }' "$PACKAGING_DIR/$README_NAME" >"$dest" \
        || die "$PACKAGING_DIR/$README_NAME must have exactly one @CHIP_NOTE@ line (where the supported Macs are named)."
}

# Tests source this file with MEDIAFIXER_BUILD_APP_LIB=1 to use the functions above without building.
if [ "${MEDIAFIXER_BUILD_APP_LIB:-0}" = 1 ]; then
    return 0 2>/dev/null || exit 0
fi

# ---------------------------------------------------------------------------------------------
DO_INSTALL=0
DO_DMG=0
DO_OPEN=0
DO_PERSONAL=0
DO_RUNTIME=1
for arg in "$@"; do
    case "$arg" in
        --install) DO_INSTALL=1 ;;
        --dmg) DO_DMG=1 ;;
        --open) DO_OPEN=1 ;;
        --personal-fixes) DO_PERSONAL=1 ;;
        --no-runtime) DO_RUNTIME=0 ;;
        -h | --help) usage; exit 0 ;;
        *) usage >&2; die "Unknown option: $arg" ;;
    esac
done

# The work folders must be outside any cloud-synced folder and outside the project folder.
for dir in "$SCRATCH" "$BUILD_DIR"; do
    case "$dir/" in
        /*) ;;
        *) die "Please give an absolute path (got '$dir')." ;;
    esac
    case "$dir/" in
        "$PROJECT_DIR/"* | *"/Mobile"?"Documents/"* | *"/Library/CloudStorage/"*)
            die "'$dir' is inside a cloud-synced folder or the project folder. Builds there break code signing; set PLEXFIXER_SCRATCH to a local folder such as ~/Library/Caches/MediaFixerBuild." ;;
    esac
done
for arch in $ARCHS; do
    case "$arch" in
        arm64 | x86_64) ;;
        *) die "PLEXFIXER_ARCHS may only list arm64 and x86_64 (got '$arch')." ;;
    esac
done
[ -n "${ARCHS// /}" ] || ARCHS="$(uname -m)"
RELEASE_CHECK="${PLEXFIXER_RELEASE_CHECK:-$DO_DMG}"
STRICT_ARCHS=0   # a release build never falls back to one chip type
if [ "$DO_DMG" = 1 ] || [ "$RELEASE_CHECK" = 1 ]; then STRICT_ARCHS=1; fi
DMG_BASE="Media-Fixer"   # the release asset names: Media-Fixer.dmg, Media-Fixer-arm64.dmg, ...
[ "$DO_PERSONAL" = 1 ] && DMG_BASE="$APP_NAME (personal)"
# Size budgets, so a fatter runtime or a worse compression cannot slip into a release unnoticed.
# Today: runtime about 210 MB universal (ffprobe alone is 154 MB), universal disk image about 66 MB.
RUNTIME_BUDGET_MB="${PLEXFIXER_RUNTIME_BUDGET_MB:-240}"
DMG_BUDGET_MB="${PLEXFIXER_DMG_BUDGET_MB:-120}"
for budget in "$RUNTIME_BUDGET_MB" "$DMG_BUDGET_MB"; do
    case "$budget" in '' | *[!0-9]*) die "PLEXFIXER_RUNTIME_BUDGET_MB and PLEXFIXER_DMG_BUDGET_MB must be whole numbers of megabytes." ;; esac
done

# ---------------------------------------------------------------------------------------------
step "Checking what the build needs"
for tool in swift codesign xattr ditto plutil hdiutil perl sips; do
    command -v "$tool" >/dev/null 2>&1 || die "'$tool' was not found. Install Xcode (or run: xcode-select --install) and try again."
done
[ -f "$PACKAGE_PATH/Package.swift" ] || die "There is no Swift package at $PACKAGE_PATH (Package.swift is missing)."
[ -f "$PROJECT_DIR/plexfixer/__init__.py" ] || die "The Python engine was not found at $PROJECT_DIR/plexfixer."
if [ "$DO_PERSONAL" = 1 ]; then
    [ -f "$PROJECT_DIR/fixes.json" ] || die "--personal-fixes was given but $PROJECT_DIR/fixes.json was not found."
fi
[ -f "$PACKAGING_DIR/Info.plist" ] || die "$PACKAGING_DIR/Info.plist was not found."
plutil -lint "$PACKAGING_DIR/Info.plist" >/dev/null || die "$PACKAGING_DIR/Info.plist is not a valid property list."
if [ -n "$(find "$PROJECT_DIR/plexfixer" -name '*.icloud' -print -quit)" ]; then
    die "Some engine files are still cloud placeholders and not downloaded. Open the plexfixer folder in Finder, choose Download Now, then try again."
fi
conflicts="$(find "$PROJECT_DIR/plexfixer" -name '* [0-9].py' -print)"
[ -z "$conflicts" ] || warn "These look like sync conflict copies and will be bundled too:
$conflicts"
[ "$DO_INSTALL" = 1 ] && check_install_target
mkdir -p "$WORK" "$BUILD_DIR"
if [ ! -f "$PACKAGING_DIR/AppIcon.icns" ] || [ ! -f "$PACKAGING_DIR/AppIcon-1024.png" ]; then
    say "The app icon is missing; drawing it now."
    bounded 300 env "PLEXFIXER_SCRATCH=$SCRATCH" swift "$SCRIPT_DIR/make-icon.swift" "$PACKAGING_DIR" \
        || die "Could not make the app icon."
fi
if [ "$DO_DMG" = 1 ]; then
    [ -f "$PACKAGING_DIR/$README_NAME" ] || die "$PACKAGING_DIR/$README_NAME was not found."
    write_dmg_readme "$WORK/readme-check.txt" universal   # stops early when its @CHIP_NOTE@ line is missing
    if [ ! -f "$PACKAGING_DIR/dmg-background.tiff" ]; then
        say "The disk image background is missing; drawing it now."
        bounded 300 swift "$SCRIPT_DIR/make-dmg-background.swift" "$PACKAGING_DIR" \
            || die "Could not make the disk image background."
    fi
fi
say "Package:  $PACKAGE_PATH"
say "Build:    $BUILD_DIR"
say "Staging:  $STAGE"

# ---------------------------------------------------------------------------------------------
step "Building $PRODUCT (release, $ARCHS)"
build_swift
BIN_DIR="$(bounded 300 swift "${BUILD_ARGS[@]}" --show-bin-path | tail -n 1)"
BINARY="$BIN_DIR/$PRODUCT"
[ -x "$BINARY" ] || die "The build finished but $BINARY is missing."
BUILT_ARCHS="$(lipo -archs "$BINARY" 2>/dev/null || echo "unknown")"
say "Built $BINARY ($BUILT_ARCHS)"
check_built_archs "$BUILT_ARCHS"

# ---------------------------------------------------------------------------------------------
step "Assembling $APP_NAME.app"
case "$APP" in
    "$WORK/stage/"*.app) ;;
    *) die "Unexpected staging path: $APP" ;;
esac
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/engine"
COPY=(ditto --norsrc --noextattr --noacl --noqtn)
"${COPY[@]}" "$BINARY" "$APP/Contents/MacOS/$PRODUCT"
"${COPY[@]}" "$PACKAGING_DIR/Info.plist" "$APP/Contents/Info.plist"
"${COPY[@]}" "$PACKAGING_DIR/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"
printf 'APPL????' >"$APP/Contents/PkgInfo"

# Translations: MacApp/Resources/<language>.lproj (Localizable.strings, InfoPlist.strings) go into
# Contents/Resources. SwiftUI and String(localized:) look strings up in Bundle.main, so the app
# shows a language as soon as its .lproj is here and Info.plist lists it under CFBundleLocalizations.
LPROJS=""
for lproj in "$MACAPP_DIR/Resources/"*.lproj; do
    [ -d "$lproj" ] || continue
    for strings in "$lproj"/*.strings; do
        [ -f "$strings" ] || continue
        plutil -lint "$strings" >/dev/null || die "$strings is not a valid .strings file."
    done
    "${COPY[@]}" "$lproj" "$APP/Contents/Resources/$(basename "$lproj")"
    LPROJS="$LPROJS $(basename "$lproj" .lproj)"
done
[ -n "$LPROJS" ] || die "No translations found in $MACAPP_DIR/Resources (expected en.lproj)."
say "Languages:$LPROJS"
if compile_icon_catalog; then
    say "Icon:     AppIcon.icns + Assets.car (asset catalog)"
else
    warn "Could not compile the icon asset catalog (needs Xcode's actool; details: $WORK/actool.log).
         Using AppIcon.icns only."
    /usr/libexec/PlistBuddy -c 'Delete :CFBundleIconName' "$APP/Contents/Info.plist" >/dev/null 2>&1 || true
fi

# The Python engine (all subpackages, without bytecode caches or Finder litter).
ENGINE_DIR="$APP/Contents/Resources/engine"
bounded 300 "${COPY[@]}" "$PROJECT_DIR/plexfixer" "$ENGINE_DIR/plexfixer" || die "Could not copy the engine."
find "$ENGINE_DIR" \( -name '__pycache__' -o -name '*.pyc' -o -name '*.pyo' -o -name '.DS_Store' -o -name '._*' \) \
    -prune -exec rm -rf {} +
bounded 120 diff -rq -x '__pycache__' -x '*.pyc' -x '*.pyo' -x '.DS_Store' -x '._*' \
    "$PROJECT_DIR/plexfixer" "$ENGINE_DIR/plexfixer" || die "The engine copy does not match the project's plexfixer folder."
say "Engine:   $(find "$ENGINE_DIR/plexfixer" -name '*.py' | wc -l | tr -d ' ') Python files in Contents/Resources/engine/plexfixer"

# The owner's own fixes.json is personal: bundled only on request.
if [ "$DO_PERSONAL" = 1 ]; then
    "${COPY[@]}" "$PROJECT_DIR/fixes.json" "$APP/Contents/Resources/fixes.seed.json"
    say "Fixes:    your fixes.json is bundled as fixes.seed.json (personal build: keep it private)"
else
    say "Fixes:    none bundled (public build)"
fi

# SwiftPM resource bundles (made when a target has resources) go into Contents/Resources.
RESOURCE_BUNDLES=""
for bundle in "$BIN_DIR"/*.bundle; do
    [ -d "$bundle" ] || continue
    name="$(basename "$bundle")"
    "${COPY[@]}" "$bundle" "$APP/Contents/Resources/$name"
    RESOURCE_BUNDLES="$RESOURCE_BUNDLES $name"
    say "Resource bundle: $name"
    # Swift 6 SwiftPM's Bundle.module checks Contents/Resources first. Older SwiftPM versions
    # looked only next to the .app and then in the build folder, whose path is then baked into
    # the binary: warn about that case.
    if LC_ALL=C grep -a -q -F "$BIN_DIR/$name" "$BINARY"; then
        warn "The app looks up $name through SwiftPM's Bundle.module. Inside the .app that only works
         while this build folder exists ($BIN_DIR). The app should load it from
         Bundle.main.resourceURL (Contents/Resources) instead."
    fi
done
if [ -d "$BIN_DIR/PackageFrameworks" ] && [ -n "$(ls -A "$BIN_DIR/PackageFrameworks")" ]; then
    warn "The build made dynamic frameworks ($(ls "$BIN_DIR/PackageFrameworks" | tr '\n' ' ')). This script
         does not bundle frameworks; keep the app's package targets static (the default)."
fi

# ---------------------------------------------------------------------------------------------
# The bundled runtime: a standalone Python per chip type plus one universal ffprobe.
RUNTIME_DIR="$APP/Contents/Resources/runtime"
if [ "$DO_RUNTIME" = 1 ]; then
    step "Bundling Python and ffprobe"
    RUNTIME_CACHE="$(normpath "${PLEXFIXER_RUNTIME_CACHE:-$DEFAULT_SCRATCH/mediafixer-runtime}")"
    bounded 3000 "$SCRIPT_DIR/fetch-runtime.sh" "$RUNTIME_CACHE" || die "Could not fetch the Python and ffprobe runtime (use --no-runtime for a slim build)."
    mkdir -p "$RUNTIME_DIR"
    for arch in $ARCHS; do
        bounded 600 "${COPY[@]}" "$RUNTIME_CACHE/python-$arch" "$RUNTIME_DIR/python-$arch" || die "Could not copy python-$arch."
        py="$RUNTIME_DIR/python-$arch"
        # Keep only what the engine needs (it is standard library only). pip's launchers carry the
        # build machine's paths, so the bin folder keeps just the interpreter.
        find "$py/bin" -mindepth 1 -maxdepth 1 ! -name 'python3' ! -name 'python3.12' ! -name 'python' -exec rm -rf {} +
        rm -rf "$py/share" "$py/include" "$py/lib/pkgconfig" "$py/lib/itcl"* "$py/lib/tcl"* "$py/lib/tk"* "$py/lib/thread"* \
            "$py/lib/libtcl"* "$py/lib/libtk"* "$py/lib/python3.12/site-packages" \
            "$py/lib/python3.12/test" "$py/lib/python3.12/idlelib" "$py/lib/python3.12/tkinter" \
            "$py/lib/python3.12/ensurepip" "$py/lib/python3.12/turtledemo" "$py/lib/python3.12/turtle.py" \
            "$py/lib/python3.12/lib2to3" "$py/lib/python3.12/config-3.12-darwin" \
            "$py/lib/python3.12/distutils/tests" "$py/lib/python3.12/unittest/test"
        find "$py/lib/python3.12/lib-dynload" -name '_tkinter*' -delete 2>/dev/null || true
        # The interpreter is linked statically, so libpython3.12.dylib (about 17 MB per chip type) is
        # unused. Removed only when otool confirms python3.12 does not load it.
        if [ -f "$py/lib/libpython3.12.dylib" ]; then
            py_links="$(otool -L "$py/bin/python3.12" 2>/dev/null || true)"   # (no `| grep -q`: with pipefail it can miss)
            case "$py_links" in
                *libpython*) say "python-$arch: python3.12 loads libpython3.12.dylib; keeping it" ;;
                "") warn "otool could not read python-$arch/bin/python3.12; keeping libpython3.12.dylib" ;;
                *) rm -f "$py/lib/libpython3.12.dylib" ;;
            esac
        fi
        find "$py" \( -name '__pycache__' -o -name '*.pyc' -o -name '.DS_Store' \) -prune -exec rm -rf {} +
        mkdir -p "$py/lib/python3.12/site-packages"   # an empty one keeps python's startup quiet
    done
    # ffprobe: one file that runs on both chip types (lipo), or each chip type's own copy.
    case "$ARCHS" in
        *arm64*x86_64* | *x86_64*arm64*) ;;
        *)  # a single chip type: just its own ffprobe
            "${COPY[@]}" "$RUNTIME_CACHE/ffprobe-${ARCHS// /}" "$RUNTIME_DIR/ffprobe" ;;
    esac
    if [ -f "$RUNTIME_DIR/ffprobe" ]; then
        say "ffprobe:  $(lipo -archs "$RUNTIME_DIR/ffprobe" 2>/dev/null || echo "$ARCHS")"
    elif bounded 120 lipo -create "$RUNTIME_CACHE/ffprobe-arm64" "$RUNTIME_CACHE/ffprobe-x86_64" -output "$RUNTIME_DIR/ffprobe" 2>/dev/null; then
        say "ffprobe:  universal ($(lipo -archs "$RUNTIME_DIR/ffprobe"))"
    else
        rm -f "$RUNTIME_DIR/ffprobe"
        warn "lipo could not merge the two ffprobe builds; bundling one per chip type instead."
        "${COPY[@]}" "$RUNTIME_CACHE/ffprobe-arm64" "$RUNTIME_DIR/ffprobe-arm64"
        "${COPY[@]}" "$RUNTIME_CACHE/ffprobe-x86_64" "$RUNTIME_DIR/ffprobe-x86_64"
    fi
    chmod -R u+rwX,go+rX,go-w "$RUNTIME_DIR"
    say "Runtime:  $(du -sh "$RUNTIME_DIR" | cut -f1 | tr -d ' ') in Contents/Resources/runtime ($(cat "$RUNTIME_CACHE/READY" | cut -d';' -f1-2))"
else
    say "Runtime:  not bundled (--no-runtime): the app will need Python 3.9+ and, optionally, ffprobe on the Mac"
fi

chmod -R u+rwX,go+rX,go-w "$APP"
chmod 755 "$APP/Contents/MacOS/$PRODUCT"

# ---------------------------------------------------------------------------------------------
step "Checking the bundled engine starts"
CHECK_HOME="$WORK/engine-check-home"
ENGINE_DIR_REAL="$(cd -P "$ENGINE_DIR" && pwd -P)" || die "The engine folder $ENGINE_DIR is missing."
CHECK_LOG="$WORK/engine-check.log"
mkdir -p "$CHECK_HOME"
: >"$CHECK_LOG"
# The same environment the app gives the engine .
ENGINE_ENV=(env -i "HOME=$HOME" "PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin" "PYTHONPATH=$ENGINE_DIR"
    "PLEXFIXER_HOME=$CHECK_HOME" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1)
PYTHONS_OK=""
OLDEST_PY=""
OLDEST_VER=""
for py in /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
    [ -x "$py" ] || continue
    if ! ver="$(cd "$WORK" && bounded 60 "$py" -B -c \
        'import sys; print("%d.%d" % sys.version_info[:2]); sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null)"; then
        say "  $py: not Python 3.9 or newer, skipped"
        continue
    fi
    # Run from a neutral folder so only the bundled copy of plexfixer can be imported.
    # Compare real paths: Python reports the module's path in its own normal form.
    where="$(cd "$WORK" && bounded 60 "${ENGINE_ENV[@]}" "$py" -B -c 'import os, plexfixer; print(os.path.realpath(plexfixer.__file__))' 2>>"$CHECK_LOG")" \
        || die "Python $ver ($py) could not import the bundled engine. Details: $CHECK_LOG"
    case "$where" in
        "$ENGINE_DIR_REAL/"*) ;;
        *) die "Python $ver imported plexfixer from $where instead of the app." ;;
    esac
    (cd "$WORK" && bounded 60 "${ENGINE_ENV[@]}" "$py" -B -m plexfixer --help) >>"$CHECK_LOG" 2>&1 \
        || die "'python3 -m plexfixer --help' failed with Python $ver ($py). Details: $CHECK_LOG"
    if [ -f "$ENGINE_DIR/plexfixer/tv/__main__.py" ]; then
        (cd "$WORK" && bounded 60 "${ENGINE_ENV[@]}" "$py" -B -m plexfixer.tv --help) >>"$CHECK_LOG" 2>&1 \
            || die "'python3 -m plexfixer.tv --help' failed with Python $ver ($py). Details: $CHECK_LOG"
    fi
    PYTHONS_OK="$PYTHONS_OK $ver"
    if [ -z "$OLDEST_PY" ] || ver_gt "$OLDEST_VER" "$ver"; then
        OLDEST_PY="$py"
        OLDEST_VER="$ver"
    fi
done
HOST_PY="$OLDEST_PY"   # also runs dmg-dsstore.py (empty when no Python 3.9+ was found)
if [ -z "$OLDEST_PY" ]; then
    warn "No Python 3.9 or newer was found on this Mac, so the engine could not be test-started."
else
    # Every module must at least parse with the oldest Python found (the engine supports 3.9+).
    SEED_ARG=""
    [ -f "$APP/Contents/Resources/fixes.seed.json" ] && SEED_ARG="$APP/Contents/Resources/fixes.seed.json"
    (cd "$WORK" && bounded 120 "$OLDEST_PY" -B - "$ENGINE_DIR/plexfixer" "$SEED_ARG") \
        >>"$CHECK_LOG" 2>&1 <<'PY' || die "The engine check failed with Python $OLDEST_VER ($OLDEST_PY). Details: $CHECK_LOG"
import ast, json, pathlib, sys
bad = []
for path in sorted(pathlib.Path(sys.argv[1]).rglob("*.py")):
    try:
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (SyntaxError, UnicodeDecodeError) as exc:
        bad.append("%s: %s" % (path, exc))
if sys.argv[2]:
    try:
        json.loads(pathlib.Path(sys.argv[2]).read_text(encoding="utf-8"))
    except ValueError as exc:
        bad.append("fixes.seed.json is not valid JSON: %s" % exc)
print("\n".join(bad) if bad else "engine parses with Python %d.%d" % sys.version_info[:2])
sys.exit(1 if bad else 0)
PY
    say "Engine starts with Python$PYTHONS_OK; every module parses with Python $OLDEST_VER."
fi
if [ -n "$(find "$APP" -name '__pycache__' -print -quit)" ]; then
    die "A __pycache__ folder appeared inside the app; it would break the signature."
fi

# ---------------------------------------------------------------------------------------------
step "Signing (ad-hoc)"
sign_app "$APP"
codesign -dv "$APP" 2>&1 | grep -E '^(Identifier|Format|CodeDirectory|Signature)' | sed 's/^/  /' || true
APP_XATTRS="$(xattr -lr "$APP" 2>/dev/null || true)"   # (no `| grep -q`: with pipefail it can miss)
case "$APP_XATTRS" in
    *com.apple.quarantine*) die "The app still carries a quarantine flag after signing." ;;
esac

if [ "$DO_RUNTIME" = 1 ]; then
    # The signed, hardened app's own Python must start, load its extension modules and run the engine.
    case "$(uname -m)" in arm64) NATIVE_PY="$RUNTIME_DIR/python-arm64/bin/python3" ;; *) NATIVE_PY="$RUNTIME_DIR/python-x86_64/bin/python3" ;; esac
    [ -x "$NATIVE_PY" ] || die "This build has no Python for this Mac's chip type ($(uname -m)), so the bundled runtime could not be tested. Include it in PLEXFIXER_ARCHS."
    (cd "$WORK" && bounded 60 env -i "HOME=$HOME" "PYTHONPATH=$ENGINE_DIR" PYTHONDONTWRITEBYTECODE=1 "$NATIVE_PY" -B -c \
        'import sys, ssl, json, sqlite3, ctypes, zlib, bz2, lzma, hashlib, plexfixer; print(sys.version.split()[0], ssl.OPENSSL_VERSION)') \
        || die "The bundled Python could not start or load its modules after signing (it needs the entitlements in runtime.entitlements)."
    (cd "$WORK" && bounded 60 env -i "HOME=$HOME" "PYTHONPATH=$ENGINE_DIR" PYTHONDONTWRITEBYTECODE=1 "$NATIVE_PY" -B -m plexfixer --version) \
        || die "The bundled engine did not run with the bundled Python."
    if [ -x "$RUNTIME_DIR/ffprobe" ]; then
        bounded 60 "$RUNTIME_DIR/ffprobe" -version | head -n 1 || die "The bundled ffprobe did not run."
    fi
fi

BIN_MINOS="$(vtool -show-build "$APP/Contents/MacOS/$PRODUCT" 2>/dev/null | awk '$1 == "minos" { print $2; exit }' || true)"
PLIST_MINOS="$(/usr/libexec/PlistBuddy -c 'Print :LSMinimumSystemVersion' "$APP/Contents/Info.plist" 2>/dev/null || true)"
if [ -n "$BIN_MINOS" ] && [ -n "$PLIST_MINOS" ] && ver_gt "$BIN_MINOS" "$PLIST_MINOS"; then
    warn "The app is built for macOS $BIN_MINOS or later, but Info.plist says $PLIST_MINOS."
fi

# ---------------------------------------------------------------------------------------------
MOUNT_POINT=""
cleanup_mount() {
    stop_release_copy
    if [ -n "$MOUNT_POINT" ]; then
        bounded 60 hdiutil detach "$MOUNT_POINT" >/dev/null 2>&1 \
            || { nap 2; bounded 60 hdiutil detach -force "$MOUNT_POINT" >/dev/null 2>&1; } \
            || warn "Could not unmount $MOUNT_POINT; run: hdiutil detach -force \"$MOUNT_POINT\""
    fi
    return 0
}
trap cleanup_mount EXIT

# make_dmg APP NAME VARIANT: makes $DIST_DIR/NAME from APP (VARIANT: universal, arm64 or x86_64, for
# the Read Me), then mounts it privately and checks it.
make_dmg() {
    local src_app="$1" dmg_name="$2" variant="$3" DMG_STYLED=0 entry STRAYS PROBLEMS HAVE_SETFILE size_mb
    step "Making the disk image $dmg_name"
    [ "$DO_PERSONAL" = 1 ] && warn "This disk image contains your personal fixes.json. Keep it private;
         build the public one without --personal-fixes."
    DMG_ROOT="$WORK/dmg-root"
    DMG_RW="$WORK/dmg-readwrite.dmg"
    DMG_TMP="$WORK/$dmg_name"
    LAYOUT_MOUNT="$WORK/dmg-layout/$APP_NAME"   # Finder names the disk after this folder
    CHECK_MOUNT="$WORK/dmg-check"
    HDI_LOG="$WORK/hdiutil.log"
    rm -rf "$DMG_ROOT" "$DMG_RW" "$DMG_TMP"
    mkdir -p "$DMG_ROOT/.background"
    bounded 300 ditto "$src_app" "$DMG_ROOT/$APP_NAME.app" || die "Could not copy the app for the disk image."
    write_dmg_readme "$DMG_ROOT/$README_NAME" "$variant"
    write_dmg_readme "$WORK/readme-$variant.txt" "$variant"   # what the check below expects
    "${COPY[@]}" "$PACKAGING_DIR/dmg-background.tiff" "$DMG_ROOT/.background/background.tiff"
    ln -s /Applications "$DMG_ROOT/Applications"

    # 1. A read-write image first, so Finder can save the window layout into it.
    size_mb=$(( $(du -sm "$DMG_ROOT" | cut -f1) + 20 ))
    bounded 600 hdiutil create -srcfolder "$DMG_ROOT" -volname "$APP_NAME" -fs HFS+ -format UDRW \
        -size "${size_mb}m" -ov "$DMG_RW" >"$HDI_LOG" 2>&1 \
        || { cat "$HDI_LOG" >&2; die "hdiutil could not create the disk image."; }
    rm -rf "$DMG_ROOT"

    # 2. Mount it where Finder can see it (in the work folder, not /Volumes) and lay out the window.
    case "$(mount)" in   # a mount left over from an interrupted run
        *" on $LAYOUT_MOUNT ("*) bounded 60 hdiutil detach -force "$LAYOUT_MOUNT" >/dev/null 2>&1 || true ;;
    esac
    mkdir -p "$LAYOUT_MOUNT"
    MOUNT_POINT="$LAYOUT_MOUNT"
    bounded 120 hdiutil attach "$DMG_RW" -readwrite -noverify -noautoopen -mountpoint "$LAYOUT_MOUNT" \
        >"$HDI_LOG" 2>&1 || { cat "$HDI_LOG" >&2; die "The disk image could not be mounted."; }
    HAVE_SETFILE=0
    if command -v SetFile >/dev/null 2>&1; then
        HAVE_SETFILE=1
        SetFile -a E "$LAYOUT_MOUNT/$README_NAME" 2>/dev/null || true   # shown as "Read Me First"
    fi
    if [ "${PLEXFIXER_DMG_STYLE:-1}" = 0 ]; then
        say "Window layout skipped (PLEXFIXER_DMG_STYLE=0): the disk opens as a plain window."
    elif style_dmg_window "$LAYOUT_MOUNT"; then
        DMG_STYLED=1
        say "Finder laid out the window: background picture, icon positions, no toolbar."
    else
        warn "Finder could not lay out the disk image window, so it will open as a plain window.
         If macOS asked whether this app may control Finder, allow it and build again
         (System Settings > Privacy & Security > Automation). Details:"
        sed 's/^/         /' "$WORK/dmg-window.log" >&2 || true
    fi
    if [ "$DMG_STYLED" = 0 ]; then
        rm -rf "$LAYOUT_MOUNT/.background" "$LAYOUT_MOUNT/.DS_Store"
    fi
    # Nothing else may ship: while the Finder window was open, someone could have pasted or
    # dropped something into it (a clipboard paste becomes a "Pasted ... .textClipping" file).
    STRAYS=""
    for entry in "$LAYOUT_MOUNT"/* "$LAYOUT_MOUNT"/.[!.]*; do
        [ -e "$entry" ] || [ -L "$entry" ] || continue
        case "$(basename "$entry")" in
            "$APP_NAME.app" | Applications | "$README_NAME" | .DS_Store | .background | .fseventsd) ;;
            *)
                STRAYS="$STRAYS
         $(basename "$entry")"
                rm -rf "$entry"
                ;;
        esac
    done
    [ -z "$STRAYS" ] || warn "Removed from the disk image (not part of Media Fixer; probably put into its
         Finder window while it was open):$STRAYS"
    # The disk's own icon. Added after Finder is done: Finder drops it while laying out the window.
    if [ "$HAVE_SETFILE" = 1 ]; then
        "${COPY[@]}" "$PACKAGING_DIR/AppIcon.icns" "$LAYOUT_MOUNT/.VolumeIcon.icns"
        SetFile -a C "$LAYOUT_MOUNT" 2>/dev/null || true
    fi
    sync
    cleanup_mount
    MOUNT_POINT=""

    # 3. Compress it. ULMO (LZMA, macOS 10.15+) is about a fifth smaller than UDZO zlib-9.
    bounded 900 hdiutil convert "$DMG_RW" -format ULMO -ov -o "$DMG_TMP" >"$HDI_LOG" 2>&1 \
        || { cat "$HDI_LOG" >&2; die "hdiutil could not compress the disk image."; }
    rm -f "$DMG_RW"
    bounded 300 hdiutil verify "$DMG_TMP" >"$HDI_LOG" 2>&1 \
        || { cat "$HDI_LOG" >&2; die "The disk image failed hdiutil verify."; }

    # 4. Mount the final image privately (hidden from Finder) and check what a friend will get.
    case "$(mount)" in
        *" on $CHECK_MOUNT ("*) bounded 60 hdiutil detach -force "$CHECK_MOUNT" >/dev/null 2>&1 || true ;;
    esac
    mkdir -p "$CHECK_MOUNT"
    MOUNT_POINT="$CHECK_MOUNT"
    bounded 120 hdiutil attach "$DMG_TMP" -readonly -nobrowse -noautoopen -mountpoint "$CHECK_MOUNT" >"$HDI_LOG" 2>&1 \
        || { cat "$HDI_LOG" >&2; die "The finished disk image could not be mounted."; }
    PROBLEMS=""
    [ -d "$CHECK_MOUNT/$APP_NAME.app" ] || PROBLEMS="$PROBLEMS; the app is missing"
    [ -L "$CHECK_MOUNT/Applications" ] || PROBLEMS="$PROBLEMS; the Applications shortcut is missing"
    if [ ! -f "$CHECK_MOUNT/$README_NAME" ]; then
        PROBLEMS="$PROBLEMS; $README_NAME is missing"
    elif ! cmp -s "$CHECK_MOUNT/$README_NAME" "$WORK/readme-$variant.txt"; then
        PROBLEMS="$PROBLEMS; $README_NAME is not the $variant one"
    fi
    bounded 300 codesign --verify --deep --strict "$CHECK_MOUNT/$APP_NAME.app" >/dev/null 2>&1 \
        || PROBLEMS="$PROBLEMS; the app's signature does not verify"
    if [ "$DMG_STYLED" = 1 ]; then
        [ -f "$CHECK_MOUNT/.DS_Store" ] && [ -f "$CHECK_MOUNT/.background/background.tiff" ] \
            && check_dmg_layout check "$CHECK_MOUNT/.DS_Store" >>"$WORK/dmg-window.log" 2>&1 \
            || PROBLEMS="$PROBLEMS; the window layout is missing or incomplete (see $WORK/dmg-window.log)"
    fi
    if [ "$DO_PERSONAL" = 0 ] && [ -e "$CHECK_MOUNT/$APP_NAME.app/Contents/Resources/fixes.seed.json" ]; then
        PROBLEMS="$PROBLEMS; a public image contains fixes.seed.json"
    fi
    if [ "$HAVE_SETFILE" = 1 ] && [ ! -f "$CHECK_MOUNT/.VolumeIcon.icns" ]; then
        PROBLEMS="$PROBLEMS; the disk icon is missing"
    fi
    for entry in "$CHECK_MOUNT"/* "$CHECK_MOUNT"/.[!.]*; do
        [ -e "$entry" ] || [ -L "$entry" ] || continue
        case "$(basename "$entry")" in
            "$APP_NAME.app" | Applications | "$README_NAME" | .DS_Store | .background | .fseventsd | .VolumeIcon.icns) ;;
            *) PROBLEMS="$PROBLEMS; unexpected item '$(basename "$entry")'" ;;
        esac
    done
    IMAGE_XATTRS="$(find "$CHECK_MOUNT" ! -type l -exec xattr {} + 2>/dev/null || true)"
    case "$IMAGE_XATTRS" in
        *com.apple.quarantine*) PROBLEMS="$PROBLEMS; something in the image carries a quarantine flag" ;;
    esac
    cleanup_mount
    MOUNT_POINT=""
    [ -z "$PROBLEMS" ] || die "The disk image $dmg_name did not check out:${PROBLEMS#;}."
    if [ "$(du -sk "$DMG_TMP" | cut -f1)" -gt $((DMG_BUDGET_MB * 1024)) ]; then
        die "The disk image $dmg_name is $(mb "$(du -sk "$DMG_TMP" | cut -f1)"), over the ${DMG_BUDGET_MB} MB budget (PLEXFIXER_DMG_BUDGET_MB)."
    fi

    mkdir -p "$DIST_DIR"
    bounded 300 cp "$DMG_TMP" "$DIST_DIR/.$dmg_name.partial" || die "Could not copy the disk image to $DIST_DIR."
    mv -f "$DIST_DIR/.$dmg_name.partial" "$DIST_DIR/$dmg_name"
    rm -f "$DMG_TMP"
    if [ "$DMG_STYLED" = 1 ]; then
        DMG_OUTS+=("$DIST_DIR/$dmg_name|laid-out window")
    else
        DMG_OUTS+=("$DIST_DIR/$dmg_name|plain window")
    fi
    say "$dmg_name ($(mb "$(du -sk "$DIST_DIR/$dmg_name" | cut -f1)")) mounts, its app verifies, and nothing in it is quarantined."
}


DMG_OUTS=()
VARIANTS=""
step "Sizes"
case "$BUILT_ARCHS" in
    *arm64*x86_64* | *x86_64*arm64*) BOTH_ARCHS=1; report_sizes "$APP" "universal" "$RUNTIME_BUDGET_MB" ;;
    *) BOTH_ARCHS=0; report_sizes "$APP" "$BUILT_ARCHS" $((RUNTIME_BUDGET_MB * 55 / 100)) ;;
esac
if [ "$DO_DMG" = 1 ]; then
    if [ "$BOTH_ARCHS" = 1 ]; then
        for arch in arm64 x86_64; do
            step "Making the $arch-only app"
            thin_app "$APP" "$WORK/thin-$arch/$APP_NAME.app" "$arch"
            report_sizes "$WORK/thin-$arch/$APP_NAME.app" "$arch only" $((RUNTIME_BUDGET_MB * 55 / 100))
            VARIANTS="$VARIANTS $arch"
        done
    else
        say "Only $BUILT_ARCHS was built, so there are no per-chip disk images."
    fi
fi

if [ "$RELEASE_CHECK" = 1 ]; then
    step "Release check (launch a copy once, then verify its signature again)"
    NATIVE_ARCH="$(uname -m)"
    case " $BUILT_ARCHS " in
        *" $NATIVE_ARCH "*) release_check "$APP" "$( [ "$BOTH_ARCHS" = 1 ] && echo universal || echo "$BUILT_ARCHS")" ;;
        *) warn "This Mac ($NATIVE_ARCH) cannot run the $BUILT_ARCHS app, so it was not launched." ;;
    esac
    for arch in $VARIANTS; do
        if [ "$arch" = "$NATIVE_ARCH" ]; then
            release_check "$WORK/thin-$arch/$APP_NAME.app" "$arch only"
        else
            say "Release check ($arch only): skipped, this Mac cannot run it natively (its signature was verified)."
        fi
    done
fi

if [ "$DO_DMG" = 1 ]; then
    move_aside_old_dmgs
    if [ "$BOTH_ARCHS" = 1 ]; then
        make_dmg "$APP" "$DMG_BASE.dmg" universal
        for arch in $VARIANTS; do
            make_dmg "$WORK/thin-$arch/$APP_NAME.app" "$DMG_BASE-$arch.dmg" "$arch"
        done
    else
        # One chip type only: never under the universal name, which existing links point to.
        make_dmg "$APP" "$DMG_BASE-${BUILT_ARCHS// /}.dmg" "${BUILT_ARCHS// /}"
    fi
fi

# ---------------------------------------------------------------------------------------------
if [ "$DO_INSTALL" = 1 ]; then
    step "Installing to $INSTALL_DEST"
    mkdir -p "$INSTALL_DIR" || die "Could not create $INSTALL_DIR."
    check_install_target
    if [ -e "$INSTALL_DEST" ]; then
        # Keep the old copy (until the scratch folder is cleaned) instead of deleting it.
        rm -rf "$WORK/previous"
        mkdir -p "$WORK/previous"
        mv "$INSTALL_DEST" "$WORK/previous/$APP_NAME.app" \
            || die "Could not move the old $INSTALL_DEST out of the way (do you have permission to change $INSTALL_DIR?)."
        say "Moved the old copy to $WORK/previous/$APP_NAME.app"
    fi
    bounded 300 ditto "$APP" "$INSTALL_DEST" || die "Could not copy the app to $INSTALL_DIR."
    bounded 300 codesign --verify --deep --strict "$INSTALL_DEST" || die "The installed copy did not verify."
    # Make Finder, Spotlight and Launchpad pick up the new copy (and forget the staging one).
    if [ -x "$LSREGISTER" ]; then
        bounded 60 "$LSREGISTER" -f "$INSTALL_DEST" >/dev/null 2>&1 || true
        bounded 60 "$LSREGISTER" -u "$APP" >/dev/null 2>&1 || true
    fi
fi

# ---------------------------------------------------------------------------------------------
if [ "$DO_OPEN" = 1 ]; then
    target="$APP"
    [ "$DO_INSTALL" = 1 ] && target="$INSTALL_DEST"
    step "Opening $target"
    bounded 60 open "$target" || warn "Could not open $target."
fi

step "Done"
say "App:         $APP"
case "$BUILT_ARCHS" in
    *arm64*x86_64* | *x86_64*arm64*) say "Runs on:     Apple silicon and Intel Macs with macOS 14 or later" ;;
    *arm64*) say "Runs on:     Apple silicon Macs only (not Intel), macOS 14 or later" ;;
    *x86_64*) say "Runs on:     Intel Macs (Apple silicon only through Rosetta), macOS 14 or later" ;;
    *) say "Runs on:     $BUILT_ARCHS" ;;
esac
if [ "$DO_PERSONAL" = 1 ]; then
    say "Fixes:       personal fixes.json bundled (keep this build private)"
else
    say "Fixes:       none bundled (public build)"
fi
[ "$DO_INSTALL" = 1 ] && say "Installed:   $INSTALL_DEST"
for entry in ${DMG_OUTS[@]+"${DMG_OUTS[@]}"}; do
    dmg="${entry%%|*}"
    say "Disk image:  $dmg ($(mb "$(du -sk "$dmg" | cut -f1)"), ${entry#*|})"
done
if [ "$DO_RUNTIME" = 1 ]; then
    say "Runtime:     bundled Python + ffprobe (works on a Mac with no Homebrew or Command Line Tools)"
else
    say "Runtime:     not bundled (slim build)"
fi
say "App size:    $(du -sh "$APP" | cut -f1 | tr -d ' ')"
[ -n "$RESOURCE_BUNDLES" ] && say "Bundles:    $RESOURCE_BUNDLES"
exit 0
