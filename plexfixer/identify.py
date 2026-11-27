"""Work out WHICH movie each MovieUnit is.

Phase 1 identifies movies from what is already on disk: the tinyMediaManager
.nfo ids first, then Plex match-id tags in the folder and file names
("{imdb-tt0372784}", "{tmdb-272}"), then the folder and file names. An
optional online lookup (online.Lookup) can help the units that have none of
these, but phase 1 normally runs without it.

Public functions
----------------
- clean_collection_name(name) -> str
- collection_from_container(name) -> Optional[str]
- name_key(norm_title, year) -> str
- name_tag_ids(unit) -> (imdb id, tmdb id, conflict)
- identify_unit(unit) -> Identity
- identify_units(units, online=None) -> Dict[unit id, Identity]
- needs_lookup(units, identities) -> List[unit id]

Identity keys
-------------
- "imdb:tt0123456"  the .nfo has an IMDb id (always preferred); without .nfo
                    ids, an "{imdb-tt0123456}" tag in the movie's own folder
                    or file name (source "name-tag")
- "tmdb:12345"      the .nfo has only a TMDB id; without .nfo ids, only a
                    "{tmdb-12345}" tag in the names (source "name-tag")
- "name:<norm_title>|<year>"  no ids; title + year from the folder name, or
                    from the file name when the folder name has no year or
                    the folder is shared / the library root
- "unit:<unit id>"  no ids and no year anywhere: never merges with anything

Match-id tags in the names (judgement calls)
--------------------------------------------
- Only the movie's own names count: its own folder (not a shared folder, a
  collection folder or the library root), then its main file. names.parse_name
  reads the tags into ParsedName.imdb_id / tmdb_id.
- The ids come from ONE name, the folder's first. Ids of different kinds in the
  folder and the file are never combined, since nothing proves they are the
  same movie; ids of the same kind that differ are a conflict (NOTE_TAGS_DIFFER).
- Title and year come from the tagged name when it has both, so the id and the
  title describe the same movie; otherwise from best_name().
- An .nfo id always wins. A tag with a different id of the same kind as the
  .nfo gives NOTE_TAG_NOT_NFO; a tmdb tag next to an IMDb-only .nfo is not
  compared.

Confidence (judgement call, documented here once)
-------------------------------------------------
- "high"   ids from the .nfo, and the .nfo agrees with the name, the length and
           any id tag in the names; or, without .nfo ids, a match-id tag in the
           names (it names the exact movie, which is how Plex uses it)
- "medium" ids from the .nfo but something disagrees (see the notes), id tags
           in the folder and file names that disagree, or no ids but a title and
           a year from the name ("Kung Fu Panda 3 (2016)").
           Name-only matches are never "high": the report then tells the user
           those copies were matched by name only.
- "low"    no ids and no year
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Tuple

from . import names
from .models import Identity, MovieUnit, NfoInfo, ParsedName

# Note texts. report.py rewords these two for the reader, so keep them exact.
NOTE_NFO_DIFFERENT = "nfo may be for a different movie"
NOTE_RUNTIME = "runtime does not match nfo"
# Notes about Plex match-id tags in the names. report.py shows unknown notes as they are
# (capitalised, with a full stop), so these are plain sentences.
NOTE_TAG_NOT_NFO = ("the movie ID in the folder or file name does not match the movie info "
                    "file (.nfo)")
NOTE_TAGS_DIFFER = "the folder name and the file name have different movie IDs"

# Identity.source of an identity read from a match-id tag in the names.
SOURCE_NAME_TAG = "name-tag"

# The .nfo title must be at least this similar to the name, unless the years agree.
TITLE_MISMATCH_SIMILARITY = 0.5
# Years further apart than this count as different.
YEAR_SLACK = 1
# The .nfo runtime may differ from the real length by max(10 min, 10 %).
RUNTIME_TOLERANCE_S = 600.0
RUNTIME_TOLERANCE_PCT = 0.10
# Only online matches with this confidence are used (then capped at "medium").
ONLINE_ACCEPT = ("high",)

CONFIDENCE_RANK = {"high": 0, "medium": 1, "low": 2}

# ---------------------------------------------------------------------------
# Collection names
# ---------------------------------------------------------------------------

_SEP = r"(?:\s*[-–—:]\s*|\s+)"
_COLLECTION_RE = re.compile(_SEP + r"(?:the\s+)?(?:complete\s+)?collection\s*$", re.IGNORECASE)
_BRACKET_COLLECTION_RE = re.compile(r"\s*[\(\[]\s*(?:the\s+)?(?:complete\s+)?collection\s*[\)\]]\s*$",
                                    re.IGNORECASE)
_DASH_SAGA_RE = re.compile(r"\s*[-–—:]\s*(?:the\s+)?(?:complete\s+)?saga\s*$", re.IGNORECASE)
_TRIM_CHARS = " -–—:,."


def _collapse(text: str) -> str:
    """Collapse runs of whitespace and trim the ends."""
    return " ".join((text or "").split())


def clean_collection_name(name: str) -> str:
    """Display name for a collection: drop a trailing "Collection" and tidy spaces.

    "Kung Fu Panda Collection" -> "Kung Fu Panda"; "Harry Potter " -> "Harry Potter";
    "Alien - The Complete Collection" -> "Alien"; "Twilight - Saga" -> "Twilight";
    "The Twilight Saga" stays as it is (Saga is only dropped after a dash).
    A name that would become empty is returned trimmed but otherwise unchanged
    ("Collection" stays "Collection"). Applying it twice gives the same result.
    """
    text = _collapse(name)
    if not text:
        return ""
    cleaned = text
    for regex in (_BRACKET_COLLECTION_RE, _COLLECTION_RE, _DASH_SAGA_RE):
        cleaned = regex.sub("", cleaned).strip(_TRIM_CHARS)
    return cleaned or text


# Words that describe a box set rather than the series, at the end of a folder name.
_SERIES_WORDS = (r"trilogy|quadrilogy|duology|dilogy|pentalogy|hexalogy|anthology|"
                 r"box\s*set|boxset|collection|series|franchise|complete(?:\s+saga)?|"
                 r"saga\s+complete|\d+\s*-?\s*(?:film|movie)s?")
_SERIES_TAIL_RE = re.compile(_SEP + r"(?:the\s+)?(?:" + _SERIES_WORDS + r")\s*$", re.IGNORECASE)
_SERIES_BRACKET_RE = re.compile(r"\s*[\(\[]\s*(?:the\s+)?(?:" + _SERIES_WORDS + r")\s*[\)\]]\s*$",
                                re.IGNORECASE)
_RANGE_TAIL_RE = re.compile(r"(?:\s+|\s*[-–—]\s*)[\(\[]?\d{1,4}\s*[-–—]\s*\d{1,4}"
                            r"[\)\]]?\s*$")
# Sub-folders that hold extra copies made by a program, not a collection.
_NOT_COLLECTION_DIRS = {"plex versions", "optimized for tv", "optimized for mobile", "subs",
                        "subtitles", "extras", "featurettes", "other", "specials"}


def _strip_series_tail(text: str) -> str:
    """Remove trailing "Trilogy", "[Quadrilogy]", "1-3", "Complete Saga"... until stable."""
    previous = None
    while previous != text:
        previous = text
        for regex in (_RANGE_TAIL_RE, _SERIES_BRACKET_RE, _SERIES_TAIL_RE):
            stripped = regex.sub("", text).strip(_TRIM_CHARS)
            if stripped:
                text = stripped
    return text


def collection_from_container(name: str) -> Optional[str]:
    """Collection name from a folder that holds several movies, or None.

    "Harry Potter " -> "Harry Potter"; "X-Men" -> "X-Men";
    "Scary Movie [Quadrilogy]" -> "Scary Movie"; "Lion King the Trilogy 1-3" ->
    "Lion King"; "HARRY POTTER COMPLETE SAGA" -> "Harry Potter".
    Returns None for names that look like ONE movie's folder (they have a
    year, e.g. "21 & Over (2013) 720p") and for program folders such as
    "Plex Versions", so a stray sub-folder never invents a collection.
    """
    text = _collapse(name)
    if not text or text.casefold() in _NOT_COLLECTION_DIRS:
        return None
    parsed = names.parse_name(text)
    if parsed.year is not None:
        return None
    text = _strip_series_tail(clean_collection_name(text))
    reparsed = names.parse_name(text)
    if reparsed.release_tags and reparsed.title.strip():
        text = _strip_series_tail(reparsed.title)
    text = names.display_title(clean_collection_name(text))
    return text or None


def _container_collection(unit: MovieUnit) -> Optional[str]:
    """Collection from the folder(s) between the root and the movie folder."""
    container = (unit.container_relpath or "").strip("/")
    if not container:
        return None
    parts = container.split("/")
    # Any part that looks like a movie folder ("Movie (2013) 720p/Plex Versions")
    # means this is not a collection folder.
    if any(names.parse_name(p).year is not None for p in parts):
        return None
    return collection_from_container(parts[-1])


def _shared_folder_collection(unit: MovieUnit) -> Optional[str]:
    """A folder holding several different movies with no year in its name is a box set."""
    if not unit.shared_folder or not unit.folder_relpath:
        return None
    return collection_from_container(unit.folder_relpath.rstrip("/").split("/")[-1])


def _collection(unit: MovieUnit) -> Tuple[Optional[str], Optional[int]]:
    """(collection, collection_id): the .nfo set, else the container or box-set folder."""
    nfo = unit.nfo
    if nfo is not None and nfo.set_name:
        cleaned = clean_collection_name(nfo.set_name)
        if cleaned:
            return cleaned, nfo.set_tmdb_id
    return _container_collection(unit) or _shared_folder_collection(unit), None


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------

def name_key(norm_title: str, year: Optional[int]) -> str:
    """The identity key for a title + year: "name:kung fu panda 3|2016".

    decide.py uses this same function for the keys of .nfo groups, so a
    name-only copy can join the group of the same movie.
    """
    return "name:{}|{}".format(norm_title or "", "" if year is None else int(year))


def _has_title(parsed: Optional[ParsedName]) -> bool:
    return parsed is not None and bool((parsed.norm_title or "").strip())


def own_folder_name(unit: MovieUnit) -> Optional[ParsedName]:
    """The parsed folder name when the folder belongs to this movie alone, else None."""
    if not unit.folder_relpath or unit.shared_folder:
        return None
    return unit.parsed_folder


def name_candidates(unit: MovieUnit) -> List[ParsedName]:
    """The parsed names that describe this unit: its own folder, then its main file."""
    out = []
    for parsed in (own_folder_name(unit), unit.parsed_file):
        if _has_title(parsed):
            out.append(parsed)
    return out


def best_name(unit: MovieUnit) -> Tuple[Optional[ParsedName], str]:
    """(parsed name, source) used for a name-based identity.

    The folder name wins when it has a year; otherwise the file name when IT
    has a year; otherwise whichever exists (folder first).
    """
    folder, file_ = own_folder_name(unit), unit.parsed_file
    for parsed, source in ((folder, "name-folder"), (file_, "name-file")):
        if _has_title(parsed) and parsed.year is not None:
            return parsed, source
    for parsed, source in ((folder, "name-folder"), (file_, "name-file")):
        if _has_title(parsed):
            return parsed, source
    return None, "name-file"


def _stem_title(unit: MovieUnit) -> str:
    """Last-resort title: the main video's file name without its extension."""
    if unit.videos:
        stem = names.split_known_ext(unit.videos[0].name)[0]
        if stem.strip():
            return stem.strip()
    return unit.id or "Unknown"


