"""Walk a movie library (read-only) and group its files into MovieUnits.

``scan_library(fs, settings, progress=None) -> ScanResult``

The scanner looks at the library ONLY through ``fs.listdir()`` and
``fs.read_bytes()`` (the latter just for ``.nfo`` files, at most 2 MB each).
It never opens, changes or creates anything itself. The work happens in three
steps:

1. Read: list every folder into a small in-memory tree. Folders that match a
   skip rule (``settings.skip_dir_patterns``, plus Plex's own "Plex Versions"
   folders) are not looked into; only their total size and file count are
   measured. Top-level folders are read by a few threads at once
   (``min(settings.workers, 8)``), because listing a network share is slow;
   the results are merged in folder order, so the output is the same however
   many threads run.
2. Sort: decide which folders are movie folders and which file belongs to
   which movie. This step is pure and deterministic.
3. Read the one chosen ``.nfo`` of each movie (again a few at a time).

Rules (the spec's "scan.py" section, plus the choices it left open)
-------------------------------------------------------------------
- A movie folder is a folder that directly holds main videos (kind VIDEO from
  ``names.classify_file``; samples, extras and unfinished downloads do not
  count). Files in its subfolders belong to it: extras folders (Featurettes,
  Extras, Other, ...), sample folders, ``Subs/`` and any other subfolder that
  holds no movie of its own (Screenshots, Info, ...).
- A subfolder of a movie folder that holds a main video somewhere inside it
  (and is not a sample or extras folder) is a separate movie folder (real
  example: "The Good Dinosaur (2015) 1080p/The Great Debaters (2007) 720p/").
  Its ``container_relpath`` is the folder it sits in, and both movies get a
  note on their first video.
- Disc rips: a folder with a ``VIDEO_TS`` or ``BDMV`` subfolder, or with
  ``.iso`` / ``.vob`` files, is one unit with ``disc_structure=True``. Its
  videos are the ``.iso`` files (by name), then the other disc video files
  (largest first, so ``videos[0]`` is the best file to probe), then any other
  main videos in the folder.
- Several main videos in one folder: names that differ only by a part marker
  (cd1/cd2, part1/part2, pt1, disc1) are ONE unit with the videos in part
  order, unless at least two of them have their own ``.nfo`` named exactly
  like the video (then they are separate movies that happen to be numbered).
  Otherwise every video (or multi-part group) is its own unit and all units
  of that folder get ``shared_folder=True``.
- Sharing out files in a shared folder: a file belongs to the unit whose video
  name it starts with (case-insensitive, followed by a non-letter/digit or the
  end; the longest matching video name wins; on a tie the first unit by id).
  For a file in a subfolder, its own name is tried first, then the names of
  the folders above it. A file that matches no video goes to the unit whose
  title is closest (``names.title_similarity`` of the parsed titles; tie =
  first unit by id). It is put in that unit's ``other`` list with a note,
  except junk, system files and samples, which keep their own lists so they
  are still cleaned up, and the collection art ``movieset-poster`` /
  ``movieset-fanart``, which fits every movie of the folder and stays artwork.
- Loose videos directly in the library folder become units with
  ``folder_relpath=""``. They always have ``shared_folder=True`` (the library
  folder holds every other movie too). Root files that match no loose video
  go to ``loose_files``.
- Lists inside a unit: direct files go to the list for their kind. Files in
  subfolders keep their kind for subtitles, extras, samples, junk and system
  files; images, ``.nfo`` and other files in subfolders go to ``other`` (they
  move along with their subfolder and are never renamed as the movie's own
  artwork or nfo), and their ``art_type`` is left empty.
- ``nfo``: the ``.nfo`` in the movie folder whose name equals a video name
  (or the multi-part name without the part marker); otherwise, when the
  folder is not shared, its only ``.nfo`` or ``movie.nfo``. Two copies with
  the same video name (``X.mkv`` and ``X.mp4``) both get the parsed nfo (a
  copy each); the ``.nfo`` file itself is listed in the first unit only. An
  nfo that cannot be read becomes ``NfoInfo(error=...)``; this is not added
  to ``errors`` (a saved listing has no nfo contents at all).
- Unfinished downloads (``.part`` and the other partial extensions) always go
  to ``partial_downloads``, never into a unit. A folder holding only those is
  not a movie folder.
- ``empty_dirs`` lists each folder that holds no files at all, counting
  everything below it; only the topmost folder of such a tree is listed
  ("Android" rather than all eleven empty folders below it). Folders with a
  skipped or unreadable part are not empty.
- Files that belong to no unit (in the library folder, in collection folders,
  in folders with only samples) go to ``loose_files``. Folders that cannot be
  read go to ``errors`` and the scan carries on.
- Unit id = relpath of ``videos[0]``. Units are sorted by id, every list by
  relpath (videos keep their part / disc order). ``probe`` stays None.
"""
from __future__ import annotations

