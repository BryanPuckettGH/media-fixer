"""Plan a tidy folder layout for the movie library (a PREVIEW: nothing is changed).

    plan_layout(scan, identities, groups, flags, settings)
        -> (layout: List[LayoutItem], operations: List[Operation],
            collections: Dict[str, List[str]])

The target layout is ``[Collection/]Title (Year)[ {edition-X}][ [quality]]/``
(quality: "4K HDR", "4K", "1080p", "720p", "SD"; see quality_tag) with the
movie file named like its folder, artwork under standard names (poster.jpg,
fanart.jpg, clearlogo.png ...), the .nfo and subtitles renamed to match the
movie, and removed things (duplicate copies, samples, junk) sent to the holding
folder. This module only DESCRIBES those steps as `Operation`s; it never reads
or writes the file system (it works only from the ScanResult).

Order of the operations (so a future, separately approved "apply" step can run
them top to bottom):
  1. to_holding    removals first, so a kept copy can take over the name of a
                   removed copy's folder ("Alien (1979)" held, then re-created)
  2. mkdir         collection folders first, then parents before children
  3. move          one per file whose path changes (order does not matter: a
                   move never targets a path where another file still is)
  4. rmdir_if_empty deepest folder first
Within each kind the list is sorted, so the same input always gives the same
list.

Choices made where the spec was open (also listed in the integrator notes):
- Only kept movies get a LayoutItem. Removed copies are shown by the report's
  duplicate section and would otherwise be drawn as folders that stay.
- A removed copy whose folder holds nothing else (no other movie, no
  unfinished download, no file that belongs to no movie, no skipped folder)
  goes to holding as ONE folder operation; otherwise each of its files goes.
- "Review" removals count as removed for the layout; their operations have
  status "review". Safety net: a group removal is ignored when that group's
  keeper is missing or is itself removed, so the last copy is never removed.
  A quality flag with suggested_action "remove" sends the
  unit to holding (category "quality", status "review") only when another
  kept copy of the same identity stays; otherwise it stays with a note and is
  tidied like any other movie.
- collection_min_movies counts DIFFERENT movies (identity keys), so a 4K and a
  1080p copy of one film do not make a collection folder on their own.
- When the identity is missing for a unit, title/year/edition come from the
  folder name (or the file name for loose or shared-folder units) and the
  collection from the container folder ("Harry Potter " -> "Harry Potter").
- Moves of a movie whose identity confidence is "low", or whose identity says
  the nfo may be for a different movie, have status "review".
- Folder names are capped at 110 characters so that version, part and
  subtitle suffixes still fit in the 150-character limit for file names.
- A movie whose folder already has its tidy name keeps it even when other
  units sit inside that folder or share it ("Memento (2000)/Bonus/Interview.mkv",
  a badly named trailer next to the movie): those units move out to their own
  folders, or stay as they are when they are left alone, so they never push the
  movie to " (2)".
- Editions: the text in "{edition-...}" is at most 32 characters (Plex's limit),
  cut at a word boundary. When a name already has an "{edition-...}" tag for the
  same edition the tidy writes, the user's spelling inside the braces stays
  ("{edition-Special Edition}" does not become "{edition-Special}"). Whether a
  movie gets a tag at all is decided as before: Theatrical, Remastered and an
  edition the title already holds get none.
- Plex match ids: a valid " {imdb-tt0123456}" / " {tmdb-123}" already in a
  movie's own folder name stays there whatever settings.id_tag says (for a loose
  file or a shared folder, the tag in its video name goes on its new folder).
  The file of a one-file movie keeps such a tag when its name already has it,
  so Plex's own example "Batman Begins (2005) {imdb-tt0372784}/Batman Begins
  (2005) {imdb-tt0372784}.mp4" stays as it is. When the movie info has another
  id of the same kind, the id in the name is kept, a note says so, and that
  movie's moves get status "review" (the id decides which movie Plex shows).
- Case-only renames ("alien (1979)" -> "Alien (1979)") are ordinary file moves
  into the new spelling, with no mkdir and no rmdir for the old spelling, and a
  note: Mac and Windows treat both spellings as the same folder, so the apply
  step must rename the folder itself in two steps.
- Subtitles in the movie folder or in subtitle folders below it ("Subs/",
  "Subtitles/VobSub/") go next to the movie file, where Plex reads them:
  "<name>.<lang>[.forced][.sdh][.cc].<ext>". Subtitles in other sub-folders
  (Extras/, Plex Versions/) keep their sub-folder and name. The language comes from the
  scan (FileEntry.sub_lang) or names.subtitle_info(), with two extra tries for
  real-world names: a leading "2_" is ignored ("2_English.srt") and the last
  word is checked for a full language name ("... ID10 - fr-French_Forced.idx").
  When two subtitles want the same name the later one keeps a short part of its
  old name ("<name>.Traditional.zh.srt") or gets a number ("<name>.2.en.srt").
  Unknown-language subtitles keep their old suffix: "<old stem>.xyz.srt" ->
  "<name>.xyz.srt"; one whose name does not start with the movie's old file
  name becomes "<name>.<old stem>.srt". .idx/.sub pairs always share a stem.
- Artwork at the top of the movie folder is renamed to models.ART_BASENAMES
  (the extension is kept, in lower case). When two pictures have the same
  type (poster.jpg and X-poster.png, or one from each kept version), a picture
  Plex can show (jpg, jpeg, png, tbn) beats one it cannot (webp, gif, bmp),
  then the bigger one is kept, and the other goes to holding ("cleanup"). Pictures of an
  unknown type and pictures in sub-folders keep their names and sub-folders.
- Extra .nfo files (other than the one that belongs to the movie), extras and
  other files keep their names and sub-folders.
- Loose files that are junk or system files (".DS_Store" in the main folder or
  in a collection folder) go to holding; other loose files are left alone.
- Empty folders that the scan found (and that are not part of a movie that is
  left alone) get rmdir_if_empty with category "cleanup".
- Copies that decide.py counts as one movie share one identity here, even when
  their identity keys differ (a copy matched by name joins the .nfo copy with
  the same title and year; a "tmdb:" copy joins the "imdb:" copy with the same
  TMDB id). Every copy of such a group gets the key, title, year, ids and
  collection of the group's best identity (.nfo first), so a kept second copy
  (the 1080p version next to a 4K copy) or a kept name-only copy lands in the
  same folder and collection as the .nfo copy. Edition, confidence and notes
  stay each copy's own. The caller's identities are not changed.

Naming choices from Settings (the defaults give exactly the names above):
- quality_tags=False: no " [4K HDR]" / " [1080p]" at the end of folder and
  file names. Several kept copies in one folder still get their distinct
  " - 4K HDR" / " - 1080p" version suffixes (Plex needs different names).
- id_tag="imdb" / "tmdb": Plex's " {imdb-tt0123456}" / " {tmdb-123}" goes in
  the movie FOLDER name only, after the year and the edition, before the
  quality tag: "Gladiator (2000) {edition-Extended} {imdb-tt0172495} [1080p]".
  Only when the id is known (an "imdb" choice with only a TMDB id adds
  nothing), and never instead of an id tag the name already has (see "Plex
  match ids" above). Files keep the name without the id, unless the file name
  already has it.
- use_collections=False: no collection folders; every movie goes to the top
  of the library (collection_min_movies only matters when it is True).
- TV-episode guard (library_type "movies"): a unit whose video or own folder
  name looks like a TV episode or season (decide.looks_like_tv: "S01E02",
  "[S02]", "1x02" or "Season 2" after the year) is left alone with the note
  NOTE_TV and is never sent to holding as a duplicate or low-quality copy.
"""
from __future__ import annotations

import dataclasses
import itertools
import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set, Tuple

from . import names
from .decide import looks_like_tv, strong_group_keys, tv_guard_on
from .fsview import join_rel
from .models import normalize_target
from .models import (
    ART_BASENAMES,
    SET_ART_TYPES,
    WANTED_ART,
    DuplicateGroup,
    FileEntry,
    Identity,
    Kind,
    LayoutItem,
    MovieUnit,
    Operation,
    QualityFlag,
    ScanResult,
    Settings,
)

__all__ = ["plan_layout", "movie_folder_name", "quality_tag", "guess_subtitle_language",
           "align_identities"]

# Folder names stay this short so " - 2160p - pt2.mkv" or a subtitle suffix fits.
FOLDER_NAME_MAX_CHARS = 110
FOLDER_NAME_MAX_BYTES = 190
# Plex reads at most this many characters of the text in "{edition-...}" (support.plex.tv,
# "Naming and organizing your movie files": Multiple Editions). Longer text is cut at a
# word boundary.
EDITION_MAX_CHARS = 32
# A part of an old subtitle name is reused only when it is this short.
SUB_DESCRIPTOR_MAX = 30
# How many " (2)", " (3)" ... names are tried before a file is left where it is.
MAX_NUMBERED = 200

_SUB_PAIR_EXTS = (".idx", ".sub")
_SUB_DIR_RE = re.compile(r"sub", re.IGNORECASE)   # Subs, Subtitles, VobSub ...
_FLAG_WORDS = {"forced": "forced", "foreign": "forced", "sdh": "sdh", "hi": "sdh",
               "hoh": "sdh", "cc": "cc"}
_FLAG_ORDER = ("forced", "sdh", "cc")
_LEADING_NUMBER_RE = re.compile(r"^\d+[\s._-]+")
_BRACKET_FLAG_RE = re.compile(r"[\(\[]\s*(?:sdh|forced|cc|hi|hoh)\s*[\)\]]", re.IGNORECASE)
_COLLECTION_SUFFIX_RE = re.compile(r"\s*-?\s*collection\s*$", re.IGNORECASE)
_QUALITY_PROBLEMS = ("very_low_resolution", "tiny_video", "suspected_sample")
_SET_ART_TO_TYPE = {"movieset-poster": "poster", "movieset-fanart": "fanart"}

# Plain-English reasons (the report shows these to the user).
R_JUNK = "Advert or leftover file from a download site; not needed."
R_SYSTEM = "Hidden system file made by macOS or Windows; not needed."
R_SAMPLE = "Short sample clip that came with the download; not the movie."
R_VIDEO = "Movie file gets the standard Plex name."
R_NFO = "Movie info file (.nfo) renamed to match the movie."
R_SUB = "Subtitle renamed to match the movie so Plex finds it."
R_ALONG = "Moves along with the movie."
R_OLD_DIR = "Old folder; it will be empty after the tidy-up."
R_EMPTY_DIR = "Empty folder; nothing is inside."
NOTE_TV = "looks like a TV episode - put TV shows in a separate TV library"
_IMDB_ID_RE = re.compile(r"^tt\d{5,10}$")
# An id tag in either syntax: Plex's "{imdb-tt0123456}" / "{tmdb-123}" or Jellyfin's and
# Emby's "[imdbid-tt0123456]" / "[tmdbid-123]" ("[tmdbid=123]" too).
_OWN_ID_RE = re.compile(r"[\{\[](?:imdb(?:id)?[-=](tt\d{5,10})|tmdb(?:id)?[-=]([1-9]\d{0,8}))[\}\]]",
                        re.IGNORECASE)
# Which names a media server reads: how it wants the id and where the edition goes.
_ID_STYLE = {"plex": "braces", "infuse": "braces", "jellyfin": "brackets", "emby": "brackets",
             "kodi": None, "generic": None}
_EDITION_IN_FOLDER = ("plex", "infuse")
# Servers that want every edition and version of a movie in ONE folder whose name each file
# name starts with ("Blade Runner (1982)/Blade Runner (1982) - Final Cut [4K].mkv"): the
# shared folder gets no quality tag, the files keep theirs.
_ONE_FOLDER_TARGETS = ("jellyfin", "emby", "kodi")
# Servers that read ".default" in a subtitle name (the subtitle that plays by default).
_DEFAULT_SUB_TARGETS = ("jellyfin", "emby")
# A folder with no movie in it may go to holding only when everything in it is one of these.
_LEFTOVER_KINDS = {Kind.SAMPLE: "a sample clip", Kind.SUBTITLE: "subtitles",
                   Kind.ARTWORK: "pictures", Kind.NFO: "an info file", Kind.JUNK: "download junk",
                   Kind.SYSTEM: None}