def _edition(unit: MovieUnit) -> Optional[str]:
    """Edition: the .nfo <edition>, else the folder name's, else the file name's.

    nfo.edition None means "not stated" (tinyMediaManager writes NONE even for
    special cuts), so the names are still consulted.
    """
    nfo = unit.nfo
    if nfo is not None and nfo.edition and not names.is_not_edition(nfo.edition):
        return names.canonical_edition(nfo.edition) or nfo.edition
    for parsed in (own_folder_name(unit), unit.parsed_file):
        if parsed is not None and parsed.edition and not names.is_not_edition(parsed.edition):
            return parsed.edition
    return None


# ---------------------------------------------------------------------------
# Plex match-id tags in the names ({imdb-tt0372784}, {tmdb-272})
# ---------------------------------------------------------------------------

def _tag_ids(parsed: Optional[ParsedName]) -> Tuple[Optional[str], Optional[int]]:
    """(imdb id, tmdb id) of the match-id tags in one parsed name."""
    if parsed is None:
        return None, None
    return getattr(parsed, "imdb_id", None) or None, getattr(parsed, "tmdb_id", None) or None


def _ids_differ(a: Tuple[Optional[str], Optional[int]],
                b: Tuple[Optional[str], Optional[int]]) -> bool:
    """True when two (imdb id, tmdb id) pairs hold different ids of the same kind."""
    if a[0] and b[0] and a[0].strip().lower() != b[0].strip().lower():
        return True
    return bool(a[1] and b[1] and int(a[1]) != int(b[1]))


