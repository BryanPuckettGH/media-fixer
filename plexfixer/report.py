"""Write the Plex Fixer report: report.html, plan.json and duplicates.csv.

The HTML report is what a non-technical person reads, so everything in it is
plain English. It is ONE self-contained file: inline CSS, a little inline
vanilla JavaScript (search box, open/close helpers), no network access, no
external fonts, images, stylesheets or scripts. Every value that comes from
the library (titles, folder and file names, NFO text, reasons) is
HTML-escaped, and no library data is ever placed inside the <script> block.

Choices made here (documented so the rest of the program can rely on them):

- Sizes use decimal units like Finder: 1 GB = 1,000,000,000 bytes. One
  decimal in GB from 1 GB up, otherwise MB.
- "Space you could free" = duplicate groups' `reclaim_bytes` (auto groups
  count as "auto", every other group as "needs a look") PLUS the size of
  `to_holding` operations of the other categories (junk, sample, cleanup,
  quality), skipping operations that belong to a copy a group already
  removes and operations nested inside another `to_holding` folder, so no
  byte is counted twice.
- The numbers on the summary cards are computed from the plan's lists
  (`summarize()`), never from `plan.summary`, whose keys are not part of the
  contract.
- duplicates.csv is plain UTF-8 (no BOM). `bitrate` is bits per second,
  `size_bytes` is the size of the copy's video file(s), `tier` is the
  measured label ("4K", "1080p"...) or "" when the copy was not probed.
- The date shown is `plan.created_at`; this module never reads the clock, so
  the same plan always produces byte-identical files.

write_report() writes ONLY inside out_dir and refuses an out_dir that is the
scanned library or inside it (a string comparison: it never touches the
library on disk).
"""
from __future__ import annotations

import csv
import html
import io
import json
import os
import re
import sys
import unicodedata
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import __version__
from .decide import name_tier
from .models import (
    IMAGE_EXTS,
    NFO_EXTS,
    SUBTITLE_EXTS,
    VIDEO_EXTS,
    DuplicateGroup,
    FileEntry,
    Identity,
    LayoutItem,
    Member,
    MovieUnit,
    Operation,
    Plan,
    ProbeInfo,
    QualityFlag,
    to_jsonable,
)

HTML_NAME = "report.html"
JSON_NAME = "plan.json"
CSV_NAME = "duplicates.csv"

CSV_HEADER = (
    "group", "title", "year", "edition", "action", "reason", "tier", "width", "height",
    "size_bytes", "bitrate", "codec", "duration_s", "relpath", "status",
)

# Section headings, in the order they appear in report.html.
SECTION_TITLES = (
    "Summary",
    "Duplicate movies",
    "Possible duplicates",
    "Very low quality and unreadable files",
    "New folder layout",
    "Junk and sample files",
    "Needs an online lookup or missing artwork",
    "Left alone",
)

# Member action -> (badge text, css class)
_BADGES = {
    "keep": ("KEEP", "keep"),
    "remove": ("REMOVE", "remove"),
    "review": ("CHECK", "check"),
}
_ACTION_ORDER = {"keep": 0, "review": 1, "remove": 2}

# Why a duplicate group needs a look, in plain English (by decide.py flag).
FLAG_TEXT = {
    "4k_and_1080p": ("Plex can shrink 4K for phones and older TVs, but that is heavy work "
                     "for the server. Many people keep both."),
    "duration_mismatch": ("These copies are different lengths, so one may be an extended cut "
                          "or a different movie."),
    "tie": ("The copies look equally good, so the one to keep was picked on small details "
            "such as artwork and file size. Either is fine."),
    "duration_differs": ("The copies are a few minutes apart in length, so one may be a "
                         "different cut (for example a director's cut). Check before removing."),
    "unreadable_member": ("One copy could not be read. It may be damaged or not fully "
                          "downloaded."),
    "not_probed": ("At least one copy was not checked, so its quality is only a guess from "
                   "its name."),
}
_FLAG_ORDER = ("4k_and_1080p", "duration_mismatch", "duration_differs", "unreadable_member", "not_probed", "tie")

POSSIBLE_TEXT = ("These have very similar names and lengths, but nothing proves they are the "
                 "same movie, so nothing is marked for removal. Compare them and decide.")
LOW_CONFIDENCE_TEXT = ("These copies were matched by their names only (no movie ID), so make "
                       "sure they really are the same movie.")
GENERIC_REVIEW_TEXT = "Plex Fixer was not sure enough to decide this one on its own."

# Identity notes from identify.py, reworded for the reader.
_NOTE_TEXT = {
    "nfo may be for a different movie": ("The movie info file (.nfo) of one copy may describe a "
                                         "different movie."),
    "runtime does not match nfo": ("The length of one copy does not match its movie info "
                                   "file (.nfo)."),
}

# Quality problems: (problem, heading, explanation). Unknown problems still show.
_PROBLEMS = (
    ("very_low_resolution", "Very low resolution", None),  # explanation depends on settings
    ("unreadable", "Can't be read",
     "The video file could not be opened. It may be damaged or not fully downloaded."),
    ("no_video_stream", "No picture in the file",
     "The file opened, but there is no video picture in it."),
    ("tiny_video", "Very small file", "The video file is very small for a whole movie."),
    ("suspected_sample", "Looks like a sample clip",
     "Very small and short, so it is probably a preview clip, not the movie."),
)
_SUGGESTED = {
    "remove": ("REMOVE", "remove", "A better copy of this movie is already in your library."),
    "replace": ("REPLACE", "check", "This is your only copy. Look for a better version."),
    "review": ("CHECK", "check", "Have a look and decide."),
}

ART_LABELS = {
    "poster": "Poster", "fanart": "Fan art", "banner": "Banner", "clearart": "Clear art",
    "clearlogo": "Clear logo", "discart": "Disc art", "landscape": "Landscape",
    "keyart": "Key art", "thumb": "Thumbnail",
}

_CODECS = {
    "h264": "H.264", "hevc": "HEVC (H.265)", "h265": "HEVC (H.265)", "av1": "AV1",
    "mpeg4": "MPEG-4", "mpeg2video": "MPEG-2", "mpeg1video": "MPEG-1", "vc1": "VC-1",
    "vp9": "VP9", "vp8": "VP8", "wmv3": "WMV", "msmpeg4v3": "DivX 3", "theora": "Theora",
}

_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December")

_GB = 1000 ** 3
_MB = 1000 ** 2

# Control characters (except tab) and lone surrogates are replaced before escaping
# so the report always encodes as UTF-8.
_UNSAFE_CHARS = re.compile("[\x00-\x08\x0a-\x1f\x7f\ud800-\udfff]")
_DIGIT_RUNS = re.compile(r"(\d+)")


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def write_report(plan: Plan, out_dir: str) -> Dict[str, str]:
    """Write report.html, plan.json and duplicates.csv into out_dir.

    Returns {"html": path, "json": path, "csv": path} (absolute paths).
    Everything is rendered before anything is written, and each file is
    written through a temporary file in out_dir and then renamed, so a
    failure never leaves half-written files. Raises ValueError when out_dir is
    the scanned library or inside it.
    """
    out_dir = os.path.abspath(out_dir)
    if _is_inside(out_dir, plan.root):
        raise ValueError("The report folder must not be inside the movie library. "
                         "Choose a folder outside it.")
    texts = (
        ("html", HTML_NAME, render_html(plan)),
        ("json", JSON_NAME, render_json(plan)),
        ("csv", CSV_NAME, render_csv(plan)),
    )
    os.makedirs(out_dir, exist_ok=True)
    paths: Dict[str, str] = {}
    for key, name, text in texts:
        path = os.path.join(out_dir, name)
        _write_text(path, text)
        paths[key] = path
    return paths


def render_json(plan: Plan) -> str:
    """plan.json: models.to_jsonable(plan), written compactly (no indent).

    Compact separators keep a 10,000-movie plan near a third of its
    pretty-printed size; JSON readers (the Mac app's JSONDecoder, json.load)
    do not care about the whitespace.

    Non-ASCII titles are written as-is; if some name cannot be encoded as
    UTF-8 (odd bytes from a network share), everything is written ASCII-escaped
    instead so the names still round-trip exactly.
    """
    data = to_jsonable(plan)
    text = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        text = json.dumps(data, separators=(",", ":"), ensure_ascii=True)
    return text + "\n"


def render_csv(plan: Plan) -> str:
    """duplicates.csv: one row per member of every group (duplicates and possibles)."""
    units = {u.id: u for u in plan.scan.units}
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(CSV_HEADER)
    for group in _sorted_groups(plan.groups):
        for member in _sorted_members(group.members, units):
            writer.writerow(_csv_row(group, member, units.get(member.unit_id)))
    return buf.getvalue()


def render_html(plan: Plan) -> str:
    """The whole report.html as one string (pure function of the plan)."""
    ctx = _Context(plan)
    parts = [
        _html_head(ctx),
        _page_header(ctx),
        '<main class="wrap">',
        _summary_section(ctx),
        _duplicates_section(ctx),
        _possible_section(ctx),
        _quality_section(ctx),
        _layout_section(ctx),
        _junk_section(ctx),
        _lookup_section(ctx),
        _left_alone_section(ctx),
        "</main>",
        _page_footer(ctx),
        "<script>" + _JS + "</script>",
        "</body>",
        "</html>",
    ]
    return "\n".join(parts) + "\n"


