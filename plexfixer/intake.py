"""Add new downloads to the movie library ("intake"), like FileBot's AMC script or
Radarr's import step. Movies only (TV downloads are left alone).

    python3 -B -m plexfixer.intake scan  <downloads folder> --library <movies folder>
                                         [--target plex|jellyfin|emby|kodi|infuse|generic]
                                         [--no-quality-tags] [--id-tag {none,imdb,tmdb}]
                                         [--no-collections] [--collection-min N]
                                         [--out DIR] [--no-probe | --ffprobe PATH]
                                         [--json-progress]
    python3 -B -m plexfixer.intake apply <report dir> [--yes] [--exclude FILE]
                                         [--include FILE] [--json-progress]
    python3 -B -m plexfixer.intake undo  <run dir> [--yes] [--json-progress]

scan (read-only) looks at the downloads folder with the normal engine
(scan.scan_library through fsview.RealFS, optional ffprobe check,
identify.identify_units) and asks organize.plan_layout for the tidy names, with
the same naming settings `plexfixer scan` takes (--target, --no-quality-tags,
--id-tag, --no-collections, --collection-min). So a new movie gets exactly the
folder and file names the tidy step would give it inside the library
("The.Matrix.1999.1080p.BluRay.x264-GRP/..." -> "The Matrix (1999) [1080p]/The
Matrix (1999) [1080p].mkv", subtitles "...en.srt", artwork "poster.jpg"), and a
later tidy with the same settings never renames it. A movie of a series the
library already keeps in a collection folder ("Alien/") goes into that folder,
as tidy would put it there. It then reads the library (also read-only, no
ffprobe) to find movies that are already there: the same IMDb or TMDB id from
the .nfo files, or the same cleaned-up title + year from the folder, file or
.nfo names. It writes intake-plan.json.

Every movie found in the downloads folder is one item with status "auto" (added
by apply) or "review" (needs the user's OK; apply leaves it alone unless it is
listed with --include). Review reasons: already in the library (both qualities
are shown so the user can decide), another version of it is in the library, two
downloads of the same movie (both picks are shown: on its own each gets its own
folder; both chosen share one folder as Plex versions), not sure which movie it
is, changed in the last few minutes, a very small or unreadable video. Items
with "can_move": false are never moved, not even with --include: TV episodes,
unfinished downloads (a .part/.!qB/.aria2 ... file in the folder), DVD/Blu-ray
disc folders, a folder name that is already taken in the library, and movies
whose files could not all get tidy names. Unfinished downloads, sample clips
and download junk (RARBG.txt, www.YTS.MX.jpg, .DS_Store) are never moved: they
stay in the downloads folder.

apply adds the files of the chosen items. On the same drive (st_dev) each file
is renamed into place. When the downloads folder is on another drive, each file
is copied to a hidden temporary name next to its new name, flushed to disk
(fsync), checked (size and SHA-256 of the copy against the original), renamed
into place, and only then is the original moved into the holding folder of the
downloads drive (<parent of downloads>/_Plex Fixer Holding/<stamp> intake/
originals/...). Safety, as in the rest of the engine:
- Nothing is deleted and nothing is overwritten (on a Mac the rename itself
  refuses to replace a file: renamex_np RENAME_EXCL; elsewhere it checks first).
  A movie is only added into a NEW folder; an existing library folder is never
  filled (a series' collection folder may get a new movie folder inside it).
- Right before each movie, every one of its files must still be exactly as the
  scan saw it (same size, same date within 2 seconds), nothing may be at any of
  its new names, and no unfinished download may have appeared in its folder.
- Each run claims a new folder <parent of the library>/_Plex Fixer Holding/
  <YYYY-MM-DD_HH-MM-SS> intake/ (os.mkdir) with the undo list
  plex-fixer-intake-undo.jsonl (opened with "x"): a header line {kind: "intake",
  created_at, library, inbox, method, ...}, then for every change an "intent"
  line (new library folder; file move with src, dst and size; removal of an
  emptied download folder) written and flushed to disk BEFORE it, copy "step"
  lines (copied, verified, placed, held) and a "done" or "abandoned" line after
  it. If one file of a movie cannot be added, the files of that movie that were
  added are put back at once, so a movie is never split.
- An emptied download folder is removed (os.rmdir only removes empty folders);
  folders that still hold junk stay.
- Ctrl-C stops between two movies (and in the middle of a copy, which is then
  put back). After 20 failures in a row (the drive stopped answering) it stops.
- Without --yes it only shows what it would do.

undo puts every file back where it was (a copied file: the original comes back
from the downloads drive's holding folder and the library copy is put aside in
the run folder, never deleted), re-makes the download folders that were
removed and removes the new library folders once they are empty (hidden
system files such as .DS_Store that Finder made there are moved into the run
folder, never deleted). It moves a file back only while it is at its new name
with the recorded size and nothing is at its old name, and it notes each step
it dealt with ("undone") in the undo list, so running it again is harmless.

--json-progress: stdout carries only JSON lines (phase/progress/log/done/error,
see docs/MAC-APP-CONTRACT.md); all human text goes to stderr. SIGTERM (how the
app stops a helper) is then treated like Ctrl-C: a scan ends with an "error"
event with exit 130 and apply stops between two movies; undo is interrupted
where it is and can simply be run again. undo exits 1 when something could not
be put back.

Python 3.9+, standard library only.
"""
from __future__ import annotations

import argparse
import ctypes
import dataclasses
import datetime
import errno
import hashlib
import json
import os
import re
import signal
import stat
import sys
import threading
import time
import traceback
import unicodedata
try:
    import fcntl
except ImportError:            # Windows
    fcntl = None  # type: ignore[assignment]
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import names
from . import probe as probe_mod
from .decide import looks_like_tv, tv_guard_on
from .fsview import RealFS
from .identify import identify_units, name_candidates, name_key
from .models import (PARTIAL_EXTS, TARGETS, Identity, Kind, MovieUnit, Settings,
                     normalize_target)
from .organize import _clean_collection, align_identities, plan_layout, quality_tag
from .scan import scan_library

__all__ = ["scan_intake", "write_plan", "apply_intake", "undo_intake", "main",
           "IntakeError", "PLAN_NAME", "JOURNAL_NAME", "RESULT_NAME"]

PLAN_NAME = "intake-plan.json"
PLAN_KIND = "intake-plan"
PLAN_VERSION = 1
JOURNAL_NAME = "plex-fixer-intake-undo.jsonl"
JOURNAL_VERSION = 1
RESULT_NAME = "intake-result.json"
UNDO_RESULT_NAME = "intake-undo-result.json"
RUN_SUFFIX = " intake"
UNDO_SYSTEM_DIR = "_hidden system files from undo"
PARKED_DIR = "_copies put aside"          # library copies taken back by undo (never deleted)
ORIGINALS_DIR = "originals"              # downloads-drive run folder: the copied originals
TMP_SUFFIX = ".plexfixer-copy"
COPY_CHUNK = 8 * 1024 * 1024
HOLDING_README = "READ ME - Plex Fixer holding folder.txt"
MTIME_TOLERANCE_S = 2.0          # network drives round file dates
RECENT_S = 300.0                 # a download that changed this recently may still be downloading
MAX_FAILS_IN_A_ROW = 20
PREVIEW_CAP = 5000
LIST_CAP = 500
PART_WALK_CAP = 5000             # files looked at when checking a folder for unfinished downloads
SYSTEM_NAMES = {".ds_store", "thumbs.db", "desktop.ini"}
PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_FFPROBE, EXIT_INTERRUPTED = 0, 1, 2, 3, 130
COMMANDS = ("scan", "apply", "undo")
_NOT_PROBED_EXTS = (".iso",)
# The packed copy of a download: .rar and its .r00/.r01 ... parts, .zip, .7z, split .001
# files and their .sfv/.par2 check files. The unpacked movie is added; these stay behind.
_ARCHIVE_RE = re.compile(r"(?i)\.(?:rar|zip|7z|tar|gz|tgz|bz2|xz|r\d{2,3}|z\d{2}|\d{3}|sfv|par2)$")
# Plex Fixer never collects intake movies into collection folders on its own.
_NO_COLLECTIONS = 10 ** 9
R_ARCHIVE_BEHIND = ("Packed copy of the download (.rar, .zip ...); it stays in the downloads "
                    "folder.")
R_JUNK_BEHIND = "Sample clip or download junk; it stays in the downloads folder."
R_TV = ("This looks like a TV episode, not a movie. Plex Fixer only adds movies here; add TV "
        "shows to your TV library.")
R_GONE = ("The downloads folder or the movie library is not available any more (is the drive "
          "still connected?).")


class IntakeError(Exception):
    """A problem that stops the command, with a plain-English message."""

    def __init__(self, message: str, exit_code: int = EXIT_USAGE):
        super().__init__(message)
        self.exit_code = exit_code


# ---------------------------------------------------------------------------
# Output: human text and --json-progress events
# ---------------------------------------------------------------------------

