"""Name parsing, normalising, sanitising and file-name classification.

Every function here is pure: it looks only at the strings it is given (never at
the file system), so it is safe to run on names from a saved listing, and the
same input always gives the same output.

Public functions (the contract in SPEC.md)
------------------------------------------
- parse_name(name, is_file=False) -> ParsedName
- norm_title(title) -> str
- display_title(title) -> str
- sanitize_component(name) -> str
- title_similarity(a_norm, b_norm) -> float
- classify_file(name, size, in_extras_dir=None) -> (kind, extra_type)
- art_type(name) -> Optional[str]
- subtitle_info(name) -> (lang, flags)

Extra helpers other modules may use: split_known_ext(), strip_part_marker(),
extras_dir_type(), is_sample_dir(), canonical_edition().

Judgement calls (each is explained again at the function that makes it)
------------------------------------------------------------------------
- Scene names: dots become spaces only when the name has at least two
  "separator" dots and more of them than spaces. Dots inside YTS.MX, H.264,
  5.1 / DD5.1 / AAC5.1, "3.5" / "2.0", initialisms (R.I.P.D.) and "..." are kept.
- Year: the first "(YYYY)" or "[YYYY]" wins (1900 <= YYYY <= next year).
  Otherwise the LAST bare year that is not the first token and comes before
  the first strong release tag ("South Park S019E07 2015 HDTV" has no year).
  "1994-2004" is a range, not a year.
- Editions are canonicalised so different spellings compare equal:
  Extended / Extended Cut / Extended Edition -> "Extended Edition";
  Directors Cut / Director's Cut / DC -> "Director's Cut"; Unrated (Cut) ->
  "Unrated"; IMAX (Edition) -> "IMAX"; Criterion (Collection) -> "Criterion".
  "Rogue Cut" (X-Men) is recognised too. "Theatrical" and "Remastered" are
  removed from titles but are NOT editions (same cut of the film).
- Part markers (Plex's split names): cd/disc/disk/part/pt/dvd + number after
  the year (or after the first release tag); at the very end of the title only
  cd/disc/disk/pt/dvd. "Part 1" before the year is part of a real title
  ("Deathly Hallows Part 1"). "dvd" counts only with the number right after it,
  as Plex writes it (dvd1, DVD2), and DVD5 / DVD9 are the disc formats (a
  release tag), so "Movie (2001) DVD5" and "DVD 2.0" have no part.
- Plex match-id tags ("{imdb-tt0372784}", "{tmdb-272}", and the "[imdb-...]" /
  "[tmdbid-...]" forms Radarr, Jellyfin and Emby setups write) fill
  ParsedName.imdb_id / tmdb_id. They never reach the title or the year.
- Quality from the name maps any "NNNp" to the same tiers ffprobe uses
  (288p -> "240p", 1440p -> "1080p"), so the label set is closed:
  2160p, 1080p, 720p, 576p, 480p, 360p, 240p, 144p.
- ParsedName.title is passed through display_title(), so all-lower or
  all-upper scene titles come out nicely cased.
"""
from __future__ import annotations

import datetime
import difflib
import os
import re
import unicodedata
from typing import Iterable, List, Optional, Tuple

from .models import (
    ARCHIVE_EXTS,
    IMAGE_EXTS,
    NFO_EXTS,
    PARTIAL_EXTS,
    SUBTITLE_EXTS,
    VIDEO_EXTS,
    Kind,
    ParsedName,
    Settings,
)

MIN_YEAR = 1900
MAX_YEAR = datetime.date.today().year + 1

_KNOWN_EXTS = VIDEO_EXTS | SUBTITLE_EXTS | NFO_EXTS | IMAGE_EXTS

# Placeholder for a dot that must survive scene-style dot->space conversion.
_KEEP_DOT = "\x00"

# Characters that may sit right before/after a release tag.
_SEP_CHARS = r"\s\[\]\(\)\{\}\-._,+"
_LB = r"(?<![^" + _SEP_CHARS + r"])"
_RB = r"(?![^" + _SEP_CHARS + r"])"

# ---------------------------------------------------------------------------
# Release tags
# ---------------------------------------------------------------------------

# Strong tags never appear in real titles, so they always end the title.
_STRONG_TAGS = (
    r"\d{3,4}[pi]", r"4k", r"uhd", r"hdr(?:10)?\+?", r"sdr", r"dovi",
    r"blu-?ray", r"bd-?rip", r"br-?rip", r"bd-?remux", r"remux", r"bd(?:25|50)",
    r"web-?rip", r"web-?dl", r"hd-?rip", r"dvd-?rip", r"dvd-?scr", r"dvd-?r", r"dvd[59]?",
    r"hdtv", r"pdtv", r"hdtc", r"hd-?cam", r"hd-?ts", r"telesync", r"telecine", r"r[56]",
    r"x\.?26[45]", r"h\.?26[45]", r"hevc", r"avc", r"xvid", r"divx", r"10-?bit", r"8bit",
    r"12bit", r"hi10p?", r"av1", r"vp9", r"dxva",
    r"aac(?:\d\.\d)?", r"e?ac-?3", r"ddp(?:\d\.\d)?", r"dd\d\.\d",
    r"dts(?:-?hd)?(?:-?(?:ma|x|es))?", r"truehd", r"atmos", r"flac", r"mp3",
    r"[5-7]\.1(?:ch)?", r"2\.0ch",
    r"yts(?:\.[a-z]{2,3})?", r"yify", r"rarbg", r"etrg", r"galaxyrg", r"tgx", r"ettv", r"eztv",
    r"amzn", r"dsnp", r"hmax", r"atvp", r"pcok",
    r"\d+(?:\.\d+)?\s?[mg]i?b", r"s\d{1,3}e\d{1,3}", r"ntsc",
)
# Weak tags could be ordinary words ("Dark Web"), so they only count in their
# usual upper-case form, and only end the title when the name has no year.
_WEAK_TAGS = (
    r"WEB", r"DV", r"CAM", r"TS", r"TC", r"HC", r"NF", r"HULU", r"REPACK", r"PROPER",
    r"RERIP", r"INTERNAL", r"iNTERNAL", r"LIMITED", r"DUBBED", r"SUBBED", r"MULTI",
    r"MULTi", r"PAL", r"SUBS", r"S\d{2}",
)
_STRONG_RE = re.compile(_LB + r"(?:" + "|".join(_STRONG_TAGS) + r")" + _RB, re.IGNORECASE)
_WEAK_RE = re.compile(_LB + r"(?:" + "|".join(_WEAK_TAGS) + r")" + _RB)

# ---------------------------------------------------------------------------
# Editions
# ---------------------------------------------------------------------------