_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tbn")
# Picture formats Plex shows as local artwork (support.plex.tv, local media assets for movies).
_PLEX_ART_EXTS = (".jpg", ".jpeg", ".png", ".tbn")
# Plex-style "{...}" groups in a name; "{edition-...}" is read the way names.parse_name reads it.
_BRACES_RE = re.compile(r"\{([^{}]*)\}")
_EDITION_TAG_RE = re.compile(r"edition-(.+)$", re.IGNORECASE | re.DOTALL)
# Skipped folders that Plex itself makes; a hand-picked holding folder may contain them.
_PLEX_OWN_RE = re.compile(r"\bplex\b", re.IGNORECASE)


def _partial_movie(entry: FileEntry) -> bool:
    """True for an unfinished download that is not just a picture ("Movie.mkv.part")."""
    inner = os.path.splitext(os.path.splitext(entry.name)[0])[1]
    return inner.lower() not in _IMAGE_EXTS


# ---------------------------------------------------------------------------
# Small pure helpers
# ---------------------------------------------------------------------------

def _cf(path: str) -> str:
    """Key for a path as the disk compares names: Mac and Windows disks ignore case, and
    a Mac (also through an SMB share) ignores how accents are spelled: "é" as one
    character (NFC) or as "e" plus an accent (NFD, how a Mac share lists names)."""
    return unicodedata.normalize("NFC", path).casefold()


def _same_name(a: str, b: str) -> bool:
    """True when a and b are the same name to the disk except perhaps for letter case."""
    return unicodedata.normalize("NFC", a) == unicodedata.normalize("NFC", b)


_SOURCE_RANK = {"fix": -1, "nfo": 0, "name-tag": 1, "online": 2, "name-folder": 3, "name-file": 4}
_CONFIDENCE_RANK = {"high": 0, "medium": 1, "low": 2}


def _identity_rank(unit_id: str, identity: Identity) -> Tuple[int, int, int, str]:
    """Best identity of a group first: from an .nfo, confident, with a collection, then A-Z."""
    return (_SOURCE_RANK.get(identity.source, 9), _CONFIDENCE_RANK.get(identity.confidence, 9),
            0 if identity.collection else 1, unit_id)


def align_identities(units: Iterable[MovieUnit],
                     identities: Dict[str, Identity]) -> Dict[str, Identity]:
    """Identities in which all copies of one movie (decide.py's groups) agree.

    Returns a new dict; changed entries are copies, the inputs are untouched.
    Key, title, year, imdb/tmdb ids and collection come from the group's best
    identity (see _identity_rank); a copy keeps its own collection only when
    the best identity has none. Edition, confidence, source and notes are
    each copy's own.
    """
    units = [u for u in units if u.id in identities]
    keys = strong_group_keys(units, identities)
    groups: Dict[str, List[str]] = {}
    for unit in units:
        groups.setdefault(keys.get(unit.id, identities[unit.id].key), []).append(unit.id)
    out = dict(identities)
    for member_ids in groups.values():
        if len(member_ids) < 2:
            continue
        best_id = min(member_ids, key=lambda uid: _identity_rank(uid, identities[uid]))
        best = identities[best_id]
        for uid in member_ids:
            ident = identities[uid]
            if uid == best_id:
                continue
            collection = best.collection or ident.collection
            collection_id = best.collection_id if best.collection else ident.collection_id
            if (ident.key, ident.title, ident.year, ident.imdb_id, ident.tmdb_id, ident.collection,
                    ident.collection_id) == (best.key, best.title, best.year, best.imdb_id,
                                             best.tmdb_id, collection, collection_id):
                continue
            out[uid] = dataclasses.replace(
                ident, key=best.key, title=best.title, year=best.year, imdb_id=best.imdb_id,
                tmdb_id=best.tmdb_id, collection=collection, collection_id=collection_id,
                notes=list(ident.notes))
    return out


def _parent(relpath: str) -> str:
    return relpath.rsplit("/", 1)[0] if "/" in relpath else ""


def _base(relpath: str) -> str:
    return relpath.rsplit("/", 1)[-1]


def _ancestors(relpath: str) -> List[str]:
    """Every folder above a path, nearest first, without the root ("a/b/c" -> a/b, a)."""
    out = []
    parent = _parent(relpath)
    while parent:
        out.append(parent)
        parent = _parent(parent)
    return out


def _is_under(path: str, folder: str) -> bool:
    """True when path is the folder itself or inside it (case-insensitive)."""
    if not folder:
        return True
    p, f = _cf(path), _cf(folder)
    return p == f or p.startswith(f + "/")


def _rel_to(relpath: str, folder: str) -> str:
    """Path of a file relative to its movie folder ("" folder = the root)."""
    return relpath[len(folder) + 1:] if folder else relpath


def _sort_key(path: str) -> Tuple[str, str]:
    return (_cf(path), path)


def _split_ext(name: str) -> Tuple[str, str]:
    """(stem, extension) using names.split_known_ext, falling back to os.path."""
    stem, ext = names.split_known_ext(name)
    if not ext:
        stem, ext = os.path.splitext(name)
    return stem, ext


def _cap_text(text: str, max_chars: int, max_bytes: int) -> str:
    """Cut text to a number of characters and UTF-8 bytes, without trailing spaces/dots."""
    while text and (len(text) > max_chars or len(text.encode("utf-8")) > max_bytes):
        text = text[:-1]
    return text.rstrip(" .")


_TRAILING_SEPARATORS = " .,;:-–—"


def _cap_words(text: str, max_chars: int, max_bytes: int) -> str:
    """Cut text to max_chars characters / max_bytes UTF-8 bytes at a word boundary.

    "Extended 20th Anniversary Collectors Cut" (40) -> "Extended 20th Anniversary";
    a separator left at the end goes too ("The Final Cut Remastered in 4K - Collector's
    Set" -> "The Final Cut Remastered in 4K"). A first word that is too long on its
    own is cut inside the word. Text that fits is returned unchanged.
    """
    def fits(value: str) -> bool:
        return len(value) <= max_chars and len(value.encode("utf-8")) <= max_bytes
    if fits(text):
        return text
    kept = ""
    for word in text.split():
        longer = kept + " " + word if kept else word
        if not fits(longer):
            break
        kept = longer
    kept = kept.rstrip(_TRAILING_SEPARATORS)
    return kept or _cap_text(text, max_chars, max_bytes)


def _edition_key(edition: Optional[str]) -> str:
    """Comparable edition, as decide.py compares them: "Special Edition" == "special"."""
    return (names.edition_label(edition) or "").strip().casefold() if edition else ""


def _edition_in_name(name: str) -> Optional[str]:
    """The text of the first "{edition-...}" tag in a name, spaces collapsed (None if none)."""
    for match in _BRACES_RE.finditer(name or ""):
        found = _EDITION_TAG_RE.match(match.group(1).strip())
        if found:
            return re.sub(r"\s+", " ", found.group(1)).strip() or None
    return None


def _id_tag_in_name(name: str, prefer: Optional[str] = None) -> Optional[str]:
    """A valid Plex id tag in a name, lower-case and without braces ("imdb-tt0372784").

    The first one of the kind `prefer` ("imdb"/"tmdb") when the name has one, else the
    first one of any kind; None when there is none.
    """
    found = [("imdb-" + imdb if imdb else "tmdb-" + tmdb).lower()
             for imdb, tmdb in _OWN_ID_RE.findall(name or "")]
    for tag in found:
        if prefer and tag.startswith(prefer + "-"):
            return tag
    return found[0] if found else None


def _id_tag_syntax(name: str, tag: str) -> str:
    """How a name writes the id tag `tag`: "braces" ("{imdb-tt...}") or "brackets"."""
    kind, _dash, value = tag.partition("-")
    for match in _OWN_ID_RE.finditer(name or ""):
        found = ("imdb-" + match.group(1) if match.group(1) else "tmdb-" + match.group(2)).lower()
        if found == tag:
            return "braces" if match.group(0).startswith("{") else "brackets"
    return "braces"


def _clean_edition(title: str, edition: Optional[str], edition_text: Optional[str]) -> str:
    """The edition as it is written in a name ("" = none), at most EDITION_MAX_CHARS long."""
    clean = names.edition_label(edition, title)
    if clean and edition_text and edition_text.strip():
        clean = edition_text
    if clean:
        clean = _cap_words(names.sanitize_component(clean), EDITION_MAX_CHARS,
                           EDITION_MAX_CHARS * 4)
    return clean or ""


def edition_file_suffix(title: str, edition: Optional[str], edition_text: Optional[str] = None,
                        target: str = "plex") -> str:
    """" - Extended" for the end of a file name when the target keeps the edition out of the
    folder name (Jellyfin, Emby, Kodi, generic); "" for Plex and Infuse or no edition."""
    if normalize_target(target) in _EDITION_IN_FOLDER:
        return ""
    clean = _clean_edition(title, edition, edition_text)
    return " - " + clean if clean else ""


def id_tag_text(tag: Optional[str], target: str = "plex", style: Optional[str] = None) -> str:
    """An id tag ("imdb-tt0172495") as the target writes it, with a leading space ("" = none).

    style ("braces" / "brackets") overrides the target's own: Kodi and generic names write
    no id of their own, but keep one the user already had, in the syntax it was written in.
    """
    clean = re.sub(r"[^A-Za-z0-9-]", "", tag or "")
    style = style or _ID_STYLE.get(normalize_target(target))
    if not clean or style is None:
        return ""
    if style == "braces":
        return " {" + clean + "}"
    kind, _dash, value = clean.partition("-")
    return " [{}id-{}]".format(kind, value)


def movie_folder_name(title: str, year: Optional[int], edition: Optional[str],
                      copy_number: Optional[int] = None, quality: Optional[str] = None,
                      id_tag: Optional[str] = None, edition_text: Optional[str] = None,
                      target: str = "plex", id_style: Optional[str] = None) -> str:
    """Tidy movie folder name: "Title (Year)[ (N)][ {edition-X}][ {id}][ [quality]]".

    target says which media server reads the names (models.TARGETS). Plex and Infuse
    get the form above. Jellyfin and Emby write the id as "[imdbid-tt0172495]" /
    "[tmdbid-98]" and keep the edition out of the folder name (it goes at the end of
    the file name, see edition_file_suffix). Kodi and generic write no id either,
    unless id_style ("braces" / "brackets") asks for one (see id_tag_text).

    The title is made safe for Mac/Windows/SMB with names.sanitize_component
    ("Top Gun: Maverick" -> "Top Gun - Maverick"). The edition is the short
    word (names.edition_label: "Extended", not "Extended Edition"), and none
    when the title already says it. edition_text is the user's own spelling of
    that edition from an "{edition-...}" tag already in the name; it is used
    instead of the short word, but only when there is a tag at all. The text in
    the braces is at most EDITION_MAX_CHARS (Plex's limit), cut at a word
    boundary. id_tag is Plex's match id without the braces ("imdb-tt0172495",
    "tmdb-98"). The quality tag ("4K HDR", "1080p") is the one quality_tag()
    gives. A long title is shortened so the year, the copy number, the edition,
    the id and the quality always survive.
    """
    tail = ""
    if copy_number and copy_number > 1:
        tail += " ({})".format(copy_number)
    clean_edition = (_clean_edition(title, edition, edition_text)
                     if normalize_target(target) in _EDITION_IN_FOLDER else "")
    if clean_edition:
        tail += " {edition-" + clean_edition + "}"
    tail += id_tag_text(id_tag, target, id_style)
    clean_quality = re.sub(r"[\[\]{}]", "", quality or "").strip()
    if clean_quality:
        tail += " [" + names.sanitize_component(clean_quality) + "]"
    head = (title or "").strip() or "Untitled"
    if year:
        head = "{} ({})".format(head, year)
    head = names.sanitize_component(head)
    room_chars = FOLDER_NAME_MAX_CHARS - len(tail)
    room_bytes = FOLDER_NAME_MAX_BYTES - len(tail.encode("utf-8"))
    if year and (len(head) > room_chars or len(head.encode("utf-8")) > room_bytes):
        year_part = " ({})".format(year)
        short = _cap_text(head[: -len(year_part)], room_chars - len(year_part),
                          room_bytes - len(year_part))
        head = (short or "Untitled") + year_part
    else:
        head = _cap_text(head, room_chars, room_bytes) or "Untitled"
    return names.sanitize_component(head + tail)


def _order_flags(flags: Iterable[str]) -> List[str]:
    found = set(flags)
    return [f for f in _FLAG_ORDER if f in found]


