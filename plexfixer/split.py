"""Split a mixed movie folder: move the TV shows in it out to a TV folder.

Plex wants movies and TV shows in separate libraries. When TV seasons end up in
the movie folder (for example "Bluey (2018) [S02] [1080p] [WEBRip] [YTS.MX]/
Bluey.2018.S02E01...mp4"), Plex shows them as broken movies. This finds them
and moves each WHOLE show folder, season folder, or loose episode file (with
its subtitles, .nfo and artwork) into the TV folder, grouped by show:

    <TV folder>/<Show (Year)>/<season folder as it was>/...
    <TV folder>/<Show (Year)>/<loose episode file>
    <TV folder>/<Show (Year)>/Season 1/...      (a whole show folder, renamed)

Commands (python3 -B -m plexfixer.split ...):

    scan  <mixed folder> --tv-dest <TV folder> [--out DIR] [--json-progress]
    apply <report dir> [--yes] [--exclude FILE] [--include FILE] [--json-progress]
    undo  <run dir> [--yes] [--json-progress]

Safety (the same rules as the rest of Plex Fixer):

- Movies are never touched. Only names with a clear episode marker (S01E02,
  s1e2, "Season 1 Episode 2", 1x02, a daily-show date) or real "Season 1"
  folders count as TV; a number in a movie title (2001, Se7en, Ocean's Eleven,
  21 Jump Street, 1917, 2012, 10x10, Open Season 2) is not enough.
- Anything uncertain is marked "review" and is left alone unless the user
  includes it (--include). A folder that also holds a video that does not look
  like an episode is always "review".
- Moves are instant renames on one drive: the TV folder must be on the same
  drive as the movie folder (checked with os.stat st_dev), nothing is copied
  and nothing is deleted.
- Nothing is ever overwritten (renamex_np RENAME_EXCL on macOS, else a check
  right before the rename).
- Right before each move the item is checked again: a file must have the same
  size and date as the scan saw, a folder the same list of files with the same
  sizes and dates. Anything that changed is left where it is.
- The undo list (plex-fixer-split-undo.jsonl, in
  <parent of the movie folder>/_Plex Fixer Holding/<stamp> split/) gets each
  step BEFORE it is done, written to disk with fsync. Undo puts everything
  back, removes the folders the split made once they are empty, notes what it
  did in the same list, and running it again is harmless.
- After 20 failures in a row (the drive stopped answering) it stops. Ctrl-C
  stops between two moves.
- Without --yes, apply and undo only show what they would do.

With --json-progress, stdout carries only JSON lines (phase / progress / log /
done / error events) and the human text goes to
stderr. Done events say "module": "split".

Python 3.9+, standard library only.
"""
from __future__ import annotations

import argparse
import ctypes
import datetime
import errno
import importlib
import json
import os
import re
import signal
import stat
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

try:  # the movie engine's name cleaner (read-only reuse)
    from .names import parse_name as _parse_name
except Exception:  # pragma: no cover - only when the engine is half-installed
    _parse_name = None

try:
    from .models import IMAGE_EXTS, NFO_EXTS, SUBTITLE_EXTS, VIDEO_EXTS
except Exception:  # pragma: no cover
    VIDEO_EXTS = {".mkv", ".mp4", ".m4v", ".avi", ".mov", ".wmv", ".mpg", ".mpeg", ".ts",
                  ".m2ts", ".mts", ".webm", ".flv", ".vob", ".divx", ".ogm", ".3gp", ".iso"}
    SUBTITLE_EXTS = {".srt", ".sub", ".idx", ".ass", ".ssa", ".smi", ".vtt", ".sup", ".txt_sub"}
    IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".tbn", ".webp", ".bmp", ".gif"}
    NFO_EXTS = {".nfo"}

PLAN_NAME = "split-plan.json"
RESULT_NAME = "split-apply-result.json"
UNDO_RESULT_NAME = "split-undo-result.json"
JOURNAL_NAME = "plex-fixer-split-undo.jsonl"
README_NAME = "READ ME - TV split.txt"
HOLDING_NAME = "_Plex Fixer Holding"
RUN_SUFFIX = " split"
PLAN_VERSION = 1
JOURNAL_VERSION = 1
MTIME_TOLERANCE_S = 2.0          # network drives round file dates
MAX_FAILS_IN_A_ROW = 20
MAX_DEPTH = 12                   # folders nested deeper than this are not read
PREVIEW_CAP = 5000
SYSTEM_NAMES = {".ds_store", "thumbs.db", "desktop.ini", "icon\r"}
SKIP_TOP_NAMES = {"$recycle.bin", "system volume information", "@eadir", "#recycle", ".trashes",
                  "lost+found", ".spotlight-v100", ".fseventsd", ".temporaryitems"}
# Folders whose videos are extras, not episodes or movies (they move with their folder).
EXTRAS_DIRS = {"extras", "featurettes", "behind the scenes", "deleted scenes", "interviews",
               "scenes", "shorts", "trailers", "other", "sample", "samples", "specials", "bonus",
               "subs", "subtitles", "plex versions", "artwork", "art"}
SIDE_EXTS = SUBTITLE_EXTS | NFO_EXTS | IMAGE_EXTS | {".txt", ".xml", ".json", ".url", ".sfv",
                                                      ".md5", ".idx"}
PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_INTERRUPTED = 0, 1, 2, 130
NO_TV_PARSER_ENV = "PLEXFIXER_SPLIT_NO_TV_PARSER"   # "1": use only this module's own rules


class SplitError(Exception):
    """A problem that stops the command before (more) anything is moved."""

    def __init__(self, message: str, code: int = EXIT_USAGE) -> None:
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------------------
# Output: human text, or JSON lines for the Mac app
# ---------------------------------------------------------------------------

class Reporter:
    """Human text to stdout, or (json mode) JSON events to stdout and text to stderr.

    Exactly one "done" or "error" event is sent per run (the first one wins).
    """

    def __init__(self, json_mode: bool = False, command: str = "",
                 stdout=None, stderr=None) -> None:
        self.json_mode = json_mode
        self.command = command
        self._stdout = stdout
        self._stderr = stderr
        self._last_progress = 0.0
        self.finished = False

    @property
    def _out(self):
        return self._stdout or sys.stdout

    @property
    def _err(self):
        return self._stderr or sys.stderr

    def say(self, text: str = "") -> None:
        stream = self._err if self.json_mode else self._out
        try:
            stream.write(text + "\n")
            stream.flush()
        except (OSError, ValueError):
            pass

    def event(self, **fields: Any) -> None:
        if not self.json_mode:
            return
        try:
            self._out.write(json.dumps(fields, ensure_ascii=True, default=str) + "\n")
            self._out.flush()
        except (OSError, ValueError, TypeError):
            pass

    def phase(self, phase: str, message: str) -> None:
        self._last_progress = 0.0           # the first progress of a new step always shows
        self.event(event="phase", phase=phase, message=message)
        self.say(message)

    def progress(self, phase: str, done: int, total: int, message: str,
                 force: bool = False) -> None:
        now = time.monotonic()
        if not force and done < total and now - self._last_progress < 0.2:
            return
        self._last_progress = now
        self.event(event="progress", phase=phase, done=done, total=total, message=message)

    def log(self, level: str, message: str) -> None:
        self.event(event="log", level=level, message=message)
        self.say(("Warning: " if level == "warning" else "") + message)

    def done(self, exit_code: int, **fields: Any) -> None:
        if self.finished:
            return
        self.finished = True
        self.event(event="done", command=self.command, module="split", exit=exit_code, **fields)

    def error(self, exit_code: int, message: str) -> None:
        if not self.finished:
            self.finished = True
            self.event(event="error", command=self.command, module="split", exit=exit_code,
                       message=message)
        self.say(message)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _now_stamp(now: Optional[datetime.datetime] = None) -> str:
    return (now or datetime.datetime.now()).strftime("%Y-%m-%d_%H-%M-%S")


def _iso_now() -> str:
    return datetime.datetime.now().replace(microsecond=0).isoformat()


def _ext(name: str) -> str:
    return os.path.splitext(name)[1].lower()


def _stem(name: str) -> str:
    return os.path.splitext(name)[0]


def _system_file(name: str) -> bool:
    return name.casefold() in SYSTEM_NAMES or name.startswith("._")


def _fold(path: str) -> str:
    """Comparable form of a path: absolute, links resolved, case-folded on macOS/Windows."""
    real = os.path.realpath(os.path.abspath(path))
    if sys.platform in ("darwin", "win32"):
        real = real.casefold()
    return os.path.normcase(real)


def is_inside(path: str, folder: str) -> bool:
    """True when path is folder itself or somewhere below it."""
    p, f = _fold(path), _fold(folder)
    return p == f or p.startswith(f.rstrip(os.sep) + os.sep)


