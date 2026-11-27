"""Missing TV episodes: which episodes that have already aired are not in the library.

Reads what the library holds and compares it with TVmaze's episode list of each show
(``plexfixer.keyless.TvMaze``: free, no key, polite, cached). Nothing in the library is
read or changed except, with ``--from-folder``, the names of the files.

What it reads (``source``):

- a TV report folder that holds ``tv-plan.json`` (``python3 -m plexfixer.tv scan``),
  or that ``tv-plan.json`` file itself. Only the plan's ``shows`` are used: title, year,
  ``tvmaze_id`` / ``tvdb_id`` and, for every episode file, ``season`` + ``episodes``
  (a multi-episode file covers several numbers) or, for date-based shows, ``air_date``;
- a plain text listing of episode files, one path per line (``find "TV Shows" -type f``);
- with ``--from-folder``, a TV folder: its file names are read with a small parser of
  this module's own (``S01E02``, ``S01E01-E02``, ``1x02``, ``2011-11-15``, ``Season 01``
  and ``Specials`` folders). The report then has to go elsewhere (``--out``).

For each show (the ``tvmaze_id``, then the TheTVDB/IMDb id, then a name search, in that
order), the report lists, per season: how many episodes you have, how many have aired
(airdate on or before ``today``) and which aired ones are missing (number, title, air
date). Episodes that have not aired yet are listed separately ("upcoming"), and so are
files whose season/episode number TVmaze does not know (possible misnumbering). A show
that the name search found only with low confidence is reported as "not sure which show
this is" and nothing is counted as missing for it. TVmaze's specials (no episode
number) are listed separately and are never counted as missing unless
``include_specials`` is on; they are matched to ``Season 00`` files by title or air date.

Command line (``--json-progress``: stdout carries only JSON event lines, all human
text goes to stderr)::

    python3 -B -m plexfixer.episodes_missing <tv report dir> [--out FILE]
        [--include-specials] [--json-progress] [--today YYYY-MM-DD]
        [--cache-dir DIR | --no-cache] [--from-folder]

writes ``missing-episodes.json`` (default: next to ``tv-plan.json``)::

    {"kind": "missing-episodes", "version": 1, "generated_at", "today", "source", "root",
     "include_specials", "credit", "errors": [...],
     "shows": [{"title", "year", "tvmaze_id", "tvmaze_name", "confidence", "match",
                "status": "complete|incomplete|not_sure|not_found|no_episode_list|lookup_failed",
                "message", "have", "total_aired", "missing_aired",
                "seasons": [{"season", "have", "total_aired", "total", "status", "complete",
                             "missing": [{"episode", "title", "airdate"}]}],
                "upcoming": [{"season", "episode", "title", "airdate"}],
                "unknown_present": [{"season", "episode", "airdate", "files"}],
                "specials": [{"season", "title", "airdate", "type", "aired", "found"}],
                "possible_match": {...} (only for not_sure)}],
     "summary": {"shows", "complete_shows", "missing_aired", "incomplete_shows", "matched",
                 "upcoming", "unknown_present", "not_sure", "not_found", "lookup_failed",
                 "specials_counted"}}

Exit codes: 0 done (some shows may still have failed, see each show's status), 1 nothing
could be looked up (TVmaze unreachable; the report is still written) or an unexpected
problem, 2 a path or option problem, 130 stopped (Ctrl-C).

Standard library only, Python 3.9+.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
import tempfile
import time
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, TextIO, Tuple

from plexfixer import keyless

try:  # the engine's title matcher (read-only use)
    from plexfixer import names as _names
except Exception:  # pragma: no cover - names.py always ships with the engine
    _names = None

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

PLAN_NAME = "tv-plan.json"
MOVIE_PLAN_NAME = "plan.json"
REPORT_NAME = "missing-episodes.json"
REPORT_KIND = "missing-episodes"
REPORT_VERSION = 1
COMMAND = "missing-episodes"
CREDIT = "Episode lists from TVmaze (https://www.tvmaze.com), CC BY-SA 4.0."

HOME_ENV = "PLEXFIXER_HOME"
CACHE_ENV = "PLEXFIXER_CACHE_DIR"
REPORTS_DIRNAME = "reports"
CACHE_DIRNAME = ".cache"
_PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130

PROGRESS_INTERVAL_S = 0.25          # at most ~4 progress events per second (the last always goes)

STATUS_COMPLETE = "complete"
STATUS_INCOMPLETE = "incomplete"
STATUS_NOT_SURE = "not_sure"
STATUS_NOT_FOUND = "not_found"
STATUS_NO_EPISODES = "no_episode_list"
STATUS_LOOKUP_FAILED = "lookup_failed"

VIDEO_EXTS = frozenset((".mkv", ".mp4", ".m4v", ".avi", ".mov", ".wmv", ".ts", ".m2ts",
                        ".mts", ".mpg", ".mpeg", ".webm", ".flv", ".divx", ".ogm", ".3gp",
                        ".asf", ".rmvb", ".vob", ".iso"))
_EXTRA_DIRS = frozenset(("behind the scenes", "deleted scenes", "featurettes", "interviews",
                         "scenes", "shorts", "trailers", "other", "extras", "sample", "samples",
                         "plex versions", "_plex fixer holding"))
_EXTRA_SUFFIX_RE = re.compile(
    r"-(?:behindthescenes|deleted|featurette|interview|scene|short|trailer|other)$", re.I)
_SAMPLE_RE = re.compile(r"(?<![A-Za-z0-9])sample(?![A-Za-z0-9])", re.I)

_L = r"(?<![A-Za-z0-9])"
_SXE_RE = re.compile(_L + r"s(\d{1,4})[\s._\-]*e(?:p)?(\d{1,4})(?![0-9])", re.I)
_SXE_MORE_RE = re.compile(r"(?:[\-_.]?(?:s\d{1,4})?e(?:p)?|-)(\d{1,4})(?![0-9A-Za-z])", re.I)
_NX_RE = re.compile(r"(?<![0-9A-Za-z])(\d{1,2})x(\d{2,3})(?![0-9])", re.I)
_NX_MORE_RE = re.compile(r"(?:-(?:\d{1,2}x)?|x)(\d{2,3})(?![0-9A-Za-z])", re.I)
_DATE_RE = re.compile(r"(?<![0-9])((?:19|20)\d{2})([.\-_ ])(\d{2})\2(\d{2})(?![0-9])")
_EP_ONLY_RE = re.compile(_L + r"(?:episode|ep|e)[\s._\-]*(\d{1,4})(?![0-9])", re.I)
_SEASON_DIR_RE = re.compile(
    r"^(?:season|series|saison|staffel|temporada|stagione|seizoen)[\s._\-]*(\d{1,4})$", re.I)
_S_DIR_RE = re.compile(r"^s(\d{1,4})$", re.I)
_SPECIALS_DIR_RE = re.compile(r"^(?:season[\s._\-]*)?specials?$", re.I)
_TAGS_RE = re.compile(r"\{[^{}]*\}|\[[^\[\]]*\]")
_TRAILING_YEAR_RE = re.compile(r"[\s._\-]*\(\s*(?:19|20)\d{2}\s*\)\s*$")
_IMDB_RE = re.compile(r"^tt\d{5,10}$")
_MAX_MULTI = 40                      # one file covers at most this many episodes

TvMazeLike = Any                     # keyless.TvMaze or a test double with the same methods


class ReportError(Exception):
    """A problem with the input or output paths. The message is plain English."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _norm(text: Optional[str]) -> str:
    if not text:
        return ""
    if _names is not None:
        try:
            return _names.norm_title(text)
        except Exception:  # pragma: no cover - norm_title never raises on text
            pass
    return " ".join(re.sub(r"[\W_]+", " ", text.casefold()).split())


