"""Write .nfo info files for Kodi, Jellyfin and Emby (and take them back out).

    python3 -B -m plexfixer.nfo_write fetch <report dir> [--yes] [--json-progress]
            [--target kodi|jellyfin|emby]
    python3 -B -m plexfixer.nfo_write undo <run dir> [--yes] [--json-progress]

An .nfo next to a movie tells Kodi, Jellyfin and Emby exactly which movie it is
(IMDb / TMDB id), which settles remakes and foreign titles. Plex ignores .nfo
files, so a Plex library is never touched: the command refuses to run when the
target (from --target, or the one the report was scanned for) is Plex or
anything else that is not Kodi, Jellyfin or Emby.

It works only from what the report already knows (plan.json for movies,
tv-plan.json for TV shows). It makes no web requests at all. Same promises as
plexfixer.artwork:

- It only ADDS files: "<movie file name>.nfo" next to the movie, or
  "tvshow.nfo" in a show folder. A folder that already has any .nfo file
  (movies) or a tvshow.nfo (TV) is left alone, so nothing is ever replaced.
- Only movies that are where the plan wants them (the tidy-up is done), in a
  folder of their own with one video file of the planned size, with an IMDb
  or TMDB id and an identity Plex Fixer is sure about. Loose movies, disc rips,
  shared folders and copies the plan removes are left alone.
- Each file is checked before it is written: it must read back (plexfixer.nfo)
  with the same ids, title, year, collection and edition, so the next scan
  plans exactly the same names (no churn).
- It never overwrites: the file is made under a hidden temp name with O_EXCL
  and renamed in a way that refuses to replace anything.
- The run folder ("<holding>/<stamp> nfo/", claimed with os.mkdir at the first
  file) holds the undo list plex-fixer-nfo-undo.jsonl: a header, then an
  "intent" line before each file and a "created" line after it, with its path,
  size and SHA-256. Undo moves only files that are still unchanged into the run
  folder (nothing is deleted); a file edited since is left where it is.
- Without --yes it only shows what it would do.

Python 3.9+, standard library only, one thread.
"""
from __future__ import annotations

import argparse
import datetime
import errno
import hashlib
import json
import os
import re
import stat
import sys
import unicodedata
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from xml.sax.saxutils import escape, quoteattr

from plexfixer import nfo as nfo_mod
from plexfixer.artwork import _StopFlag, publish_no_clobber
from plexfixer.cli import JsonEvents, NullEvents

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

JOURNAL_NAME = "plex-fixer-nfo-undo.jsonl"
RESULT_NAME = "nfo-result.json"
UNDO_RESULT_NAME = "nfo-undo-result.json"
RUN_SUFFIX = " nfo"
JOURNAL_VERSION = 1
KIND = "nfo"
TEMP_PREFIX = ".plexfixer-nfo-"
TEMP_SUFFIX = ".partial"
TAKEN_OUT_DIR = "_info files taken back out"       # inside a run folder (undo)
UNFINISHED_DIR = "_unfinished files"               # inside a run folder (failed temp files)
NFO_TARGETS = ("kodi", "jellyfin", "emby")
TV_NFO_NAME = "tvshow.nfo"
MOVIE_NFO_NAME = "movie.nfo"
PREVIEW_CAP = 5000
NO_ANSWER = "the drive did not answer the check"
COMMAND_FETCH = "nfo-fetch"
COMMAND_UNDO = "nfo-undo"
PHASE_FETCH = "nfo"
PHASE_UNDO = "undo"
XML_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_INTERRUPTED = 0, 1, 2, 130

_IMDB_RE = re.compile(r"tt\d{6,10}")
# Characters XML 1.0 does not allow (control characters other than tab / newline / CR).
_XML_BAD_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")


class UsageError(Exception):
    """Bad arguments or paths (exit 2). The message is plain English."""


class NfoWriteError(Exception):
    """A problem that stops the whole run (exit 1). The message is plain English."""


# ---------------------------------------------------------------------------
# Small helpers (copied on purpose, like artwork.py does)
# ---------------------------------------------------------------------------

def _now_stamp(now: Optional[datetime.datetime] = None) -> str:
    return (now or datetime.datetime.now()).strftime("%Y-%m-%d_%H-%M-%S")


def _iso(now: Optional[datetime.datetime] = None) -> str:
    return (now or datetime.datetime.now()).astimezone().isoformat(timespec="seconds")


def safe_join(root: str, relpath: str) -> str:
    """Join a plan relpath ("a/b/c") onto root, refusing anything that could escape root.

    Unlike artwork.safe_join, ':' is allowed: it is a normal character in Mac file
    names ("Mission: Impossible") and plans carry such names.
    """
    if not relpath or relpath.startswith("/"):
        raise ValueError("not a relative path: {!r}".format(relpath))
    parts = relpath.split("/")
    for part in parts:
        if part in ("", ".", "..") or "\x00" in part:
            raise ValueError("unsafe path: {!r}".format(relpath))
    return os.path.join(root, *parts)


def _join_rel(*parts: str) -> str:
    return "/".join(p.strip("/") for p in parts if p and p.strip("/"))


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text or "").casefold()


def _variants(path: str) -> List[str]:
    out = [path]
    for form in ("NFD", "NFC"):
        v = unicodedata.normalize(form, path)
        if v not in out:
            out.append(v)
    return out


def _lstat_state(path: str) -> Tuple[str, Optional[os.stat_result]]:
    """("present", stat) | ("absent", None) | ("unknown", None) when the drive did not answer."""
    unknown = False
    for v in _variants(path):
        try:
            return "present", os.lstat(v)
        except OSError as exc:
            if exc.errno not in (errno.ENOENT, errno.ENOTDIR):
                unknown = True
    return ("unknown" if unknown else "absent"), None


def _lstat(path: str) -> Optional[os.stat_result]:
    return _lstat_state(path)[1]


def _existing(path: str) -> str:
    for v in _variants(path):
        if os.path.lexists(v):
            return v
    return path


