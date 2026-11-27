"""Run Plex Fixer:  python3 -m plexfixer scan "<movie folder>"

This file is kept simple on purpose, so that an old Python can still read it
and print a clear message instead of a syntax error.
"""
import sys

if sys.version_info < (3, 9):
    sys.stderr.write("Plex Fixer needs Python 3.9 or newer, but this is Python %d.%d.\n"
                     "Install a newer Python from https://www.python.org/downloads/ "
                     "and try again.\n" % sys.version_info[:2])
    sys.exit(2)

from .cli import main  # noqa: E402  (after the version check on purpose)

if __name__ == "__main__":
    sys.exit(main())