_APOS_CLASS = r"['’`]"
_EDITION_RULES = (
    (r"director" + _APOS_CLASS + r"?s?[\s.]*cut|director" + _APOS_CLASS + r"?s\s+edition",
     "Director's Cut"),
    (r"extended(?:\s+(?:cut|edition|version))?", "Extended Edition"),
    (r"unrated(?:\s+(?:cut|edition|version))?", "Unrated"),
    (r"uncut", "Uncut"),
    (r"imax(?:\s+(?:edition|enhanced|version))?", "IMAX"),
    (r"super\s+duper\s+cut", "Super Duper Cut"),
    (r"ultimate\s+cut", "Ultimate Cut"),
    (r"ultimate\s+edition", "Ultimate Edition"),
    (r"special\s+edition", "Special Edition"),
    (r"(?:the\s+)?final\s+cut", "Final Cut"),
    (r"redux", "Redux"),
    (r"black\s+(?:and|&)\s+chrome(?:\s+edition)?", "Black and Chrome"),
    (r"criterion(?:\s+(?:collection|edition))?", "Criterion"),
    (r"(?:the\s+)?rogue\s+cut", "Rogue Cut"),
)
# Removed from the end of a title, but they are not editions.
_NOT_EDITION_RULES = (
    r"theatrical(?:\s+(?:cut|edition|version))?",
    r"remastered(?:\s+edition)?",
)
_EDITION_COMPILED = tuple((re.compile(p, re.IGNORECASE), label) for p, label in _EDITION_RULES)
_NOT_EDITION_COMPILED = tuple(re.compile(p, re.IGNORECASE) for p in _NOT_EDITION_RULES)
_ANY_EDITION_ALT = "|".join(p for p, _ in _EDITION_RULES) + "|" + "|".join(_NOT_EDITION_RULES)
_DASH_SEP = r"\s*[-–—]\s*"
_TRAILING_EDITION_RE = re.compile(
    r"(?P<sep>" + _DASH_SEP + r"|[\s.,]+)(?P<ed>" + _ANY_EDITION_ALT + r")\s*$", re.IGNORECASE)
_TRAILING_EDITION_AND_RE = re.compile(
    r"(?P<sep>" + _DASH_SEP + r"|\s+)(?P<ed>" + _ANY_EDITION_ALT + r")\s+(?:and|&)\s*$",
    re.IGNORECASE)
_TRAILING_DC_RE = re.compile(r"(?P<sep>" + _DASH_SEP + r"|\s+)(?P<ed>DC)\s*$")
_TAIL_EDITION_RE = re.compile(
    _LB + r"(?:" + "|".join(p for p, _ in _EDITION_RULES) + r")" + _RB, re.IGNORECASE)
_TAIL_DC_RE = re.compile(r"(?<![A-Za-z])DC(?![A-Za-z])")

# ---------------------------------------------------------------------------
# Years, parts, quality
# ---------------------------------------------------------------------------

_PAREN_YEAR_RE = re.compile(r"[\(\[]\s*((?:19|20)\d{2})\s*[\)\]]")
_BARE_YEAR_RE = re.compile(r"(?<![0-9A-Za-z.])((?:19|20)\d{2})(?![0-9A-Za-z])")
# Plex's split names are cdX, discX, diskX, dvdX, partX and ptX. "dvd" is also a release
# word, so it counts only with the number right after it ("dvd1"; "DVD 1080p" and "DVD 2.0"
# do not), never as DVD5 / DVD9 (the single- and dual-layer disc formats), and never
# before an audio channel layout glued to it ("DVD2.0", "DVD7.1").
_DVD_PART = r"(?<![a-z0-9])dvd(?=[0-9])(?![59](?![0-9]))(?![0-9][.,][0-9](?![0-9]))"
_TITLE_PART_RE = re.compile(r"(?:^|[\s\-._]+)(?:cd|disc|disk|pt|" + _DVD_PART
                            + r")[\s._-]*(\d{1,2})\s*$", re.IGNORECASE)
_TAIL_PART_RE = re.compile(r"(?<![a-z0-9])(?:cd|disc|disk|part|pt|" + _DVD_PART
                           + r")[\s._-]*(\d{1,2})(?![0-9])", re.IGNORECASE)
_STEM_PART_RE = re.compile(r"[\s\-._]*(?:cd|disc|disk|part|pt|" + _DVD_PART
                           + r")[\s._-]*(\d{1,2})\s*$", re.IGNORECASE)
_RES_RE = re.compile(r"(?<![a-z0-9])(\d{3,4})[pi](?![a-z0-9])", re.IGNORECASE)
_4K_RE = re.compile(r"(?<![a-z0-9])(?:4k|uhd)(?![a-z0-9])", re.IGNORECASE)

# ---------------------------------------------------------------------------
# Small string helpers
# ---------------------------------------------------------------------------


def _collapse_spaces(text: str) -> str:
    """Collapse runs of whitespace into one space and strip the ends."""
    return re.sub(r"\s+", " ", text).strip()


def _has_word(text: str) -> bool:
    """True when the text contains at least one letter or digit."""
    return bool(re.search(r"\w", text or ""))


def _strip_separators(text: str) -> str:
    """Remove separators (dashes, commas, stray brackets...) from both ends."""
    text = re.sub(r"^[\s\-–—_,;:+~|/\\)\]}]+", "", text)
    text = re.sub(r"[\s\-–—_,;:+~|/\\(\[{]+$", "", text)
    return text


def _dedupe(items: Iterable[str]) -> List[str]:
    """Keep the first copy of each item, in order."""
    seen = set()
    out = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _split_group_suffix(tok: str) -> List[str]:
    """Split "x264-CHD" / "H.264-GRP" into the tag and the release group ("WEB-DL" stays)."""
    if "-" in tok and not _STRONG_RE.fullmatch(tok):
        left, _, right = tok.rpartition("-")
        if left and right and _STRONG_RE.fullmatch(left):
            return [left, right]
    return [tok]


def _tokens(text: str) -> List[str]:
    """Split release-tag text into clean tokens ("AAC5.1-[YTS.MX]" -> AAC5.1, YTS.MX)."""
    out = []
    for tok in re.split(r"[\s\[\]\(\)\{\}]+", text or ""):
        tok = tok.strip("-._,+~")
        if tok and _has_word(tok):
            out.extend(_split_group_suffix(tok))
    return out


def split_known_ext(name: str) -> Tuple[str, str]:
    """Split a file name into (stem, extension) for the extensions we know.

    A partial-download extension is removed first, so "X.mp4.part" gives
    ("X", ".mp4.part"). Unknown extensions are left alone ("Jackass 3.5" stays).
    """
    stem, exts = name, ""
    base, ext = os.path.splitext(stem)
    if base and ext.lower() in PARTIAL_EXTS:
        stem, exts = base, ext + exts
        base, ext = os.path.splitext(stem)
    if base and ext.lower() in _KNOWN_EXTS:
        stem, exts = base, ext + exts
    return stem, exts


# ---------------------------------------------------------------------------
# Scene-style names
# ---------------------------------------------------------------------------

_PROTECT_RES = (
    re.compile(r"(?<![a-z0-9])yts\.[a-z]{2,3}(?![a-z0-9])", re.IGNORECASE),
    re.compile(r"(?<![a-z0-9])h\.26[45](?![0-9])", re.IGNORECASE),
    re.compile(r"(?<![0-9])\d\.\d(?![0-9A-Za-z])"),
    re.compile(r"\.{3,}"),
)
_INITIALISM_RE = re.compile(r"(?<![A-Za-z0-9])((?:[A-Za-z]\.){2,})(?=([A-Za-z0-9])?)")
_DOUBLE_DOT_RE = re.compile(r"(?<!\.)\.\.(?!\.)")


def _protect_dots(text: str) -> str:
    """Mark the dots that belong to tags, initialisms and abbreviations."""
    for pattern in _PROTECT_RES:
        text = pattern.sub(lambda m: m.group(0).replace(".", _KEEP_DOT), text)

    def keep_initialism(m: "re.Match[str]") -> str:
        kept = m.group(1).replace(".", _KEEP_DOT)
        return kept + (" " if m.group(2) else "")

    text = _INITIALISM_RE.sub(keep_initialism, text)
    # "Dr..Dolittle" / "Aliens.Vs..Predator": an abbreviation dot plus a separator.
    return _DOUBLE_DOT_RE.sub(_KEEP_DOT + " ", text)