def human_size(n: int) -> str:
    if n >= 1_000_000_000:
        return "{:.1f} GB".format(n / 1e9)
    if n >= 1_000_000:
        return "{:.0f} MB".format(n / 1e6)
    return "{} KB".format(max(0, n) // 1000)


def _why(exc: BaseException) -> str:
    if isinstance(exc, OSError):
        return exc.strerror or str(exc)
    return str(exc)


def _nearest_existing(path: str) -> str:
    p = os.path.abspath(path)
    while not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return p


def _device_of(path: str) -> int:
    """The drive (st_dev) that path is on, or would be on once made."""
    return os.stat(_nearest_existing(path)).st_dev


def _write_json(path: str, data: Any) -> None:
    """Write JSON safely: to a temporary name first, then rename over the old file."""
    tmp = path + ".partial"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=True)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _write_line(fh, record: Dict[str, Any]) -> None:
    """Append one record to the undo list and make sure it is on the disk."""
    try:
        fh.write(json.dumps(record, ensure_ascii=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    except OSError as exc:
        raise SplitError("The undo list could not be written ({}). Stopped so that every move "
                         "stays on the list.".format(_why(exc)), EXIT_ERROR)


def _unique_dir(base: str) -> str:
    path, n = base, 2
    while os.path.lexists(path):
        path, n = "{} ({})".format(base, n), n + 1
    return path


class _StopFlag:
    """While active, Ctrl-C only asks the loop to stop before the next move."""

    def __init__(self) -> None:
        self.requested = False
        self._old = None

    def __enter__(self) -> "_StopFlag":
        if threading.current_thread() is threading.main_thread():
            try:
                self._old = signal.signal(signal.SIGINT, self._handler)
            except (ValueError, OSError):
                self._old = None
        return self

    def _handler(self, signum, frame) -> None:  # noqa: ARG002
        self.requested = True

    def __exit__(self, *exc) -> None:
        if self._old is not None:
            signal.signal(signal.SIGINT, self._old)


# --- rename that never replaces --------------------------------------------------

RENAME_EXCL = 0x00000004
_renamex = None
if sys.platform == "darwin":
    try:
        _libc = ctypes.CDLL(None, use_errno=True)
        _renamex = _libc.renamex_np
        _renamex.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        _renamex.restype = ctypes.c_int
    except (OSError, AttributeError):
        _renamex = None
_EXCL: Optional[bool] = None if _renamex is not None else False   # None: not tried yet


def _rename_excl(src: str, dst: str) -> None:
    """Rename src to dst on the same drive; never over anything at dst (FileExistsError)."""
    global _EXCL
    if _EXCL is not False and _renamex is not None:
        if _renamex(os.fsencode(src), os.fsencode(dst), RENAME_EXCL) == 0:
            _EXCL = True
            return
        err = ctypes.get_errno()
        if err == errno.EEXIST:
            raise FileExistsError(err, "something is already at the new name", dst)
        if err not in (errno.ENOTSUP, errno.EINVAL, errno.ENOSYS,
                       getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)):
            raise OSError(err, os.strerror(err), src)
        _EXCL = False       # this drive (an SMB share) cannot do it: check, then rename
    if os.path.lexists(dst):
        raise FileExistsError(errno.EEXIST, "something is already at the new name", dst)
    os.rename(src, dst)


# ---------------------------------------------------------------------------
# Recognising TV names
# ---------------------------------------------------------------------------

_B = r"(?<![A-Za-z0-9])"          # start of a word (not inside a word or number)
# S01E02, s1e2, S01.E02, S01E01E02, S01E01-E02, S01E01-02, S2018E05
_SXE_RE = re.compile(_B + r"S(\d{1,3}|(?:19|20)\d{2})[ ._-]?E(\d{1,3})(?![0-9])"
                     r"((?:(?:[ ._]?-[ ._]?E?|[ ._]?E)\d{1,3}(?![0-9A-Za-z]))*)", re.IGNORECASE)
_SXE_TAIL_RE = re.compile(r"\d{1,3}")
# "Season 1 Episode 2"
_WORDS_RE = re.compile(_B + r"Season[ ._-]?(\d{1,2})[ ._-]*Episode[ ._-]?(\d{1,3})(?![0-9])",
                       re.IGNORECASE)
# 1x02 (weak: "10x10" is also a movie title)
_NX_RE = re.compile(_B + r"(\d{1,2})x(\d{2,3})(?![A-Za-z0-9])", re.IGNORECASE)
# 2024.03.15 / 2024-03-15 (daily shows)
_DATE_RE = re.compile(r"(?<![0-9])((?:19|20)\d{2})[ ._-](0[1-9]|1[0-2])[ ._-](0[1-9]|[12]\d|3[01])"
                      r"(?![0-9])")
# Season-pack markers in a folder name: S02, [S02], S01-S03, S01-03
_SEASON_TOKEN_RE = re.compile(_B + r"S(\d{1,2})(?:[ ._]?-[ ._]?S?(\d{1,2}))?(?![A-Za-z0-9])",
                              re.IGNORECASE)
# "Season 2", "Seasons 1-3", "Series 2", "Complete Series" (weak on their own)
_SEASON_WORD_RE = re.compile(_B + r"(?:Seasons?|Series|Saison|Staffel|Temporada)[ ._-]?(\d{1,2})"
                             r"(?:[ ._]?-[ ._]?(\d{1,2}))?(?![0-9])", re.IGNORECASE)
_COMPLETE_RE = re.compile(_B + r"Complete[ ._-](?:Series|Seasons?|Show)(?![A-Za-z])", re.IGNORECASE)
# A folder that is exactly a season: "Season 1", "Season 01", "S01", "Series 2", "Staffel 3"
_SEASON_DIR_RE = re.compile(r"^(?:(?:Season|Series|Saison|Staffel|Temporada)[ ._-]*(\d{1,3})|S(\d{1,3}))$",
                            re.IGNORECASE)
# An episode number at the start of a file name: "01 - Pilot", "E01", "Ep 01", "Episode 1"
_LEADING_EP_RE = re.compile(r"^(?:(?:E|EP|Ep\.|Episode)[ ._-]?)?(\d{1,3})(?![0-9])(?:[ ._-]|$)",
                            re.IGNORECASE)
_SAMPLE_RE = re.compile(_B + r"sample(?![A-Za-z])", re.IGNORECASE)
_LETTER_RE = re.compile(r"[^\W\d_]")


def _has_letters(text: str) -> bool:
    return bool(_LETTER_RE.search(text or ""))


def episode_info(stem: str) -> Optional[Dict[str, Any]]:
    """What a file name (without extension) says about being a TV episode, or None.

    strength: "strong" (S01E02, s1e2, "Season 1 Episode 2"), "weak" (1x02), or
    "date" (a daily show, 2024.03.15). "prefix" is the text before the marker
    (normally the show name). Weak and date markers need a show name before them.
    """
    m = _SXE_RE.search(stem)
    if m:
        season = int(m.group(1))
        episodes = [int(m.group(2))]
        for num in _SXE_TAIL_RE.findall(m.group(3) or ""):
            n = int(num)
            if n > episodes[-1] and n - episodes[-1] <= 30:
                episodes.append(n)
            else:
                break
        return {"strength": "strong", "season": season, "episodes": episodes, "date": None,
                "prefix": stem[:m.start()], "marker": m.group(0).strip(" ._-")}
    m = _WORDS_RE.search(stem)
    if m:
        return {"strength": "strong", "season": int(m.group(1)), "episodes": [int(m.group(2))],
                "date": None, "prefix": stem[:m.start()], "marker": m.group(0)}
    m = _NX_RE.search(stem)
    if m and _has_letters(stem[:m.start()]):
        return {"strength": "weak", "season": int(m.group(1)), "episodes": [int(m.group(2))],
                "date": None, "prefix": stem[:m.start()], "marker": m.group(0)}
    m = _DATE_RE.search(stem)
    if m and _has_letters(stem[:m.start()]):
        return {"strength": "date", "season": None, "episodes": [],
                "date": "{}-{}-{}".format(m.group(1), m.group(2), m.group(3)),
                "prefix": stem[:m.start()], "marker": m.group(0)}
    return None


def season_dir_number(name: str) -> Optional[int]:
    """The season number when a folder is exactly a season folder ("Season 1", "S01")."""
    m = _SEASON_DIR_RE.match(name.strip())
    if not m:
        return None
    return int(m.group(1) or m.group(2))


def folder_marker(name: str) -> Optional[Dict[str, Any]]:
    """The first TV marker in a folder name: an episode, a season token or season words."""
    found = []
    for rx, kind in ((_SXE_RE, "episode"), (_WORDS_RE, "episode"), (_SEASON_TOKEN_RE, "season"),
                     (_SEASON_WORD_RE, "season-words"), (_COMPLETE_RE, "season-words")):
        m = rx.search(name)
        if m:
            found.append((m.start(), kind, m))
    if not found:
        return None
    start, kind, m = min(found, key=lambda t: t[0])
    season = None
    if m.re in (_SXE_RE, _WORDS_RE, _SEASON_TOKEN_RE, _SEASON_WORD_RE):
        try:
            season = int(m.group(1))
        except (TypeError, ValueError, IndexError):
            season = None
    return {"kind": kind, "season": season, "prefix": name[:start], "marker": m.group(0)}


def leading_episode(stem: str) -> Optional[int]:
    m = _LEADING_EP_RE.match(stem.strip())
    if not m:
        return None
    n = int(m.group(1))
    return n if 0 < n < 500 else None


# --- the TV agent's parser (plexfixer.tv), when it exists --------------------------

_TV_PARSER: Any = None      # None: not looked for yet; False: not available


def _tv_parser() -> Optional[Callable[[str], Any]]:
    global _TV_PARSER
    if os.environ.get(NO_TV_PARSER_ENV) == "1":
        return None
    if _TV_PARSER is None:
        _TV_PARSER = False
        base = __package__ or "plexfixer"
        for modname in ("tv", "tv.parse", "tv.names", "tv.parser", "tv.episodes", "tv.parsing"):
            try:
                mod = importlib.import_module("{}.{}".format(base, modname))
            except Exception:   # not written yet, or half-written right now
                continue
            for fname in ("parse_episode", "parse_episode_name", "parse_tv_name", "parse_filename"):
                fn = getattr(mod, fname, None)
                if callable(fn):
                    _TV_PARSER = fn
                    break
            if _TV_PARSER:
                break
    return _TV_PARSER or None


def _field(obj: Any, key: str) -> Any:
    """obj[key] for a dict, obj.key for anything else; None when it is missing or fails."""
    if obj is None:
        return None
    try:
        return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)
    except Exception:
        return None