import concurrent.futures
import dataclasses
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from . import names
from .fsview import Entry, join_rel
from .models import (
    SET_ART_TYPES,
    VIDEO_EXTS,
    FileEntry,
    Kind,
    MovieUnit,
    NfoInfo,
    ScanResult,
    Settings,
    SkippedDir,
)
from .nfo import parse_nfo

__all__ = ["scan_library", "skip_reason", "NFO_MAX_BYTES"]

NFO_MAX_BYTES = 2_000_000       # never read more than this from an .nfo file
MAX_DEPTH = 64                  # folders nested deeper than this are not read
READ_WORKERS_MAX = 8            # threads that list top-level folders at once
_WAIT_STEP_S = 0.5              # wait in small steps so Ctrl-C works everywhere

DISC_DIR_NAMES = {"video_ts", "bdmv"}
DISC_SIDE_DIR_NAMES = {"audio_ts", "certificate"}
DISC_FILE_EXTS = {".iso", ".vob"}

_PLEX_VERSIONS_RE = re.compile(r"(?i)^plex versions$")
_DOWNLOAD_DIR_RE = re.compile(
    r"(?i)^(pending|incomplete|downloading|in.?progress)( files| downloads)?$")
_PART_TOKEN_RE = re.compile(r"(?<![a-z0-9])(?:cd|disc|disk|part|pt|" + names._DVD_PART
                            + r")[\s._-]*(\d{1,2})(?![0-9])", re.IGNORECASE)

ProgressFn = Optional[Callable[[str], None]]


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _say(progress: ProgressFn, message: str) -> None:
    """Send one plain-English progress line, if anyone is listening."""
    if progress is not None:
        progress(message)


def _fold(text: str) -> str:
    """Case- and Unicode-insensitive form of a name, for comparing names."""
    return unicodedata.normalize("NFC", text or "").casefold()


def _ext(name: str) -> str:
    """Lower-case extension with the dot ("" when there is none)."""
    dot = name.rfind(".")
    return name[dot:].lower() if dot > 0 else ""


def _stem(name: str) -> str:
    """File name without a known (video/subtitle/image/nfo) extension."""
    return names.split_known_ext(name)[0]


def _why(exc: BaseException) -> str:
    """Short plain-English reason for a read failure."""
    if isinstance(exc, FileNotFoundError):
        return "it was not found"
    if isinstance(exc, PermissionError):
        return "permission denied"
    if isinstance(exc, NotADirectoryError):
        return "it is not a folder"
    if isinstance(exc, OSError) and exc.strerror:
        return str(exc.strerror)
    return type(exc).__name__


def _add_note(entry: FileEntry, text: str) -> None:
    """Append a note to a file entry, keeping any note it already has."""
    entry.note = text if not entry.note else f"{entry.note} {text}"


def _by_relpath(item) -> str:
    return item.relpath


# ---------------------------------------------------------------------------
# Skip rules
# ---------------------------------------------------------------------------

def skip_reason(name: str, settings: Settings) -> str:
    """Plain-English reason for skipping a folder that matched a skip rule."""
    low = _fold(name)
    if low == ".deletedbytmm":
        return "tinyMediaManager trash"
    if low == _fold(settings.holding_dirname):
        return "Plex Fixer holding folder"
    if _DOWNLOAD_DIR_RE.match(name):
        return "download folder"
    if _PLEX_VERSIONS_RE.match(name):
        return "Plex optimized versions (managed by Plex)"
    if name.startswith("."):
        return "hidden folder"
    if low in ("#recycle", "$recycle.bin"):
        return "recycle bin"
    if low == "@eadir":
        return "Synology thumbnail folder"
    if low in ("system volume information", "lost+found"):
        return "system folder"
    return "skipped by a skip rule"


class _SkipRules:
    """The compiled skip rules: settings.skip_dir_patterns plus Plex Versions."""

    def __init__(self, settings: Settings, errors: List[str]):
        self.settings = settings
        self.patterns = []
        for pattern in settings.skip_dir_patterns or []:
            try:
                self.patterns.append(re.compile(pattern))
            except re.error as exc:
                errors.append(f"The skip rule {pattern!r} is not a valid pattern ({exc}); "
                              "it was ignored.")

    def reason(self, name: str) -> Optional[str]:
        """Why a folder with this name is skipped, or None to look inside it."""
        if _PLEX_VERSIONS_RE.match(name) or any(p.search(name) for p in self.patterns):
            return skip_reason(name, self.settings)
        return None


# ---------------------------------------------------------------------------
# Step 1: read the folder tree
# ---------------------------------------------------------------------------