def summarize(plan: Plan) -> Dict[str, Any]:
    """The numbers shown on the summary cards, computed from the plan's lists."""
    dups = [g for g in plan.groups if g.kind != "possible"]
    possibles = [g for g in plan.groups if g.kind == "possible"]
    removed = _removed_unit_ids(plan.groups)
    free_auto = sum(max(g.reclaim_bytes, 0) for g in plan.groups if g.status == "auto")
    free_review = sum(max(g.reclaim_bytes, 0) for g in plan.groups if g.status != "auto")
    dup_bytes = free_auto + free_review
    held = _holding_ops(plan.operations)
    held_srcs = {op.src for op in held}
    cleanup_counts = {"junk": 0, "sample": 0, "artwork": 0, "other": 0}
    cleanup_bytes = 0
    for op in held:
        bucket = _cleanup_bucket(op.category)
        if bucket:
            cleanup_counts[bucket] += 1
        if op.category == "duplicate" or (op.unit_id and op.unit_id in removed):
            continue
        if _has_held_ancestor(op.src, held_srcs):
            continue
        size = max(op.size_bytes, 0)
        cleanup_bytes += size
        if op.status == "auto":
            free_auto += size
        else:
            free_review += size
    flagged = {f.unit_id for f in plan.quality_flags}
    return {
        "free_auto_bytes": free_auto,
        "free_review_bytes": free_review,
        "duplicate_bytes": dup_bytes,
        "cleanup_bytes": cleanup_bytes,
        "duplicate_groups": len(dups),
        "duplicate_auto": sum(1 for g in dups if g.status == "auto"),
        "duplicate_review": sum(1 for g in dups if g.status != "auto"),
        "copies_to_remove": sum(1 for g in dups for m in g.members if m.action == "remove"),
        "possible_groups": len(possibles),
        "low_quality_movies": len(flagged),
        "very_low_resolution": sum(1 for f in plan.quality_flags
                                   if f.problem == "very_low_resolution"),
        "unreadable": sum(1 for f in plan.quality_flags
                          if f.problem in ("unreadable", "no_video_stream")),
        "junk_files": cleanup_counts["junk"],
        "sample_files": cleanup_counts["sample"],
        "spare_artwork_files": cleanup_counts["artwork"],
        "other_cleanup_files": cleanup_counts["other"],
        "cleanup_files": sum(cleanup_counts.values()),
        "movies": len(plan.layout),
        "folders_to_tidy": sum(1 for item in plan.layout if item.changed),
        "collections": len(plan.collections),
        "collection_names": sorted(plan.collections, key=_natural_key),
        "missing_art_movies": sum(1 for item in plan.layout if item.missing_art),
        "needs_lookup": len(plan.needs_lookup),
    }


# ---------------------------------------------------------------------------
# Formatting helpers (public: handy for cli and tests)
# ---------------------------------------------------------------------------

def format_size(num_bytes: Optional[int]) -> str:
    """Size as Finder shows it: "4.2 GB" (one decimal from 1 GB), else "850 MB"."""
    if num_bytes is None or num_bytes < 0:
        return "unknown size"
    if num_bytes == 0:
        return "0 MB"
    mb = num_bytes / _MB
    if num_bytes >= _GB or mb >= 999.5:
        return "{:,.1f} GB".format(num_bytes / _GB)
    if mb >= 9.95:
        return "{:,.0f} MB".format(mb)
    if mb >= 0.05:
        return "{:.1f} MB".format(mb)
    return "under 0.1 MB"


def format_bitrate(bits_per_second: Optional[int]) -> str:
    """Bitrate in megabits per second ("9.8 Mb/s"); "-" when unknown."""
    if not bits_per_second or bits_per_second <= 0:
        return "-"
    mbps = bits_per_second / 1e6
    if mbps < 0.05:
        return "under 0.1 Mb/s"
    return "{:.1f} Mb/s".format(mbps)


def format_duration(seconds: Optional[float]) -> str:
    """Running time as h:mm ("2:05"); under a minute as "45 sec"; "-" when unknown."""
    if seconds is None or seconds != seconds or seconds < 0:
        return "-"
    if seconds < 59.5:
        return "{} sec".format(int(round(seconds)))
    minutes = int(round(seconds / 60.0))
    return "{}:{:02d}".format(minutes // 60, minutes % 60)


def format_codec(codec: Optional[str]) -> str:
    """Friendly video codec name ("hevc" -> "HEVC (H.265)")."""
    if not codec:
        return "-"
    return _CODECS.get(codec.lower(), codec.upper())


def format_resolution(probe: Optional[ProbeInfo], name_quality: Optional[str] = None) -> str:
    """"4K 3840x1600", "Can't be read", or "Not checked" (with the name's guess)."""
    label, dims = _resolution_parts(probe, name_quality)
    return "{} {}".format(label, dims).strip()


def search_key(text: str) -> str:
    """Normalised text for the search box: lower case, no accents, letters and digits only.

    The JavaScript in the page normalises what the user types the same way,
    so "x-men", "X Men" and "xmen" all find "X-Men".
    """
    text = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(ch for ch in text if ch.isalnum() and not unicodedata.combining(ch))


def format_date(created_at: str) -> Tuple[str, str]:
    """("November 7, 2026", "5:56 PM") from an ISO timestamp; (raw, "") if unparseable."""
    raw = (created_at or "").strip()
    try:
        moment = datetime.fromisoformat(raw[:-1] + "+00:00" if raw.endswith("Z") else raw)
    except ValueError:
        return raw, ""
    day = "{} {}, {}".format(_MONTHS[moment.month - 1], moment.day, moment.year)
    hour = moment.hour % 12 or 12
    clock = "{}:{:02d} {}".format(hour, moment.minute, "AM" if moment.hour < 12 else "PM")
    return day, clock


# ---------------------------------------------------------------------------
# Small internal helpers
# ---------------------------------------------------------------------------

def _e(value: Any) -> str:
    """HTML-escape any value (text and attributes) after removing unsafe characters."""
    text = "" if value is None else str(value)
    return html.escape(_UNSAFE_CHARS.sub("�", text), quote=True)


def _num(n: int) -> str:
    """Whole number with thousands separators."""
    return "{:,}".format(n)


def _plural(n: int, singular: str, plural: Optional[str] = None) -> str:
    """"1 movie", "3 movies", "2 copies"."""
    word = singular if n == 1 else (plural or singular + "s")
    return "{} {}".format(_num(n), word)


def _char_class(ch: str) -> int:
    """Finder-like order of character kinds: spaces, punctuation, symbols, digits, letters."""
    if ch.isspace():
        return 0
    category = unicodedata.category(ch)
    if category.startswith("P"):
        return 1
    if category.startswith("S"):
        return 2
    return 4


def _natural_key(text: str) -> Tuple[Any, ...]:
    """Sort key like Finder: case- and accent-insensitive, numbers compared as numbers,
    punctuation before digits before letters ("X-Men" < "X2" < "Xanadu", "2" < "10")."""
    folded = unicodedata.normalize("NFKD", text.casefold())
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    parts = _DIGIT_RUNS.split(folded)
    key: List[Tuple[int, int, str]] = []
    for index, part in enumerate(parts):
        if index % 2:          # odd indices are the digit runs
            key.append((3, int(part), part))
        else:
            key.extend((_char_class(ch), 0, ch) for ch in part)
    return (tuple(key), text)


def _basename(relpath: str) -> str:
    """Last component of a "/" relative path."""
    return relpath.rstrip("/").rsplit("/", 1)[-1] if relpath else ""


def _parent(relpath: str) -> str:
    """Parent of a "/" relative path ("" for top-level entries)."""
    return relpath.rsplit("/", 1)[0] if "/" in relpath else ""


def _ancestors(relpath: str) -> Iterable[str]:
    """Every parent folder of a relative path, nearest first."""
    path = _parent(relpath)
    while path:
        yield path
        path = _parent(path)


def _has_held_ancestor(relpath: Optional[str], held: Set[str]) -> bool:
    """True when a folder above relpath is itself moved to holding."""
    return bool(relpath) and any(a in held for a in _ancestors(relpath or ""))


def _is_inside(path: str, folder: str) -> bool:
    """True when path is folder or inside it. Pure string check: no disk access."""
    if not folder:
        return False
    p = os.path.normcase(os.path.abspath(path))
    f = os.path.normcase(os.path.abspath(folder))
    if sys.platform == "darwin":       # macOS volumes are usually case-insensitive
        p, f = p.casefold(), f.casefold()
    f = f.rstrip(os.sep) or os.sep
    return p == f or p.startswith(f if f.endswith(os.sep) else f + os.sep)


def _write_text(path: str, text: str) -> None:
    """Write text as UTF-8 via a temporary file next to path, then rename it into place."""
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8", errors="replace", newline="") as fh:
            fh.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _removed_unit_ids(groups: Sequence[DuplicateGroup]) -> Set[str]:
    """Unit ids that some group suggests removing."""
    return {m.unit_id for g in groups for m in g.members if m.action == "remove"}


# to_holding categories shown in the "Junk and sample files" section, by bucket.
# "duplicate" and "quality" removals are shown in their own sections instead.
_CLEANUP_BUCKETS = {"junk": "junk", "sample": "sample", "cleanup": "artwork",
                    "artwork": "artwork"}
_OWN_SECTION_CATEGORIES = ("duplicate", "quality")


def _cleanup_bucket(category: str) -> Optional[str]:
    """Which junk-section bucket a to_holding category belongs to (None: another section)."""
    if category in _OWN_SECTION_CATEGORIES:
        return None
    return _CLEANUP_BUCKETS.get(category, "other")


def _holding_ops(operations: Sequence[Operation]) -> List[Operation]:
    """to_holding operations, one per source path, sorted by path."""
    seen: Dict[str, Operation] = {}
    for op in operations:
        if op.op == "to_holding" and op.src and op.src not in seen:
            seen[op.src] = op
    return [seen[src] for src in sorted(seen, key=_natural_key)]


def _group_sort_key(group: DuplicateGroup) -> Tuple[Any, ...]:
    return (_natural_key(group.title or ""), group.year or 0, group.edition or "", group.group_id)


def _sorted_groups(groups: Sequence[DuplicateGroup]) -> List[DuplicateGroup]:
    """Duplicate groups first, then possible ones; each A-Z by title."""
    return sorted(groups, key=lambda g: (g.kind == "possible",) + _group_sort_key(g))


def _unit_tier(unit: Optional[MovieUnit]) -> int:
    return unit.probe.tier if unit and unit.probe and unit.probe.ok else 0


def _known_tier(unit: Optional[MovieUnit]) -> int:
    """Measured tier, else the one in the names (0 = unknown)."""
    if unit is None:
        return 0
    return _unit_tier(unit) or (name_tier(unit) if unit.probe is None else 0)


def _sorted_members(members: Sequence[Member], units: Dict[str, MovieUnit]) -> List[Member]:
    """KEEP first, then CHECK, then REMOVE; higher resolution first; then by path."""
    return sorted(members, key=lambda m: (_ACTION_ORDER.get(m.action, 3),
                                          -_unit_tier(units.get(m.unit_id)), m.unit_id))


def _csv_row(group: DuplicateGroup, member: Member, unit: Optional[MovieUnit]) -> List[Any]:
    """One duplicates.csv row (see CSV_HEADER)."""
    probe = unit.probe if unit else None
    duration = probe.duration_s if probe else None
    return [
        group.group_id, group.title, "" if group.year is None else group.year,
        group.edition or "", member.action, member.reason,
        probe.tier_label if probe else "",
        probe.width if probe else "", probe.height if probe else "",
        unit.video_bytes if unit else "",
        probe.bit_rate if probe and probe.bit_rate else "",
        (probe.video_codec or "") if probe else "",
        "" if duration is None else round(duration, 3),
        unit.videos[0].relpath if unit and unit.videos else member.unit_id,
        group.status,
    ]


def _resolution_parts(probe: Optional[ProbeInfo],
                      name_quality: Optional[str] = None) -> Tuple[str, str]:
    """(label, detail) for a copy's real resolution."""
    if probe is None:
        if name_quality:
            return name_quality, "(from the name, not checked)"
        return "Not checked", ""
    if not probe.ok:
        return "Can't be read", ""
    label = probe.tier_label if probe.tier_label and probe.tier_label != "unknown" else "Unknown"
    dims = "{}×{}".format(probe.width, probe.height) if probe.width and probe.height else ""
    return label, dims


def _file_type(name: str) -> str:
    """"video", "image", "text", "sub" or "file" for the folder-tree icons."""
    ext = os.path.splitext(name)[1].lower()
    if ext in VIDEO_EXTS:
        return "video"
    if ext in IMAGE_EXTS:
        return "image"
    if ext in SUBTITLE_EXTS:
        return "sub"
    if ext in NFO_EXTS or ext == ".txt":
        return "text"
    return "file"


def _cap(text: str) -> str:
    """Capitalise the first letter only."""
    return text[:1].upper() + text[1:] if text else text


class _Context:
    """Lookups shared by the section renderers."""

    def __init__(self, plan: Plan):
        self.plan = plan
        self.units: Dict[str, MovieUnit] = {u.id: u for u in plan.scan.units}
        self.stats = summarize(plan)
        self.moves: Dict[str, str] = {}
        for op in plan.operations:
            if op.op == "move" and op.src and op.dst and op.src not in self.moves:
                self.moves[op.src] = op.dst
        self.held: Set[str] = {op.src for op in _holding_ops(plan.operations) if op.src}
        self.rmdirs: Set[str] = {op.src for op in plan.operations
                                 if op.op == "rmdir_if_empty" and op.src}

    def identity(self, unit_id: str) -> Optional[Identity]:
        return self.plan.identities.get(unit_id)

    def title_parts(self, unit_id: str) -> Tuple[str, Optional[int], Optional[str]]:
        """(title, year, edition) for a unit: identity first, then the parsed names."""
        ident = self.identity(unit_id)
        if ident and ident.title:
            return ident.title, ident.year, ident.edition
        unit = self.units.get(unit_id)
        if unit:
            for parsed in (unit.parsed_folder, unit.parsed_file):
                if parsed and parsed.title:
                    return parsed.title, parsed.year, parsed.edition
        return _basename(unit_id) or unit_id, None, None

    def is_held(self, relpath: str) -> bool:
        """True when this file (or a folder above it) goes to the holding folder."""
        return relpath in self.held or _has_held_ancestor(relpath, self.held)


def _title_html(title: str, year: Optional[int], edition: Optional[str]) -> str:
    """Title (Year) [edition] as HTML."""
    out = '<span class="tt">{}</span>'.format(_e(title))
    if year:
        out += ' <span class="yr">({})</span>'.format(_e(year))
    if edition:
        out += ' <span class="ed">{}</span>'.format(_e(edition))
    return out


def _search_terms(*texts: Any) -> str:
    """Space-separated search keys (spaces never occur in a normalised query)."""
    keys = [search_key(str(t)) for t in texts if t not in (None, "")]
    return " ".join(k for k in keys if k)


def _key_attr(*texts: Any) -> str:
    """data-t search attribute for an element."""
    return ' data-t="{}"'.format(_e(_search_terms(*texts)))


def _count(n: int) -> str:
    return '<span class="count">{}</span>'.format(_num(n))


def _section(sec_id: str, title: str, count: int, body: str, open_: bool = False) -> str:
    """One collapsible report section with its count in the heading."""
    return ('<details class="sec" id="{id}"{op}>\n<summary><h2>{t} {c}</h2>'
            '<span class="hits" aria-live="polite"></span></summary>\n'
            '<div class="sec-body">\n{b}\n</div>\n</details>').format(
                id=sec_id, op=" open" if open_ else "", t=_e(title), c=_count(count), b=body)


def _sub(title: str, count: int, body: str, hint: str = "", open_: bool = True,
         sub_id: str = "") -> str:
    """A collapsible sub-group inside a section (hidden by search when empty).

    title and hint are plain text (escaped here); body is ready HTML.
    """
    hint_html = '<p class="hint">{}</p>'.format(_e(hint)) if hint else ""
    id_attr = ' id="{}"'.format(sub_id) if sub_id else ""
    return ('<details class="sub fwrap"{id}{op}><summary><h3>{t} {c}</h3></summary>'
            '{h}{b}</details>').format(id=id_attr, op=" open" if open_ else "", t=_e(title),
                                       c=_count(count), h=hint_html, b=body)


def _empty(text: str) -> str:
    return '<p class="empty">{}</p>'.format(_e(text))


def _path_html(relpath: str) -> str:
    """A relative path in small monospace: folder part normal, file name muted."""
    folder, name = _parent(relpath), _basename(relpath)
    if not folder:
        return '<span class="path">{}</span>'.format(_e(name))
    return '<span class="path">{}/<span class="fn">{}</span></span>'.format(_e(folder), _e(name))


def _unit_path(unit: Optional[MovieUnit], unit_id: str) -> str:
    """Relative path of a unit's main video (falls back to the unit id)."""
    if unit and unit.videos:
        return unit.videos[0].relpath
    return unit_id


# ---------------------------------------------------------------------------
# Page frame
# ---------------------------------------------------------------------------

def _library_name(plan: Plan) -> str:
    root = (plan.root or "").replace("\\", "/").rstrip("/")
    return _basename(root) or root or "your library"


def _html_head(ctx: _Context) -> str:
    day, _clock = format_date(ctx.plan.created_at)
    title = "Plex Fixer report for {} - {}".format(_library_name(ctx.plan), day)
    return ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            '<meta name="color-scheme" content="light dark">\n'
            '<title>{}</title>\n<style>{}</style>\n</head>\n<body>').format(_e(title), _CSS)