def _word_language(word: str) -> Optional[str]:
    """ISO code when one word is a language name or code ("French" -> "fr")."""
    if not word or "." in word:
        return None
    return names.subtitle_info("x.{}.srt".format(word))[0]


def guess_subtitle_language(name: str) -> Tuple[Optional[str], List[str]]:
    """Language and flags of a subtitle file name.

    names.subtitle_info() first. When it finds no language, two more tries
    for names seen in the real library:
      "2_English.srt"                         -> ("en", [])   (leading number)
      "Movie ID10 - fr-French_Forced.idx"     -> ("fr", ["forced"])
    The last try only accepts a full language word of four letters or more
    as the last word of the name, so ordinary titles are not mistaken for one.
    """
    lang, flags = names.subtitle_info(name)
    if lang:
        return lang, flags
    stripped = _LEADING_NUMBER_RE.sub("", name or "")
    if stripped and stripped != name:
        lang2, flags2 = names.subtitle_info(stripped)
        if lang2:
            return lang2, _order_flags(list(flags) + list(flags2))
    stem = _split_ext(_base(name or ""))[0]
    found = list(flags)
    for word in reversed(re.findall(r"[^\W\d_]+", stem)):
        low = word.lower()
        if low in _FLAG_WORDS:
            found.append(_FLAG_WORDS[low])
            continue
        if len(word) > 3:
            code = _word_language(word)
            if code:
                return code, _order_flags(found)
        break
    return None, list(flags)


def _strip_old_stem(stem: str, old_stems: List[str]) -> Tuple[Optional[str], str]:
    """(matched old video stem or None, rest of the subtitle stem after it)."""
    for old in sorted(old_stems, key=len, reverse=True):
        if old and _cf(stem).startswith(_cf(old)):
            return old, stem[len(old):]
    return None, stem


def _sub_descriptor(stem: str, old_stems: List[str]) -> str:
    """The words of an old subtitle name that are not the movie, a language or a flag.

    "Traditional.chi" -> "Traditional"; "Mexico (SDH).spa.HI" -> "Mexico";
    "2_English" -> "2"; "SDH.eng.HI" -> "".
    """
    rest = _strip_old_stem(stem, old_stems)[1]
    rest = _BRACKET_FLAG_RE.sub(" ", rest)
    words = [w for w in re.split(r"[\s._\-]+", rest) if w]
    keep = [w for w in words if w.lower() not in _FLAG_WORDS and not _word_language(w)]
    return re.sub(r"[^\w ]+", "", " ".join(keep)).strip()


def _version_label(unit: MovieUnit) -> Optional[str]:
    """Resolution label for a Plex version suffix: "2160p", "1080p" ... (None if unknown)."""
    probe = unit.probe
    if probe is not None and probe.ok and probe.tier:
        return "{}p".format(probe.tier)
    for parsed in (unit.parsed_file, unit.parsed_folder):
        if parsed is not None and parsed.quality:
            return parsed.quality
    return None


_OWN_TAGS = {t.casefold(): t for t in ("4K HDR", "4K", "1080p HDR", "1080p", "720p", "SD")}
_OWN_TAG_RE = re.compile(r"\[(" + "|".join(re.escape(t) for t in _OWN_TAGS.values()) +
                         r")\]\s*$", re.IGNORECASE)
_NAME_QUALITY_TIERS = {"2160p": 2160, "4k": 2160, "uhd": 2160, "1080p": 1080, "1080i": 1080,
                       "720p": 720, "576p": 576, "480p": 480, "360p": 360}


def quality_tag(unit: MovieUnit) -> Optional[str]:
    """Quality shown in the names: "4K HDR", "4K", "1080p", "720p" or "SD" (None if unknown).

    From the real video check (ffprobe) when there is one, else from the old
    name. HDR10, HDR10+, HLG and Dolby Vision all show as "HDR".
    """
    probe = unit.probe
    tier, hdr = 0, False
    if probe is not None and probe.ok and probe.tier:
        tier, hdr = int(probe.tier), bool(probe.hdr)
    else:
        # No video check this time: a tag Plex Fixer wrote before stays as it is, so a
        # failed check never renames a movie back and forth.
        names_now = [_split_ext(v.name)[0] for v in unit.videos[:1]]
        names_now.append(_base(unit.folder_relpath or ""))
        for name in names_now:
            m = _OWN_TAG_RE.search(name)
            if m:
                return _OWN_TAGS[m.group(1).casefold()]
        for parsed in (unit.parsed_file, unit.parsed_folder):
            label = ((parsed.quality if parsed is not None else None) or "").casefold()
            if label in _NAME_QUALITY_TIERS:
                tier = _NAME_QUALITY_TIERS[label]
                break
    if not tier:
        return None
    if tier >= 2160:
        label = "4K"
    elif tier >= 1080:
        label = "1080p"
    elif tier >= 720:
        label = "720p"
    else:
        label = "SD"
    if hdr and tier >= 1080:
        label += " HDR"
    return label


_QUALITY_RANK = {"4K HDR": 6, "4K": 5, "1080p HDR": 4, "1080p": 3, "720p": 2, "SD": 1}


def _best_quality(units: Iterable[MovieUnit]) -> Optional[str]:
    """The best quality tag among the copies kept in one folder (None if none is known)."""
    tags = [t for t in (quality_tag(u) for u in units) if t]
    return max(tags, key=lambda t: _QUALITY_RANK.get(t, 0)) if tags else None


def _tier_number(unit: MovieUnit) -> int:
    """Resolution as a number for ordering versions (probe first, then the name)."""
    label = _version_label(unit) or ""
    m = re.match(r"(\d+)", label)
    return int(m.group(1)) if m else 0


def _part_numbers(videos: List[FileEntry]) -> List[int]:
    """Part number per video: from the file names when they are all present and
    different, otherwise 1, 2, 3 in scan order."""
    found = []
    for video in videos:
        part = names.strip_part_marker(_split_ext(video.name)[0])[1]
        if part is None:
            part = names.parse_name(video.name, is_file=True).part
        found.append(part)
    if all(p is not None for p in found) and len(set(found)) == len(found):
        return [int(p) for p in found]
    return list(range(1, len(videos) + 1))


def _clean_collection(name: Optional[str]) -> Optional[str]:
    """"Kung Fu Panda Collection" / "Harry Potter " -> "Kung Fu Panda" / "Harry Potter"."""
    if not name:
        return None
    text = _COLLECTION_SUFFIX_RE.sub("", name.strip()).strip()
    return text or name.strip() or None


def _art_kind(entry: FileEntry) -> Optional[str]:
    return entry.art_type or names.art_type(entry.name)


def _plex_shows(entry: FileEntry) -> bool:
    """True for a picture format Plex can show as local artwork (jpg, jpeg, png, tbn)."""
    return _split_ext(entry.name)[1].lower() in _PLEX_ART_EXTS


# ---------------------------------------------------------------------------
# Working records
# ---------------------------------------------------------------------------

@dataclass
class _Known:
    """One file the scan saw, and who it belongs to."""

    entry: FileEntry
    owner: Optional[str]          # unit id, or None (partial download / loose file)
    role: str                     # list name in MovieUnit, or "partial" / "loose"


@dataclass
class _Movie:
    """Everything decided about one kept unit."""

    unit: MovieUnit
    title: str
    year: Optional[int]
    edition: Optional[str]
    identity_key: str
    confidence: str
    identity_notes: List[str]
    collection_name: Optional[str]          # identity collection (cleaned), any size
    left_alone: Optional[str] = None        # note text when the unit is not touched
    notes: List[str] = field(default_factory=list)
    target: Optional["_Target"] = None
    base: str = ""                           # file stem for this copy's video/nfo/subs
    video_names: List[str] = field(default_factory=list)
    id_conflict: bool = False                # the kept id tag disagrees with the movie info


@dataclass
class _Target:
    """One target movie folder (one movie + edition; several copies = Plex versions)."""

    key: Tuple[str, str]
    movies: List[_Movie]
    title: str
    year: Optional[int]
    edition: Optional[str]
    collection: Optional[str] = None        # display name when inside a collection folder
    collection_dir: str = ""
    folder: str = ""
    art_types: Set[str] = field(default_factory=set)
    quality: Optional[str] = None           # best copy's quality tag ("4K HDR", "1080p" ...)
    copy_number: int = 1                    # " (2)" when the plain name was taken
    id_tag: Optional[str] = None            # "imdb-tt0123456" / "tmdb-123" for the folder name
    id_style: Optional[str] = None          # how it is written ("braces" / "brackets")
    edition_text: Optional[str] = None      # the user's own spelling of the edition (from a name)
    shared: bool = False                    # one folder for several editions/versions (Jellyfin)


# ---------------------------------------------------------------------------
# The planner
# ---------------------------------------------------------------------------