class Reporter:
    """Human text (stdout, or stderr with --json-progress) and JSON events (stdout)."""

    def __init__(self, json_mode: bool = False, command: str = "intake",
                 out: Any = None, err: Any = None, quiet: bool = False):
        self.json_mode = json_mode
        self.command = command
        self.out = out
        self.err = err
        self.quiet = quiet
        self._last_progress = 0.0
        self._lock = threading.Lock()   # the scanner reports from a few threads

    def _stream(self, name: str) -> Any:
        stream = getattr(self, name)
        return stream if stream is not None else getattr(sys, "std" + name)

    def _write(self, stream: Any, text: str) -> None:
        with self._lock:
            try:
                stream.write(text + "\n")
                stream.flush()
            except (OSError, ValueError):
                pass

    def event(self, obj: Dict[str, Any]) -> None:
        if self.json_mode:
            self._write(self._stream("out"), json.dumps(obj, ensure_ascii=True))

    def say(self, text: str = "") -> None:
        """Result text: stdout normally, stderr with --json-progress."""
        if not self.quiet:
            self._write(self._stream("err" if self.json_mode else "out"), text)

    def note(self, text: str) -> None:
        """Progress text: always stderr."""
        if not self.quiet:
            self._write(self._stream("err"), text)

    def phase(self, phase: str, message: str) -> None:
        self.event({"event": "phase", "phase": phase, "message": message})
        self.note(message)

    def progress(self, phase: str, done: int, total: int, message: str, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_progress < 0.25:
            return
        self._last_progress = now
        self.event({"event": "progress", "phase": phase, "done": int(done), "total": int(total),
                    "message": message})

    def log(self, level: str, message: str) -> None:
        self.event({"event": "log", "level": level, "message": message})
        self.note(("Warning: " if level == "warning" else "") + message)

    def done(self, **fields: Any) -> None:
        self.event(dict({"event": "done", "command": self.command}, **fields))

    def error(self, exit_code: int, message: str) -> None:
        self.event({"event": "error", "command": self.command, "exit": exit_code,
                    "message": message})
        if not self.quiet:
            self._write(self._stream("err"), message)


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

def _cf(path: str) -> str:
    """Compare names like a Mac disk does: ignore letter case and accent spelling."""
    return unicodedata.normalize("NFC", path or "").casefold()


def _fold(path: str) -> str:
    """Comparable form of an absolute path (links resolved, case-folded on Mac/Windows)."""
    real = unicodedata.normalize("NFC", os.path.realpath(os.path.abspath(path)))
    if sys.platform in ("darwin", "win32"):
        real = real.casefold()
    return os.path.normcase(real)


def _inside(path: str, folder: str) -> bool:
    """True when path is folder itself or somewhere below it."""
    p, f = _fold(path), _fold(folder)
    return p == f or p.startswith(f.rstrip(os.sep) + os.sep)


def _device(path: str) -> int:
    return os.stat(path).st_dev


def _same_volume(a: str, b: str) -> bool:
    """True when both folders are on the same drive (so a move is an instant rename)."""
    return _device(a) == _device(b)


def _safe_join(root: str, relpath: str) -> str:
    """Join a plan relpath ("a/b/c") onto root, refusing anything that could escape root."""
    if not relpath or relpath.startswith("/"):
        raise ValueError("not a relative path: {!r}".format(relpath))
    for part in relpath.split("/"):
        if part in ("", ".", "..") or "\x00" in part or (os.name == "nt" and "\\" in part):
            raise ValueError("unsafe path: {!r}".format(relpath))
    return os.path.join(root, *relpath.split("/"))


def _parent(rel: str) -> str:
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


def _base(rel: str) -> str:
    return rel.rsplit("/", 1)[-1]


def _ancestors(rel: str) -> List[str]:
    """Folders above rel, nearest first, without the root ("a/b/c" -> a/b, a)."""
    out = []
    parent = _parent(rel)
    while parent:
        out.append(parent)
        parent = _parent(parent)
    return out


def _under(rel: str, folder: str) -> bool:
    """True when rel is strictly inside folder (case-insensitive)."""
    return _cf(rel).startswith(_cf(folder) + "/") if folder else True


def _taken(path: str) -> bool:
    """True when something is at path under any letter case."""
    if os.path.lexists(path):
        return True
    parent, name = os.path.split(path)
    try:
        entries = os.listdir(parent)
    except OSError:
        return False
    key = _cf(name)
    return any(_cf(e) == key for e in entries)


def _system_file(name: str) -> bool:
    return name.casefold() in SYSTEM_NAMES or name.startswith("._")


def _is_partial(name: str) -> bool:
    return os.path.splitext(name)[1].lower() in PARTIAL_EXTS


def _is_archive(name: str) -> bool:
    """True for the packed copy of a download (.rar, .r00, .zip, .7z, .001, .sfv ...)."""
    return bool(_ARCHIVE_RE.search(name or ""))


def _roots_available(*folders: str) -> bool:
    """True while every one of these folders is still there (the drive is connected)."""
    try:
        return all(folder and os.path.isdir(folder) for folder in folders)
    except (OSError, ValueError):
        return False


def _stamp(now: Optional[datetime.datetime] = None) -> str:
    return (now or datetime.datetime.now()).strftime("%Y-%m-%d_%H-%M-%S")


def _human_size(n: int) -> str:
    if n >= 1_000_000_000:
        return "{:.1f} GB".format(n / 1e9)
    return "{:.0f} MB".format(n / 1e6)


def holding_dir_for(folder: str, settings: Optional[Settings] = None) -> str:
    """The holding folder for a folder: next to it, on the same drive (as cli.holding_dir_for).

    When the folder is the top of a drive, inside it (the scan skips that name).
    """
    name = (settings or Settings()).holding_dirname
    folder = os.path.abspath(folder)
    parent = os.path.dirname(folder.rstrip(os.sep) or folder)
    if not parent or parent == folder or os.path.ismount(folder):
        return os.path.join(folder, name)
    return os.path.join(parent, name)


def default_out_dir(now: Optional[datetime.datetime] = None) -> str:
    """$PLEXFIXER_HOME/reports/<stamp> intake (else the Plex Fixer folder's reports/)."""
    home = os.environ.get("PLEXFIXER_HOME")
    base = os.path.join(os.path.expanduser(home), "reports") if home else os.path.join(
        PROJECT_DIR, "reports")
    return _unused(os.path.join(base, _stamp(now) + RUN_SUFFIX))


def _unused(path: str) -> str:
    base, n = path, 2
    while os.path.lexists(path):
        path, n = "{} ({})".format(base, n), n + 1
    return path


def check_folders(inbox: str, library: str) -> Tuple[str, str]:
    """Absolute (inbox, library) after the whole-run checks. Raises IntakeError."""
    inbox = os.path.abspath(os.path.expanduser(inbox))
    library = os.path.abspath(os.path.expanduser(library))
    for label, path in (("downloads folder", inbox), ("movie library folder", library)):
        if not os.path.isdir(path):
            raise IntakeError("The {} was not found: {}\nIs the drive connected?".format(label, path))
    if _fold(inbox) == _fold(library):
        raise IntakeError("The downloads folder and the movie library are the same folder:\n  {}\n"
                          "Pick the folder your downloads arrive in, and your Movies folder."
                          .format(library))
    if _inside(inbox, library):
        raise IntakeError("The downloads folder is inside the movie library:\n  {}\nPick a "
                          "downloads folder outside the library.".format(inbox))
    if _inside(library, inbox):
        raise IntakeError("The movie library is inside the downloads folder:\n  {}\nPick the "
                          "folder the downloads arrive in, not a folder above the library."
                          .format(library))
    if _inside(inbox, holding_dir_for(library)):
        raise IntakeError("The downloads folder is inside Plex Fixer's holding folder:\n  {}"
                          .format(inbox))
    if _inside(library, holding_dir_for(inbox)):
        raise IntakeError("The movie library is inside Plex Fixer's holding folder:\n  {}"
                          .format(library))
    return inbox, library


def _check_holding(holding: str, library: str) -> None:
    if _inside(holding, library):
        raise IntakeError("The holding folder would be inside the movie folder: {}\n(This happens "
                          "when the movie folder is the top of a drive. Put the movies in a folder "
                          "on that drive instead.)".format(holding))
    parent = holding
    while not os.path.exists(parent):
        nxt = os.path.dirname(parent)
        if nxt == parent:
            raise IntakeError("The holding folder's drive was not found: {}".format(holding))
        parent = nxt
    if _device(parent) != _device(library):
        raise IntakeError("The holding folder is on a different drive than the movie folder:\n"
                          "  {}\n(This happens when the movie folder is the top of a drive. Put "
                          "the movies in a folder on that drive instead.)".format(holding))


# ---------------------------------------------------------------------------
# Rename that never replaces anything
# ---------------------------------------------------------------------------

_RENAME_EXCL = 0x00000004
_renamex = None
if sys.platform == "darwin":
    try:
        _libc = ctypes.CDLL(None, use_errno=True)
        _renamex = _libc.renamex_np
        _renamex.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        _renamex.restype = ctypes.c_int
    except (OSError, AttributeError):
        _renamex = None
_NO_EXCL = {errno.ENOTSUP, errno.EINVAL, errno.ENOSYS, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)}


def _rename_new(src: str, dst: str) -> None:
    """Rename src to dst; never over an existing dst (raises FileExistsError)."""
    if _renamex is not None:
        if _renamex(os.fsencode(src), os.fsencode(dst), _RENAME_EXCL) == 0:
            return
        err = ctypes.get_errno()
        if err == errno.EEXIST:
            raise FileExistsError(err, "something is already at the new name", dst)
        if err not in _NO_EXCL:
            raise OSError(err, os.strerror(err), src)
    if _taken(dst):
        raise FileExistsError(errno.EEXIST, "something is already at the new name", dst)
    os.rename(src, dst)


# ---------------------------------------------------------------------------
# Scan: what is in the downloads folder, and what the library already has
# ---------------------------------------------------------------------------

def _imdb(ident: Optional[Identity]) -> Optional[str]:
    return ((ident.imdb_id if ident else None) or "").strip().lower() or None


def _edition_key(edition: Optional[str]) -> str:
    """Comparable edition ("" = the standard version), like decide.py compares them."""
    if not edition:
        return ""
    return (names.edition_label(edition) or edition).strip().casefold()


def _name_keys(unit: MovieUnit, ident: Optional[Identity]) -> Set[str]:
    """Every "name:<title>|<year>" this copy can be known by."""
    keys: Set[str] = set()
    if ident is not None and ident.year and ident.title:
        keys.add(name_key(names.norm_title(ident.title), ident.year))
    for parsed in name_candidates(unit):
        if parsed.year:
            keys.add(name_key(parsed.norm_title, parsed.year))
    nfo = unit.nfo
    if nfo is not None and nfo.year:
        for title in (nfo.title, nfo.original_title):
            if title:
                keys.add(name_key(names.norm_title(title), nfo.year))
    return keys


class _LibraryIndex:
    """The movies already in the library, found by id or by title + year."""

    def __init__(self, units: Sequence[MovieUnit], identities: Dict[str, Identity]):
        self.by_imdb: Dict[str, List[str]] = {}
        self.by_tmdb: Dict[int, List[str]] = {}
        self.by_name: Dict[str, List[str]] = {}
        self.units = {u.id: u for u in units}
        self.identities = identities
        for unit in sorted(units, key=lambda u: u.id):
            ident = identities.get(unit.id)
            if _imdb(ident):
                self.by_imdb.setdefault(_imdb(ident), []).append(unit.id)
            if ident is not None and ident.tmdb_id:
                self.by_tmdb.setdefault(int(ident.tmdb_id), []).append(unit.id)
            for key in _name_keys(unit, ident):
                self.by_name.setdefault(key, []).append(unit.id)

    def matches(self, unit: MovieUnit, ident: Optional[Identity]) -> List[str]:
        """Library unit ids of the same movie (any edition)."""
        found: List[str] = []
        imdb = _imdb(ident)
        tmdb = int(ident.tmdb_id) if ident is not None and ident.tmdb_id else None
        if imdb:
            found.extend(self.by_imdb.get(imdb, []))
        if tmdb:
            found.extend(self.by_tmdb.get(tmdb, []))
        for key in sorted(_name_keys(unit, ident)):
            for uid in self.by_name.get(key, []):
                other = self.identities.get(uid)
                if imdb and _imdb(other) and _imdb(other) != imdb:
                    continue            # same name, but a different movie by its id
                if tmdb and other is not None and other.tmdb_id and int(other.tmdb_id) != tmdb:
                    continue
                found.append(uid)
        out: List[str] = []
        for uid in found:
            if uid not in out:
                out.append(uid)
        return out

    def describe(self, uid: str) -> Dict[str, Any]:
        unit = self.units[uid]
        ident = self.identities.get(uid)
        return {"folder": unit.folder_relpath or unit.id, "unit_id": uid,
                "title": ident.title if ident else None, "year": ident.year if ident else None,
                "edition": ident.edition if ident else None, "quality": quality_tag(unit),
                "size_bytes": unit.video_bytes}


def _probe_units(units: Sequence[MovieUnit], fs: RealFS, ffprobe: str, settings: Settings,
                 rep: Reporter) -> None:
    """Check each download's main video with ffprobe (fills unit.probe)."""
    jobs: List[Tuple[str, int, float]] = []
    paths: Dict[str, str] = {}
    for unit in units:
        if not unit.videos or unit.videos[0].name.lower().endswith(_NOT_PROBED_EXTS):
            continue
        video = unit.videos[0]
        abs_path = fs.abspath(video.relpath)
        jobs.append((abs_path, video.size, video.mtime))
        paths[unit.id] = abs_path
    if not jobs:
        return
    rep.phase("probe", "Checking {:,} video files".format(len(jobs)))

    def tick(done: int, total: int) -> None:
        rep.progress("probe", done, total, "Checking video files", force=done == total)

    results = probe_mod.probe_many(jobs, ffprobe, workers=max(1, min(int(settings.workers), 8)),
                                   timeout_s=settings.probe_timeout_s, cache=None, progress=tick)
    for unit in units:
        abs_path = paths.get(unit.id)
        if abs_path is not None:
            unit.probe = results.get(abs_path)