def _inside(path: str, folder: str) -> bool:
    p, f = os.path.realpath(path), os.path.realpath(folder)
    if sys.platform in ("darwin", "win32"):
        p, f = p.casefold(), f.casefold()
    return p == f or p.startswith(f.rstrip(os.sep) + os.sep)


def _sha256_file(path: str) -> Optional[str]:
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                digest.update(block)
    except OSError:
        return None
    return digest.hexdigest()


def _same_drive(a: str, b: str) -> bool:
    """True when the nearest existing folders of a and b are on the same device."""
    def dev(path: str) -> Optional[int]:
        p = os.path.abspath(path)
        while True:
            try:
                return os.stat(p).st_dev
            except OSError:
                parent = os.path.dirname(p)
                if parent == p:
                    return None
                p = parent
    da, db = dev(a), dev(b)
    return da is not None and da == db


def _clean_imdb(value: Any) -> Optional[str]:
    text = str(value or "").strip().lower()
    return text if _IMDB_RE.fullmatch(text) else None


def _clean_int(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _clean_text(value: Any) -> Optional[str]:
    """NFC text with spaces collapsed and XML-illegal characters removed (None when empty)."""
    if value is None:
        return None
    text = unicodedata.normalize("NFC", _XML_BAD_RE.sub("", str(value)))
    text = " ".join(text.split())
    return text or None


def _listdir(folder_abs: str) -> Optional[List[str]]:
    try:
        return os.listdir(_existing(folder_abs))
    except OSError:
        return None


# ---------------------------------------------------------------------------
# The XML
# ---------------------------------------------------------------------------

def movie_nfo_xml(title: Optional[str], year: Optional[int], imdb_id: Optional[str],
                  tmdb_id: Optional[int], set_name: Optional[str] = None,
                  edition: Optional[str] = None) -> bytes:
    """A small Kodi-style movie .nfo (UTF-8). Empty elements are left out."""
    lines = [XML_DECL, "<movie>"]
    title, set_name, edition = _clean_text(title), _clean_text(set_name), _clean_text(edition)
    if title:
        lines.append("  <title>{}</title>".format(escape(title)))
    if year:
        lines.append("  <year>{}</year>".format(int(year)))
    if imdb_id:
        lines.append('  <uniqueid type="imdb" default="true">{}</uniqueid>'.format(escape(imdb_id)))
    if tmdb_id:
        lines.append('  <uniqueid type="tmdb"{}>{}</uniqueid>'.format(
            "" if imdb_id else ' default="true"', int(tmdb_id)))
    if set_name:
        lines.append("  <set>")
        lines.append("    <name>{}</name>".format(escape(set_name)))
        lines.append("  </set>")
    if edition:
        lines.append("  <edition>{}</edition>".format(escape(edition)))
    lines.append("</movie>")
    return ("\n".join(lines) + "\n").encode("utf-8")


def tvshow_nfo_xml(title: Optional[str], year: Optional[int], tvdb_id: Optional[int],
                   tvmaze_id: Optional[int]) -> bytes:
    """A small Kodi-style tvshow.nfo (UTF-8). Empty elements are left out."""
    lines = [XML_DECL, "<tvshow>"]
    title = _clean_text(title)
    if title:
        lines.append("  <title>{}</title>".format(escape(title)))
    if year:
        lines.append("  <year>{}</year>".format(int(year)))
    if tvdb_id:
        lines.append('  <uniqueid type="tvdb" default="true">{}</uniqueid>'.format(int(tvdb_id)))
    if tvmaze_id:
        lines.append("  <uniqueid type={}{}>{}</uniqueid>".format(
            quoteattr("tvmaze"), "" if tvdb_id else ' default="true"', int(tvmaze_id)))
    lines.append("</tvshow>")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _same_text(a: Optional[str], b: Optional[str]) -> bool:
    return (_clean_text(a) or None) == (_clean_text(b) or None)


def movie_readback_problem(data: bytes, title: Optional[str], year: Optional[int],
                           imdb_id: Optional[str], tmdb_id: Optional[int],
                           set_name: Optional[str], edition: Optional[str]) -> Optional[str]:
    """None when plexfixer.nfo reads the file back with the same details."""
    info = nfo_mod.parse_nfo(data, "check.nfo")
    if info.error:
        return "the info file would not read back cleanly ({})".format(info.error)
    want_edition = nfo_mod.normalize_edition(_clean_text(edition))
    checks = (("IMDb id", info.imdb_id, imdb_id), ("TMDB id", info.tmdb_id, tmdb_id),
              ("year", info.year, year or None))
    for label, got, want in checks:
        if got != want:
            return "the info file would read back a different {}".format(label)
    if not _same_text(info.title, title):
        return "the info file would read back a different title"
    if not _same_text(info.set_name, set_name):
        return "the info file would read back a different collection"
    if not _same_text(info.edition, want_edition):
        return "the info file would read back a different edition"
    return None


def tvshow_readback_problem(data: bytes, title: Optional[str], year: Optional[int],
                            tvdb_id: Optional[int]) -> Optional[str]:
    from plexfixer.tv.scan import parse_tvshow_nfo
    info = parse_tvshow_nfo(data)
    if not info:
        return "the info file would not read back as a TV show"
    if not _same_text(info.get("title"), title):
        return "the info file would read back a different title"
    if info.get("year") != (year or None):
        return "the info file would read back a different year"
    got_tvdb = _clean_int((info.get("ids") or {}).get("tvdb"))
    if got_tvdb != tvdb_id:
        return "the info file would read back a different TVDB id"
    return None


# ---------------------------------------------------------------------------
# Reading the report
# ---------------------------------------------------------------------------

def load_report(report: str) -> Tuple[str, str, Dict[str, Any]]:
    """(kind "movies" | "tv", plan path, plan)."""
    if os.path.isdir(report):
        candidates = [os.path.join(report, "plan.json"), os.path.join(report, "tv-plan.json")]
    else:
        candidates = [report]
    path = next((c for c in candidates if os.path.isfile(c)), None)
    if path is None:
        raise UsageError("No plan.json or tv-plan.json was found at: {}\nGive the report folder "
                         "that Plex Fixer made for the scan.".format(report))
    try:
        with open(path, encoding="utf-8") as fh:
            plan = json.load(fh)
    except (OSError, ValueError) as exc:
        raise UsageError("The plan could not be read: {} ({})".format(path, exc))
    if not isinstance(plan, dict):
        raise UsageError("This file is not a Plex Fixer plan: {}".format(path))
    if plan.get("kind") == "tv-plan" or "shows" in plan:
        return "tv", path, plan
    if "scan" in plan and "layout" in plan:
        return "movies", path, plan
    raise UsageError("This file is not a Plex Fixer plan: {}".format(path))


def plan_target(plan: Dict[str, Any]) -> Optional[str]:
    settings = plan.get("settings") if isinstance(plan.get("settings"), dict) else {}
    value = settings.get("target")
    return str(value).strip().lower() if value else None


def resolve_target(plan: Dict[str, Any], flag: Optional[str]) -> str:
    """The target to write for; raises UsageError for Plex or anything without .nfo support."""
    from_plan = plan_target(plan)
    target = (flag or from_plan or "plex").strip().lower()
    if target not in NFO_TARGETS:
        name = {"plex": "Plex", "infuse": "Infuse", "generic": "any media player"}.get(
            target, target)
        raise UsageError("Info files (.nfo) are only written for Kodi, Jellyfin and Emby. "
                         "{} does not use them, so this library is left untouched.".format(name))
    if from_plan is not None and from_plan not in NFO_TARGETS:
        raise UsageError("This report was made for {} names, not for Kodi, Jellyfin or Emby. "
                         "Choose your media player in Settings and scan again first; the library "
                         "was left untouched.".format(from_plan.capitalize()))
    if from_plan is None and flag is None:
        raise UsageError("This report does not say which media player it is for. Scan again "
                         "with Kodi, Jellyfin or Emby chosen; the library was left untouched.")
    return target


@dataclass
class Job:
    """One info file to write."""

    unit_id: str
    label: str                       # "Title (Year)" for messages
    folder: str                      # relpath of the folder (as found on the drive)
    name: str                        # file name of the new .nfo
    data: bytes
    checks: List[Tuple[str, int]]    # (file name in folder, size) that must still be there
    kind: str = "movie"              # movie | tvshow

    @property
    def path(self) -> str:
        return _join_rel(self.folder, self.name)


@dataclass
class Selection:
    jobs: List[Job] = field(default_factory=list)
    skipped: List[Dict[str, str]] = field(default_factory=list)   # {"unit_id","title","reason"}
    already: int = 0                 # folders that have an info file already


def _removed_units(plan: Dict[str, Any]) -> Set[str]:
    out: Set[str] = set()
    for group in plan.get("groups") or []:
        for member in group.get("members") or []:
            if isinstance(member, dict) and member.get("action") == "remove":
                out.add(str(member.get("unit_id")))
    return out


def _folder_problem(root: str, rel: str) -> Optional[str]:
    if not rel:
        return "it is loose in the main folder, not in a folder of its own"
    try:
        path = safe_join(root, rel)
    except ValueError:
        return "its folder name in the plan is not safe to use"
    st = _lstat(path)
    if st is None:
        return "its folder is not there any more"
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return "its folder is a link or not a folder"
    if not _inside(_existing(path), root):
        return "its folder is not inside the library folder"
    return None


def _entry_named(listing: Sequence[str], name: str) -> Optional[str]:
    """The directory entry whose name is `name` (case and NFC/NFD folded), else None."""
    want = _fold(name)
    exact = [e for e in listing if unicodedata.normalize("NFC", e) == unicodedata.normalize(
        "NFC", name)]
    if exact:
        return exact[0]
    folded = [e for e in listing if _fold(e) == want]
    return folded[0] if len(folded) == 1 else None


def _video_problem(folder_abs: str, listing: Sequence[str], name: str, size: int
                   ) -> Tuple[Optional[str], Optional[str]]:
    """(entry name on the drive, None) when the video is there with the planned size."""
    entry = _entry_named(listing, name)
    if entry is None:
        return None, "its video file is not there"
    st = _lstat(os.path.join(folder_abs, entry))
    if st is None:
        return None, "its video file is not there"
    if not stat.S_ISREG(st.st_mode):
        return None, "its video is not a plain file"
    if size >= 0 and st.st_size != size:
        return None, "its video file changed size since the scan"
    return entry, None


def _has_nfo(listing: Sequence[str]) -> bool:
    return any(_fold(e).endswith(".nfo") and not e.startswith(".") for e in listing)


def select_movies(plan: Dict[str, Any]) -> Selection:
    """The movies that get an .nfo, checked against the drive."""
    root = str(plan.get("root") or "")
    units = {str(u.get("id")): u for u in (plan.get("scan") or {}).get("units") or []
             if isinstance(u, dict)}
    identities = plan.get("identities") or {}
    removed = _removed_units(plan)
    sel = Selection()
    seen_folders: Set[str] = set()
    for item in plan.get("layout") or []:
        if not isinstance(item, dict):
            continue
        uid = str(item.get("unit_id") or "")
        ident = identities.get(uid) if isinstance(identities.get(uid), dict) else {}
        title = str(ident.get("title") or item.get("title") or uid)
        year = _clean_int(ident.get("year"))
        label = "{} ({})".format(title, year) if year else title

        def skip(reason: str) -> None:
            sel.skipped.append({"unit_id": uid, "title": label, "reason": reason})

        unit = units.get(uid)
        if unit is None:
            skip("the plan has no scan entry for it")
            continue
        imdb_id, tmdb_id = _clean_imdb(ident.get("imdb_id")), _clean_int(ident.get("tmdb_id"))
        if not imdb_id and not tmdb_id:
            skip("it has no IMDb or TMDB id")
            continue
        if unit.get("disc_structure"):
            skip("it is a disc rip (VIDEO_TS / BDMV folder)")
            continue
        if unit.get("shared_folder"):
            skip("its folder holds more than one movie")
            continue
        if uid in removed:
            skip("this copy is a repeat that the plan removes")
            continue
        if str(ident.get("confidence") or "low") == "low" or any(
                "different movie" in str(n) for n in ident.get("notes") or []):
            skip("Plex Fixer is not sure which movie this is")
            continue
        videos = [v for v in unit.get("videos") or [] if isinstance(v, dict)]
        if len(videos) != 1:
            skip("it is split over several video files")
            continue
        size = _clean_int(videos[0].get("size")) or -1
        current = str(item.get("current_folder") or unit.get("folder_relpath") or "")
        target = str(item.get("target_folder") or current)
        target_names = [str(n) for n in item.get("target_video_names") or []]
        current_name = str(videos[0].get("name") or str(videos[0].get("relpath") or "")
                           .rsplit("/", 1)[-1])
        target_name = target_names[0] if len(target_names) == 1 else current_name
        problem = _folder_problem(root, target)
        entry = None
        listing: List[str] = []
        if problem is None:
            folder_abs = _existing(safe_join(root, target))
            got = _listdir(folder_abs)
            if got is None:
                skip("its folder could not be read")
                continue
            listing = got
            entry, problem = _video_problem(folder_abs, listing, target_name, size)
        if problem is not None:
            if (_fold(current) != _fold(target) or _fold(current_name) != _fold(target_name)) \
                    and _folder_problem(root, current) is None:
                cur_abs = _existing(safe_join(root, current))
                cur_list = _listdir(cur_abs) or []
                if _video_problem(cur_abs, cur_list, current_name, size)[1] is None:
                    problem = ("the tidy-up still has to rename or move this movie; run it first "
                               "so the info file gets the right name")
            skip(problem)
            continue
        if _fold(target) in seen_folders:
            skip("its folder holds more than one movie")
            continue
        seen_folders.add(_fold(target))
        if _has_nfo(listing):
            sel.already += 1
            continue
        set_name = ident.get("collection") or None
        edition = ident.get("edition") or None
        if nfo_mod.normalize_edition(_clean_text(edition)) is None:
            edition = None                      # "Theatrical", "NONE" ...: no edition at all
        data = movie_nfo_xml(title, year, imdb_id, tmdb_id, set_name, edition)
        why = movie_readback_problem(data, title, year, imdb_id, tmdb_id, set_name, edition)
        if why:
            skip(why)
            continue
        stem = os.path.splitext(entry)[0]
        # The folder as it is spelled on the drive (NFD drives keep their own spelling).
        folder_rel = os.path.relpath(_existing(safe_join(root, target)), root).replace(os.sep, "/")
        sel.jobs.append(Job(uid, label, folder_rel, stem + ".nfo", data, [(entry, size)]))
    return sel


def select_shows(plan: Dict[str, Any]) -> Selection:
    """The TV shows that get a tvshow.nfo, checked against the drive."""
    root = str(plan.get("root") or "")
    sel = Selection()
    for show in plan.get("shows") or []:
        if not isinstance(show, dict):
            continue
        sid = str(show.get("id") or "")
        title = str(show.get("title") or sid)
        year = _clean_int(show.get("year"))
        label = "{} ({})".format(title, year) if year else title

        def skip(reason: str) -> None:
            sel.skipped.append({"unit_id": sid, "title": label, "reason": reason})

        tvdb_id, tvmaze_id = _clean_int(show.get("tvdb_id")), _clean_int(show.get("tvmaze_id"))
        if not tvdb_id and not tvmaze_id:
            skip("it has no TVDB or TVmaze id")
            continue
        target = str(show.get("target_folder") or "")
        if not target or "/" in target:
            skip("it has no show folder of its own")
            continue
        episodes = [ep for season in show.get("seasons") or [] if isinstance(season, dict)
                    for ep in season.get("episodes") or [] if isinstance(ep, dict)
                    and ep.get("action", "keep") == "keep"]
        if not episodes:
            skip("the plan keeps no episode of it")
            continue
        if any(_fold(str(ep.get("current") or "")) != _fold(str(ep.get("target") or ""))
               for ep in episodes):
            skip("the clean-up still has to rename or move its episodes; run it first")
            continue
        problem = _folder_problem(root, target)
        if problem is not None:
            skip(problem)
            continue
        folder_abs = _existing(safe_join(root, target))
        listing = _listdir(folder_abs)
        if listing is None:
            skip("its folder could not be read")
            continue
        if any(_fold(e) == TV_NFO_NAME for e in listing):
            sel.already += 1
            continue
        data = tvshow_nfo_xml(title, year, tvdb_id, tvmaze_id)
        why = tvshow_readback_problem(data, title, year, tvdb_id)
        if why:
            skip(why)
            continue
        folder_rel = os.path.relpath(folder_abs, root).replace(os.sep, "/")
        sel.jobs.append(Job(sid, label, folder_rel, TV_NFO_NAME, data, [], kind="tvshow"))
    return sel


# ---------------------------------------------------------------------------
# Progress output (human text, or JSON lines through plexfixer's event helper)
# ---------------------------------------------------------------------------

class Reporter:
    def __init__(self, command: str, json_mode: bool = False, stdout=None, stderr=None) -> None:
        self.command = command
        self.json_mode = json_mode
        self.stdout = stdout or sys.stdout
        self.stderr = stderr or sys.stderr
        self.events: NullEvents = JsonEvents(self.stdout) if json_mode else NullEvents()

    @staticmethod
    def _write(stream, text: str) -> None:
        try:
            stream.write(text + "\n")
        except UnicodeEncodeError:
            stream.write(text.encode("ascii", "backslashreplace").decode("ascii") + "\n")
        try:
            stream.flush()
        except OSError:
            pass

    def say(self, text: str) -> None:
        self._write(self.stderr if self.json_mode else self.stdout, text)

    def phase(self, phase: str, message: str) -> None:
        if self.json_mode:
            self.events.phase(phase, message)
        else:
            self.say(message)

    def progress(self, phase: str, done: int, total: int, message: str) -> None:
        self.events.progress(phase, done, total, message)

    def log(self, level: str, message: str) -> None:
        if self.json_mode:
            self.events.log(level, message)
        else:
            self.say(("Warning: " if level == "warning" else "Problem: " if level == "error"
                      else "") + message)

    def done(self, exit_code: int, **fields: Any) -> None:
        self.events.done(self.command, exit_code, **fields)

    def error(self, exit_code: int, message: str) -> None:
        self.events.error(self.command, exit_code, message)
        self._write(self.stderr, message)


# ---------------------------------------------------------------------------
# The undo list and run folder
# ---------------------------------------------------------------------------

class Journal:
    """Write-ahead undo list; the run folder is claimed (os.mkdir) with the first line."""

    def __init__(self, holding: str, header: Dict[str, Any], now: Optional[datetime.datetime],
                 path: Optional[str] = None) -> None:
        self.holding = holding
        self.header = header
        self.now = now
        self.path = path or ""
        self.run_dir = os.path.dirname(path) if path else ""
        self.append = path is not None
        self._fh = None
        self.started = False

    def _claim_run_dir(self) -> str:
        try:
            os.makedirs(self.holding, exist_ok=True)
        except OSError as exc:
            raise NfoWriteError("The holding folder could not be made ({}): {}".format(
                exc.strerror or exc, self.holding))
        base = os.path.join(self.holding, _now_stamp(self.now) + RUN_SUFFIX)
        path, n = base, 2
        while True:
            try:
                os.mkdir(path)
                return path
            except FileExistsError:
                path, n = "{} ({})".format(base, n), n + 1
            except OSError as exc:
                raise NfoWriteError("The run folder could not be made ({}): {}".format(
                    exc.strerror or exc, path))

    def write(self, record: Dict[str, Any]) -> None:
        if self._fh is None:
            first = not self.started and not self.append
            try:
                if first:
                    self.run_dir = self._claim_run_dir()
                    self.path = os.path.join(self.run_dir, JOURNAL_NAME)
                    self._fh = open(self.path, "x", encoding="utf-8")
                else:
                    self._fh = open(self.path, "a", encoding="utf-8")
            except OSError as exc:
                raise NfoWriteError("The undo list could not be made ({}): {}".format(
                    exc.strerror or exc, self.path))
            self.started = True
            if first:
                self._line(dict(self.header, type="header", version=JOURNAL_VERSION,
                                run_dir=self.run_dir))
        self._line(record)

    def _line(self, record: Dict[str, Any]) -> None:
        try:
            self._fh.write(json.dumps(record, ensure_ascii=True) + "\n")
            self._fh.flush()
            os.fsync(self._fh.fileno())
        except OSError as exc:
            raise NfoWriteError("The undo list could not be written ({}). Stopped so that every "
                                "new file stays on the list.".format(exc.strerror or exc))

    def close(self) -> None:
        if self._fh is not None:
            try:
                self._fh.close()
            except OSError:
                pass
            self._fh = None


def _park(path: str, run_dir: str, sub: str, rel: str) -> Optional[str]:
    """Move a file Plex Fixer made into the run folder (never delete). New relpath or None."""
    try:
        target = safe_join(os.path.join(run_dir, sub), rel)
    except ValueError:
        target = os.path.join(run_dir, sub, os.path.basename(path))
    base, ext = os.path.splitext(target)
    candidate, n = target, 2
    while os.path.lexists(candidate):
        candidate, n = "{} ({}){}".format(base, n, ext), n + 1
    try:
        os.makedirs(os.path.dirname(candidate), exist_ok=True)
        os.rename(path, candidate)
    except OSError:
        return None
    return os.path.relpath(candidate, run_dir).replace(os.sep, "/")


def _write_json(path: str, data: Any) -> None:
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# fetch (write the files)
# ---------------------------------------------------------------------------

@dataclass
class WriteResult:
    created: List[Dict[str, Any]] = field(default_factory=list)
    failed: List[Dict[str, Any]] = field(default_factory=list)
    skipped_files: List[Dict[str, Any]] = field(default_factory=list)
    interrupted: bool = False


def _recheck(root: str, job: Job) -> Optional[str]:
    """Right before writing: folder there, video unchanged, still no info file."""
    problem = _folder_problem(root, job.folder)
    if problem is not None:
        return problem
    folder_abs = _existing(safe_join(root, job.folder))
    listing = _listdir(folder_abs)
    if listing is None:
        return "its folder could not be read"
    for name, size in job.checks:
        if _video_problem(folder_abs, listing, name, size)[1] is not None:
            return "its video file changed since the scan"
    if job.kind == "tvshow":
        if any(_fold(e) == TV_NFO_NAME for e in listing):
            return "the folder has a tvshow.nfo by now"
    elif _has_nfo(listing):
        return "the folder has an info file by now"
    return None


def _write_one(root: str, job: Job, journal: Journal, counter: int, result: WriteResult) -> None:
    problem = _recheck(root, job)
    folder_abs = _existing(safe_join(root, job.folder))
    final_abs = os.path.join(folder_abs, job.name)
    if problem is None and _lstat(final_abs) is not None:
        problem = "something is already called {}".format(job.name)
    if problem is not None:
        result.skipped_files.append({"unit_id": job.unit_id, "title": job.label,
                                     "path": job.path, "reason": problem})
        return
    digest = hashlib.sha256(job.data).hexdigest()
    tmp = "{}{}{}".format(TEMP_PREFIX, uuid.uuid4().hex[:12], TEMP_SUFFIX)
    tmp_abs = os.path.join(folder_abs, tmp)
    record = {"i": counter, "unit_id": job.unit_id, "title": job.label, "nfo_kind": job.kind,
              "folder": job.folder, "name": job.name, "path": job.path, "tmp": tmp,
              "size": len(job.data), "sha256": digest}
    journal.write(dict(record, type="intent"))
    how = ""
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(tmp_abs, flags, 0o644)
        try:
            view = memoryview(job.data)
            while view:
                written = os.write(fd, view)
                view = view[written:]
            os.fsync(fd)
        finally:
            os.close(fd)
        if os.lstat(tmp_abs).st_size != len(job.data):
            raise OSError(errno.EIO, "the new file came out a different size")
        how = publish_no_clobber(tmp_abs, final_abs)
    except OSError as exc:
        st = _lstat(final_abs)
        if (not os.path.lexists(tmp_abs) and st is not None and stat.S_ISREG(st.st_mode)
                and st.st_size == len(job.data) and _sha256_file(final_abs) == digest):
            how = "confirmed after an error"
        else:
            parked = None
            if os.path.lexists(tmp_abs):
                parked = _park(tmp_abs, journal.run_dir, UNFINISHED_DIR, _join_rel(job.folder, tmp))
            journal.write({"type": "abandoned", "i": counter, "parked": parked})
            if isinstance(exc, FileExistsError):
                result.skipped_files.append({"unit_id": job.unit_id, "title": job.label,
                                             "path": job.path,
                                             "reason": "something appeared at {} first".format(
                                                 job.name)})
            else:
                result.failed.append({"unit_id": job.unit_id, "title": job.label,
                                      "path": job.path, "reason": "could not write {} ({})".format(
                                          job.name, exc.strerror or exc)})
            return
    journal.write(dict(record, type="created", how=how))
    result.created.append(record)


def fetch(args: argparse.Namespace, reporter: Reporter,
          now: Optional[datetime.datetime] = None) -> int:
    kind, plan_path, plan = load_report(args.report)
    target = resolve_target(plan, args.target)
    report_dir = os.path.dirname(os.path.abspath(plan_path))
    root = str(plan.get("root") or "")
    holding = str(plan.get("holding_dir") or "")
    if not root or not os.path.isabs(root) or not holding or not os.path.isabs(holding):
        raise UsageError("The plan does not say where the library folder and holding folder are.")
    if not os.path.isdir(root):
        raise UsageError("The library folder is not there: {}\nIs the drive connected?".format(
            root))
    # (The holding folder may be inside the library when the library is the top of a drive;
    # the scan skips it there. It just must not BE the library folder.)
    if os.path.realpath(holding) == os.path.realpath(root):
        raise UsageError("The plan's holding folder is the library folder itself: {}".format(
            holding))
    if not _same_drive(holding, root):
        raise UsageError("The holding folder must be on the same drive as the library folder:\n"
                         "  {}".format(holding))

    what = "movies" if kind == "movies" else "TV shows"
    reporter.phase(PHASE_FETCH, "Looking for {} that need an info file (.nfo)".format(what))
    sel = select_movies(plan) if kind == "movies" else select_shows(plan)
    reporter.say("{} info file(s) to add for {}; {} left alone, {} already have one.".format(
        len(sel.jobs), target.capitalize(), len(sel.skipped), sel.already))
    _report_skips(reporter, sel.skipped)
    summary: Dict[str, Any] = {"files_wanted": len(sel.jobs), "skipped_items": len(sel.skipped),
                               "already_there": sel.already, "target": target,
                               "library_type": kind}

    if not args.yes:
        items = [{"src": None, "dst": job.path, "reason": "add an info file for {}".format(
                      job.label), "category": "nfo", "size_bytes": len(job.data),
                  "unit_id": job.unit_id} for job in sel.jobs]
        if not reporter.json_mode:
            for item in items[:40]:
                reporter.say("  would add  {}".format(item["dst"]))
            if len(items) > 40:
                reporter.say("  ... and {} more".format(len(items) - 40))
            reporter.say("This was a preview: nothing was changed. Add --yes to write the files.")
        reporter.done(EXIT_OK, report_dir=report_dir, plan=os.path.abspath(plan_path),
                      preview=True, run_dir=None, journal=None, result=None,
                      preview_items=items[:PREVIEW_CAP], skipped=sel.skipped[:PREVIEW_CAP],
                      summary=summary)
        return EXIT_OK

    header = {"kind": KIND, "created_at": _iso(now), "library": root, "holding": holding,
              "plan": os.path.abspath(plan_path), "target": target, "library_type": kind}
    journal = Journal(holding, header, now)
    result = WriteResult()
    total = len(sel.jobs)
    try:
        with _StopFlag() as stop:
            for n, job in enumerate(sel.jobs, 1):
                if stop.requested:
                    result.interrupted = True
                    break
                before = len(result.created)
                _write_one(root, job, journal, n, result)
                made = len(result.created) > before
                reporter.progress(PHASE_FETCH, n, total, "{}: {}".format(
                    job.label, "info file added" if made else "nothing added"))
                if made and not reporter.json_mode:
                    reporter.say("  [{}/{}] added {}".format(n, total, job.path))
    finally:
        journal.close()

    journal_path = journal.path if journal.started else None
    run_dir = journal.run_dir if journal.started else None
    result_path = None
    summary.update(created=len(result.created),
                   created_bytes=sum(int(c["size"]) for c in result.created),
                   failed=len(result.failed), skipped_files=len(result.skipped_files),
                   interrupted=result.interrupted)
    if run_dir:
        result_path = os.path.join(run_dir, RESULT_NAME)
        _write_json(result_path, {
            "kind": "nfo-result", "version": JOURNAL_VERSION, "created_at": _iso(now),
            "plan": os.path.abspath(plan_path), "library": root, "run_dir": run_dir,
            "journal": journal_path, "target": target, "summary": summary,
            "created": result.created, "failed": result.failed,
            "skipped_files": result.skipped_files, "skipped_items": sel.skipped})
    for f in result.failed[:10]:
        reporter.log("warning", "{}: {}".format(f["title"], f["reason"]))
    reporter.say("Added {} info file(s); {} failed, {} skipped.".format(
        len(result.created), len(result.failed), len(result.skipped_files)))
    exit_code = EXIT_OK
    if result.failed:
        exit_code = EXIT_ERROR
    if result.interrupted:
        reporter.log("warning", "Stopped early (Ctrl-C). Everything added so far is on the "
                     "undo list.")
        exit_code = EXIT_INTERRUPTED
    if journal_path:
        reporter.say("Undo list: {}".format(journal_path))
        reporter.say("To take the info files back out:")
        reporter.say('  python3 -B -m plexfixer.nfo_write undo "{}" --yes'.format(run_dir))
    reporter.done(exit_code, report_dir=report_dir, plan=os.path.abspath(plan_path),
                  preview=False, run_dir=run_dir, journal=journal_path, result=result_path,
                  skipped=sel.skipped[:PREVIEW_CAP], summary=summary)
    return exit_code


def _report_skips(reporter: Reporter, skipped: Sequence[Dict[str, str]]) -> None:
    by_reason: Dict[str, int] = {}
    for s in skipped:
        by_reason[s["reason"]] = by_reason.get(s["reason"], 0) + 1
    for reason, count in sorted(by_reason.items(), key=lambda kv: (-kv[1], kv[0])):
        reporter.log("info", "{} left alone: {}".format(count, reason))


# ---------------------------------------------------------------------------
# undo
# ---------------------------------------------------------------------------

def read_journal(path: str) -> Tuple[str, str, Dict[str, Any], List[Dict[str, Any]]]:
    """(run dir, journal path, header, records). A cut-off last line is ignored."""
    journal = os.path.join(path, JOURNAL_NAME) if os.path.isdir(path) else path
    if not os.path.isfile(journal):
        raise UsageError("No info-file undo list ({}) was found at: {}".format(JOURNAL_NAME, path))
    header: Dict[str, Any] = {}
    records: List[Dict[str, Any]] = []
    try:
        with open(journal, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, dict):
                    continue
                if rec.get("type") == "header" and not header:
                    header = rec
                else:
                    records.append(rec)
    except OSError as exc:
        raise UsageError("The undo list could not be read: {} ({})".format(journal, exc))
    if header.get("kind") != KIND:
        raise UsageError("This is not an info-file undo list: {}".format(journal))
    return os.path.dirname(os.path.abspath(journal)), journal, header, records


# Why undo could not take out a file this run made: it is not where the run put it.
GONE_REASON = ("not there any more (a later run may have moved or renamed its folder; "
               "undo that run first)")

def undo(args: argparse.Namespace, reporter: Reporter) -> int:
    run_dir, journal_path, header, records = read_journal(args.run_dir)
    root = str(header.get("library") or "")
    if not root or not os.path.isdir(root):
        raise UsageError("The library folder is not there: {}\nIs the drive connected?".format(
            root or "(unknown)"))
    intents: Dict[int, Dict[str, Any]] = {}
    created: Set[int] = set()
    abandoned: Dict[int, Dict[str, Any]] = {}
    undone: Set[int] = set()
    for rec in records:
        try:
            i = int(rec.get("i"))
        except (TypeError, ValueError):
            continue
        kind = rec.get("type")
        if kind == "intent":
            intents[i] = rec
        elif kind == "created":
            created.add(i)
            intents.setdefault(i, rec)
        elif kind == "abandoned":
            abandoned[i] = rec
        elif kind == "undone":
            undone.add(i)

    todo: List[Tuple[int, Dict[str, Any], List[str]]] = []
    for i in sorted(intents):
        if i in undone:
            continue
        rec = intents[i]
        if i in created:
            wanted = [str(rec.get("name") or ""), str(rec.get("tmp") or "")]
        elif i in abandoned:
            wanted = [] if abandoned[i].get("parked") else [str(rec.get("tmp") or "")]
        else:                                     # cut short (crash): either may be there
            wanted = [str(rec.get("name") or ""), str(rec.get("tmp") or "")]
        todo.append((i, rec, [w for w in wanted if w]))

    def look(rec: Dict[str, Any], name: str) -> Tuple[Optional[str], Optional[str]]:
        """(absolute path, None) when this is our unchanged file; (None, why) otherwise."""
        folder = str(rec.get("folder") or "")
        if "/" in name or not folder:
            return None, "unsafe path in the undo list"
        try:
            path = safe_join(root, _join_rel(folder, name))
        except ValueError:
            return None, "unsafe path in the undo list"
        path = _existing(path)
        if not _inside(os.path.dirname(path), root):
            return None, "unsafe path in the undo list"
        state, st = _lstat_state(path)
        if state == "unknown":
            return None, NO_ANSWER
        if st is None:
            return None, "not there"
        if not stat.S_ISREG(st.st_mode):
            return None, "not a plain file any more"
        if st.st_size != int(rec.get("size") or -1) or _sha256_file(path) != rec.get("sha256"):
            return None, "changed since Plex Fixer made it"
        return path, None

    if not args.yes:
        items = []
        for i, rec, wanted in todo:
            for name in wanted:
                path, why = look(rec, name)
                if path is None:
                    continue
                rel = _join_rel(str(rec.get("folder")), name)
                items.append({"src": rel, "dst": _join_rel(TAKEN_OUT_DIR, rel),
                              "reason": "take back out the info file Plex Fixer added",
                              "category": "nfo", "size_bytes": int(rec.get("size") or 0),
                              "unit_id": rec.get("unit_id")})
        if not reporter.json_mode:
            for item in items[:40]:
                reporter.say("  would take out  {}".format(item["src"]))
        reporter.say("{} file(s) would be moved into the run folder {}. This was a preview; "
                     "add --yes to do it.".format(len(items), run_dir))
        reporter.done(EXIT_OK, run_dir=run_dir, journal=journal_path, result=None, preview=True,
                      preview_items=items[:PREVIEW_CAP],
                      summary={"files": len(items), "entries": len(todo)})
        return EXIT_OK

    reporter.phase(PHASE_UNDO, "Taking the added info files back out")
    journal = Journal(os.path.dirname(run_dir), header, None, path=journal_path)
    moved: List[Dict[str, Any]] = []
    left: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []
    interrupted = False
    try:
        with _StopFlag() as stop:
            for n, (i, rec, wanted) in enumerate(todo, 1):
                if stop.requested:
                    interrupted = True
                    break
                ok = True
                done_names = []
                for name in wanted:
                    path, why = look(rec, name)
                    rel = _join_rel(str(rec.get("folder") or ""), name)
                    if path is None:
                        if why == "not there" and i in created and name == rec.get("name"):
                            # The file this run made is gone from where it put it: most
                            # likely a newer run moved or renamed the folder. Nothing was
                            # taken out, so this entry is not undone; try again later.
                            ok = False
                            failed.append({"path": rel, "reason": GONE_REASON})
                        elif why == NO_ANSWER:
                            ok = False
                            failed.append({"path": rel, "reason": why})
                        elif why != "not there":
                            left.append({"path": rel, "reason": why})
                        continue
                    parked = _park(path, run_dir, TAKEN_OUT_DIR, rel)
                    if parked is None:
                        ok = False
                        failed.append({"path": rel, "reason": "could not move it"})
                        continue
                    done_names.append(name)
                    moved.append({"path": rel, "to": parked, "size": int(rec.get("size") or 0)})
                if ok:
                    journal.write({"type": "undone", "i": i, "moved": done_names})
                reporter.progress(PHASE_UNDO, n, len(todo), "{}: {}".format(
                    rec.get("title") or rec.get("unit_id") or "",
                    "taken out" if done_names else "nothing to take out"))
    finally:
        journal.close()
    summary = {"moved": len(moved), "left_alone": len(left), "failed": len(failed),
               "interrupted": interrupted, "failed_items": failed[:PREVIEW_CAP]}
    result_path = os.path.join(run_dir, UNDO_RESULT_NAME)
    _write_json(result_path, {"kind": "nfo-undo-result", "created_at": _iso(),
                              "run_dir": run_dir, "journal": journal_path, "summary": summary,
                              "moved": moved, "left_alone": left, "failed": failed})
    for item in left[:10]:
        reporter.log("warning", "{} was left where it is: {}".format(item["path"], item["reason"]))
    for item in failed[:10]:
        reporter.log("error", "{}: {}".format(item["path"], item["reason"]))
    if any(item["reason"] == GONE_REASON for item in failed):
        reporter.say("Some files this run added are not where it put them, so they were not "
                     "taken out. If a later run moved or renamed their folders, undo that run "
                     "first, then undo this one again.")
    reporter.say("Took {} info file(s) back out into {} (nothing was deleted).".format(
        len(moved), os.path.join(run_dir, TAKEN_OUT_DIR)))
    exit_code = EXIT_INTERRUPTED if interrupted else (EXIT_ERROR if failed else EXIT_OK)
    reporter.done(exit_code, run_dir=run_dir, journal=journal_path, result=result_path,
                  preview=False, summary=summary, left_alone=left[:PREVIEW_CAP])
    return exit_code


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise UsageError("{}\n{}".format(message, self.format_usage().strip()))


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="python3 -m plexfixer.nfo_write",
                     description="Write .nfo info files for Kodi, Jellyfin and Emby from a Plex "
                                 "Fixer report (and take them back out).")
    sub = parser.add_subparsers(dest="command", parser_class=_Parser)
    f = sub.add_parser("fetch", help="add missing .nfo files for the movies (or shows) in a report")
    f.add_argument("report", help="the report folder (or its plan.json / tv-plan.json)")
    f.add_argument("--yes", action="store_true", help="really do it (default: only a preview)")
    # Any name is accepted here so that plex & co. get a plain-English refusal.
    f.add_argument("--target", default=None, type=lambda s: s.strip().lower(),
                   help="kodi, jellyfin or emby (default: the one the report was made for)")
    f.add_argument("--json-progress", action="store_true",
                   help="print JSON lines for the Mac app instead of text")
    u = sub.add_parser("undo", help="take the info files of one run back out (into its run folder)")
    u.add_argument("run_dir", help="the run folder (\"<date> nfo\" in the holding folder)")
    u.add_argument("--yes", action="store_true", help="really do it (default: only a preview)")
    u.add_argument("--json-progress", action="store_true",
                   help="print JSON lines for the Mac app instead of text")
    return parser


