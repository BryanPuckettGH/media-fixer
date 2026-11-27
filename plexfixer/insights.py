"""Library insights: the numbers behind the Mac app's Overview dashboard.

Read-only. It reads a report folder's ``plan.json`` (what ``plexfixer scan``
wrote) and writes ``insights.json`` next to it, or to ``--out FILE``. Nothing
in the library is opened, let alone changed: everything comes from the plan.

    python3 -B -m plexfixer.insights <report dir | plan.json> [--out FILE] [--json-progress]

What is counted (each chart adds up to a named total in ``totals``):

- ``movies``: distinct movies. Every duplicate group of the plan is ONE movie and
  every other copy is its own, so this is the same number the scan report shows
  (``summary.movies`` / one row per movie in ``layout``).
- ``copies``: movie copies found on disk (one per scan unit; a copy split into
  cd1/cd2 is still one copy). ``video_files`` / ``video_bytes`` are their video
  files; ``files`` / ``bytes`` are EVERY file the scan saw (art, subtitles ...).
- ``quality``, ``codecs``, ``audio``: per copy; counts add up to ``copies``,
  bytes to ``video_bytes``. ``hdr``: per HDR copy (adds up to ``hdr_copies``).
- ``decades``: per movie (adds up to ``movies``); bytes are all its copies.
- ``collections`` (top 30) and ``missing_art``: per movie.
- ``biggest`` and ``space_hogs``: single copies. ``upgrade_candidates``: movies
  whose best copy (counting every copy with the same identity) is below 1080p.

Picture quality is the same label tidy puts in names (``organize.quality_tag``):
"4K HDR", "4K", "1080p", "720p", "SD", else "Unknown"; 1080p HDR counts as
1080p (HDR formats have their own chart). It comes from the video check
(ffprobe) and, when a copy was not checked, from its name.

"Space hogs": a copy whose bitrate is at least 2x the typical bitrate of its
quality in THIS library (the median of the checked copies; a fixed reference
when a quality has fewer than 5 of them) and that uses at least 1 GB more than
a typical copy of the same length would: (bitrate - typical) x duration / 8.

The output is deterministic: no clock times, fixed bucket order (zero buckets
included, lists never null), full tie-breaks, ints for counts and bytes.
Older plans and scans without a video check simply give "Unknown" buckets.

Standard library only, Python 3.9+. With ``--json-progress`` stdout carries
only JSON lines (phase / progress / log / done / error, the same format as the
main engine); human text goes to stderr.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import statistics
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, TextIO, Tuple

try:  # probe.py is a stable module; only needed for very old plans without "tier"
    from .probe import compute_tier
except Exception:  # pragma: no cover
    compute_tier = None  # type: ignore[assignment]

INSIGHTS_KIND = "insights"
INSIGHTS_VERSION = 1
OUTPUT_NAME = "insights.json"
PLAN_NAME = "plan.json"
COMMAND = "insights"
PHASE = "report"                     # an existing progress phase of the contract

BIGGEST_COUNT = 15
COLLECTIONS_COUNT = 30
SPACE_HOGS_COUNT = 25
UPGRADES_CAP = 1000
HIGHLIGHTS_CAP = 10

HOG_RATIO = 2.0                      # bitrate >= this x typical for its quality
HOG_MIN_EXTRA_BYTES = 1000 ** 3      # and at least 1 GB more than a typical copy
HOG_MIN_SAMPLES = 5                  # fewer checked copies: use the reference bitrate

# (key, label) in chart order.
QUALITY_BUCKETS: Tuple[Tuple[str, str], ...] = (
    ("4k_hdr", "4K HDR"), ("4k", "4K"), ("1080p", "1080p"), ("720p", "720p"),
    ("sd", "SD"), ("unknown", "Unknown"),
)
_QUALITY_LABEL = dict(QUALITY_BUCKETS)
_QUALITY_RANK = {"4k_hdr": 6, "4k": 5, "1080p": 4, "720p": 3, "sd": 2, "unknown": 0}
# Typical whole-file bitrates (bits per second) used only when the library has
# too few checked copies of a quality to know its own typical bitrate.
_REFERENCE_BPS = {"4k_hdr": 16000000, "4k": 14000000, "1080p": 6000000,
                  "720p": 3000000, "sd": 1500000}

CODEC_BUCKETS: Tuple[Tuple[str, str], ...] = (
    ("hevc", "HEVC (H.265)"), ("h264", "H.264"), ("av1", "AV1"),
    ("mpeg4", "MPEG-4 (DivX/Xvid)"), ("other", "Other"), ("unknown", "Unknown"),
)
_CODEC_ALIASES = {
    "hevc": "hevc", "h265": "hevc", "h.265": "hevc", "x265": "hevc",
    "h264": "h264", "avc": "h264", "avc1": "h264", "h.264": "h264", "x264": "h264",
    "av1": "av1", "av01": "av1",
    "mpeg4": "mpeg4", "msmpeg4v3": "mpeg4", "msmpeg4v2": "mpeg4", "msmpeg4": "mpeg4",
    "xvid": "mpeg4", "divx": "mpeg4", "dx50": "mpeg4",
}

HDR_BUCKETS: Tuple[Tuple[str, str, str], ...] = (    # (key, label, probe value)
    ("dolby_vision", "Dolby Vision", "DV"), ("hdr10_plus", "HDR10+", "HDR10+"),
    ("hdr10", "HDR10", "HDR10"), ("hlg", "HLG", "HLG"),
)

AUDIO_BUCKETS: Tuple[Tuple[str, str], ...] = (
    ("1.0", "Mono (1.0)"), ("2.0", "Stereo (2.0)"), ("5.1", "5.1 surround"),
    ("7.1", "7.1 surround"), ("other", "Other"), ("unknown", "Unknown"),
)
_AUDIO_BY_CHANNELS = {1: "1.0", 2: "2.0", 6: "5.1", 8: "7.1"}

ART_BUCKETS: Tuple[Tuple[str, str], ...] = (      # models.WANTED_ART, in that order
    ("poster", "Poster"), ("fanart", "Background"), ("clearlogo", "Logo"),
    ("clearart", "Clear art"), ("banner", "Banner"), ("discart", "Disc"),
    ("landscape", "Landscape"),
)

PROBLEM_BUCKETS: Tuple[Tuple[str, str], ...] = (
    ("unreadable", "Can't be read"), ("no_video_stream", "No picture"),
    ("very_low_resolution", "Very low quality"), ("tiny_video", "Suspiciously small"),
    ("suspected_sample", "Looks like a sample clip"),
)

# Quality tags Plex Fixer itself writes at the end of names, and name guesses.
_OWN_TAG_RE = re.compile(r"\[(4K HDR|4K|1080p HDR|1080p|720p|SD)\]\s*$", re.IGNORECASE)
_OWN_TAG_TIER = {"4k hdr": (2160, True), "4k": (2160, False), "1080p hdr": (1080, True),
                 "1080p": (1080, False), "720p": (720, False), "sd": (480, False)}
_NAME_QUALITY_TIERS = {"2160p": 2160, "4k": 2160, "uhd": 2160, "1080p": 1080, "1080i": 1080,
                       "720p": 720, "576p": 576, "480p": 480, "360p": 360, "240p": 240}


class UsageError(Exception):
    """A problem with the command line or the report folder (exit code 2)."""


# ---------------------------------------------------------------------------
# Small, forgiving readers (older plans may lack any field)
# ---------------------------------------------------------------------------

def _num(value: Any) -> Optional[float]:
    """A finite number, else None (bools, strings, NaN and infinity are not numbers)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _pos_int(value: Any) -> Optional[int]:
    """A whole number > 0, else None."""
    num = _num(value)
    if num is None or num <= 0:
        return None
    return int(num)