def _tagged_names(unit: MovieUnit) -> List[ParsedName]:
    """The unit's own folder name and main file name that carry a match-id tag (folder first).

    A shared folder or the library root is not the movie's own (see own_folder_name),
    and a collection folder is never looked at, so their tags are never used.
    """
    return [parsed for parsed in (own_folder_name(unit), unit.parsed_file)
            if any(_tag_ids(parsed))]


def name_tag_ids(unit: MovieUnit) -> Tuple[Optional[str], Optional[int], bool]:
    """(imdb id, tmdb id, conflict) from the Plex match-id tags in the unit's own names.

    Both ids come from ONE name: the movie's own folder when it carries a tag,
    otherwise the main file. conflict is True when the folder and the file
    carry different ids of the same kind. (None, None, False) without tags.
    """
    tagged = _tagged_names(unit)
    if not tagged:
        return None, None, False
    imdb_id, tmdb_id = _tag_ids(tagged[0])
    conflict = any(_ids_differ((imdb_id, tmdb_id), _tag_ids(other)) for other in tagged[1:])
    return imdb_id, tmdb_id, conflict


# ---------------------------------------------------------------------------
# Sanity checks for .nfo identities
# ---------------------------------------------------------------------------

def _nfo_titles(nfo: NfoInfo) -> List[str]:
    """Normalised titles the .nfo gives (title and original title)."""
    out = []
    for title in (nfo.title, nfo.original_title):
        norm = names.norm_title(title or "")
        if norm and norm not in out:
            out.append(norm)
    return out