def _page_header(ctx: _Context) -> str:
    plan = ctx.plan
    day, clock = format_date(plan.created_at)
    scan = plan.scan
    movies = {plan.identities[u.id].key if u.id in plan.identities else "unit:" + u.id
              for u in scan.units}
    facts = [_plural(len(movies), "movie"), _plural(scan.total_files, "file"),
             format_size(scan.total_bytes)]
    if len(scan.units) > len(movies):
        facts.insert(1, _plural(len(scan.units), "copy", "copies"))
    if clock:
        facts.insert(0, "Scanned at " + clock)
    holding = ""
    if plan.holding_dir:
        holding = (' If you approve changes later, anything marked REMOVE is first moved to '
                   'a holding folder (<span class="path">{}</span>), not deleted, so you can '
                   'check it before emptying it.').format(_e(plan.holding_dir))
    return """<header class="top">
<div class="wrap">
<p class="eyebrow">Plex Fixer</p>
<h1>Plex Fixer report for <span class="lib">{lib}</span> - {day}</h1>
<p class="facts">{facts}</p>
<p class="facts choices">{choices}</p>
<p class="path root">{root}</p>
<div class="preview"><span class="dot" aria-hidden="true"></span><p><strong>Nothing has been changed. This is a preview.</strong>{holding}</p></div>
{probe_note}
<ul class="legend">
<li><span class="badge keep">KEEP</span> stays where it is</li>
<li><span class="badge remove">REMOVE</span> suggested to clear out</li>
<li><span class="badge check">CHECK</span> your call</li>
</ul>
</div>
</header>
<div class="toolbar"><div class="wrap">
<label class="vh" for="q">Search by movie title</label>
<div class="search"><svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="8.5" cy="8.5" r="5.5"></circle><line x1="12.6" y1="12.6" x2="17" y2="17"></line></svg>
<input id="q" type="search" placeholder="Search by movie title" autocomplete="off" spellcheck="false"></div>
<span id="q-status" class="q-status" aria-live="polite"></span>
</div></div>""".format(
        lib=_e(_library_name(plan)), day=_e(day), facts=_e(" · ".join(facts)),
        choices=_e(choices_text(plan.settings)),
        root=_e(plan.root), holding=holding, probe_note=_probe_note(ctx))


def _min_quality_label(settings: Any) -> str:
    tier = int(getattr(settings, "min_tier", 480) or 0)
    return "4K" if tier == 2160 else "{}p".format(tier)


def _keep_policy(settings: Any) -> str:
    policy = str(getattr(settings, "keep_policy", "highest") or "highest").strip().lower()
    return policy if policy in ("highest", "lowest", "smallest") else "highest"


def choices_text(settings: Any) -> str:
    """The choices that shape this plan, in plain English (shown in the report header)."""
    policy = _keep_policy(settings)
    minimum = _min_quality_label(settings)
    if policy == "lowest":
        keep = "the lowest quality that is still at least {}".format(minimum)
    elif policy == "smallest":
        keep = "the smallest file that is still at least {}".format(minimum)
    else:
        keep = "the best picture"
    parts = ["Duplicates: keep " + keep]
    if getattr(settings, "quality_tags", True):
        parts.append("picture quality shown in names, like [1080p]")
    else:
        parts.append("no picture quality in names")
    id_tag = str(getattr(settings, "id_tag", "none") or "none").strip().lower()
    if id_tag == "imdb":
        parts.append("IMDb number in folder names, like {imdb-tt0078748}")
    elif id_tag == "tmdb":
        parts.append("TMDB number in folder names, like {tmdb-348}")
    else:
        parts.append("no IMDb or TMDB number in names")
    if getattr(settings, "use_collections", True):
        parts.append("series in collection folders (at least {} movies)".format(
            max(1, int(getattr(settings, "collection_min_movies", 2) or 1))))
    else:
        parts.append("no collection folders (every movie at the top level)")
    return "Your choices: " + " · ".join(parts) + "."


def _probe_note(ctx: _Context) -> str:
    """Warn when videos were not opened, so resolutions are only guesses."""
    units = ctx.plan.scan.units
    unprobed = sum(1 for u in units if u.probe is None)
    if not units or not unprobed:
        return ""
    if unprobed == len(units):
        text = ("The video files were not opened in this scan, so the resolutions shown come "
                "from the file names and may be wrong.")
    else:
        text = ("{} could not be checked, so their resolution comes from the file name."
                ).format(_plural(unprobed, "video"))
    return '<p class="warn">{}</p>'.format(_e(text))


