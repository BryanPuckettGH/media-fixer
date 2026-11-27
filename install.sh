#!/bin/bash
# Media Fixer installer for macOS.
#
#   curl -fsSL https://raw.githubusercontent.com/BryanPuckettGH/media-fixer/main/install.sh | bash
#
# Downloads the latest Media Fixer release from GitHub, copies "Media Fixer.app"
# into /Applications (or ~/Applications if /Applications is not writable), and
# opens it. Nothing else on your Mac is changed.
# Made by Bryan at South Florida Media. MIT licensed.
set -euo pipefail

REPO="BryanPuckettGH/media-fixer"
DMG_URL="https://github.com/${REPO}/releases/latest/download/Media-Fixer.dmg"
APP_NAME="Media Fixer.app"
BUNDLE_IDS="com.southfloridamedia.mediafixer com.southfloridamedia.plexfixer com.plexfixer.mac"

say()  { printf '\033[1m==>\033[0m %s\n' "$*"; }
fail() { printf '\033[31mError:\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(uname -s)" = "Darwin" ] || fail "Media Fixer is a Mac app; this installer only runs on macOS."
MAJOR="$(sw_vers -productVersion | cut -d. -f1)"
[ "${MAJOR:-0}" -ge 14 ] || fail "Media Fixer needs macOS 14 (Sonoma) or newer."

DEST="/Applications"
if [ ! -w "$DEST" ]; then
  DEST="$HOME/Applications"
  mkdir -p "$DEST"
fi

WORK="$(mktemp -d -t mediafixer-install)"
MNT="$WORK/mnt"
cleanup() {
  if [ -d "$MNT" ]; then hdiutil detach "$MNT" -quiet >/dev/null 2>&1 || true; fi
  rm -rf "$WORK"
}
trap cleanup EXIT

say "Downloading the latest Media Fixer..."
curl -fL --progress-bar --max-time 600 -o "$WORK/Media-Fixer.dmg" "$DMG_URL" \
  || fail "Download failed. Check your internet connection, or download it from https://github.com/${REPO}/releases"

say "Opening the disk image..."
mkdir -p "$MNT"
hdiutil attach "$WORK/Media-Fixer.dmg" -nobrowse -readonly -mountpoint "$MNT" -quiet \
  || fail "Could not open the downloaded disk image."
[ -d "$MNT/$APP_NAME" ] || fail "The disk image does not contain $APP_NAME."

TARGET="$DEST/$APP_NAME"
if [ -e "$TARGET" ]; then
  OLD_ID="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$TARGET/Contents/Info.plist" 2>/dev/null || true)"
  case " $BUNDLE_IDS " in
    *" $OLD_ID "*) ;;
    *) fail "Something else is already at $TARGET; not replacing it." ;;
  esac
  if pgrep -f "$TARGET/Contents/MacOS/" >/dev/null 2>&1; then
    fail "Media Fixer is running. Quit it and run the installer again."
  fi
  say "Replacing the older copy in $DEST (moved to the Trash)..."
  osascript -e "tell application \"Finder\" to delete POSIX file \"$TARGET\"" >/dev/null 2>&1 \
    || mv "$TARGET" "$WORK/old-$APP_NAME"
fi

say "Installing to $DEST..."
ditto "$MNT/$APP_NAME" "$TARGET"
xattr -dr com.apple.quarantine "$TARGET" 2>/dev/null || true

# Friendly checks for what the app uses.
if ! command -v python3 >/dev/null 2>&1 && ! xcode-select -p >/dev/null 2>&1; then
  say "Note: Media Fixer needs Python 3. The app will offer to install Apple's free Command Line Tools."
fi
if ! command -v ffprobe >/dev/null 2>&1 && [ ! -x /opt/homebrew/bin/ffprobe ]; then
  say "Optional: for exact picture-quality checks install ffmpeg:  brew install ffmpeg"
fi

say "Done! Opening Media Fixer..."
open "$TARGET" || true