class _Planner:
    """Builds the layout and operations. One instance per plan_layout() call."""

    def __init__(self, scan: ScanResult, identities: Dict[str, Identity],
                 groups: List[DuplicateGroup], flags: List[QualityFlag],
                 settings: Settings, extra_holds: Optional[List[Tuple[str, str]]] = None):
        self.scan = scan
        self.extra_holds = list(extra_holds or [])
        self.skipped_sizes = {d.relpath.strip("/"): max(int(d.size_bytes or 0), 0)
                              for d in scan.skipped_dirs if d.relpath}
        self.skipped_reasons = {d.relpath.strip("/"): d.reason or ""
                                for d in scan.skipped_dirs if d.relpath}
        self.extra_misses: List[str] = []           # extra_holds that were not planned
        self.identities = align_identities(scan.units, identities or {})
        self.groups = sorted(groups or [], key=lambda g: g.group_id)
        self.flags = sorted(flags or [], key=lambda f: (f.unit_id, f.problem, f.detail))
        self.settings = settings or Settings()
        self.units = sorted(scan.units, key=lambda u: u.id)
        self.unit_by_id = {u.id: u for u in self.units}
        self.skipped = sorted({d.relpath.strip("/") for d in scan.skipped_dirs if d.relpath})
        self.known: Dict[str, _Known] = {}
        self.known_dirs: Set[str] = set()
        self.existing_dirs_cf: Set[str] = set()
        self.empty_dirs = {d.strip("/") for d in scan.empty_dirs if d.strip("/")}
        self.removed: Dict[str, Tuple[str, str, str]] = {}   # unit id -> (category, status, reason)
        self.held: Dict[str, Operation] = {}                  # src -> to_holding op
        self.held_whole: List[str] = []                       # folders held as one op
        self.held_files: Set[str] = set()
        self.system_files: List[Tuple[str, Optional[str], int]] = []   # (src, unit, size)
        self.occupied: Dict[str, str] = {}                    # cf path -> src of a file still there
        self.claimed_files: Set[str] = set()
        self.claimed_dirs: Set[str] = set()
        self._edition_dirs: Dict[str, str] = {}   # folder -> movie key (editions sharing a folder)
        self.moves: List[Operation] = []
        self.movies: Dict[str, _Movie] = {}
        self.targets: List[_Target] = []
        self.collection_dirs: Dict[str, str] = {}             # display name -> folder
        self.collection_members: Dict[str, List[str]] = {}
        self.dir_blockers: Dict[str, Set[Optional[str]]] = {}
        self.files_under: Dict[str, List[str]] = {}          # cf folder -> known files below it
        self.unit_at_dir: Dict[str, str] = {}                 # cf movie folder -> first unit id
        self.held_whole_cf: Set[str] = set()
        self._alone_cf: Optional[Set[str]] = None
        self._kept_dirs_cf: Optional[Tuple[Set[str], Set[str]]] = None
        self._series_cf: Optional[Set[str]] = None
        self.skip_res = [re.compile(p) for p in self.settings.skip_dir_patterns]
        self._tv_ids: Set[str] = set()
        if tv_guard_on(self.settings):
            self._tv_ids = {u.id for u in self.units if looks_like_tv(u)}

    # -- entry point -------------------------------------------------------

    def run(self) -> Tuple[List[LayoutItem], List[Operation], Dict[str, List[str]]]:
        self._index_files()
        self._find_removals()
        self._hold_removed_units()
        self._hold_extra_paths()
        self._hold_leftover_folders()
        self._prepare_movies()
        self._hold_unit_junk()
        self._hold_loose_junk()
        self._fill_occupied()
        self._build_targets()
        self._claim_collection_dirs()
        self._claim_movie_dirs()
        for target in self.targets:
            self._plan_target(target)
        self._plan_collection_art()
        self._note_case_changes()
        mkdirs = self._mkdir_ops()
        rmdirs = self._rmdir_ops(mkdirs)
        self._hold_system_files(rmdirs)
        layout = self._layout_items()
        ops = self._sorted_ops(mkdirs, rmdirs)
        collections = {name: sorted(ids) for name, ids in sorted(self.collection_members.items())}
        return layout, ops, collections

    # -- indexing ----------------------------------------------------------

    def _index_files(self) -> None:
        """Record every file the scan saw and every folder that exists now."""
        for unit in self.units:
            for role, entries in _unit_lists(unit):
                for entry in entries:
                    self.known.setdefault(entry.relpath, _Known(entry, unit.id, role))
        for entry in self.scan.partial_downloads:
            self.known.setdefault(entry.relpath, _Known(entry, None, "partial"))
        for entry in self.scan.loose_files:
            self.known.setdefault(entry.relpath, _Known(entry, None, "loose"))
        dirs: Set[str] = set(self.empty_dirs)
        for relpath in self.known:
            dirs.update(_ancestors(relpath))
        for unit in self.units:
            if unit.folder_relpath:
                dirs.add(unit.folder_relpath)
                dirs.update(_ancestors(unit.folder_relpath))
            if unit.container_relpath:
                dirs.add(unit.container_relpath)
        for skipped in self.skipped:
            dirs.update(_ancestors(skipped))
        for empty in list(self.empty_dirs):
            dirs.update(_ancestors(empty))
        self.known_dirs = {d for d in dirs if d and not self._in_skipped(d)}
        self.existing_dirs_cf = {_cf(d) for d in self.known_dirs} | {_cf(s) for s in self.skipped}
        for relpath in self.known:
            for folder in _ancestors(relpath):
                self.files_under.setdefault(_cf(folder), []).append(relpath)
        for unit in self.units:
            if unit.folder_relpath:
                self.unit_at_dir.setdefault(_cf(unit.folder_relpath), unit.id)

    def _skipped_name(self, name: str) -> bool:
        """True for a folder name the scanner would skip ("Incomplete", "_Plex Fixer Holding")."""
        return any(p.search(name) for p in self.skip_res)

    def _in_skipped(self, path: Optional[str]) -> bool:
        """True when a path is a skipped folder or inside one."""
        return bool(path) and any(_is_under(path, s) for s in self.skipped)

    def _gone(self, path: str) -> bool:
        """True when a path disappears because its folder goes to holding as a whole."""
        if not self.held_whole_cf:
            return False
        return any(_cf(p) in self.held_whole_cf for p in [path] + _ancestors(path))

    def _dir_exists_after_holding(self, path: str) -> bool:
        return _cf(path) in self.existing_dirs_cf and not self._gone(path)

    # -- removals ----------------------------------------------------------

    def _find_removals(self) -> None:
        """Units that leave the layout: group removals first, then quality removals."""
        keepers: Dict[str, Optional[str]] = {}
        for group in self.groups:
            for member in sorted(group.members, key=lambda m: m.unit_id):
                if member.action != "remove" or member.unit_id in self.removed:
                    continue
                unit = self.unit_by_id.get(member.unit_id)
                if unit is None or self._unit_in_skipped(unit) or unit.id in self._tv_ids:
                    continue
                status = "review" if (group.status != "auto" or unit.disc_structure) else "auto"
                reason = "Duplicate copy: {}.".format(_trim(member.reason) or "another copy is kept")
                self.removed[unit.id] = ("duplicate", status, reason)
                keepers[unit.id] = group.keeper_id
        self._keep_last_copies(keepers)
        flagged = {}
        for flag in self.flags:
            if flag.suggested_action == "remove" and flag.problem in _QUALITY_PROBLEMS:
                flagged.setdefault(flag.unit_id, flag)
        for unit_id, flag in sorted(flagged.items()):
            unit = self.unit_by_id.get(unit_id)
            if unit is None or unit_id in self.removed or self._unit_in_skipped(unit):
                continue
            if unit_id in self._tv_ids:
                continue
            if self._better_copy_stays(unit_id, set(flagged)):
                reason = "Very low quality ({}); a better copy of this movie is kept.".format(
                    _trim(flag.detail) or flag.problem.replace("_", " "))
                self.removed[unit_id] = ("quality", "review", reason)

    def _keep_last_copies(self, keepers: Dict[str, Optional[str]]) -> None:
        """Safety net: a removal stands only while its group's keeper stays.

        If the keeper is missing, inside a skipped folder or removed by another
        group, the copy is kept instead (so the last copy is never removed).
        """
        changed = True
        while changed:
            changed = False
            for unit_id in sorted(self.removed):
                keeper = keepers.get(unit_id)
                unit = self.unit_by_id.get(keeper) if keeper else None
                if unit is None or keeper in self.removed or self._unit_in_skipped(unit):
                    del self.removed[unit_id]
                    changed = True

    def _identity_key(self, unit: MovieUnit) -> str:
        ident = self.identities.get(unit.id)
        return ident.key if ident and ident.key else "unit:" + unit.id

    def _better_copy_stays(self, unit_id: str, flagged: Set[str]) -> bool:
        """True when another copy of the same movie stays and is not itself flagged."""
        key = self._identity_key(self.unit_by_id[unit_id])
        for other in self.units:
            if other.id == unit_id or other.id in self.removed or other.id in flagged:
                continue
            if self._identity_key(other) == key and not self._unit_in_skipped(other):
                return True
        return False

    def _unit_in_skipped(self, unit: MovieUnit) -> bool:
        return self._in_skipped(unit.folder_relpath) or any(
            self._in_skipped(v.relpath) for v in unit.videos)

    def _can_hold_whole(self, unit: MovieUnit) -> bool:
        """True when the unit's folder holds only this unit (safe to move as one)."""
        folder = unit.folder_relpath
        if not folder or unit.shared_folder:
            return False
        if any(_is_under(s, folder) for s in self.skipped):
            return False
        return all(self.known[p].owner == unit.id for p in self.files_under.get(_cf(folder), []))

    def _hold(self, src: str, reason: str, unit_id: Optional[str], size: int,
              status: str, category: str) -> None:
        """Add one to_holding operation (dst = the same path inside the holding folder)."""
        if src in self.held or self._in_skipped(src):
            return
        self.held[src] = Operation("to_holding", src, src, reason, unit_id, max(size, 0),
                                   status, category)
        self.held_files.add(src)
        self.occupied.pop(_cf(src), None)

    def _drop_system(self, src: str, unit_id: Optional[str], size: int) -> None:
        """A hidden system file (.DS_Store, Thumbs.db) never keeps a folder from counting as
        empty. It gets an operation only when something else changes in its folder (see
        _hold_system_files): in a tidy folder it stays, so a tidy library plans nothing."""
        if src in self.held or self._in_skipped(src):
            return
        self.held_files.add(src)
        self.occupied.pop(_cf(src), None)
        self.system_files.append((src, unit_id, size))

    def _hold_system_files(self, rmdirs: List[Operation]) -> None:
        """to_holding for the system files in folders where something else changes without
        asking (a move or clean-up marked "auto"), or that are to be removed once empty.
        Changes of a movie that waits for a person (a move to check, a repeat copy to decide
        on) do not count: they may never happen, and the tidy-up leaves that movie alone."""
        changes = list(self.held.values()) + self.moves
        waiting = {m.unit_id for g in self.groups if g.status != "auto" for m in g.members}
        waiting |= {op.unit_id for op in changes if op.status != "auto" and op.unit_id}
        touched: Set[str] = set()
        for op in changes:
            if op.status != "auto" or op.unit_id in waiting:
                continue
            touched.add(_cf(_parent(op.src or "")))
            if op.op == "move":
                touched.add(_cf(_parent(op.dst or "")))
        for op in rmdirs:
            if op.unit_id is None or op.unit_id not in waiting:
                touched.update((_cf(op.src or ""), _cf(_parent(op.src or ""))))
        for src, unit_id, size in self.system_files:
            if src in self.held or self._gone(src) or _cf(_parent(src)) not in touched:
                continue
            self.held[src] = Operation("to_holding", src, src, R_SYSTEM, unit_id, max(size, 0),
                                       "auto", "junk")

    def _hold_removed_units(self) -> None:
        for unit_id in sorted(self.removed):
            unit = self.unit_by_id[unit_id]
            category, status, reason = self.removed[unit_id]
            if self._can_hold_whole(unit):
                folder = unit.folder_relpath
                inside = self.files_under.get(_cf(folder), [])
                size = sum(max(self.known[p].entry.size, 0) for p in inside)
                self._hold(folder, reason, unit.id, size, status, category)
                self.held_whole.append(folder)
                self.held_whole_cf.add(_cf(folder))
                self.held_files.update(inside)
                continue
            for _role, entries in _unit_lists(unit):
                for entry in entries:
                    self._hold(entry.relpath, reason, unit.id, entry.size, status, category)

    # -- folders with no movie in them ------------------------------------

    def _kept_unit_inside(self, folder: str) -> bool:
        """True when a movie that stays is in this folder, or the folder is inside a movie."""
        if self._kept_dirs_cf is None:
            # (cf folders that hold a kept movie somewhere below, cf folders of kept movies)
            holding: Set[str] = set()
            own: Set[str] = set()
            for unit in self.units:
                if unit.id in self.removed:
                    continue
                if unit.folder_relpath:
                    own.add(_cf(unit.folder_relpath))
                    holding.add(_cf(unit.folder_relpath))
                for path in [unit.folder_relpath or ""] + [v.relpath for v in unit.videos]:
                    holding.update(_cf(a) for a in _ancestors(path))
            self._kept_dirs_cf = (holding, own)
        holding, own = self._kept_dirs_cf
        if _cf(folder) in holding:
            return True
        return any(_cf(a) in own for a in [folder] + _ancestors(folder))

    def _series_folders(self) -> Set[str]:
        """cf names of collection folders that kept movies may use ("The Lion King")."""
        if self._series_cf is None:
            found: Set[str] = set()
            for unit in self.units:
                if unit.id in self.removed:
                    continue
                ident = self.identities.get(unit.id)
                name = _clean_collection(ident.collection) if ident else None
                if name:
                    found.add(_cf(names.sanitize_component(name)))
                if unit.container_relpath:
                    found.update(_cf(p) for p in [unit.container_relpath] +
                                 _ancestors(unit.container_relpath))
            self._series_cf = found
        return self._series_cf

    def _download_above(self, folder: str) -> bool:
        """True when a folder above this one (not the library root) holds an unfinished movie."""
        parents = {_cf(a) for a in _ancestors(folder)}
        for entry in self.scan.partial_downloads:
            parent = _parent(entry.relpath)
            if parent and _cf(parent) in parents and _partial_movie(entry):
                return True
        return False

    def _holds_something(self, folder: str) -> bool:
        """True when a file or folder in (or above) this folder already goes to holding."""
        for src in self.held:
            if _is_under(src, folder) or _is_under(folder, src):
                return True
        return False

    def _hold_folder(self, folder: str, reason: str, size: int, category: str) -> None:
        inside = [p for p in self.files_under.get(_cf(folder), []) if p not in self.held_files]
        self._hold(folder, reason, None, size, "auto", category)
        if folder in self.held:
            self.held_whole.append(folder)
            self.held_whole_cf.add(_cf(folder))
            self.held_files.update(inside)

    def _hold_extra_paths(self) -> None:
        """Folders or files fixes.json sends to holding (never one with a movie that stays)."""
        spelled = {_cf(p): p for p in list(self.known_dirs) + self.skipped + list(self.known)}
        for wanted, why in self.extra_holds:
            path = spelled.get(_cf(wanted.strip("/")))
            if path is None:
                self.extra_misses.append(wanted)
                continue
            if self._gone(path) or path in self.held:
                continue
            if path in self.known and self.known[path].owner is None:
                entry = self.known[path].entry
                self._hold(path, why, None, entry.size, "auto", "leftover")
                continue
            if path not in self.known_dirs and path not in self.skipped:
                continue                       # not there (any more)
            if self._kept_unit_inside(path) or self._holds_something(path):
                self.extra_misses.append(wanted)
                continue
            if any(_is_under(e.relpath, path) and _partial_movie(e)
                   for e in self.scan.partial_downloads):
                self.extra_misses.append(wanted)   # an unfinished movie download is inside
                continue
            if any(_is_under(s, path) and not _PLEX_OWN_RE.search(self.skipped_reasons.get(s, ""))
                   for s in self.skipped):
                self.extra_misses.append(wanted)   # a folder Plex Fixer cannot check is inside
                continue
            inside = self.files_under.get(_cf(path), [])
            if any(self.known[p].owner is not None and self.known[p].owner not in self.removed
                   for p in inside):
                continue
            size = sum(max(self.known[p].entry.size, 0) for p in inside)
            size += sum(v for s, v in self.skipped_sizes.items() if _is_under(s, path))
            if self._in_skipped(path):
                continue
            self._hold_folder(path, why, size, "leftover")

    def _leftover_kinds(self, folder: str) -> Optional[List[str]]:
        """What a folder with no movie holds (plain words), or None when it must stay."""
        if self._in_skipped(folder) or any(_is_under(s, folder) for s in self.skipped):
            return None
        if self._kept_unit_inside(folder):
            return None
        words: List[str] = []
        useful = False
        if self._holds_something(folder):
            return None                        # something in it already goes to holding
        if _cf(folder) in self._series_folders():
            return None                        # the folder of a series that still has movies
        if self._download_above(folder):
            return None                        # inside a folder a download is still filling
        for path in self.files_under.get(_cf(folder), []):
            known = self.known[path]
            if known.owner is not None:
                return None                    # a file of some movie (even a removed one)
            kind = known.entry.kind
            if kind == Kind.PARTIAL:
                if _partial_movie(known.entry):
                    return None                # an unfinished movie download stays
                word = "an unfinished picture download"
            elif kind == Kind.SAMPLE and known.entry.size > self.settings.sample_max_bytes:
                return None                    # too big for a sample: may be a real movie
            elif kind in _LEFTOVER_KINDS:
                word = _LEFTOVER_KINDS[kind]
            else:
                return None
            if word is None:
                continue
            useful = True
            if word not in words:
                words.append(word)
        return words if useful else None

    def _hold_leftover_folders(self) -> None:
        """Folders with no movie, only samples/subtitles/pictures left from a copy that is gone."""
        found: List[Tuple[str, List[str]]] = []
        for folder in sorted(self.known_dirs, key=lambda d: (d.count("/"),) + _sort_key(d)):
            if self._gone(folder) or any(_is_under(folder, f) for f, _ in found):
                continue
            words = self._leftover_kinds(folder)
            if words:
                found.append((folder, words))
        for folder, words in found:
            inside = self.files_under.get(_cf(folder), [])
            size = sum(max(self.known[p].entry.size, 0) for p in inside if p not in self.held_files)
            reason = ("Folder with no movie in it, only {} left over from a copy that is gone; "
                      "not needed.".format(_join_words(words)))
            self._hold_folder(folder, reason, size, "leftover")

    # -- kept units --------------------------------------------------------

    def _prepare_movies(self) -> None:
        """Title, year, edition and collection for every kept unit."""
        for unit in self.units:
            if unit.id in self.removed:
                continue
            movie = self._movie_for(unit)
            self.movies[unit.id] = movie
            if self._unit_in_skipped(unit):
                movie.left_alone = "inside a folder Plex Fixer skips, so it is left as it is"
            elif unit.disc_structure:
                movie.left_alone = "disc folder (DVD or Blu-ray structure), so it is left as it is"
            elif not unit.videos:
                movie.left_alone = "no movie file found, so it is left as it is"
            elif unit.id in self._tv_ids:
                movie.left_alone = NOTE_TV
        self._add_flag_notes()

    def _movie_for(self, unit: MovieUnit) -> _Movie:
        ident = self.identities.get(unit.id)
        if ident is not None and ident.title:
            return _Movie(unit, ident.title, ident.year, ident.edition, ident.key or "unit:" + unit.id,
                          ident.confidence, list(ident.notes), _clean_collection(ident.collection))
        candidates = [unit.parsed_file] if (unit.shared_folder or not unit.folder_relpath) else [
            unit.parsed_folder, unit.parsed_file]
        named = [c for c in candidates if c is not None and c.title]
        parsed = next((c for c in named if c.year), named[0] if named else None)
        if parsed is None and unit.videos:
            parsed = names.parse_name(unit.videos[0].name, is_file=True)
        title = parsed.title if parsed is not None and parsed.title else _base(unit.id)
        year = parsed.year if parsed is not None else None
        edition = parsed.edition if parsed is not None else None
        collection = _clean_collection(_base(unit.container_relpath)) if unit.container_relpath else None
        if ident is not None:
            year = ident.year if ident.year else year
            edition = ident.edition or edition
            collection = _clean_collection(ident.collection) or collection
        return _Movie(unit, title, year, edition, (ident.key if ident and ident.key else "unit:" + unit.id),
                      ident.confidence if ident else "low", list(ident.notes) if ident else [],
                      collection)

    def _add_flag_notes(self) -> None:
        """Plain-English notes for quality flags of kept units."""
        for flag in self.flags:
            movie = self.movies.get(flag.unit_id)
            if movie is None:
                continue
            detail = _trim(flag.detail)
            if flag.problem == "very_low_resolution":
                text = "very low quality{}; no better copy was found, so it stays (look for a better copy)".format(
                    " (" + detail + ")" if detail else "")
            elif flag.problem in ("unreadable", "no_video_stream"):
                text = "the movie file could not be read{}; please check it".format(
                    " (" + detail + ")" if detail else "")
            elif flag.problem == "suspected_sample":
                text = "the movie file is very small and short; it may be only a sample{}".format(
                    " (" + detail + ")" if detail else "")
            else:
                text = "{}{}".format(flag.problem.replace("_", " "), ": " + detail if detail else "")
            if text not in movie.notes:
                movie.notes.append(text)

    def _hold_unit_junk(self) -> None:
        """Junk, system files and samples of kept units go to holding."""
        for unit_id in sorted(self.movies):
            movie = self.movies[unit_id]
            if movie.left_alone:
                continue
            unit = movie.unit
            for entry in unit.junk:
                self._hold(entry.relpath, R_JUNK, unit.id, entry.size, "auto", "junk")
            for entry in unit.system:
                self._drop_system(entry.relpath, unit.id, entry.size)
            for entry in unit.samples:
                self._hold(entry.relpath, R_SAMPLE, unit.id, entry.size, "auto", "sample")

    def _hold_loose_junk(self) -> None:
        """Loose junk/system files (main folder, collection folders) go to holding."""
        for entry in sorted(self.scan.loose_files, key=lambda e: _sort_key(e.relpath)):
            if self._gone(entry.relpath) or self._in_skipped(entry.relpath):
                continue
            if entry.kind == Kind.JUNK:
                self._hold(entry.relpath, R_JUNK, None, entry.size, "auto", "junk")
            elif entry.kind == Kind.SYSTEM:
                self._drop_system(entry.relpath, None, entry.size)

    def _fill_occupied(self) -> None:
        """Paths of files that are still there after the holding step."""
        for relpath in self.known:
            if relpath not in self.held_files and not self._gone(relpath):
                self.occupied[_cf(relpath)] = relpath
        self._fill_dir_blockers()

    def _fill_dir_blockers(self) -> None:
        """Which units (or None = a file of no unit) keep each existing folder in use."""
        def add(path: str, owner: Optional[str]) -> None:
            for folder in [path] + _ancestors(path):
                if folder:
                    self.dir_blockers.setdefault(_cf(folder), set()).add(owner)
        for movie in self.movies.values():
            if movie.unit.folder_relpath:
                add(movie.unit.folder_relpath, movie.unit.id)
        for relpath, known in self.known.items():
            if known.owner is None and _cf(relpath) in self.occupied:
                add(_parent(relpath), None)
        for skipped in self.skipped:
            add(skipped, None)

    # -- targets and collections ------------------------------------------

    def _build_targets(self) -> None:
        """Group kept units into target folders (same identity + edition = one folder)."""
        by_key: Dict[Tuple[str, str], List[_Movie]] = {}
        for unit_id in sorted(self.movies):
            movie = self.movies[unit_id]
            if movie.left_alone:
                continue
            key = (movie.identity_key, _cf(movie.edition or "").strip())
            by_key.setdefault(key, []).append(movie)
        for key in sorted(by_key):
            movies = sorted(by_key[key], key=lambda m: (-_tier_number(m.unit), m.unit.id))
            first = movies[0]
            target = _Target(key, movies, first.title, first.year, first.edition)
            if getattr(self.settings, "quality_tags", True):
                target.quality = _best_quality(m.unit for m in movies)
            target.edition_text = self._edition_as_written(target)
            for movie in movies:
                movie.target = target
            self.targets.append(target)
        one_folder = self._target in _ONE_FOLDER_TARGETS
        if one_folder:
            per_movie: Dict[str, int] = {}
            for target in self.targets:
                per_movie[target.key[0]] = per_movie.get(target.key[0], 0) + 1
            for target in self.targets:
                target.shared = per_movie[target.key[0]] > 1 or len(target.movies) > 1
        # Jellyfin, Emby, Kodi: every edition of a movie shares one folder, so they get one
        # id tag together; otherwise two editions could ask for two folder names and never
        # settle in one.
        id_groups: Dict[Tuple[str, ...], List[_Target]] = {}
        for target in self.targets:
            id_groups.setdefault((target.key[0],) if one_folder else target.key, []).append(target)
        for group in id_groups.values():
            tag, style = self._id_tag_for([m for t in group for m in t.movies])
            for target in group:
                target.id_tag, target.id_style = tag, style
        self._assign_collections()

    def _edition_as_written(self, target: _Target) -> Optional[str]:
        """The user's own spelling of the target's edition, from an "{edition-...}" tag.

        Looked for in each copy's own folder name (not a shared folder), then in
        its video name. Used only when it is the same edition the identity gives
        ("{edition-Special Edition}" for "Special Edition"), so only the spelling
        inside the braces can change, never which edition it is.
        """
        wanted = _edition_key(target.edition)
        if not wanted:
            return None
        for movie in target.movies:
            for name in _own_names(movie.unit):
                text = _edition_in_name(name)
                if text and _edition_key(text) == wanted:
                    return text
        return None

    @property
    def _target(self) -> str:
        return normalize_target(getattr(self.settings, "target", "plex"))

    def _id_tag_for(self, movies: List[_Movie]) -> Tuple[Optional[str], Optional[str]]:
        """The id tag for the folder name ("imdb-tt0123456" / "tmdb-123") and how it is
        written ("braces" / "brackets"), or (None, None).

        movies are the copies that share the folder: one target, or for Jellyfin, Emby and
        Kodi every edition and version of the movie.

        1. A valid tag already in a copy's own folder name stays, whatever
           settings.id_tag says. A folder shared with other units counts as the copy's
           own when it is the target's own folder (every unit in it is one of `movies`)
           or, for Jellyfin, Emby and Kodi, when every unit in it is the same movie;
           otherwise the tag in its video name counts (a copy with no folder of its own,
           loose or in a shared folder, gets its new folder named from its video). An
           imdb tag is never swapped for a tmdb one.
        2. Otherwise, only when settings.id_tag asks for "imdb" / "tmdb": a tag of
           any kind already in a copy's video name, else the identity's id of
           that kind (an "imdb" choice with only a TMDB id adds nothing).
        Kodi and generic names carry no id of their own: only step 1 applies, and the
        tag keeps the syntax it was written in (so a rescan still finds the id).
        When the movie info has another id of the kind that is kept, the tag
        stays and the copy gets a note.
        """
        own_style = _ID_STYLE.get(self._target)
        wanted = str(getattr(self.settings, "id_tag", "none") or "none").strip().lower()
        if wanted not in ("imdb", "tmdb") or own_style is None:
            wanted = ""
        for movie in movies:
            for name in self._id_tag_names(movie.unit, movies):
                tag = _id_tag_in_name(name, wanted or None)
                if tag:
                    self._note_id_conflicts(movies, tag)
                    return tag, own_style or _id_tag_syntax(name, tag)
        if not wanted:
            return None, None
        for movie in movies:
            tag = _id_tag_in_name(_video_stem(movie.unit), wanted)
            if tag:
                self._note_id_conflicts(movies, tag)
                return tag, own_style
        return self._id_from_identities(movies, wanted), own_style

    def _id_tag_names(self, unit: MovieUnit, movies: List[_Movie]) -> List[str]:
        """Names whose id tag belongs to this copy (see _id_tag_for, step 1)."""
        if not unit.folder_relpath:
            return [_video_stem(unit)]
        if not unit.shared_folder:
            return [_base(unit.folder_relpath)]
        if self._folder_is_theirs(unit.folder_relpath, movies):
            return [_base(unit.folder_relpath), _video_stem(unit)]
        return [_video_stem(unit)]

    def _folder_is_theirs(self, folder: str, movies: List[_Movie]) -> bool:
        """True when a shared folder holds only these copies (the target's own folder) or,
        for Jellyfin, Emby and Kodi, only units of this one movie."""
        key = _cf(folder)
        inside = [u for u in self.units if u.folder_relpath and _cf(u.folder_relpath) == key]
        ids = {m.unit.id for m in movies}
        if all(u.id in ids for u in inside):
            return True
        if self._target not in _ONE_FOLDER_TARGETS:
            return False
        keys = {m.identity_key for m in movies}
        return len(keys) == 1 and all(self._identity_key(u) in keys for u in inside)

    def _note_id_conflicts(self, movies: List[_Movie], tag: str) -> None:
        """Note on copies whose movie info has a different id of the same kind as the kept tag."""
        kind, _dash, value = tag.partition("-")
        for movie in movies:
            ident = self.identities.get(movie.unit.id)
            if ident is None:
                continue
            if kind == "imdb":
                other = str(ident.imdb_id or "").strip().lower()
                if not _IMDB_ID_RE.match(other):
                    continue
            else:
                try:
                    other = str(int(ident.tmdb_id)) if ident.tmdb_id else ""
                except (TypeError, ValueError):
                    continue
            if other and other != value:
                # A disputed id decides which movie Plex shows, so its moves need an OK.
                movie.id_conflict = True
                note = ("the name has the Plex match id {{{}}}, but the movie info says {} {}; the "
                        "id in the name is kept, so please check which one is right".format(
                            tag, kind, other))
                if note not in movie.notes:
                    movie.notes.append(note)

    def _id_from_identities(self, movies: List[_Movie], wanted: str) -> Optional[str]:
        for movie in movies:
            ident = self.identities.get(movie.unit.id)
            if ident is None:
                continue
            if wanted == "imdb" and ident.imdb_id:
                imdb = str(ident.imdb_id).strip().lower()
                if _IMDB_ID_RE.match(imdb):
                    return "imdb-" + imdb
            if wanted == "tmdb" and ident.tmdb_id:
                try:
                    tmdb = int(ident.tmdb_id)
                except (TypeError, ValueError):
                    continue
                if tmdb > 0:
                    return "tmdb-{}".format(tmdb)
        return None

    def _target_name(self, target: _Target, copy_number: Optional[int] = None,
                     with_id: bool = True, file_id: Optional[str] = None) -> str:
        """The folder name of a target (without the collection folder).

        with_id=False gives the file name stem instead: no id tag, except file_id,
        a tag the movie file already has in its own name.
        """
        first = target.movies[0]
        return movie_folder_name(first.title, first.year, first.edition, copy_number,
                                 quality=None if target.shared else target.quality,
                                 id_tag=target.id_tag if with_id else file_id,
                                 edition_text=target.edition_text, target=self._target,
                                 id_style=target.id_style)

    def _assign_collections(self) -> None:
        """Collections with enough different movies get a folder."""
        if not getattr(self.settings, "use_collections", True):
            return            # the user chose no collection folders: every movie at the top
        by_coll: Dict[str, List[_Target]] = {}
        spellings: Dict[str, List[str]] = {}
        for target in self.targets:
            coll = next((m.collection_name for m in target.movies if m.collection_name), None)
            if not coll:
                continue
            ckey = _cf(coll).strip()
            by_coll.setdefault(ckey, []).append(target)
            spellings.setdefault(ckey, []).extend(
                m.collection_name for m in target.movies if m.collection_name)
        minimum = max(1, int(self.settings.collection_min_movies))
        for ckey in sorted(by_coll):
            targets = by_coll[ckey]
            if len({t.key[0] for t in targets}) < minimum:
                continue
            words = spellings[ckey]
            display = sorted(set(words), key=lambda s: (-words.count(s), s))[0]
            for target in targets:
                target.collection = display
            self.collection_members[display] = [m.unit.id for t in targets for m in t.movies]

    def _claim_collection_dirs(self) -> None:
        """Pick a free folder name for every collection ("X-Men", or "X-Men (2)")."""
        stay_folders = {_cf(m.unit.folder_relpath) for m in self.movies.values()
                        if m.left_alone and m.unit.folder_relpath}
        for display in sorted(self.collection_members):
            base = names.sanitize_component(display)
            number = 1
            name = base
            while (_cf(name) in self.claimed_dirs or _cf(name) in self.occupied
                   or _cf(name) in stay_folders or self._in_skipped(name)
                   or self._skipped_name(name)):
                number += 1
                name = names.sanitize_component("{} ({})".format(base, number))
            self.claimed_dirs.add(_cf(name))
            self.collection_dirs[display] = name
            for target in self.targets:
                if target.collection == display:
                    target.collection_dir = name

    def _claim_movie_dirs(self) -> None:
        """Pick a free folder for every target; a tidy folder keeps its own name first."""
        wanted = []
        for target in self.targets:
            desired = join_rel(target.collection_dir, self._target_name(target))
            in_place = any(_same_name(m.unit.folder_relpath, desired) for m in target.movies)
            wanted.append(((0 if in_place else 1,) + _sort_key(desired) + (target.key,), target))
        wanted.sort(key=lambda item: item[0])
        self.targets = [target for _key, target in wanted]
        for target in self.targets:
            self._claim_one_movie_dir(target)

    def _claim_one_movie_dir(self, target: _Target) -> None:
        own_ids = {m.unit.id for m in target.movies}
        own_chain = set()
        own_folders = []
        for movie in target.movies:
            folder = movie.unit.folder_relpath
            if folder:
                own_chain.update(_cf(f) for f in [folder] + _ancestors(folder))
                own_folders.append(folder)
        number = 1
        shares = self._target not in _EDITION_IN_FOLDER
        while True:
            name = self._target_name(target, number)
            path = join_rel(target.collection_dir, name)
            if shares and self._edition_dirs.get(_cf(path)) == target.key[0]:
                # Another edition of this movie already has the folder: both live in it.
                break
            if self._movie_dir_free(path, own_ids, own_chain, own_folders):
                break
            number += 1
        if shares:
            self._edition_dirs[_cf(path)] = target.key[0]
        self.claimed_dirs.add(_cf(path))
        target.folder = path
        target.copy_number = number
        if number > 1:
            plain = self._target_name(target)
            for movie in target.movies:
                movie.notes.append('the name "{}" is already used (or is a name Plex Fixer '
                                   'skips), so " ({})" was added'.format(plain, number))

    def _movie_dir_free(self, path: str, own_ids: Set[str], own_chain: Set[str],
                        own_folders: Iterable[str] = ()) -> bool:
        key = _cf(path)
        if key in self.claimed_dirs or key in self.claimed_files or key in self.occupied:
            return False
        if self._in_skipped(path) or self._skipped_name(_base(path)):
            return False
        blockers = self.dir_blockers.get(key, set())
        # Other units block a folder only when the movie would move INTO it. A movie
        # that keeps its own folder name exactly is not blocked by units inside that
        # folder or sharing it ("Memento (2000)/Bonus/Interview.mkv", a badly named
        # trailer): they move out to their own folders, or are left alone where they are.
        in_place = any(_same_name(folder, path) for folder in own_folders)
        if not in_place and (blockers - own_ids) - {None}:
            return False
        if None in blockers and key not in own_chain:
            return False
        return True

    # -- files of one target folder ---------------------------------------

    def _plan_target(self, target: _Target) -> None:
        """Names for every file of the copies that go into one target folder."""
        folder_name = _base(target.folder)
        versions = len(target.movies) > 1
        # A shared folder (Jellyfin, Emby, Kodi editions) keeps the id in its own name only:
        # an id in one edition's file name would make it a different movie on the next scan.
        file_id = None if versions or target.shared else self._file_id_tag(
            target, target.movies[0])
        if target.id_tag != file_id:
            # The id goes in the folder name; a file keeps only an id its own name already has.
            folder_name = self._target_name(target, target.copy_number, with_id=False,
                                            file_id=file_id)
        labels = self._version_labels(target) if versions else {}
        # Several copies in one folder: each file says its own quality
        # ("Movie (2009) - 4K HDR.mkv", "Movie (2009) - 1080p.mkv"), the folder the best one.
        plain = movie_folder_name(target.title, target.year, target.edition, target.copy_number,
                                  edition_text=target.edition_text,
                                  target=self._target) if versions else folder_name
        # Jellyfin, Emby, Kodi, generic: the edition ends the file name, not the folder name.
        edition_end = edition_file_suffix(target.title, target.edition, target.edition_text,
                                          self._target)
        if target.shared and not versions and target.quality:
            # The folder is shared with other editions and has no quality tag: the file has it.
            edition_end += " [" + names.sanitize_component(
                re.sub(r"[\[\]{}]", "", target.quality).strip()) + "]"
        for movie in target.movies:
            movie.base = names.sanitize_component(
                ("{} - {}".format(plain, labels[movie.unit.id]) if versions else folder_name)
                + edition_end)
            if movie.confidence == "low" or any("different movie" in n for n in movie.identity_notes):
                movie.notes.append("not sure which movie this is, so its changes need your OK")
        if versions:
            for movie in target.movies:
                movie.notes.append("{} copies are kept in one folder as Plex versions ({})".format(
                    len(target.movies), ", ".join(labels[m.unit.id] for m in target.movies)))
        self._plan_videos(target)
        self._plan_artwork(target)
        self._plan_nfos(target)
        self._plan_subtitles(target)
        self._plan_others(target)

    def _file_id_tag(self, target: _Target, movie: _Movie) -> Optional[str]:
        """A Plex id tag the movie file already has in its name, kept in its new name.

        Only for a one-file movie alone in its target folder (several versions or
        parts get no id in their file names), and only when the folder gets the
        same tag or none, so the folder and the file never name different ids.
        """
        if len(movie.unit.videos) != 1:
            return None
        prefer = target.id_tag.split("-", 1)[0] if target.id_tag else None
        tag = _id_tag_in_name(_video_stem(movie.unit), prefer)
        if tag is None or (target.id_tag and tag != target.id_tag):
            return None
        return tag

    def _version_labels(self, target: _Target) -> Dict[str, str]:
        """" - 2160p" / " - 1080p" labels; unknown -> "version N"; repeats get " (2)"."""
        out: Dict[str, str] = {}
        used: Dict[str, int] = {}
        for index, movie in enumerate(target.movies, start=1):
            label = quality_tag(movie.unit) or "version {}".format(index)
            used[label] = used.get(label, 0) + 1
            out[movie.unit.id] = label if used[label] == 1 else "{} ({})".format(label, used[label])
        return out

    def _status_for(self, movie: _Movie) -> str:
        if movie.id_conflict:
            return "review"
        if movie.confidence == "low" or any("different movie" in n for n in movie.identity_notes):
            return "review"
        return "auto"

    def _claim_file(self, dst: str, src: str) -> bool:
        """Reserve a destination path; False when it is taken (case-insensitively)."""
        key = _cf(dst)
        if key in self.claimed_files or key in self.claimed_dirs or self._in_skipped(dst):
            return False
        holder = self.occupied.get(key)
        if holder is not None and _cf(holder) != _cf(src):
            return False
        if self._dir_exists_after_holding(dst):
            return False
        for folder in _ancestors(dst):
            if _cf(folder) in self.claimed_files or _cf(folder) in self.occupied:
                return False
        self.claimed_files.add(key)
        for folder in _ancestors(dst):
            self.claimed_dirs.add(_cf(folder))
        return True

    def _add_move(self, entry: FileEntry, dst: str, reason: str, movie: _Movie,
                  category: str = "organize") -> None:
        """Record a move (nothing is recorded when the path does not change)."""
        if _same_name(dst, entry.relpath):
            return          # only the accent spelling differs: the disk sees the same name
        self.moves.append(Operation("move", entry.relpath, dst, reason, movie.unit.id,
                                    max(entry.size, 0), self._status_for(movie), category))

    def _place(self, entry: FileEntry, wanted: List[str], movie: _Movie, reason: str,
               category: str = "organize") -> str:
        """Move a file to the first free wanted path, else to a numbered copy of the last one.

        Returns the file's final path. If even the numbered names are taken (a
        file sits where a folder is needed), the file stays where it is.
        """
        last = wanted[-1]
        stem, ext = _split_ext(_base(last))
        numbered = (join_rel(_parent(last), names.sanitize_component(
            "{} ({}){}".format(stem, n, ext))) for n in range(2, MAX_NUMBERED + 2))
        for dst in itertools.chain(wanted, numbered):
            if self._claim_file(dst, entry.relpath):
                self._add_move(entry, dst, reason, movie, category)
                return dst
        movie.notes.append("some files could not be moved and stay in the old folder")
        return entry.relpath

    def _keep_relative(self, entry: FileEntry, target: _Target, movie: _Movie,
                       reason: str = R_ALONG) -> None:
        """Move a file into the new folder keeping its sub-folder and name."""
        rel = _rel_to(entry.relpath, movie.unit.folder_relpath)
        self._place(entry, [join_rel(target.folder, rel)], movie, reason)

    def _plan_videos(self, target: _Target) -> None:
        for movie in target.movies:
            videos = movie.unit.videos
            parts = _part_numbers(videos) if len(videos) > 1 else [None]
            for video, part in zip(videos, parts):
                ext = _split_ext(video.name)[1].lower()
                stem = movie.base if part is None else "{} - pt{}".format(movie.base, part)
                name = names.sanitize_component(stem + ext)
                dst = self._place(video, [join_rel(target.folder, name)], movie, self._video_reason(target))
                movie.video_names.append(_base(dst))

    def _video_reason(self, target: _Target) -> str:
        if target.collection:
            return "Movie file gets the standard Plex name inside the {} collection folder.".format(
                target.collection)
        return R_VIDEO

    def _plan_artwork(self, target: _Target) -> None:
        """Top-level pictures get standard names; of each type, a picture Plex can show
        (jpg, jpeg, png, tbn) wins over one it cannot (webp, gif, bmp), then the biggest."""
        pools: Dict[str, List[Tuple[FileEntry, _Movie]]] = {}
        for movie in target.movies:
            for entry in movie.unit.artwork:
                kind = _art_kind(entry)
                rel = _rel_to(entry.relpath, movie.unit.folder_relpath)
                if kind in ART_BASENAMES and "/" not in rel:
                    pools.setdefault(kind, []).append((entry, movie))
        for kind in sorted(pools):
            candidates = pools[kind]

            def wanted_for(entry: FileEntry) -> str:
                return join_rel(target.folder, ART_BASENAMES[kind] + _split_ext(entry.name)[1].lower())

            candidates.sort(key=lambda c: (0 if _plex_shows(c[0]) else 1, -max(c[0].size, 0),
                                           0 if wanted_for(c[0]) == c[0].relpath else 1,
                                           len(c[0].name)) + _sort_key(c[0].relpath))
            winner, win_movie = candidates[0]
            win_dst = wanted_for(winner)
            for entry, movie in candidates[1:]:
                if _plex_shows(winner) and not _plex_shows(entry) and entry.size > winner.size:
                    reason = ("Second {} picture for this movie; Plex cannot show {} pictures, so "
                              "{} is kept.".format(kind, _split_ext(entry.name)[1].lower(),
                                                   _base(win_dst)))
                else:
                    reason = "Second {} picture for this movie; the bigger one is kept as {}.".format(
                        kind, _base(win_dst))
                self._hold(entry.relpath, reason, movie.unit.id, entry.size, "auto", "cleanup")
            rel = _rel_to(winner.relpath, win_movie.unit.folder_relpath)
            self._place(winner, [win_dst, join_rel(target.folder, rel)], win_movie,
                        "Artwork gets the standard name {}.".format(_base(win_dst)), "artwork")
            target.art_types.add(kind)

    def _main_nfo(self, unit: MovieUnit) -> Optional[FileEntry]:
        """The .nfo that belongs to the movie (the one the scan read, else by name)."""
        if not unit.nfos:
            return None
        if unit.nfo is not None:
            for entry in unit.nfos:
                if entry.relpath == unit.nfo.relpath:
                    return entry
        stems = {_cf(_split_ext(v.name)[0]) for v in unit.videos}
        for entry in unit.nfos:
            if _cf(_split_ext(entry.name)[0]) in stems:
                return entry
        return unit.nfos[0] if len(unit.nfos) == 1 else None

    def _plan_nfos(self, target: _Target) -> None:
        for movie in target.movies:
            main = self._main_nfo(movie.unit)
            for entry in sorted(movie.unit.nfos, key=lambda e: _sort_key(e.relpath)):
                if main is not None and entry.relpath == main.relpath:
                    name = names.sanitize_component(movie.base + ".nfo")
                    rel = _rel_to(entry.relpath, movie.unit.folder_relpath)
                    self._place(entry, [join_rel(target.folder, name), join_rel(target.folder, rel)],
                                movie, R_NFO)
                else:
                    self._keep_relative(entry, target, movie)

    def _plan_subtitles(self, target: _Target) -> None:
        """Subtitles go next to the movie as <name>.<lang>[.flags].<ext>.

        Subtitles that already have their tidy name claim it first; the rest
        follow in path order, so the result does not depend on input order.
        """
        items = []
        for movie in target.movies:
            for entries in _subtitle_items(movie.unit.subtitles):
                if _in_subtitle_folder(entries[0].relpath, movie.unit.folder_relpath):
                    items.append((movie, entries))
                else:   # e.g. Extras/ or Plex Versions/: keep sub-folder and name
                    for entry in entries:
                        self._keep_relative(entry, target, movie)
        planned = [self._subtitle_candidates(movie, entries) for movie, entries in items]

        def order_key(i: int) -> Tuple:
            first_stem = planned[i][0][0]
            in_place = self._pair_paths(target, first_stem, items[i][1]) == [
                e.relpath for e in items[i][1]]
            return (0 if in_place else 1,) + _sort_key(items[i][1][0].relpath)
        for index in sorted(range(len(items)), key=order_key):
            movie, entries = items[index]
            self._place_subtitle(target, movie, entries, *planned[index])

    def _pair_paths(self, target: _Target, stem: str, entries: List[FileEntry]) -> List[str]:
        return [join_rel(target.folder, names.sanitize_component(stem + _split_ext(e.name)[1].lower()))
                for e in entries]

    def _subtitle_candidates(self, movie: _Movie,
                             entries: List[FileEntry]) -> Tuple[List[str], str, str]:
        """(preferred stems, base, suffix) for one subtitle or .idx/.sub pair.

        Preferred stems come first; after them "<base>.<n><suffix>" is tried
        for n = 2, 3, ... The extension is added later.
        """
        first = entries[0]
        old_stem = _split_ext(first.name)[0]
        stems_map = self._old_video_stems(movie)
        matched, rest = _strip_old_stem(old_stem, list(stems_map))
        new_base = stems_map[matched] if matched else movie.base
        lang, flags = _subtitle_language(entries, matched, rest)
        if lang:
            default = (self._target in _DEFAULT_SUB_TARGETS
                       and names.subtitle_is_default(first.name))
            suffix = ("." + lang + (".default" if default else "")
                      + "".join("." + f for f in _order_flags(flags)))
            preferred = [new_base + suffix]
            desc = _sub_descriptor(old_stem, list(stems_map))
            if default:
                desc = " ".join(w for w in desc.split(" ") if w.lower() != "default")
            if desc and len(desc) <= SUB_DESCRIPTOR_MAX:
                preferred.append("{}.{}{}".format(new_base, desc, suffix))
            return preferred, new_base, suffix
        if not matched:
            rest = "." + old_stem
        if not rest.strip(" ."):
            rest = ""
        return [new_base + rest], new_base, rest

    def _old_video_stems(self, movie: _Movie) -> Dict[str, str]:
        """Old video file stem -> new base for subtitles named after that file."""
        out: Dict[str, str] = {}
        videos = movie.unit.videos
        if len(videos) == 1:
            out[_split_ext(videos[0].name)[0]] = movie.base
            return out
        for video, part in zip(videos, _part_numbers(videos)):
            out[_split_ext(video.name)[0]] = "{} - pt{}".format(movie.base, part)
        return out

    def _place_subtitle(self, target: _Target, movie: _Movie, entries: List[FileEntry],
                        preferred: List[str], base: str, suffix: str) -> None:
        """Claim the first candidate stem that is free for every file of the pair."""
        numbered = ("{}.{}{}".format(base, n, suffix) for n in range(2, MAX_NUMBERED + 2))
        for stem in itertools.chain(preferred, numbered):
            paths = self._pair_paths(target, stem, entries)
            if len(set(_cf(p) for p in paths)) != len(paths):
                continue
            if all(self._path_free(p, e.relpath) for p, e in zip(paths, entries)):
                for path, entry in zip(paths, entries):
                    self._place(entry, [path], movie, R_SUB)
                return
        for entry in entries:  # practically unreachable: every numbered name was taken
            self._keep_relative(entry, target, movie, R_SUB)

    def _path_free(self, dst: str, src: str) -> bool:
        """Like _claim_file but without reserving anything."""
        key = _cf(dst)
        if key in self.claimed_files or key in self.claimed_dirs or self._in_skipped(dst):
            return False
        holder = self.occupied.get(key)
        if holder is not None and _cf(holder) != _cf(src):
            return False
        return not self._dir_exists_after_holding(dst)

    def _plan_others(self, target: _Target) -> None:
        """Extras, other files, unknown or nested pictures: same name and sub-folder."""
        for movie in target.movies:
            unit = movie.unit
            rest: List[FileEntry] = list(unit.extras) + list(unit.other)
            for entry in unit.artwork:
                kind = _art_kind(entry)
                rel = _rel_to(entry.relpath, unit.folder_relpath)
                if kind in ART_BASENAMES and "/" not in rel:
                    continue  # handled by _plan_artwork
                if kind in SET_ART_TYPES and target.collection:
                    continue  # handled by _plan_collection_art
                rest.append(entry)
            for entry in sorted(rest, key=lambda e: _sort_key(e.relpath)):
                if entry.relpath in self.held_files:
                    continue
                self._keep_relative(entry, target, movie)

    # -- collection artwork ------------------------------------------------

    def _plan_collection_art(self) -> None:
        """One movieset-poster/-fanart per collection becomes <Collection>/poster|fanart."""
        for display in sorted(self.collection_dirs):
            cdir = self.collection_dirs[display]
            pools: Dict[str, List[Tuple[FileEntry, _Movie]]] = {}
            for target in self.targets:
                if target.collection != display:
                    continue
                for movie in target.movies:
                    for entry in movie.unit.artwork:
                        kind = _art_kind(entry)
                        if kind in _SET_ART_TO_TYPE and entry.relpath not in self.held_files:
                            pools.setdefault(_SET_ART_TO_TYPE[kind], []).append((entry, movie))
            for kind in sorted(pools):
                self._plan_one_collection_art(display, cdir, kind, pools[kind])

    def _existing_collection_art(self, cdir: str, kind: str) -> Optional[str]:
        """A loose picture of this type already sitting in the collection folder (it stays)."""
        for entry in sorted(self.scan.loose_files, key=lambda e: _sort_key(e.relpath)):
            relpath = entry.relpath
            if _parent(relpath) != cdir or _cf(relpath) not in self.occupied:
                continue
            art = _art_kind(entry) if entry.kind == Kind.ARTWORK else None
            if art == kind or _SET_ART_TO_TYPE.get(art or "") == kind:
                return relpath
        return None

    def _plan_one_collection_art(self, display: str, cdir: str, kind: str,
                                 candidates: List[Tuple[FileEntry, _Movie]]) -> None:
        candidates.sort(key=lambda c: (-max(c[0].size, 0),) + _sort_key(c[0].relpath))
        existing = self._existing_collection_art(cdir, kind)
        rest = candidates
        kept_name = _base(existing) if existing else None
        if existing is None:
            winner, movie = candidates[0]
            dst = join_rel(cdir, kind + _split_ext(winner.name)[1].lower())
            if self._claim_file(dst, winner.relpath):
                self._add_move(winner, dst, "Collection artwork for the {} folder.".format(display),
                               movie, "artwork")
                kept_name = _base(dst)
            else:
                self._keep_relative(winner, movie.target, movie)
            rest = candidates[1:]
        for entry, movie in rest:
            where = "{}/{}".format(cdir, kept_name) if kept_name else "the collection folder"
            self._hold(entry.relpath, "Duplicate collection artwork; one copy is kept as "
                       "{}.".format(where), movie.unit.id, entry.size, "auto", "cleanup")

    # -- folders -----------------------------------------------------------

    def _mkdir_ops(self) -> List[Operation]:
        """mkdir for every folder a move needs that does not exist yet."""
        needed: Dict[str, Tuple[str, Optional[str]]] = {}   # cf -> (path, unit id)
        for name, cdir in self.collection_dirs.items():
            needed.setdefault(_cf(cdir), (cdir, None))
        for target in self.targets:
            needed.setdefault(_cf(target.folder), (target.folder, target.movies[0].unit.id))
        for op in sorted(self.moves, key=lambda o: _sort_key(o.dst or "")):
            for folder in reversed(_ancestors(op.dst or "")):
                needed.setdefault(_cf(folder), (folder, op.unit_id))
        collection_cf = {_cf(c) for c in self.collection_dirs.values()}
        counts = {cdir: len({tuple(t.key) for t in self.targets if t.collection_dir == cdir})
                  for cdir in self.collection_dirs.values()}
        target_cf = {_cf(t.folder) for t in self.targets}
        ops = []
        for key, (path, unit_id) in needed.items():
            if self._dir_exists_after_holding(path):
                continue
            if key in collection_cf:
                reason = "New collection folder for {} movies.".format(counts.get(path, 0))
                ops.append(Operation("mkdir", None, path, reason, None))
            elif key in target_cf:
                ops.append(Operation("mkdir", None, path, "New folder for the movie.", unit_id))
            else:
                ops.append(Operation("mkdir", None, path,
                                     "New sub-folder for files that move along with the movie.",
                                     unit_id))
        ops.sort(key=lambda o: (0 if _cf(o.dst) in collection_cf else 1, o.dst.count("/"))
                 + _sort_key(o.dst))
        return ops

    def _note_case_changes(self) -> None:
        """Note on movies whose folder (or collection folder) changes only in capitals."""
        case_units = {op.unit_id for op in self.moves
                      if op.src and op.dst and _cf(op.src) == _cf(op.dst)}
        for target in self.targets:
            chain_new = [target.folder] + _ancestors(target.folder)
            for movie in target.movies:
                old = movie.unit.folder_relpath
                chain_old = [old] + _ancestors(old) if old else []
                if any(_cf(a) == _cf(b) and a != b for a in chain_old for b in chain_new):
                    movie.notes.append(
                        "only capital letters change in the folder name; Mac and Windows treat "
                        "the old and new names as the same, so the folder must be renamed in "
                        "two steps")
                elif movie.unit.id in case_units:
                    movie.notes.append("only capital letters change in some file names; Mac "
                                       "and Windows need a two-step rename for that")

    def _rmdir_ops(self, mkdirs: List[Operation]) -> List[Operation]:
        """rmdir_if_empty for every existing folder that ends up with nothing inside."""
        final_cf: Set[str] = set()
        moved = {op.src: op.dst for op in self.moves}

        def keep(path: str) -> None:
            for folder in [path] + _ancestors(path):
                if folder:
                    final_cf.add(_cf(folder))
        for relpath in self.known:
            if relpath in self.held_files or self._gone(relpath):
                continue
            keep(_parent(moved.get(relpath, relpath)))
        for op in mkdirs:
            keep(op.dst or "")
        for target in self.targets:
            keep(target.folder)
        for cdir in self.collection_dirs.values():
            keep(cdir)
        for skipped in self.skipped:
            keep(skipped)
        for movie in self.movies.values():
            if movie.left_alone and movie.unit.folder_relpath:
                keep(movie.unit.folder_relpath)
        ops = []
        for folder in self.known_dirs:
            if _cf(folder) in final_cf or self._gone(folder) or self._in_skipped(folder):
                continue
            if self._under_left_alone(folder):
                continue
            if folder in self.empty_dirs:
                ops.append(Operation("rmdir_if_empty", folder, None, R_EMPTY_DIR,
                                     self._unit_for_dir(folder), 0, "auto", "cleanup"))
            else:
                ops.append(Operation("rmdir_if_empty", folder, None, R_OLD_DIR,
                                     self._unit_for_dir(folder)))
        ops.sort(key=lambda o: (-o.src.count("/"),) + _sort_key(o.src))
        return ops

    def _under_left_alone(self, folder: str) -> bool:
        """True for a folder that is (or is inside) the folder of a movie left alone."""
        if self._alone_cf is None:
            self._alone_cf = {_cf(m.unit.folder_relpath) for m in self.movies.values()
                              if m.left_alone and m.unit.folder_relpath}
        return any(_cf(p) in self._alone_cf for p in [folder] + _ancestors(folder))

    def _unit_for_dir(self, folder: str) -> Optional[str]:
        """The unit whose movie folder is this folder or holds it (deepest wins)."""
        for path in [folder] + _ancestors(folder):
            unit_id = self.unit_at_dir.get(_cf(path))
            if unit_id:
                return unit_id
        return None

    # -- results -----------------------------------------------------------

    def _layout_items(self) -> List[LayoutItem]:
        moved_units = {op.unit_id for op in self.moves}
        items = []
        for unit_id in sorted(self.movies):
            movie = self.movies[unit_id]
            unit = movie.unit
            notes = list(movie.notes)
            if movie.left_alone:
                have = {_art_kind(a) for a in unit.artwork}
                items.append(LayoutItem(unit.id, movie.title, movie.year, movie.edition, None,
                                        unit.folder_relpath, unit.folder_relpath,
                                        [v.name for v in unit.videos], False,
                                        [a for a in WANTED_ART if a not in have],
                                        [movie.left_alone] + notes))
                continue
            target = movie.target
            if movie.year is None:
                notes.insert(0, "year unknown, so the folder keeps its cleaned-up name")
            if self._partial_stays(unit, target):
                notes.append("an unfinished download stays in the old folder")
            changed = not _same_name(target.folder, unit.folder_relpath) or unit.id in moved_units
            items.append(LayoutItem(unit.id, movie.title, movie.year, movie.edition,
                                    target.collection, unit.folder_relpath, target.folder,
                                    list(movie.video_names), changed,
                                    [a for a in WANTED_ART if a not in target.art_types],
                                    _dedupe(notes)))
        return items

    def _partial_stays(self, unit: MovieUnit, target: _Target) -> bool:
        """True when an unfinished download is left behind in the movie's old folder."""
        folder = unit.folder_relpath
        if not folder or _cf(folder) == _cf(target.folder):
            return False
        return any(self.known[p].role == "partial" for p in self.files_under.get(_cf(folder), []))

    def _sorted_ops(self, mkdirs: List[Operation], rmdirs: List[Operation]) -> List[Operation]:
        holds = sorted(self.held.values(), key=lambda o: _sort_key(o.src or ""))
        moves = sorted(self.moves, key=lambda o: _sort_key(o.dst or "") + _sort_key(o.src or ""))
        return holds + mkdirs + moves + rmdirs