@dataclass
class _Dir:
    """One folder as listed: its files and its (not skipped) subfolders."""

    rel: str
    name: str
    files: List[Entry] = field(default_factory=list)
    dirs: List["_Dir"] = field(default_factory=list)
    has_skipped: bool = False     # a subfolder was skipped (so this folder is not empty)
    unreadable: bool = False      # listing failed or it was too deep to read


@dataclass
class _ReadLog:
    """What one reading job found besides the tree: errors, skipped dirs, totals."""

    errors: List[str] = field(default_factory=list)
    skipped: List[SkippedDir] = field(default_factory=list)
    total_files: int = 0
    total_bytes: int = 0

    def count(self, entry: Entry) -> None:
        self.total_files += 1
        self.total_bytes += max(int(entry.size), 0)

    def merge(self, other: "_ReadLog") -> None:
        self.errors.extend(other.errors)
        self.skipped.extend(other.skipped)
        self.total_files += other.total_files
        self.total_bytes += other.total_bytes


UNREADABLE_REASON = "could not be read"
TOO_DEEP_REASON = "nested too deeply to read"


def _folder_label(rel: str) -> str:
    return f"the folder '{rel}'" if rel else "the library folder"


def _list(fs, rel: str, log: _ReadLog) -> Optional[List[Entry]]:
    """fs.listdir(rel), or None (with an error logged) when it cannot be read."""
    try:
        return list(fs.listdir(rel))
    except Exception as exc:  # any failure: report it and keep scanning
        log.errors.append(f"Could not read {_folder_label(rel)}: {_why(exc)}.")
        return None


def _measure_skipped(fs, rel: str, reason: str, log: _ReadLog) -> SkippedDir:
    """Total size and file count of a skipped folder (listing only)."""
    skipped = SkippedDir(relpath=rel, reason=reason)
    stack = [(rel, 0)]
    while stack:
        current, depth = stack.pop()
        entries = _list(fs, current, log)
        for entry in entries or []:
            child = join_rel(current, entry.name)
            if not entry.is_dir:
                skipped.file_count += 1
                skipped.size_bytes += max(int(entry.size), 0)
                log.count(entry)
            elif depth < MAX_DEPTH:
                stack.append((child, depth + 1))
            else:
                log.errors.append(f"{_folder_label(child)} is nested too deeply; "
                                  "it was not measured.")
    return skipped


def _read_dir(fs, rel: str, name: str, rules: _SkipRules, log: _ReadLog, depth: int) -> _Dir:
    """List one folder and everything below it (skipped folders are only measured)."""
    node = _Dir(rel=rel, name=name)
    entries = _list(fs, rel, log)
    if entries is None:
        node.unreadable = True
        if rel:
            # Recorded like a skipped folder, so nothing that holds it is ever moved as a whole.
            log.skipped.append(SkippedDir(relpath=rel, reason=UNREADABLE_REASON))
        return node
    for entry in entries:
        child_rel = join_rel(rel, entry.name)
        if not entry.is_dir:
            node.files.append(entry)
            log.count(entry)
            continue
        reason = rules.reason(entry.name)
        if reason:
            node.has_skipped = True
            log.skipped.append(_measure_skipped(fs, child_rel, reason, log))
        elif depth >= MAX_DEPTH:
            node.unreadable = True
            node.has_skipped = True
            log.skipped.append(SkippedDir(relpath=child_rel, reason=TOO_DEEP_REASON))
            log.errors.append(f"{_folder_label(child_rel)} is nested too deeply; "
                              "it was not read.")
        else:
            node.dirs.append(_read_dir(fs, child_rel, entry.name, rules, log, depth + 1))
    return node


def _read_job(fs, name: str, rules: _SkipRules) -> Tuple[Optional[_Dir], _ReadLog]:
    """Thread job: read one top-level folder."""
    log = _ReadLog()
    return _read_dir(fs, name, name, rules, log, 1), log


def _measure_job(fs, name: str, reason: str) -> Tuple[Optional[_Dir], _ReadLog]:
    """Thread job: measure one skipped top-level folder."""
    log = _ReadLog()
    log.skipped.append(_measure_skipped(fs, name, reason, log))
    return None, log


def _read_workers(settings: Settings) -> int:
    try:
        wanted = int(settings.workers)
    except (TypeError, ValueError):
        wanted = 1
    return max(1, min(READ_WORKERS_MAX, wanted))