def _page_footer(ctx: _Context) -> str:
    s = ctx.plan.settings
    if s.keep_1080p_with_4k:
        keep = "yes"
    elif getattr(s, "four_k_only", False):
        keep = "no (you chose 4K only)"
    else:
        keep = "no (not decided yet)"
    text = ("Settings: very low quality means below {}p · keep a 1080p copy next to 4K: "
            "{} · copies count as the same length within {} minutes or {:.0f}%."
            ).format(s.min_tier, keep, int(round(s.duration_tolerance_s / 60.0)),
                     s.duration_tolerance_pct * 100)
    return ('<footer class="wrap foot"><p>{}</p><p>Made by Plex Fixer {}. Every detail is also '
            'in plan.json and duplicates.csv next to this file.</p></footer>').format(
                _e(text), _e(__version__))


# ---------------------------------------------------------------------------
# 1. Summary
# ---------------------------------------------------------------------------

def _card(href: str, number: str, label: str, sub: str) -> str:
    return ('<a class="card" href="#{}"><span class="num">{}</span><span class="lbl">{}</span>'
            '<span class="cap">{}</span></a>').format(href, _e(number), _e(label), _e(sub))


def _junk_caption(st: Dict[str, Any]) -> str:
    """"4 junk, 1 sample, 1 spare picture" (zero counts left out)."""
    parts = [
        "{} junk".format(_num(st["junk_files"])) if st["junk_files"] else "",
        _plural(st["sample_files"], "sample") if st["sample_files"] else "",
        _plural(st["spare_artwork_files"], "spare picture") if st["spare_artwork_files"] else "",
        "{} other".format(_num(st["other_cleanup_files"])) if st["other_cleanup_files"] else "",
    ]
    return ", ".join(p for p in parts if p) or "nothing to clear out"


def _summary_section(ctx: _Context) -> str:
    st = ctx.stats
    more = ""
    if st["free_review_bytes"]:
        more = "+ {} more if you approve the ones that need a look".format(
            format_size(st["free_review_bytes"]))
    breakdown = "Duplicate copies {} · junk, samples and other clean-up {}".format(
        format_size(st["duplicate_bytes"]), format_size(st["cleanup_bytes"]))
    hero = ('<a class="hero" href="#sec-duplicates"><span class="lbl">Space you could free</span>'
            '<span class="num">{}</span><span class="more">{}</span><span class="cap">{}</span>'
            '</a>').format(_e(format_size(st["free_auto_bytes"])), _e(more), _e(breakdown))
    dup_sub = "{} clear-cut, {} need a look".format(_num(st["duplicate_auto"]),
                                                   _num(st["duplicate_review"]))
    if st["possible_groups"]:
        dup_sub += ", " + _plural(st["possible_groups"], "possible match", "possible matches")
    names = st["collection_names"]
    if names:
        coll_sub = ", ".join(names[:3]) + (" and more" if len(names) > 3 else "")
    else:
        coll_sub = "none needed"
    junk_total = st["cleanup_files"]
    cards = [
        _card("sec-duplicates", _num(st["duplicate_groups"]), "Duplicate movies", dup_sub),
        _card("sec-quality", _num(st["low_quality_movies"]), "Very low quality",
              "{} below {}p, {} can't be read".format(
                  _num(st["very_low_resolution"]), ctx.plan.settings.min_tier,
                  _num(st["unreadable"]))),
        _card("sec-junk", _num(junk_total), "Junk & sample files",
              _junk_caption(st)),
        _card("sec-layout", _num(st["folders_to_tidy"]), "Folders to tidy",
              "of {}".format(_plural(st["movies"], "movie"))),
        _card("sec-layout", _num(st["collections"]), "Collection folders", coll_sub),
        _card("sec-lookup", _num(st["missing_art_movies"]), "Missing artwork",
              "movies without a full set of pictures"),
        _card("sec-lookup", _num(st["needs_lookup"]), "Need online lookup",
              "could not be identified for sure"),
    ]
    return ('<section class="summary" id="sec-summary">\n<h2>Summary</h2>\n{}\n'
            '<div class="cards">\n{}\n</div>\n</section>').format(hero, "\n".join(cards))


# ---------------------------------------------------------------------------
# 2./3. Duplicates and possible duplicates
# ---------------------------------------------------------------------------

def _spec_items(unit: Optional[MovieUnit]) -> str:
    """The measured facts of one copy as a wrapping list."""
    if unit is None:
        return '<li class="res"><strong>Details not available</strong></li>'
    probe = unit.probe
    name_q = None
    for parsed in (unit.parsed_file, unit.parsed_folder):
        if parsed and parsed.quality:
            name_q = parsed.quality
            break
    label, dims = _resolution_parts(probe, name_q)
    bad = " bad" if probe is not None and not probe.ok else ""
    items = ['<li class="res{}"><strong>{}</strong>{}</li>'.format(
        bad, _e(label), ' <span class="dim">{}</span>'.format(_e(dims)) if dims else "")]
    items.append('<li title="File size">{}</li>'.format(_e(format_size(unit.video_bytes))))
    if probe is not None and probe.ok:
        if probe.bit_rate:
            items.append('<li title="Bitrate: data per second. Higher usually looks better.">'
                         '{}</li>'.format(_e(format_bitrate(probe.bit_rate))))
        if probe.video_codec:
            items.append('<li title="Video format">{}</li>'.format(
                _e(format_codec(probe.video_codec))))
        if probe.duration_s:
            items.append('<li title="Running time">{}</li>'.format(
                _e(format_duration(probe.duration_s))))
        if probe.hdr:
            items.append('<li class="hdr" title="HDR (for information only)">{}</li>'.format(
                _e(probe.hdr)))
    elif probe is not None and probe.error:
        items.append('<li class="err">{}</li>'.format(_e(probe.error)))
    if len(unit.videos) > 1:
        items.append("<li>{}</li>".format(_e(_plural(len(unit.videos), "part"))))
    return "".join(items)


def _copy_row(ctx: _Context, member: Member) -> str:
    """One copy inside a duplicate card."""
    unit = ctx.units.get(member.unit_id)
    label, cls = _BADGES.get(member.action, ("CHECK", "check"))
    return ('<li class="copy"><span class="badge {cls}">{label}</span><div class="copy-main">'
            '<ul class="specs">{specs}</ul><p class="reason">{reason}</p>'
            '<p class="where">{path}</p></div></li>').format(
                cls=cls, label=label, specs=_spec_items(unit), reason=_e(_cap(member.reason)),
                path=_path_html(_unit_path(unit, member.unit_id)))


def _group_explanations(ctx: _Context, group: DuplicateGroup) -> List[str]:
    """Plain-English reasons why a group needs a look (or worth knowing)."""
    texts: List[str] = []
    if group.kind == "possible":
        texts.append(POSSIBLE_TEXT)
    flags = sorted(set(group.flags), key=lambda f: (
        _FLAG_ORDER.index(f) if f in _FLAG_ORDER else len(_FLAG_ORDER), f))
    for flag in flags:
        text = FLAG_TEXT.get(flag)
        if flag == "4k_and_1080p":
            policy = _keep_policy(ctx.plan.settings)
            keeper = ctx.units.get(group.keeper_id or "")
            four_k_removed = policy != "highest" and _known_tier(keeper) != 2160 and any(
                m.action == "remove" and _known_tier(ctx.units.get(m.unit_id)) == 2160
                for m in group.members)
            if four_k_removed:
                extra = (" You chose to keep the {}, so the 4K copy is marked REMOVE; check it "
                         "before you approve.").format(
                             "lowest quality that is still good enough" if policy == "lowest"
                             else "smallest file that is still good enough")
            elif ctx.plan.settings.keep_1080p_with_4k:
                extra = " Your setting keeps the best 1080p copy next to the 4K one."
            elif getattr(ctx.plan.settings, "four_k_only", False):
                extra = " You chose to keep only the 4K copy, so the 1080p copy is removed."
            else:
                extra = " The 1080p copy is marked REMOVE until you decide."
            text = (text or "") + extra
        if text is None:
            text = "Also noted: {}.".format(flag.replace("_", " "))
        texts.append(text)
    idents = [ctx.identity(m.unit_id) for m in group.members]
    if group.kind != "possible" and any(i is not None and i.confidence != "high" for i in idents):
        texts.append(LOW_CONFIDENCE_TEXT)
    for ident in idents:
        for note in (ident.notes if ident else []):
            text = _NOTE_TEXT.get(note.strip().lower(), _cap(note.strip()))
            if text and not text.endswith((".", "!", "?")):
                text += "."
            if text and text not in texts:
                texts.append(text)
    if group.status != "auto" and not texts:
        texts.append(GENERIC_REVIEW_TEXT)
    return texts


def _group_card(ctx: _Context, group: DuplicateGroup) -> str:
    """One card for one movie with several copies."""
    members = _sorted_members(group.members, ctx.units)
    review = group.status != "auto"
    if group.kind == "possible":
        chip = '<span class="chip look">Possible match</span>'
    elif review:
        chip = '<span class="chip look">Needs a look</span>'
    else:
        chip = '<span class="chip ok">Clear-cut</span>'
    meta = [_plural(len(members), "copy", "copies")]
    if group.reclaim_bytes > 0:
        meta.append("frees " + format_size(group.reclaim_bytes))
    why = _group_explanations(ctx, group)
    why_html = ""
    if why:
        why_html = '<div class="why{}">{}</div>'.format(
            "" if review else " info", "".join("<p>{}</p>".format(_e(t)) for t in why))
    names = [_basename(ctx.units[m.unit_id].folder_relpath) for m in members
             if m.unit_id in ctx.units]
    return ('<article class="group{rev} f"{key}><header class="g-head"><h3>{title}</h3>'
            '<div class="g-meta">{chip}<span>{meta}</span></div></header>{why}'
            '<ul class="copies">{rows}</ul></article>').format(
                rev=" review" if review else "",
                key=_key_attr(group.title, group.year, group.edition, *names),
                title=_title_html(group.title, group.year, group.edition), chip=chip,
                meta=_e(" · ".join(meta)), why=why_html,
                rows="".join(_copy_row(ctx, m) for m in members))