def _int(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _text(value: Any) -> Optional[str]:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _imdb(value: Any) -> Optional[str]:
    text = (_text(value) or "").lower()
    return text if _IMDB_RE.match(text) else None


def parse_date(value: Any) -> Optional[datetime.date]:
    """A date from "2011-11-15" (anything after the first 10 characters is ignored)."""
    text = _text(value)
    if not text:
        return None
    try:
        return datetime.date(int(text[0:4]), int(text[5:7]), int(text[8:10]))
    except (ValueError, IndexError):
        return None


def _date_text(value: Any) -> Optional[str]:
    day = parse_date(value)
    return day.isoformat() if day else None


def _expand(numbers: List[int]) -> List[int]:
    """[1, 3] -> [1, 2, 3] (Plex's "s01e01-e03" names the first and last episode)."""
    if len(numbers) < 2:
        return list(numbers)
    first, last = numbers[0], numbers[-1]
    if last > first and last - first < _MAX_MULTI:
        return list(range(first, last + 1))
    return sorted(set(numbers))


def _is_inside(path: str, root: str) -> bool:
    """Is path at or below root? Compared as text, so the library drive is never touched."""
    root_a = os.path.normcase(os.path.abspath(root))
    for candidate in (os.path.abspath(path), os.path.realpath(path)):
        try:
            if os.path.commonpath([os.path.normcase(candidate), root_a]) == root_a:
                return True
        except ValueError:
            continue
    return False


# ---------------------------------------------------------------------------
# What the library holds
# ---------------------------------------------------------------------------

@dataclass
class PresentShow:
    """One show as the library holds it (from tv-plan.json or from file names)."""

    title: str
    year: Optional[int] = None
    search_name: str = ""                       # what the TVmaze name search gets
    tvmaze_id: Optional[int] = None
    tvdb_id: Optional[int] = None
    imdb_id: Optional[str] = None
    confidence: Optional[str] = None            # the plan's own match confidence, when given
    episodes: Dict[Tuple[int, int], List[str]] = field(default_factory=dict)
    dated: Dict[str, List[Tuple[int, str]]] = field(default_factory=dict)
    titles: Dict[Tuple[int, int], str] = field(default_factory=dict)
    also_named: List[str] = field(default_factory=list)

    def add(self, season: int, numbers: Iterable[int], file: str = "",
            title: Optional[str] = None, air_date: Optional[str] = None) -> None:
        """One file: season + the episode numbers it covers, or an air date (date-based)."""
        numbers = [n for n in numbers if isinstance(n, int) and n >= 0]
        for number in numbers:
            files = self.episodes.setdefault((season, number), [])
            if file and file not in files:
                files.append(file)
            if title and (season, number) not in self.titles:
                self.titles[(season, number)] = title
        if not numbers and air_date:
            entries = self.dated.setdefault(air_date, [])
            if (season, file) not in entries:
                entries.append((season, file))

    def merge(self, other: "PresentShow") -> None:
        for key, files in other.episodes.items():
            mine = self.episodes.setdefault(key, [])
            mine.extend(f for f in files if f not in mine)
        for day, entries in other.dated.items():
            mine_d = self.dated.setdefault(day, [])
            mine_d.extend(e for e in entries if e not in mine_d)
        for key, title in other.titles.items():
            self.titles.setdefault(key, title)
        for name in [other.title] + other.also_named:
            if name and name != self.title and name not in self.also_named:
                self.also_named.append(name)
        self.year = self.year or other.year
        self.tvdb_id = self.tvdb_id or other.tvdb_id
        self.imdb_id = self.imdb_id or other.imdb_id

    @property
    def file_count(self) -> int:
        files: Set[str] = set()
        for paths in self.episodes.values():
            files.update(paths)
        for entries in self.dated.values():
            files.update(f for _, f in entries)
        return len(files)


def _numbers_of(value: Any) -> List[int]:
    if isinstance(value, list):
        return [n for n in (_int(v) for v in value) if n is not None]
    single = _int(value)
    return [single] if single is not None else []


def show_from_plan(entry: dict) -> Optional[PresentShow]:
    """A PresentShow from one tv-plan.json "shows" entry (unknown keys are ignored)."""
    if not isinstance(entry, dict):
        return None
    folders = entry.get("current_folders") if isinstance(entry.get("current_folders"), list) else []
    title = _text(entry.get("title"))
    if not title and folders and _text(folders[0]):
        title = _display_title(os.path.basename(str(folders[0]).rstrip("/")))
    if not title:
        return None
    ids = entry.get("ids") if isinstance(entry.get("ids"), dict) else {}
    confidence = _text(entry.get("confidence") or entry.get("match_confidence"))
    show = PresentShow(
        title=title, year=_int(entry.get("year")), search_name=title,
        tvmaze_id=_int(entry.get("tvmaze_id")) or _int(ids.get("tvmaze")),
        tvdb_id=_int(entry.get("tvdb_id")) or _int(ids.get("tvdb")),
        imdb_id=_imdb(entry.get("imdb_id")) or _imdb(ids.get("imdb")),
        confidence=confidence.lower() if confidence and confidence.lower() in
        ("high", "medium", "low") else None)
    for block in entry.get("seasons") or []:
        if not isinstance(block, dict):
            continue
        block_season = _int(block.get("season"))
        for ep in block.get("episodes") or []:
            if not isinstance(ep, dict):
                continue
            season = _int(ep.get("season"))
            if season is None:
                season = block_season
            if season is None:
                continue
            numbers = _numbers_of(ep.get("episodes"))
            if not numbers and "episodes" not in ep:
                numbers = _numbers_of(ep.get("episode"))
            file = _text(ep.get("current")) or _text(ep.get("target")) or _text(ep.get("id")) or ""
            air = _date_text(ep.get("air_date") or ep.get("airdate") or ep.get("date"))
            show.add(season, numbers, file, title=_text(ep.get("title")), air_date=air)
    return show


def load_plan(path: str) -> Tuple[dict, List[PresentShow]]:
    """(the plan, its shows). ReportError when it is missing or not a TV report."""
    try:
        with open(path, encoding="utf-8") as fh:
            plan = json.load(fh)
    except FileNotFoundError:
        raise ReportError(f"There is no TV report at {path}.") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise ReportError(f"Could not read the TV report {path}: {exc}") from None
    except ValueError:
        raise ReportError(f"The TV report {path} is damaged (it is not valid JSON).") from None
    if not isinstance(plan, dict) or not isinstance(plan.get("shows"), list) or \
            plan.get("kind") not in (None, "tv-plan"):
        raise ReportError(f"{path} is not a TV report from Plex Fixer (no list of shows).")
    shows = [s for s in (show_from_plan(e) for e in plan["shows"]) if s is not None]
    return plan, shows


# -- the small file-name parser (for listings and --from-folder) -------------------------

def _display_title(name: str) -> str:
    """"The Office (US) (2005) {tvdb-73244}" -> "The Office (US)"."""
    text = " ".join(_TAGS_RE.sub(" ", name.replace("_", " ")).split())
    text = _TRAILING_YEAR_RE.sub("", text)
    return text.strip(" -–—:,")


def season_folder_number(name: str) -> Optional[int]:
    """12 for "Season 12" / "S12", 0 for "Specials", else None."""
    text = " ".join(name.split())
    if _SPECIALS_DIR_RE.match(text):
        return 0
    m = _SEASON_DIR_RE.match(text) or _S_DIR_RE.match(text)
    return int(m.group(1)) if m else None


def parse_marker(stem: str, season_known: bool = False
                 ) -> Optional[Tuple[Optional[int], List[int], Optional[str], int, int]]:
    """(season, episode numbers, air date, start, end) of the episode marker, or None.

    "s01e02", "S01E01-E03" / "S01E01E02" / "s01e01-03", "1x02" / "1x02-03", a date
    "2011-11-15" / "2011.11.15" (season None, no numbers) and, only when the season is
    known from the folder, a lone "Episode 5" / "E05" (season None).
    """
    m = _SXE_RE.search(stem)
    if m:
        numbers, pos = [int(m.group(2))], m.end()
        while True:
            more = _SXE_MORE_RE.match(stem, pos)
            if not more:
                break
            numbers.append(int(more.group(1)))
            pos = more.end()
        return int(m.group(1)), _expand(numbers), None, m.start(), pos
    m = _NX_RE.search(stem)
    if m:
        numbers, pos = [int(m.group(2))], m.end()
        while True:
            more = _NX_MORE_RE.match(stem, pos)
            if not more:
                break
            numbers.append(int(more.group(1)))
            pos = more.end()
        return int(m.group(1)), _expand(numbers), None, m.start(), pos
    m = _DATE_RE.search(stem)
    if m:
        day = parse_date(f"{m.group(1)}-{m.group(3)}-{m.group(4)}")
        if day:
            return None, [], day.isoformat(), m.start(), m.end()
    if season_known:
        m = _EP_ONLY_RE.search(stem)
        if m:
            return None, [int(m.group(1))], None, m.start(), m.end()
    return None


def _clean_words(text: str) -> str:
    text = _TAGS_RE.sub(" ", text)
    if " " not in text.strip():
        text = text.replace(".", " ")
    text = text.replace("_", " ")
    return " ".join(text.split()).strip(" -–—:,.([")


def _same_show(a: str, b: str) -> bool:
    na, nb = _norm(a), _norm(b)
    return bool(na and nb) and (na == nb or na.startswith(nb) or nb.startswith(na))


def parse_listing(paths: Iterable[str]) -> List[PresentShow]:
    """Shows from episode file paths (one per item; relative or absolute; "/" or "\\").

    The show is the folder above a season folder, else the file's folder, unless the
    file name starts with a different show name (a loose file in the TV folder).
    Extras, samples and non-video files are skipped. Read-only: only names are used.
    """
    groups: Dict[Tuple[str, Optional[str], Optional[int]], PresentShow] = {}
    order: List[Tuple[str, Optional[str], Optional[int]]] = []
    for raw in paths:
        path = str(raw or "").strip().replace("\\", "/")
        if not path or path.startswith("#"):
            continue
        parts = [p for p in path.split("/") if p not in ("", ".")]
        if not parts:
            continue
        name, dirs = parts[-1], parts[:-1]
        stem, ext = os.path.splitext(name)
        if ext.lower() not in VIDEO_EXTS or name.startswith("."):
            continue
        if any(d.casefold() in _EXTRA_DIRS for d in dirs) or _EXTRA_SUFFIX_RE.search(stem) \
                or _SAMPLE_RE.search(stem):
            continue
        season_dir = season_folder_number(dirs[-1]) if dirs else None
        found = parse_marker(stem, season_known=season_dir is not None)
        if found is None:
            continue
        season, numbers, air_date, start, end = found
        if season is None:
            season = season_dir if season_dir is not None else \
                (int(air_date[:4]) if air_date else None)
        if season is None:
            continue
        if season_dir is not None:
            show_dir = dirs[-2] if len(dirs) >= 2 else None
        else:
            show_dir = dirs[-1] if dirs else None
        prefix = _clean_words(stem[:start])
        if not re.search(r"[A-Za-z]", prefix or ""):
            prefix = ""
        if show_dir and (season_dir is not None or not prefix or _same_show(prefix, show_dir)):
            show_name = show_dir
        else:
            show_name = prefix or show_dir or ""
        if not show_name:
            continue
        title_only, year, country, ids = keyless.split_show_name(show_name)
        display = _display_title(show_name) or title_only
        if not display:
            continue
        key = (_norm(title_only), country, year)
        show = groups.get(key)
        if show is None:
            show = groups[key] = PresentShow(
                title=display, year=year, search_name=show_name,
                tvmaze_id=_int(ids.get("tvmaze")), tvdb_id=_int(ids.get("tvdb")),
                imdb_id=_imdb(ids.get("imdb")))
            order.append(key)
        episode_title = _clean_words(stem[end:]) or None
        show.add(season, numbers, path, title=episode_title, air_date=air_date)
    # a show without a year joins the one show of the same name that has a year
    for key in list(order):
        title_key, country, year = key
        if year is not None:
            continue
        with_year = [k for k in order if k[0] == title_key and k[1] == country and k[2] is not None]
        if len(with_year) == 1:
            groups[with_year[0]].merge(groups.pop(key))
            order.remove(key)
    return [groups[k] for k in order]


def read_listing_file(path: str) -> List[PresentShow]:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return parse_listing(fh.read().splitlines())
    except OSError as exc:
        raise ReportError(f"Could not read the list of files {path}: {exc}") from None


def list_folder(root: str) -> List[str]:
    """Relative paths of the files under root (names only; nothing is opened or changed)."""
    out: List[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames
                             if not d.startswith(".") and d.casefold() not in _EXTRA_DIRS)
        rel = os.path.relpath(dirpath, root)
        for name in sorted(filenames):
            if not name.startswith("."):
                out.append(name if rel == "." else os.path.join(rel, name).replace(os.sep, "/"))
    return out


# ---------------------------------------------------------------------------
# Comparing with TVmaze
# ---------------------------------------------------------------------------

def _aired(ep: dict, today: datetime.date) -> bool:
    day = parse_date(ep.get("airdate"))
    return day is not None and day <= today


def _special_found(ep: dict, show: PresentShow, used: Set[Tuple[int, int]]) -> bool:
    """Is this TVmaze special (no number) one of the Season 00 files? By title or air date."""
    name = _norm(ep.get("name"))
    if name:
        for key, title in show.titles.items():
            if key[0] != 0 or key in used:
                continue
            mine = _norm(title)
            if mine and (mine == name or (len(mine) >= 4 and (mine in name or name in mine))):
                used.add(key)
                return True
    airdate = _date_text(ep.get("airdate"))
    if airdate and any(season == 0 for season, _ in show.dated.get(airdate, [])):
        return True
    return False


def compare_show(show: PresentShow, tvmaze_episodes: Sequence[dict], today: datetime.date,
                 include_specials: bool = False) -> dict:
    """The per-season comparison of one show with its TVmaze episode list (pure function).

    Returns {"have","total_aired","missing_aired","seasons","upcoming","unknown_present",
    "specials"}; see the module docstring for the shapes.
    """
    regular: Dict[Tuple[int, int], dict] = {}
    specials: List[dict] = []
    for ep in tvmaze_episodes or []:
        if not isinstance(ep, dict):
            continue
        season, number = _int(ep.get("season")), ep.get("number")
        if season is None:
            continue
        if isinstance(number, int) and not isinstance(number, bool) and season > 0:
            regular.setdefault((season, number), ep)
        else:
            specials.append(ep)

    present: Set[Tuple[int, int]] = {k for k in show.episodes if k[0] > 0}
    files: Dict[Tuple[int, int], List[str]] = {k: v for k, v in show.episodes.items() if k[0] > 0}
    unknown: List[dict] = []
    by_date: Dict[str, List[Tuple[int, int]]] = {}
    for key, ep in regular.items():
        day = _date_text(ep.get("airdate"))
        if day:
            by_date.setdefault(day, []).append(key)
    for day, entries in sorted(show.dated.items()):
        regular_entries = [(s, f) for s, f in entries if s > 0]
        if not regular_entries:
            continue                          # Season 00 dates: matched with the specials
        keys = by_date.get(day, [])
        if keys:
            for key in keys:
                present.add(key)
                files.setdefault(key, []).extend(f for _, f in regular_entries if f)
        else:
            unknown.append({"season": regular_entries[0][0], "episode": None, "airdate": day,
                            "files": sorted({f for _, f in regular_entries if f})})

    for key in sorted(k for k in present if k not in regular):
        unknown.append({"season": key[0], "episode": key[1], "airdate": None,
                        "files": sorted(set(files.get(key, [])))})
    unknown.sort(key=lambda u: (u["season"], u["episode"] if u["episode"] is not None else -1,
                                u["airdate"] or ""))

    seasons: List[dict] = []
    upcoming: List[dict] = []
    total_have = total_aired = total_missing = 0
    for season in sorted({s for s, _ in regular}):
        numbers = sorted(n for s, n in regular if s == season)
        aired = [n for n in numbers if _aired(regular[(season, n)], today)]
        have = [n for n in aired if (season, n) in present]
        early = [n for n in numbers if n not in aired and (season, n) in present]
        missing = [n for n in aired if (season, n) not in present]
        for n in numbers:
            if n not in aired and (season, n) not in present:
                ep = regular[(season, n)]
                upcoming.append({"season": season, "episode": n, "title": ep.get("name"),
                                 "airdate": _date_text(ep.get("airdate"))})
        if not aired:
            status = "not_aired_yet"
        elif not missing:
            status = "complete"
        elif not have:
            status = "not_in_library"
        else:
            status = "incomplete"
        seasons.append({
            "season": season, "have": len(have), "total_aired": len(aired),
            "total": len(numbers), "have_not_aired": len(early),
            "status": status, "complete": not missing,
            "missing": [{"episode": n, "title": regular[(season, n)].get("name"),
                         "airdate": _date_text(regular[(season, n)].get("airdate"))}
                        for n in missing],
        })
        total_have += len(have)
        total_aired += len(aired)
        total_missing += len(missing)

    used: Set[Tuple[int, int]] = set()
    special_rows: List[dict] = []
    for ep in sorted(specials, key=lambda e: (_date_text(e.get("airdate")) or "9999",
                                              str(e.get("name") or ""))):
        special_rows.append({
            "season": _int(ep.get("season")), "title": ep.get("name"),
            "airdate": _date_text(ep.get("airdate")), "type": ep.get("type") or "special",
            "aired": _aired(ep, today), "found": _special_found(ep, show, used),
        })
    if include_specials and special_rows:
        aired_sp = [r for r in special_rows if r["aired"]]
        missing_sp = [r for r in aired_sp if not r["found"]]
        have_sp = [r for r in aired_sp if r["found"]]
        for r in special_rows:
            if not r["aired"] and not r["found"]:
                upcoming.append({"season": 0, "episode": None, "title": r["title"],
                                 "airdate": r["airdate"]})
        seasons.insert(0, {
            "season": 0, "have": len(have_sp), "total_aired": len(aired_sp),
            "total": len(special_rows),
            "have_not_aired": sum(1 for r in special_rows if r["found"] and not r["aired"]),
            "status": ("not_aired_yet" if not aired_sp else "complete" if not missing_sp
                       else "not_in_library" if not have_sp else "incomplete"),
            "complete": not missing_sp,
            "missing": [{"episode": None, "title": r["title"], "airdate": r["airdate"],
                         "tvmaze_season": r["season"]} for r in missing_sp],
        })
        total_have += len(have_sp)
        total_aired += len(aired_sp)
        total_missing += len(missing_sp)

    upcoming.sort(key=lambda u: (u["airdate"] or "9999-99-99", u["season"],
                                 u["episode"] if u["episode"] is not None else -1))
    return {"have": total_have, "total_aired": total_aired, "missing_aired": total_missing,
            "seasons": seasons, "upcoming": upcoming, "unknown_present": unknown,
            "specials": special_rows,
            "specials_in_library": sum(1 for k in show.episodes if k[0] == 0) +
            sum(1 for entries in show.dated.values() for s, _ in entries if s == 0)}


# ---------------------------------------------------------------------------
# Finding each show on TVmaze
# ---------------------------------------------------------------------------

@dataclass
class Match:
    status: str                          # "matched" | not_sure | not_found | lookup_failed
    tvmaze_id: Optional[int] = None
    confidence: Optional[str] = None
    source: Optional[str] = None         # tvmaze_id | tvdb_id | imdb_id | search
    name: Optional[str] = None
    year: Optional[int] = None
    problem: Optional[str] = None
    candidate: Optional[dict] = None


class _Errors:
    """Collects the TvMaze object's new error messages per show.

    TvMaze keeps each message once only, so the list is emptied before each show and
    what it gathered is kept here (no repeats).
    """

    def __init__(self, tv: TvMazeLike):
        self.tv = tv
        self.all: List[str] = []
        existing = getattr(tv, "errors", None)
        if isinstance(existing, list):
            self._add(existing)

    def _add(self, messages: Iterable[str]) -> None:
        for message in messages:
            if message and message not in self.all:
                self.all.append(message)

    def start(self) -> None:
        errors = getattr(self.tv, "errors", None)
        if isinstance(errors, list):
            self._add(errors)
            del errors[:]

    def new(self) -> List[str]:
        errors = getattr(self.tv, "errors", None)
        found = [str(e) for e in errors] if isinstance(errors, list) else []
        self._add(found)
        return found

    def problem(self) -> Optional[str]:
        """The newest problem of the current show (or the reason the lookup was switched off)."""
        found = self.new()
        if found:
            return found[-1]
        reason = getattr(self.tv, "disabled_reason", None)
        return str(reason) if reason else None


def find_show(show: PresentShow, tv: TvMazeLike, errors: _Errors) -> Match:
    """Which TVmaze show this is: its tvmaze_id, then TheTVDB / IMDb id, then a name search."""
    if show.tvmaze_id:
        if show.confidence == "low":
            return Match(STATUS_NOT_SURE, confidence="low", source="tvmaze_id",
                         candidate={"tvmaze_id": show.tvmaze_id, "name": None, "year": None})
        return Match("matched", show.tvmaze_id, show.confidence or "high", "tvmaze_id")
    if show.tvdb_id or show.imdb_id:
        found = tv.lookup_show(tvdb_id=show.tvdb_id, imdb_id=show.imdb_id)
        if isinstance(found, dict) and _int(found.get("id")):
            return Match("matched", _int(found["id"]), "high",
                         "tvdb_id" if show.tvdb_id else "imdb_id",
                         _text(found.get("name")), _int(found.get("year")))
    found = tv.search_show(show.search_name or show.title, year=show.year)
    if isinstance(found, dict) and _int(found.get("id")):
        confidence = (_text(found.get("confidence")) or "low").lower()
        candidate = {"tvmaze_id": _int(found["id"]), "name": _text(found.get("name")),
                     "year": _int(found.get("year")), "country": _text(found.get("country"))}
        if confidence not in ("high", "medium"):
            return Match(STATUS_NOT_SURE, confidence="low", source="search", candidate=candidate)
        return Match("matched", candidate["tvmaze_id"], confidence, "search",
                     candidate["name"], candidate["year"])
    problem = errors.problem()
    if problem:
        return Match(STATUS_LOOKUP_FAILED, problem=problem)
    return Match(STATUS_NOT_FOUND)


def _plural(count: int, word: str, plural: Optional[str] = None) -> str:
    return f"{count} {word if count == 1 else (plural or word + 's')}"


def _show_message(entry: dict) -> str:
    status = entry["status"]
    if status == STATUS_COMPLETE:
        if not entry.get("total_aired"):
            return "No episodes have aired yet, so nothing is missing."
        return f"You have every episode that has aired ({_plural(entry['total_aired'], 'episode')})."
    if status == STATUS_INCOMPLETE:
        gone = [s["season"] for s in entry["seasons"]
                if s["status"] == "not_in_library" and s["season"] > 0]
        text = (f"{_plural(entry['missing_aired'], 'episode')} that already aired "
                f"{'is' if entry['missing_aired'] == 1 else 'are'} missing.")
        if gone:
            text += (" Not in the library at all: season " if len(gone) == 1 else
                     " Not in the library at all: seasons ") + _season_list(gone) + "."
        return text
    if status == STATUS_NOT_SURE:
        cand = entry.get("possible_match") or {}
        text = "Not sure which show this is, so nothing is listed as missing."
        if cand.get("name"):
            text += f" TVmaze's best guess is \"{cand['name']}\"" + \
                (f" ({cand['year']})" if cand.get("year") else "") + ", but that is only a guess."
        if cand.get("year"):
            return text + (f" If it is that show, add the year to its folder name, like "
                           f"\"{entry['title']} ({cand['year']})\", and check again.")
        return text + (" Adding the year the show started to its folder name, like "
                       "\"Show Name (2005)\", usually fixes this.")
    if status == STATUS_NOT_FOUND:
        return "Could not find this show on TVmaze. Check the spelling of the show's folder name."
    if status == STATUS_NO_EPISODES:
        return "TVmaze knows this show but has no episode list for it yet."
    return "Could not look this show up on TVmaze" + \
        (f": {entry['problem']}" if entry.get("problem") else ".")


def _season_list(seasons: List[int]) -> str:
    """[1, 2, 3, 5] -> "1-3 and 5"."""
    runs: List[str] = []
    start = prev = None
    for s in sorted(seasons) + [None]:
        if start is None:
            start = prev = s
        elif s is not None and s == prev + 1:
            prev = s
        else:
            runs.append(str(start) if start == prev else f"{start}-{prev}")
            start = prev = s
    return ", ".join(runs[:-1]) + " and " + runs[-1] if len(runs) > 1 else (runs[0] if runs else "")


def _base_entry(show: PresentShow) -> dict:
    entry = {"title": show.title, "year": show.year, "tvmaze_id": None, "tvmaze_name": None,
             "confidence": None, "match": None, "status": None, "message": "",
             "have": 0, "total_aired": 0, "missing_aired": 0, "files": show.file_count,
             "seasons": [], "upcoming": [], "unknown_present": [], "specials": []}
    if show.also_named:
        entry["also_named"] = list(show.also_named)
    return entry


def build_report(shows: Sequence[PresentShow], tv: TvMazeLike, today: datetime.date,
                 include_specials: bool = False, *, source: Optional[str] = None,
                 root: Optional[str] = None,
                 progress: Optional[Callable[[int, int, str], None]] = None,
                 log: Optional[Callable[[str, str], None]] = None,
                 now: Optional[datetime.datetime] = None) -> dict:
    """The missing-episodes report (a JSON-ready dict) for these shows."""
    errors = _Errors(tv)
    matched: List[Tuple[PresentShow, Match]] = []
    by_id: Dict[int, int] = {}
    fetched: Dict[int, Tuple[List[dict], Optional[str]]] = {}
    entries: List[Optional[dict]] = []
    total = len(shows)
    for done, show in enumerate(shows):
        if progress:
            progress(done, total, show.title)
        errors.start()
        match = find_show(show, tv, errors)
        if match.status == "matched" and match.tvmaze_id in by_id:
            matched[by_id[match.tvmaze_id]][0].merge(show)     # two folders, one show
            entries.append(None)
            continue
        if match.status == "matched":
            by_id[match.tvmaze_id] = len(matched)
            matched.append((show, match))
            entries.append(None)
            episodes = tv.episodes(match.tvmaze_id)      # fetched here so progress is honest
            fetched[match.tvmaze_id] = (episodes or [], None if episodes else errors.problem())
            continue
        entry = _base_entry(show)
        entry.update(status=match.status, confidence=match.confidence, match=match.source)
        if match.problem:
            entry["problem"] = match.problem
        if match.candidate:
            entry["possible_match"] = match.candidate
        entry["message"] = _show_message(entry)
        if log:
            log("warning" if match.status == STATUS_LOOKUP_FAILED else "info",
                f"{show.title}: {entry['message']}")
        entries.append(entry)

    # compare the matched shows (after merging two folders of one show; no more lookups)
    results: Dict[int, dict] = {}
    for index, (show, match) in enumerate(matched):
        episodes, problem = fetched[match.tvmaze_id]
        entry = _base_entry(show)
        entry.update(tvmaze_id=match.tvmaze_id, tvmaze_name=match.name,
                     confidence=match.confidence, match=match.source)
        if match.year:
            entry["tvmaze_year"] = match.year
        if not episodes:
            entry["status"] = STATUS_LOOKUP_FAILED if problem else STATUS_NO_EPISODES
            if problem:
                entry["problem"] = problem
        else:
            entry.update(compare_show(show, episodes, today, include_specials))
            entry["status"] = STATUS_INCOMPLETE if entry["missing_aired"] else STATUS_COMPLETE
        entry["message"] = _show_message(entry)
        if log and entry["status"] == STATUS_LOOKUP_FAILED:
            log("warning", f"{show.title}: {entry['message']}")
        results[index] = entry
    if progress:
        progress(total, total, "")

    # back into the input order (a merged show sits where its first folder was)
    out: List[dict] = []
    first_of = {id(mshow): index for index, (mshow, _) in enumerate(matched)}
    for show, entry in zip(shows, entries):
        if entry is not None:
            out.append(entry)
        elif id(show) in first_of:            # merged later folders have no entry of their own
            out.append(results[first_of[id(show)]])

    errors.new()
    stamp = (now or datetime.datetime.now()).astimezone().isoformat(timespec="seconds")
    return {
        "kind": REPORT_KIND, "version": REPORT_VERSION, "generated_at": stamp,
        "today": today.isoformat(), "source": source, "root": root,
        "include_specials": bool(include_specials), "credit": CREDIT,
        "shows": out, "summary": summarize(out, include_specials), "errors": list(errors.all),
    }


def summarize(shows: Sequence[dict], include_specials: bool = False) -> dict:
    by_status: Dict[str, int] = {}
    for s in shows:
        by_status[s["status"]] = by_status.get(s["status"], 0) + 1
    checked = [s for s in shows if s["status"] in (STATUS_COMPLETE, STATUS_INCOMPLETE)]
    return {
        "shows": len(shows),
        "complete_shows": by_status.get(STATUS_COMPLETE, 0),
        "missing_aired": sum(s["missing_aired"] for s in checked),
        "incomplete_shows": by_status.get(STATUS_INCOMPLETE, 0),
        "matched": len(checked),
        "upcoming": sum(len(s["upcoming"]) for s in checked),
        "unknown_present": sum(len(s["unknown_present"]) for s in checked),
        "not_sure": by_status.get(STATUS_NOT_SURE, 0),
        "not_found": by_status.get(STATUS_NOT_FOUND, 0) + by_status.get(STATUS_NO_EPISODES, 0),
        "lookup_failed": by_status.get(STATUS_LOOKUP_FAILED, 0),
        "specials_counted": bool(include_specials),
    }


def write_report(report: dict, path: str) -> str:
    """Write the report atomically (temp file + rename). Returns the absolute path."""
    path = os.path.abspath(path)
    folder = os.path.dirname(path) or "."
    tmp_path = None
    try:
        os.makedirs(folder, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".missing-episodes-", suffix=".tmp", dir=folder)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=1)
            fh.write("\n")
        try:
            os.chmod(tmp_path, 0o644)        # like the other reports (mkstemp makes it 0600)
        except OSError:
            pass
        os.replace(tmp_path, path)
        tmp_path = None
    except OSError as exc:
        raise ReportError(f"Could not save the report to {path}: {exc}") from None
    finally:
        if tmp_path:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    return path


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