def _scene_to_spaces(text: str) -> str:
    """Turn scene-style dots into spaces when the name really is scene style.

    A name counts as scene style when, after protecting tag/initialism dots, it
    still has at least two dots and more dots than spaces.
    """
    protected = _protect_dots(text)
    dots = protected.count(".")
    if dots < 2 or dots <= text.count(" "):
        return text
    return protected.replace(".", " ").replace(_KEEP_DOT, ".")


# ---------------------------------------------------------------------------
# parse_name pieces
# ---------------------------------------------------------------------------


def canonical_edition(text: str) -> Optional[str]:
    """Return the canonical edition name for text such as "directors cut".

    Returns None when the text is not a known edition (also for Theatrical and
    Remastered, which are not editions).
    """
    text = _collapse_spaces(text or "")
    for pattern, label in _EDITION_COMPILED:
        if pattern.fullmatch(text):
            return label
    if text.upper() == "DC":
        return "Director's Cut"
    return None


def is_not_edition(text: Optional[str]) -> bool:
    """True for words that describe the normal cut, not an edition ("Remastered", "Theatrical")."""
    text = _collapse_spaces(text or "")
    return bool(text) and any(p.fullmatch(text) for p in _NOT_EDITION_COMPILED)


_LABEL_TAIL_RE = re.compile(r"\s+(?:edition|version)$", re.IGNORECASE)
_EXTENDED_CUT_RE = re.compile(r"^extended\s+cut$", re.IGNORECASE)


def edition_label(edition: Optional[str], title: Optional[str] = None) -> Optional[str]:
    """Short edition word for a Plex {edition-...} tag, or None for no tag.

    "Extended Edition" -> "Extended"; "Special Edition" -> "Special";
    "Extended Cut" -> "Extended"; "Director's Cut" stays. "Remastered" and
    "Theatrical" are not editions (None). When the title already holds the
    edition's words ("South Park - Bigger, Longer & Uncut" + Uncut) there is
    no tag either.
    """
    text = _collapse_spaces(re.sub(r"[{}]", "", edition or ""))
    if not text or is_not_edition(text):
        return None
    text = canonical_edition(text) or text
    if title:
        # The full edition must be in the title ("Bigger, Longer & Uncut" + "Uncut");
        # "Special Forces" + "Special Edition" still gets its tag.
        title_words = set(re.findall(r"[^\W_]+", title.casefold()))
        full_words = set(re.findall(r"[^\W_]+", text.casefold()))
        if full_words and full_words <= title_words:
            return None
    short = _LABEL_TAIL_RE.sub("", text).strip()
    if _EXTENDED_CUT_RE.match(short):
        short = "Extended"
    return short or text


# Plex match-id tags: "{imdb-tt0372784}" / "{tmdb-272}" is Plex's own form (the Plex Movie
# agent then matches that exact movie); Radarr, Jellyfin and Emby setups also write
# "[imdb-tt0372784]", "[imdbid-tt0372784]" and "[tmdbid-272]" (Emby: "[tmdbid=272]").
# The id bounds are the ones organize._OWN_ID_RE uses.
_ID_GROUP_RE = re.compile(r"\{([^{}\[\]]*)\}|\[([^{}\[\]]*)\]")
_ID_TAG_RE = re.compile(r"imdb(?:id)?\s*[-=]\s*(tt\d{5,10})|tmdb(?:id)?\s*[-=]\s*([1-9]\d{0,8})",
                        re.IGNORECASE)


def _take_id_tags(text: str) -> Tuple[Optional[str], Optional[int], List[str], str]:
    """Remove Plex match-id tags. Returns (imdb id, tmdb id, removed tag texts, text).

    The first tag of each kind wins, and the ids come back the way an .nfo gives
    them: "tt0372784" in lower case, 272 as an int. The tags go before the year
    is looked for, so "Movie 2005 [tmdb-1999]" keeps the year 2005. Every other
    {...} and [...] group is left for the rest of the parser.
    """
    imdb_id: Optional[str] = None
    tmdb_id: Optional[int] = None
    removed: List[str] = []

    def take(m: "re.Match[str]") -> str:
        nonlocal imdb_id, tmdb_id
        inner = (m.group(1) if m.group(1) is not None else m.group(2)).strip()
        tag = _ID_TAG_RE.fullmatch(inner)
        if tag is None:
            return m.group(0)
        if tag.group(1):
            imdb_id = imdb_id or tag.group(1).lower()
        else:
            tmdb_id = tmdb_id or int(tag.group(2))
        removed.append(inner)
        return " "

    text = _ID_GROUP_RE.sub(take, text)
    return imdb_id, tmdb_id, removed, text


def _take_braces(text: str) -> Tuple[Optional[str], List[str], str]:
    """Remove Plex-style {...} groups. Returns (edition, removed tags, text)."""
    edition = None
    removed: List[str] = []
    for m in re.finditer(r"\{([^{}]*)\}", text):
        inner = m.group(1).strip()
        em = re.match(r"(?i)edition-(.+)$", inner)
        if em and edition is None:
            given = _collapse_spaces(em.group(1))
            edition = canonical_edition(given) or given
        elif inner:
            removed.append(inner)
    return edition, removed, re.sub(r"\{[^{}]*\}", " ", text)


def _first_tag_pos(text: str, weak: bool) -> Optional[int]:
    """Position of the first strong (and, if asked, weak) release tag."""
    positions = []
    m = _STRONG_RE.search(text)
    if m:
        positions.append(m.start())
    if weak:
        m = _WEAK_RE.search(text)
        if m:
            positions.append(m.start())
    return min(positions) if positions else None


def _valid_year(year: int) -> bool:
    return MIN_YEAR <= year <= MAX_YEAR


def _is_year_range(text: str, start: int, end: int) -> bool:
    """True for "1994-2004" style ranges (either end)."""
    if start >= 5 and text[start - 1] == "-" and re.search(r"\d{4}$", text[: start - 1]):
        return True
    return text[end: end + 1] == "-" and bool(re.match(r"\d{4}", text[end + 1:]))


def _find_year(text: str, strong_pos: Optional[int]) -> Tuple[Optional[int], int, int, bool]:
    """Find the release year. Returns (year, start, end, was_in_brackets).

    Rules: the first valid "(YYYY)" / "[YYYY]" with some title text before it;
    otherwise the LAST bare year token that is not the first token, is not part
    of a range and comes before the first strong release tag.
    """
    for m in _PAREN_YEAR_RE.finditer(text):
        if _valid_year(int(m.group(1))) and _has_word(text[: m.start()]):
            return int(m.group(1)), m.start(), m.end(), True
    first = re.search(r"\w", text)
    first_pos = first.start() if first else -1
    best = None
    for m in _BARE_YEAR_RE.finditer(text):
        if m.start() == first_pos or not _valid_year(int(m.group(1))):
            continue
        if strong_pos is not None and m.start() >= strong_pos:
            continue
        if _is_year_range(text, m.start(), m.end()):
            continue
        best = m
    if best is None:
        return None, -1, -1, False
    return int(best.group(1)), best.start(), best.end(), False


def _drop_tag_parens(title: str, removed: List[str]) -> str:
    """Remove (...) groups made of release tags, and a trailing "(16)"-style number.

    Other parenthesised text is a real part of the title and stays
    ("Birds of Prey (and the Fantabulous Emancipation of One Harley Quinn)").
    """
    def repl(m: "re.Match[str]") -> str:
        inner = m.group(1)
        is_tail = not _has_word(title[m.end():])
        if _first_tag_pos(inner, weak=False) is not None or (is_tail and inner.strip().isdigit()):
            removed.append(inner)
            return " "
        return m.group(0)

    return re.sub(r"\(([^()]*)\)", repl, title)