def _size(value: Any) -> int:
    """A file size in bytes; unknown or negative sizes count as 0."""
    num = _num(value)
    return int(num) if num is not None and num > 0 else 0


def _dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _str(value: Any) -> Optional[str]:
    return value if isinstance(value, str) and value.strip() else None


def _year(value: Any) -> Optional[int]:
    num = _num(value)
    if num is None or not 1870 <= num <= 2100:
        return None
    return int(num)


def _percent(part: float, whole: float) -> float:
    return round(100.0 * part / whole, 1) if whole else 0.0


def _whole_percent(part: float, whole: float) -> int:
    return int(math.floor(100.0 * part / whole + 0.5)) if whole else 0


def _mbps(bits_per_second: Optional[float]) -> Optional[float]:
    return round(bits_per_second / 1e6, 2) if bits_per_second else None


def _sort_title(title: str) -> str:
    return title.casefold()


# ---------------------------------------------------------------------------
# Plain-English formatting
# ---------------------------------------------------------------------------

def format_bytes(num_bytes: Optional[int]) -> str:
    """Size like Finder shows it (1 GB = 1,000,000,000 bytes): "4.2 TB", "48.3 GB", "850 MB"."""
    if num_bytes is None or num_bytes < 0:
        return "unknown size"
    if num_bytes == 0:
        return "0 MB"
    if num_bytes >= 999.95e9:
        return "{:,.1f} TB".format(num_bytes / 1e12)
    if num_bytes >= 999.5e6:
        return "{:,.1f} GB".format(num_bytes / 1e9)
    if num_bytes >= 1e6:
        return "{:,.0f} MB".format(num_bytes / 1e6)
    return "under 1 MB"


def _plural(count: int, word: str, plural: Optional[str] = None) -> str:
    return "{:,} {}".format(count, word if count == 1 else (plural or word + "s"))


def _display(title: str, year: Optional[int]) -> str:
    return "{} ({})".format(title, year) if year else title


# ---------------------------------------------------------------------------
# One copy (scan unit) as the insights see it
# ---------------------------------------------------------------------------

def _base(relpath: str) -> str:
    return relpath.rstrip("/").rsplit("/", 1)[-1] if relpath else ""


def _name_quality(unit: Dict[str, Any]) -> Tuple[int, bool]:
    """(tier, hdr) from the names when there is no video check: a tag Plex Fixer
    wrote ("[4K HDR]") first, then the old name's resolution ("1080p")."""
    names = []
    for video in _list(unit.get("videos"))[:1]:
        name = _str(_dict(video).get("name")) or ""
        names.append(os.path.splitext(name)[0])
    names.append(_base(_str(unit.get("folder_relpath")) or ""))
    for name in names:
        match = _OWN_TAG_RE.search(name)
        if match:
            return _OWN_TAG_TIER[match.group(1).casefold()]
    for key in ("parsed_file", "parsed_folder"):
        label = (_str(_dict(unit.get(key)).get("quality")) or "").casefold()
        if label in _NAME_QUALITY_TIERS:
            return _NAME_QUALITY_TIERS[label], False
    return 0, False


