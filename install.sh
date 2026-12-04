#!/bin/bash
# Media Fixer installer for macOS.
#
#   curl -fsSL https://raw.githubusercontent.com/BryanPuckettGH/media-fixer/main/install.sh | bash
#
# Downloads the latest Media Fixer release for this Mac's chip (Apple silicon or Intel) from
# GitHub, checks its SHA-256 against the checksum GitHub publishes, copies "Media Fixer.app" into
# /Applications (or ~/Applications if /Applications is not writable) and opens it. An older copy
# is moved to the Trash, never deleted. Nothing else on your Mac is changed.
# Made by Bryan at South Florida Media. MIT licensed.
#
# Everything runs inside main(), so a download cut short can never run half a script.
#
# Optional settings (mainly for testing):
#   MEDIAFIXER_INSTALL_DEST=<folder>         install there instead of /Applications
#   MEDIAFIXER_INSTALL_DMG=<file>            use this disk image instead of downloading one
#   MEDIAFIXER_INSTALL_RELEASE_JSON=<file>   use this GitHub release JSON instead of asking GitHub
#   MEDIAFIXER_INSTALL_NO_FINDER=1           move the old copy to ~/.Trash directly, without Finder
#   MEDIAFIXER_INSTALL_NO_OPEN=1             do not open Media Fixer at the end
#   MEDIAFIXER_ALLOW_UNVERIFIED=1            install even when GitHub publishes no checksum
#   MEDIAFIXER_INSTALL_SYSTEM_DIR=<folder>   the shared Applications folder (default /Applications)
#
# The checksum comes from GitHub's release API, which allows 60 lookups an hour per network
# without signing in. When it cannot be had, the installer stops before downloading anything.