def _clean_title(part: str) -> Tuple[str, List[str]]:
    """Remove [bracket] groups and tag-only (paren) groups from the title text.

    A bracket group is kept when removing it would leave no title ("[REC]").
    Returns (title, removed group texts).
    """
    removed: List[str] = []

    def take(m: "re.Match[str]") -> str:
        removed.append(m.group(1))
        return " "

    title = re.sub(r"\[([^\[\]]*)\]", take, part)
    if not _has_word(title):
        title, removed = part, []
    title = _drop_tag_parens(title, removed)
    return _strip_separators(_collapse_spaces(title)), removed


def _meaningful(text: str) -> bool:
    """True when text is a usable title (not empty, not just "The"/"A"/"An")."""
    key = norm_title(text)
    return bool(key) and key not in ("the", "a", "an")


def _blocked_by_connector(before: str, sep: str) -> bool:
    """True when the edition word is joined to the title by "&"/"and".

    "South Park - Bigger, Longer & Uncut" keeps its "Uncut"; a dash separator
    (" - Uncut") always marks an edition.
    """
    if re.fullmatch(_DASH_SEP, sep):
        return False
    tail = before.rstrip()
    return tail.endswith(("&", "+")) or bool(re.search(r"(?i)\band$", tail))


def _strip_one_suffix(title: str, followed: bool, found_edition: bool
                      ) -> Tuple[str, Optional[str], Optional[int], bool]:
    """Strip one trailing part marker or edition. Returns (title, edition, part, changed)."""
    m = _TITLE_PART_RE.search(title)
    if m and _meaningful(title[: m.start()]):
        return title[: m.start()], None, int(m.group(1)), True
    candidates = [_TRAILING_EDITION_RE]
    if found_edition:
        candidates.insert(0, _TRAILING_EDITION_AND_RE)
    if followed:
        candidates.append(_TRAILING_DC_RE)
    for regex in candidates:
        m = regex.search(title)
        if not m:
            continue
        before = title[: m.start()]
        if _blocked_by_connector(before, m.group("sep")) or not _meaningful(before):
            continue
        return before, canonical_edition(m.group("ed")), None, True
    return title, None, None, False


def _strip_title_suffixes(title: str, followed: bool) -> Tuple[str, List[str], Optional[int]]:
    """Repeatedly remove trailing editions / part markers from a title.

    `followed` says whether a year or release tag came after the title in the
    original name (needed for the "DC" rule: "Alien DC (1979)").
    Returns (title, editions found, part).
    """
    editions: List[str] = []
    part = None
    for _ in range(8):
        title, edition, found_part, changed = _strip_one_suffix(title, followed, bool(editions))
        if not changed:
            break
        if edition:
            editions.append(edition)
        if found_part is not None and part is None:
            part = found_part
        title = _strip_separators(title)
        followed = True
    return title, editions, part


def _edition_in_tags(text: str) -> Optional[str]:
    """Find the first edition mentioned in release-tag text ("[EXTENDED CUT]", "DC")."""
    best: Optional[Tuple[int, str]] = None
    m = _TAIL_EDITION_RE.search(text)
    if m:
        best = (m.start(), canonical_edition(m.group(0)) or "")
    m = _TAIL_DC_RE.search(text)
    if m and (best is None or m.start() < best[0]):
        best = (m.start(), "Director's Cut")
    return best[1] if best and best[1] else None


def _resolution_label(number: int) -> Optional[str]:
    """Map a resolution number from a name to a tier label (same thresholds as ffprobe tiers)."""
    if number > 4400 or number < 100:
        return None
    for floor, label in ((1800, "2160p"), (900, "1080p"), (650, "720p"), (540, "576p"),
                         (380, "480p"), (300, "360p"), (200, "240p")):
        if number >= floor:
            return label
    return "144p"


def _quality_in(text: str) -> Optional[str]:
    """Resolution label mentioned in a name: 2160p/4K/UHD -> "2160p", 720P -> "720p", ..."""
    for m in _RES_RE.finditer(text):
        label = _resolution_label(int(m.group(1)))
        if label:
            return label
    if _4K_RE.search(text):
        return "2160p"
    return None


def _part_in(text: str) -> Optional[int]:
    """First cd1 / part 2 / pt1 / disc1 / disk 2 / dvd1 marker in release-tag text."""
    m = _TAIL_PART_RE.search(text)
    return int(m.group(1)) if m else None


def _fallback_title(text: str) -> str:
    """Title to use when everything was a tag ("RARBG 720p" -> "RARBG")."""
    cleaned = _strip_separators(_collapse_spaces(re.sub(r"\[[^\[\]]*\]", " ", text)))
    first = cleaned.split(" ")[0] if cleaned else ""
    return first or _collapse_spaces(text)


def _split_title_and_tail(text: str) -> Tuple[str, str, Optional[int], bool, bool]:
    """Split a cleaned name into (title text, tag tail, year, year_in_brackets, followed)."""
    strong_pos = _first_tag_pos(text, weak=False)
    year, y_start, y_end, in_brackets = _find_year(text, strong_pos)
    if year is not None:
        cut = y_start if strong_pos is None else min(y_start, strong_pos)
        tail = text[cut:y_start] + " " + text[y_end:]
        return text[:cut], tail, year, in_brackets, True
    cut = _first_tag_pos(text, weak=True)
    if cut is None:
        return text, "", None, False, False
    return text[:cut], text[cut:], None, False, True


# A year in parentheses right after a word: "Title (Year)". Scene releases never write the
# year that way; a person (or Plex Fixer) does.
_PERSON_YEAR_RE = re.compile(r"[^\s(\[{] \((?:1[89]|2[01])\d{2}\)")
_BRACKET_GROUP_RE = re.compile(r"\[[^\[\]]*\]|\([^()]*\)")


def parse_name(name: str, is_file: bool = False) -> ParsedName:
    """Parse a movie folder or file name into title, year, edition, quality, part.

    Examples:
      "Kung Fu Panda 3 (2016) 1080p"            -> "Kung Fu Panda 3", 2016, high
      "Fantastic Four 2015 1080p BluRay x264"   -> "Fantastic Four", 2015, medium
      "2018 Tomb Raider 1080p"                  -> "2018 Tomb Raider", None, low
      "Top Gun - Maverick - IMAX (2022) 2160p"  -> "Top Gun - Maverick", edition "IMAX"
      "Movie (2001) cd2.avi" (is_file=True)     -> part 2
      "Spartacus (1960) - dvd2.mkv" (is_file)   -> part 2
      "Batman Begins (2005) {imdb-tt0372784}"   -> "Batman Begins", imdb_id "tt0372784"
    Confidence: "high" = title + year in brackets, "medium" = title + bare year,
    "low" = no year. Never raises for any string.
    """
    raw = name or ""
    text = split_known_ext(raw)[0] if is_file else raw
    text = unicodedata.normalize("NFC", text)
    imdb_id, tmdb_id, id_tags, text = _take_id_tags(text)
    explicit, brace_tags, text = _take_braces(text)
    plain = _collapse_spaces(text)
    text = _collapse_spaces(_scene_to_spaces(text.replace("_", " ")))
    # Only scene-style names get new capitals. A name with "(Year)" and no scene dots or
    # underscores ("black-ish (2014)", "black-ish (2014) [1080p]") was named by a person or
    # by Plex Fixer: its letter case is kept.
    # Several release tags outside brackets after the year ("the matrix (1999) 1080p
    # bluray x264") mark a download name: that one still gets capitals.
    person_year = _PERSON_YEAR_RE.search(plain)
    keep_case = (text == plain and "_" not in plain and person_year is not None
                 and len(_STRONG_RE.findall(_BRACKET_GROUP_RE.sub(
                     " ", plain[person_year.end():]))) < 2)
    title_text, tail, year, in_brackets, followed = _split_title_and_tail(text)
    title, groups = _clean_title(title_text)
    title, title_editions, part = _strip_title_suffixes(title, followed)
    if not _has_word(title):
        title = _fallback_title(text)
    edition = explicit or (title_editions[0] if title_editions else None)
    edition = edition or _edition_in_tags(" | ".join(groups + [tail]))
    if part is None:
        part = _part_in(tail)
    if not keep_case:
        title = display_title(title)
    if year is not None and title:
        confidence = "high" if in_brackets else "medium"
    else:
        confidence = "low"
    tags = id_tags + brace_tags + [t for g in groups for t in _tokens(g)] + _tokens(tail)
    return ParsedName(
        raw=raw, title=title, norm_title=norm_title(title), year=year, edition=edition,
        quality=_quality_in(text), part=part, release_tags=_dedupe(tags), confidence=confidence,
        imdb_id=imdb_id, tmdb_id=tmdb_id)