def _plain_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def external_episode(stem: str) -> Optional[Dict[str, Any]]:
    """plexfixer.tv's opinion of a name, as a "hint" only: it never moves anything.

    Reads plexfixer.tv.parse.parse_episode_name's EpisodeName (its flat views
    season / episodes / date / show, or its marker), or a dict with those keys.
    """
    fn = _tv_parser()
    if fn is None:
        return None
    try:
        res = fn(stem)
    except Exception:
        return None
    if not res:
        return None
    marker = _field(res, "marker")
    season = _field(res, "season")
    if season is None:
        season = _field(marker, "season")
    date = (_field(res, "date") or _field(res, "air_date") or _field(res, "airdate")
            or _field(marker, "air_date"))
    eps = _field(res, "episodes")
    if not isinstance(eps, (list, tuple)) or not eps:
        eps = _field(marker, "episodes")
    if not isinstance(eps, (list, tuple)):
        one = _field(res, "episode")
        eps = [one] if one is not None else []
    eps = [e for e in eps if _plain_int(e) and 0 <= e < 1000]
    if not (_plain_int(season) and 0 <= season <= 100 and eps) and not date:
        return None
    # "title" is left out on purpose: in plexfixer.tv it is the EPISODE title.
    show = _field(res, "show") or _field(res, "show_title") or ""
    return {"strength": "hint", "season": season if _plain_int(season) else None,
            "episodes": list(eps), "date": str(date) if date else None,
            "prefix": show if isinstance(show, str) else "", "marker": "plexfixer.tv"}


# --- show names ----------------------------------------------------------------------

_TRIM_RE = re.compile(r"[\s\[\](){}\-._,+&]+$")
_BAD_CHARS_RE = re.compile(r'[/\\:*?"<>|\x00-\x1f]')


def _simple_clean(text: str) -> Tuple[str, Optional[int]]:
    t = re.sub(r"[._]+", " ", text)
    t = re.sub(r"\[[^\]]*\]", " ", t)
    year = None
    m = re.search(r"\(?((?:19|20)\d{2})\)?\s*$", t)
    if m and m.start() > 0:
        year = int(m.group(1))
        t = t[:m.start()]
    return " ".join(t.split()).strip(" -"), year


def clean_show(text: str) -> Tuple[str, Optional[int]]:
    """Show title and year from the text before an episode/season marker."""
    text = _TRIM_RE.sub("", text or "").strip()
    if not text:
        return "", None
    title, year = "", None
    if _parse_name is not None:
        try:
            # A scene-style name ("Breaking.Bad") reads best with its trailing dot back.
            parsed = _parse_name(text + "." if (" " not in text and "." in text) else text)
            title, year = (parsed.title or "").strip(), parsed.year
        except Exception:
            title, year = "", None
    if not _has_letters(title):
        title, year = _simple_clean(text)
    return title, year


def safe_folder_name(name: str) -> str:
    name = _BAD_CHARS_RE.sub(" ", name.replace(":", " -"))
    name = " ".join(name.split()).strip(" .")
    return name or "TV show"


def _show_key(title: str) -> str:
    return "".join(ch for ch in title.casefold() if ch.isalnum())


# ---------------------------------------------------------------------------
# Reading the folders
# ---------------------------------------------------------------------------

FileRow = Tuple[str, int, float]     # (relpath, size, mtime)


def walk(top: str, max_depth: int = MAX_DEPTH) -> Tuple[List[FileRow], List[str], List[str]]:
    """Every file below top as (relpath, size, mtime), the folders, and what could not be read.

    Links are listed (by their own size) but never followed.
    """
    files: List[FileRow] = []
    dirs: List[str] = []
    problems: List[str] = []
    stack: List[Tuple[str, int]] = [("", 0)]
    while stack:
        rel, depth = stack.pop()
        path = os.path.join(top, *rel.split("/")) if rel else top
        try:
            with os.scandir(path) as it:
                entries = list(it)
        except OSError:
            problems.append(rel or ".")
            continue
        for entry in entries:
            erel = entry.name if not rel else rel + "/" + entry.name
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                problems.append(erel)
                continue
            if stat.S_ISDIR(st.st_mode):
                dirs.append(erel)
                if depth + 1 > max_depth:
                    problems.append(erel)
                    continue
                stack.append((erel, depth + 1))
            else:
                files.append((erel, int(st.st_size), float(st.st_mtime)))
    files.sort()
    dirs.sort()
    return files, dirs, problems


def listing_of(files: Sequence[FileRow]) -> List[List[Any]]:
    """What is checked before a folder moves (hidden system files left out)."""
    return [[rel, size, round(mtime, 3)] for rel, size, mtime in files
            if not _system_file(rel.rsplit("/", 1)[-1])]


def listing_problem(old: Sequence[Sequence[Any]], new: Sequence[Sequence[Any]]) -> Optional[str]:
    """Why a folder no longer matches the scan, or None."""
    before = {row[0]: row for row in old}
    after = {row[0]: row for row in new}
    gone = sorted(set(before) - set(after))
    added = sorted(set(after) - set(before))
    if gone:
        return "a file in it is gone since the scan ({})".format(gone[0])
    if added:
        return "a file was added to it since the scan ({})".format(added[0])
    for rel, row in before.items():
        now = after[rel]
        if int(row[1]) != int(now[1]) or abs(float(row[2]) - float(now[2])) > MTIME_TOLERANCE_S:
            return "a file in it changed since the scan ({})".format(rel)
    return None


# ---------------------------------------------------------------------------
# Scan: find the TV in a movie folder
# ---------------------------------------------------------------------------

def _video_evidence(rel: str, folder_mark: Optional[Dict[str, Any]]) -> Tuple[str, Optional[Dict[str, Any]]]:
    """(kind, info) for one video inside a folder. kind is one of:

    "neutral" (a sample or an extra), "strong" (S01E02, or a number inside a real
    "Season 1" folder), "weak" (1x02, or a number in a folder named "... [S02]"),
    "date" (a daily show), "guess" (only a number, and the folder name says
    "Season 2" / "Series 7": movie series such as "Open Season 2" look the same),
    "hint" (only plexfixer.tv's parser thinks so), or "none".
    Guesses and hints never make an item move by itself.
    """
    parts = rel.split("/")
    name = parts[-1]
    stem = _stem(name)
    dir_parts = parts[:-1]
    season_dirs = [season_dir_number(p) for p in dir_parts]
    in_season_dir = next((n for n in reversed(season_dirs) if n is not None), None)
    if _SAMPLE_RE.search(stem) or any(p.casefold() in EXTRAS_DIRS for p in dir_parts):
        return "neutral", None
    info = episode_info(stem)
    if info:
        return info["strength"], info
    num = leading_episode(stem)
    if num is not None and in_season_dir is not None:
        return "strong", {"strength": "strong", "season": in_season_dir, "episodes": [num],
                          "date": None, "prefix": "", "marker": "Season {}".format(in_season_dir)}
    if num is not None and folder_mark is not None and folder_mark.get("kind") != "episode":
        strength = "weak" if folder_mark.get("kind") == "season" else "guess"
        return strength, {"strength": strength, "season": folder_mark.get("season"),
                          "episodes": [num], "date": None, "prefix": "",
                          "marker": folder_mark.get("marker")}
    ext_info = external_episode(stem)
    if ext_info:
        return "hint", ext_info
    return "none", None


def _distinct_episodes(infos: Sequence[Dict[str, Any]]) -> int:
    keys = set()
    for info in infos:
        if info.get("date"):
            keys.add(("date", info["date"]))
        else:
            for ep in info.get("episodes") or []:
                keys.add((info.get("season"), ep))
    return len(keys)


def _show_from(texts: Sequence[str]) -> Tuple[str, Optional[int]]:
    for text in texts:
        title, year = clean_show(text)
        if _has_letters(title):
            return title, year
    return "", None


def _analyze_folder(root: str, name: str) -> Optional[Dict[str, Any]]:
    """A candidate item when the top-level folder `name` holds TV, else None."""
    files, dirs, problems = walk(os.path.join(root, name))
    return classify_folder(name, files, dirs, problems)