def _name_verdict(nfo: NfoInfo, parsed: ParsedName) -> str:
    """"agree", "disagree" or "unknown" for one parsed name against the .nfo."""
    titles = _nfo_titles(nfo)
    similarity = max((names.title_similarity(t, parsed.norm_title) for t in titles), default=0.0)
    years_known = nfo.year is not None and parsed.year is not None
    if similarity >= TITLE_MISMATCH_SIMILARITY:
        return "agree"
    if years_known and abs(nfo.year - parsed.year) <= YEAR_SLACK:
        return "agree"
    if years_known:
        return "disagree"
    return "unknown"


def nfo_disagrees_with_name(unit: MovieUnit) -> bool:
    """True when the .nfo looks like it describes a different movie than the name.

    A name disagrees when its title is not similar (< 0.5) AND its year is
    more than one year off. The .nfo is suspect when at least one name
    disagrees and no name agrees, so an .nfo that matches the FILE name of a
    badly named folder is trusted.
    """
    nfo = unit.nfo
    if nfo is None or not _nfo_titles(nfo):
        return False
    verdicts = [_name_verdict(nfo, p) for p in name_candidates(unit)]
    return "disagree" in verdicts and "agree" not in verdicts


def runtime_disagrees(unit: MovieUnit) -> bool:
    """True when the .nfo runtime and the measured length differ by > max(10 min, 10 %).

    Skipped for multi-part movies (only the first part is measured) and when
    either value is missing.
    """
    nfo, probe = unit.nfo, unit.probe
    if nfo is None or not nfo.runtime_min or probe is None or not probe.ok:
        return False
    if not probe.duration_s or len(unit.videos) > 1:
        return False
    expected = float(nfo.runtime_min) * 60.0
    tolerance = max(RUNTIME_TOLERANCE_S, RUNTIME_TOLERANCE_PCT * expected)
    return abs(expected - float(probe.duration_s)) > tolerance