def _quality_key(tier: int, hdr: bool) -> str:
    if tier >= 2160:
        return "4k_hdr" if hdr else "4k"
    if tier >= 1080:
        return "1080p"
    if tier >= 720:
        return "720p"
    if tier > 0:
        return "sd"
    return "unknown"


def _codec_key(codec: Optional[str]) -> str:
    if not codec:
        return "unknown"
    return _CODEC_ALIASES.get(codec.strip().casefold(), "other")


def _audio_key(channels: Optional[int]) -> str:
    if channels is None:
        return "unknown"
    return _AUDIO_BY_CHANNELS.get(channels, "other")


class Copy:
    """The facts of one scan unit that the charts need."""

    def __init__(self, unit: Dict[str, Any], identity: Dict[str, Any]):
        self.id = str(unit.get("id") or "")
        videos = [_dict(v) for v in _list(unit.get("videos"))]
        self.video_files = len(videos)
        self.video_bytes = sum(_size(v.get("size")) for v in videos)
        first_bytes = _size(videos[0].get("size")) if videos else 0
        self.folder = _str(unit.get("folder_relpath")) or ""
        self.artwork_types = sorted({_str(_dict(a).get("art_type")) or ""
                                     for a in _list(unit.get("artwork"))} - {""})

        probe = _dict(unit.get("probe"))
        self.probed = bool(probe.get("ok"))
        self.width = _pos_int(probe.get("width")) if self.probed else None
        self.height = _pos_int(probe.get("height")) if self.probed else None
        tier = _pos_int(probe.get("tier")) if self.probed else None
        if self.probed and not tier and self.width and self.height and compute_tier is not None:
            tier = _pos_int(compute_tier(self.width, self.height)[0])   # older plans
        if tier:
            self.tier, self.hdr_value = tier, _str(probe.get("hdr"))
            self.quality_from = "check"
            hdr_flag = bool(self.hdr_value)
        else:
            self.tier, hdr_flag = _name_quality(unit)
            self.hdr_value = None
            self.quality_from = "name" if self.tier else "none"
        self.quality = _quality_key(self.tier, hdr_flag)
        self.codec = _codec_key(_str(probe.get("video_codec"))) if self.probed else "unknown"
        self.codec_raw = (_str(probe.get("video_codec")) or "").casefold() if self.probed else ""
        self.audio = _audio_key(_pos_int(probe.get("audio_channels"))) if self.probed else "unknown"
        self.bit_rate = _num(probe.get("bit_rate")) if self.probed else None
        if self.bit_rate is not None and self.bit_rate <= 0:
            self.bit_rate = None

        # Running time: the video check (scaled up for a cd1/cd2 movie, whose check
        # covers part 1 only), else the NFO's runtime.
        duration = _num(probe.get("duration_s")) if self.probed else None
        self.first_duration = duration if duration and duration > 0 else None
        self.duration: Optional[float] = None
        if self.first_duration:
            self.duration = self.first_duration
            if self.video_files > 1 and first_bytes > 0 and self.video_bytes > first_bytes:
                self.duration = self.first_duration * self.video_bytes / float(first_bytes)
        if self.duration is None:
            runtime_min = _num(_dict(unit.get("nfo")).get("runtime_min"))
            if runtime_min and runtime_min > 0:
                self.duration = runtime_min * 60.0
        if self.bit_rate is None and self.first_duration and first_bytes:
            self.bit_rate = first_bytes * 8.0 / self.first_duration

        # Who it is.
        parsed = [_dict(unit.get("parsed_folder")), _dict(unit.get("parsed_file"))]
        nfo = _dict(unit.get("nfo"))
        self.identity_key = _str(identity.get("key")) or "unit:" + self.id
        self.title = (_str(identity.get("title")) or _str(nfo.get("title"))
                      or next((t for t in (_str(p.get("title")) for p in parsed) if t), None)
                      or os.path.splitext(_base(self.id))[0] or self.id)
        self.year = (_year(identity.get("year")) or _year(nfo.get("year"))
                     or next((y for y in (_year(p.get("year")) for p in parsed) if y), None))
        self.collection = _str(identity.get("collection"))

    @property
    def rank(self) -> Tuple[int, int, int]:
        return (_QUALITY_RANK[self.quality], self.tier, self.video_bytes)


def _best(copies: Iterable[Copy]) -> Copy:
    """The best copy: best quality, then the bigger file, then the first id."""
    return sorted(copies, key=lambda c: (-c.rank[0], -c.rank[1], -c.rank[2], c.id))[0]


# ---------------------------------------------------------------------------
# Movies: a duplicate group is one movie, every other copy is its own
# ---------------------------------------------------------------------------

class Movie:
    def __init__(self, members: List[Copy], keeper: Optional[Copy]):
        self.members = sorted(members, key=lambda c: c.id)
        self.main = keeper if keeper is not None else _best(self.members)
        self.best = _best(self.members)
        self.id = self.main.id

    @property
    def title(self) -> str:
        return self.main.title

    @property
    def year(self) -> Optional[int]:
        return self.main.year or next((c.year for c in self.members if c.year), None)

    @property
    def video_bytes(self) -> int:
        return sum(c.video_bytes for c in self.members)


