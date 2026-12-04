"""Duplicate groups, which copy to keep, and quality flags.

Public functions
----------------
- decide(units, identities, settings) -> (groups, quality_flags)
- probe_state(unit) -> "ok" | "failed" | "unknown"
- name_tier(unit) -> int
- strong_group_keys(units, identities) -> {unit id: group key}
- keep_policy(settings) -> "highest" | "lowest" | "smallest"
- tv_name_hint(name) / looks_like_tv(unit) / tv_guard_on(settings): the TV-episode guard

How copies are grouped
----------------------
1. Units that share an identity key are one movie ("strong group").
   A "tmdb:" unit joins the "imdb:" group that has the same TMDB id, when
   exactly one such group exists.
2. A name-only unit ("name:<title>|<year>") joins a group identified by .nfo
   ids when its key equals one of that group's name keys (the .nfo title and
   original title + year, and the members' folder/file names + year) and
   exactly ONE such group exists. When two groups with different ids share
   the name, it joins neither and its identity gets a note.
3. Inside a strong group, copies of different editions (Extended, IMAX...)
   are not duplicates: each edition is decided on its own and the identities
   get an informational note.
4. Groups are only reported when they have two or more copies.

decide() adds notes to Identity.notes (never twice), so the report can
explain them. It changes nothing else in its inputs.

Which copy is kept (deterministic)
----------------------------------
Readable before unreadable; higher tier (measured by ffprobe; from the name
when the file was not checked); bitrate (the higher one wins only when it is
more than settings.bitrate_tie_pct higher, otherwise a "tie"); at the same
quality a checked copy before an unchecked one; then the more complete
folder (.nfo + kinds of artwork + subtitles); then the bigger file; then the
shorter path; then alphabetical.

Probe errors "could not run ffprobe" and "ffprobe timeout" say nothing about
the file itself, so those copies count as not checked rather than unreadable.

Keep policy (settings.keep_policy)
----------------------------------
"highest" (the default) is the order above, unchanged. The other two only
choose among GOOD copies: readable, resolution known and at least
settings.min_tier, file sizes known, not tiny (settings.tiny_video_bytes) and
not a short small clip (under 20 minutes and at most settings.sample_max_bytes).
So an unreadable copy, a sample or a copy below the minimum never wins over a
good copy under any policy. When no copy is good, the "highest" order picks
the keeper (the best readable copy), and its reason says so.
- "lowest": the good copy with the LOWEST resolution tier; among copies of
  that tier the "highest" order decides (bitrate, checked, completeness,
  size, path), with the same "tie" flag and review triggers.
- "smallest": the good copy with the smallest video file; equal sizes go to
  the higher tier, then checked, completeness, path. Only an exact size tie
  makes the group need a look (the size is the choice, not a tie-break).

4K and 1080p copies under "lowest" / "smallest" (your 4K choice comes first):
- keep_1080p_with_4k, or four_k_only, with a good 4K copy AND a good 1080p
  copy in the group: the 4K choice decides exactly as under "highest" (the
  best 4K copy is kept; "keep both" keeps the best 1080p copy too, "4K only"
  removes the 1080p copy without a look). The more specific choice wins.
- neither chosen: the policy's keeper stands ("lowest" keeps the 1080p copy,
  or a lower good copy, and removes the 4K one); the group gets the
  "4k_and_1080p" flag and needs a look, just as an undecided 4K + 1080p
  group does under "highest". When the policy's keeper is itself the 4K copy
  (the smallest file), the usual 4K + 1080p rule applies.
- A 4K copy next to only lower copies (no 1080p) follows the policy alone.
The duration checks compare every copy with the kept one under every policy,
so a shorter (perhaps cut-off) smallest copy still makes the group need a look.

TV episodes (settings.library_type "movies", the default)
---------------------------------------------------------
A copy whose video file name or own folder name looks like a TV episode or
season (looks_like_tv) is never put into a duplicate group: episodes of one
show often share the show's title and year, and must not be removed as
"duplicates" of each other. organize.py leaves such copies alone.
"""
from __future__ import annotations

import bisect
import re
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Set, Tuple

from . import names
from .identify import CONFIDENCE_RANK, NOTE_NFO_DIFFERENT, name_candidates, name_key
from .models import DuplicateGroup, Identity, Member, MovieUnit, QualityFlag, Settings
from .probe import ERR_CANNOT_RUN, ERR_NO_SIZE, ERR_NO_VIDEO, ERR_TIMEOUT

TIER_LABELS = {2160: "4K", 1080: "1080p", 720: "720p", 576: "576p", 480: "480p",
               360: "360p", 240: "240p", 144: "144p"}
_NAME_TIERS = {"2160p": 2160, "1080p": 1080, "720p": 720, "576p": 576, "480p": 480,
               "360p": 360, "240p": 240, "144p": 144}

# Flags in the order the report explains them; anything else follows alphabetically.
FLAG_ORDER = ("4k_and_1080p", "duration_mismatch", "duration_differs", "unreadable_member", "not_probed", "tie")
_PROBLEM_ORDER = ("unreadable", "no_video_stream", "very_low_resolution", "suspected_sample",
                  "tiny_video")
_SOURCE_RANK = {"fix": -1, "nfo": 0, "name-tag": 1, "online": 2, "name-folder": 3, "name-file": 4}

POSSIBLE_MIN_SIMILARITY = 0.85
SAMPLE_MAX_DURATION_S = 20 * 60.0
_SIM_STOPWORDS = {"the", "a", "an", "and", "of"}

KEEP_1080P_REASON = "kept as the 1080p version next to the 4K copy"
NOTE_NAME_AMBIGUOUS = ("its name matches more than one movie with a different .nfo id, "
                       "so it was not grouped with any of them")

KEEP_POLICIES = ("highest", "lowest", "smallest")


def keep_policy(settings: Optional[Settings]) -> str:
    """settings.keep_policy, checked: "highest" (default), "lowest" or "smallest"."""
    policy = str(getattr(settings, "keep_policy", "highest") or "highest").strip().lower()
    return policy if policy in KEEP_POLICIES else "highest"


# ---------------------------------------------------------------------------
# TV episodes in a movie library
# ---------------------------------------------------------------------------