def tags_disagree_with_nfo(unit: MovieUnit) -> bool:
    """True when a match-id tag in the unit's own names has another id than the .nfo.

    Only ids of the same kind are compared, so a "{tmdb-272}" tag next to an
    .nfo that has only an IMDb id is not a disagreement.
    """
    nfo = unit.nfo
    if nfo is None:
        return False
    nfo_ids = ((nfo.imdb_id or "").strip().lower() or None, nfo.tmdb_id or None)
    return any(_ids_differ(_tag_ids(parsed), nfo_ids) for parsed in _tagged_names(unit))


def _add_note(identity: Identity, note: str) -> None:
    """Append a note once."""
    if note not in identity.notes:
        identity.notes.append(note)


# ---------------------------------------------------------------------------
# Identify
# ---------------------------------------------------------------------------

def nfo_key(nfo: Optional[NfoInfo]) -> Optional[str]:
    """"imdb:<id>" or "tmdb:<id>" from an .nfo, or None when it has no ids."""
    if nfo is None:
        return None
    if nfo.imdb_id:
        return "imdb:" + nfo.imdb_id.strip().lower()
    if nfo.tmdb_id:
        return "tmdb:{}".format(int(nfo.tmdb_id))
    return None


def _identify_from_nfo(unit: MovieUnit, key: str) -> Identity:
    """Identity from the .nfo ids, checked against the names and the real length."""
    nfo = unit.nfo
    parsed, _ = best_name(unit)
    title = _collapse(nfo.title or "") or (parsed.title if parsed else "") or _stem_title(unit)
    collection, collection_id = _collection(unit)
    identity = Identity(
        key=key, title=title, year=nfo.year if nfo.year else (parsed.year if parsed else None),
        edition=_edition(unit), imdb_id=nfo.imdb_id or None, tmdb_id=nfo.tmdb_id or None,
        collection=collection, collection_id=collection_id, source="nfo", confidence="high")
    if nfo_disagrees_with_name(unit):
        _add_note(identity, NOTE_NFO_DIFFERENT)
        identity.confidence = "medium"
    if runtime_disagrees(unit):
        _add_note(identity, NOTE_RUNTIME)
        identity.confidence = "medium"
    if tags_disagree_with_nfo(unit):
        _add_note(identity, NOTE_TAG_NOT_NFO)
        identity.confidence = "medium"
    return identity


def _identify_from_tags(unit: MovieUnit, tagged: List[ParsedName]) -> Identity:
    """Identity from the Plex match-id tags in the names (the unit has no .nfo ids).

    A tag names the exact movie, so the confidence is "high" like an .nfo id;
    tags of one kind that differ between the folder and the file make it
    "medium" with NOTE_TAGS_DIFFER. Title and year come from the tagged name
    when it has both, otherwise from best_name().
    """
    imdb_id, tmdb_id, conflict = name_tag_ids(unit)
    first = tagged[0]
    parsed = first if _has_title(first) and first.year is not None else best_name(unit)[0]
    key = "imdb:" + imdb_id if imdb_id else "tmdb:{}".format(int(tmdb_id))
    title = parsed.title if parsed is not None and parsed.title.strip() else _stem_title(unit)
    collection, collection_id = _collection(unit)
    identity = Identity(
        key=key, title=title, year=parsed.year if parsed is not None else None,
        edition=_edition(unit), imdb_id=imdb_id, tmdb_id=tmdb_id, collection=collection,
        collection_id=collection_id, source=SOURCE_NAME_TAG, confidence="high")
    if conflict:
        _add_note(identity, NOTE_TAGS_DIFFER)
        identity.confidence = "medium"
    return identity


def _identify_from_name(unit: MovieUnit) -> Identity:
    """Identity from the folder or file name (no .nfo ids)."""
    parsed, source = best_name(unit)
    collection, collection_id = _collection(unit)
    if parsed is not None and parsed.year is not None:
        key, year, confidence = name_key(parsed.norm_title, parsed.year), parsed.year, "medium"
    else:
        key, year, confidence = "unit:" + unit.id, None, "low"
    title = parsed.title if parsed is not None and parsed.title.strip() else _stem_title(unit)
    return Identity(key=key, title=title, year=year, edition=_edition(unit),
                    collection=collection, collection_id=collection_id,
                    source=source, confidence=confidence)