def _run_jobs(jobs: Sequence[Tuple[str, Callable]], workers: int, progress: ProgressFn,
              label: str = "Reading folder") -> list:
    """Run (name, job) pairs, in threads when workers > 1; results come back in job order.

    Progress lines look like "Reading folder 12 of 1,968: <name>". Waiting
    happens in short steps so Ctrl-C is noticed; on any error the jobs that
    have not started are cancelled and the error is raised again.
    """
    total = len(jobs)
    if workers <= 1 or total <= 1:
        results = []
        for done, (name, job) in enumerate(jobs, 1):
            results.append(job())
            _say(progress, f"{label} {done:,} of {total:,}: {name}")
        return results
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers,
                                                 thread_name_prefix="plexfixer-scan")
    try:
        futures = [pool.submit(job) for _name, job in jobs]
        order = {fut: index for index, fut in enumerate(futures)}
        pending = set(futures)
        done_count = 0
        while pending:
            done, pending = concurrent.futures.wait(
                pending, timeout=_WAIT_STEP_S, return_when=concurrent.futures.FIRST_COMPLETED)
            for fut in sorted(done, key=order.__getitem__):
                done_count += 1
                _say(progress, f"{label} {done_count:,} of {total:,}: {jobs[order[fut]][0]}")
        results = [fut.result() for fut in futures]
    except BaseException:
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    pool.shutdown(wait=True)
    return results


def _read_tree(fs, settings: Settings, progress: ProgressFn) -> Tuple[Optional[_Dir], _ReadLog]:
    """Read the whole library into a _Dir tree (None when the root cannot be read)."""
    log = _ReadLog()
    rules = _SkipRules(settings, log.errors)
    _say(progress, "Reading the library folder")
    entries = _list(fs, "", log)
    if entries is None:
        return None, log
    root = _Dir(rel="", name="")
    jobs: List[Tuple[str, Callable]] = []
    for entry in entries:
        if not entry.is_dir:
            root.files.append(entry)
            log.count(entry)
            continue
        reason = rules.reason(entry.name)
        if reason:
            root.has_skipped = True
            jobs.append((entry.name, lambda n=entry.name, r=reason: _measure_job(fs, n, r)))
        else:
            jobs.append((entry.name, lambda n=entry.name: _read_job(fs, n, rules)))
    for node, job_log in _run_jobs(jobs, _read_workers(settings), progress):
        log.merge(job_log)
        if node is not None:
            root.dirs.append(node)
    return root, log


# ---------------------------------------------------------------------------
# Step 2 helpers: empty folders, file entries, multi-part names
# ---------------------------------------------------------------------------

def _has_content(node: _Dir) -> bool:
    """True when the folder or anything below it holds a file (or is unknown)."""
    if node.files or node.has_skipped or node.unreadable:
        return True
    return any(_has_content(child) for child in node.dirs)


def _empty_dirs(root: _Dir) -> List[str]:
    """Topmost folders whose whole tree holds no files."""
    out: List[str] = []
    stack = [root]
    while stack:
        node = stack.pop()
        for child in node.dirs:
            if _has_content(child):
                stack.append(child)
            else:
                out.append(child.rel)
    return sorted(out)


def _file_entry(relpath: str, entry: Entry, kind: str, extra_type: Optional[str],
                in_subfolder: bool) -> FileEntry:
    """Build a FileEntry, filling art type and subtitle language where they apply."""
    fe = FileEntry(relpath=relpath, name=entry.name, size=int(entry.size),
                   mtime=float(entry.mtime), kind=kind, extra_type=extra_type)
    if kind == Kind.ARTWORK and not in_subfolder:
        fe.art_type = names.art_type(entry.name)
    if kind == Kind.SUBTITLE:
        lang, flags = names.subtitle_info(entry.name)
        fe.sub_lang, fe.sub_flags = lang, list(flags)
    if entry.is_symlink:
        _add_note(fe, "This is a shortcut (symbolic link); Plex Fixer did not follow it.")
    return fe


def _part_key(name: str) -> Tuple[str, Optional[int]]:
    """(name without its part marker, part number) for grouping cd1/cd2 files."""
    stem = _stem(name)
    base, part = names.strip_part_marker(stem)
    if part is None:
        part = names.parse_name(name, is_file=True).part
        hits = [m for m in _PART_TOKEN_RE.finditer(stem) if part is not None
                and int(m.group(1)) == part]
        if hits:
            base = stem[: hits[-1].start()] + stem[hits[-1].end():]
        else:
            base, part = stem, None
    return _fold(base).strip(" .-_"), part


def _match_stem(parts: Sequence[str], stems: Sequence[Set[str]]) -> Optional[int]:
    """Index of the unit whose video name a file (or one of its folders) starts with."""
    for component in reversed(parts):
        key = _fold(component)
        best, best_len = None, -1
        for index, unit_stems in enumerate(stems):
            for stem in unit_stems:
                if (stem and len(stem) > best_len and key.startswith(stem)
                        and (len(key) == len(stem) or not key[len(stem)].isalnum())):
                    best, best_len = index, len(stem)
        if best is not None:
            return best
    return None