main() {
  set -euo pipefail

  local REPO="BryanPuckettGH/media-fixer"
  local API_URL="https://api.github.com/repos/${REPO}/releases/latest"
  local RELEASES_PAGE="https://github.com/${REPO}/releases/latest"
  local APP_NAME="Media Fixer.app"
  local BUNDLE_IDS="com.southfloridamedia.mediafixer com.southfloridamedia.plexfixer com.plexfixer.mac"
  local UA="MediaFixer-installer"

  [ "$(uname -s)" = "Darwin" ] || fail "Media Fixer is a Mac app; this installer only runs on macOS."
  local MAJOR
  MAJOR="$(sw_vers -productVersion | cut -d. -f1)"
  [ "${MAJOR:-0}" -ge 14 ] || fail "Media Fixer needs macOS 14 (Sonoma) or newer."

  local SYSTEM_APPS="${MEDIAFIXER_INSTALL_SYSTEM_DIR:-/Applications}"
  SYSTEM_APPS="${SYSTEM_APPS%/}"
  local DEST="${MEDIAFIXER_INSTALL_DEST:-$SYSTEM_APPS}"
  DEST="${DEST%/}"
  local STRANDED=""   # an older copy in the shared folder this account cannot replace
  if [ -z "${MEDIAFIXER_INSTALL_DEST:-}" ] && [ ! -w "$DEST" ]; then
    DEST="$HOME/Applications"
    if [ -e "$SYSTEM_APPS/$APP_NAME" ] || [ -L "$SYSTEM_APPS/$APP_NAME" ]; then
      STRANDED="$SYSTEM_APPS/$APP_NAME"
      warn "Your account cannot change $SYSTEM_APPS, so Media Fixer will be installed in $DEST. An older copy is in $STRANDED and stays there: an administrator must move it to the Trash, or this Mac keeps two copies and Spotlight or Launchpad may open the old one."
    fi
  fi
  mkdir -p "$DEST" || fail "Could not create $DEST."

  local TARGET="$DEST/$APP_NAME"
  local NEW="$DEST/.$APP_NAME.new"
  local OLD="$DEST/.$APP_NAME.old"

  # Before downloading anything: is what is there now ours to replace?
  if [ -L "$TARGET" ]; then
    fail "$TARGET is a symbolic link; not replacing it."
  fi
  if [ -e "$TARGET" ]; then
    local OLD_ID
    OLD_ID="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$TARGET/Contents/Info.plist" 2>/dev/null || true)"
    case " $BUNDLE_IDS " in
      *" ${OLD_ID:-none} "*) ;;
      *) fail "Something else is already at $TARGET; not replacing it." ;;
    esac
    if pgrep -f "$TARGET/Contents/MacOS/" >/dev/null 2>&1; then
      fail "Media Fixer is running. Quit it and run the installer again."
    fi
  fi

  WORK="$(cd "$(mktemp -d -t mediafixer-install)" && pwd -P)"
  MNT="$WORK/mnt"
  STATE_TARGET="$TARGET"; STATE_NEW="$NEW"; STATE_OLD="$OLD"; STATE_MOVED_OLD=0
  trap cleanup EXIT

  # ---- Which disk image, and its checksum ---------------------------------------------------
  local ARCH="x86_64" API_CODE="" API_PROBLEM=""
  if [ "$(sysctl -n hw.optional.arm64 2>/dev/null || echo 0)" = "1" ]; then ARCH="arm64"; fi
  local JSON="$WORK/release.json"
  if [ -n "${MEDIAFIXER_INSTALL_RELEASE_JSON:-}" ]; then
    cp "$MEDIAFIXER_INSTALL_RELEASE_JSON" "$JSON"
  else
    say "Looking up the latest Media Fixer..."
    API_CODE="$(curl -sSL --max-time 60 -A "$UA" -H "Accept: application/vnd.github+json" -w '%{http_code}' -o "$JSON" "$API_URL")" \
      || API_CODE="000"
    if [ "$API_CODE" != 200 ]; then
      case "$API_CODE" in
        403 | 429) API_PROBLEM="GitHub's API rate limit was reached (it allows 60 lookups an hour per network without signing in; HTTP $API_CODE)" ;;
        000) API_PROBLEM="GitHub could not be reached (no internet?) or its API rate limit of 60 lookups an hour per network was reached" ;;
        *) API_PROBLEM="GitHub's API answered HTTP $API_CODE (busy, or its rate limit of 60 lookups an hour per network was reached)" ;;
      esac
      rm -f "$JSON"
      warn "Could not ask GitHub about the latest release: $API_PROBLEM."
    fi
  fi

  local TAG="" ASSET="" URL="" DIGEST="" UNIVERSAL_URL="" UNIVERSAL_DIGEST=""
  if [ -s "$JSON" ]; then
    TAG="$(json_get "$JSON" tag_name || true)"
    local count i name
    count="$(json_get "$JSON" assets || echo 0)"
    case "$count" in '' | *[!0-9]*) count=0 ;; esac
    for ((i = 0; i < count; i++)); do
      name="$(json_get "$JSON" "assets.$i.name" || true)"
      case "$name" in
        "Media-Fixer-$ARCH.dmg")
          URL="$(json_get "$JSON" "assets.$i.browser_download_url" || true)"
          DIGEST="$(json_get "$JSON" "assets.$i.digest" || true)" ;;
        "Media-Fixer.dmg")
          UNIVERSAL_URL="$(json_get "$JSON" "assets.$i.browser_download_url" || true)"
          UNIVERSAL_DIGEST="$(json_get "$JSON" "assets.$i.digest" || true)" ;;
      esac
    done
  fi
  ASSET="Media-Fixer-$ARCH.dmg"
  if [ -z "$URL" ] && [ -n "$UNIVERSAL_URL" ]; then   # an older release without per-chip images
    ASSET="Media-Fixer.dmg"; URL="$UNIVERSAL_URL"; DIGEST="$UNIVERSAL_DIGEST"
  fi
  [ -n "$URL" ] || URL="https://github.com/${REPO}/releases/latest/download/$ASSET"

  # No checksum means the download could not be verified: stop now, before downloading anything.
  case "$DIGEST" in sha256:?*) ;; *) DIGEST="" ;; esac
  if [ -z "$DIGEST" ] && [ "${MEDIAFIXER_ALLOW_UNVERIFIED:-0}" != 1 ]; then
    if [ -n "$API_PROBLEM" ]; then
      fail "Could not get GitHub's checksum for $ASSET: $API_PROBLEM. Nothing was downloaded or installed. Wait up to an hour and run the installer again, or download Media Fixer from $RELEASES_PAGE"
    fi
    fail "GitHub lists no checksum for $ASSET${TAG:+ in release $TAG}, so its download could not be verified. Nothing was downloaded or installed. Try again later, or download Media Fixer from $RELEASES_PAGE"
  fi

  # ---- Download ------------------------------------------------------------------------------
  local DMG="$WORK/$ASSET"
  if [ -n "${MEDIAFIXER_INSTALL_DMG:-}" ]; then
    cp "$MEDIAFIXER_INSTALL_DMG" "$DMG" || fail "Could not read $MEDIAFIXER_INSTALL_DMG."
  else
    say "Downloading Media Fixer ${TAG#v} for $([ "$ARCH" = arm64 ] && echo "Apple silicon" || echo "Intel")..."
    local code
    code="$(curl -SL --progress-bar --max-time 900 -A "$UA" -w '%{http_code}' -o "$DMG" "$URL")" || code=000
    if [ "$code" = "404" ] && [ "$ASSET" != "Media-Fixer.dmg" ]; then
      say "No $ASSET in this release; using the universal disk image."
      ASSET="Media-Fixer.dmg"; DIGEST="$UNIVERSAL_DIGEST"
      URL="${UNIVERSAL_URL:-https://github.com/${REPO}/releases/latest/download/Media-Fixer.dmg}"
      DMG="$WORK/$ASSET"
      code="$(curl -SL --progress-bar --max-time 900 -A "$UA" -w '%{http_code}' -o "$DMG" "$URL")" || code=000
    fi
    [ "$code" = "200" ] || fail "Download failed (HTTP ${code:-error}). Check your internet connection, or download it from $RELEASES_PAGE"
  fi

  # ---- Checksum ------------------------------------------------------------------------------
  local EXPECTED="" ACTUAL
  case "$DIGEST" in
    sha256:*) EXPECTED="$(printf '%s' "${DIGEST#sha256:}" | tr 'A-F' 'a-f')" ;;
  esac
  ACTUAL="$(shasum -a 256 "$DMG" | cut -d' ' -f1)"
  if [ -n "$EXPECTED" ]; then
    [ "$ACTUAL" = "$EXPECTED" ] || fail "The download does not match GitHub's checksum for $ASSET (expected $EXPECTED, got $ACTUAL). Nothing was installed. Try again, or download it from $RELEASES_PAGE"
    say "Checksum OK ($ASSET, sha256 ${ACTUAL:0:12}...)."
  elif [ "${MEDIAFIXER_ALLOW_UNVERIFIED:-0}" = 1 ]; then
    warn "GitHub published no checksum for $ASSET; installing anyway because MEDIAFIXER_ALLOW_UNVERIFIED=1."
  else
    fail "Could not get GitHub's checksum for $ASSET, so the download cannot be verified. Nothing was installed. Try again in a few minutes, or download it from $RELEASES_PAGE"
  fi

  # ---- Install -------------------------------------------------------------------------------
  say "Opening the disk image..."
  mkdir -p "$MNT"
  hdiutil attach "$DMG" -nobrowse -readonly -noautoopen -mountpoint "$MNT" -quiet \
    || fail "Could not open the downloaded disk image."
  [ -d "$MNT/$APP_NAME" ] || fail "The disk image does not contain $APP_NAME."

  if [ -e "$NEW" ] || [ -L "$NEW" ]; then rm -rf "$NEW"; fi   # a leftover of an interrupted install (ours)
  say "Copying Media Fixer to $DEST..."
  ditto "$MNT/$APP_NAME" "$NEW" || fail "Could not copy Media Fixer to $DEST."
  xattr -dr com.apple.quarantine "$NEW" 2>/dev/null || true
  codesign --verify --deep --strict "$NEW" 2>/dev/null \
    || fail "The copied app's signature does not verify. Nothing was replaced."
  hdiutil detach "$MNT" -quiet >/dev/null 2>&1 || true

  if [ -e "$OLD" ]; then   # left by an earlier interrupted install: to the Trash too
    trash_old "$OLD"
  fi
  if [ -e "$TARGET" ]; then
    mv "$TARGET" "$OLD" || fail "Could not move the older copy aside (do you have permission to change $DEST?)."
    STATE_MOVED_OLD=1
  fi
  mv "$NEW" "$TARGET" || fail "Could not put the new copy in place."   # cleanup() puts the old one back
  STATE_MOVED_OLD=0
  if [ -e "$OLD" ]; then
    say "Moving the older copy to the Trash..."
    trash_old "$OLD"
  fi

  if [ -n "$STRANDED" ] && { [ -e "$STRANDED" ] || [ -L "$STRANDED" ]; }; then
    say "Media Fixer ${TAG#v} is installed in $DEST, but an older copy is still in $SYSTEM_APPS."
    warn "Your account cannot remove $STRANDED. Ask an administrator to move it to the Trash (Finder: select it, then File > Move to Trash), so only the new copy in $DEST is left. Until then, open Media Fixer from $DEST."
    if [ "${MEDIAFIXER_INSTALL_NO_OPEN:-0}" != 1 ]; then
      say "Opening the new copy in $DEST..."
      open "$TARGET" || true
    fi
  elif [ "${MEDIAFIXER_INSTALL_NO_OPEN:-0}" = 1 ]; then
    say "Done! Media Fixer ${TAG#v} is in $DEST."
  else
    say "Done! Opening Media Fixer..."
    open "$TARGET" || true
  fi
}