def _unit_files(unit: MovieUnit) -> List[Tuple[str, Any]]:
    """(kind, entry) for every file of a unit that may move with it."""
    out = []
    for kind, entries in (("video", unit.videos), ("subtitle", unit.subtitles),
                          ("artwork", unit.artwork), ("nfo", unit.nfos), ("extra", unit.extras),
                          ("other", unit.other)):
        for entry in entries:
            out.append((kind, entry))
    return out


def _quality_text(q: Optional[str]) -> str:
    return q if q else "quality unknown"


class _EnginePlan:
    """organize.plan_layout's answer for some downloads, indexed by unit and by file."""

    def __init__(self, layout: Sequence[Any], ops: Sequence[Any]):
        self.layout = {li.unit_id: li for li in layout}
        self.moves = {op.src: op for op in ops if op.op == "move" and op.src}
        self.holds = {_cf(op.src): op for op in ops if op.op == "to_holding" and op.src}
        self.review_units = {op.unit_id for op in ops if op.op == "move" and op.status != "auto"}

    def held(self, relpath: str) -> Optional[Any]:
        """The to_holding step that covers this file (it stays in the downloads folder)."""
        for path in [relpath] + _ancestors(relpath):
            op = self.holds.get(_cf(path))
            if op is not None:
                return op
        return None


def _alone_plans(scan: Any, identities: Dict[str, Identity], layout: Sequence[Any],
                 settings: Settings) -> Dict[str, _EnginePlan]:
    """Names for each download that shares its library folder with another download.

    Two downloads of one movie get one folder from the engine (as Plex versions:
    "Up (2009) [4K]/Up (2009) - 1080p.mkv"). When the user picks only one of them
    it must get the names of a movie on its own ("Up (2009) [1080p]/Up (2009)
    [1080p].mkv"), so each such download is also planned by itself.
    """
    users: Dict[str, List[str]] = {}
    for li in layout:
        if li.target_folder:
            users.setdefault(_cf(li.target_folder), []).append(li.unit_id)
    shared = sorted(uid for ids in users.values() if len(ids) > 1 for uid in ids)
    if not shared:
        return {}
    # The copies agree on title, year and ids in the shared plan; keep that agreement.
    aligned = align_identities(scan.units, identities)
    by_id = {u.id: u for u in scan.units}
    out: Dict[str, _EnginePlan] = {}
    for uid in shared:
        unit = by_id.get(uid)
        if unit is None:
            continue
        solo = dataclasses.replace(scan, units=[unit])
        own = {uid: aligned[uid]} if uid in aligned else {}
        solo_layout, solo_ops, _collections = plan_layout(solo, own, [], [], settings)
        out[uid] = _EnginePlan(solo_layout, solo_ops)
    return out


class _Collections:
    """The series ("collections") the library already has, for the default collection folders.

    The downloads are planned without collection folders (a series is a
    library-wide choice). A later tidy of the library would still put a new
    movie into its series' folder, so the planner nests it there right away:
    into the series folder the library already has, or into a new one when the
    library holds enough other movies of that series to make one.
    """

    def __init__(self, units: Sequence[MovieUnit], identities: Dict[str, Identity],
                 settings: Settings, library: str):
        self.on = bool(getattr(settings, "use_collections", True))
        self.minimum = max(1, int(getattr(settings, "collection_min_movies", 2) or 2))
        self.library = library
        self.folders: Dict[str, str] = {}          # cf(series) -> its folder in the library
        self.keys: Dict[str, Set[str]] = {}        # cf(series) -> movies (identity keys)
        for unit in units:
            ident = identities.get(unit.id)
            container = _clean_collection(_base(unit.container_relpath)) if unit.container_relpath else None
            name = (_clean_collection(ident.collection) if ident else None) or container
            if not name:
                continue
            ckey = _cf(name).strip()
            self.keys.setdefault(ckey, set()).add(ident.key if ident and ident.key else "unit:" + unit.id)
            if container and unit.container_relpath and _cf(container).strip() == ckey:
                self.folders.setdefault(ckey, unit.container_relpath)

    def folder_for(self, ident: Optional[Identity]) -> Tuple[str, Optional[str]]:
        """(series folder to nest the movie in or "", why it cannot be added there)."""
        name = _clean_collection(ident.collection) if (self.on and ident is not None) else None
        if not name:
            return "", None
        ckey = _cf(name).strip()
        if ckey in self.folders:
            return self.folders[ckey], None
        others = self.keys.get(ckey, set()) - {ident.key}
        if len(others) + 1 < self.minimum:
            return "", None
        folder = names.sanitize_component(name)
        path = os.path.join(self.library, folder)
        if _taken(path):
            # Not a series folder Plex Fixer knows (that one was returned above): maybe a
            # movie's own folder. Never nest a new movie inside it.
            return "", ('This movie belongs to the "{}" series, but something else in your library '
                        'is already named "{}". Check where it should go.'.format(name, folder))
        return folder, None