# ---------------------------------------------------------------------------
# Helpers used by the planner
# ---------------------------------------------------------------------------

def _join_words(words: List[str]) -> str:
    """["a", "b", "c"] -> "a, b and c"."""
    if len(words) <= 1:
        return "".join(words)
    return ", ".join(words[:-1]) + " and " + words[-1]


def _unit_lists(unit: MovieUnit) -> List[Tuple[str, List[FileEntry]]]:
    """Every file list of a unit, with its name."""
    return [("videos", unit.videos), ("samples", unit.samples), ("extras", unit.extras),
            ("subtitles", unit.subtitles), ("artwork", unit.artwork), ("nfos", unit.nfos),
            ("junk", unit.junk), ("system", unit.system), ("other", unit.other)]


def _video_stem(unit: MovieUnit) -> str:
    """The name of the unit's first video without its extension ("" when it has none)."""
    return _split_ext(unit.videos[0].name)[0] if unit.videos else ""


def _own_names(unit: MovieUnit) -> List[str]:
    """Names that belong to this copy alone: its own folder (not a shared one), then its video."""
    found = []
    if unit.folder_relpath and not unit.shared_folder:
        found.append(_base(unit.folder_relpath))
    if unit.videos:
        found.append(_video_stem(unit))
    return found


def _subtitle_language(entries: List[FileEntry], matched: Optional[str],
                       rest: str) -> Tuple[Optional[str], List[str]]:
    """Language and flags for one subtitle (or .idx/.sub pair).

    When the name starts with the movie's own file name, only the part after
    it is read, so the title never counts as a language: "Dutch (1991).srt"
    next to "Dutch (1991).mkv" has no language, "Dutch (1991).eng.srt" is
    English. Otherwise the scan's sub_lang is used, else the whole name.
    """
    first = entries[0]
    if matched is not None:
        if not re.search(r"[^\W\d_]", rest):
            return None, []
        for entry in entries:
            tail = rest.lstrip(" ._-") + _split_ext(entry.name)[1]
            lang, flags = guess_subtitle_language(tail)
            if lang:
                return lang, flags
        return None, guess_subtitle_language(rest.lstrip(" ._-") + ".srt")[1]
    if first.sub_lang:
        return first.sub_lang, _order_flags(first.sub_flags)
    flags: List[str] = []
    for entry in entries:
        lang, flags = guess_subtitle_language(entry.name)
        if lang:
            return lang, _order_flags(list(first.sub_flags) + flags)
    return None, _order_flags(list(first.sub_flags) + flags)