def identify_unit(unit: MovieUnit) -> Identity:
    """The Identity of one unit, without any online help.

    .nfo ids first, then Plex match-id tags in the names, then the names.
    """
    key = nfo_key(unit.nfo)
    if key is not None:
        return _identify_from_nfo(unit, key)
    tagged = _tagged_names(unit)
    if tagged:
        return _identify_from_tags(unit, tagged)
    return _identify_from_name(unit)


def _wants_online(identity: Identity) -> bool:
    """Units with low confidence or no ids are worth an online lookup."""
    return identity.confidence == "low" or (not identity.imdb_id and not identity.tmdb_id)


def _duration(unit: MovieUnit) -> Optional[float]:
    """Measured length in seconds of a single-file movie, else None."""
    probe = unit.probe
    if probe is None or not probe.ok or not probe.duration_s or len(unit.videos) > 1:
        return None
    return float(probe.duration_s)


def _apply_online(identity: Identity, match: Optional[dict]) -> None:
    """Use a confident online match: its ids become the key, source "online".

    Online matches are capped at "medium" confidence, so a duplicate group
    that relies on one is always shown to the user before anything is removed.
    A less sure match only leaves a note.
    """
    if not isinstance(match, dict):
        return
    imdb_id = (match.get("imdb_id") or "").strip().lower() or None
    tmdb_id = match.get("tmdb_id") or None
    title = _collapse(str(match.get("title") or "")) or identity.title
    year = match.get("year") or None
    if match.get("confidence") not in ONLINE_ACCEPT or not (imdb_id or tmdb_id):
        if title and match.get("confidence") == "medium":
            guess = "{} ({})".format(title, year) if year else title
            _add_note(identity, "online lookup suggests {}, but the match is not certain"
                      .format(guess))
        return
    identity.key = "imdb:" + imdb_id if imdb_id else "tmdb:{}".format(int(tmdb_id))
    identity.imdb_id, identity.tmdb_id = imdb_id, int(tmdb_id) if tmdb_id else None
    identity.title, identity.year = title, int(year) if year else identity.year
    identity.source, identity.confidence = "online", "medium"
    if not identity.collection and match.get("collection"):
        identity.collection = clean_collection_name(str(match["collection"])) or None
        identity.collection_id = match.get("collection_id") or None
    _add_note(identity, "identified online by its name")


def _lookup_online(unit: MovieUnit, identity: Identity, online) -> None:
    """Ask the online lookup about one unit. Problems never stop the scan."""
    parsed, _ = best_name(unit)
    if parsed is None:
        return
    try:
        match = online.identify(parsed, _duration(unit))
    except Exception:  # an online problem must not break the whole scan
        _add_note(identity, "online lookup failed")
        return
    _apply_online(identity, match)


def identify_units(units: Iterable[MovieUnit], online=None) -> Dict[str, Identity]:
    """Identify every unit. Returns {unit id: Identity}, in unit-id order.

    `online` is an optional online.Lookup (anything with
    identify(parsed, duration_s) -> dict). It is asked only about units with
    low confidence or no ids; a missing collection is filled from its answer.
    """
    ordered = sorted(units, key=lambda u: u.id)
    identities = {unit.id: identify_unit(unit) for unit in ordered}
    if online is not None:
        for unit in ordered:
            identity = identities[unit.id]
            if _wants_online(identity):
                _lookup_online(unit, identity, online)
    return identities


def _has_nfo_ids(unit: MovieUnit) -> bool:
    return nfo_key(unit.nfo) is not None


def needs_lookup(units: Iterable[MovieUnit], identities: Dict[str, Identity]) -> List[str]:
    """Unit ids that need an online lookup, sorted.

    That is: no .nfo ids and low confidence (no year anywhere, e.g.
    "2018 Tomb Raider 1080p"), or a note that the .nfo may be for a
    different movie. A unit with no identity at all is listed too.
    """
    out = set()
    for unit in units:
        identity = identities.get(unit.id)
        if identity is None:
            out.add(unit.id)
        elif not _has_nfo_ids(unit) and identity.confidence == "low":
            out.add(unit.id)
        elif NOTE_NFO_DIFFERENT in identity.notes:
            out.add(unit.id)
    return sorted(out)