def _movies(copies: Dict[str, Copy], groups: List[Dict[str, Any]]) -> Tuple[List[Movie], Dict[str, Movie]]:
    taken: Dict[str, Movie] = {}
    movies: List[Movie] = []
    ordered = sorted((g for g in groups if isinstance(g, dict)),
                     key=lambda g: str(g.get("group_id") or ""))
    for group in ordered:
        ids = sorted({str(_dict(m).get("unit_id") or "") for m in _list(group.get("members"))})
        members = [copies[i] for i in ids if i in copies and i not in taken]
        if not members:
            continue
        keeper = copies.get(str(group.get("keeper_id") or ""))
        movie = Movie(members, keeper if keeper in members else None)
        movies.append(movie)
        for member in members:
            taken[member.id] = movie
    for copy_id in sorted(copies):
        if copy_id not in taken:
            movie = Movie([copies[copy_id]], None)
            movies.append(movie)
            taken[copy_id] = movie
    movies.sort(key=lambda m: m.id)
    return movies, taken


# ---------------------------------------------------------------------------
# The insights
# ---------------------------------------------------------------------------

def _bucket(key: str, label: str, count: int, num_bytes: int, total_count: int,
            total_bytes: int) -> Dict[str, Any]:
    return {"key": key, "label": label, "count": int(count), "bytes": int(num_bytes),
            "percent": _percent(count, total_count),
            "bytes_percent": _percent(num_bytes, total_bytes)}


def _copy_row(copy: Copy) -> Dict[str, Any]:
    return {
        "unit_id": copy.id,
        "title": copy.title,
        "year": copy.year,
        "quality": _QUALITY_LABEL[copy.quality],
        "size_bytes": int(copy.video_bytes),
        "runtime_min": int(round(copy.duration / 60.0)) if copy.duration else None,
        "bitrate_mbps": _mbps(copy.bit_rate),
        "folder": copy.folder,
    }