# Sure signs anywhere in a name: "S01E02", "s1e2", "S01.E02", "Season 1 Episode 2".
_TV_STRONG_RES = (
    re.compile(r"(?<![a-z0-9])s\d{1,2}[ ._-]?e\d{1,3}(?![0-9])"),
    re.compile(r"(?<![a-z0-9])season[ ._-]*\d{1,2}[ ._-]*(?:episode|ep|e)[ ._-]*\d{1,3}(?![0-9])"),
)
# Signs that count only after the year or inside brackets, never in the title itself
# ("Open Season 2 (2008)", "S21 (2003)" and "10x10 (2018)" are movies): "S02",
# "1x02", "Season 2", "Seasons 1-3", "Complete Season".
_TV_WEAK_RES = (
    re.compile(r"(?<![a-z0-9])s\d{2}(?![a-z0-9])"),
    re.compile(r"(?<![a-z0-9])\d{1,2}x\d{2}(?![a-z0-9])"),
    re.compile(r"(?<![a-z0-9])seasons?[ ._-]*\d{1,2}(?![0-9])"),
    re.compile(r"(?<![a-z0-9])complete[ ._-]+seasons?(?![a-z])"),
)
_TV_WHOLE_RE = re.compile(r"^\s*(?:season|series)[ ._-]*\d{1,3}\s*$")   # a folder "Season 2"
_TV_YEAR_RE = re.compile(r"(?<![0-9])(?:19|20)\d{2}(?![0-9pi])")      # not "2160p"
_TV_BRACKET_RE = re.compile(r"[\[(]([^\[\]()]*)[\])]")


def tv_name_hint(name: Optional[str]) -> bool:
    """True when a file or folder name clearly looks like a TV episode or season.

    "Show.S01E02.mkv", "Show - s1e2", "Bluey (2018) [S02] [1080p]",
    "Bluey.2018.S02.1080p", "Show (2005) 1x02", "Show - 1x02 - Title",
    "Show (2010) Season 2", "Season 2" -> True. Movie titles stay False:
    "Open Season 2 (2008)", "2001 - A Space Odyssey (1968)", "Se7en (1995)",
    "S21 - The Khmer Rouge Killing Machine (2003)", "10x10 (2018)".
    The weak signs ("S02", "1x02", "Season 2") count only after the last year,
    inside brackets, or at the start of a " - " part of the name.
    """
    text = (name or "").lower()
    if not text.strip():
        return False
    if any(rx.search(text) for rx in _TV_STRONG_RES) or _TV_WHOLE_RE.match(text):
        return True
    years = list(_TV_YEAR_RE.finditer(text))
    places = [text[years[-1].end():]] if years else []
    places += _TV_BRACKET_RE.findall(text)
    if any(rx.search(place) for place in places for rx in _TV_WEAK_RES):
        return True
    parts = [p.strip() for p in text.split(" - ")[1:]]
    return any(rx.match(part) for part in parts for rx in _TV_WEAK_RES)


def looks_like_tv(unit: MovieUnit) -> bool:
    """True when a main video's name, or the unit's own folder name, looks like TV."""
    stems = [names.split_known_ext(v.name)[0] or v.name for v in unit.videos]
    if unit.folder_relpath and not unit.shared_folder:
        stems.append(unit.folder_relpath.rsplit("/", 1)[-1])
    return any(tv_name_hint(stem) for stem in stems)


def tv_guard_on(settings: Optional[Settings]) -> bool:
    """The TV-episode guard is on in a movie library (library_type other than "tv")."""
    return str(getattr(settings, "library_type", "movies") or "movies").strip().lower() != "tv"


# ---------------------------------------------------------------------------
# Small formatting helpers (plain English for the report)
# ---------------------------------------------------------------------------

def _mbps(bit_rate: int) -> str:
    """9_800_000 -> "9.8"."""
    return "{:.1f}".format(bit_rate / 1_000_000.0)


