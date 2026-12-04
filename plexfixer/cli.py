"""Command line for Plex Fixer.

    python3 -m plexfixer scan <movie folder> [options]

The scan is READ-ONLY. It looks at the movie folder, checks each movie file
with ffprobe, and writes a report (report.html, plan.json, duplicates.csv)
into a report folder OUTSIDE the movie folder. Nothing in the movie folder is
created, changed, moved or deleted.

Steps of a scan (``run_scan``):
  1. check the arguments and paths (the report and cache folders must not be
     inside the movie folder; compared with real paths, ignoring case on
     macOS and Windows)
  2. find ffprobe (unless --no-probe)
  3. scan the folder through fsview.RealFS (read-only)
  4. probe the first video of every movie copy (one updating status line)
  5. identify (online only with --online and API keys), decide, organize
  6. build the Plan, write the report, print a short summary, open the report

Exit codes: 0 done, 1 unexpected problem, 2 bad arguments or paths,
3 ffprobe not found, 130 stopped with Ctrl-C.

Additions beyond the spec (documented for the integrator):
  --cache-dir DIR (or the PLEXFIXER_CACHE_DIR environment variable) moves the
  probe/online cache, which normally lives in <project>/reports/.cache; and
  --version. The holding folder goes inside the movie folder when the movie
  folder is the top of a drive, because the folder above a drive (/Volumes)
  is not on the same disk. apply and tidy refuse to use it there; a holding
  folder inside the library would first get a .plexignore (Plex does not skip
  it by name; see apply.write_plexignore).

For the Mac app (nothing changes without these):
  --home DIR or PLEXFIXER_HOME: reports go to <home>/reports/<stamp>/, the cache
  to <home>/reports/.cache/, and config.local.json (API keys, "four_k") and
  fixes.json are read from <home>/ instead of the Plex Fixer folder.
  --json-progress (scan, apply, tidy, undo, history): stdout carries only JSON
  lines (phase / progress / log / done / error events); all other text goes to
  stderr. SIGTERM is then treated like Ctrl-C.
  `history <movie folder>` lists the runs in the holding folder.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import importlib
import json
import os
import pathlib
import re
import shutil
import signal
import sys
import threading
import time
import traceback
import unicodedata
import webbrowser
from typing import Any, Callable, Dict, List, Optional, Sequence, TextIO, Tuple

from . import __version__
from . import decide as decide_mod
from . import fixes as fixes_mod
from . import identify as identify_mod
from . import organize as organize_mod
from . import probe as probe_mod
from . import report as report_mod
from . import scan as scan_mod
from .fsview import RealFS
from .models import TARGETS, MovieUnit, Plan, ScanResult, Settings, normalize_target

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPORTS_DIRNAME = "reports"
CACHE_DIRNAME = ".cache"
PROBE_CACHE_NAME = "probe_cache.json"
CACHE_ENV = "PLEXFIXER_CACHE_DIR"
DEBUG_ENV = "PLEXFIXER_DEBUG"
HOME_ENV = "PLEXFIXER_HOME"          # the Mac app's folder for reports, cache, config and fixes
JSON_PROGRESS_FLAG = "--json-progress"
TV_JOURNAL_NAME = "plex-fixer-tv-undo.jsonl"   # undo list of a plexfixer.tv run
COMMANDS = ("scan", "apply", "tidy", "undo", "history")

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_NO_FFPROBE = 3
EXIT_INTERRUPTED = 130

MIN_QUALITY_CHOICES = (360, 480, 576, 720)
KEEP_CHOICES = ("highest", "lowest", "smallest")
ID_TAG_CHOICES = ("none", "imdb", "tmdb")
ONLINE_SOURCE_CHOICES = ("auto", "tmdb", "free")
MAX_COLLECTION_MIN = 1000
MAX_WORKERS = 32
# Disc images cannot be read by ffprobe as one movie, so they are not probed.
_NOT_PROBED_EXTS = (".iso",)

FFPROBE_HELP = (
    "Plex Fixer needs the free program ffprobe (part of ffmpeg) to check how good each "
    "movie file really is.\n"
    "\n"
    "  Mac:      install Homebrew from https://brew.sh, then run:  brew install ffmpeg\n"
    "  Windows:  open PowerShell and run:  winget install Gyan.FFmpeg\n"
    "\n"
    "Then run Plex Fixer again. If ffmpeg is installed in an unusual place, add\n"
    "--ffprobe \"<path to ffprobe>\".\n"
    "You can also scan without checking the files by adding --no-probe (quality is then\n"
    "guessed from the file names only)."
)


class UsageError(Exception):
    """A problem with the arguments or paths (exit code 2). The message is plain English."""


class FfprobeMissing(Exception):
    """ffprobe could not be found (exit code 3)."""


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------

_MAIN_DESCRIPTION = """\
Plex Fixer looks through your Plex movie folder and writes a report:
  - duplicate copies of the same movie, and which copy is best to keep
  - very low quality, damaged, sample and junk files
  - a tidy folder layout with collection folders (X-Men/, Kung Fu Panda/ ...)
    and clean names like "Kung Fu Panda 3 (2016)"
  - movies that are missing artwork

It NEVER changes, moves or deletes anything in your movie folder. It only
reads, and writes the report somewhere else."""

_MAIN_EPILOG = """\
To start, run:
  python3 -m plexfixer scan "<your movie folder>"

For all the options of a scan:
  python3 -m plexfixer scan --help"""

_SCAN_DESCRIPTION = """\
Scan a movie folder and write a report. Nothing in the movie folder is changed.

The report (report.html, plan.json and duplicates.csv) goes into a new folder
inside "reports" in the Plex Fixer folder, and report.html opens in your web
browser when the scan is done."""

_SCAN_EPILOG = """\
Examples:
  python3 -m plexfixer scan "/Volumes/Media/Movies"
  python3 -m plexfixer scan "/Volumes/Media/Movies" --keep-1080p-with-4k
  python3 -m plexfixer scan "D:\\Movies" --no-probe

Exit codes: 0 done, 1 unexpected problem, 2 a folder or option is wrong,
3 ffprobe was not found, 130 stopped with Ctrl-C."""


# The last argument problem argparse found (for the --json-progress error event).
_PARSE_ERRORS: List[str] = []


class _Parser(argparse.ArgumentParser):
    """ArgumentParser whose error message also says where to find help."""

    def error(self, message: str) -> None:  # type: ignore[override]
        _PARSE_ERRORS.append(message)
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, "Problem: {}\nFor help, run:  python3 -m plexfixer {}--help\n".format(
            message, "scan " if self.prog.endswith(" scan") else ""))


def _workers(text: str) -> int:
    """--workers value: a whole number from 1 to MAX_WORKERS."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a whole number, for example 8") from None
    if not 1 <= value <= MAX_WORKERS:
        raise argparse.ArgumentTypeError("must be between 1 and {}".format(MAX_WORKERS))
    return value


def _positive_count(text: str) -> int:
    """--limit value: a whole number of 1 or more."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a whole number, for example 20") from None
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def _collection_min(text: str) -> int:
    """--collection-min value: a whole number from 1 to MAX_COLLECTION_MIN."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a whole number, for example 2") from None
    if not 1 <= value <= MAX_COLLECTION_MIN:
        raise argparse.ArgumentTypeError("must be between 1 and {}".format(MAX_COLLECTION_MIN))
    return value


_HOME_HELP = ("the Plex Fixer home folder: reports, the cache, config.local.json and fixes.json "
              "are kept there (default: the PLEXFIXER_HOME environment variable, else the Plex "
              "Fixer folder)")
_JSON_PROGRESS_HELP = ("for the Mac app: print progress as JSON lines on stdout (all other "
                       "text goes to stderr)")


def _add_app_options(command: argparse.ArgumentParser) -> None:
    """--home and --json-progress, accepted by every command (before or after it)."""
    command.add_argument("--home", metavar="DIR", default=argparse.SUPPRESS, help=_HOME_HELP)
    command.add_argument(JSON_PROGRESS_FLAG, dest="json_progress", action="store_true",
                         default=argparse.SUPPRESS, help=_JSON_PROGRESS_HELP)