def compute_insights(plan: Dict[str, Any],
                     progress: Optional[Callable[[int, int], None]] = None) -> Dict[str, Any]:
    """Everything the Overview dashboard shows, from a loaded plan.json (a dict)."""
    plan = _dict(plan)
    scan = _dict(plan.get("scan"))
    identities = _dict(plan.get("identities"))
    summary = _dict(plan.get("summary"))

    units = sorted((u for u in _list(scan.get("units")) if isinstance(u, dict) and u.get("id")),
                   key=lambda u: str(u.get("id")))
    copies: Dict[str, Copy] = {}
    total = len(units)
    for index, unit in enumerate(units, 1):
        copy = Copy(unit, _dict(identities.get(str(unit.get("id")))))
        copies.setdefault(copy.id, copy)
        if progress is not None and (index % 250 == 0 or index == total):
            progress(index, total)
    if progress is not None and not total:
        progress(0, 0)
    ordered = [copies[i] for i in sorted(copies)]

    raw_groups = _list(plan.get("groups"))
    movies, movie_of = _movies(copies, raw_groups)

    n_copies = len(ordered)
    video_bytes = sum(c.video_bytes for c in ordered)
    all_bytes = _size(scan.get("total_bytes")) or video_bytes
    all_files = _pos_int(scan.get("total_files")) or sum(c.video_files for c in ordered)

    # --- picture quality, codecs, audio (per copy) -------------------------
    def tally(key_of: Callable[[Copy], str]) -> Dict[str, Tuple[int, int]]:
        out: Dict[str, Tuple[int, int]] = {}
        for c in ordered:
            key = key_of(c)
            count, num = out.get(key, (0, 0))
            out[key] = (count + 1, num + c.video_bytes)
        return out

    def fixed(buckets: Sequence[Tuple[str, str]], counts: Dict[str, Tuple[int, int]]) -> List[Dict[str, Any]]:
        return [_bucket(k, label, counts.get(k, (0, 0))[0], counts.get(k, (0, 0))[1],
                        n_copies, video_bytes) for k, label in buckets]

    quality_counts = tally(lambda c: c.quality)
    quality = fixed(QUALITY_BUCKETS, quality_counts)
    codec_counts = tally(lambda c: c.codec)
    codecs = fixed(CODEC_BUCKETS, codec_counts)
    other_codecs = sorted({c.codec_raw for c in ordered if c.codec == "other" and c.codec_raw})
    for row in codecs:
        row["codecs"] = other_codecs if row["key"] == "other" else []
    audio = fixed(AUDIO_BUCKETS, tally(lambda c: c.audio))

    # --- HDR formats (per HDR copy) -----------------------------------------
    hdr_copies = [c for c in ordered if c.probed and c.hdr_value]
    hdr_bytes = sum(c.video_bytes for c in hdr_copies)
    known_values = {value for _, _, value in HDR_BUCKETS}
    hdr: List[Dict[str, Any]] = []
    extra_values = sorted({c.hdr_value for c in hdr_copies if c.hdr_value not in known_values})
    for key, label, value in list(HDR_BUCKETS) + [(re.sub(r"[^a-z0-9]+", "_", v.casefold()).strip("_")
                                                   or "other", v, v) for v in extra_values]:
        members = [c for c in hdr_copies if c.hdr_value == value]
        hdr.append(_bucket(key, label, len(members), sum(c.video_bytes for c in members),
                           len(hdr_copies), hdr_bytes))

    # --- decades (per movie) -------------------------------------------------
    decade_counts: Dict[Optional[int], Tuple[int, int]] = {}
    for movie in movies:
        decade = (movie.year // 10) * 10 if movie.year else None
        count, num = decade_counts.get(decade, (0, 0))
        decade_counts[decade] = (count + 1, num + movie.video_bytes)
    decades: List[Dict[str, Any]] = []
    known_decades = sorted(d for d in decade_counts if d is not None)
    if known_decades:
        for decade in range(known_decades[0], known_decades[-1] + 10, 10):
            count, num = decade_counts.get(decade, (0, 0))
            row = _bucket("{}s".format(decade), "{}s".format(decade), count, num,
                          len(movies), video_bytes)
            row["decade"] = decade
            decades.append(row)
    count, num = decade_counts.get(None, (0, 0))
    row = _bucket("unknown", "Unknown year", count, num, len(movies), video_bytes)
    row["decade"] = None
    decades.append(row)

    # --- biggest copies ------------------------------------------------------
    biggest = [_copy_row(c) for c in sorted(
        ordered, key=lambda c: (-c.video_bytes, _sort_title(c.title), c.id))[:BIGGEST_COUNT]]

    # --- upgrade candidates (per movie; best copy of the same identity) ------
    best_by_identity: Dict[str, Tuple[int, int, int]] = {}
    for c in ordered:
        if c.rank > best_by_identity.get(c.identity_key, (-1, -1, -1)):
            best_by_identity[c.identity_key] = c.rank
    upgrades_all = []
    for movie in movies:
        best_rank = max([movie.best.rank] + [best_by_identity[c.identity_key] for c in movie.members])
        best = movie.best
        if (best_rank[0] not in (_QUALITY_RANK["720p"], _QUALITY_RANK["sd"])
                or best.quality not in ("720p", "sd")):
            continue
        size_text = "{}x{}".format(best.width, best.height) if best.width and best.height else ""
        if best.quality == "sd":
            reason = "Only an SD copy{}".format(" ({})".format(size_text) if size_text else "")
        else:
            reason = "Only a 720p copy"
        if best.quality_from == "name":
            reason += " (from the file name; not checked)"
        upgrades_all.append({
            "unit_id": best.id,
            "title": movie.title,
            "year": movie.year,
            "quality": _QUALITY_LABEL[best.quality],
            "width": best.width,
            "height": best.height,
            "size_bytes": int(best.video_bytes),
            "copies": len(movie.members),
            "reason": reason,
        })
    upgrades_all.sort(key=lambda r: (r["year"] is None, -(r["year"] or 0),
                                     _sort_title(r["title"]), r["unit_id"]))
    sd_upgrades = sum(1 for r in upgrades_all if r["quality"] == "SD")

    # --- space hogs (per copy, bitrate far above its quality's typical) -------
    bitrate_by_quality = []
    typical: Dict[str, float] = {}
    for key, label in QUALITY_BUCKETS:
        if key == "unknown":
            continue
        rates = sorted(c.bit_rate for c in ordered
                       if c.quality == key and c.probed and c.bit_rate and c.quality_from == "check")
        if len(rates) >= HOG_MIN_SAMPLES:
            value, source = float(statistics.median(rates)), "library"
        else:
            value, source = float(_REFERENCE_BPS[key]), "reference"
        typical[key] = value
        bitrate_by_quality.append({
            "key": key, "label": label, "samples": len(rates), "source": source,
            "typical_mbps": _mbps(value), "threshold_mbps": _mbps(value * HOG_RATIO),
        })
    hogs_all = []
    for c in ordered:
        if (c.quality not in typical or c.quality_from != "check" or not c.bit_rate
                or not c.first_duration):
            continue
        base = typical[c.quality]
        if c.bit_rate < base * HOG_RATIO:
            continue
        extra = int((c.bit_rate - base) * c.first_duration / 8.0)
        if extra < HOG_MIN_EXTRA_BYTES:
            continue
        row = _copy_row(c)
        row.update({"typical_mbps": _mbps(base), "ratio": round(c.bit_rate / base, 1),
                    "extra_bytes": extra})
        hogs_all.append(row)
    hogs_all.sort(key=lambda r: (-r["extra_bytes"], _sort_title(r["title"]), r["unit_id"]))
    hogs_extra = sum(r["extra_bytes"] for r in hogs_all)

    # --- collections (per movie) -----------------------------------------------
    raw_collections = _dict(plan.get("collections"))
    if not raw_collections and "collections" not in plan:
        minimum = _pos_int(_dict(plan.get("settings")).get("collection_min_movies")) or 2
        by_name: Dict[str, List[str]] = {}
        for movie in movies:
            if movie.main.collection:
                by_name.setdefault(movie.main.collection, []).append(movie.main.id)
        raw_collections = {k: v for k, v in by_name.items() if len(v) >= minimum}
    collection_rows = []
    for name, ids in raw_collections.items():
        members = [copies[str(i)] for i in _list(ids) if str(i) in copies]
        movie_ids = {movie_of[c.id].id for c in members}
        collection_rows.append({
            "name": str(name),
            "count": len(movie_ids) if members else len(_list(ids)),
            "bytes": int(sum(c.video_bytes for c in members)),
        })
    collection_rows.sort(key=lambda r: (-r["count"], -r["bytes"], r["name"].casefold(), r["name"]))

    # --- missing artwork (per movie) -------------------------------------------
    layout = [_dict(item) for item in _list(plan.get("layout"))]
    missing_lists: List[List[str]] = []
    if layout:
        for item in layout:
            missing_lists.append(sorted({str(a) for a in _list(item.get("missing_art")) if a}))
    else:
        for movie in movies:
            have = set(movie.main.artwork_types)
            missing_lists.append([k for k, _ in ART_BUCKETS if k not in have])
    art_counts: Dict[str, int] = {}
    for missing in missing_lists:
        for art in missing:
            art_counts[art] = art_counts.get(art, 0) + 1
    art_known = [k for k, _ in ART_BUCKETS]
    art_rows = [(k, label) for k, label in ART_BUCKETS] + [
        (k, k.replace("-", " ").capitalize()) for k in sorted(art_counts) if k not in art_known]
    art_basis = len(missing_lists)
    missing_art = [{"key": k, "label": label, "count": art_counts.get(k, 0),
                    "percent": _percent(art_counts.get(k, 0), art_basis)} for k, label in art_rows]
    missing_any = sum(1 for m in missing_lists if m)

    # --- duplicates ------------------------------------------------------------
    dup_groups = [g for g in (_dict(x) for x in raw_groups)
                  if (g.get("kind") or "duplicate") == "duplicate"]
    if raw_groups or "groups" in plan:
        auto = [g for g in dup_groups if g.get("status") == "auto"]
        review = [g for g in dup_groups if g.get("status") != "auto"]
        duplicates = {
            "groups": len(dup_groups),
            "auto_groups": len(auto),
            "review_groups": len(review),
            "copies_to_remove": sum(1 for g in dup_groups for m in _list(g.get("members"))
                                    if _dict(m).get("action") == "remove"),
            "bytes": sum(_size(g.get("reclaim_bytes")) for g in dup_groups),
            "auto_bytes": sum(_size(g.get("reclaim_bytes")) for g in auto),
            "review_bytes": sum(_size(g.get("reclaim_bytes")) for g in review),
            "possible_groups": sum(1 for x in raw_groups
                                   if _dict(x).get("kind") == "possible"),
            "source": "groups",
        }
    else:
        duplicates = {
            "groups": _pos_int(summary.get("duplicate_groups")) or 0,
            "auto_groups": _pos_int(summary.get("duplicate_auto")) or 0,
            "review_groups": _pos_int(summary.get("duplicate_review")) or 0,
            "copies_to_remove": _pos_int(summary.get("copies_to_remove")) or 0,
            "bytes": _size(summary.get("duplicate_bytes")),
            "auto_bytes": 0,
            "review_bytes": 0,
            "possible_groups": _pos_int(summary.get("possible_groups")) or 0,
            "source": "summary" if "duplicate_bytes" in summary else "none",
        }

    # --- problems from the video check -------------------------------------------
    flagged: Dict[str, set] = {}
    for flag in (_dict(x) for x in _list(plan.get("quality_flags"))):
        problem = _str(flag.get("problem"))
        if problem:
            flagged.setdefault(problem, set()).add(str(flag.get("unit_id") or ""))
    problem_known = [k for k, _ in PROBLEM_BUCKETS]
    problems = [{"key": k, "label": label, "count": len(flagged.get(k, ()))}
                for k, label in list(PROBLEM_BUCKETS) + [
                    (k, k.replace("_", " ").capitalize()) for k in sorted(flagged)
                    if k not in problem_known]]

    # --- totals ------------------------------------------------------------------
    runtime_values = [m.main.duration or m.best.duration for m in movies]
    runtime_s = math.fsum(v for v in runtime_values if v)
    totals = {
        "movies": len(movies),
        "copies": n_copies,
        "video_files": sum(c.video_files for c in ordered),
        "video_bytes": int(video_bytes),
        "files": int(all_files),
        "bytes": int(all_bytes),
        "runtime_hours": round(runtime_s / 3600.0, 1),
        "runtime_known_movies": sum(1 for v in runtime_values if v),
        "checked_copies": sum(1 for c in ordered if c.probed),
        "unchecked_copies": sum(1 for c in ordered if not c.probed),
        "quality_from_names": sum(1 for c in ordered if c.quality_from == "name"),
        "hdr_copies": len(hdr_copies),
        "collections": len(collection_rows),
        "missing_art_movies": missing_any,
        "upgrade_candidates": len(upgrades_all),
        "upgrade_candidates_sd": sd_upgrades,
        "space_hogs": len(hogs_all),
        "space_hogs_extra_bytes": int(hogs_extra),
        "duplicate_bytes": int(duplicates["bytes"]),
    }

    result: Dict[str, Any] = {
        "kind": INSIGHTS_KIND,
        "version": INSIGHTS_VERSION,
        "plan_created_at": _str(plan.get("created_at")),
        "root": _str(plan.get("root")) or _str(scan.get("root")),
        "probed": totals["checked_copies"] > 0,
        "totals": totals,
        "highlights": [],
        "quality": quality,
        "codecs": codecs,
        "hdr": hdr,
        "audio": audio,
        "decades": decades,
        "biggest": biggest,
        "upgrade_candidates": upgrades_all[:UPGRADES_CAP],
        "space_hogs": hogs_all[:SPACE_HOGS_COUNT],
        "bitrate_by_quality": bitrate_by_quality,
        "collections": collection_rows[:COLLECTIONS_COUNT],
        "missing_art": missing_art,
        "duplicates": duplicates,
        "problems": problems,
    }
    result["highlights"] = build_highlights(result)
    return result


# ---------------------------------------------------------------------------
# Highlights: short, plain-English sentences
# ---------------------------------------------------------------------------

def build_highlights(ins: Dict[str, Any]) -> List[str]:
    """A few friendly sentences about the library, most interesting first."""
    totals = ins["totals"]
    out: List[str] = []
    movies, copies = totals["movies"], totals["copies"]
    if not copies:
        return ["No movies were found in this scan."]

    if not totals["checked_copies"]:
        out.append("The video files weren't checked in this scan, so picture quality "
                   "comes from the file names.")

    size = totals["bytes"] or totals["video_bytes"]
    if copies > movies:
        out.append("You have {} ({}) using {}.".format(
            _plural(movies, "movie"), _plural(copies, "copy", "copies"), format_bytes(size)))
    else:
        out.append("You have {} using {}.".format(_plural(movies, "movie"), format_bytes(size)))

    by_key = {row["key"]: row for row in ins["quality"]}
    known = [row for row in ins["quality"] if row["key"] != "unknown" and row["count"]]
    if known:
        top = sorted(known, key=lambda r: (-r["count"], -_QUALITY_RANK[r["key"]]))[0]
        out.append("{}% of your library is {}.".format(
            _whole_percent(top["count"], copies), top["label"]))
        four_k = by_key["4k"]["count"] + by_key["4k_hdr"]["count"]
        if four_k and top["key"] not in ("4k", "4k_hdr"):
            text = "{}% is 4K ({})".format(_whole_percent(four_k, copies),
                                           _plural(four_k, "file"))
            if totals["hdr_copies"]:
                text += ", and {} {} HDR".format(_plural(totals["hdr_copies"], "file"),
                                                 "has" if totals["hdr_copies"] == 1 else "have")
            out.append(text + ".")
        elif totals["hdr_copies"]:
            out.append("{} {} HDR.".format(_plural(totals["hdr_copies"], "file"),
                                           "has" if totals["hdr_copies"] == 1 else "have"))

    dup = ins["duplicates"]
    if dup["bytes"] > 0:
        out.append("You could free {} by removing {}.".format(
            format_bytes(dup["bytes"]),
            _plural(dup["copies_to_remove"], "duplicate copy", "duplicate copies")
            if dup["copies_to_remove"] else "duplicate copies"))
    elif not dup["groups"] and dup["source"] != "none":
        out.append("No duplicate copies were found.")

    upgrades, sd = totals["upgrade_candidates"], totals["upgrade_candidates_sd"]
    if upgrades:
        verb = "has" if upgrades == 1 else "have"
        text = "{} only {} a copy below 1080p".format(_plural(upgrades, "movie"), verb)
        if sd and sd != upgrades:
            text += "; {:,} of them {} SD".format(sd, "is" if sd == 1 else "are")
        elif sd:
            text += " (SD)"
        out.append(text + ".")

    if totals["space_hogs"]:
        out.append("{} much bigger than usual for {} picture quality, using about {} more "
                   "than typical.".format(
                       _plural(totals["space_hogs"], "file is", "files are"),
                       "its" if totals["space_hogs"] == 1 else "their",
                       format_bytes(totals["space_hogs_extra_bytes"])))

    hours = totals["runtime_hours"]
    if hours >= 1 and totals["runtime_known_movies"] * 2 >= movies:
        prefix = "Watching everything back to back would take {}about ".format(
            "at least " if totals["runtime_known_movies"] < movies else "")
        days = hours / 24.0
        if days >= 2:
            out.append(prefix + "{:,} days ({:,} hours).".format(int(days + 0.5), int(hours + 0.5)))
        else:
            out.append(prefix + "{}.".format(_plural(int(hours + 0.5), "hour")))

    decades = [row for row in ins["decades"] if row["decade"] is not None and row["count"]]
    if decades:
        top = sorted(decades, key=lambda r: (-r["count"], -r["decade"]))[0]
        out.append("Most of your movies are from the {} ({}).".format(
            top["label"], _plural(top["count"], "movie")))

    if ins["collections"]:
        top = ins["collections"][0]
        out.append("Your biggest collection is {}, with {}.".format(
            top["name"], _plural(top["count"], "movie")))

    if ins["biggest"]:
        top = ins["biggest"][0]
        out.append("Your biggest file is {} at {}.".format(
            _display(top["title"], top["year"]), format_bytes(top["size_bytes"])))

    hevc = next(row for row in ins["codecs"] if row["key"] == "hevc")
    if hevc["count"]:
        out.append("{}% of your files use HEVC (H.265), a format that saves space.".format(
            _whole_percent(hevc["count"], copies)))

    if totals["missing_art_movies"]:
        no_poster = next(row for row in ins["missing_art"] if row["key"] == "poster")["count"]
        text = "{} missing some artwork".format(
            _plural(totals["missing_art_movies"], "movie is", "movies are"))
        if no_poster:
            text += "; {:,} {} no poster".format(no_poster, "has" if no_poster == 1 else "have")
        out.append(text + ".")

    unchecked = totals["unchecked_copies"]
    if totals["checked_copies"] and unchecked:
        out.append("{} couldn't be checked, so some of {} details are missing.".format(
            _plural(unchecked, "file"), "its" if unchecked == 1 else "their"))

    return out[:HIGHLIGHTS_CAP]


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

def resolve_paths(target: str, out: Optional[str] = None) -> Tuple[str, str, str]:
    """(report dir, plan.json, insights.json) for a report folder or a plan.json path."""
    target = os.path.abspath(os.path.expanduser(target))
    if os.path.isdir(target):
        report_dir, plan_path = target, os.path.join(target, PLAN_NAME)
        if not os.path.isfile(plan_path):
            if os.path.isfile(os.path.join(target, "tv-plan.json")):
                raise UsageError("This is a TV report. Library insights are for movie "
                                 "libraries for now.")
            raise UsageError("There is no plan.json in {}. Run a scan first.".format(target))
    elif os.path.isfile(target):
        report_dir, plan_path = os.path.dirname(target), target
    else:
        raise UsageError("Can't find the report folder {}.".format(target))
    if out:
        out_path = os.path.abspath(os.path.expanduser(out))
        if os.path.isdir(out_path):
            out_path = os.path.join(out_path, OUTPUT_NAME)
    else:
        out_path = os.path.join(report_dir, OUTPUT_NAME)
    return report_dir, plan_path, out_path


def load_plan(plan_path: str) -> Dict[str, Any]:
    try:
        with open(plan_path, "r", encoding="utf-8") as handle:
            plan = json.load(handle)
    except (OSError, UnicodeDecodeError) as exc:
        raise UsageError("Can't read {}: {}".format(plan_path, exc))
    except ValueError:
        raise UsageError("{} is damaged or incomplete (it isn't valid JSON). "
                         "Run the scan again.".format(plan_path))
    if not isinstance(plan, dict) or not isinstance(plan.get("scan"), dict):
        raise UsageError("{} doesn't look like a Plex Fixer movie plan.".format(plan_path))
    return plan


def dumps(insights: Dict[str, Any]) -> str:
    return json.dumps(insights, indent=2, ensure_ascii=False, allow_nan=False) + "\n"


def write_insights(insights: Dict[str, Any], out_path: str) -> None:
    """Write atomically: a temp file next to the target, then one rename."""
    folder = os.path.dirname(out_path) or "."
    os.makedirs(folder, exist_ok=True)
    text = dumps(insights)
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=folder,
                                         prefix=".insights-", suffix=".tmp", delete=False)
    try:
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(handle.name, out_path)
    except BaseException:
        try:
            os.unlink(handle.name)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