def _in_subtitle_folder(relpath: str, folder: str) -> bool:
    """True when a subtitle sits in the movie folder itself or only in subtitle
    folders below it ("Subs/", "Subtitles/VobSub/"); False for "Extras/x.srt"
    or "Plex Versions/.../x.srt", which keep their place."""
    dirs = _rel_to(relpath, folder).split("/")[:-1]
    return all(_SUB_DIR_RE.search(d) for d in dirs)


def _subtitle_items(subs: List[FileEntry]) -> List[List[FileEntry]]:
    """Subtitles grouped so an .idx and its .sub (same folder and stem) stay together."""
    pairs: Dict[Tuple[str, str], List[FileEntry]] = {}
    items: List[List[FileEntry]] = []
    for entry in sorted(subs, key=lambda e: _sort_key(e.relpath)):
        stem, ext = _split_ext(entry.name)
        if ext.lower() in _SUB_PAIR_EXTS:
            key = (_cf(_parent(entry.relpath)), _cf(stem))
            if key not in pairs:
                pairs[key] = []
                items.append(pairs[key])
            pairs[key].append(entry)
        else:
            items.append([entry])
    for item in items:
        item.sort(key=lambda e: (0 if e.name.lower().endswith(".idx") else 1, e.relpath))
    return items


def _trim(text: str) -> str:
    """A reason or detail without surrounding spaces or a trailing full stop."""
    return (text or "").strip().rstrip(".").strip()