def _duplicates_section(ctx: _Context) -> str:
    groups = [g for g in _sorted_groups(ctx.plan.groups) if g.kind != "possible"]
    if not groups:
        body = _empty("No duplicate movies were found.")
        return _section("sec-duplicates", SECTION_TITLES[1], 0, body, open_=True)
    auto = [g for g in groups if g.status == "auto"]
    review = [g for g in groups if g.status != "auto"]
    lead = ('<p class="lead">Each card is one movie you have more than once. The copy with the '
            'highest real resolution is kept. Resolution is measured from the video itself, '
            'not taken from the file name. Jump to: <a href="#dup-auto">clear-cut ({})</a> '
            '· <a href="#dup-review">needs a look ({})</a></p>').format(
                _num(len(auto)), _num(len(review)))
    auto_body = "\n".join(_group_card(ctx, g) for g in auto) or _empty("None.")
    review_body = "\n".join(_group_card(ctx, g) for g in review) or _empty("None.")
    body = "\n".join([
        lead,
        _sub("Clear-cut", len(auto), auto_body,
             "The extra copies are clearly worse, so these are safe to tidy.",
             sub_id="dup-auto"),
        _sub("Needs a look", len(review), review_body,
             "Plex Fixer suggests a choice but wants you to confirm it. The reason is on "
             "each card.", sub_id="dup-review"),
    ])
    return _section("sec-duplicates", SECTION_TITLES[1], len(groups), body, open_=True)


def _possible_section(ctx: _Context) -> str:
    groups = [g for g in _sorted_groups(ctx.plan.groups) if g.kind == "possible"]
    if not groups:
        body = _empty("No near-matches were found.")
    else:
        body = ('<p class="lead">Movies with almost the same name, year and length, for example '
                '"Iron Man 1" and "Iron Man". Nothing here is removed unless you decide to.</p>'
                + "\n".join(_group_card(ctx, g) for g in groups))
    return _section("sec-possible", SECTION_TITLES[2], len(groups), body)


# ---------------------------------------------------------------------------
# 4. Very low quality / unreadable
# ---------------------------------------------------------------------------

def _quality_row(ctx: _Context, flag: QualityFlag) -> str:
    unit = ctx.units.get(flag.unit_id)
    title, year, edition = ctx.title_parts(flag.unit_id)
    label, cls, hint = _SUGGESTED.get(flag.suggested_action, _SUGGESTED["review"])
    probe = unit.probe if unit else None
    res_label, dims = _resolution_parts(probe)
    side = [x for x in (res_label if probe else "", dims) if x]
    if unit:
        side.append(format_size(unit.video_bytes))
    folder = unit.folder_relpath if unit else ""
    return ('<li class="row f"{key}><span class="badge {cls}" title="{hint}">{label}</span>'
            '<div class="main"><p class="ttl">{title}</p><p class="detail">{detail}</p>'
            '<p class="where">{path}</p></div><p class="side">{side}</p></li>').format(
                key=_key_attr(title, year, edition, _basename(folder)), cls=cls,
                hint=_e(hint), label=label, title=_title_html(title, year, edition),
                detail=_e(_cap(flag.detail or "")),
                path=_path_html(_unit_path(unit, flag.unit_id)),
                side=_e(" · ".join(side)))


def _quality_section(ctx: _Context) -> str:
    flags = ctx.plan.quality_flags
    known = [p[0] for p in _PROBLEMS]
    problems = list(_PROBLEMS) + [(p, _cap(p.replace("_", " ")), None)
                                  for p in sorted({f.problem for f in flags} - set(known))]
    subs = []
    for problem, heading, hint in problems:
        rows = [f for f in flags if f.problem == problem]
        if not rows:
            continue
        rows.sort(key=lambda f: (_natural_key(ctx.title_parts(f.unit_id)[0]), f.unit_id))
        if problem == "very_low_resolution":
            hint = ("Below {}p. These look blurry on a TV. REMOVE means a better copy is "
                    "already in your library; REPLACE means this is your only copy."
                    ).format(ctx.plan.settings.min_tier)
        body = '<ul class="rows">{}</ul>'.format("".join(_quality_row(ctx, f) for f in rows))
        subs.append(_sub(heading, len(rows), body, hint or ""))
    body = "\n".join(subs) if subs else _empty("No very low quality or unreadable files.")
    return _section("sec-quality", SECTION_TITLES[3], len(flags), body)


# ---------------------------------------------------------------------------
# 5. New folder layout (Finder-like tree)
# ---------------------------------------------------------------------------

def _new_node(name: str, path: str) -> Dict[str, Any]:
    return {"name": name, "path": path, "dirs": {}, "items": [], "files": set()}


def _ensure_node(root: Dict[str, Any], relpath: str) -> Dict[str, Any]:
    """Find or create the tree node for a relative folder path."""
    node = root
    for part in [p for p in relpath.split("/") if p]:
        path = part if not node["path"] else node["path"] + "/" + part
        node = node["dirs"].setdefault(part, _new_node(part, path))
    return node


def _find_node(root: Dict[str, Any], relpath: str) -> Optional[Dict[str, Any]]:
    node: Optional[Dict[str, Any]] = root
    for part in [p for p in relpath.split("/") if p]:
        node = node["dirs"].get(part) if node else None
    return node


def _unit_files(unit: MovieUnit) -> List[FileEntry]:
    """Files of a unit that show in Finder (hidden/system files left out)."""
    groups = (unit.videos, unit.extras, unit.subtitles, unit.artwork, unit.nfos, unit.other,
              unit.samples, unit.junk)
    return [f for g in groups for f in g if not f.name.startswith(".")]


def _final_files(ctx: _Context, item: LayoutItem) -> Set[str]:
    """Paths (relative to the target folder) of the files this movie will have."""
    prefix = item.target_folder + "/" if item.target_folder else ""
    names = set(item.target_video_names)
    unit = ctx.units.get(item.unit_id)
    for entry in (_unit_files(unit) if unit else []):
        if ctx.is_held(entry.relpath):
            continue
        final = ctx.moves.get(entry.relpath, entry.relpath)
        if prefix and final.startswith(prefix):
            names.add(final[len(prefix):])
        elif not prefix and "/" not in final:
            names.add(final)
    return names


def _build_tree(ctx: _Context) -> Dict[str, Any]:
    """Target folder tree: nodes for folders, LayoutItems attached to movie folders."""
    root = _new_node(_library_name(ctx.plan), "")
    for item in ctx.plan.layout:
        node = _ensure_node(root, item.target_folder)
        node["items"].append(item)
        if item.target_folder:
            for rel in _final_files(ctx, item):
                parent = _ensure_node(node, _parent(rel)) if "/" in rel else node
                parent["files"].add(_basename(rel))
    for dst in sorted(ctx.moves.values()):      # collection-level files (movieset artwork)
        node = _find_node(root, _parent(dst))
        if node is not None and node is not root and not node["items"] and node["dirs"]:
            node["files"].add(_basename(dst))
    return root


def _was_line(ctx: _Context, item: LayoutItem) -> str:
    """"was: old name" for a movie whose folder or file name changes."""
    unit = ctx.units.get(item.unit_id)
    if item.current_folder != item.target_folder:
        old = item.current_folder or "(loose in the main folder)"
        return '<span class="was">was: <span class="path">{}</span></span>'.format(_e(old))
    old_names = sorted(v.name for v in unit.videos) if unit else []
    if old_names and old_names != sorted(item.target_video_names):
        return '<span class="was">file was: <span class="path">{}</span></span>'.format(
            _e(", ".join(old_names)))
    return ""


def _item_terms(ctx: _Context, item: LayoutItem) -> List[Any]:
    """What the search box matches for one movie: title, year, old folder and file names."""
    unit = ctx.units.get(item.unit_id)
    old_files = [v.name for v in unit.videos] if unit else []
    return [item.title, item.year, item.edition, _basename(item.current_folder)] + old_files


def _file_li(name: str) -> str:
    return '<li class="file"><span class="ico {}"></span><span class="nm">{}</span></li>'.format(
        _file_type(name), _e(name))


def _items_below(node: Dict[str, Any]) -> List[LayoutItem]:
    """Every LayoutItem in this node and below it."""
    out = list(node["items"])
    for child in node["dirs"].values():
        out.extend(_items_below(child))
    return out


def _render_files(node: Dict[str, Any]) -> str:
    """Plain sub-folders (e.g. Extras) first, then the files of a folder; each A-Z."""
    out = []
    for name in sorted(node["dirs"], key=_natural_key):
        child = node["dirs"][name]
        if _items_below(child):
            continue                      # holds movies: drawn by _render_nested
        out.append('<li class="file"><span class="ico dir sm"></span><span class="nm">{}</span>'
                   '<ul class="files">{}</ul></li>'.format(_e(name), _render_files(child)))
    out.extend(_file_li(n) for n in sorted(node["files"], key=_natural_key))
    return "".join(out)


def _render_nested(ctx: _Context, node: Dict[str, Any]) -> str:
    """Collection folders first, then movie folders; each A-Z like Finder."""
    kids = [node["dirs"][k] for k in sorted(node["dirs"], key=_natural_key)]
    out = [_render_container(ctx, k) for k in kids if not k["items"] and _items_below(k)]
    out += [_render_movie(ctx, k) for k in kids if k["items"]]
    return "".join(out)


def _render_movie(ctx: _Context, node: Dict[str, Any]) -> str:
    """A movie folder: its new name, what it was called before, and (closed) its files."""
    items = sorted(node["items"], key=lambda i: i.unit_id)
    changed = any(i.changed for i in items)
    was = "".join(_was_line(ctx, i) for i in items)
    notes = sorted({n for i in items for n in i.notes})
    note_html = "".join('<span class="note">{}</span>'.format(_e(_cap(n))) for n in notes)
    tag = "" if changed else '<span class="tag">unchanged</span>'
    inner = _render_files(node) + _render_nested(ctx, node)
    terms = [t for i in items for t in _item_terms(ctx, i)]
    return ('<li class="node movie{same}"{key}><details><summary>'
            '<span class="ico dir"></span><span class="nm">{name}</span>{tag}{was}{notes}'
            '</summary><ul class="files">{inner}</ul></details></li>').format(
                same="" if changed else " same", key=_key_attr(*terms), name=_e(node["name"]),
                tag=tag, was=was, notes=note_html,
                inner=inner or '<li class="file muted">(empty)</li>')


def _container_status(node: Dict[str, Any]) -> str:
    """"new folder", "renamed from ..." or "" (already exists) for a collection folder."""
    path = node["path"]
    current_parents = set()
    for item in _items_below(node):
        if item.current_folder == path or item.current_folder.startswith(path + "/"):
            return ""
        current_parents.add(_parent(item.current_folder))
    current_parents.discard("")
    if len(current_parents) == 1:
        old = current_parents.pop()
        if _parent(old) == _parent(path):
            old_name = _basename(old)
            extra = " (extra space removed)" if old_name.strip() == node["name"] else ""
            return ('<span class="was">renamed from <span class="path">"{}"</span>{}</span>'
                    ).format(_e(old_name), _e(extra))
    return '<span class="tag new">new folder</span>'