def strip_part_marker(stem: str) -> Tuple[str, Optional[int]]:
    """Remove a trailing part marker from a file stem.

    "Movie (2001) cd2" -> ("Movie (2001)", 2); "Movie.Part.1" -> ("Movie", 1);
    "Spartacus (1960) - dvd2" -> ("Spartacus (1960)", 2); "Movie (2001) DVD5" has
    no marker (DVD5 is a disc format).
    Only a marker at the very END counts, so "HARRY POTTER ... PART1 2010" is
    untouched. Scanners can compare the remaining stems to group cd1/cd2 files.
    """
    m = _STEM_PART_RE.search(stem or "")
    if not m or not _has_word(stem[: m.start()]):
        return stem, None
    return stem[: m.start()], int(m.group(1))


# ---------------------------------------------------------------------------
# norm_title / display_title
# ---------------------------------------------------------------------------

_ROMAN = {
    "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8",
    "ix": "9", "x": "10", "xi": "11", "xii": "12", "xiii": "13", "xiv": "14", "xv": "15",
    "xvi": "16", "xvii": "17", "xviii": "18", "xix": "19", "xx": "20",
}
_SINGLE_LETTER_ROMAN = ("v", "x")
_APOSTROPHES_RE = re.compile(r"['‘’‛`´ʼ]")
_INITIALISM_LOWER_RE = re.compile(r"(?<![^\W_])(?:[^\W\d_]\.){2,}")
_LETTER_HYPHEN_RE = re.compile(r"(?<![\w])([b-hj-z])-(?=\w)")
_LEADING_LETTER_RE = re.compile(r"^([b-hj-z]) (?=\w)")


def _roman_to_digits(tokens: List[str]) -> List[str]:
    """Roman numerals ii..xx become digits; lone "v"/"x" only as the last word.

    So "rocky v" -> "rocky 5" and "saw x" -> "saw 10", but "batman v superman"
    and "godzilla x kong" keep their letter.
    """
    out = []
    last = len(tokens) - 1
    for i, tok in enumerate(tokens):
        if tok in _ROMAN and (tok not in _SINGLE_LETTER_ROMAN or i == last):
            out.append(_ROMAN[tok])
        else:
            out.append(tok)
    return out


def norm_title(title: str) -> str:
    """Matching key for a title: lower case, no accents/punctuation, roman numerals as digits.

    Steps: NFKD + drop accents, casefold, "&" -> "and", drop apostrophes,
    initialisms lose their dots ("R.I.P.D." -> "ripd"), other punctuation ->
    space, "part1" -> "part 1", roman numerals -> digits (see _roman_to_digits).

    X-Men joining rule: a single letter (other than "a" and "i", which are real
    words) is joined to the next word when (1) it is written with a hyphen
    anywhere ("X-Men" -> "xmen", "D-Day" -> "dday", "T-Rex" -> "trex"), or (2)
    it is the FIRST word of the title and followed by a space ("X Men 2" ->
    "xmen 2"). So "X-Men", "X Men" and "xmen" all give "xmen". A letter in the
    middle of a title is left alone ("Godzilla X Kong", "Batman v Superman"),
    which is the same on both sides of a comparison.
    """
    if not title:
        return ""
    text = unicodedata.normalize("NFKD", title)
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    text = text.replace("&", " and ")
    text = _APOSTROPHES_RE.sub("", text)
    text = _INITIALISM_LOWER_RE.sub(lambda m: m.group(0).replace(".", ""), text)
    text = _LETTER_HYPHEN_RE.sub(r"\1", text)
    text = _collapse_spaces(re.sub(r"[\W_]+", " ", text))
    text = _LEADING_LETTER_RE.sub(r"\1", text)
    text = re.sub(r"\bpart(\d+)\b", r"part \1", text)
    return " ".join(_roman_to_digits(text.split()))


_SMALL_WORDS = {
    "a", "an", "and", "as", "at", "but", "by", "for", "from", "in", "into", "nor", "of",
    "on", "or", "the", "to", "vs", "via", "with",
}
_ROMAN_DISPLAY = set(_ROMAN) | {"i"}


def _case_piece(piece: str, allow_small: bool) -> str:
    """Case one hyphen-separated piece of a word."""
    low = piece.lower()
    core = low.strip("()[]{}'\".,:;!?")
    if not core:
        return piece
    if core in _ROMAN_DISPLAY:
        return piece.upper()
    if allow_small and core in _SMALL_WORDS:
        return low
    if len(core) <= 3 and re.fullmatch(r"[a-z]*\d[a-z\d]*", core):
        return piece.upper()  # "3d" -> "3D", "x2" -> "X2", "f9" -> "F9"
    m = re.search(r"[^\W\d_]", low)
    if not m:
        return low
    return low[: m.start()] + low[m.start()].upper() + low[m.start() + 1:]


def _case_word(word: str, first: bool) -> str:
    """Case one word: initialisms upper, small words lower (not first), else Capitalised."""
    if re.fullmatch(r"(?:[A-Za-z]\.){2,}[A-Za-z]?\.?", word):
        return word.upper()
    pieces = word.split("-")
    return "-".join(_case_piece(p, allow_small=(not first and i == 0))
                    for i, p in enumerate(pieces))


def _nice_case(title: str) -> str:
    """Title-case an all-lower or all-upper title, keeping small words lower."""
    words = title.split(" ")
    out = []
    first = True
    for word in words:
        if not word:
            out.append(word)
            continue
        out.append(_case_word(word, first))
        first = word in ("-", "–", "—") or word.endswith(":")
    return " ".join(out)


def display_title(title: str) -> str:
    """Nice casing for all-lower or all-upper scene titles; anything else is unchanged.

    "the sisterhood of the traveling pants 2" -> "The Sisterhood of the Traveling Pants 2"
    "HARRY POTTER COMPLETE SAGA" -> "Harry Potter Complete Saga"
    Short all-caps titles are probably acronyms and are left alone ("IF", "RV",
    "M3GAN", "RED 2"): an all-upper title is only changed when it has at least
    two words of three or more letters. Calling it twice gives the same result.
    """
    if not title:
        return title
    letters = [c for c in title if c.isalpha()]
    if not letters:
        return title
    if all(c.islower() for c in letters):
        return _nice_case(title)
    if all(c.isupper() for c in letters):
        long_words = [w for w in re.findall(r"[^\W\d_]+", title) if len(w) >= 3]
        if len(long_words) >= 2:
            return _nice_case(title)
    return title