def classify_folder(name: str, files: Sequence[FileRow], dirs: Sequence[str],
                    problems: Sequence[str] = ()) -> Optional[Dict[str, Any]]:
    """A candidate item when a top-level folder (its listing) holds TV, else None."""
    mark = folder_marker(name)
    videos = [f for f in files if _ext(f[0]) in VIDEO_EXTS and not _system_file(f[0].rsplit("/", 1)[-1])]
    if not videos:
        return None
    counts = {"neutral": 0, "strong": 0, "weak": 0, "date": 0, "guess": 0, "hint": 0, "none": 0}
    infos: List[Dict[str, Any]] = []
    ep_files: List[str] = []
    other: List[str] = []
    hinted: List[str] = []
    for rel, _size, _mtime in videos:
        kind, info = _video_evidence(rel, mark)
        counts[kind] += 1
        if info is not None:
            infos.append(info)
            ep_files.append(rel)
            if kind == "hint":
                hinted.append(rel)
        elif kind == "none":
            other.append(rel)
    n_eps = counts["strong"] + counts["weak"] + counts["date"] + counts["guess"] + counts["hint"]
    if n_eps == 0:
        return None
    season_dirs = sorted({season_dir_number(d.rsplit("/", 1)[-1]) for d in dirs
                          if season_dir_number(d.rsplit("/", 1)[-1]) is not None
                          and any(v[0].startswith(d + "/") for v in videos)})
    seasons = sorted({i["season"] for i in infos if i.get("season") is not None} | set(season_dirs))
    if season_dirs or len(seasons) >= 2:
        kind = "show-folder"
    elif len(ep_files) == 1 and (mark is None or mark["kind"] == "episode"):
        kind = "episode"
    else:
        kind = "season-folder"
    # Show name: the folder name before its marker, else the episode names before theirs.
    texts = []
    if mark is not None:
        texts.append(mark["prefix"])
    elif kind == "show-folder" or season_dirs:
        texts.append(name)
    texts.extend(i.get("prefix") or "" for i in infos[:5])
    if mark is None:
        texts.append(name)
    title, year = _show_from(texts)
    # How sure: a real S01E02 / "Season 1" folder is enough; weaker signs need two
    # different episodes. Guesses and plexfixer.tv's hints never count.
    weak_infos = [i for i in infos if i.get("strength") in ("weak", "date")]
    sure = counts["strong"] > 0 or (len(weak_infos) >= 2 and _distinct_episodes(weak_infos) >= 2)
    reasons = []
    example = ep_files[0].rsplit("/", 1)[-1]
    if kind == "show-folder":
        reasons.append("a TV show folder: {} episode file{} in {} season{} (e.g. {})".format(
            len(ep_files), "" if len(ep_files) == 1 else "s", max(1, len(seasons)),
            "" if len(seasons) <= 1 else "s", example))
    elif kind == "season-folder":
        what = "season {}".format(seasons[0]) if seasons else "a daily show"
        reasons.append("a TV season folder ({}): {} episode files (e.g. {})".format(
            what, len(ep_files), example))
    else:
        reasons.append("a folder holding one TV episode ({})".format(example))
    status = "auto"
    if not sure:
        status = "review"
        if weak_infos:
            reasons.append("the episode numbers are not certain (only {} found), so please check "
                           "it".format("one" if _distinct_episodes(weak_infos) <= 1
                                       else "weak signs"))
        elif counts["guess"]:
            reasons.append("its files are only numbered and the folder name says '{}', which some "
                           "movie series have too (like Open Season 2), so please check it"
                           .format(((mark or {}).get("marker") or "Season").strip(" ._-")))
        # only hints: their own reason is added just below
    if hinted:
        status = "review"
        reasons.append("only Plex Fixer's TV name reader thinks {} is an episode{}, so please "
                       "check it".format(hinted[0].rsplit("/", 1)[-1],
                                         "" if len(hinted) == 1 else
                                         " (and {} more like it)".format(len(hinted) - 1)))
    if other:
        status = "review"
        reasons.append("it also has {} video{} that do{} not look like an episode ({}), so please "
                       "check it".format(len(other), "" if len(other) == 1 else "s",
                                         "es" if len(other) == 1 else "", other[0].rsplit("/", 1)[-1]))
    if problems:
        status = "review"
        reasons.append("part of it could not be read ({})".format(problems[0]))
    if not title:
        status = "review"
        reasons.append("the show name could not be worked out")
    return {
        "src_name": name, "is_dir": True, "kind": kind, "title": title, "year": year,
        "seasons": seasons, "episodes": len(ep_files), "status": status,
        "reason": "; ".join(reasons), "files": files,
        "size_bytes": sum(f[1] for f in files),
    }


def _companions(video: str, others: Sequence[str], video_stems: Sequence[str]) -> List[str]:
    """Top-level side files (subtitles, .nfo, art) that belong to this loose video."""
    stem = _stem(video)
    fstem = stem.casefold()
    out = []
    for name in others:
        low = name.casefold()
        if not low.startswith(fstem) or _ext(name) not in SIDE_EXTS:
            continue
        rest = low[len(fstem):]
        if rest[:1] not in (".", "-", "_", " ", "[", "("):
            continue
        # The longest video name it starts with owns it.
        best = max((s for s in video_stems
                    if low.startswith(s.casefold()) and low[len(s):][:1] in (".", "-", "_", " ", "[", "(")),
                   key=len, default=None)
        if best is not None and best.casefold() == fstem:
            out.append(name)
    return sorted(out)


def _analyze_loose(root: str, names: Sequence[Tuple[str, os.stat_result]]) -> List[Dict[str, Any]]:
    files = {n: st for n, st in names}
    videos = [n for n in files if _ext(n) in VIDEO_EXTS]
    others = [n for n in files if _ext(n) not in VIDEO_EXTS]
    video_stems = [_stem(v) for v in videos]
    found = []
    for v in sorted(videos):
        stem = _stem(v)
        if _SAMPLE_RE.search(stem):
            continue
        info = episode_info(stem)
        if info is None:
            info = external_episode(stem)
        if info is None:
            continue
        found.append((v, info))
    # Weak and date names count when the same show has two or more episodes here
    # (plexfixer.tv's hints never count, not even for each other).
    by_show: Dict[str, List[Dict[str, Any]]] = {}
    for v, info in found:
        if info["strength"] != "hint":
            by_show.setdefault(_show_key(clean_show(info.get("prefix") or "")[0]), []).append(info)
    items = []
    for v, info in found:
        title, year = clean_show(info.get("prefix") or "")
        group = by_show.get(_show_key(title), [])
        status, reasons = "auto", []
        if info["strength"] == "hint":
            status = "review"
            reasons.append("only Plex Fixer's TV name reader thinks this is a TV episode, so "
                           "please check it")
        elif info["date"]:
            reasons.append("a daily-show episode ({})".format(info["date"]))
        else:
            reasons.append("a TV episode ({})".format(info["marker"]))
        if info["strength"] in ("weak", "date") and _distinct_episodes(group) < 2:
            status = "review"
            reasons.append("only one episode like it was found, so please check it")
        if not _has_letters(title):
            status = "review"
            title = ""
            reasons.append("the show name could not be worked out")
        comps = _companions(v, others, video_stems)
        rows = [(n, int(files[n].st_size), float(files[n].st_mtime)) for n in [v] + comps]
        if comps:
            reasons.append("with {} side file{} ({})".format(
                len(comps), "" if len(comps) == 1 else "s", ", ".join(_ext(c) for c in comps[:4])))
        items.append({
            "src_name": v, "is_dir": False, "kind": "episode", "title": title, "year": year,
            "seasons": [info["season"]] if info.get("season") is not None else [],
            "episodes": 1, "status": status, "reason": "; ".join(reasons), "files": rows,
            "size_bytes": sum(r[1] for r in rows),
        })
    return items


def _check_folders(root: str, tv_dest: str) -> Tuple[str, str]:
    root = os.path.abspath(os.path.expanduser(root))
    tv_dest = os.path.abspath(os.path.expanduser(tv_dest))
    if not os.path.isdir(root):
        raise SplitError("The movie folder was not found: {}".format(root))
    if os.path.lexists(tv_dest) and not os.path.isdir(tv_dest):
        raise SplitError("The TV folder is a file, not a folder: {}".format(tv_dest))
    if is_inside(tv_dest, root):
        raise SplitError("The TV folder can't be inside the movie folder (Plex would still see the "
                         "shows as movies). Pick a TV folder next to it instead, for example {}"
                         .format(os.path.join(os.path.dirname(root), "TV Shows")))
    if is_inside(root, tv_dest):
        raise SplitError("The TV folder can't contain the movie folder. Pick a TV folder next to "
                         "it instead, for example {}".format(
                             os.path.join(os.path.dirname(root), "TV Shows")))
    holding = os.path.join(os.path.dirname(root), HOLDING_NAME)
    if is_inside(tv_dest, holding):
        raise SplitError("The TV folder can't be inside Plex Fixer's holding folder.")
    try:
        same = _device_of(root) == _device_of(tv_dest)
    except OSError as exc:
        raise SplitError("Could not check the drives of the two folders ({}).".format(_why(exc)))
    if not same:
        raise SplitError("The TV folder is on a different drive from the movie folder. Shows are "
                         "moved instantly (renamed, never copied), so the TV folder has to be on "
                         "the same drive. Pick or make a TV folder on that drive, for example {}"
                         .format(os.path.join(os.path.dirname(root), "TV Shows")))
    return root, tv_dest