def _dedupe(items: List[str]) -> List[str]:
    seen, out = set(), []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def plan_layout(scan: ScanResult, identities: Dict[str, Identity],
                groups: List[DuplicateGroup], flags: List[QualityFlag],
                settings: Settings, extra_holds: Optional[List[Tuple[str, str]]] = None,
                misses: Optional[List[str]] = None
                ) -> Tuple[List[LayoutItem], List[Operation], Dict[str, List[str]]]:
    """Plan the tidy layout of the library (a preview; nothing is changed).

    extra_holds: (path, why) of folders or files that hold no movie and go to
    the holding folder because fixes.json says so (category "leftover").
    Folders with no movie in them and only samples, subtitles, pictures, an
    info file or download junk inside go there too ("leftover"). The
    extra_holds that could not be planned (not there, or holding something
    that must stay) are added to `misses` when it is given.

    Returns (layout, operations, collections):
      layout       one LayoutItem per kept movie copy, sorted by unit id
      operations   to_holding, mkdir, move, rmdir_if_empty (in that order, each sorted)
      collections  collection name -> unit ids, for collections that get a folder
    """
    planner = _Planner(scan, identities, groups, flags, settings, extra_holds)
    result = planner.run()
    if misses is not None:
        misses.extend(planner.extra_misses)
    return result
