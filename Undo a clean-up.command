#!/bin/bash
# Plex Fixer for macOS: double-click to put back everything one clean-up moved.
#
# It asks which clean-up to undo (a dated folder inside "_Plex Fixer Holding"),
# shows what would be put back, and only does it after you type "yes".
# From Terminal you can also pass the run folder as the first argument.

cd "$(dirname "$0")" || exit 1

finish() {
    echo
    read -r -p "Press Return to close this window." _
    exit "${1:-0}"
}

echo "=================================================================="
echo " Plex Fixer - undo a clean-up"
echo " Puts the files from one clean-up back where they were."
echo "=================================================================="
echo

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
    finish 1
fi

RUN="$1"
if [ -z "$RUN" ]; then
    echo "Choose the clean-up to undo: the dated folder inside '_Plex Fixer Holding'..."
    RUN="$(osascript \
        -e 'try' \
        -e 'POSIX path of (choose folder with prompt "Choose the clean-up to undo: the dated folder inside _Plex Fixer Holding (it has plex-fixer-undo.jsonl).")' \
        -e 'on error' \
        -e 'return ""' \
        -e 'end try' 2>/dev/null)"
fi
if [ -z "$RUN" ]; then
    echo "No folder chosen. Nothing was changed."
    finish 0
fi

echo
"$PYTHON" -m plexfixer undo "$RUN"
echo
read -r -p "Type yes to put these files back (anything else cancels): " ANSWER
if [ "$ANSWER" != "yes" ]; then
    echo "Cancelled. Nothing was changed."
    finish 0
fi
"$PYTHON" -m plexfixer undo "$RUN" --yes
finish $?