def _never_movie(node: _Dir, inside_movie: bool) -> bool:
    """Sample folders never hold a movie; extras folders don't inside a movie folder."""
    if names.is_sample_dir(node.name):
        return True
    return inside_movie and names.extras_dir_type(node.name) is not None


def _place(unit: MovieUnit, fe: FileEntry, matched: bool, in_subfolder: bool) -> None:
    """Put a file into the right list of a unit (see the module docstring)."""
    kind = fe.kind
    if kind == Kind.JUNK:
        unit.junk.append(fe)
    elif kind == Kind.SYSTEM:
        unit.system.append(fe)
    elif kind == Kind.SAMPLE:
        unit.samples.append(fe)
    elif not matched:
        unit.other.append(fe)
    elif kind == Kind.EXTRA:
        unit.extras.append(fe)
    elif kind == Kind.SUBTITLE:
        unit.subtitles.append(fe)
    elif in_subfolder:
        if kind in (Kind.ARTWORK, Kind.NFO):
            _add_note(fe, "Kept with its subfolder (not used as this movie's own "
                          + ("artwork)." if kind == Kind.ARTWORK else "nfo)."))
        unit.other.append(fe)
    elif kind == Kind.ARTWORK:
        unit.artwork.append(fe)
    elif kind == Kind.NFO:
        unit.nfos.append(fe)
    else:
        unit.other.append(fe)


def _unit_stems(unit: MovieUnit) -> Set[str]:
    """Names (folded) a companion file of this unit may start with."""
    stems = {_fold(_stem(v.name)) for v in unit.videos}
    if len(unit.videos) > 1:
        stems.add(_part_key(unit.videos[0].name)[0])
    return {s for s in stems if s}


def _choose_nfo(nfos: Sequence[FileEntry], stems: Set[str],
                allow_fallback: bool) -> Optional[FileEntry]:
    """The folder's .nfo for a unit: same name as a video, else the only / movie.nfo."""
    for fe in nfos:
        stem = _fold(_stem(fe.name))
        if stem in stems or stem.strip(" .-_") in stems:
            return fe
    if not allow_fallback:
        return None
    if len(nfos) == 1:
        return nfos[0]
    for fe in nfos:
        if _fold(fe.name) == "movie.nfo":
            return fe
    return None


def _sort_unit(unit: MovieUnit) -> None:
    for files in (unit.samples, unit.extras, unit.subtitles, unit.artwork, unit.nfos,
                  unit.junk, unit.system, unit.other):
        files.sort(key=_by_relpath)


@dataclass
class _DiscParts:
    """The files that make up a disc rip."""

    files: List[Tuple[str, Entry]]   # (folder relpath, entry) of every disc-structure file
    folders: Set[str]                # relpaths of the subfolders that belong to the disc


# ---------------------------------------------------------------------------
# Step 2: sort folders and files into units
# ---------------------------------------------------------------------------