def _render_container(ctx: _Context, node: Dict[str, Any]) -> str:
    """A collection folder holding movie folders (and maybe collection artwork)."""
    below = _items_below(node)
    status = _container_status(node)
    same = not status and not any(i.changed for i in below)
    movies = len({i.target_folder for i in below})
    return ('<li class="node coll fgroup{same}"{key}><details><summary>'
            '<span class="ico dir coll-ico"></span><span class="nm">{name}</span>'
            '<span class="meta">{count}</span>{status}</summary><ul class="tree-kids">{kids}'
            '</ul></details></li>').format(
                same=" same" if same else "", key=_key_attr(node["name"]),
                name=_e(node["name"]), count=_e(_plural(movies, "movie")), status=status,
                kids=_render_nested(ctx, node) + _render_files(node))


def _render_root(ctx: _Context, root: Dict[str, Any]) -> str:
    """The library folder's contents: collections, movie folders, then loose movie files."""
    out = [_render_nested(ctx, root)]
    for item in sorted(root["items"], key=lambda i: i.unit_id):
        for name in sorted(item.target_video_names, key=_natural_key):
            out.append('<li class="node file loose{}"{}><span class="ico video"></span>'
                       '<span class="nm">{}</span>{}</li>'.format(
                           "" if item.changed else " same", _key_attr(*_item_terms(ctx, item)),
                           _e(name), _was_line(ctx, item)))
    return "".join(out)


def _layout_section(ctx: _Context) -> str:
    st = ctx.stats
    if not ctx.plan.layout:
        return _section("sec-layout", SECTION_TITLES[4], 0, _empty("No movies to arrange."))
    tree = _build_tree(ctx)
    lead = ('<p class="lead">This is how the {lib} folder would look after tidying, as you '
            'would see it in Finder or Explorer: collection folders first, then movies A to Z. '
            'Click a folder to see what is inside. {movies} · {changed} change · '
            '{colls}.</p>').format(
                lib=_e(_library_name(ctx.plan)), movies=_e(_plural(st["movies"], "movie")),
                changed=_e(_num(st["folders_to_tidy"])),
                colls=_e(_plural(st["collections"], "collection folder")))
    controls = ('<div class="controls"><label><input type="checkbox" id="only-changed"> '
                'Only show folders that change</label><button type="button" id="open-all">'
                'Open all folders</button></div>')
    tree_html = ('<ul class="tree" id="tree"><li class="node rootdir"><details open class="root-d">'
                 '<summary><span class="ico dir"></span><span class="nm">{}</span></summary>'
                 '<ul class="tree-kids">{}</ul></details></li></ul>').format(
                     _e(tree["name"]), _render_root(ctx, tree))
    return _section("sec-layout", SECTION_TITLES[4], st["folders_to_tidy"],
                    lead + controls + tree_html)


# ---------------------------------------------------------------------------
# 6. Junk and sample files
# ---------------------------------------------------------------------------

def _op_row(ctx: _Context, op: Operation) -> str:
    title = ctx.title_parts(op.unit_id)[0] if op.unit_id else ""
    return ('<li class="row f"{key}><div class="main"><p class="where">{path}</p></div>'
            '<p class="side">{size}</p></li>').format(
                key=_key_attr(title, _basename(op.src or "")), path=_path_html(op.src or ""),
                size=_e(format_size(op.size_bytes)))


def _junk_section(ctx: _Context) -> str:
    held = _holding_ops(ctx.plan.operations)
    buckets = (
        ("junk", "Junk files",
         "Adverts and leftovers from download sites, and system files. Plex does not need them."),
        ("sample", "Sample clips", "Short preview clips that came with a download."),
        ("artwork", "Spare artwork",
         "Extra copies of pictures. The best copy of each picture is kept."),
        ("other", "Other clean-up", "Other files Plex Fixer suggests clearing out."),
    )
    subs, total = [], 0
    for bucket, heading, hint in buckets:
        ops = [op for op in held if _cleanup_bucket(op.category) == bucket]
        if not ops:
            continue
        total += len(ops)
        by_reason: Dict[str, List[Operation]] = {}
        for op in ops:
            by_reason.setdefault(_cap(op.reason or "Other"), []).append(op)
        blocks = []
        for reason in sorted(by_reason, key=_natural_key):
            rows = by_reason[reason]
            size = format_size(sum(max(op.size_bytes, 0) for op in rows))
            blocks.append('<details class="reason-group fwrap"><summary>{} <span class="meta">'
                          '{} · {}</span></summary><ul class="rows">{}</ul></details>'.format(
                              _e(reason), _e(_plural(len(rows), "file")), _e(size),
                              "".join(_op_row(ctx, op) for op in rows)))
        size = format_size(sum(max(op.size_bytes, 0) for op in ops))
        subs.append(_sub(heading, len(ops), "".join(blocks),
                         "{} Together: {}.".format(hint, size)))
    body = "\n".join(subs) if subs else _empty("No junk or sample files were found.")
    return _section("sec-junk", SECTION_TITLES[5], total, body)


# ---------------------------------------------------------------------------
# 7. Online lookup / missing artwork
# ---------------------------------------------------------------------------

def _lookup_row(ctx: _Context, unit_id: str) -> str:
    unit = ctx.units.get(unit_id)
    ident = ctx.identity(unit_id)
    current = unit.folder_relpath if unit and unit.folder_relpath else _unit_path(unit, unit_id)
    if ident and ident.title:
        guess = "Best guess: " + ident.title + (" ({})".format(ident.year) if ident.year else "")
    else:
        guess = "No good guess yet"
    notes = [_NOTE_TEXT.get(n.strip().lower(), _cap(n.strip())) for n in
             (ident.notes if ident else []) if n.strip()]
    why = " ".join(notes) or "It could not be matched to a movie for sure."
    title = ident.title if ident and ident.title else _basename(current)
    return ('<li class="row f"{key}><div class="main"><p class="ttl">{name}</p>'
            '<p class="detail">{guess}. {why}</p><p class="where">{path}</p></div></li>').format(
                key=_key_attr(title, ident.year if ident else None, _basename(current)),
                name=_e(_basename(current)), guess=_e(guess), why=_e(why),
                path=_path_html(_unit_path(unit, unit_id)))


def _art_label(art: str) -> str:
    return ART_LABELS.get(art, _cap(art.replace("-", " ")))


def _missing_art_row(item: LayoutItem) -> str:
    chips = "".join('<span class="chip art">{}</span>'.format(_e(_art_label(a)))
                    for a in item.missing_art)
    return ('<li class="row f"{key}><div class="main"><p class="ttl">{title}</p>'
            '<p class="chips">{chips}</p><p class="where"><span class="path">{path}</span></p>'
            '</div></li>').format(
                key=_key_attr(item.title, item.year, item.edition,
                              _basename(item.current_folder)),
                title=_title_html(item.title, item.year, item.edition), chips=chips,
                path=_e(item.target_folder or item.current_folder))


def _lookup_section(ctx: _Context) -> str:
    lookups = sorted(set(ctx.plan.needs_lookup),
                     key=lambda uid: (_natural_key(ctx.title_parts(uid)[0]), uid))
    missing = sorted([i for i in ctx.plan.layout if i.missing_art],
                     key=lambda i: (_natural_key(i.title or ""), i.year or 0, i.unit_id))
    intro = ('<p class="lead">Plex Fixer can fill these in later from TMDB and fanart.tv, two free '
             'movie databases (each needs a free key). Nothing is downloaded in this preview.</p>')
    parts = [intro]
    parts.append(_sub("Need an online lookup", len(lookups),
                      '<ul class="rows">{}</ul>'.format("".join(_lookup_row(ctx, u)
                                                               for u in lookups))
                      if lookups else _empty("Every movie was identified."),
                      "These could not be identified for sure from their names or info files."))
    tally: Dict[str, int] = {}
    for item in missing:
        for art in item.missing_art:
            tally[art] = tally.get(art, 0) + 1
    tally_html = "".join('<span class="chip art">{} <b>{}</b></span>'.format(
        _e(_art_label(a)), _e(_num(n))) for a, n in sorted(tally.items(),
                                                          key=lambda kv: (-kv[1], kv[0])))
    art_body = ('<p class="chips tally">{}</p><ul class="rows">{}</ul>'.format(
        tally_html, "".join(_missing_art_row(i) for i in missing))
                if missing else _empty("Every movie has its artwork."))
    parts.append(_sub("Missing artwork", len(missing), art_body,
                      "Pictures Plex and other players show: poster, fan art (background), "
                      "clear logo, clear art, banner, disc art and landscape.", open_=False))
    count = len(set(lookups) | {i.unit_id for i in missing})
    return _section("sec-lookup", SECTION_TITLES[6], count, "\n".join(parts))


# ---------------------------------------------------------------------------
# 8. Left alone
# ---------------------------------------------------------------------------

def _plain_row(key_text: str, main_html: str, side: str = "") -> str:
    side_html = '<p class="side">{}</p>'.format(_e(side)) if side else ""
    return '<li class="row f"{}><div class="main">{}</div>{}</li>'.format(
        _key_attr(key_text), main_html, side_html)