class _Planner:
    """Turns the engine's inbox plan into intake items (one per download)."""

    def __init__(self, inbox: str, library: str, scan: Any, identities: Dict[str, Identity],
                 joint: _EnginePlan, alone: Dict[str, _EnginePlan], index: _LibraryIndex,
                 settings: Settings, now_ts: float, series: Optional[_Collections] = None):
        self.inbox, self.library = inbox, library
        self.scan, self.identities, self.index = scan, identities, index
        self.settings, self.now_ts = settings, now_ts
        self.joint, self.alone = joint, alone
        self.series = series
        self.units = {u.id: u for u in scan.units}
        self.folder_users: Dict[str, List[str]] = {}     # target folder -> copies going there
        for li in joint.layout.values():
            if li.target_folder:
                self.folder_users.setdefault(_cf(li.target_folder), []).append(li.unit_id)
        self.partials = list(scan.partial_downloads)
        self.download_dirs = [d.relpath for d in scan.skipped_dirs if d.reason == "download folder"]
        self.tv_guard = tv_guard_on(settings)

    def _own(self, unit: MovieUnit) -> _EnginePlan:
        """The plan this download gets when it is added on its own."""
        return self.alone.get(unit.id, self.joint)

    def _src(self, unit: MovieUnit) -> str:
        """What the user sees moving: the download's own folder, or its video when the folder
        holds other movies too (a "pack" folder, or loose files in the downloads folder)."""
        if unit.folder_relpath and not unit.shared_folder:
            return unit.folder_relpath
        return unit.videos[0].relpath if unit.videos else unit.id

    def _still_downloading(self, unit: MovieUnit) -> bool:
        folder = unit.folder_relpath
        if folder:
            if any(_under(p.relpath, folder) for p in self.partials):
                return True
            return any(_under(d, folder) for d in self.download_dirs)
        stems = [_cf(names.split_known_ext(v.name)[0]) for v in unit.videos]
        return any("/" not in p.relpath and any(_cf(p.name).startswith(s) for s in stems if s)
                   for p in self.partials)

    def item(self, unit: MovieUnit) -> Dict[str, Any]:
        own = self._own(unit)
        li = own.layout.get(unit.id)
        ident = self.identities.get(unit.id)
        quality = quality_tag(unit)
        # The engine leaves TV-looking downloads alone (no tidy names), so they are never added.
        tv = self.tv_guard and looks_like_tv(unit)
        src = self._src(unit)
        item: Dict[str, Any] = {
            "id": unit.id,
            "title": li.title if li else (ident.title if ident else unit.id),
            "year": li.year if li else (ident.year if ident else None),
            "edition": li.edition if li else (ident.edition if ident else None),
            "quality": quality,
            "status": "auto", "can_move": True, "reason": "", "reasons": [],
            "notes": list(li.notes) if li else [],
            "src": src, "src_folder": unit.folder_relpath,
            "src_abs": _safe_join(self.inbox, src) if src else self.inbox,
            "dst": "", "dst_abs": "", "files": [], "left_behind": [], "size_bytes": 0,
            "existing": [], "collection": None,
            "identity": {"key": ident.key if ident else None,
                         "source": ident.source if ident else None,
                         "confidence": ident.confidence if ident else None,
                         "imdb_id": ident.imdb_id if ident else None,
                         "tmdb_id": ident.tmdb_id if ident else None},
        }
        blocked: List[str] = []
        review: List[str] = []
        if tv:
            blocked.append(R_TV)
        if unit.disc_structure:
            blocked.append("This is a DVD or Blu-ray disc folder. Add it to your library by hand.")
        if self._still_downloading(unit):
            blocked.append("Still downloading (an unfinished file is in its folder). Scan again "
                           "when the download has finished.")
        target = li.target_folder if (li is not None and not tv and not unit.disc_structure) else ""
        prefix = ""
        if target and self.series is not None:
            prefix, problem = self.series.folder_for(ident)
            if problem:
                review.append(problem)
            if prefix:
                item["collection"] = _base(prefix)
        if target:
            dst = _join(prefix, target)
            item["dst"] = dst
            item["dst_abs"] = _safe_join(self.library, dst)
            files, behind, problem = self._plan_files(unit, own, target, prefix)
            item["files"], item["left_behind"] = files, behind
            if problem:
                blocked.append(problem)
            if _taken(item["dst_abs"]):
                blocked.append('Your library already has a folder named "{}". Plex Fixer never '
                               "adds files to an existing folder.".format(dst))
            if unit.id in self.alone:
                item["versions"] = self._versions(unit, prefix)
        elif not blocked:
            blocked.append("Plex Fixer could not work out a library name for it.")
        if not item["files"] and not blocked:
            blocked.append("No movie file to add was found.")
        item["size_bytes"] = sum(max(int(f["size"]), 0) for f in item["files"])
        self._review_reasons(unit, ident, item, quality, review, own)
        reasons = blocked + review
        item["reasons"] = reasons
        if blocked:
            item["can_move"] = False
        if reasons:
            item["status"] = "review"
            item["reason"] = reasons[0]
        else:
            item["reason"] = 'New movie: it goes into your library as "{}".'.format(item["dst"])
        return item

    def _plan_files(self, unit: MovieUnit, plan: _EnginePlan, target: str, prefix: str = ""
                    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        """(files to move, files that stay behind, why it cannot move) under one plan."""
        files: List[Dict[str, Any]] = []
        behind: List[Dict[str, Any]] = []
        bad_names = False
        for kind, entry in _unit_files(unit):
            held = plan.held(entry.relpath)
            if held is not None:
                behind.append({"src": entry.relpath, "reason": held.reason,
                               "size_bytes": max(int(entry.size), 0)})
                continue
            op = plan.moves.get(entry.relpath)
            dst = op.dst if op is not None else entry.relpath
            if not dst or not _under(dst, target):
                bad_names = True
                continue
            files.append({"src": entry.relpath, "dst": _join(prefix, dst), "kind": kind,
                          "size": int(entry.size), "mtime": float(entry.mtime)})
        for group in (unit.samples, unit.junk, unit.system):
            for entry in group:
                if not any(lb["src"] == entry.relpath for lb in behind):
                    behind.append({"src": entry.relpath, "size_bytes": max(int(entry.size), 0),
                                   "reason": R_JUNK_BEHIND})
        problem = ("Plex Fixer could not work out tidy names for all of its files."
                   if bad_names else None)
        return files, behind, problem

    def _versions(self, unit: MovieUnit, prefix: str) -> Dict[str, Any]:
        """Two or more downloads of one movie share a folder when all of them are added.

        The item's own "dst"/"files" are the names it gets on its own (when it is
        the only one picked); "versions" holds the shared names (Plex versions in
        one folder) and the other picks, so the user sees both choices and apply
        uses the shared names only when every one of them is added.
        """
        li = self.joint.layout.get(unit.id)
        target = li.target_folder if li is not None else ""
        files, _behind, problem = (self._plan_files(unit, self.joint, target, prefix)
                                   if target else ([], [], "no shared name"))
        copies = []
        for uid in sorted(self.folder_users.get(_cf(target), [])) if target else []:
            other = self.units.get(uid)
            if other is None:
                continue
            copies.append({"id": uid, "src": self._src(other), "quality": quality_tag(other),
                           "size_bytes": other.video_bytes})
        return {"dst": _join(prefix, target) if target else "", "files": files,
                "with": [c["id"] for c in copies if c["id"] != unit.id], "copies": copies,
                "usable": bool(target) and problem is None}

    def _review_reasons(self, unit: MovieUnit, ident: Optional[Identity], item: Dict[str, Any],
                        quality: Optional[str], review: List[str], own: _EnginePlan) -> None:
        matches = self.index.matches(unit, ident)
        if matches:
            existing = [self.index.describe(uid) for uid in matches]
            item["existing"] = existing
            mine = _edition_key(ident.edition if ident else None)
            same = [e for e in existing if _edition_key(e.get("edition")) == mine]
            if same:
                there = same[0]
                review.append('Already in your library as "{}" ({}). This download is {}. Nothing '
                              "is moved; decide which copy you want.".format(
                                  there["folder"], _quality_text(there["quality"]),
                                  _quality_text(quality)))
            else:
                there = existing[0]
                review.append('Your library has another version of this movie: "{}" ({}). This '
                              "download is {}. Tick it if you want both.".format(
                                  there["folder"], _quality_text(there["quality"]),
                                  _quality_text(quality)))
        li = self.joint.layout.get(unit.id)
        if li is not None and item["dst"]:
            users = self.folder_users.get(_cf(li.target_folder), [])
            if len(users) > 1:
                review.append("{} downloads of this movie are here. Pick the one you want (both "
                              "would share one folder as Plex versions).".format(len(users)))
        if ident is None or ident.confidence == "low" or not item["year"]:
            review.append("Plex Fixer is not sure which movie this is (no year in its name). "
                          "Check the name before adding it.")
        elif unit.id in own.review_units:
            review.append("Plex Fixer is not sure which movie this is. Check it before adding it.")
        recent = [f for f in item["files"] if float(f["mtime"]) > self.now_ts - RECENT_S]
        if recent:
            review.append("This download changed in the last few minutes, so it may still be "
                          "downloading. Scan again when it has finished.")
        if unit.videos and 0 <= unit.video_bytes < self.settings.tiny_video_bytes:
            review.append("The movie file is only {}, which is very small for a whole movie (it "
                          "may be a sample or a fake).".format(_human_size(unit.video_bytes)))
        probe = unit.probe
        if probe is not None and not probe.ok and not (probe.error or "").startswith(
                probe_mod.ERR_CANNOT_RUN):
            review.append("The movie file could not be read{}.".format(
                " ({})".format(probe.error) if probe.error else ""))


def _join(folder: str, rel: str) -> str:
    return folder + "/" + rel if folder and rel else (rel or folder)


def _left_in_inbox(scan: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for entry in scan.partial_downloads:
        out.append({"path": entry.relpath, "reason": "Unfinished download.",
                    "size_bytes": max(int(entry.size), 0)})
    for skipped in scan.skipped_dirs:
        out.append({"path": skipped.relpath, "reason": "Not looked at: {}.".format(skipped.reason),
                    "size_bytes": max(int(skipped.size_bytes or 0), 0)})
    return out[:LIST_CAP]


def make_settings(target: Optional[str] = None, quality_tags: bool = True,
                  id_tag: Optional[str] = None, use_collections: bool = True,
                  collection_min: Optional[int] = None, min_tier: Optional[int] = None,
                  workers: Optional[int] = None) -> Settings:
    """The naming settings, read the same way as `plexfixer scan` reads them (cli.make_settings)."""
    defaults = Settings()
    return dataclasses.replace(
        defaults,
        target=normalize_target(target or defaults.target),
        quality_tags=bool(quality_tags),
        id_tag=id_tag or defaults.id_tag,
        use_collections=bool(use_collections),
        collection_min_movies=(int(collection_min) if collection_min is not None
                               else defaults.collection_min_movies),
        min_tier=int(min_tier) if min_tier is not None else defaults.min_tier,
        workers=int(workers) if workers is not None else defaults.workers)


def scan_intake(inbox: str, library: str, settings: Optional[Settings] = None,
                ffprobe: Optional[str] = None, reporter: Optional[Reporter] = None,
                now: Optional[datetime.datetime] = None) -> Dict[str, Any]:
    """Read the downloads folder and the library (read-only) and return the intake plan."""
    rep = reporter or Reporter(quiet=True)
    inbox, library = check_folders(inbox, library)
    settings = settings or Settings()
    when = now or datetime.datetime.now()
    # Collections are a library-wide choice: the downloads alone never make a collection
    # folder (the planner nests a movie in its series' folder from the library instead).
    inbox_settings = dataclasses.replace(settings, collection_min_movies=_NO_COLLECTIONS,
                                         use_collections=False)

    rep.phase("scan", "Reading your downloads folder")
    inbox_fs = RealFS(inbox)
    scan = scan_library(inbox_fs, inbox_settings,
                        progress=lambda m: rep.progress("scan", 0, 0, m))
    for problem in scan.errors[:20]:
        rep.log("warning", "Downloads folder: " + problem)
    if ffprobe:
        _probe_units(scan.units, inbox_fs, ffprobe, settings, rep)
    rep.phase("identify", "Working out which movie each download is")
    identities = identify_units(scan.units)
    rep.phase("plan", "Working out the library names")
    layout, ops, _collections = plan_layout(scan, identities, [], [], inbox_settings)
    joint = _EnginePlan(layout, ops)
    alone = _alone_plans(scan, identities, layout, inbox_settings)

    rep.phase("scan", "Looking through your library for movies you already have")
    lib_scan = scan_library(RealFS(library), settings,
                            progress=lambda m: rep.progress("scan", 0, 0, m))
    for problem in lib_scan.errors[:20]:
        rep.log("warning", "Library: " + problem)
    lib_identities = identify_units(lib_scan.units)
    index = _LibraryIndex(lib_scan.units, lib_identities)
    series = _Collections(lib_scan.units, lib_identities, settings, library)

    rep.phase("plan", "Checking each download against your library")
    planner = _Planner(inbox, library, scan, identities, joint, alone, index, settings,
                       time.mktime(when.timetuple()), series)
    items = [planner.item(unit) for unit in sorted(scan.units, key=lambda u: u.id)]
    left = _left_in_inbox(scan)
    auto = [i for i in items if i["status"] == "auto"]
    cross = not _same_volume(inbox, library)
    summary = {
        "downloads": len(items),
        "auto": len(auto),
        "review": sum(1 for i in items if i["status"] == "review" and i["can_move"]),
        "blocked": sum(1 for i in items if not i["can_move"]),
        "already_in_library": sum(1 for i in items if i["existing"]),
        "auto_bytes": sum(i["size_bytes"] for i in auto),
        "left_in_inbox": len(scan.partial_downloads) + len(scan.skipped_dirs),
        "library_movies": len(lib_scan.units),
        "probed": bool(ffprobe),
        "different_drives": cross,
    }
    return {
        "kind": PLAN_KIND, "version": PLAN_VERSION,
        "created_at": when.replace(microsecond=0).isoformat(),
        "inbox": inbox, "library": library, "holding_dir": holding_dir_for(library, settings),
        "inbox_holding_dir": holding_dir_for(inbox, settings) if cross else None,
        "different_drives": cross,
        "probed": bool(ffprobe), "ffprobe": ffprobe,
        "settings": {"target": settings.target, "quality_tags": settings.quality_tags,
                     "id_tag": settings.id_tag, "use_collections": settings.use_collections,
                     "collection_min": settings.collection_min_movies,
                     "holding_dirname": settings.holding_dirname},
        "items": items, "left_in_inbox": left, "summary": summary,
    }


def write_plan(plan: Dict[str, Any], out_dir: str) -> str:
    """Write intake-plan.json into out_dir (made if needed). Returns its path."""
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, PLAN_NAME)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(plan, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    os.replace(tmp, path)
    return path


def find_plan(report: str) -> str:
    path = os.path.abspath(os.path.expanduser(report))
    if os.path.isdir(path):
        path = os.path.join(path, PLAN_NAME)
    if not os.path.isfile(path):
        raise IntakeError("No {} was found at: {}\nRun the intake scan first.".format(
            PLAN_NAME, report))
    return path


def load_plan(path: str) -> Dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as fh:
            plan = json.load(fh)
    except (OSError, ValueError) as exc:
        raise IntakeError("The intake plan could not be read: {}\n  {}".format(path, exc))
    if not isinstance(plan, dict) or plan.get("kind") != PLAN_KIND:
        raise IntakeError("This is not an intake plan: {}".format(path))
    if int(plan.get("version") or 0) > PLAN_VERSION:
        raise IntakeError("This intake plan was made by a newer Plex Fixer: {}".format(path))
    return plan


# ---------------------------------------------------------------------------
# The undo list
# ---------------------------------------------------------------------------

class _Journal:
    """Write-ahead undo list: an intent line before each change, then done/abandoned.

    A file copied from another drive also gets "step" lines (copied, verified,
    placed, held) as it goes, so undo knows how far it got.
    """

    def __init__(self, path: str, header: Optional[Dict[str, Any]] = None, append: bool = False):
        self.path = path
        self.fh = open(path, "a" if append else "x", encoding="utf-8")
        self.i = 0
        if header is not None:
            self._write(dict(header, type="header", version=JOURNAL_VERSION))

    def _write(self, record: Dict[str, Any]) -> None:
        try:
            self.fh.write(json.dumps(record, ensure_ascii=True) + "\n")
            self.fh.flush()
            os.fsync(self.fh.fileno())
        except OSError as exc:
            raise IntakeError("The undo list could not be written ({}). Stopped so that every "
                              "move stays on the list.".format(exc.strerror or exc), EXIT_ERROR)

    def intent(self, action: str, **fields: Any) -> Dict[str, Any]:
        self.i += 1
        record = dict(fields, type="intent", i=self.i, action=action)
        self._write(record)
        return record

    def step(self, record: Dict[str, Any], step: str, **fields: Any) -> None:
        record.setdefault("steps", []).append(step)
        record.update(fields)
        self._write(dict(fields, type="step", i=record["i"], step=step))

    def done(self, record: Dict[str, Any], note: Optional[str] = None) -> None:
        self._write(dict({"type": "done", "i": record["i"]}, **({"note": note} if note else {})))

    def abandoned(self, record: Dict[str, Any]) -> None:
        self._write({"type": "abandoned", "i": record["i"]})

    def undone(self, i: int, note: Optional[str] = None) -> None:
        self._write(dict({"type": "undone", "i": i}, **({"note": note} if note else {})))

    def close(self) -> None:
        try:
            self.fh.close()
        except OSError:
            pass


def _read_journal(path: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]], Dict[int, str], Set[int]]:
    """(header, intents in order, {i: "done"|"abandoned"}, undone i's). A torn last line is ignored.

    The step lines of a copied file are folded into its intent ("steps": [...]).
    """
    header: Dict[str, Any] = {}
    intents: List[Dict[str, Any]] = []
    by_i: Dict[int, Dict[str, Any]] = {}
    outcome: Dict[int, str] = {}
    undone: Set[int] = set()
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError as exc:
        raise IntakeError("The undo list could not be read: {}\n  {}".format(path, exc))
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        kind = rec.get("type")
        if kind == "header":
            header = rec
        elif kind == "intent" and isinstance(rec.get("i"), int):
            intents.append(rec)
            by_i[rec["i"]] = rec
        elif kind == "step" and isinstance(rec.get("i"), int) and rec["i"] in by_i:
            target = by_i[rec["i"]]
            target.setdefault("steps", []).append(rec.get("step"))
            target.update({k: v for k, v in rec.items() if k not in ("type", "i", "step")})
        elif kind in ("done", "abandoned") and isinstance(rec.get("i"), int):
            outcome[rec["i"]] = kind
        elif kind == "undone" and isinstance(rec.get("i"), int):
            undone.add(rec["i"])
    if header.get("kind") != "intake":
        raise IntakeError("This is not an intake undo list: {}".format(path))
    return header, intents, outcome, undone