class _Builder:
    """Turns the folder tree into MovieUnits and the other ScanResult lists."""

    def __init__(self, fs, settings: Settings, result: ScanResult):
        self.fs = fs
        self.settings = settings
        self.result = result
        self._nfo_wanted: List[Tuple[MovieUnit, str]] = []
        self._title_cache: Dict[str, str] = {}

    # -- classification ---------------------------------------------------

    def classify(self, name: str, size: int, context: Optional[str]) -> Tuple[str, Optional[str]]:
        return names.classify_file(name, size, context,
                                   sample_max_bytes=self.settings.sample_max_bytes)

    def entry(self, folder_rel: str, entry: Entry, context: Optional[str],
              in_subfolder: bool) -> FileEntry:
        kind, extra = self.classify(entry.name, entry.size, context)
        return _file_entry(join_rel(folder_rel, entry.name), entry, kind, extra, in_subfolder)

    def main_videos(self, node: _Dir) -> List[Entry]:
        """The folder's own main videos (not samples, extras, partials or junk)."""
        return [e for e in node.files
                if self.classify(e.name, e.size, None)[0] == Kind.VIDEO]

    def disc_parts(self, node: _Dir) -> Optional[_DiscParts]:
        """The disc-rip files of a folder, or None when it is not a disc rip.

        A folder named VIDEO_TS / BDMV is a disc rip as a whole. Otherwise its
        VIDEO_TS / BDMV (and AUDIO_TS / CERTIFICATE) subfolders and its own
        .iso / .vob files are the disc. No video file at all -> not a disc rip.
        """
        if _fold(node.name) in DISC_DIR_NAMES:
            trees, loose = [node], []
        else:
            if not any(_fold(c.name) in DISC_DIR_NAMES for c in node.dirs):
                trees = []
            else:
                trees = [c for c in node.dirs
                         if _fold(c.name) in DISC_DIR_NAMES | DISC_SIDE_DIR_NAMES]
            loose = [e for e in node.files if _ext(e.name) in DISC_FILE_EXTS]
        parts = _DiscParts(files=[(node.rel, e) for e in loose], folders=set())
        for tree in trees:
            for folder in _walk(tree):
                parts.folders.add(folder.rel)
                parts.files.extend((folder.rel, e) for e in folder.files)
        if not any(_ext(e.name) in VIDEO_EXTS for _rel, e in parts.files):
            return None
        return parts

    def subtree_has_movie(self, node: _Dir) -> bool:
        """True when this subfolder of a movie folder holds a movie of its own."""
        if _never_movie(node, True):
            return False
        if self.disc_parts(node) is not None or self.main_videos(node):
            return True
        return any(self.subtree_has_movie(child) for child in node.dirs)

    # -- loose files ------------------------------------------------------

    def loose(self, fe: FileEntry) -> None:
        if fe.kind == Kind.PARTIAL:
            self.result.partial_downloads.append(fe)
        else:
            self.result.loose_files.append(fe)

    def loose_tree(self, node: _Dir) -> None:
        """Every file below a folder that cannot hold a movie is a loose file."""
        base = node.rel.rpartition("/")[0]
        for folder in _walk(node):
            context = folder.rel[len(base) + 1:] if base else folder.rel
            for e in folder.files:
                self.loose(self.entry(folder.rel, e, context, False))

    def attach_tree(self, node: _Dir, movie_rel: str) -> List[Tuple[FileEntry, List[str]]]:
        """Files of a movie folder's subfolder, with their path parts below the movie folder."""
        out = []
        for folder in _walk(node):
            context = folder.rel[len(movie_rel) + 1:] if movie_rel else folder.rel
            for e in folder.files:
                out.append((self.entry(folder.rel, e, context, True),
                            context.split("/") + [e.name]))
        return out

    # -- folders ----------------------------------------------------------

    def scan_root(self, root: _Dir) -> None:
        """The library folder itself: loose videos, loose files, then every subfolder."""
        main = self.main_videos(root)
        if main:
            owned = [(self.entry("", e, None, False), [e.name])
                     for e in root.files if e not in main]
            self.make_units(root, main, None, owned, shared_root=True)
        else:
            for e in root.files:
                self.loose(self.entry("", e, None, False))
        for child in root.dirs:
            if _never_movie(child, False):
                self.loose_tree(child)
            else:
                self.visit(child, None, False, None)

    def visit(self, node: _Dir, container: Optional[str], inside_movie: bool,
              host: Optional[str]) -> None:
        """Decide what one folder is (disc rip, movie folder, or a plain folder)."""
        disc = self.disc_parts(node)
        if disc is not None:
            self.disc_unit(node, disc, container, host)
            return
        main = self.main_videos(node)
        if main:
            self.movie_folder(node, main, container, host)
            return
        for e in node.files:
            self.loose(self.entry(node.rel, e, node.name, False))
        for child in node.dirs:
            if _never_movie(child, inside_movie):
                self.loose_tree(child)
            else:
                self.visit(child, node.rel, inside_movie, host)

    def movie_folder(self, node: _Dir, main: List[Entry], container: Optional[str],
                     host: Optional[str]) -> None:
        """A folder with main videos: build its unit(s), then visit nested movie folders."""
        owned = [(self.entry(node.rel, e, None, False), [e.name])
                 for e in node.files if e not in main]
        nested = []
        for child in node.dirs:
            if not _never_movie(child, True) and self.subtree_has_movie(child):
                nested.append(child)
            else:
                owned.extend(self.attach_tree(child, node.rel))
        units = self.make_units(node, main, container, owned, host=host)
        for child in nested:
            _add_note(units[0].videos[0],
                      f"This folder also holds another movie folder: '{child.name}'.")
            self.visit(child, node.rel, True, node.rel)

    def disc_unit(self, node: _Dir, disc: _DiscParts, container: Optional[str],
                  host: Optional[str]) -> None:
        """A disc rip (VIDEO_TS / BDMV / .iso / .vob): one unit, reported and left alone."""
        videos = self.disc_videos(node, disc)
        taken = {v.relpath for v in videos}
        owned = []
        for rel, e in disc.files:
            relpath = join_rel(rel, e.name)
            if relpath not in taken:
                context = rel[len(node.rel) + 1:] if rel != node.rel else None
                owned.append((self.entry(rel, e, context, True),
                              (context.split("/") if context else []) + [e.name]))
                taken.add(relpath)
        owned.extend((self.entry(node.rel, e, None, False), [e.name])
                     for e in node.files if join_rel(node.rel, e.name) not in taken)
        for child in node.dirs:
            if child.rel not in disc.folders:
                owned.extend(self.attach_tree(child, node.rel))
        unit = MovieUnit(id=videos[0].relpath, folder_relpath=node.rel,
                         container_relpath=container, videos=videos, disc_structure=True)
        unit.parsed_file = names.parse_name(videos[0].name, is_file=True)
        for fe, parts in owned:
            if fe.kind == Kind.PARTIAL:
                self.result.partial_downloads.append(fe)
            else:
                _place(unit, fe, True, len(parts) > 1)
        named_like_disc = _fold(node.name) in DISC_DIR_NAMES
        self.finish_unit(unit, node, unit.nfos, shared=False, host=host,
                         parse_folder=not named_like_disc)
        self.result.units.append(unit)

    def disc_videos(self, node: _Dir, disc: _DiscParts) -> List[FileEntry]:
        """Videos of a disc rip: .iso by name, other disc files largest first, then the rest."""
        disc_video = [(rel, e) for rel, e in disc.files if _ext(e.name) in VIDEO_EXTS]
        isos = sorted((item for item in disc_video if _ext(item[1].name) == ".iso"),
                      key=lambda item: join_rel(item[0], item[1].name))
        others = sorted((item for item in disc_video if _ext(item[1].name) != ".iso"),
                        key=lambda item: (-max(int(item[1].size), 0),
                                          join_rel(item[0], item[1].name)))
        videos = [_file_entry(join_rel(rel, e.name), e, Kind.VIDEO, None, False)
                  for rel, e in isos + others]
        in_disc = {v.relpath for v in videos}
        for e in sorted(self.main_videos(node), key=lambda e: e.name):
            if join_rel(node.rel, e.name) not in in_disc:
                videos.append(_file_entry(join_rel(node.rel, e.name), e, Kind.VIDEO, None, False))
        return videos

    # -- units --------------------------------------------------------------

    def group_videos(self, node: _Dir, main: List[Entry]) -> List[List[Entry]]:
        """Group a folder's main videos: multi-part sets become one group."""
        buckets: Dict[str, List[Tuple[Entry, Optional[int]]]] = {}
        for e in sorted(main, key=lambda e: e.name):
            key, part = _part_key(e.name)
            buckets.setdefault(key, []).append((e, part))
        nfo_stems = {_fold(_stem(e.name)) for e in node.files if _ext(e.name) == ".nfo"}
        groups: List[List[Entry]] = []
        for members in buckets.values():
            parts = [part for _e, part in members]
            own_nfos = sum(1 for e, _p in members if _fold(_stem(e.name)) in nfo_stems)
            if (len(members) > 1 and None not in parts and len(set(parts)) == len(parts)
                    and own_nfos < 2):
                groups.append([e for e, _p in sorted(members, key=lambda m: m[1])])
            else:
                groups.extend([e] for e, _p in members)
        groups.sort(key=lambda g: g[0].name)
        return groups

    def new_unit(self, node: _Dir, group: List[Entry], container: Optional[str]) -> MovieUnit:
        videos = [_file_entry(join_rel(node.rel, e.name), e, Kind.VIDEO, None, False)
                  for e in group]
        unit = MovieUnit(id=videos[0].relpath, folder_relpath=node.rel,
                         container_relpath=container, videos=videos)
        unit.disc_structure = all(_ext(v.name) in DISC_FILE_EXTS for v in videos)
        unit.parsed_file = names.parse_name(videos[0].name, is_file=True)
        return unit

    def make_units(self, node: _Dir, main: List[Entry], container: Optional[str],
                   owned: List[Tuple[FileEntry, List[str]]], shared_root: bool = False,
                   host: Optional[str] = None) -> List[MovieUnit]:
        """Build the units of one folder and share out its other files."""
        units = [self.new_unit(node, group, container) for group in self.group_videos(node, main)]
        shared = shared_root or len(units) > 1
        stems = [_unit_stems(u) for u in units]
        for fe, parts in owned:
            self.assign(fe, parts, units, stems, shared, shared_root)
        folder_nfos = sorted((fe for fe, parts in owned
                              if fe.kind == Kind.NFO and len(parts) == 1), key=_by_relpath)
        for unit in units:
            self.finish_unit(unit, node, folder_nfos, shared=shared, host=host,
                             parse_folder=not shared)
        self.result.units.extend(units)
        return units

    def assign(self, fe: FileEntry, parts: List[str], units: List[MovieUnit],
               stems: List[Set[str]], shared: bool, at_root: bool) -> None:
        """Give one file to a unit (or to the loose / partial lists)."""
        in_subfolder = len(parts) > 1
        if fe.kind == Kind.PARTIAL:
            self.result.partial_downloads.append(fe)
            return
        if not shared:
            _place(units[0], fe, True, in_subfolder)
            return
        index = _match_stem(parts, stems)
        if index is not None:
            _place(units[index], fe, True, in_subfolder)
            return
        if at_root:
            self.result.loose_files.append(fe)
            return
        index = self.closest_unit(parts, units)
        if fe.art_type in SET_ART_TYPES:
            _place(units[index], fe, True, in_subfolder)  # collection art fits every movie
            return
        if fe.kind not in (Kind.JUNK, Kind.SYSTEM, Kind.SAMPLE):
            _add_note(fe, "Could not tell which movie in this folder this file belongs to; "
                          "kept with the movie whose name is closest.")
        _place(units[index], fe, False, in_subfolder)

    def title_key(self, name: str) -> str:
        """norm_title of a parsed file or folder name (cached)."""
        if name not in self._title_cache:
            self._title_cache[name] = names.parse_name(name, is_file=True).norm_title
        return self._title_cache[name]

    def closest_unit(self, parts: List[str], units: List[MovieUnit]) -> int:
        """Index of the unit whose title is most like the file's name or folders."""
        keys = [self.title_key(p) for p in parts]
        best, best_score = 0, -1.0
        for index, unit in enumerate(units):
            title = unit.parsed_file.norm_title if unit.parsed_file else ""
            score = max(names.title_similarity(k, title) for k in keys)
            if score > best_score:
                best, best_score = index, score
        return best

    def finish_unit(self, unit: MovieUnit, node: _Dir, folder_nfos: Sequence[FileEntry],
                    shared: bool, host: Optional[str], parse_folder: bool) -> None:
        """Fill shared_folder, parsed_folder and nfo; sort the unit's lists."""
        unit.shared_folder = shared
        if parse_folder and not shared and node.rel:
            unit.parsed_folder = names.parse_name(node.name)
        if host is not None:
            _add_note(unit.videos[0],
                      f"This movie folder is inside the folder of another movie ('{host}').")
        chosen = _choose_nfo(folder_nfos, _unit_stems(unit),
                             allow_fallback=not shared and bool(node.rel))
        if chosen is not None:
            self._nfo_wanted.append((unit, chosen.relpath))
        _sort_unit(unit)

    def read_nfos(self, workers: int, progress: ProgressFn) -> None:
        """Read every chosen .nfo once (several at a time) and give each unit its own copy."""
        paths = sorted({relpath for _unit, relpath in self._nfo_wanted})
        jobs = [(relpath.rpartition("/")[2], lambda p=relpath: self.load_nfo(p))
                for relpath in paths]
        infos = dict(zip(paths, _run_jobs(jobs, workers, progress, "Reading movie info file")))
        for unit, relpath in self._nfo_wanted:
            unit.nfo = dataclasses.replace(infos[relpath])

    def load_nfo(self, relpath: str) -> NfoInfo:
        """Read (at most NFO_MAX_BYTES) and parse one .nfo; never raises for a bad file."""
        try:
            data = self.fs.read_bytes(relpath, NFO_MAX_BYTES)
        except Exception as exc:  # unreadable nfo: note it, keep scanning
            return NfoInfo(relpath=relpath, error=f"could not read the .nfo file ({_why(exc)})")
        return parse_nfo(data, relpath)