class _Events:
    """--json-progress events (one JSON object per line, flushed); a no-op without it."""

    def __init__(self, stream: Optional[TextIO], clock: Callable[[], float] = time.monotonic):
        self.stream = stream
        self.clock = clock
        self.finished = False
        self._last: Dict[str, float] = {}

    def emit(self, record: Dict[str, Any]) -> None:
        if self.stream is None:
            return
        try:
            self.stream.write(json.dumps(record, ensure_ascii=True, separators=(",", ":"),
                                         default=str) + "\n")
            self.stream.flush()
        except (OSError, ValueError):
            self.stream = None            # the reader went away: carry on quietly

    def phase(self, phase: str, message: str) -> None:
        self._last.pop(phase, None)
        self.emit({"event": "phase", "phase": phase, "message": message})

    def progress(self, phase: str, done: int, total: int, message: str = "") -> None:
        now = self.clock()
        last = self._last.get(phase)
        if last is not None and done < total and now - last < PROGRESS_INTERVAL_S:
            return
        self._last[phase] = now
        self.emit({"event": "progress", "phase": phase, "done": int(done), "total": int(total),
                   "message": message})

    def log(self, level: str, message: str) -> None:
        self.emit({"event": "log", "level": level, "message": message})

    def done(self, exit_code: int, **fields: Any) -> None:
        if not self.finished:
            self.finished = True
            record = {"event": "done", "command": COMMAND, "exit": int(exit_code)}
            record.update(fields)
            self.emit(record)

    def error(self, exit_code: int, message: str, **fields: Any) -> None:
        if not self.finished:
            self.finished = True
            record = {"event": "error", "command": COMMAND, "exit": int(exit_code),
                      "message": message}
            record.update(fields)
            self.emit(record)