def _park_system_files(folder: str, run_dir: str, rel: str) -> None:
    """Move .DS_Store and friends out of a folder into the run folder (never delete)."""
    for name in os.listdir(folder):
        if not _system_file(name):
            continue
        try:
            target_dir = _safe_join(os.path.join(run_dir, UNDO_SYSTEM_DIR), rel)
        except ValueError:
            target_dir = os.path.join(run_dir, UNDO_SYSTEM_DIR)
        os.makedirs(target_dir, exist_ok=True)
        _rename_new(os.path.join(folder, name), _unused(os.path.join(target_dir, name)))


def _park(path: str, run_dir: str, rel: str) -> None:
    """Move a file Plex Fixer made in the library (a copy) into the run folder (never delete)."""
    try:
        target = _safe_join(os.path.join(run_dir, PARKED_DIR), rel)
    except ValueError:
        target = os.path.join(run_dir, PARKED_DIR, os.path.basename(path))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    _rename_new(path, _unused(target))


class _Where:
    """The folders one run works in."""

    def __init__(self, inbox: str, library: str, run_dir: str, inbox_run_dir: Optional[str] = None):
        self.inbox, self.library, self.run_dir = inbox, library, run_dir
        self.inbox_run_dir = inbox_run_dir

    def held(self, rec: Dict[str, Any]) -> str:
        if not self.inbox_run_dir or not rec.get("held"):
            raise ValueError("this step has no holding place")
        return _safe_join(self.inbox_run_dir, rec["held"])


def _held_path(rec: Dict[str, Any], where: _Where) -> Optional[str]:
    """Where the original of a copied file waits in the holding folder (None: no such place)."""
    try:
        return where.held(rec)
    except ValueError:
        return None


def _is_file_of_size(path: str, size: int) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and int(st.st_size) == size


def _is_our_copy(dst: str, rec: Dict[str, Any]) -> bool:
    """Is the file at dst the checked copy this step made? Size and SHA-256 must match;
    without a recorded SHA-256 the copy was never checked, so it cannot have been placed."""
    sha = rec.get("sha256")
    if not sha or not _is_file_of_size(dst, int(rec.get("size", -1))):
        return False
    try:
        return _sha256_of(dst) == sha
    except OSError:
        return False


def _undo_copy(rec: Dict[str, Any], where: _Where) -> Tuple[bool, Optional[str]]:
    """Undo a file copied from another drive, as far as it got (see _copy_file).

    The step lines say how far it got, but the last one may be missing (the run
    ended, or the undo list could not be written, right after a step). So the
    disk is checked too: an original found in the holding folder (with the
    recorded size) goes back, and a library file that is the checked copy (the
    recorded size and SHA-256) is put aside.
    """
    steps = set(rec.get("steps") or [])
    src = _safe_join(where.inbox, rec["src"])
    dst = _safe_join(where.library, rec["dst"])
    size = int(rec.get("size", -1))
    if "held" not in steps and not os.path.lexists(src):
        held = _held_path(rec, where)
        if held is not None and _is_file_of_size(held, size):
            steps.add("held")
    if "placed" not in steps and _is_our_copy(dst, rec):
        steps.add("placed")
    if "held" not in steps and not os.path.lexists(src) and "placed" in steps:
        # The original is gone from both places: the library copy is all there is.
        return False, ('The original of "{}" is not in the downloads folder or the holding '
                       'folder, so the library copy "{}" stays.'.format(rec["src"], rec["dst"]))
    if "held" in steps:
        held = where.held(rec)
        if os.path.lexists(held):
            if os.path.lexists(src):
                return False, ('"{}" is back in the downloads folder already, and the original is '
                               'still in the holding folder; both are left as they are.'.format(
                                   rec["src"]))
            os.makedirs(os.path.dirname(src), exist_ok=True)
            _rename_new(held, src)
        elif not os.path.lexists(src):
            return False, 'The original of "{}" is not in the holding folder any more.'.format(
                rec["src"])
    if "placed" in steps:
        try:
            st = os.lstat(dst)
        except FileNotFoundError:
            return True, None               # the library copy was put aside already
        if not stat.S_ISREG(st.st_mode) or int(st.st_size) != size:
            return False, '"{}" changed after it was added, so it stays.'.format(rec["dst"])
        _park(dst, where.run_dir, rec["dst"])
        return True, None
    tmp_rel = rec.get("tmp")
    if tmp_rel:
        tmp = _safe_join(where.library, tmp_rel)
        if os.path.lexists(tmp):
            _park(tmp, where.run_dir, tmp_rel)
    return True, None


def _undo_step(rec: Dict[str, Any], where: _Where) -> Tuple[bool, Optional[str]]:
    """Put one change back. (True, None) when it is back (now or already), else (False, why)."""
    action = rec.get("action")
    inbox, library, run_dir = where.inbox, where.library, where.run_dir
    if action == "move" and rec.get("method") == "copy":
        return _undo_copy(rec, where)
    if action == "move":
        src = _safe_join(inbox, rec["src"])
        dst = _safe_join(library, rec["dst"])
        try:
            st = os.lstat(dst)
        except FileNotFoundError:
            st = None
        src_there = os.path.lexists(src)
        if st is None:
            if src_there:
                return True, None           # already back (or it never moved)
            return False, '"{}" is not in the library any more.'.format(rec["dst"])
        if src_there:
            return False, ('"{}" is back in the downloads folder already, and the library copy '
                           '"{}" is still there; both are left as they are.'.format(
                               rec["src"], rec["dst"]))
        if not stat.S_ISREG(st.st_mode) or int(st.st_size) != int(rec.get("size", -1)):
            return False, '"{}" changed after it was added, so it stays.'.format(rec["dst"])
        os.makedirs(os.path.dirname(src), exist_ok=True)
        _rename_new(dst, src)
        return True, None
    if action == "mkdir":
        folder = _safe_join(library, rec["dst"])
        if not os.path.lexists(folder):
            return True, None
        if os.path.islink(folder) or not os.path.isdir(folder):
            return False, '"{}" is not a folder any more.'.format(rec["dst"])
        left = os.listdir(folder)
        if left and all(_system_file(n) for n in left):
            _park_system_files(folder, run_dir, rec["dst"])
            left = os.listdir(folder)
        if left:
            return False, 'The new library folder "{}" is not empty, so it stays.'.format(rec["dst"])
        os.rmdir(folder)
        return True, None
    if action == "rmdir":
        folder = _safe_join(inbox, rec["src"])
        if os.path.isdir(folder):
            return True, None
        if os.path.lexists(folder):
            return False, 'Something else is at "{}" now.'.format(rec["src"])
        os.makedirs(folder)
        return True, None
    return False, "unknown step {!r}".format(action)


def _undo_records(records: Sequence[Dict[str, Any]], where: _Where,
                  journal: _Journal) -> Tuple[List[str], int]:
    """Undo these steps in the order given, noting each one dealt with.

    Returns (problems, files that are back in the downloads folder)."""
    problems: List[str] = []
    files_back = 0
    for rec in records:
        try:
            ok, why = _undo_step(rec, where)
        except (OSError, ValueError) as exc:
            ok, why = False, "{}: {}".format(rec.get("src") or rec.get("dst"),
                                             getattr(exc, "strerror", None) or exc)
        if ok:
            journal.undone(rec["i"])
            files_back += 1 if rec.get("action") == "move" else 0
        elif why:
            problems.append(why)
    return problems, files_back


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------

class _StopFlag:
    """While active, Ctrl-C only asks the loop to stop before the next movie."""

    def __init__(self) -> None:
        self.requested = False
        self._old = None

    def __enter__(self) -> "_StopFlag":
        if threading.current_thread() is threading.main_thread():
            self._old = signal.signal(signal.SIGINT, self._handler)
        return self

    def _handler(self, signum, frame) -> None:  # noqa: ARG002
        self.requested = True

    def __exit__(self, *exc) -> None:
        if self._old is not None:
            signal.signal(signal.SIGINT, self._old)


class _CopyStopped(OSError):
    """Ctrl-C (or Cancel in the app) arrived while a file was being copied."""


def _matches_list(item: Dict[str, Any], wanted: Set[str], inbox: str) -> bool:
    keys = {item.get("id") or "", item.get("src") or "", item.get("src_abs") or ""}
    keys.discard("")
    if item.get("src"):
        keys.add(os.path.join(inbox, *item["src"].split("/")))
    return bool(keys & wanted)