class _Events:
    """--json-progress events: one JSON object per line, flushed; never raises."""

    def __init__(self, stream: Optional[TextIO]):
        self.stream = stream
        self.finished = False
        self._lock = threading.Lock()
        self._last = 0.0

    def emit(self, record: Dict[str, Any]) -> None:
        if self.stream is None:
            return
        line = json.dumps(record, ensure_ascii=True, separators=(",", ":"), default=str)
        with self._lock:
            try:
                self.stream.write(line + "\n")
                self.stream.flush()
            except (OSError, ValueError):
                self.stream = None

    def phase(self, message: str) -> None:
        self.emit({"event": "phase", "phase": PHASE, "message": message})

    def progress(self, done: int, total: int, message: str) -> None:
        now = time.monotonic()
        if done < total and now - self._last < 0.1:
            return
        self._last = now
        self.emit({"event": "progress", "phase": PHASE, "done": int(done), "total": int(total),
                   "message": message})

    def log(self, level: str, message: str) -> None:
        self.emit({"event": "log", "level": level, "message": message})

    def done(self, **fields: Any) -> None:
        if not self.finished:
            self.finished = True
            record = {"event": "done", "command": COMMAND, "exit": 0}
            record.update(fields)
            self.emit(record)

    def error(self, exit_code: int, message: str) -> None:
        if not self.finished:
            self.finished = True
            self.emit({"event": "error", "command": COMMAND, "exit": int(exit_code),
                       "message": message})


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise UsageError("Command line problem: {}.".format(message))


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="python3 -m plexfixer.insights",
                     description="Work out library insights (sizes, picture quality, "
                                 "upgrade ideas) from a scan's plan.json. Read-only.")
    parser.add_argument("report", help="a report folder (holding plan.json) or a plan.json file")
    parser.add_argument("--out", metavar="FILE",
                        help="where to write insights.json (default: next to plan.json)")
    parser.add_argument("--json-progress", dest="json_progress", action="store_true",
                        help="stdout carries only JSON progress lines (for the Mac app)")
    return parser