def _left_alone_section(ctx: _Context) -> str:
    scan = ctx.plan.scan
    subs, total = [], 0

    def add(title: str, rows: List[str], hint: str) -> None:
        nonlocal total
        if rows:
            total += len(rows)
            subs.append(_sub(title, len(rows), '<ul class="rows">{}</ul>'.format("".join(rows)),
                             hint))

    partial = sorted(scan.partial_downloads, key=lambda f: _natural_key(f.relpath))
    add("Unfinished downloads",
        [_plain_row(_basename(f.relpath), '<p class="where">{}</p>'.format(_path_html(f.relpath)),
                    format_size(f.size)) for f in partial],
        "Still downloading or broken downloads. Plex Fixer never touches these.")
    skipped = []
    for d in sorted(scan.skipped_dirs, key=lambda d: _natural_key(d.relpath)):
        reason = _cap(d.reason or "Skipped")
        extra = ""
        if "tinymediamanager" in (d.reason or "").lower():
            extra = (" These are files tinyMediaManager deleted. Emptying its trash would free "
                     "{}.").format(format_size(d.size_bytes))
        main = '<p class="ttl">{}</p><p class="detail">{}</p>'.format(
            _path_html(d.relpath), _e(reason + "." + extra))
        skipped.append(_plain_row(_basename(d.relpath), main, "{} · {}".format(
            _plural(d.file_count, "file"), format_size(d.size_bytes))))
    add("Skipped folders", skipped, "Folders Plex Fixer did not look inside.")
    discs = [u for u in scan.units if u.disc_structure]
    add("DVD and Blu-ray folders",
        [_plain_row(ctx.title_parts(u.id)[0],
                    '<p class="ttl">{}</p><p class="where">{}</p>'.format(
                        _title_html(*ctx.title_parts(u.id)),
                        _path_html(u.folder_relpath or u.id)),
                    format_size(u.all_bytes)) for u in sorted(discs, key=lambda u: u.id)],
        "Disc copies are kept exactly as they are.")
    loose = [f for f in scan.loose_files if not ctx.is_held(f.relpath)
             and f.relpath not in ctx.moves]
    add("Loose files",
        [_plain_row(f.name, '<p class="where">{}</p>'.format(_path_html(f.relpath)),
                    format_size(f.size)) for f in sorted(loose, key=lambda f: f.relpath)],
        "Files that do not belong to any movie. They stay where they are.")
    empties = [d for d in scan.empty_dirs if d not in ctx.rmdirs]
    add("Empty folders",
        [_plain_row(_basename(d), '<p class="where">{}</p>'.format(_path_html(d)))
         for d in sorted(empties, key=_natural_key)],
        "Folders with nothing in them.")
    add("Problems while scanning",
        [_plain_row(err, '<p class="detail">{}</p>'.format(_e(err))) for err in scan.errors],
        "Folders or files that could not be read.")
    body = "\n".join(subs) if subs else _empty("Nothing was left alone.")
    return _section("sec-left", SECTION_TITLES[7], total, body)


# ---------------------------------------------------------------------------
# Inline CSS and JavaScript (no data inside; no network references)
# ---------------------------------------------------------------------------

_CSS = """
:root{
  --bg:#f5f4f1;--bg-glass:rgba(245,244,241,.86);--surface:#fff;--surface-2:#faf9f6;
  --text:#1c1c1e;--muted:#66666c;--faint:#8d8d93;--border:#e4e1db;--border-strong:#d3cfc6;
  --accent:#3b57c9;--accent-soft:#eef1fc;--folder:#5b9ae8;--folder-2:#4a86d6;
  --keep:#17663f;--keep-bg:#e2f3e8;--remove:#a8231b;--remove-bg:#fbe8e6;
  --check:#8a5300;--check-bg:#fcefd2;--check-line:#e5b453;
  --radius:16px;--shadow:0 1px 2px rgba(20,20,20,.04),0 8px 24px rgba(20,20,20,.05);
  --font:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
  --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,"Liberation Mono",monospace;
}
@media (prefers-color-scheme:dark){:root{
  --bg:#111113;--bg-glass:rgba(17,17,19,.86);--surface:#1a1a1d;--surface-2:#202024;
  --text:#ececf0;--muted:#a3a3ab;--faint:#7c7c84;--border:#2c2c32;--border-strong:#3a3a42;
  --accent:#93a6ff;--accent-soft:#222944;--folder:#5b93dc;--folder-2:#4778bb;
  --keep:#6bd69f;--keep-bg:#15321f;--remove:#ff8f86;--remove-bg:#3a1a18;
  --check:#ffc766;--check-bg:#352810;--check-line:#8a6a26;--shadow:none;
}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--text);font:16px/1.55 var(--font);
  overflow-wrap:break-word}
[hidden]{display:none!important}
a{color:var(--accent)}
p{margin:0}
.wrap{max-width:1100px;margin:0 auto;padding:0 16px}
@media (min-width:720px){.wrap{padding:0 28px}}
.vh{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.path{font-family:var(--mono);font-size:.78rem;color:var(--muted);overflow-wrap:anywhere;
  word-break:break-word}
.path .fn{color:var(--faint)}
.top{padding:44px 0 20px}
.eyebrow{text-transform:uppercase;letter-spacing:.14em;font-size:.72rem;font-weight:700;
  color:var(--faint);margin-bottom:10px}
h1{font-size:clamp(1.55rem,1.1rem + 2vw,2.35rem);line-height:1.18;letter-spacing:-.02em;
  font-weight:680;margin:0 0 10px}
h1 .lib{color:var(--accent)}
.facts{color:var(--muted);font-size:.95rem}
.root{display:block;margin-top:2px}
.preview{display:flex;gap:12px;align-items:flex-start;margin:22px 0 14px;padding:14px 18px;
  border-radius:14px;background:var(--keep-bg);color:var(--text);border:1px solid var(--border)}
.preview strong{color:var(--keep)}
.preview .dot{flex:none;width:10px;height:10px;border-radius:50%;background:var(--keep);
  margin-top:7px;box-shadow:0 0 0 4px rgba(23,102,63,.15)}
.warn{margin:0 0 14px;padding:12px 16px;border-radius:12px;background:var(--check-bg);
  border-left:4px solid var(--check-line);font-size:.93rem}
.legend{list-style:none;margin:0;padding:0;display:flex;flex-wrap:wrap;gap:8px 20px;
  color:var(--muted);font-size:.88rem}
.legend li{display:flex;align-items:center;gap:8px}
.toolbar{position:sticky;top:0;z-index:10;background:var(--bg-glass);
  -webkit-backdrop-filter:saturate(180%) blur(14px);backdrop-filter:saturate(180%) blur(14px);
  border-bottom:1px solid var(--border);padding:10px 0}
.toolbar .wrap{display:flex;align-items:center;gap:14px;flex-wrap:wrap}
.search{position:relative;flex:1 1 260px;max-width:560px;min-width:0}
.search svg{position:absolute;left:13px;top:50%;width:17px;height:17px;margin-top:-8.5px;
  fill:none;stroke:var(--faint);stroke-width:2;stroke-linecap:round}
.search input{width:100%;font:inherit;font-size:16px;color:var(--text);background:var(--surface);
  border:1px solid var(--border-strong);border-radius:12px;padding:10px 14px 10px 40px;
  outline:none;-webkit-appearance:none;appearance:none}
.search input:focus{border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-soft)}
.q-status{color:var(--muted);font-size:.88rem}
main{padding-bottom:40px}
.sec,.sub,.summary,.group{scroll-margin-top:84px}
h2{font-size:1.2rem;letter-spacing:-.01em;margin:0;font-weight:650;display:inline}
h3{font-size:1.02rem;margin:0;font-weight:650}
.summary{margin:28px 0 8px}
.summary>h2{display:block;margin-bottom:14px}
.hero{display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 18px;text-decoration:none;
  color:inherit;background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);
  padding:22px 22px 20px;box-shadow:var(--shadow);margin-bottom:12px}
.hero .lbl{flex-basis:100%;font-weight:600;color:var(--muted)}
.hero .num{font-size:clamp(2.3rem,1.8rem + 2.4vw,3.3rem);font-weight:700;letter-spacing:-.03em;
  line-height:1.1;font-variant-numeric:tabular-nums}
.hero .more{color:var(--check);font-weight:600}
.hero .cap{flex-basis:100%;color:var(--muted);font-size:.88rem;margin-top:6px}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:12px}
@media (min-width:720px){.cards{grid-template-columns:repeat(4,minmax(0,1fr))}}
.card{display:flex;flex-direction:column;min-width:0;text-decoration:none;color:inherit;
  background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);
  padding:16px 16px 14px;box-shadow:var(--shadow);transition:border-color .15s,transform .15s}
.card:hover,.hero:hover{border-color:var(--border-strong);transform:translateY(-1px)}
.card .num{font-size:2rem;font-weight:700;letter-spacing:-.02em;line-height:1.15;
  font-variant-numeric:tabular-nums}
.card .lbl{font-weight:600;margin-top:2px;line-height:1.3}
.card .cap{font-size:.82rem;color:var(--muted);margin-top:4px;line-height:1.4}
.sec{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);
  margin:14px 0;box-shadow:var(--shadow)}
.sec>summary{display:flex;align-items:center;flex-wrap:wrap;gap:6px 12px;padding:18px 20px;
  cursor:pointer;list-style:none;border-radius:var(--radius)}
summary::-webkit-details-marker{display:none}
summary{list-style:none}
.sec>summary::before,.sub>summary::before,.reason-group>summary::before,
.tree summary::before{content:"";flex:none;width:7px;height:7px;border-right:2px solid var(--faint);
  border-bottom:2px solid var(--faint);transform:rotate(-45deg);transition:transform .15s;
  margin-right:4px}
.tree summary::before{margin-top:8px}
.sec[open]>summary::before,.sub[open]>summary::before,.reason-group[open]>summary::before,
.tree details[open]>summary::before{transform:rotate(45deg)}
.sec>summary:hover{background:var(--surface-2)}
.count{display:inline-block;min-width:1.9em;text-align:center;padding:1px 9px;border-radius:999px;
  background:var(--surface-2);border:1px solid var(--border);font-size:.78rem;font-weight:650;
  color:var(--muted);vertical-align:2px;font-variant-numeric:tabular-nums}
.hits{color:var(--accent);font-size:.85rem}
.sec-body{padding:0 20px 20px}
.lead{color:var(--muted);margin:0 0 14px;max-width:72ch}
.hint{color:var(--muted);font-size:.9rem;margin:2px 0 10px}
.empty{color:var(--muted);font-style:italic;padding:6px 0}
.sub{border-top:1px solid var(--border);padding:12px 0 4px}
.sub>summary{display:flex;align-items:center;gap:8px;cursor:pointer;padding:4px 0}
.group{border:1px solid var(--border);border-radius:14px;padding:16px 18px 6px;margin:12px 0;
  background:var(--surface-2);min-width:0}
.group.review{border-left:4px solid var(--check-line)}
.g-head{display:flex;flex-wrap:wrap;justify-content:space-between;gap:6px 14px;align-items:baseline}
.g-head h3{font-size:1.08rem;min-width:0}
.yr{color:var(--muted);font-weight:500}
.ed{display:inline-block;font-size:.72rem;font-weight:650;letter-spacing:.04em;padding:1px 7px;
  border-radius:6px;background:var(--accent-soft);color:var(--accent);vertical-align:2px}
.g-meta{display:flex;align-items:center;gap:10px;color:var(--muted);font-size:.86rem}
.chip{display:inline-block;padding:2px 9px;border-radius:999px;font-size:.76rem;font-weight:650;
  border:1px solid var(--border);background:var(--surface)}
.chip.ok{color:var(--keep);background:var(--keep-bg);border-color:transparent}
.chip.look{color:var(--check);background:var(--check-bg);border-color:transparent}
.chip.art{font-weight:500;color:var(--muted);margin:0 6px 6px 0}
.chip.art b{color:var(--text);font-weight:650}
.why{margin:12px 0 4px;padding:10px 14px;border-radius:10px;background:var(--check-bg);
  font-size:.92rem}
.why.info{background:var(--accent-soft)}
.why p+p{margin-top:6px}
.copies{list-style:none;margin:8px 0 0;padding:0}
.copy{display:grid;grid-template-columns:74px minmax(0,1fr);gap:4px 12px;padding:12px 0;
  border-top:1px solid var(--border)}
.copy:first-child{border-top:0}
.copy-main{min-width:0}
.badge{display:inline-block;justify-self:start;align-self:start;font-size:.68rem;font-weight:750;
  letter-spacing:.07em;padding:4px 8px;border-radius:6px;line-height:1.3;margin-top:2px}
.badge.keep{color:var(--keep);background:var(--keep-bg)}
.badge.remove{color:var(--remove);background:var(--remove-bg)}
.badge.check{color:var(--check);background:var(--check-bg)}
.specs{list-style:none;margin:0;padding:0;display:flex;flex-wrap:wrap;gap:2px 16px;
  font-variant-numeric:tabular-nums}
.specs li{white-space:nowrap}
.specs .res strong{font-weight:700}
.specs .dim{color:var(--muted)}
.specs .bad strong,.specs .err{color:var(--remove)}
.specs .err{white-space:normal;font-size:.88rem}
.specs .hdr{color:var(--accent);font-size:.82rem;font-weight:650}
.reason{font-size:.92rem;margin-top:2px}
.where{margin-top:2px;min-width:0}
.rows{list-style:none;margin:0;padding:0}
.row{display:flex;flex-wrap:wrap;align-items:flex-start;gap:4px 14px;padding:11px 0;
  border-top:1px solid var(--border)}
.row:first-child{border-top:0}
.row .main{flex:1 1 260px;min-width:0}
.row .side{color:var(--muted);font-size:.88rem;font-variant-numeric:tabular-nums}
.row .badge{flex:none}
.ttl{font-weight:600}
.detail{font-size:.92rem;color:var(--muted)}
.chips{margin-top:6px}
.tally{margin-bottom:8px}
.reason-group{border-top:1px solid var(--border);padding:8px 0}
.reason-group>summary{display:flex;align-items:center;flex-wrap:wrap;gap:4px 10px;cursor:pointer;
  font-weight:600}
.reason-group .rows{margin:6px 0 0 18px}
.meta{color:var(--muted);font-weight:400;font-size:.86rem}
.controls{display:flex;flex-wrap:wrap;gap:10px 20px;align-items:center;margin:0 0 12px;
  font-size:.92rem}
.controls button{font:inherit;font-size:.88rem;color:var(--text);background:var(--surface-2);
  border:1px solid var(--border-strong);border-radius:10px;padding:6px 12px;cursor:pointer}
.only-changed .same{display:none}
.tree,.tree ul{list-style:none;margin:0;padding:0}
.tree{font-size:.95rem;border:1px solid var(--border);border-radius:12px;padding:10px 8px;
  background:var(--surface-2)}
.tree .tree-kids{margin-left:10px;padding-left:10px;border-left:1px solid var(--border)}
.tree summary{display:flex;flex-wrap:wrap;align-items:flex-start;gap:2px 8px;padding:4px 6px;
  border-radius:7px;cursor:pointer;min-width:0}
.tree summary:hover{background:var(--surface)}
.nm{min-width:0;overflow-wrap:anywhere}
.tree summary .nm,.tree .file>.nm{flex:1 1 0%}
.movie>details>summary .nm,.coll>details>summary .nm{font-weight:550}
.tree .was,.tree .note{flex-basis:100%;padding-left:41px;font-size:.8rem;color:var(--muted)}
.tree .note{font-style:italic}
.tag{font-size:.72rem;color:var(--faint);border:1px solid var(--border);border-radius:6px;
  padding:0 6px}
.tag.new{color:var(--accent);border-color:var(--accent-soft);background:var(--accent-soft)}
.tree .files{margin:2px 0 6px 31px;padding:0}
.file{display:flex;flex-wrap:wrap;align-items:flex-start;gap:2px 8px;padding:2px 6px;
  font-size:.86rem;color:var(--muted);min-width:0}
.tree .file>.files{flex-basis:100%;margin:0 0 0 14px}
.file.loose{color:var(--text)}
.muted{color:var(--faint)}
.ico{flex:none;display:inline-block;position:relative;width:12px;height:14px;border-radius:2px;
  background:var(--border-strong);margin-top:3px}
.ico.dir{width:17px;height:12px;border-radius:2px 3px 3px 3px;background:var(--folder);
  margin-top:6px}
.ico.dir::before{content:"";position:absolute;left:0;top:-3px;width:8px;height:4px;
  border-radius:2px 2px 0 0;background:var(--folder-2)}
.ico.dir.sm{width:14px;height:10px}
.ico.coll-ico{background:var(--folder-2)}
.ico.video{background:var(--accent)}
.ico.image{background:var(--keep)}
.ico.sub{background:var(--check-line)}
.ico.text{background:var(--faint)}
.foot{color:var(--faint);font-size:.82rem;padding-bottom:48px}
.foot p+p{margin-top:4px}
@media (max-width:520px){
  .top{padding-top:28px}
  .sec>summary{padding:16px 14px}
  .sec-body{padding:0 14px 16px}
  .group{padding:14px 12px 4px}
  .copy{grid-template-columns:minmax(0,1fr)}
  .tree .tree-kids{margin-left:6px;padding-left:6px}
  .tree .was,.tree .note{padding-left:24px}
  .tree .files{margin-left:18px}
}
@media print{.toolbar,.controls{display:none}.sec,.card,.hero{box-shadow:none}}
"""