def default_cache_dir(home: Optional[str] = None) -> str:
    """PLEXFIXER_CACHE_DIR, else <home>/reports/.cache (home: --home or PLEXFIXER_HOME),
    else the engine's own reports/.cache (the same cache the other commands use)."""
    env = os.environ.get(CACHE_ENV)
    if env:
        return env
    home = home or os.environ.get(HOME_ENV)
    base = os.path.join(home, REPORTS_DIRNAME) if home else os.path.join(_PROJECT_DIR,
                                                                          REPORTS_DIRNAME)
    return os.path.join(base, CACHE_DIRNAME)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m plexfixer.episodes_missing",
        description="List the TV episodes that have already aired but are not in your library "
                    "(episode lists from TVmaze; nothing in the library is changed).")
    parser.add_argument("source", help="a TV report folder (with tv-plan.json), a tv-plan.json "
                        "file, or a text file listing episode files (one path per line)")
    parser.add_argument("--out", metavar="FILE",
                        help=f"where to save the report (default: {REPORT_NAME} next to "
                             "tv-plan.json)")
    parser.add_argument("--include-specials", action="store_true",
                        help="count missing specials too (normally they are only listed)")
    parser.add_argument("--json-progress", action="store_true",
                        help="print progress as JSON lines on stdout (for the Mac app)")
    parser.add_argument("--today", metavar="YYYY-MM-DD",
                        help="count episodes that aired on or before this day (default: today)")
    parser.add_argument("--from-folder", action="store_true",
                        help="SOURCE is a TV folder: read its file names (read-only); needs --out")
    parser.add_argument("--cache-dir", metavar="DIR",
                        help="where to keep TVmaze answers (default: <home>/reports/.cache)")
    parser.add_argument("--no-cache", action="store_true", help="do not keep TVmaze answers")
    parser.add_argument("--home", metavar="DIR",
                        help="the Plex Fixer folder (default: the PLEXFIXER_HOME variable)")
    return parser