def select_items(plan: Dict[str, Any], exclude: Iterable[str] = (), include: Iterable[str] = ()
                 ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """(items to add, items left alone with a "why") for this run.

    Downloads of one movie that are all chosen share one folder (the "versions"
    names); one chosen on its own keeps its own names.
    """
    excl, incl = set(exclude or ()), set(include or ())
    chosen: List[Dict[str, Any]] = []
    left: List[Dict[str, Any]] = []
    inbox = plan.get("inbox") or ""
    for item in plan.get("items") or []:
        if not item.get("can_move", False):
            left.append({"id": item.get("id"), "src": item.get("src"), "why": item.get("reason")})
        elif _matches_list(item, excl, inbox):
            left.append({"id": item.get("id"), "src": item.get("src"), "why": "you left it out"})
        elif item.get("status") == "auto" or _matches_list(item, incl, inbox):
            chosen.append(item)
        else:
            left.append({"id": item.get("id"), "src": item.get("src"),
                         "why": item.get("reason") or "it needs your OK"})
    picked = {i.get("id") for i in chosen}
    out = []
    for item in chosen:
        versions = item.get("versions") or {}
        others = versions.get("with") or []
        if versions.get("usable") and others and all(o in picked for o in others):
            library = plan.get("library") or ""
            item = dict(item, dst=versions["dst"], files=list(versions["files"]),
                        dst_abs=_safe_join(library, versions["dst"]) if library else "",
                        shared_folder=True)
            item["size_bytes"] = sum(max(int(f["size"]), 0) for f in item["files"])
        out.append(item)
    return out, left


def _walk_for_partials(folder: str) -> bool:
    """True when an unfinished download is anywhere in folder (looks at a bounded number)."""
    seen = 0
    for dirpath, dirnames, filenames in os.walk(folder):
        for name in filenames:
            seen += 1
            if _is_partial(name):
                return True
            if seen > PART_WALK_CAP:
                return False
    return False


def _precheck(item: Dict[str, Any], inbox: str, library: str, created: Set[str]) -> Optional[str]:
    """Why this movie must not move now, or None when everything is as the scan saw it."""
    target = item.get("dst") or ""
    try:
        target_abs = _safe_join(library, target)
    except ValueError:
        return "its library name is not safe"
    if _cf(target) not in created and _taken(target_abs):
        return 'a folder named "{}" is already in your library'.format(target)
    for f in item.get("files") or []:
        try:
            src = _safe_join(inbox, f["src"])
            dst = _safe_join(library, f["dst"])
        except (KeyError, ValueError):
            return "the plan has an unsafe path"
        if not _under(f["dst"], target):
            return "the plan has a file outside the movie's folder"
        try:
            st = os.lstat(src)
        except FileNotFoundError:
            return '"{}" is not in the downloads folder any more'.format(f["src"])
        if not stat.S_ISREG(st.st_mode):
            return '"{}" is not a plain file any more'.format(f["src"])
        if not _unchanged(st, f):
            return '"{}" changed after the scan (scan again)'.format(f["src"])
        if _taken(dst):
            return 'something is already at "{}"'.format(f["dst"])
    folder = item.get("src_folder") or ""
    if folder:
        try:
            if _walk_for_partials(_safe_join(inbox, folder)):
                return "it is still downloading (an unfinished file is in its folder)"
        except ValueError:
            return "the plan has an unsafe path"
    return None


def _unchanged(st: os.stat_result, f: Dict[str, Any]) -> bool:
    """True when a file still has the size (and date) the scan saw."""
    if int(st.st_size) != int(f.get("size", -1)):
        return False
    return not (f.get("mtime") and abs(float(st.st_mtime) - float(f["mtime"])) > MTIME_TOLERANCE_S)


def _dirs_to_make(item: Dict[str, Any], library: str, created: Set[str]) -> List[str]:
    """Library folders this movie needs that are not there yet, parents first."""
    target = item.get("dst") or ""
    wanted: List[str] = []
    for f in item.get("files") or []:
        for rel in reversed(_ancestors(f["dst"])):
            if rel not in wanted:
                wanted.append(rel)
    out = []
    for rel in wanted:
        if _cf(rel) in created:
            continue                    # made earlier in this run (Plex versions share a folder)
        if _under(target, rel) and os.path.isdir(_safe_join(library, rel)):
            continue                    # a folder above the movie's own that is there already
        out.append(rel)
    return out


def _emptied_folders(item: Dict[str, Any]) -> List[str]:
    """Download folders of this movie that may be empty now, deepest first."""
    top = item.get("src_folder") or ""
    if not top:
        return []
    found: Set[str] = set()
    for f in item.get("files") or []:
        for rel in _ancestors(f["src"]):
            if rel == top or _under(rel, top):
                found.add(rel)
    found.add(top)
    return sorted(found, key=lambda r: (-r.count("/"), r))


def _sha256_of(path: str, stop: Optional[_StopFlag] = None) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            if stop is not None and stop.requested:
                raise _CopyStopped(errno.EINTR, "stopped while checking the copy")
            chunk = fh.read(COPY_CHUNK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _full_fsync(fd: int) -> None:
    """fsync; on a Mac also ask the drive itself to write its cache out (F_FULLFSYNC)."""
    full = getattr(fcntl, "F_FULLFSYNC", None) if fcntl is not None else None
    if full is not None:
        try:
            fcntl.fcntl(fd, full)
            return
        except OSError:
            pass                        # not supported by this drive: a plain fsync below
    os.fsync(fd)


def _tmp_name(dst_rel: str, i: int) -> str:
    """A hidden temporary name next to dst for a copy that is not checked yet."""
    return _join(_parent(dst_rel), ".{}.{}{}".format(_base(dst_rel)[:120], i, TMP_SUFFIX))


def _copy_file(f: Dict[str, Any], item: Dict[str, Any], where: _Where, journal: _Journal,
               stop: Optional[_StopFlag], tick: Optional[Callable[[int], None]]) -> Dict[str, Any]:
    """Add one file from another drive. Raises OSError when it could not (nothing half-done
    is left in the library: _undo_copy puts back whatever happened).

    copy to a hidden temporary name next to its new name -> fsync -> check size and
    SHA-256 of both -> rename into place (never over anything) -> move the original
    into the downloads drive's holding folder. Each step is noted in the undo list.
    """
    src = _safe_join(where.inbox, f["src"])
    dst = _safe_join(where.library, f["dst"])
    held_rel = "/".join([ORIGINALS_DIR, f["src"]])
    tmp_rel = _tmp_name(f["dst"], journal.i + 1)
    rec = journal.intent("move", src=f["src"], dst=f["dst"], size=int(f["size"]),
                         mtime=float(f.get("mtime") or 0), item=item.get("id"), method="copy",
                         tmp=tmp_rel, held=held_rel)
    tmp = _safe_join(where.library, tmp_rel)
    try:
        before = os.lstat(src)
        if not _unchanged(before, f):
            raise OSError(errno.EAGAIN, "it changed after the scan", src)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except OSError:
        # Nothing was made: whatever may be at the temporary name is not ours, so it stays.
        journal.abandoned(rec)
        raise
    try:
        digest = hashlib.sha256()
        copied = 0
        with os.fdopen(fd, "wb") as out, open(src, "rb") as inp:
            while True:
                if stop is not None and stop.requested:
                    raise _CopyStopped(errno.EINTR, "stopped while copying")
                chunk = inp.read(COPY_CHUNK)
                if not chunk:
                    break
                out.write(chunk)
                digest.update(chunk)
                copied += len(chunk)
                if tick is not None:
                    tick(copied)
            out.flush()
            _full_fsync(out.fileno())
        # Best effort: some network and FAT drives refuse to set these.
        try:
            os.chmod(tmp, stat.S_IMODE(before.st_mode))
        except OSError:
            pass
        try:
            os.utime(tmp, ns=(before.st_atime_ns, before.st_mtime_ns))
        except OSError:
            pass
        sha = digest.hexdigest()
        journal.step(rec, "copied", sha256=sha)
        after = os.lstat(src)
        if (int(after.st_size), after.st_mtime_ns) != (int(before.st_size), before.st_mtime_ns):
            raise OSError(errno.EAGAIN, "it changed while it was being copied", src)
        if int(os.lstat(tmp).st_size) != int(before.st_size) or _sha256_of(tmp, stop) != sha:
            raise OSError(errno.EIO, "the copy is not the same as the original", tmp)
        journal.step(rec, "verified")
        _rename_new(tmp, dst)
        journal.step(rec, "placed")
        held = where.held(rec)
        os.makedirs(os.path.dirname(held), exist_ok=True)
        _rename_new(src, held)
        journal.step(rec, "held")
    except IntakeError:
        # The undo list could not be written: put this file back while we still know how
        # far it got, then stop the whole run (nothing more may happen off the list).
        try:
            ok, _why = _undo_copy(rec, where)
        except (OSError, ValueError):
            ok = False
        if ok:
            try:
                journal.undone(rec["i"], note="stopped part way")
            except IntakeError:
                pass                    # undo finds it back already (it checks the disk)
        raise
    except (OSError, ValueError) as exc:
        try:
            ok, why = _undo_copy(rec, where)
        except (OSError, ValueError) as inner:
            ok, why = False, str(getattr(inner, "strerror", None) or inner)
        if ok:
            try:
                journal.undone(rec["i"], note="stopped part way")
            except IntakeError:
                pass
            raise
        # Left as it is in the undo list (no done/undone line), so undo can try again later.
        err = OSError(getattr(exc, "errno", None) or errno.EIO,
                      str(getattr(exc, "strerror", None) or exc))
        err.left_behind = why or 'part of "{}" could not be put back'.format(f["src"])  # type: ignore[attr-defined]
        raise err from exc
    journal.done(rec)
    return rec


def _move_item(item: Dict[str, Any], where: _Where, journal: _Journal, created: Set[str],
               copy: bool = False, stop: Optional[_StopFlag] = None,
               tick: Optional[Callable[[int], None]] = None
               ) -> Tuple[bool, Optional[str], List[str]]:
    """Move one movie. (ok, why not, problems while putting a half-moved movie back).

    Same drive: a rename that never replaces anything. Another drive (copy=True):
    _copy_file, file by file.
    """
    inbox, library = where.inbox, where.library
    done: List[Dict[str, Any]] = []
    made: List[str] = []
    copied = [0]

    def file_tick(n: int, base: int) -> None:
        if tick is not None:
            tick(base + n)

    try:
        for rel in _dirs_to_make(item, library, created):
            rec = journal.intent("mkdir", dst=rel, item=item.get("id"))
            try:
                os.mkdir(_safe_join(library, rel))
            except OSError:
                journal.abandoned(rec)
                raise
            journal.done(rec)
            done.append(rec)
            made.append(_cf(rel))
        for f in item.get("files") or []:
            if copy:
                base = copied[0]
                done.append(_copy_file(f, item, where, journal, stop,
                                       lambda n, b=base: file_tick(n, b)))
                copied[0] += max(int(f["size"]), 0)
                continue
            src = _safe_join(inbox, f["src"])
            dst = _safe_join(library, f["dst"])
            rec = journal.intent("move", src=f["src"], dst=f["dst"], size=int(f["size"]),
                                 mtime=float(f.get("mtime") or 0), item=item.get("id"),
                                 method="rename")
            try:
                _rename_new(src, dst)
            except OSError:
                # Did the rename happen anyway (e.g. a lost network reply)?
                if os.path.lexists(dst) and not os.path.lexists(src):
                    journal.done(rec, note="confirmed after an error")
                    done.append(rec)
                    continue
                journal.abandoned(rec)
                raise
            journal.done(rec)
            done.append(rec)
    except OSError as exc:
        problems, _back = _undo_records(list(reversed(done)), where, journal)
        if getattr(exc, "left_behind", None):
            problems.insert(0, exc.left_behind)  # type: ignore[attr-defined]
        for key in made:
            created.discard(key)
        if isinstance(exc, _CopyStopped):
            why = "stopped before it was finished; nothing of it was added"
        else:
            why = "could not move it ({}); nothing of it was moved".format(exc.strerror or exc)
        if problems:
            why = "could not move it ({}); some files could not be put back".format(
                exc.strerror or exc)
        return False, why, problems
    created.update(made)
    for rel in _emptied_folders(item):
        folder = _safe_join(inbox, rel)
        try:
            if not os.path.isdir(folder) or os.path.islink(folder) or os.listdir(folder):
                continue
        except OSError:
            continue
        rec = journal.intent("rmdir", src=rel, item=item.get("id"))
        try:
            os.rmdir(folder)
        except OSError:
            journal.abandoned(rec)
            continue
        journal.done(rec)
    return True, None, []


def _write_holding_readme(holding: str) -> None:
    path = os.path.join(holding, HOLDING_README)
    if os.path.exists(path):
        return
    text = ("This folder was made by Plex Fixer.\n\n"
            "It holds the undo lists of Plex Fixer runs, and things that were moved out of your\n"
            "movie folder. Nothing was deleted. Each run has its own dated folder.\n\n"
            "Runs named '... intake' added new downloads to your library. When the downloads\n"
            "were on another drive, the originals wait in that drive's holding folder.\n"
            "To put a run's movies back into the downloads folder, run this in Terminal:\n"
            "   python3 -m plexfixer.intake undo \"<that run's folder>\" --yes\n")
    try:
        with open(path, "x", encoding="utf-8") as fh:
            fh.write(text)
    except OSError:
        pass


def make_run_dir(holding: str, now: Optional[datetime.datetime] = None) -> str:
    """Claim a new dated folder "<holding>/<stamp> intake" (made here with os.mkdir, so two
    runs can never share one; "... intake (2)" when the name is taken)."""
    try:
        os.makedirs(holding, exist_ok=True)
    except OSError as exc:
        raise IntakeError("The holding folder could not be made: {}\n  {}".format(holding, exc))
    base = os.path.join(holding, _stamp(now) + RUN_SUFFIX)
    path, n = base, 2
    while True:
        try:
            os.mkdir(path)
            return path
        except FileExistsError:
            path, n = "{} ({})".format(base, n), n + 1
            if n > 1000:
                raise IntakeError("No free run folder name in: {}".format(holding))
        except OSError as exc:
            raise IntakeError("The run folder could not be made: {}\n  {}".format(path, exc))


def _check_inbox_holding(holding: str, inbox: str, library: str) -> None:
    """The downloads drive's holding folder (for originals) must be on that drive."""
    if _inside(holding, library):
        raise IntakeError("The downloads drive's holding folder would be inside the movie "
                          "folder: {}".format(holding))
    parent = holding
    while not os.path.exists(parent):
        nxt = os.path.dirname(parent)
        if nxt == parent:
            raise IntakeError("The holding folder's drive was not found: {}".format(holding))
        parent = nxt
    if _device(parent) != _device(inbox):
        raise IntakeError("The holding folder for the downloads is on a different drive than the "
                          "downloads folder: {}".format(holding))


def _drop_broken_versions(chosen: List[Dict[str, Any]], plan: Dict[str, Any], inbox: str,
                          library: str) -> List[Dict[str, Any]]:
    """Shared "versions" names only when every partner can still be added.

    When one download of a pair changed or went away after the scan, the other
    gets the names of a movie on its own, so a later tidy never renames it.
    """
    if not any(i.get("shared_folder") for i in chosen):
        return chosen
    own = {i.get("id"): i for i in plan.get("items") or []}
    bad: Set[str] = set()
    for item in chosen:
        if not item.get("shared_folder"):
            continue
        try:
            problem = _precheck(item, inbox, library, set())
        except OSError as exc:
            problem = str(exc)
        if problem is not None:
            bad.add(item.get("id") or "")
    if not bad:
        return chosen
    out = []
    for item in chosen:
        partners = (item.get("versions") or {}).get("with") or []
        if (item.get("shared_folder") and item.get("id") in own
                and any(p in bad for p in partners)):
            item = own[item.get("id")]
        out.append(item)
    return out


def _preview_item(item: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": item.get("id"), "src": item.get("src_abs"), "dst": item.get("dst_abs"),
            "reason": item.get("reason"), "category": "intake",
            "size_bytes": int(item.get("size_bytes") or 0), "status": item.get("status"),
            "title": item.get("title"), "year": item.get("year"), "quality": item.get("quality")}


def apply_intake(report: str, yes: bool = False, exclude: Iterable[str] = (),
                 include: Iterable[str] = (), reporter: Optional[Reporter] = None,
                 now: Optional[datetime.datetime] = None) -> Dict[str, Any]:
    """Move the chosen downloads into the library (a preview without yes=True)."""
    rep = reporter or Reporter(quiet=True)
    plan_path = find_plan(report)
    plan = load_plan(plan_path)
    report_dir = os.path.dirname(plan_path)
    inbox, library = check_folders(plan.get("inbox") or "", plan.get("library") or "")
    holding = plan.get("holding_dir") or holding_dir_for(library)
    _check_holding(holding, library)
    copy = not _same_volume(inbox, library)
    inbox_holding = None
    if copy:
        inbox_holding = plan.get("inbox_holding_dir") or holding_dir_for(inbox)
        _check_inbox_holding(inbox_holding, inbox, library)
    chosen, left = select_items(plan, exclude, include)
    chosen = _drop_broken_versions(chosen, plan, inbox, library)
    result: Dict[str, Any] = {
        "kind": "intake-result", "version": PLAN_VERSION, "plan": plan_path,
        "report_dir": report_dir, "inbox": inbox, "library": library, "preview": not yes,
        "method": "copy" if copy else "move",
        "chosen": len(chosen), "added": [], "skipped": [], "failed": [], "not_chosen": left,
        "run_dir": None, "journal": None, "interrupted": False, "stopped_early": False,
        "preview_items": [_preview_item(i) for i in chosen[:PREVIEW_CAP]],
    }
    if not yes:
        return result
    run_dir = make_run_dir(holding, now)
    inbox_run_dir = make_run_dir(inbox_holding, now) if inbox_holding else None
    _write_holding_readme(holding)
    if inbox_holding:
        _write_holding_readme(inbox_holding)
    journal_path = os.path.join(run_dir, JOURNAL_NAME)
    header = {"kind": "intake", "inbox": inbox, "library": library, "plan": plan_path,
              "run_dir": run_dir, "inbox_run_dir": inbox_run_dir,
              "method": "copy" if copy else "move",
              "created_at": (now or datetime.datetime.now()).replace(microsecond=0).isoformat()}
    journal = _Journal(journal_path, header)
    where = _Where(inbox, library, run_dir, inbox_run_dir)
    result.update(run_dir=run_dir, journal=journal_path, inbox_run_dir=inbox_run_dir)
    created: Set[str] = set()
    fails_in_row = 0
    rep.phase("apply", "{} {:,} movies to your library".format(
        "Copying" if copy else "Adding", len(chosen)))
    try:
        with _StopFlag() as stop:
            for n, item in enumerate(chosen, 1):
                if stop.requested:
                    result["interrupted"] = True
                    break
                label = "{} {}".format("Copying" if copy else "Adding", item.get("title"))
                rep.progress("apply", n - 1, len(chosen), label)
                try:
                    problem = _precheck(item, inbox, library, created)
                except OSError as exc:
                    problem = "the drive did not answer the check ({})".format(exc.strerror or exc)
                    fails_in_row += 1
                if problem is not None:
                    result["skipped"].append({"id": item.get("id"), "src": item.get("src"),
                                              "title": item.get("title"), "why": problem})
                    rep.log("warning", "Skipped {}: {}".format(item.get("src"), problem))
                else:
                    total = max(int(item.get("size_bytes") or 0), 1)

                    def tick(done_bytes: int, n=n, label=label, total=total) -> None:
                        rep.progress("apply", n - 1, len(chosen), "{} ({:.0f}%)".format(
                            label, 100.0 * min(done_bytes, total) / total))

                    ok, why, problems = _move_item(item, where, journal, created, copy=copy,
                                                   stop=stop, tick=tick)
                    if ok:
                        fails_in_row = 0
                        result["added"].append({"id": item.get("id"), "src": item.get("src"),
                                                "dst": item.get("dst"), "title": item.get("title"),
                                                "year": item.get("year"),
                                                "files": len(item.get("files") or []),
                                                "size_bytes": item.get("size_bytes", 0)})
                    elif stop.requested and not problems:
                        result["skipped"].append({"id": item.get("id"), "src": item.get("src"),
                                                  "title": item.get("title"), "why": why})
                        result["interrupted"] = True
                        break
                    else:
                        fails_in_row += 1
                        result["failed"].append({"id": item.get("id"), "src": item.get("src"),
                                                 "title": item.get("title"), "why": why,
                                                 "problems": problems})
                        rep.log("error", "Could not add {}: {}".format(item.get("src"), why))
                if fails_in_row >= MAX_FAILS_IN_A_ROW:
                    result["stopped_early"] = True
                    rep.log("error", "Stopped after {} failures in a row (is the drive still "
                                     "connected?).".format(fails_in_row))
                    break
        rep.progress("apply", len(chosen), len(chosen), "Done", force=True)
    finally:
        journal.close()
        result["result"] = os.path.join(run_dir, RESULT_NAME)
        try:
            with open(result["result"], "w", encoding="utf-8") as fh:
                json.dump({k: v for k, v in result.items() if k != "preview_items"}, fh,
                          ensure_ascii=False, indent=1)
        except OSError:
            pass
    return result


# ---------------------------------------------------------------------------
# Undo
# ---------------------------------------------------------------------------

def find_journal(path: str) -> str:
    path = os.path.abspath(os.path.expanduser(path))
    if os.path.isdir(path):
        path = os.path.join(path, JOURNAL_NAME)
    if not os.path.isfile(path):
        raise IntakeError("No intake undo list ({}) was found at: {}".format(JOURNAL_NAME, path))
    return path


def undo_intake(path: str, yes: bool = False, reporter: Optional[Reporter] = None
                ) -> Dict[str, Any]:
    """Put an intake run back (a preview without yes=True). Safe to run again."""
    rep = reporter or Reporter(quiet=True)
    journal_path = find_journal(path)
    header, intents, outcome, undone = _read_journal(journal_path)
    inbox, library = header.get("inbox") or "", header.get("library") or ""
    run_dir = os.path.dirname(journal_path)
    todo = [rec for rec in reversed(intents)
            if rec["i"] not in undone and outcome.get(rec["i"]) != "abandoned"]
    result: Dict[str, Any] = {
        "kind": "intake-undo", "run_dir": run_dir, "journal": journal_path, "preview": not yes,
        "steps": len(todo), "files": sum(1 for r in todo if r.get("action") == "move"),
        "moved_back": 0, "problems": [], "preview_items": []}
    for rec in todo[:PREVIEW_CAP]:
        if rec.get("action") == "move":
            result["preview_items"].append({
                "src": os.path.join(library, *rec["dst"].split("/")),
                "dst": os.path.join(inbox, *rec["src"].split("/")),
                "reason": "Back to the downloads folder.", "category": "intake",
                "size_bytes": int(rec.get("size") or 0)})
    if not yes or not todo:
        return result
    for label, folder in (("downloads folder", inbox), ("movie library folder", library)):
        if not os.path.isdir(folder):
            raise IntakeError("The {} is not available: {}\nIs the drive connected?".format(
                label, folder))
    rep.phase("undo", "Putting {:,} files back".format(result["files"]))
    journal = _Journal(journal_path, append=True)
    where = _Where(inbox, library, run_dir, header.get("inbox_run_dir"))
    try:
        result["problems"], result["moved_back"] = _undo_records(todo, where, journal)
    finally:
        journal.close()
    try:
        with open(os.path.join(run_dir, UNDO_RESULT_NAME), "w", encoding="utf-8") as fh:
            json.dump({k: v for k, v in result.items() if k != "preview_items"}, fh,
                      ensure_ascii=False, indent=1)
    except OSError:
        pass
    return result


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise _UsageError("{}\n(run with --help to see how to use it)".format(message))


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="python3 -m plexfixer.intake",
                     description="Add new downloads to your movie library with tidy Plex names.")
    sub = parser.add_subparsers(dest="command")
    s = sub.add_parser("scan", help="look at a downloads folder (read-only) and plan the import")
    s.add_argument("inbox", help="the folder your finished downloads arrive in")
    s.add_argument("--library", required=True, help="your organised Movies folder")
    s.add_argument("--out", help="folder for intake-plan.json")
    s.add_argument("--no-probe", action="store_true", help="do not check the videos with ffprobe")
    s.add_argument("--ffprobe", help="path to ffprobe")
    # The naming choices are the same as `plexfixer scan` takes (and mean the same), so a
    # movie added here gets exactly the names a later tidy of the library would give it.
    defaults = Settings()
    s.add_argument("--target", choices=TARGETS, default=defaults.target,
                   help="which media server the names are made for: plex (default), jellyfin, "
                        "emby, kodi, infuse or generic")
    s.add_argument("--no-quality-tags", action="store_true",
                   help='no "[1080p]" quality tag in the new names')
    s.add_argument("--id-tag", choices=("none", "imdb", "tmdb"), default=defaults.id_tag,
                   help="add the IMDb / TMDB number to folder names ({imdb-...} for Plex)")
    s.add_argument("--no-collections", action="store_true",
                   help="never put a new movie into its series' collection folder")
    s.add_argument("--collection-min", type=_collection_min, metavar="N",
                   default=defaults.collection_min_movies,
                   help="the library makes a collection folder from N movies of a series "
                        "(default: %(default)s)")
    s.add_argument("--min-quality", type=int, choices=(360, 480, 576, 720),
                   default=defaults.min_tier, metavar="{360,480,576,720}",
                   help="as for plexfixer scan (default: %(default)s)")
    s.add_argument("--workers", type=_workers, default=defaults.workers, metavar="N",
                   help="how many files to check at the same time (default: %(default)s)")
    s.add_argument("--json-progress", action="store_true", help="JSON lines on stdout")
    a = sub.add_parser("apply", help="move the planned downloads into the library")
    a.add_argument("report", help="the folder with intake-plan.json")
    a.add_argument("--yes", action="store_true", help="really do it (otherwise only a preview)")
    a.add_argument("--exclude", help="JSON list of item ids or source folders to leave out")
    a.add_argument("--include", help="JSON list of 'review' item ids or source folders to add too")
    a.add_argument("--json-progress", action="store_true", help="JSON lines on stdout")
    u = sub.add_parser("undo", help="put an intake run back")
    u.add_argument("run", help="the run folder (or its plex-fixer-intake-undo.jsonl)")
    u.add_argument("--yes", action="store_true", help="really do it (otherwise only a preview)")
    u.add_argument("--json-progress", action="store_true", help="JSON lines on stdout")
    return parser


def _collection_min(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a whole number")
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def _workers(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a whole number")
    if not 1 <= value <= 32:
        raise argparse.ArgumentTypeError("must be between 1 and 32")
    return value


def _read_list(path: Optional[str]) -> List[str]:
    if not path:
        return []
    try:
        with open(os.path.expanduser(path), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise IntakeError("The list file could not be read: {}\n  {}".format(path, exc))
    if not isinstance(data, list) or not all(isinstance(x, str) for x in data):
        raise IntakeError("The list file must be a JSON list of strings: {}".format(path))
    return data


def _label(item: Dict[str, Any]) -> str:
    return item.get("dst") or item.get("title") or item.get("src") or "?"


def _cmd_scan(args: argparse.Namespace, rep: Reporter) -> int:
    settings = make_settings(target=args.target, quality_tags=not args.no_quality_tags,
                             id_tag=args.id_tag, use_collections=not args.no_collections,
                             collection_min=args.collection_min, min_tier=args.min_quality,
                             workers=args.workers)
    inbox, library = check_folders(args.inbox, args.library)
    out_dir = os.path.abspath(os.path.expanduser(args.out)) if args.out else default_out_dir()
    if _inside(out_dir, inbox) or _inside(out_dir, library):
        raise IntakeError("The report folder must not be inside the downloads folder or the "
                          "library: {}".format(out_dir))
    ffprobe = None
    if not args.no_probe:
        ffprobe = probe_mod.find_ffprobe(args.ffprobe)
        if not ffprobe:
            raise IntakeError("ffprobe was not found{}. Install it (brew install ffmpeg) or scan "
                              "with --no-probe.".format(" at " + args.ffprobe if args.ffprobe
                                                        else ""), EXIT_FFPROBE)
    plan = scan_intake(inbox, library, settings, ffprobe, rep)
    rep.phase("report", "Writing the plan")
    path = write_plan(plan, out_dir)
    s = plan["summary"]
    rep.say("Plex Fixer intake: {} download(s) found in {}".format(s["downloads"], inbox))
    for title, items in (
            ("Ready to add", [i for i in plan["items"] if i["status"] == "auto"]),
            ("Needs your OK", [i for i in plan["items"] if i["status"] == "review" and i["can_move"]]),
            ("Not added", [i for i in plan["items"] if not i["can_move"]])):
        if items:
            rep.say("  {} ({}):".format(title, len(items)))
            for item in items:
                rep.say("    {}  <-  {}".format(_label(item), item.get("src")))
                if item["status"] != "auto":
                    rep.say("        " + item["reason"])
    rep.say("Plan saved: {}".format(path))
    if s["auto"]:
        rep.say('To add the ready ones: python3 -m plexfixer.intake apply "{}" --yes'.format(out_dir))
    rep.done(exit=EXIT_OK, report_dir=out_dir, plan=path, summary=s)
    return EXIT_OK


def _cmd_apply(args: argparse.Namespace, rep: Reporter) -> int:
    exclude, include = _read_list(args.exclude), _read_list(args.include)
    result = apply_intake(args.report, yes=args.yes, exclude=exclude, include=include, reporter=rep)
    code = EXIT_OK
    if result["interrupted"]:
        code = EXIT_INTERRUPTED
    elif result["stopped_early"]:
        code = EXIT_ERROR
    if result["preview"]:
        rep.say("Preview: {} movie(s) would be added (nothing was changed):".format(result["chosen"]))
        for p in result["preview_items"]:
            rep.say("    {}  ->  {}".format(p["src"], p["dst"]))
        if result["chosen"]:
            rep.say('To do it: python3 -m plexfixer.intake apply "{}" --yes'.format(
                result["report_dir"]))
        rep.done(exit=code, report_dir=result["report_dir"], result=None, run_dir=None,
                 journal=None, preview=True, preview_items=result["preview_items"])
        return code
    rep.say("Added {} movie(s) to your library.".format(len(result["added"])))
    for a in result["added"]:
        rep.say("    {}".format(a["dst"]))
    for s in result["skipped"]:
        rep.say("  Skipped {}: {}".format(s["src"], s["why"]))
    for f in result["failed"]:
        rep.say("  Not added {}: {}".format(f["src"], f["why"]))
    if result["added"]:
        rep.say('To put them back: python3 -m plexfixer.intake undo "{}" --yes'.format(
            result["run_dir"]))
    rep.done(exit=code, report_dir=result["report_dir"], result=result.get("result"),
             run_dir=result["run_dir"], journal=result["journal"], preview=False,
             summary={"added": len(result["added"]), "skipped": len(result["skipped"]),
                      "failed": len(result["failed"]), "interrupted": result["interrupted"]})
    return code


def _cmd_undo(args: argparse.Namespace, rep: Reporter) -> int:
    result = undo_intake(args.run, yes=args.yes, reporter=rep)
    if result["preview"]:
        rep.say("Preview: {} file(s) would go back to the downloads folder (nothing was changed)."
                .format(result["files"]))
        if result["steps"]:
            rep.say('To do it: python3 -m plexfixer.intake undo "{}" --yes'.format(result["run_dir"]))
    elif not result["steps"]:
        rep.say("Nothing to put back: this run was already undone.")
    else:
        rep.say("Put {} file(s) back into the downloads folder.".format(result["moved_back"]))
        for problem in result["problems"]:
            rep.say("  Not put back: " + problem)
    # Something that could not be put back is a failed undo: the app must not say "done".
    code = EXIT_ERROR if result["problems"] else EXIT_OK
    rep.done(exit=code, run_dir=result["run_dir"], journal=result["journal"],
             preview=result["preview"], preview_items=result["preview_items"] if result["preview"]
             else [], summary={"steps": result["steps"], "files": result["files"],
                               "moved_back": result["moved_back"],
                               "problems": len(result["problems"])})
    return code


def _safe_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(errors="backslashreplace")
            except (OSError, ValueError):
                pass


def _sigterm_like_ctrl_c() -> Callable[[], None]:
    """While --json-progress runs, SIGTERM (how the app stops a helper) does what Ctrl-C
    does: a scan or an undo stops (KeyboardInterrupt; undo can be run again), apply
    stops between two movies (_StopFlag). Returns a function that puts the old handler back."""
    if threading.current_thread() is not threading.main_thread() or \
            not hasattr(signal, "SIGTERM"):
        return lambda: None

    def handler(signum: int, frame: Any) -> None:  # noqa: ARG001
        _kill_running_probes()              # no ffprobe left running (scan only has any)
        current = signal.getsignal(signal.SIGINT)
        if callable(current):
            current(signal.SIGINT, frame)   # the stop flag, or KeyboardInterrupt
        else:
            raise KeyboardInterrupt
    try:
        old = signal.signal(signal.SIGTERM, handler)
    except (OSError, ValueError):
        return lambda: None

    def restore() -> None:
        try:
            signal.signal(signal.SIGTERM, old)
        except (OSError, ValueError, TypeError):
            pass
    return restore


def _kill_running_probes() -> None:
    """A stopped scan must not leave ffprobe runs behind (or wait for them to end):
    probe.stop_running_probes() kills the ones running and starts no new one."""
    killer = getattr(probe_mod, "stop_running_probes", None)
    if callable(killer):
        try:
            killer()
        except Exception:  # noqa: BLE001 - stopping must never fail
            pass


def main(argv: Optional[Sequence[str]] = None, out: Any = None, err: Any = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if out is None and err is None:
        _safe_streams()
    json_mode = "--json-progress" in argv
    command = argv[0] if argv and argv[0] in COMMANDS else "intake"
    rep = Reporter(json_mode, command, out=out, err=err)
    try:
        args = build_parser().parse_args(argv)
    except _UsageError as exc:
        rep.error(EXIT_USAGE, str(exc))
        return EXIT_USAGE
    except SystemExit as exc:          # --help
        return int(exc.code or 0) if isinstance(exc.code, int) else EXIT_USAGE
    if not args.command:
        rep.error(EXIT_USAGE, "Say what to do: scan, apply or undo (run with --help).")
        return EXIT_USAGE
    restore = _sigterm_like_ctrl_c() if json_mode else (lambda: None)
    try:
        if args.command == "scan":
            return _cmd_scan(args, rep)
        if args.command == "apply":
            return _cmd_apply(args, rep)
        return _cmd_undo(args, rep)
    except IntakeError as exc:
        rep.error(exc.exit_code, str(exc))
        return exc.exit_code
    except KeyboardInterrupt:
        _kill_running_probes()
        rep.error(EXIT_INTERRUPTED, "Stopped before it was finished." if json_mode
                  else "Stopped (Ctrl-C).")
        return EXIT_INTERRUPTED
    except Exception as exc:  # noqa: BLE001 - last resort: say what happened, plainly
        rep.error(EXIT_ERROR, "Something unexpected went wrong: {}".format(exc))
        if not rep.quiet:
            traceback.print_exc(file=rep._stream("err"))
        return EXIT_ERROR
    finally:
        restore()


if __name__ == "__main__":
    if sys.version_info < (3, 9):
        sys.stderr.write("Plex Fixer needs Python 3.9 or newer.\n")
        sys.exit(EXIT_USAGE)
    sys.exit(main())
