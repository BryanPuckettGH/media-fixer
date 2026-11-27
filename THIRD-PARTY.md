# Third-party software in Media Fixer.app

The Mac app bundles two programs so it works on a Mac with no Homebrew and no Command Line Tools.
They are downloaded by `MacApp/scripts/fetch-runtime.sh` at build time (pinned versions, checked
against SHA-256) and are not stored in this repository. A slim build (`build-app.sh --no-runtime`)
contains neither.

| Component | Version | License | Source |
| --- | --- | --- | --- |
| CPython (standalone build) | 3.12.16 | [Python Software Foundation License](https://docs.python.org/3/license.html) | Builds: [python-build-standalone](https://github.com/astral-sh/python-build-standalone) (release 20261124). Source: [python.org](https://www.python.org/downloads/source/) |
| ffprobe (from FFmpeg) | 9.1 | GPL v3 or later (this build enables GPL components; FFmpeg itself is LGPL v2.1+) | Builds: [ffmpeg.martin-riedl.de](https://ffmpeg.martin-riedl.de/). Source: [ffmpeg.org](https://ffmpeg.org/download.html) |

Python's own bundled libraries (OpenSSL, SQLite, zlib, xz, bzip2, libffi, ncurses and others) keep
their own permissive licenses; see the python-build-standalone project for the list.

ffprobe is run as a separate program (the app starts it and reads its output); it is not linked into
Media Fixer. The FFmpeg license text and the exact configuration of the build are on the build page
above (`ffprobe -version` shows the options). Media Fixer's own code is under the MIT License (see
`LICENSE`).