def _load_source(args: argparse.Namespace) -> Tuple[List[PresentShow], str, Optional[str], str]:
    """(shows, source path, library root, default report path)."""
    source = os.path.abspath(os.path.expanduser(args.source))
    if args.from_folder:
        if not os.path.isdir(source):
            raise ReportError(f"The TV folder {source} does not exist (or is not a folder).")
        if not args.out:
            raise ReportError("With --from-folder, choose where to save the report with --out "
                              "(Plex Fixer never writes into your TV folder).")
        return parse_listing(list_folder(source)), source, source, ""
    if os.path.isdir(source):
        plan_path = os.path.join(source, PLAN_NAME)
        if not os.path.isfile(plan_path):
            if os.path.isfile(os.path.join(source, MOVIE_PLAN_NAME)):
                raise ReportError(f"{source} is a movie report. Choose a TV report folder "
                                  f"(one with {PLAN_NAME} in it).")
            raise ReportError(f"There is no {PLAN_NAME} in {source}. Scan the TV folder first, "
                              "or use --from-folder to read a TV folder's file names.")
        plan, shows = load_plan(plan_path)
        return shows, plan_path, _text(plan.get("root")), os.path.join(source, REPORT_NAME)
    if not os.path.isfile(source):
        raise ReportError(f"{source} does not exist.")
    default_out = os.path.join(os.path.dirname(source), REPORT_NAME)
    if source.lower().endswith(".json"):
        plan, shows = load_plan(source)
        return shows, source, _text(plan.get("root")), default_out
    return read_listing_file(source), source, None, default_out