def main(argv: Optional[Sequence[str]] = None, stdout: Optional[TextIO] = None,
         stderr: Optional[TextIO] = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    out_stream = stdout if stdout is not None else sys.stdout
    err_stream = stderr if stderr is not None else sys.stderr
    json_mode = "--json-progress" in args_list
    events = _Events(out_stream if json_mode else None)
    human = err_stream if json_mode else out_stream

    def say(text: str) -> None:
        try:
            human.write(text + "\n")
            human.flush()
        except (OSError, ValueError):
            pass

    try:
        if any(a in ("-h", "--help") for a in args_list):
            _parser().print_help(human)
            return 0
        args = _parser().parse_args(args_list)
        report_dir, plan_path, out_path = resolve_paths(args.report, args.out)
        events.phase("Reading the plan")
        plan = load_plan(plan_path)
        events.phase("Working out library insights")
        insights = compute_insights(
            plan, progress=lambda d, t: events.progress(d, t, "Looking at the movies"))
        events.phase("Saving insights")
        try:
            write_insights(insights, out_path)
        except OSError as exc:
            raise UsageError("Can't save {}: {}".format(out_path, exc))
        for line in insights["highlights"]:
            say("  - " + line)
            events.log("info", line)
        say("Insights saved: {}".format(out_path))
        events.done(report_dir=report_dir, plan=plan_path, result=out_path,
                    highlights=insights["highlights"], totals=insights["totals"])
        return 0
    except UsageError as exc:
        say(str(exc))
        events.error(2, str(exc))
        return 2
    except KeyboardInterrupt:
        say("Stopped before the insights were saved.")
        events.error(130, "Stopped before the insights were saved.")
        return 130
    except Exception as exc:  # pragma: no cover - last resort, reported in plain English
        message = "Something went wrong while working out the insights: {}".format(exc)
        say(message)
        events.error(1, message)
        return 1


if __name__ == "__main__":
    sys.exit(main())