_JS = r"""
(function () {
  "use strict";
  var input = document.getElementById("q");
  var status = document.getElementById("q-status");
  var toArray = function (list) { return Array.prototype.slice.call(list); };
  var items = toArray(document.querySelectorAll("[data-t]"));
  var keys = items.map(function (el) { return el.getAttribute("data-t"); });
  var groups = toArray(document.querySelectorAll(".fgroup"));
  var wraps = toArray(document.querySelectorAll(".fwrap"));
  var details = toArray(document.querySelectorAll("details"));
  var sections = toArray(document.querySelectorAll("details.sec"));
  var sectionOf = items.map(function (el) {
    var s = el.closest ? el.closest("details.sec") : null;
    return s ? sections.indexOf(s) : -1;
  });
  var saved = null, timer = null, strip;
  try { strip = new RegExp("[^\\p{L}\\p{N}]+", "gu"); } catch (e) { strip = /[^a-z0-9]+/g; }

  function norm(text) {
    text = String(text || "").toLowerCase();
    if (text.normalize) { text = text.normalize("NFKD").replace(/[̀-ͯ]/g, ""); }
    return text.replace(strip, "");
  }
  function setHits(section, text) {
    var h = section.querySelector(".hits");
    if (h) { h.textContent = text; }
  }
  function openAncestors(el, seen) {
    for (var p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      if (p.tagName === "DETAILS") {
        if (seen.indexOf(p) !== -1) { return; }
        seen.push(p);
        p.open = true;
      }
    }
  }
  function clearSearch() {
    items.forEach(function (el) { el.hidden = false; });
    wraps.forEach(function (el) { el.hidden = false; });
    sections.forEach(function (s) { setHits(s, ""); });
    if (saved) { details.forEach(function (d, i) { d.open = saved[i]; }); saved = null; }
    status.textContent = "";
  }
  function apply() {
    var query = norm(input.value);
    if (!query) { clearSearch(); return; }
    if (!saved) { saved = details.map(function (d) { return d.open; }); }
    var own = items.map(function (el, i) {
      var match = keys[i].indexOf(query) !== -1;
      el.hidden = !match;
      return match;
    });
    groups.forEach(function (g) {           // a matching collection shows all its movies
      if (!g.hidden) {
        toArray(g.querySelectorAll("[data-t]")).forEach(function (c) { c.hidden = false; });
      }
    });
    for (var i = groups.length - 1; i >= 0; i--) {   // a movie match shows its collection
      if (groups[i].hidden && groups[i].querySelector("[data-t]:not([hidden])")) {
        groups[i].hidden = false;
      }
    }
    wraps.forEach(function (w) { w.hidden = !w.querySelector("[data-t]:not([hidden])"); });
    var counts = sections.map(function () { return 0; });
    var total = 0, seen = [];
    own.forEach(function (match, k) {
      if (!match) { return; }
      total++;
      if (sectionOf[k] >= 0) { counts[sectionOf[k]]++; }
    });
    sections.forEach(function (s, k) {
      s.open = counts[k] > 0;
      setHits(s, counts[k] ? counts[k] + " found" : "no matches");
    });
    items.forEach(function (el) { if (!el.hidden) { openAncestors(el, seen); } });
    status.textContent = total ? total + (total === 1 ? " match" : " matches") : "No matches";
  }
  if (input) {
    input.addEventListener("input", function () {
      clearTimeout(timer);
      timer = setTimeout(apply, 120);
    });
    input.addEventListener("keydown", function (e) {
      if (e.key === "Escape") { input.value = ""; apply(); }
    });
  }
  function openTarget(id) {
    var el = id ? document.getElementById(id) : null;
    for (var p = el; p; p = p.parentElement) {
      if (p.tagName === "DETAILS") { p.open = true; }
    }
  }
  document.addEventListener("click", function (e) {
    var a = e.target && e.target.closest ? e.target.closest('a[href^="#"]') : null;
    if (a) { openTarget(a.getAttribute("href").slice(1)); }
  });
  if (location.hash) { openTarget(location.hash.slice(1)); }
  window.addEventListener("hashchange", function () { openTarget(location.hash.slice(1)); });
  var only = document.getElementById("only-changed");
  if (only) {
    only.addEventListener("change", function () {
      document.body.classList.toggle("only-changed", only.checked);
    });
  }
  var openAll = document.getElementById("open-all");
  if (openAll) {
    openAll.addEventListener("click", function () {
      var opening = openAll.getAttribute("data-open") !== "1";
      toArray(document.querySelectorAll("#tree details")).forEach(function (d) {
        if (!d.classList.contains("root-d")) { d.open = opening; }
      });
      openAll.setAttribute("data-open", opening ? "1" : "0");
      openAll.textContent = opening ? "Close all folders" : "Open all folders";
    });
  }
})();
"""