# ---------------------------------------------------------------------------
# sanitize_component
# ---------------------------------------------------------------------------

_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {
    f"LPT{i}" for i in range(1, 10)}
MAX_COMPONENT_CHARS = 150
MAX_COMPONENT_BYTES = 240  # macOS allows 255 UTF-8 bytes per name; keep a margin


def _truncate(name: str) -> str:
    """Cut a name to MAX_COMPONENT_CHARS / MAX_COMPONENT_BYTES, keeping a known extension."""
    stem, ext = os.path.splitext(name)
    if ext.lower() not in (_KNOWN_EXTS | PARTIAL_EXTS | {".txt"}) or not stem:
        stem, ext = name, ""
    while stem and (len(stem) + len(ext) > MAX_COMPONENT_CHARS
                    or len((stem + ext).encode("utf-8")) > MAX_COMPONENT_BYTES):
        stem = stem[:-1]
    return stem.rstrip(" .") + ext


def _fix_reserved(name: str) -> str:
    """Add "_" to Windows reserved names: "CON" -> "CON_", "nul.txt" -> "nul_.txt"."""
    base, dot, rest = name.partition(".")
    if base.strip().upper() in _RESERVED_NAMES:
        return base.rstrip() + "_" + dot + rest
    return name


def sanitize_component(name: str) -> str:
    """Make one Windows/SMB-safe path component (a folder or file name).

    ": " -> " - ", other ":" -> "-", "/" and "\\" -> "-", '"' -> "'", drop
    ?*<>| and control characters, collapse spaces, strip spaces and dots from
    both ends (a leading dot would hide the folder on a Mac), max 150
    characters / 240 UTF-8 bytes (a known extension is kept), reserved Windows
    names get "_" ("CON" -> "CON_"). Text is NFC-normalised. Never returns "".
    """
    text = clean_component_text(name)
    text = _truncate(text).strip(" .")
    text = _fix_reserved(text)
    return text or "Untitled"


def clean_component_text(name: Optional[str], strip: bool = True) -> str:
    """sanitize_component without the length limit and the reserved-name fix."""
    text = unicodedata.normalize("NFC", name or "")
    text = re.sub(r"[\x00-\x1f\x7f]", "", text)
    text = re.sub(r"\s*:\s+", " - ", text).replace(":", "-")
    text = re.sub(r"[/\\]", "-", text).replace('"', "'")
    text = re.sub(r"[?*<>|]", "", text)
    text = _collapse_spaces(text)
    return text.strip(" .") if strip else text


def component_fits(name: str, reserve: int = 0) -> bool:
    """Is `name` short enough that sanitize_component never cuts it?

    `reserve` keeps that many characters (and bytes) spare for a longer
    sibling name, such as a subtitle's ".en.forced.srt" next to ".mkv".
    """
    text = clean_component_text(name)
    return (len(text) + reserve <= MAX_COMPONENT_CHARS
            and len(text.encode("utf-8")) + reserve <= MAX_COMPONENT_BYTES)


def cut_text(text: str, max_chars: int, max_bytes: int) -> str:
    """`text` cut at the end to at most max_chars characters and max_bytes UTF-8 bytes."""
    if max_chars <= 0 or max_bytes <= 0:
        return ""
    text = text[:max_chars]
    while text and len(text.encode("utf-8")) > max_bytes:
        text = text[:-1]
    return text.rstrip(" .-")


def fit_component(head: str, tail: str, reserve: int = 0) -> str:
    """sanitize_component(head + tail), but when that is too long only `head` is cut.

    `tail` (an extension, a clash number such as " (2)", a language code ...)
    always survives whole, so two names that differ only in the tail never
    turn into the same name.
    """
    if component_fits(head + tail, reserve):
        return sanitize_component(head + tail)
    clean_head = clean_component_text(head)
    clean_tail = clean_component_text(tail, strip=False).rstrip(" .")
    room_chars = MAX_COMPONENT_CHARS - reserve - len(clean_tail)
    room_bytes = MAX_COMPONENT_BYTES - reserve - len(clean_tail.encode("utf-8"))
    short = cut_text(clean_head, room_chars, room_bytes) or cut_text("Untitled", room_chars,
                                                                     room_bytes)
    return sanitize_component(short + clean_tail)


# ---------------------------------------------------------------------------
# title_similarity
# ---------------------------------------------------------------------------

_SIM_STOPWORDS = {"the", "a", "an", "and", "of"}
NUMBER_MISMATCH_FACTOR = 0.6


def _sim_tokens(norm: str) -> List[str]:
    """Words that matter for similarity: no articles, and a lone "1" is ignored."""
    words = norm.split()
    kept = [w for w in words if w not in _SIM_STOPWORDS and w != "1"]
    return kept or words


def title_similarity(a_norm: str, b_norm: str) -> float:
    """Similarity of two norm_title() keys, 0..1 (1 = same).

    0.5 * difflib ratio + 0.3 * overlap (shared words / words in the shorter
    title) + 0.2 * Jaccard, computed without articles. Different numbers
    ("kung fu panda" vs "kung fu panda 2") multiply the score by 0.6; a "1" is
    treated as no number, so "iron man 1" vs "iron man" scores 1.0. Symmetric.
    """
    a, b = (a_norm or "").strip(), (b_norm or "").strip()
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    ta, tb = _sim_tokens(a), _sim_tokens(b)
    sa, sb = sorted((" ".join(ta), " ".join(tb)))
    ratio = difflib.SequenceMatcher(None, sa, sb, autojunk=False).ratio()
    set_a, set_b = set(ta), set(tb)
    shared = len(set_a & set_b)
    overlap = shared / min(len(set_a), len(set_b))
    jaccard = shared / len(set_a | set_b)
    score = 0.5 * ratio + 0.3 * overlap + 0.2 * jaccard
    numbers_a = {t for t in ta if t.isdigit()}
    numbers_b = {t for t in tb if t.isdigit()}
    if numbers_a != numbers_b:
        score *= NUMBER_MISMATCH_FACTOR
    return round(max(0.0, min(1.0, score)), 4)


# ---------------------------------------------------------------------------
# File classification
# ---------------------------------------------------------------------------

_SYSTEM_NAMES = {".ds_store", "thumbs.db", "ehthumbs.db", "desktop.ini", ".localized"}
_JUNK_EXTS = {".url", ".website", ".lnk", ".exe", ".scr"}
_TEXT_EXTS = {".txt", ".html", ".htm"}
_EXTRAS_DIRS = {
    "extras": "other", "extra": "other", "featurettes": "featurette", "featurette": "featurette",
    "behindthescenes": "behindthescenes", "deletedscenes": "deleted", "deleted": "deleted",
    "interviews": "interview", "interview": "interview", "scenes": "scene", "scene": "scene",
    "shorts": "short", "short": "short", "trailers": "trailer", "trailer": "trailer",
    "other": "other", "others": "other", "specials": "other", "special": "other",
}
_EXTRA_SUFFIX_RE = re.compile(
    r"-(trailer|featurette|behindthescenes|deleted|interview|scene|short|other)$", re.IGNORECASE)
_SAMPLE_TOKEN_RE = re.compile(r"(?:^|[^a-z0-9])samples?(?:$|[^a-z0-9])", re.IGNORECASE)
_SAMPLE_DIR_RE = re.compile(r"(?:^|[\s._\-])samples?$", re.IGNORECASE)
_AD_VIDEO_RE = re.compile(r"^(?:www\.|rarbg|etrg|yts|yify|torrent)|\.(?:com|net|org|to)$",
                          re.IGNORECASE)