def _hmm(seconds: float) -> str:
    """Duration as h:mm (7260 s -> "2:01")."""
    minutes = int(round(seconds / 60.0))
    return "{}:{:02d}".format(minutes // 60, minutes % 60)


def _size(num_bytes: int) -> str:
    """Bytes in words: "0 bytes", "12 KB", "30 MB", "1.2 GB"."""
    if num_bytes <= 0:
        return "0 bytes"
    if num_bytes >= 1024 ** 3:
        return "{:.1f} GB".format(num_bytes / float(1024 ** 3))
    if num_bytes >= 1024 ** 2:
        return "{:.0f} MB".format(num_bytes / float(1024 ** 2))
    return "{} KB".format(max(1, int(round(num_bytes / 1024.0))))


def _sorted_flags(flags: Iterable[str]) -> List[str]:
    """Unique flags, known ones in FLAG_ORDER first."""
    unique = set(flags)
    known = [f for f in FLAG_ORDER if f in unique]
    return known + sorted(unique - set(FLAG_ORDER))


# ---------------------------------------------------------------------------
# Facts about one copy
# ---------------------------------------------------------------------------

def probe_state(unit: MovieUnit) -> str:
    """"ok" (measured), "failed" (the file could not be read) or "unknown" (not checked).

    A probe that could not start ffprobe, or timed out, says nothing about the
    file, so it counts as "unknown" like a unit that was never probed.
    """
    probe = unit.probe
    if probe is None:
        return "unknown"
    if probe.ok:
        return "ok"
    error = probe.error or ""
    if error.startswith(ERR_CANNOT_RUN) or error.startswith(ERR_TIMEOUT):
        return "unknown"
    return "failed"


def name_tier(unit: MovieUnit) -> int:
    """Tier from the file name, else the folder name (only when it is the movie's own); 0 = none."""
    folder = unit.parsed_folder if unit.folder_relpath and not unit.shared_folder else None
    for parsed in (unit.parsed_file, folder):
        if parsed is not None and parsed.quality in _NAME_TIERS:
            return _NAME_TIERS[parsed.quality]
    return 0


def _completeness(unit: MovieUnit) -> int:
    """.nfo (1) + number of different artwork kinds + number of subtitle files."""
    has_nfo = 1 if (unit.nfo is not None or unit.nfos) else 0
    art_kinds = {a.art_type for a in unit.artwork if a.art_type}
    return has_nfo + len(art_kinds) + len(unit.subtitles)


@dataclass
class _Copy:
    """Everything decide needs to compare one unit with another."""

    unit: MovieUnit
    identity: Identity
    state: str                 # see probe_state()
    tier: int                  # measured tier; the name's tier when unknown; -1 when failed
    bit_rate: Optional[int]
    duration: Optional[float]  # measured length of a single-file movie
    completeness: int
    video_bytes: int

    @property
    def uid(self) -> str:
        return self.unit.id

    @property
    def label(self) -> str:
        """"4K", "1080p" ... or "unknown"."""
        if self.state == "ok" and self.unit.probe.tier_label:
            return self.unit.probe.tier_label
        return TIER_LABELS.get(self.tier, "unknown")

    @property
    def has_ids(self) -> bool:
        return bool(self.identity.imdb_id or self.identity.tmdb_id)


def _fallback_identity(unit: MovieUnit) -> Identity:
    """Used only when identify did not return an identity for a unit."""
    parsed = unit.parsed_file or unit.parsed_folder
    title = parsed.title if parsed is not None and parsed.title else unit.id
    return Identity(key="unit:" + unit.id, title=title, source="name-file", confidence="low")


def _make_copy(unit: MovieUnit, identity: Identity) -> _Copy:
    state = probe_state(unit)
    probe = unit.probe
    if state == "ok":
        tier, bit_rate = probe.tier, probe.bit_rate or None
    elif state == "failed":
        tier, bit_rate = -1, None
    else:
        tier, bit_rate = name_tier(unit), None
    duration = None
    if state == "ok" and probe.duration_s and len(unit.videos) <= 1:
        duration = float(probe.duration_s)
    return _Copy(unit=unit, identity=identity, state=state, tier=tier, bit_rate=bit_rate,
                 duration=duration, completeness=_completeness(unit),
                 video_bytes=unit.video_bytes)


# ---------------------------------------------------------------------------
# Strong groups
# ---------------------------------------------------------------------------

def _is_id_key(key: str) -> bool:
    return key.startswith("imdb:") or key.startswith("tmdb:")


def _merge_tmdb_into_imdb(keys: Dict[str, str], copies: Dict[str, _Copy]) -> None:
    """A "tmdb:N" unit joins the one "imdb:" group whose members have TMDB id N."""
    imdb_by_tmdb: Dict[int, Set[str]] = {}
    for uid, key in keys.items():
        tmdb_id = copies[uid].identity.tmdb_id
        if key.startswith("imdb:") and tmdb_id:
            imdb_by_tmdb.setdefault(int(tmdb_id), set()).add(key)
    for uid in sorted(keys):
        key = keys[uid]
        if key.startswith("tmdb:"):
            targets = imdb_by_tmdb.get(int(key.split(":", 1)[1]), set())
            if len(targets) == 1:
                keys[uid] = next(iter(targets))


def _alias_keys(copy: _Copy) -> Set[str]:
    """Name keys of a unit identified by ids (.nfo titles + year, and its own names)."""
    identity, unit = copy.identity, copy.unit
    out = set()
    if identity.year is not None:
        out.add(name_key(names.norm_title(identity.title), identity.year))
        if unit.nfo is not None and unit.nfo.original_title:
            out.add(name_key(names.norm_title(unit.nfo.original_title), identity.year))
    fixed = identity.source == "fix"           # checked by hand: its old names may be wrong
    if NOTE_NFO_DIFFERENT not in identity.notes:  # its names may be for another movie
        for parsed in name_candidates(unit):
            if parsed.year is not None:
                key = name_key(parsed.norm_title, parsed.year)
                if not fixed or key in out:
                    out.add(key)
    return out


def _add_note(identity: Identity, note: str) -> None:
    if note not in identity.notes:
        identity.notes.append(note)


def _join_name_units(keys: Dict[str, str], copies: Dict[str, _Copy]) -> None:
    """Move name-only units into the single id group with the same name key."""
    aliases: Dict[str, Set[str]] = {}
    for uid in sorted(keys):
        if _is_id_key(keys[uid]):
            for alias in _alias_keys(copies[uid]):
                aliases.setdefault(alias, set()).add(keys[uid])
    for uid in sorted(keys):
        key = keys[uid]
        if not key.startswith("name:"):
            continue
        targets = aliases.get(key, set())
        if len(targets) == 1:
            keys[uid] = next(iter(targets))
        elif len(targets) > 1:
            _add_note(copies[uid].identity, NOTE_NAME_AMBIGUOUS)


def _strong_keys(copies: Dict[str, _Copy]) -> Dict[str, str]:
    keys = {uid: c.identity.key or ("unit:" + uid) for uid, c in copies.items()}
    _merge_tmdb_into_imdb(keys, copies)
    _join_name_units(keys, copies)
    return keys


def _build_copies(units: Iterable[MovieUnit], identities: Dict[str, Identity]
                  ) -> Dict[str, _Copy]:
    out = {}
    for unit in sorted(units, key=lambda u: u.id):
        identity = identities.get(unit.id) or _fallback_identity(unit)
        out[unit.id] = _make_copy(unit, identity)
    return out


def strong_group_keys(units: Iterable[MovieUnit], identities: Dict[str, Identity]
                      ) -> Dict[str, str]:
    """{unit id: strong group key} after the tmdb->imdb and name joins (see module doc)."""
    return _strong_keys(_build_copies(units, identities))


# ---------------------------------------------------------------------------
# Editions
# ---------------------------------------------------------------------------

def _edition_key(edition: Optional[str]) -> str:
    """Comparable edition: canonical name, case-folded; "" = the standard version."""
    if not edition:
        return ""
    # The short word tidy writes ("{edition-Special}") and the long one ("Special
    # Edition") are the same edition.
    label = names.edition_label(edition) or ""
    return label.strip().casefold()


def _edition_display(edition: Optional[str]) -> Optional[str]:
    if not edition:
        return None
    return names.canonical_edition(edition) or edition.strip()


def _split_by_edition(members: List[_Copy]) -> Dict[str, List[_Copy]]:
    out: Dict[str, List[_Copy]] = {}
    for copy in members:
        out.setdefault(_edition_key(copy.identity.edition), []).append(copy)
    return out


def _note_other_editions(by_edition: Dict[str, List[_Copy]]) -> None:
    """Tell every copy which other editions of the same movie are kept too."""
    display = {}
    for ed_key, members in by_edition.items():
        shown = next((_edition_display(c.identity.edition) for c in members
                      if c.identity.edition), None)
        display[ed_key] = shown or "the standard version"
    for ed_key in sorted(by_edition):
        others = [display[k] for k in sorted(by_edition) if k != ed_key]
        if len(others) == 1:
            note = "another edition of this movie is kept too: " + others[0]
        else:
            note = "other editions of this movie are kept too: " + ", ".join(others)
        for copy in by_edition[ed_key]:
            _add_note(copy.identity, note)


# ---------------------------------------------------------------------------
# Keeper choice
# ---------------------------------------------------------------------------

def _tiebreak_key(copy: _Copy) -> tuple:
    """Order among equally good copies: checked, complete, big, short path, A-Z."""
    return (0 if copy.state == "ok" else 1, -copy.completeness, -copy.video_bytes,
            len(copy.uid), copy.uid)


@dataclass
class _Pick:
    winner: _Copy
    bitrate_tie: bool       # several copies with known, similar bitrates
    by_size_or_path: bool   # the final choice came down to file size or path


def _beats_on_bitrate(high: Optional[int], low: Optional[int], pct: float) -> bool:
    """True when `high` is more than pct higher than `low` (both known)."""
    return bool(high) and bool(low) and high > low * (1.0 + pct)


def _pick(candidates: List[_Copy], pct: float) -> _Pick:
    """Choose the best copy (see the module doc for the order)."""
    readable = [c for c in candidates if c.state != "failed"] or list(candidates)
    top = max(c.tier for c in readable)
    pool = [c for c in readable if c.tier == top]
    rates = [c.bit_rate for c in pool if c.bit_rate]
    if rates:
        best_rate = max(rates)
        pool = [c for c in pool if not _beats_on_bitrate(best_rate, c.bit_rate, pct)]
    winner = min(pool, key=_tiebreak_key)
    bitrate_tie = len(pool) > 1 and all(c.bit_rate for c in pool)
    same_rank = [c for c in pool if _tiebreak_key(c)[:2] == _tiebreak_key(winner)[:2]]
    return _Pick(winner=winner, bitrate_tie=bitrate_tie, by_size_or_path=len(same_rank) > 1)


def _tie_detail(copy: _Copy, keeper: _Copy) -> str:
    """Why the keeper won when quality and bitrate are about the same."""
    if keeper.state == "ok" and copy.state != "ok":
        return "the kept copy was checked and this one was not"
    if keeper.completeness != copy.completeness:
        return "the kept copy has more artwork and info files"
    if keeper.video_bytes != copy.video_bytes:
        return "the kept copy is the bigger file"
    return "the kept copy was picked by its folder name"


def _quality_phrase(copy: _Copy) -> str:
    return "copy of unknown quality" if copy.label == "unknown" else copy.label + " copy"


def _lower_bitrate_text(copy: _Copy, keeper: _Copy) -> str:
    """"same 1080p quality but lower bitrate (4.1 vs 9.8 Mb/s)".

    When both bitrates round to the same number ("0.1 vs 0.1 Mb/s" reads like a
    tie), say how much smaller the file is instead, or show more decimals.
    """
    low, high = _mbps(copy.bit_rate), _mbps(keeper.bit_rate)
    if low == high:
        if 0 < copy.video_bytes < keeper.video_bytes:
            smaller = int(round((1.0 - copy.video_bytes / float(keeper.video_bytes)) * 100))
            if smaller >= 1:
                return "about {}% smaller file, same {} quality".format(smaller, copy.label)
        for digits in (2, 3, 4):
            low = "{:.{}f}".format(copy.bit_rate / 1_000_000.0, digits)
            high = "{:.{}f}".format(keeper.bit_rate / 1_000_000.0, digits)
            if low != high:
                break
    return "same {} quality but lower bitrate ({} vs {} Mb/s)".format(copy.label, low, high)


def _removal_reason(copy: _Copy, keeper: _Copy, pct: float) -> str:
    """Plain-English reason for not keeping `copy` when `keeper` is kept."""
    if copy.state == "failed":
        return "unreadable file; a readable copy is kept"
    if copy.tier < keeper.tier:
        text = "{}; a {} copy is kept".format(_quality_phrase(copy), keeper.label)
    elif _beats_on_bitrate(keeper.bit_rate, copy.bit_rate, pct):
        text = _lower_bitrate_text(copy, keeper)
    else:
        similar = " and a similar bitrate" if copy.bit_rate and keeper.bit_rate else ""
        text = "same {} quality{}; {}".format(copy.label, similar, _tie_detail(copy, keeper))
    if copy.state == "unknown" or keeper.state == "unknown":
        text += " (quality judged from the names; the file was not checked)"
    return text


def _keeper_reason(keeper: _Copy) -> str:
    if keeper.state == "failed":
        return "kept for now: no copy of this movie could be read"
    text = "best copy: " + (keeper.label if keeper.label != "unknown" else "unknown quality")
    if keeper.bit_rate:
        text += ", {} Mb/s".format(_mbps(keeper.bit_rate))
    if keeper.state == "unknown":
        text += " (judged from its name; the file was not checked)"
    return text


# ---------------------------------------------------------------------------
# Keeper choice for keep_policy "lowest" / "smallest" (see the module doc)
# ---------------------------------------------------------------------------

def _min_label(settings: Settings) -> str:
    """settings.min_tier in words: "480p", "4K"."""
    return TIER_LABELS.get(int(settings.min_tier), "{}p".format(int(settings.min_tier)))


def _sizes_known(copy: _Copy) -> bool:
    return bool(copy.unit.videos) and all(v.size >= 0 for v in copy.unit.videos)


def _sample_like(copy: _Copy, settings: Settings) -> bool:
    """Tiny, or short and small: probably a sample clip, not the whole movie."""
    if copy.video_bytes < settings.tiny_video_bytes:
        return True
    return (copy.duration is not None and copy.duration < SAMPLE_MAX_DURATION_S
            and copy.video_bytes <= settings.sample_max_bytes)


def _policy_good(copy: _Copy, settings: Settings) -> bool:
    """A copy the "lowest" / "smallest" policies may keep."""
    if copy.state == "failed" or copy.tier <= 0 or copy.tier < settings.min_tier:
        return False
    return _sizes_known(copy) and not _sample_like(copy, settings)


def _pick_in_pool(pool: List[_Copy], pct: float) -> _Pick:
    """The "highest" order inside one tier (the second half of _pick)."""
    rates = [c.bit_rate for c in pool if c.bit_rate]
    if rates:
        best_rate = max(rates)
        pool = [c for c in pool if not _beats_on_bitrate(best_rate, c.bit_rate, pct)]
    winner = min(pool, key=_tiebreak_key)
    bitrate_tie = len(pool) > 1 and all(c.bit_rate for c in pool)
    same_rank = [c for c in pool if _tiebreak_key(c)[:2] == _tiebreak_key(winner)[:2]]
    return _Pick(winner=winner, bitrate_tie=bitrate_tie, by_size_or_path=len(same_rank) > 1)


def _pick_lowest(good: List[_Copy], pct: float) -> _Pick:
    low = min(c.tier for c in good)
    return _pick_in_pool([c for c in good if c.tier == low], pct)


def _smallest_key(copy: _Copy) -> tuple:
    return (copy.video_bytes, -copy.tier, 0 if copy.state == "ok" else 1, -copy.completeness,
            len(copy.uid), copy.uid)


def _pick_smallest(good: List[_Copy]) -> _Pick:
    winner = min(good, key=_smallest_key)
    same_size = [c for c in good if c.video_bytes == winner.video_bytes]
    return _Pick(winner=winner, bitrate_tie=False, by_size_or_path=len(same_size) > 1)


def _four_k_choice_decides(good: List[_Copy], settings: Settings) -> bool:
    """The user chose "keep both" or "4K only" and there is a good 4K and a good 1080p copy."""
    chosen = settings.keep_1080p_with_4k or getattr(settings, "four_k_only", False)
    return bool(chosen) and any(c.tier == 2160 for c in good) and any(c.tier == 1080 for c in good)


def _policy_pick(members: List[_Copy], settings: Settings) -> Tuple[_Pick, str]:
    """(pick, how) for keep_policy "lowest" / "smallest".

    how: "lowest" | "smallest" | "four_k" (the 4K choice decided, "highest"
    order) | "fallback" (no good copy, "highest" order).
    """
    pct = settings.bitrate_tie_pct
    good = [c for c in members if _policy_good(c, settings)]
    if not good:
        return _pick(members, pct), "fallback"
    if _four_k_choice_decides(good, settings):
        return _pick(good, pct), "four_k"
    if keep_policy(settings) == "lowest":
        return _pick_lowest(good, pct), "lowest"
    return _pick_smallest(good), "smallest"


def _not_checked(copy: _Copy, keeper: _Copy) -> str:
    if copy.state == "unknown" or keeper.state == "unknown":
        return " (quality judged from the names; the file was not checked)"
    return ""


def _policy_keeper_reason(keeper: _Copy, how: str, settings: Settings) -> str:
    """Why the keeper was kept under keep_policy "lowest" / "smallest"."""
    if how == "four_k":
        text = _keeper_reason(keeper)
        return text + "; your 4K choice comes first for a movie with a 4K and a 1080p copy"
    if how == "fallback":
        text = _keeper_reason(keeper)
        if keeper.state == "failed":
            return text
        return text + ("; no copy is a full, readable file of at least {}, so the best copy "
                       "is kept").format(_min_label(settings))
    quality = keeper.label if keeper.label != "unknown" else "unknown quality"
    if how == "lowest":
        text = "kept: " + quality
        if keeper.bit_rate:
            text += ", {} Mb/s".format(_mbps(keeper.bit_rate))
        text += "; you chose to keep the lowest quality that is still at least {}".format(
            _min_label(settings))
    else:
        text = "kept: smallest copy ({}, {}); you chose to keep the smallest copy that is " \
               "still at least {}".format(_size(keeper.video_bytes), quality, _min_label(settings))
    if keeper.state == "unknown":
        text += " (judged from its name; the file was not checked)"
    return text


def _not_good_reason(copy: _Copy, keeper: _Copy, settings: Settings) -> str:
    """Why a copy that could not be chosen under "lowest" / "smallest" goes."""
    kept = "a {} copy is kept".format(keeper.label) if keeper.label != "unknown" else \
        "another copy is kept"
    if copy.tier <= 0:
        return "copy of unknown quality; " + kept
    if copy.tier < settings.min_tier:
        return "{}, below the {} minimum; {}".format(_quality_phrase(copy), _min_label(settings),
                                                    kept)
    if not _sizes_known(copy):
        return "{}; its file size is unknown, so {}".format(_quality_phrase(copy), kept)
    return "{}, only {}: probably a sample, so {}".format(
        _quality_phrase(copy), _size(copy.video_bytes), kept)


def _policy_removal_reason(copy: _Copy, keeper: _Copy, how: str, settings: Settings) -> str:
    """Plain-English reason for not keeping `copy` under keep_policy "lowest" / "smallest"."""
    pct = settings.bitrate_tie_pct
    if how in ("four_k", "fallback") or copy.state == "failed":
        return _removal_reason(copy, keeper, pct)
    if not _policy_good(copy, settings):
        return _not_good_reason(copy, keeper, settings) + _not_checked(copy, keeper)
    minimum = _min_label(settings)
    if how == "lowest":
        if copy.tier > keeper.tier:
            return ("{}; you chose to keep the lowest quality that is still at least {}, so the "
                    "{} copy is kept{}").format(_quality_phrase(copy), minimum, keeper.label,
                                                _not_checked(copy, keeper))
        return _removal_reason(copy, keeper, pct)
    if copy.video_bytes > keeper.video_bytes:
        return ("{}, bigger file ({} vs {}); you chose to keep the smallest copy that is still "
                "at least {}{}").format(_quality_phrase(copy), _size(copy.video_bytes),
                                        _size(keeper.video_bytes), minimum,
                                        _not_checked(copy, keeper))
    why = ("the kept copy has the better picture" if keeper.tier > copy.tier
           else _tie_detail(copy, keeper))
    return "{}, same file size as the kept copy; {}{}".format(
        _quality_phrase(copy), why, _not_checked(copy, keeper))


def _flag_removed_4k(members: List[_Copy], keeper: _Copy, out: _Outcome) -> None:
    """Undecided 4K + 1080p group where the policy removes the 4K copy: needs a look."""
    if keeper.tier == 2160:
        return
    readable = [c for c in members if c.state != "failed"]
    if any(c.tier == 2160 for c in readable) and any(c.tier == 1080 for c in readable):
        out.flags.append("4k_and_1080p")
        out.review = True


def _duration_tolerance(seconds: float, settings: Settings) -> float:
    return max(settings.duration_tolerance_s, settings.duration_tolerance_pct * seconds)


def _duration_differs(copy: _Copy, keeper: _Copy, settings: Settings) -> bool:
    """True when both lengths are known and differ by more than the tolerance."""
    if copy.duration is None or keeper.duration is None:
        return False
    return abs(copy.duration - keeper.duration) > _duration_tolerance(keeper.duration, settings)


# ---------------------------------------------------------------------------
# One duplicate group
# ---------------------------------------------------------------------------

def _representative(members: List[_Copy]) -> _Copy:
    """The copy whose identity gives the group's title: most confident, .nfo first."""
    return min(members, key=lambda c: (CONFIDENCE_RANK.get(c.identity.confidence, 3),
                                       _SOURCE_RANK.get(c.identity.source, 9), c.uid))


@dataclass
class _Outcome:
    actions: Dict[str, Tuple[str, str]]   # unit id -> (action, reason)
    flags: List[str]
    review: bool


def _decide_4k(members: List[_Copy], keeper: _Copy, settings: Settings,
               out: _Outcome) -> Optional[_Copy]:
    """The 4K + 1080p rule. Returns the 1080p copy that is kept too, if any."""
    if keeper.tier != 2160:
        return None
    hd = [c for c in members if c is not keeper and c.tier == 1080 and c.state != "failed"]
    if not hd:
        return None
    out.flags.append("4k_and_1080p")
    if not settings.keep_1080p_with_4k:
        # Until the user has chosen "4K only", removing the 1080p copy needs a look.
        if not getattr(settings, "four_k_only", False):
            out.review = True
        return None
    pick = _pick(hd, settings.bitrate_tie_pct)
    if pick.bitrate_tie:
        out.flags.append("tie")
    out.review = out.review or pick.by_size_or_path
    out.actions[pick.winner.uid] = ("keep", KEEP_1080P_REASON)
    return pick.winner


def _decide_members(members: List[_Copy], settings: Settings) -> Tuple[_Copy, _Outcome]:
    """Keeper, actions, flags and review status for the copies of one movie + edition."""
    if keep_policy(settings) != "highest":
        return _decide_members_by_policy(members, settings)
    pct = settings.bitrate_tie_pct
    pick = _pick(members, pct)
    keeper = pick.winner
    out = _Outcome(actions={keeper.uid: ("keep", _keeper_reason(keeper))}, flags=[],
                   review=pick.by_size_or_path)
    if pick.bitrate_tie:
        out.flags.append("tie")
    second = _decide_4k(members, keeper, settings, out)
    for copy in members:
        if copy.uid in out.actions:
            continue
        reference = second if (second is not None and copy.tier == 1080) else keeper
        if keeper.state == "failed":
            out.actions[copy.uid] = ("review", "unreadable file; no copy of this movie "
                                                "could be read")
            continue
        reason = _removal_reason(copy, reference, pct)
        if _duration_differs(copy, keeper, settings):
            out.flags.append("duration_mismatch")
            reason += "; the lengths differ ({} vs {})".format(
                _hmm(copy.duration), _hmm(keeper.duration))
        out.actions[copy.uid] = ("remove", reason)
    _flag_small_length_gaps(members, keeper, settings, out)
    _status_flags(members, out)
    return keeper, out


def _decide_members_by_policy(members: List[_Copy], settings: Settings
                              ) -> Tuple[_Copy, _Outcome]:
    """_decide_members for keep_policy "lowest" / "smallest" (see the module doc)."""
    pick, how = _policy_pick(members, settings)
    keeper = pick.winner
    out = _Outcome(actions={keeper.uid: ("keep", _policy_keeper_reason(keeper, how, settings))},
                   flags=[], review=pick.by_size_or_path)
    if pick.bitrate_tie:
        out.flags.append("tie")
    # Only a good copy can be the 1080p version kept next to the 4K one (never a sample).
    good = [c for c in members if _policy_good(c, settings)] or members
    second = _decide_4k(good, keeper, settings, out)
    if second is None:
        _flag_removed_4k(members, keeper, out)
    for copy in members:
        if copy.uid in out.actions:
            continue
        reference = second if (second is not None and copy.tier == 1080) else keeper
        if keeper.state == "failed":
            out.actions[copy.uid] = ("review", "unreadable file; no copy of this movie "
                                                "could be read")
            continue
        reason = _policy_removal_reason(copy, reference, how, settings)
        if _duration_differs(copy, keeper, settings):
            out.flags.append("duration_mismatch")
            reason += "; the lengths differ ({} vs {})".format(
                _hmm(copy.duration), _hmm(keeper.duration))
        out.actions[copy.uid] = ("remove", reason)
    _flag_small_length_gaps(members, keeper, settings, out)
    _status_flags(members, out)
    return keeper, out


def _flag_small_length_gaps(members: List[_Copy], keeper: _Copy, settings: Settings,
                            out: _Outcome) -> None:
    """Copies within the "same movie" tolerance can still be a different cut.

    Removing a copy automatically needs the lengths to be really close (within
    settings.auto_duration_gap_s); otherwise the group needs a look.
    """
    if "duration_mismatch" in out.flags or keeper.duration is None:
        return
    gap = getattr(settings, "auto_duration_gap_s", 60.0)
    for copy in members:
        if out.actions.get(copy.uid, ("",))[0] != "remove" or copy.duration is None:
            continue
        if abs(copy.duration - keeper.duration) > gap:
            out.flags.append("duration_differs")
            out.review = True
            return


def _status_flags(members: List[_Copy], out: _Outcome) -> None:
    """Flags and review triggers that depend on all members."""
    if any(c.state == "failed" for c in members):
        out.flags.append("unreadable_member")
    if any(c.state == "unknown" for c in members):
        out.flags.append("not_probed")
    if any(f in out.flags for f in ("duration_mismatch", "unreadable_member", "not_probed")):
        out.review = True
    if any(c.identity.confidence != "high" for c in members):
        out.review = True


def _make_group(group_key: str, members: List[_Copy], settings: Settings) -> DuplicateGroup:
    members = sorted(members, key=lambda c: c.uid)
    keeper, out = _decide_members(members, settings)
    rep = _representative(members)
    edition = next((_edition_display(c.identity.edition) for c in members
                    if c.identity.edition), None)
    ordered = [keeper] + [c for c in members if c is not keeper]
    member_rows = [Member(unit_id=c.uid, action=out.actions[c.uid][0],
                          reason=out.actions[c.uid][1]) for c in ordered]
    reclaim = sum(c.unit.all_bytes for c in members if out.actions[c.uid][0] == "remove")
    return DuplicateGroup(
        group_id=group_key + "|" + (edition or ""), title=rep.identity.title,
        year=rep.identity.year, edition=edition, identity_key=group_key,
        members=member_rows, keeper_id=keeper.uid,
        status="review" if out.review else "auto", kind="duplicate",
        flags=_sorted_flags(out.flags), reclaim_bytes=reclaim)


def _duplicate_groups(copies: Dict[str, _Copy], keys: Dict[str, str],
                      settings: Settings) -> List[DuplicateGroup]:
    by_key: Dict[str, List[_Copy]] = {}
    for uid in sorted(keys):
        by_key.setdefault(keys[uid], []).append(copies[uid])
    groups = []
    for group_key in sorted(by_key):
        by_edition = _split_by_edition(by_key[group_key])
        if len(by_edition) > 1:
            _note_other_editions(by_edition)
        for ed_key in sorted(by_edition):
            members = by_edition[ed_key]
            if len(members) >= 2:
                groups.append(_make_group(group_key, members, settings))
    return groups


# ---------------------------------------------------------------------------
# Possible duplicates (fuzzy names)
# ---------------------------------------------------------------------------

def _sim_tokens(norm: str) -> Set[str]:
    """Words title_similarity looks at (no articles, no lone "1")."""
    words = norm.split()
    kept = [w for w in words if w not in _SIM_STOPWORDS and w != "1"]
    return set(kept or words)


def _name_variants(copy: _Copy) -> List[Tuple[str, Optional[int]]]:
    """(norm title, year) pairs that describe a unit, for fuzzy matching.

    The identity title, its own folder/file names, and for a name that starts
    with a year and has no other year ("2018 Tomb Raider") also
    ("tomb raider", 2018).
    """
    out: List[Tuple[str, Optional[int]]] = []
    base = [(names.norm_title(copy.identity.title), copy.identity.year)]
    base += [(p.norm_title, p.year) for p in name_candidates(copy.unit)]
    for norm, year in base:
        if norm and (norm, year) not in out:
            out.append((norm, year))
        words = norm.split()
        if year is None and len(words) > 1 and words[0].isdigit() and len(words[0]) == 4:
            lead = int(words[0])
            if names.MIN_YEAR <= lead <= names.MAX_YEAR:
                variant = (" ".join(words[1:]), lead)
                if variant not in out:
                    out.append(variant)
    return out


def _durations_match(a: _Copy, b: _Copy, settings: Settings) -> Optional[bool]:
    """True / False when both lengths are known, None when one is not."""
    if a.duration is None or b.duration is None:
        return None
    longer = max(a.duration, b.duration)
    return abs(a.duration - b.duration) <= _duration_tolerance(longer, settings)


def _variant_match(va: Tuple[str, Optional[int]], vb: Tuple[str, Optional[int]],
                   durations: Optional[bool]) -> Optional[float]:
    """Similarity when two name variants count as a possible match, else None.

    Years must be equal or one apart; when a year is missing the lengths must
    be known and match instead.
    """
    (na, ya), (nb, yb) = va, vb
    if ya is not None and yb is not None:
        if abs(ya - yb) > 1 or durations is False:
            return None
    elif durations is not True:
        return None
    if not (_sim_tokens(na) & _sim_tokens(nb)):
        return None
    score = names.title_similarity(na, nb)
    return score if score >= POSSIBLE_MIN_SIMILARITY else None


def _pair_score(a: _Copy, b: _Copy, variants: Dict[str, list], settings: Settings
                ) -> Optional[float]:
    durations = _durations_match(a, b, settings)
    best = None
    for va in variants[a.uid]:
        for vb in variants[b.uid]:
            score = _variant_match(va, vb, durations)
            if score is not None and (best is None or score > best):
                best = score
    return best


# A word shared by more units than this (in one year, or one length window) is
# too common to say anything: "IMG", "Video", "Clip" across 10,000 home videos.
# Such a bucket is skipped; a real match still pairs up through a rarer word.
POSSIBLE_BUCKET_CAP = 200
PROGRESS_EVERY = 250

ProgressFn = Optional[Callable[[int, int], None]]


def _length_window(seconds: float, settings: Settings) -> Tuple[float, float]:
    """Every length that _durations_match can accept next to `seconds` (a superset)."""
    tol_s, pct = settings.duration_tolerance_s, settings.duration_tolerance_pct
    low = seconds - max(tol_s, pct * seconds)
    high = seconds + tol_s
    if pct < 1:
        high = max(high, seconds / (1 - pct))
    else:
        high = float("inf")
    return low - 1e-6, high + 1e-6     # a hair wider: the real test is _durations_match


class _Candidates:
    """Blocked index of name variants: (word, year) buckets and, for year-less
    names, per-word lists sorted by length. It only ever leaves out pairs that
    _variant_match would reject anyway, except for buckets over the cap."""

    def __init__(self, copies: Dict[str, _Copy], variants: Dict[str, list], settings: Settings):
        self.settings = settings
        self.by_year: Dict[Tuple[str, int], Set[str]] = {}
        none_lists: Dict[str, Set[Tuple[float, str]]] = {}
        all_lists: Dict[str, Set[Tuple[float, str]]] = {}
        for uid in sorted(variants):
            duration = copies[uid].duration
            for norm, year in variants[uid]:
                for token in _sim_tokens(norm):
                    if year is not None:
                        self.by_year.setdefault((token, year), set()).add(uid)
                    if duration is not None:
                        all_lists.setdefault(token, set()).add((duration, uid))
                        if year is None:
                            none_lists.setdefault(token, set()).add((duration, uid))
        self.none_lists = {t: sorted(v) for t, v in none_lists.items()}
        self.all_lists = {t: sorted(v) for t, v in all_lists.items()}

    def _window(self, items: Optional[List[Tuple[float, str]]], seconds: float) -> List[str]:
        if not items:
            return []
        low, high = _length_window(seconds, self.settings)
        start = bisect.bisect_left(items, (low, ""))
        end = start
        while end < len(items) and items[end][0] <= high:
            end += 1
            if end - start > POSSIBLE_BUCKET_CAP:
                return []
        return [uid for _, uid in items[start:end]]

    def near(self, copy: _Copy, variants: list) -> Set[str]:
        out: Set[str] = set()
        duration = copy.duration
        for norm, year in variants:
            for token in _sim_tokens(norm):
                if year is not None:
                    for y in (year - 1, year, year + 1):
                        bucket = self.by_year.get((token, y))
                        if bucket and len(bucket) <= POSSIBLE_BUCKET_CAP:
                            out |= bucket
                    if duration is not None:   # a year-less name needs matching lengths
                        out.update(self._window(self.none_lists.get(token), duration))
                elif duration is not None:
                    out.update(self._window(self.all_lists.get(token), duration))
        return out


def _candidate_pairs(copies: Dict[str, _Copy], keys: Dict[str, str],
                     variants: Dict[str, list], settings: Optional[Settings] = None,
                     progress: ProgressFn = None) -> Iterator[Tuple[str, str]]:
    """Unit pairs worth scoring: different groups, at least one without ids, a shared
    word, and a year one apart at most (or matching lengths when a year is missing).

    Pairs are yielded one at a time (each once, as (smaller id, larger id)), so a
    big library never holds them all in memory.
    """
    settings = settings or Settings()
    index = _Candidates(copies, variants, settings)
    order = sorted(copies)
    total = len(order)
    for done, uid in enumerate(order, 1):
        if progress is not None and (done % PROGRESS_EVERY == 0 or done == total):
            progress(done, total)
        copy = copies[uid]
        if copy.has_ids:
            continue
        for other in sorted(index.near(copy, variants[uid])):
            if other == uid or keys[other] == keys[uid]:
                continue
            if not copies[other].has_ids and other < uid:
                continue    # already seen from the other side
            yield (min(uid, other), max(uid, other))


def _possible_group(a: _Copy, b: _Copy, settings: Settings) -> DuplicateGroup:
    """A review-only card for two units that may be the same movie."""
    rep = a if (a.has_ids or not b.has_ids) else b
    parts = ["name"]
    if a.identity.year is not None and b.identity.year is not None:
        parts.append("year")
    if _durations_match(a, b, settings):
        parts.append("length")
    what = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    reason = ("similar {} to the other copy; check whether it is the same movie "
              "(nothing is removed)").format(what)
    edition = _edition_display(rep.identity.edition)
    return DuplicateGroup(
        group_id="{}|{}|possible|{}|{}".format(rep.identity.key, edition or "", a.uid, b.uid),
        title=rep.identity.title, year=rep.identity.year, edition=edition,
        identity_key=rep.identity.key,
        members=[Member(a.uid, "review", reason), Member(b.uid, "review", reason)],
        keeper_id=None, status="review", kind="possible", flags=[], reclaim_bytes=0)


def _possible_groups(copies: Dict[str, _Copy], keys: Dict[str, str],
                     removed: Set[str], settings: Settings,
                     progress: ProgressFn = None) -> List[DuplicateGroup]:
    """One "possible" card per pair of strong groups that look like the same movie."""
    variants = {uid: _name_variants(c) for uid, c in copies.items()}
    best: Dict[Tuple[str, str], tuple] = {}
    for ua, ub in _candidate_pairs(copies, keys, variants, settings, progress):
        a, b = copies[ua], copies[ub]
        if a.has_ids and b.has_ids:
            continue  # different ids = different movies
        score = _pair_score(a, b, variants, settings)
        if score is None:
            continue
        pair_key = tuple(sorted((keys[ua], keys[ub])))
        rank = ((ua in removed) + (ub in removed), -score, ua, ub)
        if pair_key not in best or rank < best[pair_key]:
            best[pair_key] = rank
    out = [_possible_group(copies[r[2]], copies[r[3]], settings) for r in best.values()]
    return sorted(out, key=lambda g: g.group_id)


# ---------------------------------------------------------------------------
# Quality flags
# ---------------------------------------------------------------------------

def _better_copy_exists(copy: _Copy, group: List[_Copy]) -> bool:
    """Another readable copy of the same movie (any edition) with a higher tier."""
    return any(o is not copy and o.state == "ok" and o.tier > copy.tier for o in group)


def _real_copy_exists(copy: _Copy, group: List[_Copy], settings: Settings) -> bool:
    """Another copy of the same movie that is readable and not tiny."""
    return any(o is not copy and o.state != "failed" and o.video_bytes >= settings.tiny_video_bytes
               for o in group)


def _probe_problem(copy: _Copy) -> Optional[QualityFlag]:
    """"unreadable" / "no_video_stream" for a failed or timed-out probe."""
    probe = copy.unit.probe
    if probe is None or probe.ok:
        return None
    error = (probe.error or "").strip()
    if error.startswith(ERR_CANNOT_RUN):
        return None  # ffprobe itself was missing: nothing is known about the file
    if error.startswith(ERR_TIMEOUT):
        return QualityFlag(copy.uid, "unreadable", "checking this file took too long; it may "
                           "be damaged, or the network was slow", "review")
    if error.startswith(ERR_NO_VIDEO) or error.startswith(ERR_NO_SIZE):
        return QualityFlag(copy.uid, "no_video_stream",
                           "the file opened, but it has no video picture", "review")
    detail = "could not be read: " + error if error else "could not be read"
    return QualityFlag(copy.uid, "unreadable", detail, "review")


def _resolution_problem(copy: _Copy, group: List[_Copy], settings: Settings
                        ) -> Optional[QualityFlag]:
    """"very_low_resolution" for a readable copy below settings.min_tier."""
    if copy.state != "ok" or not (0 < copy.tier < settings.min_tier):
        return None
    probe = copy.unit.probe
    detail = "{}x{} ({}), below the {}p minimum".format(
        probe.width, probe.height, copy.label, settings.min_tier)
    if _better_copy_exists(copy, group):
        return QualityFlag(copy.uid, "very_low_resolution",
                           detail + "; a better copy of this movie is in the library", "remove")
    return QualityFlag(copy.uid, "very_low_resolution",
                       detail + "; this is the only copy", "replace")


def _size_problem(copy: _Copy, group: List[_Copy], settings: Settings) -> Optional[QualityFlag]:
    """"suspected_sample" (small and short) or "tiny_video" (small, length unknown or long)."""
    unit = copy.unit
    if copy.state == "failed" or not unit.videos or any(v.size < 0 for v in unit.videos):
        return None
    if unit.video_bytes >= settings.tiny_video_bytes:
        return None
    size = _size(unit.video_bytes)
    duration = unit.probe.duration_s if copy.state == "ok" else None
    if duration is not None and duration < SAMPLE_MAX_DURATION_S:
        action = "remove" if _real_copy_exists(copy, group, settings) else "review"
        detail = "only {} and {} minutes long".format(size, max(1, int(round(duration / 60.0))))
        return QualityFlag(copy.uid, "suspected_sample", detail, action)
    return QualityFlag(copy.uid, "tiny_video",
                       "only {}, which is very small for a whole movie".format(size), "review")


def _quality_flags(copies: Dict[str, _Copy], keys: Dict[str, str],
                   settings: Settings) -> List[QualityFlag]:
    by_key: Dict[str, List[_Copy]] = {}
    for uid in sorted(keys):
        by_key.setdefault(keys[uid], []).append(copies[uid])
    flags = []
    for uid in sorted(copies):
        copy, group = copies[uid], by_key[keys[uid]]
        for flag in (_probe_problem(copy), _resolution_problem(copy, group, settings),
                     _size_problem(copy, group, settings)):
            if flag is not None:
                flags.append(flag)
    order = {p: i for i, p in enumerate(_PROBLEM_ORDER)}
    return sorted(flags, key=lambda f: (f.unit_id, order.get(f.problem, 99), f.problem))


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def decide(units: List[MovieUnit], identities: Dict[str, Identity],
           settings: Optional[Settings] = None, progress: ProgressFn = None
           ) -> Tuple[List[DuplicateGroup], List[QualityFlag]]:
    """Duplicate groups (sure ones first, then possible ones) and quality flags.

    Output is sorted and does not depend on the order of `units`. `progress`,
    when given, is called as progress(done, total) while possible duplicates are
    searched (the slow part of a big library).
    """
    settings = settings or Settings()
    copies = _build_copies(units, identities)
    keys = _strong_keys(copies)
    group_copies, group_keys = copies, keys
    if tv_guard_on(settings):
        tv = {uid for uid, c in copies.items() if looks_like_tv(c.unit)}
        if tv:   # TV episodes are never grouped as duplicates (see the module doc)
            group_copies = {uid: c for uid, c in copies.items() if uid not in tv}
            group_keys = {uid: k for uid, k in keys.items() if uid not in tv}
    groups = _duplicate_groups(group_copies, group_keys, settings)
    removed = {m.unit_id for g in groups for m in g.members if m.action == "remove"}
    possibles = _possible_groups(group_copies, group_keys, removed, settings, progress)
    flags = _quality_flags(copies, keys, settings)
    return sorted(groups, key=lambda g: g.group_id) + possibles, flags