def main(argv: Optional[Sequence[str]] = None, *, tvmaze: Optional[TvMazeLike] = None,
         stdout: Optional[TextIO] = None, stderr: Optional[TextIO] = None,
         now: Optional[datetime.datetime] = None) -> int:
    """Run the command; returns the exit code. ``tvmaze`` replaces the real TVmaze (tests)."""
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr
    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:            # argparse already printed the problem to stderr
        code = exc.code if isinstance(exc.code, int) else EXIT_USAGE
        if code and "--json-progress" in (argv if argv is not None else sys.argv[1:]):
            _Events(stdout).error(EXIT_USAGE, "The command line options are not right.")
        return EXIT_USAGE if code else EXIT_OK
    events = _Events(stdout if args.json_progress else None)
    human = stderr if args.json_progress else stdout

    def say(text: str) -> None:
        try:
            human.write(text + "\n")
            human.flush()
        except (OSError, ValueError):
            pass

    def fail(code: int, message: str, **fields: Any) -> int:
        say(message)
        events.error(code, message, **fields)
        return code

    try:
        today = datetime.date.today()
        if args.today:
            parsed = parse_date(args.today)
            if parsed is None or len(args.today.strip()) != 10:
                return fail(EXIT_USAGE, f"--today must be a date like 2026-11-26, not "
                                        f"\"{args.today}\".")
            today = parsed
        events.phase("scan", "Reading the TV report")
        shows, source, root, default_out = _load_source(args)
        out_path = os.path.abspath(os.path.expanduser(args.out)) if args.out else default_out
        library = root or (source if args.from_folder else None)
        if library and _is_inside(out_path, library):
            return fail(EXIT_USAGE, "The report cannot be saved inside the TV folder itself "
                                    "(Plex Fixer never writes into your library). Choose "
                                    "another place with --out.")
        events.log("info", f"Found {_plural(len(shows), 'show')} to check.")
        if tvmaze is None:
            cache_dir = None if args.no_cache else (
                os.path.abspath(os.path.expanduser(args.cache_dir)) if args.cache_dir
                else default_cache_dir(os.path.abspath(os.path.expanduser(args.home))
                                       if args.home else None))
            tvmaze = keyless.TvMaze(cache_dir=cache_dir)
        events.phase("online", "Checking the episode lists on TVmaze")

        def progress(done: int, total: int, title: str) -> None:
            events.progress("online", done, total,
                            f"Checking {title}" if title else "Episode lists checked")

        report = build_report(shows, tvmaze, today, args.include_specials, source=source,
                              root=root, progress=progress, log=events.log, now=now)
        events.phase("report", "Saving the missing-episodes report")
        path = write_report(report, out_path)
        summary = report["summary"]
        say(_human_summary(report, path))
        looked_up = summary["shows"] - summary["not_sure"]
        if looked_up and summary["lookup_failed"] == looked_up:
            problem = (report["errors"][-1] if report["errors"] else "TVmaze did not answer.")
            return fail(EXIT_FAILED, "Could not check any show on TVmaze, so the report has no "
                                     f"missing episodes in it. {problem}",
                        result=path, report_dir=os.path.dirname(path), summary=summary)
        events.done(EXIT_OK, report_dir=os.path.dirname(path), result=path, summary=summary)
        return EXIT_OK
    except ReportError as exc:
        return fail(EXIT_USAGE, str(exc))
    except KeyboardInterrupt:
        return fail(EXIT_INTERRUPTED, "Stopped before the missing-episodes report was finished.")
    except Exception as exc:  # unexpected: plain message for the app, details for a developer
        try:
            traceback.print_exc(file=stderr)
        except (OSError, ValueError):
            pass
        return fail(EXIT_FAILED, f"Something unexpected went wrong: {type(exc).__name__}: {exc}")