AD_VIDEO_MAX_BYTES = 50 * 1024 * 1024
_JUNK_IMAGE_RE = re.compile(r"^(?:www\.|yts|yify|rarbg)|official site|torrent", re.IGNORECASE)
_JUNK_TEXT_RE = re.compile(
    r"^www\.|yts|yify|rarbg|torrent|\(tor\)|proxies|downloaded from|official site"
    r"|upcoming releases|^encoded by|ahashare"
    r"|\.(?:com|net|org|to|cc|mx|am|ag|lt|bz|io|xyz|ws)(?![a-z0-9])",
    re.IGNORECASE)


def extras_dir_type(dirname: Optional[str]) -> Optional[str]:
    """Plex extra type for an extras folder name ("Behind The Scenes" -> "behindthescenes").

    Extras/Other/Specials -> "other". Returns None for any other folder name.
    """
    key = re.sub(r"[\s_\-.]+", "", (dirname or "")).lower()
    return _EXTRAS_DIRS.get(key)


def is_sample_dir(dirname: Optional[str]) -> bool:
    """True for "Sample", "Samples", "Info-Samples" and similar folder names."""
    return bool(dirname) and bool(_SAMPLE_DIR_RE.search(dirname.strip()))


def _dir_context(in_extras_dir: Optional[str]) -> Tuple[bool, Optional[str]]:
    """(is in a sample dir, extras type) for the folder(s) a file lives in.

    `in_extras_dir` may be one folder name or a relative path; the innermost
    recognised folder wins.
    """
    parts = [p for p in re.split(r"[/\\]", in_extras_dir or "") if p]
    for part in reversed(parts):
        if is_sample_dir(part):
            return True, None
        extra = extras_dir_type(part)
        if extra:
            return False, extra
    return False, None


def _is_system(base: str) -> bool:
    """macOS/Windows housekeeping files (.DS_Store, ._*, Thumbs.db, Icon\\r ...)."""
    return base.lower() in _SYSTEM_NAMES or base.startswith("._") or base == "Icon\r"


def _classify_video(stem: str, size: int, in_sample_dir: bool, extra_dir: Optional[str],
                    sample_max: int) -> Tuple[str, Optional[str]]:
    """Kind of a video file: junk promo, sample, extra or a main video."""
    if _AD_VIDEO_RE.search(stem) and 0 <= size < AD_VIDEO_MAX_BYTES:
        return Kind.JUNK, None
    if in_sample_dir:
        return Kind.SAMPLE, None
    if _SAMPLE_TOKEN_RE.search(stem) and not size > sample_max:
        return Kind.SAMPLE, None
    if extra_dir:
        return Kind.EXTRA, extra_dir
    m = _EXTRA_SUFFIX_RE.search(stem)
    if m:
        return Kind.EXTRA, m.group(1).lower()
    return Kind.VIDEO, None


def classify_file(name: str, size: int, in_extras_dir: Optional[str] = None,
                  sample_max_bytes: Optional[int] = None) -> Tuple[str, Optional[str]]:
    """Classify a file by its name. Returns (models.Kind value, extra_type or None).

    Order: SYSTEM -> PARTIAL -> JUNK -> by extension. Notes:
    - A sample is a video whose name has the word "sample" (Movie-sample.mkv,
      x.sample.mp4, "[sample]", Sample.avi) or that lives in a Sample(s) folder.
      A file named "sample" but bigger than sample_max_bytes (default: Settings
      sample_max_bytes, 400 MB) is treated as a real video.
    - Extras folders (Extras, Featurettes, Behind The Scenes, Deleted Scenes,
      Interviews, Scenes, Shorts, Trailers, Other, Specials) only change VIDEO
      files into EXTRA; other files there keep their own kind (the torrent
      .txt files in real "Other" folders stay JUNK).
    - Tiny promo videos from release sites (ETRG.mp4, RARBG.com.mp4, under
      50 MB) are JUNK, so they are not mistaken for a movie.
    - .txt files are JUNK when they are site adverts (YTS, RARBG, "Torrent
      downloaded from", "*.com.txt", "(TOR)" ...), otherwise OTHER.
    """
    base = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    if _is_system(base):
        return Kind.SYSTEM, None
    stem, ext = os.path.splitext(base)
    ext = ext.lower()
    if not ext and base.lower() in (_KNOWN_EXTS | PARTIAL_EXTS):
        stem, ext = "", base.lower()  # a name that is only an extension, e.g. ".srt"
    if ext in PARTIAL_EXTS:
        return Kind.PARTIAL, None
    low = base.lower()
    if ext in _JUNK_EXTS or low.startswith("torrent downloaded from"):
        return Kind.JUNK, None
    if ext in VIDEO_EXTS:
        sample_max = Settings().sample_max_bytes if sample_max_bytes is None else sample_max_bytes
        in_sample_dir, extra_dir = _dir_context(in_extras_dir)
        return _classify_video(stem, size, in_sample_dir, extra_dir, sample_max)
    if ext in SUBTITLE_EXTS:
        return Kind.SUBTITLE, None
    if ext in IMAGE_EXTS:
        if art_type(base) is None and _JUNK_IMAGE_RE.search(stem):
            return Kind.JUNK, None
        return Kind.ARTWORK, None
    if ext in NFO_EXTS:
        return Kind.NFO, None
    if ext in ARCHIVE_EXTS:
        return Kind.ARCHIVE, None
    if ext in _TEXT_EXTS and _JUNK_TEXT_RE.search(stem):
        return Kind.JUNK, None
    return Kind.OTHER, None


# ---------------------------------------------------------------------------
# art_type
# ---------------------------------------------------------------------------

_ART_EXACT = {
    "poster": "poster", "folder": "poster", "cover": "poster", "default": "poster",
    "movie": "poster",
    "fanart": "fanart", "background": "fanart", "backdrop": "fanart", "art": "fanart",
    "banner": "banner", "clearart": "clearart", "clearlogo": "clearlogo", "logo": "clearlogo",
    "discart": "discart", "disc": "discart", "cdart": "discart", "landscape": "landscape",
    "keyart": "keyart", "thumb": "thumb",
}
_ART_SUFFIX = {
    "poster": "poster", "cover": "poster", "fanart": "fanart", "background": "fanart",
    "backdrop": "fanart", "banner": "banner", "clearart": "clearart", "clearlogo": "clearlogo",
    "logo": "clearlogo", "discart": "discart", "disc": "discart", "cdart": "discart",
    "landscape": "landscape", "keyart": "keyart", "thumb": "thumb",
}
_NUMBERED_ART = ("fanart", "backdrop", "background")
_SET_ART = ("movieset-poster", "movieset-fanart")


def _art_word(word: str, table: dict) -> Optional[str]:
    """Look up an art word, allowing a number after fanart/backdrop ("fanart1")."""
    if word in table:
        return table[word]
    m = re.fullmatch(r"([a-z]+)\d+", word)
    if m and m.group(1) in _NUMBERED_ART:
        return table.get(m.group(1))
    return None