def build_parser() -> argparse.ArgumentParser:
    """The command-line parser (``plexfixer --help`` and ``plexfixer scan --help``)."""
    parser = _Parser(prog="python3 -m plexfixer", description=_MAIN_DESCRIPTION,
                     epilog=_MAIN_EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version="Plex Fixer " + __version__)
    parser.add_argument("--home", metavar="DIR", default=None, help=_HOME_HELP)
    parser.add_argument(JSON_PROGRESS_FLAG, dest="json_progress", action="store_true",
                        default=False, help=_JSON_PROGRESS_HELP)
    commands = parser.add_subparsers(dest="command", title="commands", metavar="<command>",
                                     parser_class=_Parser)
    scan = commands.add_parser(
        "scan", help="scan a movie folder and write a report (nothing is changed)",
        description=_SCAN_DESCRIPTION, epilog=_SCAN_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    scan.add_argument("library", metavar="MOVIE_FOLDER",
                      help="your movie folder: the one that holds all the movie folders")
    scan.add_argument("--out", metavar="DIR",
                      help="where to put the report (default: a new dated folder inside "
                           "\"reports\" in the Plex Fixer folder). Must not be inside the "
                           "movie folder.")
    scan.add_argument("--no-probe", action="store_true",
                      help="do not check the video files with ffprobe; guess the quality from "
                           "the names only (faster, works without ffmpeg, less reliable)")
    scan.add_argument("--workers", type=_workers, default=Settings().workers, metavar="N",
                      help="how many files to check at the same time (default: %(default)s)")
    four_k = scan.add_mutually_exclusive_group()
    four_k.add_argument("--keep-1080p-with-4k", action="store_true",
                        help="when you have a 4K and a 1080p copy of a movie, plan to keep both "
                             "(Plex can then play the 1080p copy on phones and older TVs "
                             "without converting the 4K one)")
    four_k.add_argument("--4k-only", dest="four_k_only", action="store_true",
                        help="when you have a 4K and a 1080p copy of a movie, keep only the 4K "
                             "copy without asking. To make this your default, put "
                             "{\"four_k\": \"4k-only\"} in config.local.json in the Plex Fixer "
                             "folder (or \"keep-both\").")
    scan.add_argument("--min-quality", type=int, choices=MIN_QUALITY_CHOICES,
                      default=Settings().min_tier, metavar="{360,480,576,720}",
                      help="movies below this resolution are listed as very low quality "
                           "(default: %(default)s)")
    scan.add_argument("--ffprobe", metavar="PATH",
                      help="where ffprobe is, if Plex Fixer cannot find it by itself")
    scan.add_argument("--online", action="store_true",
                      help="look up movies that could not be identified on TMDB (needs free "
                           "API keys; see README.md)")
    scan.add_argument("--no-open", action="store_true",
                      help="do not open the report in the web browser at the end")
    scan.add_argument("--quiet", action="store_true",
                      help="print only problems and where the report is")
    fixes_arg = scan.add_mutually_exclusive_group()
    fixes_arg.add_argument("--fixes", metavar="FILE",
                           help="hand-made corrections (right names, repeats to remove, series "
                                "folders); default: fixes.json in the Plex Fixer folder if it is "
                                "there")
    fixes_arg.add_argument("--no-fixes", action="store_true",
                           help="ignore fixes.json")
    scan.add_argument("--cache-dir", metavar="DIR",
                      help="where to remember files that were already checked (default: "
                           "reports/.cache in the Plex Fixer folder)")
    scan.add_argument("--keep", choices=KEEP_CHOICES, default=Settings().keep_policy,
                      help="which copy of a duplicate movie to keep: highest = the best picture "
                           "(default); lowest = the lowest resolution that is still at least "
                           "--min-quality (saves space); smallest = the smallest file that is "
                           "still at least --min-quality")
    scan.add_argument("--no-quality-tags", action="store_true",
                      help="do not put the quality (\"[4K HDR]\", \"[1080p]\") at the end of the "
                           "tidy names")
    scan.add_argument("--id-tag", choices=ID_TAG_CHOICES, default=Settings().id_tag,
                      help="add the movie's IMDb or TMDB number to the tidy folder names, like "
                           "\"Alien (1979) {imdb-tt0078748}\", so Plex matches it exactly "
                           "(default: none)")
    scan.add_argument("--target", choices=TARGETS, default=Settings().target,
                      help="which media server the names are made for: plex (default), jellyfin, "
                           "emby, kodi, infuse or generic (plain tidy names, no ids)")
    scan.add_argument("--no-collections", action="store_true",
                      help="do not group series into collection folders (Harry Potter/...)")
    scan.add_argument("--collection-min", type=_collection_min, metavar="N",
                      default=Settings().collection_min_movies,
                      help="only make a collection folder when at least N different movies of "
                           "the series are kept (default: %(default)s)")
    scan.add_argument("--online-source", choices=ONLINE_SOURCE_CHOICES,
                      default=Settings().online_source,
                      help="with --online: auto = TMDB when you have API keys, else the free "
                           "lookup (default); tmdb = TMDB only; free = the free lookup, which "
                           "needs no keys")
    _add_app_options(scan)
    apply_p = commands.add_parser(
        "apply", help="stage 1: move safe duplicates, junk and sample files to the holding "
                      "folder (dry run unless --yes)",
        description=("Move the duplicate copies, junk files and sample clips that a report marked "
                     "as safe into the holding folder next to your movie folder. Nothing is "
                     "deleted, every move can be undone, and anything that changed since the "
                     "scan is left alone. Without --yes this only shows what would happen."))
    apply_p.add_argument("report", metavar="REPORT_FOLDER",
                         help="the report folder from a scan (the one with plan.json)")
    apply_p.add_argument("--yes", action="store_true", help="really move the files")
    apply_p.add_argument("--limit", type=_positive_count, metavar="N",
                         help="move at most N items (to try it on a few first)")
    apply_p.add_argument("--only", choices=("duplicate", "junk", "sample", "leftover"),
                         action="append",
                         help="only this kind of item (can be given more than once)")
    apply_p.add_argument("--no-subtitle-copy", dest="copy_subs", action="store_false",
                         help="do not copy a removed copy's extra subtitles next to the kept "
                              "copy; leave such copies alone instead")
    apply_p.add_argument("--exclude", metavar="FILE",
                         help="a JSON list of movie ids or paths from the plan to leave where "
                              "they are (they are listed as left alone)")
    _add_app_options(apply_p)
    tidy_p = commands.add_parser(
        "tidy", help="stage 2: give movie folders and files their tidy Plex names "
                     "(dry run unless --yes)",
        description=("Rename movie folders and files to the tidy names in a report "
                     "(\"Title (Year)/Title (Year).mkv\", artwork as poster.jpg ...), and group "
                     "series into collection folders. Nothing is deleted, every rename can be "
                     "undone, and movies Plex Fixer is not sure about keep their names. Scan "
                     "again first, so the report matches the folder. Without --yes this only "
                     "shows what would happen."))
    tidy_p.add_argument("report", metavar="REPORT_FOLDER",
                        help="the report folder from a fresh scan (the one with plan.json)")
    tidy_p.add_argument("--yes", action="store_true", help="really rename the files")
    tidy_p.add_argument("--limit", type=_positive_count, metavar="N",
                        help="tidy at most N movies (to try it on a few first)")
    tidy_p.add_argument("--leave-alone", metavar="FILE",
                        help="a JSON list (or {movie: why}) of movie ids from the plan whose "
                             "names must not change")
    _add_app_options(tidy_p)
    undo_p = commands.add_parser(
        "undo", help="put back everything one clean-up or tidy-up run changed (dry run unless "
                     "--yes)",
        description="Move everything from one clean-up run back to where it was.")
    undo_p.add_argument("run", metavar="RUN_FOLDER",
                        help="the dated folder inside the holding folder (it has the undo list)")
    undo_p.add_argument("--yes", action="store_true", help="really put the files back")
    undo_p.add_argument("--library", metavar="MOVIE_FOLDER",
                        help="the movie folder, if it is not where it was during the clean-up "
                             "(for example the drive now has a different name)")
    _add_app_options(undo_p)
    history_p = commands.add_parser(
        "history", help="list the earlier clean-up and tidy-up runs of a movie folder "
                        "(nothing is changed)",
        description=("List the clean-up, tidy-up, TV, artwork, TV split, intake and info-file "
                     "runs in the holding folder next to a "
                     "movie folder, newest first, and whether each one was undone. Nothing is "
                     "changed."))
    history_p.add_argument("library", metavar="MOVIE_FOLDER",
                           help="the movie (or TV) folder that was cleaned up or tidied")
    history_p.add_argument("--json", action="store_true",
                           help="print the list as one JSON array")
    _add_app_options(history_p)
    return parser


# ---------------------------------------------------------------------------
# Paths and safety checks
# ---------------------------------------------------------------------------

def _ignores_case() -> bool:
    """macOS and Windows disks normally treat "Movies" and "movies" as the same name."""
    return sys.platform == "darwin" or os.name == "nt"


def comparable_path(path: str) -> str:
    """A path in a form that can be compared: real path, normal case, NFC text.

    Symbolic links are resolved (os.path.realpath; a path that does not exist
    yet is resolved as far as it exists). On macOS and Windows the result is
    case-folded too.
    """
    real = os.path.realpath(os.path.abspath(os.path.expanduser(path)))
    real = unicodedata.normalize("NFC", os.path.normcase(real))
    if _ignores_case():
        real = real.casefold()
    return real


def is_same_or_inside(path: str, folder: str) -> bool:
    """True when `path` is `folder` itself or anything below it (see comparable_path)."""
    p, f = comparable_path(path), comparable_path(folder)
    if p == f:
        return True
    prefix = f if f.endswith(os.sep) else f + os.sep
    return p.startswith(prefix)


def resolve_library(path: str) -> str:
    """The movie folder as an absolute real path; UsageError when it is not a folder."""
    if not path or not path.strip():
        raise UsageError("No movie folder was given.")
    full = os.path.realpath(os.path.abspath(os.path.expanduser(path)))
    if not os.path.exists(full):
        raise UsageError("The movie folder was not found: {}\n"
                         "Check the spelling, and that the drive is connected.".format(path))
    if not os.path.isdir(full):
        raise UsageError("This is a file, not a folder: {}\n"
                         "Give the folder that holds your movie folders.".format(path))
    return full


def default_reports_dir() -> str:
    """<project>/reports"""
    return os.path.join(PROJECT_DIR, REPORTS_DIRNAME)


def resolve_home(explicit: Optional[str] = None,
                 environ: Optional[Dict[str, str]] = None) -> Optional[str]:
    """The Plex Fixer home folder (absolute), or None for the Plex Fixer folder itself.

    --home DIR wins, then the PLEXFIXER_HOME environment variable. The folder
    does not have to exist yet (the first report creates it).
    """
    env = os.environ if environ is None else environ
    if explicit is not None:
        if not explicit.strip():
            raise UsageError("--home needs a folder name.")
        chosen = explicit
    else:
        chosen = (env.get(HOME_ENV) or "").strip()
        if not chosen:
            return None
    path = os.path.abspath(os.path.expanduser(chosen))
    if os.path.exists(path) and not os.path.isdir(path):
        raise UsageError("The Plex Fixer home folder is a file, not a folder: {}".format(path))
    return path


def reports_dir_for(home: Optional[str]) -> str:
    """<home>/reports, or <project>/reports without a home folder."""
    return os.path.join(home, REPORTS_DIRNAME) if home else default_reports_dir()


def default_out_dir(now: datetime.datetime, reports_dir: Optional[str] = None) -> str:
    """<project>/reports/<YYYY-MM-DD_HH-MM-SS>, with _2, _3 ... if that folder exists."""
    base = os.path.join(reports_dir or default_reports_dir(), now.strftime("%Y-%m-%d_%H-%M-%S"))
    candidate, number = base, 2
    while os.path.exists(candidate):
        candidate = "{}_{}".format(base, number)
        number += 1
    return candidate


def resolve_out_dir(out_arg: Optional[str], library: str, now: datetime.datetime,
                    reports_dir: Optional[str] = None) -> str:
    """The report folder (absolute, not created yet). UsageError when it is not allowed."""
    if out_arg is not None and not out_arg.strip():
        raise UsageError("--out needs a folder name.")
    out = (os.path.abspath(os.path.expanduser(out_arg)) if out_arg
           else default_out_dir(now, reports_dir))
    if is_same_or_inside(out, library):
        raise UsageError(
            "The report folder would be inside the movie folder:\n  {}\n"
            "Plex Fixer never writes anything into the movie folder. Choose another place "
            "with --out.".format(out))
    if os.path.exists(out) and not os.path.isdir(out):
        raise UsageError("The report folder is a file, not a folder: {}".format(out))
    return out


def resolve_cache_dir(cache_arg: Optional[str], library: str,
                      environ: Optional[Dict[str, str]] = None,
                      reports_dir: Optional[str] = None) -> Tuple[Optional[str], Optional[str]]:
    """(cache folder or None, warning or None).

    --cache-dir wins, then PLEXFIXER_CACHE_DIR, then <reports_dir>/.cache
    (<project>/reports/.cache, or <home>/reports/.cache with a home folder).
    A cache folder chosen on purpose inside the movie folder is a UsageError;
    when only the default would land there, the cache is kept in memory.
    """
    env = os.environ if environ is None else environ
    chosen = cache_arg or env.get(CACHE_ENV) or None
    path = os.path.abspath(os.path.expanduser(chosen)) if chosen else \
        os.path.join(reports_dir or default_reports_dir(), CACHE_DIRNAME)
    if not is_same_or_inside(path, library):
        return path, None
    if chosen:
        raise UsageError("The cache folder would be inside the movie folder:\n  {}\n"
                         "Choose another place with --cache-dir.".format(path))
    return None, ("The Plex Fixer folder is inside the movie folder, so checked files are "
                  "not remembered between scans.")


def holding_dir_for(library: str, settings: Settings) -> str:
    """Where removed things would be moved later (never created in phase 1).

    Normally next to the movie folder: <parent>/_Plex Fixer Holding. When the
    movie folder is the top of a drive, inside it (the scan skips that name, but
    Plex does not: apply.check_locations refuses it, and apply.write_plexignore
    would keep Plex out of such a folder).
    """
    parent = os.path.dirname(library.rstrip(os.sep) or library)
    if not parent or parent == library or os.path.ismount(library):
        return os.path.join(library, settings.holding_dirname)
    return os.path.join(parent, settings.holding_dirname)


def make_out_dir(out_dir: str) -> None:
    """Create the report folder; UsageError when that is not possible."""
    try:
        os.makedirs(out_dir, exist_ok=True)
    except OSError as exc:
        raise UsageError("The report folder could not be created:\n  {}\n({})".format(
            out_dir, exc.strerror or exc)) from None
    if not os.access(out_dir, os.W_OK):
        raise UsageError("Plex Fixer cannot write into the report folder:\n  {}".format(out_dir))


FOUR_K_CHOICES = ("4k-only", "keep-both")
# Folder holding config.local.json for saved choices (tests point this at an empty folder).
CONFIG_DIR_ENV = "PLEXFIXER_CONFIG_DIR"


def saved_four_k_choice(project_dir: Optional[str] = None,
                        home: Optional[str] = None) -> Optional[str]:
    """The user's saved 4K choice from config.local.json ("four_k"), or None.

    The file is looked for in project_dir, else $PLEXFIXER_CONFIG_DIR, else the
    home folder, else the Plex Fixer folder. Accepts "4k-only" or "keep-both"
    (any case). A missing or unreadable file, or any other value, means "not
    decided" so the scan still works.
    """
    folder = project_dir or os.environ.get(CONFIG_DIR_ENV) or home or PROJECT_DIR
    path = os.path.join(folder, "config.local.json")
    try:
        with open(path, encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    value = data.get("four_k") if isinstance(data, dict) else None
    if isinstance(value, str) and value.strip().lower() in FOUR_K_CHOICES:
        return value.strip().lower()
    return None


def make_settings(args: argparse.Namespace, project_dir: Optional[str] = None,
                  home: Optional[str] = None) -> Settings:
    """Settings from the command-line options (everything else stays at its default).

    The 4K choice comes from --keep-1080p-with-4k / --4k-only, else from the saved
    "four_k" value in config.local.json, else it stays undecided. The Mac app's
    choices (--keep, --no-quality-tags, --id-tag, --no-collections,
    --collection-min, --online-source) only fill in Settings fields; what they do
    happens in decide / organize / the online lookup.
    """
    defaults = Settings()
    keep_both = bool(getattr(args, "keep_1080p_with_4k", False))
    four_k_only = bool(getattr(args, "four_k_only", False))
    if not keep_both and not four_k_only:
        saved = saved_four_k_choice(project_dir, home=home)
        keep_both = saved == "keep-both"
        four_k_only = saved == "4k-only"
    collection_min = getattr(args, "collection_min", None)
    return Settings(min_tier=int(args.min_quality), keep_1080p_with_4k=keep_both,
                    four_k_only=four_k_only, workers=int(args.workers),
                    keep_policy=getattr(args, "keep", None) or defaults.keep_policy,
                    quality_tags=not getattr(args, "no_quality_tags", False),
                    id_tag=getattr(args, "id_tag", None) or defaults.id_tag,
                    target=normalize_target(getattr(args, "target", None) or defaults.target),
                    use_collections=not getattr(args, "no_collections", False),
                    collection_min_movies=(int(collection_min) if collection_min is not None
                                           else defaults.collection_min_movies),
                    online_source=getattr(args, "online_source", None) or defaults.online_source)


def load_fixes_for(args: argparse.Namespace,
                   project_dir: Optional[str] = None) -> "fixes_mod.Fixes":
    """fixes.json for a scan: --fixes FILE, else the Plex Fixer folder's fixes.json.

    Raises UsageError for a broken file (nothing has been changed by then).
    """
    if getattr(args, "no_fixes", False):
        return fixes_mod.Fixes()
    path = getattr(args, "fixes", None) or fixes_mod.default_fixes_path(project_dir or PROJECT_DIR)
    try:
        return fixes_mod.load_fixes(path)
    except fixes_mod.FixesError as exc:
        raise UsageError(str(exc))


def local_timestamp(now: Optional[datetime.datetime] = None) -> str:
    """Local time as an ISO string with the UTC offset, e.g. 2026-11-07T17:56:03-05:00."""
    moment = (now or datetime.datetime.now()).astimezone()
    return moment.replace(microsecond=0).isoformat()


# ---------------------------------------------------------------------------
# Machine-readable progress for the Mac app (--json-progress)
# ---------------------------------------------------------------------------

PREVIEW_CAP = 5000                 # at most this many preview / skipped items in a "done" event
PROGRESS_INTERVAL_S = 0.1          # at most ~10 "progress" events a second for one phase


class NullEvents:
    """The events of a normal run: every one is dropped."""

    active = False

    def phase(self, phase: str, message: str) -> None:
        """A new step: scan, probe, identify, online, plan, report, apply, tidy, undo."""

    def progress(self, phase: str, done: int, total: Optional[int], message: str = "") -> None:
        """How far a step is (done of total)."""

    def log(self, level: str, message: str) -> None:
        """A line for the user; level is info, warning or error."""

    def done(self, command: Optional[str], exit_code: int, **fields: Any) -> None:
        """The command finished (exactly one done or error event per run)."""

    def error(self, command: Optional[str], exit_code: int, message: str, **fields: Any) -> None:
        """The command stopped (exactly one done or error event per run)."""


class JsonEvents(NullEvents):
    """--json-progress: one JSON object per line on `stream` (the real stdout), flushed.

    Writing never raises: when the reader went away (a closed pipe) the events
    stop and the command carries on, so a move is never cut off half-way.
    """

    active = True

    def __init__(self, stream: TextIO, clock: Callable[[], float] = time.monotonic):
        self.stream = stream
        self.clock = clock
        self.broken = False
        self.finished = False
        self._lock = threading.Lock()
        self._last: Dict[str, float] = {}

    def emit(self, record: Dict[str, Any]) -> None:
        line = json.dumps(record, ensure_ascii=True, separators=(",", ":"), default=str)
        with self._lock:
            if self.broken:
                return
            try:
                self.stream.write(line + "\n")
                self.stream.flush()
            except (OSError, ValueError):
                self.broken = True

    def phase(self, phase: str, message: str) -> None:
        self._last.pop(phase, None)
        self.emit({"event": "phase", "phase": phase, "message": message})

    def progress(self, phase: str, done: int, total: Optional[int], message: str = "") -> None:
        now = self.clock()
        final = total is not None and done >= total
        with self._lock:
            last = self._last.get(phase)
            if last is not None and not final and now - last < PROGRESS_INTERVAL_S:
                return
            self._last[phase] = now
        self.emit({"event": "progress", "phase": phase, "done": int(done),
                   "total": None if total is None else int(total), "message": message})

    def log(self, level: str, message: str) -> None:
        text = str(message).strip("\n")
        if text.strip():
            self.emit({"event": "log", "level": level, "message": text})

    def done(self, command: Optional[str], exit_code: int, **fields: Any) -> None:
        if not self.finished:
            self.finished = True
            record = {"event": "done", "command": command, "exit": int(exit_code)}
            record.update((k, v) for k, v in fields.items() if k not in record)
            self.emit(record)

    def error(self, command: Optional[str], exit_code: int, message: str, **fields: Any) -> None:
        if not self.finished:
            self.finished = True
            record = {"event": "error", "command": command, "exit": int(exit_code),
                      "message": message}
            record.update((k, v) for k, v in fields.items() if k not in record)
            self.emit(record)


# The events of the command that is running (JsonEvents only during a --json-progress run).
_EVENTS: NullEvents = NullEvents()


def events() -> NullEvents:
    """The events of the running command (a no-op NullEvents outside --json-progress)."""
    return _EVENTS


def _progress_fn(phase: str, message: str) -> Optional[Callable[[int, int], None]]:
    """A progress(done, total) callback that sends events, or None outside --json-progress."""
    if not _EVENTS.active:
        return None

    def report(done: int, total: int) -> None:
        _EVENTS.progress(phase, done, total, message)
    return report


def _out_line(text: str = "") -> None:
    """Output of apply / tidy / undo / history: a line on stdout (stderr while
    --json-progress is on), and a "log" event."""
    print(text, flush=True)
    _EVENTS.log("info", text)


# ---------------------------------------------------------------------------
# Progress output
# ---------------------------------------------------------------------------

_COUNTER_RE = re.compile(r"\b\d[\d,]* of \d[\d,]*\b")


class Progress:
    """Status output on stderr.

    On a terminal, `status()` keeps rewriting ONE line in place; in a pipe or
    a log file those in-between updates are dropped and only `phase()` lines
    are written. `quiet` drops both.
    """

    def __init__(self, stream: TextIO, quiet: bool = False, tty: Optional[bool] = None):
        self.stream = stream
        self.quiet = quiet
        self.tty = _isatty(stream) if tty is None else tty
        self._shown = 0
        self._last = 0.0

    def status(self, text: str, force: bool = False) -> None:
        """A passing status line (terminal only, at most ~10 updates a second)."""
        if self.quiet or not self.tty:
            return
        now = time.monotonic()
        if not force and now - self._last < 0.1:
            return
        self._last = now
        width = max(20, shutil.get_terminal_size((80, 24)).columns - 1)
        if len(text) > width:
            text = text[: width - 3] + "..."
        pad = " " * max(0, self._shown - len(text))
        self._write("\r" + text + pad)
        self._shown = len(text)

    def phase(self, text: str) -> None:
        """A line that stays (clears the status line first)."""
        if self.quiet:
            return
        self.clear()
        self._write(text + "\n")

    def clear(self) -> None:
        """Remove the status line, if one is showing."""
        if self._shown and self.tty:
            self._write("\r" + " " * self._shown + "\r")
        self._shown = 0

    def scan_message(self, text: str) -> None:
        """Progress callback for scan.scan_library: counters pass by, steps stay."""
        match = _COUNTER_RE.search(text)
        if match:
            self.status(text)
            if _EVENTS.active:
                done, total = (int(n.replace(",", "")) for n in match.group(0).split(" of "))
                label = text[:match.start()].strip() or "Reading the folders"
                _EVENTS.progress("scan", done, total, label)
        else:
            self.phase(text)
            _EVENTS.log("info", text)

    def _write(self, text: str) -> None:
        try:
            self.stream.write(text)
            self.stream.flush()
        except (OSError, ValueError):
            pass


def _isatty(stream: Any) -> bool:
    try:
        return bool(stream.isatty())
    except (AttributeError, OSError, ValueError):
        return False


def _say(text: str = "", quiet: bool = False) -> None:
    """Print a line of the summary on stdout (unless quiet)."""
    if not quiet:
        print(text, flush=True)
        _EVENTS.log("info", text)


def _warn(text: str) -> None:
    """A problem the user should see, even with --quiet."""
    print(text, file=sys.stderr, flush=True)
    _EVENTS.log("warning", text.strip("\n"))


def _note(progress: "Progress", text: str) -> None:
    """A "Note: ..." line that stays (and an info "log" event)."""
    progress.phase(text)
    _EVENTS.log("info", text)


def _fail(details: Dict[str, Any], text: str, message: Optional[str] = None,
          code: int = EXIT_USAGE) -> int:
    """The final problem of a command: printed on stderr; the --json-progress
    "error" event carries `message` (plain English). Returns code."""
    print(text, file=sys.stderr, flush=True)
    details["message"] = (message or text).strip()
    return code


# ---------------------------------------------------------------------------
# Probing
# ---------------------------------------------------------------------------

def find_ffprobe_or_fail(explicit: Optional[str]) -> str:
    """The ffprobe path, or FfprobeMissing (exit code 3) with install help."""
    found = probe_mod.find_ffprobe(explicit)
    if found:
        return found
    if explicit:
        raise FfprobeMissing("ffprobe was not found at: {}\n\n{}".format(explicit, FFPROBE_HELP))
    raise FfprobeMissing("ffprobe was not found.\n\n" + FFPROBE_HELP)


def should_probe(unit: MovieUnit) -> bool:
    """True when the unit's first video can be checked with ffprobe."""
    if not unit.videos:
        return False
    return not unit.videos[0].name.lower().endswith(_NOT_PROBED_EXTS)


def probe_jobs(units: Sequence[MovieUnit], fs: RealFS) -> Tuple[List[Tuple[str, int, float]], Dict[str, str]]:
    """(jobs for probe.probe_many, {unit id: absolute path}) for each unit's first video."""
    jobs: List[Tuple[str, int, float]] = []
    paths: Dict[str, str] = {}
    for unit in units:
        if not should_probe(unit):
            continue
        video = unit.videos[0]
        abs_path = fs.abspath(video.relpath)
        jobs.append((abs_path, video.size, video.mtime))
        paths[unit.id] = abs_path
    return jobs, paths


def run_probes(scan: ScanResult, fs: RealFS, ffprobe: str, settings: Settings,
               cache_dir: Optional[str], progress: Progress) -> Dict[str, Any]:
    """Probe every unit's first video and fill unit.probe. Returns numbers for the summary."""
    jobs, paths = probe_jobs(scan.units, fs)
    cache_path = os.path.join(cache_dir, PROBE_CACHE_NAME) if cache_dir else None
    cache = probe_mod.ProbeCache(cache_path)
    if cache.load_error:
        _note(progress, "Note: " + cache.load_error)
    cached = sum(1 for path, size, mtime in jobs if probe_mod.cache_key(path, size, mtime) in cache)
    total = len(jobs)
    _EVENTS.phase("probe", "Checking video files")
    progress.phase("Checking {:,} video files with ffprobe{}".format(
        total, " ({:,} remembered from an earlier scan)".format(cached) if cached else ""))

    def report_progress(done: int, count: int) -> None:
        percent = int(done * 100 / count) if count else 100
        progress.status("Checking video files: {:,} of {:,} ({}%)".format(done, count, percent),
                        force=done == count)
        _EVENTS.progress("probe", done, count, "Checking video files")

    started = time.monotonic()
    results = probe_mod.probe_many(jobs, ffprobe, workers=settings.workers,
                                   timeout_s=settings.probe_timeout_s, cache=cache,
                                   progress=report_progress)
    for unit in scan.units:
        abs_path = paths.get(unit.id)
        if abs_path is not None:
            unit.probe = results.get(abs_path)
    failed = sum(1 for info in results.values() if not info.ok)
    checked = "Checked {:,} video files in {}{}".format(
        total, _seconds(time.monotonic() - started),
        " ({:,} could not be read)".format(failed) if failed else "")
    progress.phase(checked)
    _EVENTS.log("info", checked)
    if cache.save_error:
        _note(progress, "Note: " + cache.save_error)
    return {"files": total, "from_cache": cached, "failed": failed,
            "seconds": round(time.monotonic() - started, 1)}


def _seconds(value: float) -> str:
    """12.3 -> "12 seconds", 75 -> "1 min 15 s"."""
    if value < 60:
        return "{:.0f} second{}".format(value, "" if round(value) == 1 else "s")
    return "{} min {} s".format(int(value // 60), int(value % 60))


# ---------------------------------------------------------------------------
# Online lookup (optional)
# ---------------------------------------------------------------------------

class _CountingLookup:
    """Wraps an online.Lookup to show how many movies were looked up so far."""

    def __init__(self, lookup: Any, progress: Progress, total: Optional[int] = None):
        self.lookup = lookup
        self.progress = progress
        self.count = 0
        self.total = total          # how many will be looked up, when known (for events)

    def identify(self, parsed: Any, duration_s: Optional[float] = None) -> Optional[dict]:
        self.count += 1
        if self.count == 1:
            _EVENTS.phase("online", "Looking up movies online")
        self.progress.status("Looking up movies online: {:,} so far".format(self.count), force=True)
        total = max(self.total, self.count) if self.total is not None else None
        _EVENTS.progress("online", self.count, total, "Looking up movies online")
        return self.lookup.identify(parsed, duration_s)


def online_candidates(units: Sequence[MovieUnit]) -> Optional[int]:
    """How many movies the online lookup will be asked about (None when unknown)."""
    wants = getattr(identify_mod, "_wants_online", None)
    best_name = getattr(identify_mod, "best_name", None)
    if wants is None:
        return None
    try:
        count = 0
        for unit in units:
            if not wants(identify_mod.identify_unit(unit)):
                continue
            if best_name is not None and best_name(unit)[0] is None:
                continue
            count += 1
        return count
    except Exception:  # only a progress estimate
        return None


FREE_LOOKUP_MISSING = ("The free online lookup is not part of this copy of Plex Fixer, so "
                       "movies are not looked up online.")


def _free_lookup(cache_dir: Optional[str], quiet: bool = False) -> Optional[Any]:
    """plexfixer.keyless.KeylessLookup (no API keys needed), or None (and why is printed)."""
    try:
        keyless = importlib.import_module(".keyless", __package__ or "plexfixer")
        lookup_class = getattr(keyless, "KeylessLookup")
    except Exception:  # missing, or not finished: the scan goes on without it
        if not quiet:
            _warn(FREE_LOOKUP_MISSING)
        return None
    try:
        return lookup_class(cache_dir=cache_dir)
    except Exception as exc:
        if not quiet:
            _warn("The free online lookup could not start ({}), so movies are not looked up "
                  "online.".format(exc))
        return None


def choose_online_lookup(cache_dir: Optional[str], progress: Progress, source: str = "auto",
                         config_dir: Optional[str] = None) -> Tuple[Optional[Any], Optional[str]]:
    """(lookup, "tmdb" | "free") for --online, or (None, None); the reason is printed.

    source "tmdb": TMDB with the keys in config.local.json (as before the Mac
    app); "free": plexfixer.keyless (no keys); "auto": TMDB when its key is
    there, else the free lookup.
    """
    from . import online  # imported only when --online is used
    folder = config_dir or PROJECT_DIR
    source = (source or "auto").strip().lower()
    if source == "free":
        free = _free_lookup(cache_dir)
        return (free, "free") if free is not None else (None, None)
    try:
        config = online.load_config(folder)
    except ValueError as exc:
        if source == "auto":
            free = _free_lookup(cache_dir, quiet=True)
            if free is not None:
                _warn("The API key file could not be used ({}), so the free online lookup is "
                      "used instead.".format(exc))
                return free, "free"
        _warn("Online lookup is off: {}".format(exc))
        return None, None
    missing = online.missing_keys(config)
    if "TMDB" in missing:
        if source == "auto":
            free = _free_lookup(cache_dir, quiet=True)
            if free is not None:
                _note(progress, "Note: no TMDB key was found, so the free online lookup is used "
                                "(it needs no keys).")
                return free, "free"
        _warn("Online lookup is off because the TMDB key is missing.\n\n" +
              online.missing_keys_message(missing, folder) + "\n")
        return None, None
    if missing:
        _note(progress, "Note: no fanart.tv key was found, so only TMDB is used.")
    try:
        return online.build_lookup(config, cache_dir=cache_dir), "tmdb"
    except ValueError as exc:  # MissingKeysError
        _warn("Online lookup is off: {}".format(exc))
        return None, None


def build_online_lookup(cache_dir: Optional[str], progress: Progress, source: str = "tmdb",
                        config_dir: Optional[str] = None) -> Optional[Any]:
    """An online lookup (see choose_online_lookup); None when there is none."""
    return choose_online_lookup(cache_dir, progress, source, config_dir)[0]


def online_problems(lookup: Any) -> List[str]:
    """Plain-English problems the online lookup ran into (each once, at most 5 + a count)."""
    lines: List[str] = []
    for attr in ("disabled_reason", "fanart_disabled_reason"):
        text = getattr(lookup, attr, None)
        if text and text not in lines:
            lines.append(text)
    errors = [e for e in getattr(lookup, "errors", []) if e not in lines]
    lines.extend(errors[:5])
    if len(errors) > 5:
        lines.append("... and {} more online problems".format(len(errors) - 5))
    return lines


# ---------------------------------------------------------------------------
# The scan command
# ---------------------------------------------------------------------------

def build_plan(scan: ScanResult, settings: Settings, holding_dir: str, created_at: str,
               online: Any = None, progress: Optional[Progress] = None,
               fixes: Optional["fixes_mod.Fixes"] = None) -> Plan:
    """identify -> fixes -> decide -> fixes -> organize -> needs_lookup, as a Plan.

    `fixes` (fixes.json) corrects identities and series names before the
    duplicate check, approves or adds repeat removals after it, and names
    folders that go to the holding folder. What it did goes into
    plan.summary["fixes"].
    """
    def step(phase: str, text: str) -> None:
        _EVENTS.phase(phase, text)
        if progress is not None:
            progress.phase(text)

    fixes = fixes or fixes_mod.Fixes()
    step("identify", "Working out which movie each copy is")
    identities = identify_mod.identify_units(scan.units, online=online)
    if not fixes.empty:
        identities = fixes_mod.apply_to_identities(fixes, scan.units, identities)
    step("plan", "Looking for duplicates and quality problems")
    groups, flags = decide_mod.decide(scan.units, identities, settings)
    if not fixes.empty:
        groups = fixes_mod.apply_to_groups(fixes, scan.units, identities, groups)
    step("plan", "Planning the tidy folder layout")
    misses: List[str] = []
    layout, operations, collections = organize_mod.plan_layout(
        scan, identities, groups, flags, settings, extra_holds=fixes_mod.holding_paths(fixes),
        misses=misses)
    fixes.not_found.extend("to holding: " + m for m in misses)
    lookup_ids = identify_mod.needs_lookup(scan.units, identities)
    plan = Plan(root=scan.root, created_at=created_at, settings=settings, holding_dir=holding_dir,
                scan=scan, identities=identities, groups=groups, quality_flags=flags,
                layout=layout, operations=operations, collections=collections,
                needs_lookup=lookup_ids)
    if not fixes.empty:
        plan.summary["fixes"] = fixes.summary()
    return plan


def build_summary(plan: Plan, extra: Dict[str, Any]) -> Dict[str, Any]:
    """plan.summary: the report's card numbers plus how this scan ran."""
    summary = dict(report_mod.summarize(plan))
    summary.update({
        "version": __version__,
        "units": len(plan.scan.units),
        "total_files": plan.scan.total_files,
        "total_bytes": plan.scan.total_bytes,
        "partial_downloads": len(plan.scan.partial_downloads),
        "skipped_dirs": len(plan.scan.skipped_dirs),
        "scan_errors": len(plan.scan.errors),
        "operations": len(plan.operations),
    })
    summary.update(extra)
    return summary


def print_summary(plan: Plan, paths: Dict[str, str], probed: bool, quiet: bool) -> None:
    """The short plain-English summary at the end of a scan."""
    s = plan.summary
    size = report_mod.format_size
    free = s.get("free_auto_bytes", 0) + s.get("free_review_bytes", 0)
    _say("", quiet)
    _say("Done. Nothing in your movie folder was changed. This is a preview.", quiet)
    _say("", quiet)
    rows = [
        ("Movie copies found", "{:,}".format(s.get("units", 0))),
        ("Duplicate movies", "{:,}{}".format(
            s.get("duplicate_groups", 0),
            " (and {:,} that may be duplicates)".format(s["possible_groups"])
            if s.get("possible_groups") else "")),
        ("Space you could free", "{} ({} safe, {} needs a look)".format(
            size(free), size(s.get("free_auto_bytes", 0)), size(s.get("free_review_bytes", 0)))),
        ("Very low quality or unreadable", "{:,}".format(s.get("low_quality_movies", 0))),
        ("Junk and sample files", "{:,}".format(s.get("cleanup_files", 0))),
        ("Movie folders to tidy", "{:,}".format(s.get("folders_to_tidy", 0))),
        ("Collection folders", "{:,}".format(s.get("collections", 0))),
        ("Movies missing artwork", "{:,}".format(s.get("missing_art_movies", 0))),
        ("Need an online lookup", "{:,}".format(s.get("needs_lookup", 0))),
    ]
    width = max(len(label) for label, _ in rows)
    for label, value in rows:
        _say("  {}  {}".format((label + ":").ljust(width + 1), value), quiet)
    if not probed:
        _say("", quiet)
        _say("The video files were not checked (--no-probe), so quality is a guess from the "
             "names.", quiet)
    if plan.scan.errors:
        _warn("{:,} folders could not be read; they are listed in the report.".format(
            len(plan.scan.errors)))
    _say("", quiet)
    print("Report: {}".format(paths["html"]), flush=True)


def open_report(path: str) -> bool:
    """Open report.html in the default web browser. False when that did not work."""
    try:
        return bool(webbrowser.open(pathlib.Path(path).resolve().as_uri()))
    except Exception:  # no browser, odd platform: the path is printed anyway
        return False


def run_scan(args: argparse.Namespace, details: Optional[Dict[str, Any]] = None) -> int:
    """The scan command. Raises UsageError / FfprobeMissing / KeyboardInterrupt.

    Every check runs before anything is created. The report folder is the
    only thing created; if the scan then fails or is stopped while that new
    folder is still empty, it is removed again. `details` (when given) gets
    what the --json-progress "done" event reports.
    """
    details = {} if details is None else details
    now = datetime.datetime.now()
    home = resolve_home(getattr(args, "home", None))
    reports_dir = reports_dir_for(home)
    settings = make_settings(args, home=home)
    library = resolve_library(args.library)
    out_dir = resolve_out_dir(args.out, library, now, reports_dir=reports_dir)
    cache_dir, cache_note = resolve_cache_dir(args.cache_dir, library, reports_dir=reports_dir)
    ffprobe = None if args.no_probe else find_ffprobe_or_fail(args.ffprobe)
    load_fixes_for(args, home)      # a broken fixes.json stops here, before the long scan
    created = not os.path.exists(out_dir)
    make_out_dir(out_dir)
    code = EXIT_ERROR
    try:
        code = _scan_and_report(args, settings, library, out_dir, cache_dir, cache_note, ffprobe,
                                now, home=home, details=details)
    finally:
        if code != EXIT_OK and created:
            _remove_if_empty(out_dir)
    return code


def _remove_if_empty(folder: str) -> None:
    """Remove a folder Plex Fixer made for the report when nothing was written into it."""
    try:
        os.rmdir(folder)            # only ever removes an EMPTY folder
    except OSError:
        pass


def _scan_and_report(args: argparse.Namespace, settings: Settings, library: str, out_dir: str,
                     cache_dir: Optional[str], cache_note: Optional[str], ffprobe: Optional[str],
                     now: datetime.datetime, home: Optional[str] = None,
                     details: Optional[Dict[str, Any]] = None) -> int:
    """Scan, probe, plan, write the report and print the summary. Returns the exit code."""
    details = {} if details is None else details
    progress = Progress(sys.stderr, quiet=args.quiet)
    if cache_note:
        _note(progress, "Note: " + cache_note)
    progress.phase("Plex Fixer {}: scanning {} (read-only)".format(__version__, library))

    lookup, online_source = (choose_online_lookup(cache_dir, progress, settings.online_source,
                                                  home)
                             if args.online else (None, None))
    timings: Dict[str, float] = {}
    started = time.monotonic()
    fs = RealFS(library)
    _EVENTS.phase("scan", "Reading the folders")
    scan = scan_mod.scan_library(fs, settings, progress=progress.scan_message)
    timings["scan_s"] = round(time.monotonic() - started, 1)

    probe_numbers: Dict[str, Any] = {"files": 0, "from_cache": 0, "failed": 0, "seconds": 0.0}
    if ffprobe:
        probe_numbers = run_probes(scan, fs, ffprobe, settings, cache_dir, progress)
    else:
        progress.phase("Not checking the video files (--no-probe)")
        _EVENTS.log("info", "Not checking the video files (--no-probe)")

    counting = None
    if lookup is not None:
        total = online_candidates(scan.units) if _EVENTS.active else None
        counting = _CountingLookup(lookup, progress, total)
    fixes = load_fixes_for(args, home)
    started = time.monotonic()
    plan = build_plan(scan, settings, holding_dir_for(library, settings), local_timestamp(now),
                      online=counting, progress=progress, fixes=fixes)
    timings["plan_s"] = round(time.monotonic() - started, 1)
    if lookup is not None:
        looked_up = "Looked up {:,} movies online".format(counting.count)
        progress.phase(looked_up)
        _EVENTS.log("info", looked_up)
        for line in online_problems(lookup):
            _warn("Online lookup: " + line)

    fixes_summary = plan.summary.get("fixes")
    extra: Dict[str, Any] = {
        "probed": bool(ffprobe),
        "ffprobe": ffprobe,
        "probe": probe_numbers,
        "online": lookup is not None,
        "online_lookups": counting.count if counting else 0,
        "timings": timings,
        "report_dir": out_dir,
    }
    if lookup is not None:
        extra["online_source"] = online_source      # which lookup was used: "tmdb" or "free"
    plan.summary = build_summary(plan, extra)
    if fixes_summary:
        plan.summary["fixes"] = fixes_summary
        if fixes_summary.get("not_found"):
            _warn("{} fixes in {} matched no movie (listed in plan.json)".format(
                len(fixes_summary["not_found"]), fixes_summary.get("file")))
    _EVENTS.phase("report", "Writing the report")
    progress.phase("Writing the report")
    try:
        paths = report_mod.write_report(plan, out_dir)
    except (OSError, ValueError) as exc:
        progress.clear()
        print("The report could not be written to {}:\n  {}".format(out_dir, exc),
              file=sys.stderr, flush=True)
        details["message"] = "The report could not be written to {} ({}).".format(out_dir, exc)
        return EXIT_ERROR
    progress.clear()
    print_summary(plan, paths, probed=bool(ffprobe), quiet=args.quiet)
    if not args.no_open and not open_report(paths["html"]):
        _say("Open the report by double-clicking report.html in that folder.", args.quiet)
    details.update(report_dir=out_dir, plan=paths.get("json"), report=paths.get("html"),
                   csv=paths.get("csv"), summary=plan.summary)
    details["finished"] = True
    return EXIT_OK


def _safe_streams() -> None:
    """Never crash on a movie name the console cannot show (Windows code pages)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(errors="replace")
            except (ValueError, OSError):
                pass


def run_apply_command(args: argparse.Namespace, details: Optional[Dict[str, Any]] = None) -> int:
    """`apply`, `tidy` and `undo`: the only commands that change the movie folder.

    `details` (when given) gets what the --json-progress "done" event reports.
    """
    from . import apply as apply_mod
    from . import tidy as tidy_mod
    details = {} if details is None else details
    doing = {"apply": "clean-up", "tidy": "tidy-up"}.get(args.command, "undo")
    json_mode = _EVENTS.active
    out = _out_line if json_mode else print
    try:
        # --home is accepted but not needed here: these commands keep no files in it.
        if args.command == "tidy":
            _EVENTS.phase("tidy", "Checking the movies against the drive")
            return tidy_mod.tidy_plan(args.report, yes=args.yes, limit=args.limit,
                                      leave_alone=args.leave_alone, out=out, details=details,
                                      progress=_progress_fn("tidy", "Giving movies their tidy "
                                                                    "names"))
        if args.command == "undo" and tidy_mod.is_tidy_run(args.run):
            _EVENTS.phase("undo", "Checking the undo list")
            return tidy_mod.undo_tidy(args.run, yes=args.yes, library=args.library, out=out,
                                      details=details,
                                      progress=_progress_fn("undo", "Putting the old names back"))
        if args.command == "apply":
            cats = tuple(dict.fromkeys(args.only)) if args.only else apply_mod.STAGE1_CATEGORIES
            _EVENTS.phase("apply", "Checking the items against the drive")
            return apply_mod.apply_plan(args.report, yes=args.yes, categories=cats,
                                        limit=args.limit,
                                        copy_subs=getattr(args, "copy_subs", True),
                                        exclude=getattr(args, "exclude", None), out=out,
                                        details=details,
                                        progress=_progress_fn("apply", "Moving items to the "
                                                                       "holding folder"))
        other = _other_run_kind(args.run)
        if other is not None:
            return _undo_other_kind(other, args, json_mode, details)
        _EVENTS.phase("undo", "Checking the undo list")
        return apply_mod.undo_run(args.run, yes=args.yes, library=args.library, out=out,
                                  details=details,
                                  progress=_progress_fn("undo", "Putting items back"))
    except UsageError as exc:
        return _fail(details, "Problem: {}".format(exc), str(exc))
    except apply_mod.ApplyError as exc:
        return _fail(details, "Problem: {}".format(exc), str(exc))
    except KeyboardInterrupt:
        return _fail(details, "\nStopped before any (more) files were moved. Anything moved so "
                              "far is on the undo list.", code=EXIT_INTERRUPTED)
    except Exception as exc:  # a plain message instead of a wall of text
        code = _fail(details, "\nThe {} stopped because of an error: {}: {}\nAnything moved so "
                              "far is on the undo list in the holding folder.".format(
                                  doing, type(exc).__name__, exc), code=EXIT_ERROR)
        if os.environ.get(DEBUG_ENV):
            traceback.print_exc()
        return code


# `plexfixer undo` of a run that another part of Plex Fixer made: the module that made it
# puts it back (kind -> module). Clean-up and tidy-up runs are undone above.
_UNDO_MODULES = {"tv": "plexfixer.tv", "artwork": "plexfixer.artwork",
                 "split": "plexfixer.split", "intake": "plexfixer.intake",
                 "nfo": "plexfixer.nfo_write"}


def _other_run_kind(run: str) -> Optional[str]:
    """The kind of run ("tv", "artwork", "split", "intake", "nfo") whose undo list is in the
    run folder `run` (or is `run` itself), when it is not a clean-up run; else None."""
    if os.path.isfile(run):
        name = os.path.basename(run)
        return next((kind for kind, journal, _ in _RUN_KINDS
                     if journal == name and kind in _UNDO_MODULES), None)
    if not os.path.isdir(run):
        return None
    if os.path.isfile(os.path.join(run, "plex-fixer-undo.jsonl")):
        return None                                   # a clean-up run: undone here
    return next((kind for kind, journal, _ in _RUN_KINDS
                 if kind in _UNDO_MODULES and os.path.isfile(os.path.join(run, journal))), None)


def _undo_other_kind(kind: str, args: argparse.Namespace, json_mode: bool,
                     details: Dict[str, Any]) -> int:
    """Undo a TV / artwork / TV split / intake / info files run with the module that made it.

    With --json-progress only the command to use is given (the Mac app runs that module
    itself, and two "done" events on one line of output would confuse it)."""
    module = _UNDO_MODULES[kind]
    library = getattr(args, "library", None) if kind == "tv" else None
    argv = ["undo", args.run] + (["--library", library] if library else []) \
        + (["--yes"] if args.yes else [])
    if json_mode:
        what = _RUN_LABELS.get(kind, kind)
        line = 'python3 -m {} undo "{}"{}{}'.format(
            module, args.run, ' --library "{}"'.format(library) if library else "",
            " --yes" if args.yes else "")
        raise UsageError("This folder is from {} {} run. Undo it with:\n  {}".format(
            "an" if what[:1] in "aeiou" else "a", what, line))
    code = importlib.import_module("plexfixer.tv.cli" if kind == "tv" else module).main(argv)
    details["finished"] = True
    return int(code or 0)


# ---------------------------------------------------------------------------
# The history command: earlier runs in a movie folder's holding folder
# ---------------------------------------------------------------------------

_STAMP_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_(\d{2})-(\d{2})-(\d{2})")
_RUN_COPY_RE = re.compile(r" \((\d+)\)$")
_FOLDER_ACTIONS = ("mkdir", "rmdir", "rmdir_if_empty")
_TIDY_FOLDER_ACTIONS = ("mkdir", "rmdir", "make_folder", "remove_folder_if_empty")


def _folder_name_key(path: str) -> str:
    """A folder's own name, comparable (any separator, case, accent spelling)."""
    name = re.split(r"[\\/]", str(path or "").rstrip("/\\"))[-1]
    return unicodedata.normalize("NFC", name).casefold()


def _stamp_of(run_dir: str) -> str:
    """"2026-11-09T12:38:00" from a run folder named "2026-11-09_12-38-00 tidy" ("" if not)."""
    m = _STAMP_RE.match(os.path.basename(run_dir))
    return "{}T{}:{}:{}".format(*m.groups()) if m else ""


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _undo_state(items: int, put_back: int, unfinished: int = 0) -> Dict[str, Any]:
    """"undone" / "undone_items" / "nothing_to_undo" for a run's history entry.

    A run that changed nothing (no item, and no step left half-way that undo would
    have to check on the drive) has nothing to undo: it reads as undone, so it never
    stands in the way of undoing the runs before it (newest first)."""
    empty = items == 0 and unfinished == 0
    return {"undone": empty or (items > 0 and put_back >= items), "undone_items": put_back,
            "nothing_to_undo": empty}


def _cleanup_run(run_dir: str, journal_path: str) -> Dict[str, Any]:
    from . import apply as apply_mod
    journal = apply_mod.read_journal(journal_path)
    items = [r for r in journal.moves if r.get("action") != "copy" and not r.get("pending")]
    copies = [r for r in journal.moves if r.get("action") == "copy" and not r.get("pending")]
    put_back = sum(1 for r in items if r.get("i") in journal.undone)
    # a move whose "move" line is missing (the run was cut off) may still have happened
    unfinished = sum(1 for r in journal.moves if r.get("pending")
                     and r.get("i") not in journal.undone) + len(copies)
    return dict({"created_at": journal.header.get("created_at") or "",
                 "library": journal.header.get("library") or "",
                 "plan": journal.header.get("plan") or "",
                 "items": len(items), "bytes": sum(_int(r.get("size")) for r in items),
                 "subtitle_copies": len(copies)},
                **_undo_state(len(items), put_back, unfinished))


def _tidy_run(run_dir: str, journal_path: str) -> Dict[str, Any]:
    from . import tidy as tidy_mod
    journal = tidy_mod.read_tidy_journal(journal_path)
    done = [(i, e) for i, e in journal.entries.items() if i in journal.done]
    # A rename that only changes a movie folder's capitals is two "dirmove" steps (a file's
    # first step is "move_tmp"). When no file of that movie is renamed, the folder's second
    # step stands for the whole rename, so the run is not shown as empty.
    file_units = {e.get("unit") for e in journal.entries.values() if e.get("action") == "move"}

    def counts(e: Dict[str, Any]) -> bool:
        return e.get("action") in ("move", "park") or (
            e.get("action") == "dirmove" and e.get("case_step") == 2
            and e.get("unit") not in file_units)
    renamed = [e for i, e in done if counts(e) and e.get("action") != "park"]
    parked = [e for i, e in done if e.get("action") == "park"]
    # every rename / park undo must deal with (it checks the drive for unfinished ones)
    relevant = {i for i, e in journal.entries.items()
                if counts(e) and i not in journal.abandoned}
    put_back = len(relevant & journal.undone)
    # a first step (move_tmp, or a capitals rename's first dirmove) the run was cut off
    # after still needs undo to look at the drive
    outstanding = [i for i, e in journal.entries.items()
                   if i not in journal.abandoned and i not in journal.undone
                   and e.get("action") not in _TIDY_FOLDER_ACTIONS]
    empty = not relevant and not outstanding
    return {"created_at": journal.header.get("created_at") or "",
            "library": journal.header.get("library") or "",
            "plan": journal.header.get("plan") or "",
            "items": len(renamed) + len(parked), "bytes": sum(_int(e.get("size")) for e in parked),
            "undone": empty or (bool(relevant) and put_back == len(relevant)),
            "undone_items": put_back, "nothing_to_undo": empty,
            "movies": len({e.get("unit") for e in renamed}), "renamed": len(renamed),
            "parked": len(parked)}


def _tv_run(run_dir: str, journal_path: str) -> Dict[str, Any]:
    """A plexfixer.tv run, read generically: header, intent / move / done / abandoned /
    undone lines with an entry number "i"."""
    header: Dict[str, Any] = {}
    intents: Dict[int, Dict[str, Any]] = {}
    finished: Dict[int, Dict[str, Any]] = {}
    abandoned, undone = set(), set()
    with open(journal_path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            kind = rec.get("type")
            if kind == "header":
                header = header or rec
                continue
            i = rec.get("i")
            if not isinstance(i, int) or isinstance(i, bool):
                continue
            if kind == "intent":
                intents.setdefault(i, rec)
            elif kind in ("move", "done"):
                finished.setdefault(i, dict(intents.get(i, {}), **rec))
            elif kind == "abandoned":
                abandoned.add(i)
            elif kind == "undone":
                undone.add(i)
    items = {}
    for i, rec in finished.items():
        merged = dict(intents.get(i, {}), **rec)
        if i in abandoned or (merged.get("action") or merged.get("op")) in _FOLDER_ACTIONS:
            continue
        items[i] = merged
    held = [r for r in items.values()
            if (r.get("action") or r.get("op")) in ("to_holding", "park") or r.get("hold_rel")]
    size = header.get("bytes")
    put_back = len(set(items) & undone)
    unfinished = sum(1 for i, r in intents.items()
                     if i not in finished and i not in abandoned and i not in undone
                     and (r.get("action") or r.get("op")) not in _FOLDER_ACTIONS)
    return dict({"created_at": header.get("created_at") or "",
                 "library": header.get("library") or header.get("root") or "",
                 "plan": header.get("plan") or "",
                 "items": len(items),
                 "bytes": _int(size) if _int(size) else sum(_int(r.get("size",
                                                                         r.get("size_bytes")))
                                                              for r in held)},
                **_undo_state(len(items), put_back, unfinished))


def _artwork_run(run_dir: str, journal_path: str) -> Dict[str, Any]:
    """A plexfixer.artwork run: header, intent / created / abandoned / undone lines."""
    header: Dict[str, Any] = {}
    created: Dict[int, Dict[str, Any]] = {}
    intents: Dict[int, Dict[str, Any]] = {}
    abandoned, undone = set(), set()
    with open(journal_path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            kind = rec.get("type")
            if kind == "header":
                header = header or rec
                continue
            i = rec.get("i")
            if not isinstance(i, int) or isinstance(i, bool):
                continue
            if kind == "intent":
                intents.setdefault(i, rec)
            elif kind == "created":
                created.setdefault(i, dict(intents.get(i, {}), **rec))
            elif kind == "abandoned":
                abandoned.add(i)
            elif kind == "undone":
                undone.add(i)
    items = {i: r for i, r in created.items() if i not in abandoned}
    put_back = len(set(items) & undone)
    unfinished = sum(1 for i in intents
                     if i not in created and i not in abandoned and i not in undone)
    return dict({"created_at": header.get("created_at") or "",
                 "library": header.get("library") or header.get("root") or "",
                 "plan": header.get("plan") or "",
                 "items": len(items),
                 "bytes": sum(_int(r.get("size")) for r in items.values())},
                **_undo_state(len(items), put_back, unfinished))


def _split_run(run_dir: str, journal_path: str) -> Dict[str, Any]:
    """A plexfixer.split run (TV shows moved out of a movie folder): header, then
    mkdir / intent / move / abandoned / undo-intent / undone / rmdir lines.

    Like split's own undo, every intent that was not abandoned counts (a move whose
    "move" line is missing may still have happened, undo checks the drive)."""
    from . import split as split_mod
    header, records = split_mod.read_journal(journal_path)
    intents: Dict[int, Dict[str, Any]] = {}
    moved: Dict[int, Dict[str, Any]] = {}
    abandoned, undone, rolled_back = set(), set(), set()
    for rec in records:
        i = rec.get("i")
        if not isinstance(i, int) or isinstance(i, bool):
            continue
        kind = rec.get("type")
        if kind == "intent":
            intents.setdefault(i, rec)
        elif kind == "move":
            moved.setdefault(i, rec)
        elif kind == "abandoned":
            abandoned.add(i)
        elif kind == "undo-intent" and rec.get("note") == "rollback":
            rolled_back.add(i)
        elif kind == "undone":
            undone.add(i)
    # A move put straight back during the run (its item could not move whole) is
    # not part of what the run changed, so it neither counts nor makes it "partly undone".
    skip = abandoned | (rolled_back & undone)
    items = {i: dict(intents.get(i, {}), **moved.get(i, {}))
             for i in set(intents) | set(moved) if i not in skip}
    put_back = len(set(items) & undone)
    return {"created_at": header.get("created_at") or "",
            "library": header.get("root") or "",
            "plan": header.get("plan") or "",
            "tv_dest": header.get("tv_dest") or "",
            "items": len(items),
            "shows": len({r.get("item") or r.get("src") for r in items.values()}),
            "bytes": sum(_int(r.get("size")) for r in items.values()),
            **_undo_state(len(items), put_back)}


def _intake_run(run_dir: str, journal_path: str) -> Dict[str, Any]:
    """A plexfixer.intake run (new downloads added to the library), read by format only:
    a header line ("kind": "intake", "inbox", "library"), then intent lines with an
    "action" (mkdir / move / rmdir; a move has src, dst and size), done / abandoned /
    undone lines with the entry number "i". Only file moves count as items."""
    header: Dict[str, Any] = {}
    intents: Dict[int, Dict[str, Any]] = {}
    done, abandoned, undone = set(), set(), set()
    with open(journal_path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            kind = rec.get("type")
            if kind == "header":
                header = header or rec
                continue
            i = rec.get("i")
            if not isinstance(i, int) or isinstance(i, bool):
                continue
            if kind == "intent":
                intents.setdefault(i, rec)
            elif kind == "done":
                done.add(i)
            elif kind == "abandoned":
                abandoned.add(i)
            elif kind == "undone":
                undone.add(i)
    items = {i: r for i, r in intents.items()
             if i in done and i not in abandoned and (r.get("action") or "move") == "move"
             and r.get("src") and r.get("dst")}
    put_back = len(set(items) & undone)
    # a step without its "done" line (the run was cut off) may still have happened
    unfinished = sum(1 for i, r in intents.items()
                     if i not in done and i not in abandoned and i not in undone
                     and (r.get("action") or "move") not in _FOLDER_ACTIONS)
    return dict({"created_at": header.get("created_at") or "",
                 "library": header.get("library") or "",
                 "plan": header.get("plan") or "",
                 "inbox": header.get("inbox") or "",
                 "items": len(items),
                 "movies": len({r.get("item") or r.get("dst") for r in items.values()}),
                 "bytes": sum(_int(r.get("size")) for r in items.values())},
                **_undo_state(len(items), put_back, unfinished))


def _nfo_run(run_dir: str, journal_path: str) -> Dict[str, Any]:
    """A plexfixer.nfo_write run (.nfo info files written): the same lines as an artwork
    run (header, intent / created / abandoned / undone, each created file with "path",
    "size" and "sha256")."""
    entry = _artwork_run(run_dir, journal_path)
    entry["files"] = entry.get("items", 0)
    return entry


_RUN_KINDS = (("cleanup", "plex-fixer-undo.jsonl", _cleanup_run),
              ("tidy", "plex-fixer-tidy-undo.jsonl", _tidy_run),
              ("tv", TV_JOURNAL_NAME, _tv_run),
              ("artwork", "plex-fixer-artwork-undo.jsonl", _artwork_run),
              ("split", "plex-fixer-split-undo.jsonl", _split_run),
              ("intake", "plex-fixer-intake-undo.jsonl", _intake_run),
              ("nfo", "plex-fixer-nfo-undo.jsonl", _nfo_run))

# What `history` calls each kind of run (the Mac app has its own titles).
_RUN_LABELS = {"cleanup": "clean-up", "tidy": "tidy-up", "tv": "TV shows", "artwork": "artwork",
               "split": "TV split", "intake": "intake", "nfo": "info files"}


def collect_runs(holding: str, library: Optional[str] = None) -> List[Dict[str, Any]]:
    """The runs in a holding folder, newest first (only `library`'s runs when given).

    Each: {"run_dir", "kind": "cleanup" | "tidy" | "tv" | "artwork" | "split" | "intake"
    | "nfo", "created_at", "items",
    "bytes", "undone", "journal", ...}. "undone" is True when undo already put
    back every item the run moved (undo notes each one in the undo list);
    "undone_items" says how many it put back so far. A run that changed nothing
    has "nothing_to_undo": True and reads as undone. Runs of other movie
    folders sharing the holding folder are left out (compared by folder name,
    which also works after the drive was renamed).
    """
    try:
        names = sorted(os.listdir(holding))
    except OSError:
        return []
    wanted = _folder_name_key(library) if library else ""
    runs: List[Dict[str, Any]] = []
    for name in names:
        run_dir = os.path.join(holding, name)
        if os.path.islink(run_dir) or not os.path.isdir(run_dir):
            continue
        for kind, journal_name, describe in _RUN_KINDS:
            journal = os.path.join(run_dir, journal_name)
            if not os.path.isfile(journal):
                continue
            entry: Dict[str, Any] = {"run_dir": run_dir, "kind": kind, "created_at": "",
                                     "items": 0, "bytes": 0, "undone": False,
                                     "journal": journal, "name": name}
            try:
                entry.update(describe(run_dir, journal))
            except Exception as exc:  # noqa: BLE001 - a damaged list is shown, not hidden
                entry["problem"] = "the undo list could not be read ({})".format(exc)
            entry["created_at"] = entry.get("created_at") or _stamp_of(run_dir)
            if wanted and entry.get("library") and _folder_name_key(entry["library"]) != wanted:
                break                               # another movie folder's run
            runs.append(entry)
            break

    def order(entry: Dict[str, Any]) -> Tuple[str, int, str]:
        m = _RUN_COPY_RE.search(entry["name"])
        return (str(entry.get("created_at") or "")[:19], int(m.group(1)) if m else 1,
                entry["name"])
    runs.sort(key=order, reverse=True)
    return runs


def print_history(library: str, holding: str, runs: Sequence[Dict[str, Any]]) -> None:
    from .apply import human_size
    _out_line("Plex Fixer - earlier runs for {}".format(library))
    _out_line("Holding folder: {}".format(holding))
    _out_line("")
    if not runs:
        _out_line("No earlier runs (clean-up, tidy-up, TV, artwork, TV split, intake or "
                  "info files) were found there.")
        return
    labels = _RUN_LABELS
    for run in runs:
        when = str(run.get("created_at") or "?")[:16].replace("T", " ")
        what = "{:,} items".format(run.get("items", 0))
        if run.get("bytes"):
            what += " ({})".format(human_size(int(run["bytes"])))
        state = "nothing to undo" if run.get("nothing_to_undo") else \
            "put back" if run.get("undone") else (
            "partly put back" if run.get("undone_items") else "not undone")
        line = "  {}  {:<10} {:<22} {:<16} {}".format(when, labels.get(run["kind"], run["kind"]),
                                                   what, state, run["name"])
        if run.get("problem"):
            line += "  ({})".format(run["problem"])
        _out_line(line)


def run_history_command(args: argparse.Namespace, details: Dict[str, Any]) -> int:
    """`history <movie folder>`: the runs in its holding folder, newest first."""
    try:
        library = resolve_library(args.library)
    except UsageError as exc:
        return _fail(details, "Problem: {}".format(exc), str(exc))
    holding = holding_dir_for(library, Settings())
    runs = collect_runs(holding, library)
    details.update(library=library, holding_dir=holding, runs=runs)
    details["finished"] = True
    if _EVENTS.active:
        _EVENTS.log("info", "{:,} runs found in {}".format(len(runs), holding))
    elif getattr(args, "json", False):
        print(json.dumps(runs, ensure_ascii=True), flush=True)
    else:
        print_history(library, holding, runs)
    return EXIT_OK


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

_DEFAULT_MESSAGES = {
    EXIT_ERROR: "Something went wrong.",
    EXIT_USAGE: "A folder or an option is not right.",
    EXIT_NO_FFPROBE: "ffprobe was not found.",
    EXIT_INTERRUPTED: "Stopped before it was finished.",
}


def _guess_command(args_list: Sequence[str]) -> Optional[str]:
    return next((a for a in args_list if a in COMMANDS), None)


def _run(args_list: List[str], details: Dict[str, Any]) -> int:
    """Parse the arguments and run the command. Returns the exit code; `details` gets
    the command name, a plain-English "message" on failure, "finished" when the
    command ran to its end, and the fields of the --json-progress "done" event."""
    parser = build_parser()
    details["command"] = _guess_command(args_list)
    if not args_list:
        parser.print_help(sys.stderr)
        details["message"] = "No command was given."
        return EXIT_USAGE
    del _PARSE_ERRORS[:]
    try:
        args = parser.parse_args(args_list)
    except SystemExit as exc:  # --help, --version and argument errors
        code = int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE
        if code == EXIT_OK:
            details["finished"] = True
        else:
            details["message"] = (_PARSE_ERRORS[-1] if _PARSE_ERRORS
                                  else "The command line could not be understood.")
        return code
    if args.command not in COMMANDS:
        parser.print_help(sys.stderr)
        details["message"] = "No command was given."
        return EXIT_USAGE
    details["command"] = args.command
    if args.command in ("apply", "tidy", "undo"):
        return run_apply_command(args, details)
    if args.command == "history":
        return run_history_command(args, details)
    try:
        return run_scan(args, details)
    except UsageError as exc:
        return _fail(details, "Problem: {}".format(exc), str(exc))
    except FfprobeMissing as exc:
        return _fail(details, str(exc), code=EXIT_NO_FFPROBE)
    except KeyboardInterrupt:
        return _fail(details, "\nStopped. Nothing in your movie folder was changed.",
                     code=EXIT_INTERRUPTED)
    except Exception as exc:  # last resort: a plain message instead of a wall of text
        code = _fail(details, "\nSomething went wrong: {}: {}\nNothing in your movie folder was "
                              "changed.".format(type(exc).__name__, exc), code=EXIT_ERROR)
        if os.environ.get(DEBUG_ENV):
            traceback.print_exc()
        else:
            _warn("(Set {}=1 to see the technical details.)".format(DEBUG_ENV))
        return code


def _sigterm_like_ctrl_c(command: Optional[str] = None) -> Callable[[], None]:
    """SIGTERM (how an app usually stops a helper) does what Ctrl-C does: stop between two
    moves, or stop a scan. Any ffprobe still running is killed at once, so none is left
    behind. For a command that changes nothing (a scan), a second SIGTERM ("Stop Now")
    ends the process at once. Returns a function that undoes this."""
    changes_files = command in ("apply", "tidy", "undo")
    return probe_mod.install_stop_signals(hard_stop_on_second=not changes_files,
                                          exit_code=EXIT_INTERRUPTED)


def _run_with_events(args_list: List[str]) -> int:
    """--json-progress: run the command with events on the real stdout, everything else
    on stderr, and end with exactly one "done" or "error" event."""
    global _EVENTS
    emitter = JsonEvents(sys.stdout)
    saved = _EVENTS
    details: Dict[str, Any] = {}
    _EVENTS = emitter
    restore = _sigterm_like_ctrl_c(_guess_command(args_list))
    code = EXIT_ERROR
    try:
        with contextlib.redirect_stdout(sys.stderr):
            try:
                code = _run(args_list, details)
            except KeyboardInterrupt:
                code = EXIT_INTERRUPTED
                details.setdefault("message", _DEFAULT_MESSAGES[EXIT_INTERRUPTED])
            except Exception as exc:  # never a traceback on stdout
                code = EXIT_ERROR
                details["message"] = "Something went wrong: {}: {}".format(type(exc).__name__,
                                                                           exc)
                print(details["message"], file=sys.stderr, flush=True)
            command = details.pop("command", None)
            message = details.pop("message", None)
            finished = details.pop("finished", False)
            if code == EXIT_OK or (code == EXIT_ERROR and finished):
                emitter.done(command, code, **details)
            else:
                emitter.error(command, code, message or _DEFAULT_MESSAGES.get(code, "Stopped."),
                              **details)
    finally:
        restore()
        _EVENTS = saved
    return code


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entry point: parse the arguments, run the command, return the exit code."""
    _safe_streams()
    args_list = list(sys.argv[1:] if argv is None else argv)
    if JSON_PROGRESS_FLAG in args_list:
        return _run_with_events(args_list)
    restore = _sigterm_like_ctrl_c(_guess_command(args_list))
    try:
        return _run(args_list, {})
    finally:
        restore()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
