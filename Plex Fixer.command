#!/bin/bash
# Plex Fixer for macOS: double-click this file in Finder.
#
# It asks which movie folder to check, then runs a READ-ONLY scan and opens the
# report in your web browser. Nothing in the movie folder is changed.
# You can also run it from Terminal: the first argument is the movie folder and any
# further arguments are passed on to "python3 -m plexfixer scan" (for example --no-probe).

cd "$(dirname "$0")" || exit 1

LAST_FOLDER_FILE="reports/.last_movie_folder"

finish() {
    echo
    read -r -p "Press Return to close this window." _
    exit "${1:-0}"
}

echo "=================================================================="
echo " Plex Fixer - checks your movie library and writes a report."
echo " It only reads. Nothing in your movie folder is changed."
echo "=================================================================="
echo

# 1. Python 3.9 or newer
PYTHON=""
for candidate in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
    if command -v "$candidate" >/dev/null 2>&1 &&
       "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
        PYTHON="$candidate"
        break
    fi
done
if [ -z "$PYTHON" ]; then
    echo "Python 3 (version 3.9 or newer) was not found."
    echo "Install it from https://www.python.org/downloads/ (or run: xcode-select --install),"
    echo "then double-click Plex Fixer again."
    finish 1
fi

# 2. Which movie folder?
FOLDER="$1"
if [ "$#" -gt 0 ]; then
    shift
fi
if [ -z "$FOLDER" ]; then
    DEFAULT_LOCATION=""
    if [ -f "$LAST_FOLDER_FILE" ]; then
        LAST="$(cat "$LAST_FOLDER_FILE")"
        if [ -d "$LAST" ]; then
            DEFAULT_LOCATION="$LAST"
        fi
    fi
    echo "Choose your movie folder in the window that opens"
    echo "(the folder that holds all your movie folders)..."
    FOLDER="$(DEFAULT_LOCATION="$DEFAULT_LOCATION" osascript \
        -e 'set msg to "Choose your Plex movie folder (the one that holds all the movie folders). Plex Fixer only reads it."' \
        -e 'set startAt to system attribute "DEFAULT_LOCATION"' \
        -e 'try' \
        -e 'if startAt is not "" then' \
        -e 'return POSIX path of (choose folder with prompt msg default location (POSIX file startAt))' \
        -e 'else' \
        -e 'return POSIX path of (choose folder with prompt msg)' \
        -e 'end if' \
        -e 'on error' \
        -e 'return ""' \
        -e 'end try' 2>/dev/null)"
    if [ -n "$FOLDER" ]; then
        mkdir -p reports 2>/dev/null && printf '%s' "$FOLDER" > "$LAST_FOLDER_FILE" 2>/dev/null
    fi
fi
if [ -z "$FOLDER" ]; then
    echo "No folder was chosen, so nothing was done."
    finish 0
fi

echo
echo "Movie folder: $FOLDER"
echo

# 3. Scan (read-only)
"$PYTHON" -m plexfixer scan "$FOLDER" "$@"
CODE=$?

if [ "$CODE" -eq 3 ]; then
    echo
    read -r -p "Scan without checking the video files (quality guessed from names)? [y/N] " ANSWER
    case "$ANSWER" in
        [yY]*)
            "$PYTHON" -m plexfixer scan "$FOLDER" --no-probe "$@"
            CODE=$?
            ;;
    esac
fi

echo
case "$CODE" in
    0)   echo "Finished. If the report did not open by itself, double-click report.html"
         echo "in the folder shown after \"Report:\" above." ;;
    130) echo "Stopped. Nothing was changed." ;;
    *)   echo "Plex Fixer stopped with a problem (code $CODE). Nothing was changed." ;;
esac
finish "$CODE"