def _assign_destinations(cands: List[Dict[str, Any]], root: str, tv_dest: str) -> List[Dict[str, Any]]:
    """Group the candidates by show and give each one its place in the TV folder."""
    # One year per show title, when the names agree on it.
    years: Dict[str, Set[int]] = {}
    for c in cands:
        if c["title"] and c["year"]:
            years.setdefault(_show_key(c["title"]), set()).add(c["year"])
    for c in cands:
        ys = years.get(_show_key(c["title"])) if c["title"] else None
        if c["title"] and not c["year"] and ys and len(ys) == 1:
            c["year"] = next(iter(ys))
    order = {"show-folder": 0, "season-folder": 1, "episode": 2}
    cands.sort(key=lambda c: (order[c["kind"]], not c["is_dir"], c["src_name"].casefold()))
    taken: Set[str] = set()                  # casefolded destination paths (planned)
    planned_roots: Dict[str, Set[str]] = {}  # show folder made by a rename -> its child names
    items = []
    for c in cands:
        title = c["title"] or "Unknown show"
        show = safe_folder_name("{} ({})".format(title, c["year"]) if c["year"] else title)
        show_dir = os.path.join(tv_dest, show)
        key = show_dir.casefold()
        reasons = [c["reason"]]
        status = c["status"]
        collision = None
        if os.path.lexists(show_dir) and not os.path.isdir(show_dir):
            collision = show_dir                  # a file has the show folder's name
        if c["kind"] == "show-folder" and not os.path.lexists(show_dir) and key not in taken \
                and key not in planned_roots:
            dst = show_dir
            children = {f[0].split("/", 1)[0].casefold() for f in c["files"]}
            planned_roots[key] = children
            taken.add(key)
        else:
            dst = os.path.join(show_dir, c["src_name"])
            child = c["src_name"].casefold()
            if os.path.lexists(dst) or dst.casefold() in taken or \
                    child in planned_roots.get(key, set()):
                collision = collision or dst
            taken.add(dst.casefold())
            planned_roots.setdefault(key, set()).add(child)
        moves = []
        if c["is_dir"]:
            moves.append({"src": os.path.join(root, c["src_name"]), "dst": dst,
                          "src_rel": c["src_name"], "dst_rel": os.path.relpath(dst, tv_dest).replace(os.sep, "/"),
                          "is_dir": True, "size": c["size_bytes"], "mtime": None,
                          "listing": listing_of(c["files"])})
        else:
            for name, size, mtime in c["files"]:
                mdst = os.path.join(show_dir, name)
                # side files: not over anything there now, nor over what another item brings
                # (a show folder renamed to show_dir brings its own top-level names)
                if name != c["src_name"] and (os.path.lexists(mdst) or mdst.casefold() in taken
                                              or name.casefold() in planned_roots.get(key, set())):
                    collision = collision or mdst
                taken.add(mdst.casefold())
                planned_roots.setdefault(key, set()).add(name.casefold())
                moves.append({"src": os.path.join(root, name), "dst": mdst, "src_rel": name,
                              "dst_rel": os.path.relpath(mdst, tv_dest).replace(os.sep, "/"),
                              "is_dir": False, "size": size, "mtime": round(mtime, 3)})
        if collision is not None:
            status = "review"
            reasons.append("{} ({}), so it stays where it is".format(
                "something with the same name is already in the TV folder"
                if os.path.lexists(collision) else
                "another TV item with the same name goes there too",
                os.path.relpath(collision, tv_dest)))
        items.append({
            "id": c["src_name"], "unit_id": c["src_name"],
            "src": moves[0]["src"], "dst": moves[0]["dst"],
            "src_rel": c["src_name"], "dst_rel": moves[0]["dst_rel"],
            "kind": c["kind"], "show": show, "seasons": c["seasons"], "episodes": c["episodes"],
            "reason": "; ".join(reasons), "size_bytes": c["size_bytes"], "status": status,
            "is_dir": c["is_dir"], "moves": moves,
        })
    return items


def scan_mixed(root: str, tv_dest: str, rep: Optional[Reporter] = None) -> Dict[str, Any]:
    """Look through a movie folder and plan where its TV shows go. Changes nothing."""
    rep = rep or Reporter()
    root, tv_dest = _check_folders(root, tv_dest)
    rep.phase("scan", "Reading the folders in {}".format(root))
    try:
        with os.scandir(root) as it:
            top = sorted(it, key=lambda e: e.name.casefold())
    except OSError as exc:
        raise SplitError("The movie folder could not be read ({}).".format(_why(exc)))
    loose: List[Tuple[str, os.stat_result]] = []
    folders: List[str] = []
    left: List[Dict[str, str]] = []
    for entry in top:
        name = entry.name
        if _system_file(name) or name.startswith(".") or name.casefold() in SKIP_TOP_NAMES \
                or name.startswith(HOLDING_NAME):
            continue
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError:
            left.append({"relpath": name, "reason": "could not be read"})
            continue
        if stat.S_ISLNK(st.st_mode):
            left.append({"relpath": name, "reason": "a link (links are left alone)"})
        elif stat.S_ISDIR(st.st_mode):
            folders.append(name)
        elif stat.S_ISREG(st.st_mode):
            loose.append((name, st))
    cands: List[Dict[str, Any]] = []
    total = len(folders) + 1
    for i, name in enumerate(folders, 1):
        rep.progress("scan", i, total, "Looking for TV shows")
        c = _analyze_folder(root, name)
        if c is not None:
            cands.append(c)
    cands.extend(_analyze_loose(root, loose))
    rep.progress("scan", total, total, "Looking for TV shows", force=True)
    rep.phase("plan", "Planning where the TV shows go")
    items = _assign_destinations(cands, root, tv_dest)
    auto = [i for i in items if i["status"] == "auto"]
    loose_videos = sum(1 for n, _st in loose if _ext(n) in VIDEO_EXTS)
    summary = {
        "items": len(items), "auto": len(auto), "review": len(items) - len(auto),
        "shows": len({i["show"] for i in items}),
        "episodes": sum(i["episodes"] for i in items),
        "bytes": sum(i["size_bytes"] for i in items),
        "auto_bytes": sum(i["size_bytes"] for i in auto),
        "folders_looked_at": len(folders), "loose_files_looked_at": len(loose),
        "movies_left_alone": max(0, len(folders) + loose_videos - len(items)),
    }
    return {
        "kind": "split-plan", "version": PLAN_VERSION, "root": root, "tv_dest": tv_dest,
        "tv_dest_exists": os.path.isdir(tv_dest), "created_at": _iso_now(),
        "holding_dir": os.path.join(os.path.dirname(root), HOLDING_NAME),
        "same_volume": True, "items": items, "left_alone": left, "summary": summary,
    }


def _default_out(now: Optional[datetime.datetime] = None) -> str:
    home = os.environ.get("PLEXFIXER_HOME")
    base = os.path.join(os.path.expanduser(home), "reports") if home else \
        os.path.join(PROJECT_DIR, "reports")
    return _unique_dir(os.path.join(base, _now_stamp(now) + RUN_SUFFIX))


def cmd_scan(args: argparse.Namespace, rep: Reporter) -> int:
    plan = scan_mixed(args.folder, args.tv_dest, rep)
    out = os.path.abspath(os.path.expanduser(args.out)) if args.out else _default_out()
    if is_inside(out, plan["root"]):
        raise SplitError("The report folder can't be inside the movie folder.")
    try:
        os.makedirs(out, exist_ok=True)
        plan_path = os.path.join(out, PLAN_NAME)
        _write_json(plan_path, plan)
    except OSError as exc:
        raise SplitError("The plan could not be saved in {} ({}).".format(out, _why(exc)))
    s = plan["summary"]
    rep.phase("report", "Saved the plan")
    rep.say("")
    if not plan["items"]:
        rep.say("No TV shows found in {}. Nothing needs to move.".format(plan["root"]))
    else:
        rep.say("Found {} TV item{} ({} show{}, {}):".format(
            s["items"], "" if s["items"] == 1 else "s", s["shows"], "" if s["shows"] == 1 else "s",
            human_size(s["bytes"])))
        for item in plan["items"][:40]:
            rep.say("  [{}] {}  ->  {}".format("ready" if item["status"] == "auto" else "check",
                                               item["src_rel"], item["dst"]))
        if len(plan["items"]) > 40:
            rep.say("  ... and {} more (see the plan)".format(len(plan["items"]) - 40))
        if s["review"]:
            rep.say("{} marked 'check' will stay where they are unless you include them."
                    .format(s["review"]))
    rep.say("Plan: {}".format(plan_path))
    rep.done(EXIT_OK, report_dir=out, plan=plan_path, summary=s)
    return EXIT_OK


# ---------------------------------------------------------------------------
# Apply: move the TV out
# ---------------------------------------------------------------------------

def _load_plan(report: str) -> Tuple[str, str, Dict[str, Any]]:
    report = os.path.abspath(os.path.expanduser(report))
    path = report if os.path.isfile(report) else os.path.join(report, PLAN_NAME)
    if not os.path.isfile(path):
        raise SplitError("No {} found in {}. Run the split scan first.".format(PLAN_NAME, report))
    try:
        with open(path, encoding="utf-8") as fh:
            plan = json.load(fh)
    except (OSError, ValueError) as exc:
        raise SplitError("The plan could not be read ({}).".format(_why(exc)))
    if not isinstance(plan, dict) or plan.get("kind") != "split-plan":
        raise SplitError("That is not a TV split plan: {}".format(path))
    return os.path.dirname(path), path, plan