def main(argv: Optional[Sequence[str]] = None, now: Optional[datetime.datetime] = None,
         stdout=None, stderr=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    json_mode = "--json-progress" in argv
    command = COMMAND_UNDO if argv[:1] == ["undo"] else COMMAND_FETCH
    reporter = Reporter(command, json_mode, stdout=stdout, stderr=stderr)
    try:
        args = build_parser().parse_args(argv)
        if args.command == "fetch":
            return fetch(args, reporter, now)
        if args.command == "undo":
            return undo(args, reporter)
        raise UsageError("Say what to do: fetch <report folder> or undo <run folder>.\n"
                         + build_parser().format_usage().strip())
    except UsageError as exc:
        reporter.error(EXIT_USAGE, str(exc))
        return EXIT_USAGE
    except NfoWriteError as exc:
        reporter.error(EXIT_ERROR, str(exc))
        return EXIT_ERROR
    except KeyboardInterrupt:
        reporter.error(EXIT_INTERRUPTED, "Stopped (Ctrl-C).")
        return EXIT_INTERRUPTED
    except SystemExit as exc:                       # --help
        return int(exc.code or 0) if isinstance(exc.code, int) else EXIT_OK
    except Exception as exc:  # noqa: BLE001 - last resort: a plain message, not a traceback
        reporter.error(EXIT_ERROR, "Something unexpected went wrong: {}: {}".format(
            exc.__class__.__name__, exc))
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