say()  { printf '\033[1m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[33mNote:\033[0m %s\n' "$*" >&2; }
fail() { printf '\033[31mError:\033[0m %s\n' "$*" >&2; exit 1; }

# json_get FILE KEYPATH: a string or number from GitHub's JSON (an array gives its length).
# plutil reads JSON on every supported macOS; no jq or Python needed.
json_get() { plutil -extract "$2" raw -o - "$1" 2>/dev/null; }

# trash_old PATH: moves an older Media Fixer to the Trash as "Media Fixer <date>.app".
# It is first renamed to that visible name inside a hidden folder next to it, then put in the Trash
# through Finder (so Put Back works), else moved straight into ~/.Trash. Never deleted.
trash_old() {
  local src="$1" stamp name hold dest n=2
  stamp="$(date '+%Y-%m-%d %H.%M.%S')"
  name="Media Fixer $stamp.app"
  hold="$(mktemp -d "$(dirname "$src")/.mediafixer-old.XXXXXX" 2>/dev/null || true)"
  if [ -n "$hold" ] && mv "$src" "$hold/$name"; then
    src="$hold/$name"
  fi
  if [ "${MEDIAFIXER_INSTALL_NO_FINDER:-0}" != 1 ] \
     && osascript - "$src" >/dev/null 2>&1 <<'APPLESCRIPT'
on run argv
  tell application "Finder" to delete (POSIX file (item 1 of argv) as alias)
end run
APPLESCRIPT
  then
    if [ ! -e "$src" ]; then
      if [ -n "$hold" ]; then rmdir "$hold" 2>/dev/null || true; fi
      say "The older copy is in the Trash as \"$(basename "$src")\"."
      return 0
    fi
  fi
  mkdir -p "$HOME/.Trash"
  dest="$HOME/.Trash/$name"
  while [ -e "$dest" ]; do dest="$HOME/.Trash/Media Fixer $stamp $n.app"; n=$((n + 1)); done
  if mv "$src" "$dest"; then
    say "The older copy is in the Trash as \"$(basename "$dest")\"."
  else
    warn "Could not move the older copy to the Trash; it is still at \"$src\". Delete it yourself when you like."
  fi
  if [ -n "$hold" ]; then rmdir "$hold" 2>/dev/null || true; fi
  return 0
}

# On every exit: put the old app back if the new one never made it into place, unmount the disk
# image, and remove the work folder (which only ever holds the download, never an app you had).
cleanup() {
  local rc=$?
  if [ "${STATE_MOVED_OLD:-0}" = 1 ] && [ -e "$STATE_OLD" ] && [ ! -e "$STATE_TARGET" ]; then
    mv "$STATE_OLD" "$STATE_TARGET" && printf 'Your older Media Fixer was put back.\n' >&2
  fi
  if [ -n "${STATE_NEW:-}" ] && [ -e "$STATE_NEW" ]; then rm -rf "$STATE_NEW"; fi
  if [ -n "${MNT:-}" ] && [ -d "$MNT" ]; then
    hdiutil detach "$MNT" -quiet >/dev/null 2>&1 || hdiutil detach -force "$MNT" -quiet >/dev/null 2>&1 || true
  fi
  case "$(mount)" in
    *" on ${MNT:-/nonexistent} ("*) ;;   # still mounted: leave the folder alone
    *) if [ -n "${WORK:-}" ] && [ -d "$WORK" ]; then rm -rf "$WORK"; fi ;;
  esac
  return "$rc"
}

main "$@"
