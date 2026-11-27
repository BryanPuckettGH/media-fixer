"""Shared data models for Plex Fixer.

Every module talks to every other module only through these dataclasses, so
they are the contract. Paths stored here are always RELATIVE to the scanned
library root and always use "/" as the separator (even on Windows), with no
leading slash. "" means the library root itself.

Python 3.9+ compatible (no `match`, no slots/kw_only dataclasses).
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# File classification
# ---------------------------------------------------------------------------

VIDEO_EXTS = {
    ".mkv", ".mp4", ".m4v", ".avi", ".mov", ".wmv", ".mpg", ".mpeg", ".ts",
    ".m2ts", ".mts", ".webm", ".flv", ".vob", ".divx", ".ogm", ".3gp", ".iso",
}
SUBTITLE_EXTS = {".srt", ".sub", ".idx", ".ass", ".ssa", ".smi", ".vtt", ".sup", ".txt_sub"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".tbn", ".webp", ".bmp", ".gif"}
NFO_EXTS = {".nfo"}
PARTIAL_EXTS = {".part", ".!qb", ".!ut", ".crdownload", ".partial", ".download", ".aria2", ".tmp"}
ARCHIVE_EXTS = {".rar", ".zip", ".7z", ".tar", ".gz", ".r00", ".r01"}


class Kind:
    """String constants for FileEntry.kind (plain strings so JSON stays simple)."""

    VIDEO = "video"        # a main movie video (or one part of a multi-part movie)
    SAMPLE = "sample"      # a short sample clip shipped with a download
    EXTRA = "extra"        # trailer / featurette / behind-the-scenes etc.
    PARTIAL = "partial"    # unfinished download (.part etc.) - never touched
    SUBTITLE = "subtitle"
    ARTWORK = "artwork"    # any image; FileEntry.art_type says which kind, None = unknown image
    NFO = "nfo"
    JUNK = "junk"          # release-group adverts: www.YTS.MX.jpg, YTSProxies.com.txt, *.url ...
    SYSTEM = "system"      # .DS_Store, Thumbs.db, desktop.ini, ._AppleDouble
    ARCHIVE = "archive"
    OTHER = "other"


# Artwork types we understand, and the file name each one gets in a tidy movie
# folder. Plex reads poster.* and fanart.* from the movie folder (with "Use
# local assets" on); Kodi/Jellyfin/Emby also read the rest. The extension of the
# source file is kept (a poster.png stays .png).
ART_TYPES = (
    "poster", "fanart", "banner", "clearart", "clearlogo", "discart",
    "landscape", "keyart", "thumb",
)
ART_BASENAMES = {
    "poster": "poster",
    "fanart": "fanart",
    "banner": "banner",
    "clearart": "clearart",
    "clearlogo": "clearlogo",
    "discart": "discart",
    "landscape": "landscape",
    "keyart": "keyart",
    "thumb": "thumb",
}
# Collection-level art written by tinyMediaManager into every movie folder of a set.
SET_ART_TYPES = ("movieset-poster", "movieset-fanart")
# The artwork a "complete" movie folder should have (used for the missing-art list).
WANTED_ART = ("poster", "fanart", "clearlogo", "clearart", "banner", "discart", "landscape")


@dataclass
class FileEntry:
    relpath: str                      # relative to library root, "/" separators
    name: str                         # base name
    size: int                         # bytes (-1 unknown)
    mtime: float                      # seconds since epoch (0 unknown)
    kind: str                         # one of Kind.*
    art_type: Optional[str] = None    # for Kind.ARTWORK: ART_TYPES / SET_ART_TYPES member or None
    sub_lang: Optional[str] = None    # for Kind.SUBTITLE: ISO 639-1/2 code if detected ("en")
    sub_flags: List[str] = field(default_factory=list)  # "forced", "sdh", "cc"
    extra_type: Optional[str] = None  # for Kind.EXTRA: "trailer", "featurette", "behindthescenes", ...
    note: Optional[str] = None


# ---------------------------------------------------------------------------
# Identification inputs
# ---------------------------------------------------------------------------

@dataclass
class ParsedName:
    raw: str                          # the exact folder/file name that was parsed
    title: str                        # display title cleaned of release junk ("Kung Fu Panda 3")
    norm_title: str                   # matching key from names.norm_title() ("kung fu panda 3")
    year: Optional[int] = None
    edition: Optional[str] = None     # normalized edition name, e.g. "Director's Cut", "IMAX"
    quality: Optional[str] = None     # resolution label FROM THE NAME ("2160p", "1080p"...) - untrusted
    part: Optional[int] = None        # 1 for cd1/part1/pt1/dvd1 ... None when not a multi-part file
    release_tags: List[str] = field(default_factory=list)  # tokens removed ("BluRay", "x265", "YTS.MX")
    confidence: str = "low"           # "high" (title + "(year)"), "medium" (title + bare year), "low"
    # Plex match-id tags in the name: "{imdb-tt0372784}" / "{tmdb-272}" (or "[imdb-...]",
    # "[tmdbid-...]"). The first tag of each kind; None when the name has none.
    imdb_id: Optional[str] = None     # "tt0372784" (lower case, as NfoInfo.imdb_id)
    tmdb_id: Optional[int] = None     # 272


@dataclass
class NfoInfo:
    relpath: str
    title: Optional[str] = None
    original_title: Optional[str] = None
    year: Optional[int] = None
    imdb_id: Optional[str] = None     # "tt0123456" (lower-case "tt" + digits)
    tmdb_id: Optional[int] = None
    runtime_min: Optional[int] = None
    set_name: Optional[str] = None    # raw <set><name>, e.g. "Kung Fu Panda Collection"
    set_tmdb_id: Optional[int] = None
    edition: Optional[str] = None
    error: Optional[str] = None       # parse problem, if any (fields may still be partly filled)


@dataclass
class ProbeInfo:
    ok: bool                          # ffprobe ran AND found a real video stream
    error: Optional[str] = None
    width: int = 0
    height: int = 0
    duration_s: Optional[float] = None
    video_codec: Optional[str] = None  # "h264", "hevc", "mpeg4", "av1" ...
    bit_rate: Optional[int] = None     # bits per second of the whole file
    bit_depth: Optional[int] = None
    hdr: Optional[str] = None          # "HDR10", "HDR10+", "HLG", "DV", or None (informational only)
    audio_codec: Optional[str] = None
    audio_channels: Optional[int] = None
    container: Optional[str] = None
    tier: int = 0                      # 2160, 1080, 720, 576, 480, 360, 240, 144; 0 = unknown
    tier_label: str = "unknown"        # "4K", "1080p", "720p", "576p", "480p", "360p", "240p", "144p"


# ---------------------------------------------------------------------------
# Scan output
# ---------------------------------------------------------------------------

@dataclass
class MovieUnit:
    """One movie (one copy of it) as found on disk."""

    id: str                           # stable id = relpath of its first main video
    folder_relpath: str               # folder holding the video ("" if loose in the root)
    container_relpath: Optional[str]  # folder between root and movie folder ("Harry Potter "), else None
    videos: List[FileEntry]           # main video file(s); >1 only for multi-part (cd1/cd2) movies
    samples: List[FileEntry] = field(default_factory=list)
    extras: List[FileEntry] = field(default_factory=list)
    subtitles: List[FileEntry] = field(default_factory=list)
    artwork: List[FileEntry] = field(default_factory=list)
    nfos: List[FileEntry] = field(default_factory=list)
    junk: List[FileEntry] = field(default_factory=list)
    system: List[FileEntry] = field(default_factory=list)
    other: List[FileEntry] = field(default_factory=list)   # anything else in the folder (kept, moved along)
    shared_folder: bool = False       # True when the folder holds more than one movie
    disc_structure: bool = False      # VIDEO_TS / BDMV disc rip - reported, never reorganised
    parsed_folder: Optional[ParsedName] = None
    parsed_file: Optional[ParsedName] = None
    nfo: Optional[NfoInfo] = None
    probe: Optional[ProbeInfo] = None  # probe of videos[0]

    @property
    def video_bytes(self) -> int:
        return sum(max(v.size, 0) for v in self.videos)

    @property
    def all_bytes(self) -> int:
        groups = (self.videos, self.samples, self.extras, self.subtitles, self.artwork,
                  self.nfos, self.junk, self.system, self.other)
        return sum(max(f.size, 0) for g in groups for f in g)


@dataclass
class SkippedDir:
    relpath: str
    reason: str                       # "tinyMediaManager trash", "download folder", "hidden", ...
    size_bytes: int = 0
    file_count: int = 0


@dataclass
class ScanResult:
    root: str                         # absolute path that was scanned (display only)
    units: List[MovieUnit] = field(default_factory=list)
    partial_downloads: List[FileEntry] = field(default_factory=list)
    skipped_dirs: List[SkippedDir] = field(default_factory=list)
    empty_dirs: List[str] = field(default_factory=list)
    loose_files: List[FileEntry] = field(default_factory=list)  # not part of any movie (root/collection level)
    errors: List[str] = field(default_factory=list)
    total_files: int = 0
    total_bytes: int = 0


# ---------------------------------------------------------------------------
# Decisions
# ---------------------------------------------------------------------------

@dataclass
class Identity:
    key: str                          # "imdb:tt0123456" | "tmdb:123" | "name:kung fu panda 3|2016" | "unit:<id>"
    title: str                        # best display title ("Top Gun: Maverick")
    year: Optional[int] = None
    edition: Optional[str] = None
    imdb_id: Optional[str] = None
    tmdb_id: Optional[int] = None
    collection: Optional[str] = None  # cleaned display name, " Collection" stripped ("Kung Fu Panda")
    collection_id: Optional[int] = None
    source: str = "name-folder"       # "nfo" | "name-folder" | "name-file" | "online"
    confidence: str = "low"           # "high" | "medium" | "low"
    notes: List[str] = field(default_factory=list)


@dataclass
class Member:
    unit_id: str
    action: str                       # "keep" | "remove" | "review"
    reason: str                       # plain-English reason shown in the report


@dataclass
class DuplicateGroup:
    group_id: str                     # stable: identity key + "|" + edition
    title: str
    year: Optional[int]
    edition: Optional[str]
    identity_key: str
    members: List[Member]
    keeper_id: Optional[str]
    status: str                       # "auto" (safe to apply) | "review" (needs the user's eye)
    kind: str = "duplicate"           # "duplicate" (same identity) | "possible" (fuzzy name match)
    flags: List[str] = field(default_factory=list)  # "4k_and_1080p", "duration_mismatch", "tie", "unreadable_member", ...
    reclaim_bytes: int = 0            # bytes freed if the suggested removals happen


@dataclass
class QualityFlag:
    unit_id: str
    problem: str                      # "very_low_resolution" | "unreadable" | "no_video_stream" | "tiny_video" | "suspected_sample"
    detail: str
    suggested_action: str = "review"  # "remove" | "review" | "replace"


@dataclass
class Operation:
    """One step of the future apply phase. NOTHING executes these yet."""

    op: str                           # "mkdir" | "move" | "to_holding" | "rmdir_if_empty"
    src: Optional[str]                # relpath under the library root (None for mkdir)
    dst: Optional[str]                # relpath under the root; for to_holding, relpath under the holding dir
    reason: str
    unit_id: Optional[str] = None
    size_bytes: int = 0
    status: str = "auto"              # "auto" | "review" (needs the user's tick before it may run)
    category: str = "organize"        # "duplicate" | "quality" | "junk" | "sample" | "organize" | "artwork" | "cleanup"


@dataclass
class LayoutItem:
    unit_id: str
    title: str
    year: Optional[int]
    edition: Optional[str]
    collection: Optional[str]
    current_folder: str               # relpath now
    target_folder: str                # relpath after tidy-up
    target_video_names: List[str]
    changed: bool                     # anything about this movie's location/names changes
    missing_art: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)


TARGETS = ("plex", "jellyfin", "emby", "kodi", "infuse", "generic")


def normalize_target(value: object) -> str:
    """A known target name (lower case); anything unknown means "plex"."""
    text = str(value or "plex").strip().lower()
    return text if text in TARGETS else "plex"


@dataclass
class Settings:
    min_tier: int = 480                    # videos below this tier are flagged "very low quality"
    keep_1080p_with_4k: bool = False       # True = keep one 1080p copy next to a 4K copy
    four_k_only: bool = False              # True = the user chose "4K only": a 1080p copy next to a
                                           # 4K copy is removed without needing a look
                                           # (ignored when keep_1080p_with_4k is True)
    duration_tolerance_s: float = 180.0    # copies may differ by max(this, pct * duration)
    duration_tolerance_pct: float = 0.04
    auto_duration_gap_s: float = 60.0      # a copy is removed WITHOUT a look only when its length is
                                           # within this many seconds of the kept copy
    bitrate_tie_pct: float = 0.10          # same tier and bitrates within 10% = a tie
    collection_min_movies: int = 2         # only make a collection folder when >= this many kept movies
    holding_dirname: str = "_Plex Fixer Holding"
    workers: int = 8                       # ffprobe threads
    probe_timeout_s: float = 60.0
    sample_max_bytes: int = 400 * 1024 * 1024
    tiny_video_bytes: int = 50 * 1024 * 1024
    # Choices made in the Mac app (all defaults = the behaviour before the app existed).
    keep_policy: str = "highest"           # duplicates: "highest" (best picture) | "lowest" (lowest
                                           # resolution still >= min_tier) | "smallest" (smallest
                                           # readable file still >= min_tier)
    quality_tags: bool = True              # "[4K HDR]" / "[1080p]" at the end of tidy names
    target: str = "plex"                   # media server the names are made for: "plex" | "jellyfin" |
                                           # "emby" | "kodi" | "infuse" | "generic" (see TARGETS)
    id_tag: str = "none"                   # "none" | "imdb" | "tmdb": " {imdb-tt0123456}" in folder names
    use_collections: bool = True           # group series into collection folders (Harry Potter/...)
    online_source: str = "auto"            # with --online: "auto" (TMDB if keys, else free) | "tmdb" | "free"
    library_type: str = "movies"           # "movies" | "tv" (TV libraries use plexfixer.tv)
    skip_dir_patterns: List[str] = field(default_factory=lambda: [
        r"^\.", r"^@eaDir$", r"^#recycle$", r"^\$RECYCLE\.BIN$", r"^System Volume Information$",
        r"^lost\+found$", r"^_Plex Fixer Holding$",
        r"(?i)^(pending|incomplete|downloading|in.?progress)( files| downloads)?$",
    ])


@dataclass
class Plan:
    root: str
    created_at: str                   # ISO timestamp supplied by the caller
    settings: Settings
    holding_dir: str                  # absolute path where removed things would be moved later
    scan: ScanResult
    identities: Dict[str, Identity] = field(default_factory=dict)       # unit id -> identity
    groups: List[DuplicateGroup] = field(default_factory=list)
    quality_flags: List[QualityFlag] = field(default_factory=list)
    layout: List[LayoutItem] = field(default_factory=list)
    operations: List[Operation] = field(default_factory=list)
    collections: Dict[str, List[str]] = field(default_factory=dict)     # collection name -> unit ids
    needs_lookup: List[str] = field(default_factory=list)               # unit ids that need an online lookup
    summary: Dict[str, Any] = field(default_factory=dict)
    version: int = 1


def to_jsonable(obj: Any) -> Any:
    """Recursively turn dataclasses (and containers of them) into JSON-safe values."""
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        out = {}
        for f in dataclasses.fields(obj):
            if f.name == "target" and isinstance(obj, Settings) and obj.target == "plex":
                continue        # the default is not written, so plex plans are unchanged
            out[f.name] = to_jsonable(getattr(obj, f.name))
        return out
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [to_jsonable(v) for v in obj]
    return obj