def _read_id_list(path: Optional[str], what: str) -> Set[str]:
    if not path:
        return set()
    try:
        with open(os.path.expanduser(path), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise SplitError("The {} list could not be read ({}).".format(what, _why(exc)))
    if not isinstance(data, list) or not all(isinstance(x, str) for x in data):
        raise SplitError("The {} list must be a JSON list of names.".format(what))
    return set(data)


_DAMAGED = "this part of the plan is damaged, so it was left alone (please scan again)"


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _plan_problem(item: Any, root: str, tv_dest: str) -> Optional[str]:
    """Why a plan item can't be used (damaged, or pointing outside the two folders), or None.

    Every move must take a top-level entry of the movie folder to a place inside
    the TV folder, whatever the plan file says.
    """
    if not isinstance(item, dict) or not all(
            isinstance(item.get(k), str) for k in ("id", "src", "dst", "src_rel", "kind", "show")) \
            or not _plain_int(item.get("size_bytes")):
        return _DAMAGED
    moves = item.get("moves")
    if not isinstance(moves, list) or not moves:
        return _DAMAGED
    root_key, tv_key = _fold(root), _fold(tv_dest)
    for mv in moves:
        if not isinstance(mv, dict):
            return _DAMAGED
        src, dst = mv.get("src"), mv.get("dst")
        if not (isinstance(src, str) and isinstance(dst, str) and src and dst
                and isinstance(mv.get("src_rel"), str) and isinstance(mv.get("is_dir"), bool)
                and _plain_int(mv.get("size"))):
            return _DAMAGED
        if mv["is_dir"]:
            listing = mv.get("listing")
            if not isinstance(listing, list) or not all(
                    isinstance(r, list) and len(r) == 3 and isinstance(r[0], str)
                    and _plain_int(r[1]) and _is_number(r[2]) for r in listing):
                return _DAMAGED
        elif not _is_number(mv.get("mtime")):
            return _DAMAGED
        if _fold(os.path.dirname(os.path.normpath(src))) != root_key:
            return "the plan points outside the movie folder ({}), so it was left alone".format(src)
        if _fold(dst) == tv_key or not is_inside(dst, tv_dest):
            return "the plan points outside the TV folder ({}), so it was left alone".format(dst)
    return None


def _roll_back(records: List[Dict[str, Any]], fh) -> List[str]:
    """Put back the parts of an item that moved when the rest of it could not.

    Each step goes on the undo list first. Returns the names that could not go
    back now; they stay on the undo list, so Undo can still put them back.
    """
    stuck: List[str] = []
    for rec in reversed(records):
        if os.path.lexists(rec["src"]) or not os.path.lexists(rec["dst"]):
            stuck.append(rec["src_rel"])
            continue
        _write_line(fh, {"type": "undo-intent", "i": rec["i"], "note": "rollback"})
        try:
            _rename_excl(rec["dst"], rec["src"])
        except OSError:
            stuck.append(rec["src_rel"])
            continue
        _write_line(fh, {"type": "undone", "i": rec["i"],
                         "note": "put back at once: the rest of its item could not move"})
    return stuck


def _check_move(mv: Dict[str, Any]) -> Tuple[Optional[str], bool]:
    """(why this move must not happen, whether the drive failed to answer)."""
    src, dst = mv["src"], mv["dst"]
    try:
        st = os.lstat(src)
    except FileNotFoundError:
        return "it is no longer there", False
    except OSError as exc:
        return "the drive did not answer ({})".format(_why(exc)), True
    if mv["is_dir"]:
        if not stat.S_ISDIR(st.st_mode):
            return "it is no longer a folder", False
        files, _dirs, problems = walk(src)
        if problems:
            return "part of it could not be read ({})".format(problems[0]), True
        problem = listing_problem(mv.get("listing") or [], listing_of(files))
        if problem:
            return problem, False
    else:
        if not stat.S_ISREG(st.st_mode):
            return "it is no longer a plain file", False
        if int(st.st_size) != int(mv["size"]) or \
                abs(float(st.st_mtime) - float(mv.get("mtime") or 0)) > MTIME_TOLERANCE_S:
            return "it changed since the scan (size or date)", False
    if os.path.lexists(dst):
        return "something with that name is already in the TV folder", False
    return None, False


def _check_item(item: Dict[str, Any]) -> Tuple[Optional[str], bool]:
    for mv in item["moves"]:
        problem, io_err = _check_move(mv)
        if problem:
            name = mv["src_rel"]
            return (problem if name == item["src_rel"] else "{}: {}".format(name, problem)), io_err
    return None, False


def _preview_row(item: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": item["id"], "src": item["src"], "dst": item["dst"],
            "reason": str(item.get("reason") or ""), "category": item["kind"],
            "size_bytes": item["size_bytes"], "show": item["show"],
            "status": str(item.get("status") or ""), "files": len(item["moves"])}


def _ensure_dir(path: str, fh) -> None:
    """Make path and any missing parents, noting each folder on the undo list first."""
    missing = []
    p = path
    while not os.path.isdir(p):
        if os.path.lexists(p):
            raise OSError(errno.ENOTDIR, "a file is in the way", p)
        missing.append(p)
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    for d in reversed(missing):
        _write_line(fh, {"type": "mkdir", "path": d})
        try:
            os.mkdir(d)
        except FileExistsError:
            if not os.path.isdir(d):
                raise


def _readme_text(run_dir: str) -> str:
    return ("This folder was made by Plex Fixer when it moved TV shows out of your movie folder\n"
            "into your TV folder. Nothing was deleted, and nothing of yours is kept here: the\n"
            "shows are in the TV folder. This folder only keeps the undo list\n"
            "(" + JOURNAL_NAME + ").\n\n"
            "To put the shows back where they were, run this in Terminal:\n"
            '   python3 -m plexfixer.split undo "' + run_dir + '" --yes\n'
            "(from the Plex Fixer folder), or use Undo in the Plex Fixer app.\n\n"
            "When you are happy with the result you can delete this folder.\n")


def cmd_apply(args: argparse.Namespace, rep: Reporter) -> int:
    report_dir, plan_path, plan = _load_plan(args.report)
    root, tv_dest = plan.get("root") or "", plan.get("tv_dest") or ""
    if not os.path.isdir(root):
        raise SplitError("The movie folder is not there any more: {} (is the drive connected?)"
                         .format(root))
    root, tv_dest = _check_folders(root, tv_dest)
    exclude = _read_id_list(args.exclude, "exclude")
    include = _read_id_list(getattr(args, "include", None), "include")
    rep.phase("apply", "Checking the TV shows before moving them")
    ready: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    items = plan.get("items")
    if not isinstance(items, list):
        raise SplitError("The plan is damaged (it has no list of items). Please scan again.")
    for n, item in enumerate(items, 1):
        rep.progress("apply", n, len(items), "Checking")
        bad = _plan_problem(item, root, tv_dest)
        if bad:
            info = item if isinstance(item, dict) else {}
            skipped.append({"id": info.get("id"), "src": info.get("src"), "reason": bad})
            continue
        keys = {item.get("id"), item.get("unit_id"), item.get("src"), item.get("src_rel")}
        if keys & exclude:
            skipped.append({"id": item["id"], "src": item["src"], "reason": "you chose to leave it"})
            continue
        if item.get("status") != "auto" and not (keys & include or args.include_review):
            skipped.append({"id": item["id"], "src": item["src"],
                            "reason": "marked 'check' in the plan: " + str(item.get("reason", ""))})
            continue
        problem, _io = _check_item(item)
        if problem:
            skipped.append({"id": item["id"], "src": item["src"], "reason": problem})
            continue
        ready.append(item)
    total_bytes = sum(i["size_bytes"] for i in ready)
    if not args.yes:
        rows = [_preview_row(i) for i in ready]
        rep.say("")
        rep.say("Preview only (nothing moved). {} item{} would move to {} ({}):".format(
            len(ready), "" if len(ready) == 1 else "s", tv_dest, human_size(total_bytes)))
        for r in rows[:40]:
            rep.say("  {}  ->  {}".format(r["src"], r["dst"]))
        if len(rows) > 40:
            rep.say("  ... and {} more".format(len(rows) - 40))
        if skipped:
            rep.say("{} left where they are:".format(len(skipped)))
            for s in skipped[:10]:
                rep.say("  {}  ({})".format(s["src"], s["reason"]))
        rep.say("To move them, run the same command again with --yes.")
        rep.done(EXIT_OK, report_dir=report_dir, plan=plan_path, preview=True,
                 preview_items=rows[:PREVIEW_CAP], preview_total=len(rows),
                 summary={"ready": len(ready), "skipped": len(skipped), "bytes": total_bytes})
        return EXIT_OK
    if not ready:
        rep.say("Nothing to move ({} left where they are).".format(len(skipped)))
        result = {"kind": "split-apply-result", "version": PLAN_VERSION, "report_dir": report_dir,
                  "plan": plan_path, "run_dir": None, "journal": None, "moved": [],
                  "skipped": skipped, "failed": [], "interrupted": False, "gave_up": False,
                  "finished_at": _iso_now()}
        result_path = os.path.join(report_dir, RESULT_NAME)
        try:
            _write_json(result_path, result)
        except OSError:
            result_path = None
        rep.done(EXIT_OK, report_dir=report_dir, result=result_path, run_dir=None, journal=None,
                 preview=False, summary={"moved": 0, "skipped": len(skipped), "failed": 0,
                                         "bytes": 0})
        return EXIT_OK
    holding = os.path.join(os.path.dirname(root), HOLDING_NAME)
    run_dir = _unique_dir(os.path.join(holding, _now_stamp() + RUN_SUFFIX))
    try:
        os.makedirs(run_dir)
    except OSError as exc:
        raise SplitError("Could not make the undo folder {} ({}). Nothing was moved.".format(
            run_dir, _why(exc)))
    journal = os.path.join(run_dir, JOURNAL_NAME)
    try:
        with open(os.path.join(run_dir, README_NAME), "w", encoding="utf-8") as fh:
            fh.write(_readme_text(run_dir))
    except OSError:
        pass
    moved: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []
    interrupted = gave_up = False
    fails_in_a_row = 0
    started = _iso_now()
    rep.phase("apply", "Moving {} TV item{} to {}".format(len(ready), "" if len(ready) == 1 else "s",
                                                          tv_dest))
    try:
        fh = open(journal, "x", encoding="utf-8")
    except OSError as exc:
        raise SplitError("Could not start the undo list ({}). Nothing was moved.".format(_why(exc)))
    i = 0
    with fh, _StopFlag() as stop:
        _write_line(fh, {"type": "header", "version": JOURNAL_VERSION, "kind": "split",
                         "root": root, "tv_dest": tv_dest, "report_dir": report_dir,
                         "plan": plan_path, "run_dir": run_dir, "created_at": started})
        try:
            _ensure_dir(tv_dest, fh)                 # on the undo list, so undo removes it again
        except OSError as exc:
            raise SplitError("Could not make the TV folder {} ({}). Nothing was moved.".format(
                tv_dest, _why(exc)), EXIT_ERROR)
        for n, item in enumerate(ready, 1):
            if stop.requested:
                interrupted = True
                break
            if fails_in_a_row >= MAX_FAILS_IN_A_ROW:
                gave_up = True
                break
            problem, _io = _check_item(item)            # again, right before moving
            if problem:
                failed.append({"id": item["id"], "src": item["src"], "reason": problem})
                fails_in_a_row += 1
                rep.progress("apply", n, len(ready), "Moving TV shows")
                continue
            done_here: List[Dict[str, Any]] = []       # the moves of this item that happened
            why: Optional[str] = None
            for mv in item["moves"]:
                i += 1
                record = {"i": i, "item": item["id"], "src": mv["src"], "dst": mv["dst"],
                          "src_rel": mv["src_rel"], "dst_rel": mv.get("dst_rel"),
                          "is_dir": mv["is_dir"], "size": mv["size"], "kind": item["kind"],
                          "show": item["show"]}
                try:
                    _ensure_dir(os.path.dirname(mv["dst"]), fh)
                    _write_line(fh, dict(record, type="intent"))
                    _rename_excl(mv["src"], mv["dst"])
                except OSError as exc:
                    if os.path.lexists(mv["dst"]) and not os.path.lexists(mv["src"]):
                        _write_line(fh, dict(record, type="move", note="confirmed after an error"))
                        done_here.append(record)
                        continue
                    _write_line(fh, {"type": "abandoned", "i": i, "reason": _why(exc)})
                    why = "could not move {} ({})".format(
                        "it" if mv["src_rel"] == item["src_rel"] else mv["src_rel"], _why(exc))
                    break
                _write_line(fh, dict(record, type="move"))
                done_here.append(record)
            if why is None:
                moved.append({"id": item["id"], "src": item["src"], "dst": item["dst"],
                              "kind": item["kind"], "show": item["show"],
                              "size_bytes": item["size_bytes"], "files": len(item["moves"])})
                fails_in_a_row = 0
            else:
                # All or nothing: what already moved of this item goes straight back.
                stuck = _roll_back(done_here, fh) if done_here else []
                if done_here and not stuck:
                    why += "; the files of it that had moved were put back"
                elif stuck:
                    why += ("; {} of its files could not be put back yet (Undo puts them back): {}"
                            .format(len(stuck), ", ".join(stuck[:3])))
                failed.append({"id": item["id"], "src": item["src"], "reason": why,
                               "left_in_tv_folder": stuck})
                fails_in_a_row += 1
            rep.progress("apply", n, len(ready), "Moving TV shows")
    finished = _iso_now()
    result = {"kind": "split-apply-result", "version": PLAN_VERSION, "report_dir": report_dir,
              "plan": plan_path, "root": root, "tv_dest": tv_dest, "run_dir": run_dir,
              "journal": journal, "started_at": started, "finished_at": finished,
              "moved": moved, "skipped": skipped, "failed": failed,
              "interrupted": interrupted, "gave_up": gave_up,
              "summary": {"moved": len(moved), "skipped": len(skipped), "failed": len(failed),
                          "bytes": sum(m["size_bytes"] for m in moved)}}
    result_path: Optional[str] = os.path.join(report_dir, RESULT_NAME)
    try:
        _write_json(result_path, result)
    except OSError as exc:
        rep.log("warning", "The result could not be saved in the report folder ({}).".format(_why(exc)))
        result_path = None
    rep.say("")
    rep.say("Moved {} TV item{} ({}) to {}.".format(len(moved), "" if len(moved) == 1 else "s",
                                                    human_size(result["summary"]["bytes"]), tv_dest))
    if skipped:
        rep.say("{} left where they are.".format(len(skipped)))
    for f in failed[:10]:
        rep.log("warning", "Not moved: {} ({})".format(f["src"], f["reason"]))
    if gave_up:
        rep.log("error", "Stopped after {} failures in a row (is the drive still connected?). "
                         "Everything moved so far is on the undo list.".format(MAX_FAILS_IN_A_ROW))
    if interrupted:
        rep.say("Stopped early (Ctrl-C). Everything moved so far is on the undo list.")
    rep.say("Undo list: {}".format(journal))
    rep.say('To put them back: python3 -m plexfixer.split undo "{}" --yes'.format(run_dir))
    code = EXIT_INTERRUPTED if interrupted else (EXIT_ERROR if (failed or gave_up) else EXIT_OK)
    rep.done(code, report_dir=report_dir, result=result_path, run_dir=run_dir, journal=journal,
             preview=False, summary=result["summary"])
    return code


# ---------------------------------------------------------------------------
# Undo: put everything back
# ---------------------------------------------------------------------------

def _find_journal(path: str) -> Tuple[str, str]:
    path = os.path.abspath(os.path.expanduser(path))
    journal = path if os.path.isfile(path) else os.path.join(path, JOURNAL_NAME)
    if not os.path.isfile(journal):
        raise SplitError("No TV split undo list ({}) found in {}.".format(JOURNAL_NAME, path))
    return os.path.dirname(journal), journal


def read_journal(journal: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    header: Dict[str, Any] = {}
    records: List[Dict[str, Any]] = []
    try:
        with open(journal, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError as exc:
        raise SplitError("The undo list could not be read ({}).".format(_why(exc)))
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue            # a line cut short by a crash
        if not isinstance(rec, dict):
            continue
        if rec.get("type") == "header" and not header:
            header = rec
        else:
            records.append(rec)
    if header.get("kind") != "split":
        raise SplitError("That is not a TV split undo list: {}".format(journal))
    if not all(isinstance(header.get(k), str) and os.path.isabs(header[k])
               for k in ("root", "tv_dest")):
        raise SplitError("The undo list is damaged (it does not say which folders it is for): {}"
                         .format(journal))
    return header, records


def _rebase(path: str, old_base: str, new_base: str) -> str:
    if old_base == new_base:
        return path
    rel = os.path.relpath(path, old_base)
    if rel == os.pardir or rel.startswith(os.pardir + os.sep):
        return path
    return os.path.normpath(os.path.join(new_base, rel))


def _bases(header: Dict[str, Any], run_dir: str) -> Tuple[str, str]:
    """Where the movie folder's parent is now (a drive may come back under another name)."""
    root = header.get("root") or ""
    old_parent = os.path.dirname(root)
    new_parent = os.path.dirname(os.path.dirname(run_dir))   # <parent>/_Plex Fixer Holding/<run>
    if os.path.isdir(root) or not os.path.isdir(os.path.join(new_parent, os.path.basename(root))):
        return old_parent, old_parent
    return old_parent, new_parent


def _undo_state(records: List[Dict[str, Any]]):
    intents: Dict[int, Dict[str, Any]] = {}
    abandoned: Set[int] = set()
    undone: Set[int] = set()
    mkdirs: List[str] = []
    removed: Set[str] = set()
    for rec in records:
        t = rec.get("type")
        i = rec.get("i")
        if t == "intent" and _plain_int(i) and isinstance(rec.get("src"), str) \
                and isinstance(rec.get("dst"), str) and rec["src"] and rec["dst"]:
            intents.setdefault(i, rec)
        elif t == "abandoned" and _plain_int(i):
            abandoned.add(i)
        elif t == "undone" and _plain_int(i):
            undone.add(i)
        elif t == "mkdir" and isinstance(rec.get("path"), str) and rec["path"]:
            if rec["path"] not in mkdirs:
                mkdirs.append(rec["path"])
        elif t == "rmdir" and isinstance(rec.get("path"), str):
            removed.add(rec["path"])
    return intents, abandoned, undone, mkdirs, removed


def _only_system_files(path: str) -> Optional[List[str]]:
    """The hidden system files in a folder when that is all it holds, else None."""
    try:
        names = os.listdir(path)
    except OSError:
        return None
    if all(_system_file(n) for n in names):
        return names
    return None


def cmd_undo(args: argparse.Namespace, rep: Reporter) -> int:
    run_dir, journal = _find_journal(args.run)
    header, records = read_journal(journal)
    old_base, new_base = _bases(header, run_dir)
    intents, abandoned, undone, mkdirs, removed = _undo_state(records)
    todo = [intents[i] for i in sorted(intents, reverse=True)
            if i not in abandoned and i not in undone]
    rows = []
    for rec in todo:
        src, dst = _rebase(rec["src"], old_base, new_base), _rebase(rec["dst"], old_base, new_base)
        rows.append((rec, src, dst))
    left_dirs = [d for d in reversed(mkdirs) if d not in removed]
    rep.phase("undo", "Putting the TV shows back")
    if not args.yes:
        items = [{"id": rec.get("item"), "src": dst, "dst": src, "reason": "put back where it was",
                  "category": rec.get("kind") or "", "size_bytes": rec.get("size") or 0}
                 for rec, src, dst in rows]
        rep.say("")
        if not items:
            rep.say("Nothing left to undo in {}.".format(run_dir))
        else:
            rep.say("Preview only (nothing moved). {} item{} would go back:".format(
                len(items), "" if len(items) == 1 else "s"))
            for r in items[:40]:
                rep.say("  {}  ->  {}".format(r["src"], r["dst"]))
            rep.say("To put them back, run the same command again with --yes.")
        rep.done(EXIT_OK, run_dir=run_dir, journal=journal, preview=True,
                 preview_items=items[:PREVIEW_CAP], preview_total=len(items),
                 summary={"to_undo": len(items)})
        return EXIT_OK
    back: List[Dict[str, Any]] = []
    already: List[Dict[str, Any]] = []
    problems: List[Dict[str, Any]] = []
    interrupted = gave_up = False
    fails_in_a_row = 0
    try:
        fh = open(journal, "a", encoding="utf-8")
    except OSError as exc:
        raise SplitError("The undo list could not be opened ({}).".format(_why(exc)))
    with fh, _StopFlag() as stop:
        for n, (rec, src, dst) in enumerate(rows, 1):
            if stop.requested:
                interrupted = True
                break
            if fails_in_a_row >= MAX_FAILS_IN_A_ROW:
                gave_up = True
                break
            rep.progress("undo", n, len(rows), "Putting the TV shows back")
            i = rec["i"]
            at_src, at_dst = os.path.lexists(src), os.path.lexists(dst)
            if at_src and not at_dst:
                _write_line(fh, {"type": "undone", "i": i, "note": "already in its old place"})
                already.append({"src": src})
                continue
            if not at_dst:
                problems.append({"src": dst, "reason": "it is no longer in the TV folder"})
                continue
            if at_src:
                problems.append({"src": dst, "reason": "something is already at its old place ({})"
                                 .format(src)})
                continue
            try:
                st = os.lstat(dst)
            except OSError as exc:
                problems.append({"src": dst, "reason": "the drive did not answer ({})".format(_why(exc))})
                fails_in_a_row += 1
                continue
            if rec.get("is_dir"):
                if not stat.S_ISDIR(st.st_mode):
                    problems.append({"src": dst, "reason": "it is no longer a folder"})
                    continue
            elif not stat.S_ISREG(st.st_mode) or int(st.st_size) != int(rec.get("size") or 0):
                problems.append({"src": dst, "reason": "it changed since it was moved (size)"})
                continue
            parent = os.path.dirname(src)
            if not os.path.isdir(parent):
                problems.append({"src": dst, "reason": "its old folder is not there ({})".format(parent)})
                continue
            _write_line(fh, {"type": "undo-intent", "i": i})
            try:
                _rename_excl(dst, src)
            except OSError as exc:
                if os.path.lexists(src) and not os.path.lexists(dst):
                    _write_line(fh, {"type": "undone", "i": i, "note": "confirmed after an error"})
                    back.append({"src": dst, "dst": src})
                    fails_in_a_row = 0
                    continue
                problems.append({"src": dst, "reason": "could not move it back ({})".format(_why(exc))})
                fails_in_a_row += 1
                continue
            _write_line(fh, {"type": "undone", "i": i})
            back.append({"src": dst, "dst": src})
            fails_in_a_row = 0
        # Folders the split made: remove them once they are empty again (deepest first).
        dirs_left: List[str] = []
        if not interrupted and not gave_up:
            for d in left_dirs:
                path = _rebase(d, old_base, new_base)
                if not os.path.isdir(path):
                    _write_line(fh, {"type": "rmdir", "path": d, "note": "already gone"})
                    continue
                hidden = _only_system_files(path)
                if hidden is None:
                    dirs_left.append(path)
                    continue
                try:
                    for name in hidden:
                        keep = os.path.join(run_dir, "_hidden system files from undo",
                                            os.path.relpath(path, new_base).replace(os.sep, "_"))
                        os.makedirs(keep, exist_ok=True)
                        target = _unique_dir(os.path.join(keep, name))
                        os.rename(os.path.join(path, name), target)
                    os.rmdir(path)
                except OSError:
                    dirs_left.append(path)
                    continue
                _write_line(fh, {"type": "rmdir", "path": d})
        complete = not problems and not interrupted and not gave_up
        _write_line(fh, {"type": "undo-finished", "at": _iso_now(), "complete": complete,
                         "put_back": len(back), "problems": len(problems)})
    summary = {"put_back": len(back), "already_back": len(already), "problems": len(problems),
               "folders_left": len(dirs_left) if not interrupted and not gave_up else None}
    result = {"kind": "split-undo-result", "version": JOURNAL_VERSION, "run_dir": run_dir,
              "journal": journal, "finished_at": _iso_now(), "put_back": back,
              "problems": problems, "interrupted": interrupted, "gave_up": gave_up,
              "summary": summary}
    try:
        _write_json(os.path.join(run_dir, UNDO_RESULT_NAME), result)
    except OSError:
        pass
    rep.say("")
    if not rows:
        rep.say("Nothing left to undo: everything from this run is already back.")
    else:
        rep.say("Put {} file{} and folder{} back in the movie folder.".format(
            len(back), "" if len(back) == 1 else "s", "" if len(back) == 1 else "s"))
    for p in problems[:10]:
        rep.log("warning", "Not put back: {} ({})".format(p["src"], p["reason"]))
    if gave_up:
        rep.log("error", "Stopped: the drive stopped answering ({} failures in a row). Run undo "
                         "again when it is back.".format(MAX_FAILS_IN_A_ROW))
    if interrupted:
        rep.say("Stopped early (Ctrl-C). Run undo again to finish.")
    code = EXIT_INTERRUPTED if interrupted else (EXIT_ERROR if (problems or gave_up) else EXIT_OK)
    rep.done(code, run_dir=run_dir, journal=journal, preview=False, summary=summary)
    return code


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise _UsageError(message)


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(prog="python3 -m plexfixer.split",
                description="Move the TV shows out of a movie folder into a TV folder "
                            "(Plex needs them in separate libraries).")
    sub = p.add_subparsers(dest="command")
    s = sub.add_parser("scan", help="find the TV shows and plan where they go (changes nothing)")
    s.add_argument("folder", help="the movie folder that has TV shows mixed in")
    s.add_argument("--tv-dest", required=True, help="the TV folder (made if needed; same drive)")
    s.add_argument("--out", help="folder for split-plan.json (default: a new reports folder)")
    s.add_argument("--json-progress", action="store_true", help="JSON lines on stdout for the app")
    a = sub.add_parser("apply", help="move the TV shows (a preview unless --yes)")
    a.add_argument("report", help="the report folder from the scan (or its split-plan.json)")
    a.add_argument("--yes", action="store_true", help="really move them")
    a.add_argument("--exclude", help="JSON list of item ids / src paths to leave alone")
    a.add_argument("--include", help="JSON list of 'check' item ids / src paths to move too")
    a.add_argument("--include-review", action="store_true", help="move the 'check' items too")
    a.add_argument("--json-progress", action="store_true", help="JSON lines on stdout for the app")
    u = sub.add_parser("undo", help="put a split run back (a preview unless --yes)")
    u.add_argument("run", help="the run folder in _Plex Fixer Holding (or its undo list)")
    u.add_argument("--yes", action="store_true", help="really put them back")
    u.add_argument("--json-progress", action="store_true", help="JSON lines on stdout for the app")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    json_mode = "--json-progress" in argv
    command = next((a for a in argv if a in ("scan", "apply", "undo")), "")
    rep = Reporter(json_mode, command)
    try:
        args = build_parser().parse_args(argv)
    except _UsageError as exc:
        rep.error(EXIT_USAGE, "{} (try --help)".format(exc))
        return EXIT_USAGE
    except SystemExit as exc:   # --help
        return int(exc.code or 0)
    if not args.command:
        build_parser().print_help(sys.stderr if json_mode else sys.stdout)
        rep.error(EXIT_USAGE, "Say what to do: scan, apply or undo.")
        return EXIT_USAGE
    handler = {"scan": cmd_scan, "apply": cmd_apply, "undo": cmd_undo}[args.command]
    try:
        return handler(args, rep)
    except SplitError as exc:
        rep.error(exc.code, str(exc))
        return exc.code
    except KeyboardInterrupt:
        rep.error(EXIT_INTERRUPTED, "Stopped (Ctrl-C).")
        return EXIT_INTERRUPTED
    except Exception as exc:  # pragma: no cover - a bug: say so plainly
        rep.error(EXIT_ERROR, "Something unexpected went wrong: {}: {}".format(
            type(exc).__name__, exc))
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