def _walk(node: _Dir):
    """Yield a folder and every folder below it, in sorted (depth-first) order."""
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.dirs))


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def _root_label(fs) -> str:
    """Absolute path of the scanned folder, for display."""
    try:
        return str(fs.abspath(""))
    except Exception:  # an FSView without abspath()
        return str(getattr(fs, "root", ""))


def _sort_result(result: ScanResult) -> None:
    """Make every list in the result come out in a fixed order."""
    result.units.sort(key=lambda u: u.id)
    result.partial_downloads.sort(key=_by_relpath)
    result.loose_files.sort(key=_by_relpath)
    result.skipped_dirs.sort(key=_by_relpath)
    result.empty_dirs.sort()


def scan_library(fs, settings: Optional[Settings] = None,
                 progress: ProgressFn = None) -> ScanResult:
    """Scan a library through a read-only FSView and return what is there.

    `fs` needs listdir(relpath) and read_bytes(relpath, max_bytes) (see
    fsview.RealFS / ListingFS). `progress`, if given, receives short
    plain-English status lines. Nothing in the library is changed.
    """
    settings = settings if settings is not None else Settings()
    result = ScanResult(root=_root_label(fs))
    tree, log = _read_tree(fs, settings, progress)
    if tree is not None:
        _say(progress, "Sorting the files into movies")
        builder = _Builder(fs, settings, result)
        builder.scan_root(tree)
        builder.read_nfos(_read_workers(settings), progress)
        result.empty_dirs = _empty_dirs(tree)
    result.errors = list(log.errors)
    result.skipped_dirs = list(log.skipped)
    result.total_files = log.total_files
    result.total_bytes = log.total_bytes
    _sort_result(result)
    _say(progress, f"Scan finished: {len(result.units):,} movie copies found")
    return result