def art_type(name: str) -> Optional[str]:
    """Artwork type from an image file name, or None for an unknown image.

    Plain names: poster/folder/cover/default/movie -> "poster";
    fanart/background/backdrop/art -> "fanart"; banner; clearart;
    clearlogo/logo -> "clearlogo"; discart/disc/cdart -> "discart"; landscape;
    keyart; thumb; movieset-poster / movieset-fanart (collection art).
    TMM/Kodi names "<video stem>-poster.jpg" use the word after the last dash.
    Case does not matter. Non-image files -> None.
    """
    base = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    stem, ext = os.path.splitext(base)
    if ext.lower() not in IMAGE_EXTS:
        return None
    key = stem.strip().lower()
    if key in _SET_ART:
        return key
    found = _art_word(key, _ART_EXACT)
    if found:
        return found
    m = re.search(r"-\s*([a-z0-9]+)$", key)
    if m and _has_word(key[: m.start()]):
        return _art_word(m.group(1), _ART_SUFFIX)
    return None


# ---------------------------------------------------------------------------
# subtitle_info
# ---------------------------------------------------------------------------

_LANGUAGES = {
    "en": ("eng", "english"),
    "es": ("spa", "spanish", "espanol", "castellano"),
    "fr": ("fre", "fra", "french", "francais"),
    "de": ("ger", "deu", "german", "deutsch"),
    "it": ("ita", "italian", "italiano"),
    "pt": ("por", "portuguese", "portugues", "brazilian"),
    "nl": ("dut", "nld", "dutch", "nederlands", "flemish"),
    "sv": ("swe", "swedish", "svenska"),
    "da": ("dan", "danish", "dansk"),
    "no": ("nor", "norwegian", "norsk"),
    "nb": ("nob", "bokmal"),
    "nn": ("nno", "nynorsk"),
    "fi": ("fin", "finnish", "suomi"),
    "pl": ("pol", "polish", "polski"),
    "ru": ("rus", "russian"),
    "uk": ("ukr", "ukrainian"),
    "zh": ("chi", "zho", "chs", "cht", "chinese", "mandarin", "cantonese"),
    "ja": ("jpn", "japanese"),
    "ko": ("kor", "korean"),
    "ar": ("ara", "arabic"),
    "he": ("heb", "hebrew"),
    "el": ("gre", "ell", "greek"),
    "tr": ("tur", "turkish"),
    "cs": ("cze", "ces", "czech"),
    "sk": ("slo", "slk", "slovak"),
    "sl": ("slv", "slovenian", "slovene"),
    "hu": ("hun", "hungarian"),
    "ro": ("rum", "ron", "romanian"),
    "bg": ("bul", "bulgarian"),
    "hr": ("hrv", "croatian"),
    "sr": ("srp", "serbian"),
    "bs": ("bos", "bosnian"),
    "mk": ("mac", "mkd", "macedonian"),
    "sq": ("alb", "sqi", "albanian"),
    "et": ("est", "estonian"),
    "lv": ("lav", "latvian"),
    "lt": ("lit", "lithuanian"),
    "is": ("ice", "isl", "icelandic"),
    "th": ("tha", "thai"),
    "vi": ("vie", "vietnamese"),
    "id": ("ind", "indonesian"),
    "ms": ("may", "msa", "malay"),
    "hi": ("hin", "hindi"),
    "ta": ("tam", "tamil"),
    "te": ("tel", "telugu"),
    "bn": ("ben", "bengali"),
    "ur": ("urd", "urdu"),
    "fa": ("per", "fas", "persian", "farsi"),
    "ca": ("cat", "catalan"),
    "eu": ("baq", "eus", "basque"),
    "gl": ("glg", "galician"),
    "tl": ("tgl", "tagalog"),
    "cy": ("wel", "cym", "welsh"),
    "ga": ("gle", "irish"),
    "af": ("afr", "afrikaans"),
}
# "hi" on its own means "hearing impaired" in subtitle names (Movie.eng.HI.srt),
# never Hindi; Hindi is recognised from "hin"/"hindi".
_LANG_LOOKUP = {code: code for code in _LANGUAGES if code != "hi"}
_LANG_LOOKUP.update({alias: code for code, aliases in _LANGUAGES.items() for alias in aliases})
_LANG_LOOKUP.update({"fil": "fil", "filipino": "fil", "jp": "ja", "cz": "cs", "dk": "da",
                     "gr": "el"})
_SUB_FLAGS = {"forced": "forced", "foreign": "forced", "sdh": "sdh", "hi": "sdh", "hoh": "sdh",
              "cc": "cc"}
_SUB_SKIP = {"default", "full", "normal"}
_FLAG_ORDER = ("forced", "sdh", "cc")


def _lang_code(token: str) -> Optional[str]:
    """ISO 639-1 code for a language token ("eng", "English", "pt-BR"), else None."""
    key = unicodedata.normalize("NFKD", token)
    key = "".join(c for c in key if not unicodedata.combining(c)).lower().strip()
    if key in _LANG_LOOKUP:
        return _LANG_LOOKUP[key]
    m = re.fullmatch(r"([a-z]{2,3})[-_][a-z]{2,4}", key)
    if m and m.group(1) in _LANG_LOOKUP:
        return _LANG_LOOKUP[m.group(1)]
    return None


def subtitle_is_default(name: str) -> bool:
    """True when the language/flag words at the end of a subtitle name include "default"
    ("Movie.default.en.srt", "Movie.en.default.forced.srt"): Jellyfin and Emby play that
    subtitle by default. A title word ("Default (2014).en.srt") does not count."""
    base = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    stem = os.path.splitext(base)[0] if os.path.splitext(base)[1] else base
    tokens = stem.split(".")
    for idx in range(len(tokens) - 1, 0, -1):
        word = tokens[idx].strip().lower()
        if word == "default":
            return True
        if word in _SUB_FLAGS or word in _SUB_SKIP or _lang_code(word):
            continue
        break
    return False


def subtitle_info(name: str) -> Tuple[Optional[str], List[str]]:
    """Language and flags from a subtitle file name.

    "Movie.en.srt" -> ("en", []); "Movie.eng.forced.srt" -> ("en", ["forced"]);
    "Movie.English.srt" -> ("en", []); "Movie.en.sdh.srt" -> ("en", ["sdh"]);
    "Denmark (SDH).dan.HI.srt" -> ("da", ["sdh"]).
    Languages are returned as ISO 639-1 codes where one exists, so "eng" and
    "en" compare equal. "HI"/"HoH" (hearing impaired) are reported as "sdh";
    "HI" counts as that flag only right after a language word ("eng.HI"),
    otherwise ".hi." is Hindi, so names written as <name>.hi.srt read back.
    Dot-separated words are read from the end and reading stops at the first
    word that is neither a language nor a flag, so "Movie.2010.1080p.srt"
    gives (None, []). Flags are returned in the order forced, sdh, cc.
    """
    base = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    stem = os.path.splitext(base)[0] if os.path.splitext(base)[1] else base
    flags = set()
    for m in re.finditer(r"[\(\[]\s*(sdh|forced|cc|hi|hoh)\s*[\)\]]", stem, re.IGNORECASE):
        flags.add(_SUB_FLAGS[m.group(1).lower()])
    lang = None
    tokens = stem.split(".")
    for idx in range(len(tokens) - 1, -1, -1):
        word = tokens[idx].strip().lower()
        if word == "hi" and lang is None and not (idx > 0 and _lang_code(tokens[idx - 1])):
            lang = "hi"  # "Movie.hi.srt" is Hindi; "Movie.eng.HI.srt" is hearing impaired
            continue
        if word in _SUB_FLAGS:
            flags.add(_SUB_FLAGS[word])
            continue
        if word in _SUB_SKIP:
            continue
        code = _lang_code(word) if lang is None else None
        if code is None:
            break
        lang = code
    return lang, [f for f in _FLAG_ORDER if f in flags]