def _human_summary(report: dict, path: str) -> str:
    s = report["summary"]
    lines = [f"Checked {_plural(s['shows'], 'show')} against TVmaze (episodes aired by "
             f"{report['today']})."]
    if s["matched"]:
        lines.append(f"  {_plural(s['complete_shows'], 'show')} complete, "
                     f"{_plural(s['incomplete_shows'], 'show')} missing "
                     f"{_plural(s['missing_aired'], 'episode')} that already aired.")
    if s["upcoming"]:
        lines.append(f"  {_plural(s['upcoming'], 'episode')} not aired yet.")
    if s["unknown_present"]:
        lines.append(f"  {_plural(s['unknown_present'], 'file')} with an episode number "
                     "TVmaze does not know (maybe numbered differently).")
    if s["not_sure"]:
        lines.append(f"  {_plural(s['not_sure'], 'show')}: not sure which show this is.")
    if s["not_found"]:
        lines.append(f"  {_plural(s['not_found'], 'show')} not found on TVmaze.")
    if s["lookup_failed"]:
        lines.append(f"  {_plural(s['lookup_failed'], 'show')} could not be checked "
                     "(TVmaze did not answer).")
    for show in report["shows"]:
        if show["status"] == STATUS_INCOMPLETE:
            lines.append(f"  - {show['title']}: {show['message']}")
    lines.append(f"Saved: {path}")
    return "\n".join(lines)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
