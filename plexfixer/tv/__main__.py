"""python3 -B -m plexfixer.tv scan|apply|undo ..."""
import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
