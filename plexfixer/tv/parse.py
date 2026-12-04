"""TV name parsing: episode markers, season folders, show folders (pure functions).

Nothing here looks at the file system, so the same name always gives the same
answer. Built from Plex's article "Naming and organizing your TV show files":

- season-based:  ShowName (Year) - s02e17 - Optional_Info.ext
- multi-episode: ShowName (Year) - s02e18-e19 - Optional_Info.ext
- date-based:    ShowName (Year) - 2011-11-15 - Optional_Info.ext (YYYY-MM-DD or
                 DD-MM-YYYY, separated by dashes, dots or spaces)
- specials:      season 00, in a "Season 00" or "Specials" folder
- split files:   ShowName - s02e17 - pt1.ext (cdX, discX, diskX, dvdX, partX, ptX)
- info Plex should ignore goes in [brackets]; show ids {tvdb-123} go on the folder.

Markers understood in file names (first one found wins, in this order):
S01E02 / s1e2 / S01 E02 / S01.E02 / S01Ep02, with more episodes as S01E01E02,
S01E01-E02, S01E01-02 or S01E01-S01E02; "Season 1 Episode 2"; 1x02 (1x02-03);
dates 2024.03.15 / 2024-03-15 / 15-03-2024; and, only inside a known season, a
lone "Episode 02" / "Ep 2" / "E02" (or a leading "02 - Title", marked unsure).
"""
from __future__ import annotations

import datetime
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .. import names

_L = r"(?<![A-Za-z0-9])"
_SEP = r"[\s._\-]*"
_MAX_MULTI = 40                     # a multi-episode file covers at most this many episodes

_SXXEXX_RE = re.compile(_L + r"s(\d{1,4})" + _SEP + r"e(?:p(?:isode)?)?[\s._\-]*(\d{1,4})(?![0-9])",
                        re.IGNORECASE)
_CONT_E_RE = re.compile(r"[\s._]*-?[\s._]*(?:s(\d{1,4})[\s._\-]*)?e(?:p)?[\s._]*(\d{1,4})(?![0-9])",
                        re.IGNORECASE)
_CONT_DASH_RE = re.compile(r"-(\d{1,4})(?![0-9A-Za-z])")
_WORDS_RE = re.compile(_L + r"season" + _SEP + r"(\d{1,4})[\s._\-,]*(?:episode|ep)" + _SEP +
                       r"(\d{1,4})(?![0-9])", re.IGNORECASE)
_NX_RE = re.compile(_L + r"(\d{1,2})x(\d{2,3})(?![0-9])(?![A-WYZa-wyz])", re.IGNORECASE)
_NX_CONT_RE = re.compile(r"(?:-(?:\d{1,2}x)?|x)(\d{2,3})(?![0-9A-Za-z])", re.IGNORECASE)
_YMD_RE = re.compile(r"(?<![0-9])((?:19|20)\d{2})([.\-_ ])(\d{2})\2(\d{2})(?![0-9])")
_DMY_RE = re.compile(r"(?<![0-9])(\d{2})([.\-_ ])(\d{2})\2((?:19|20)\d{2})(?![0-9])")
_EP_ONLY_RE = re.compile(_L + r"(?:(?:episode|ep)[\s._\-]*|e)(\d{1,4})(?![0-9])", re.IGNORECASE)
_BARE_RE = re.compile(r"^(\d{1,2})(?=$|[\s._\-])")

_PART_ONLY_RE = re.compile(r"^(?:cd|disc|disk|dvd|part|pt)[._]?(\d{1,2})$", re.IGNORECASE)
_PART_TAIL_RE = re.compile(r"\s+-\s+(?:cd|disc|disk|dvd|part|pt)[._]?(\d{1,2})$", re.IGNORECASE)
_COLLISION_ONLY_RE = re.compile(r"^\((\d{1,3})\)$")
_IDS_RE = re.compile(r"\{\s*(tvdb|tmdb|imdb)\s*-\s*([A-Za-z0-9]+)\s*\}", re.IGNORECASE)
_BRACES_RE = re.compile(r"\{[^{}]*\}")
_BRACKETS_RE = re.compile(r"\[[^\[\]]*\]")
_YEAR_BRACKET_RE = re.compile(r"^\[\s*(?:19|20)\d{2}\s*\]$")
OWN_TAGS = ("4K HDR", "4K", "1080p HDR", "1080p", "720p", "SD")
_OWN_TAG_RE = re.compile(r"\[(" + "|".join(re.escape(t) for t in OWN_TAGS) + r")\]", re.IGNORECASE)
_DASHES = " \t.-_–—,"
# The text after an episode marker in the tidy form: " - Title".
_TIDY_TITLE_START_RE = re.compile(r"^ - [^\s_]")
# "S.W.A.T." / "M.D." at the end of a name: its last dot belongs to the name.
_INITIALISM_END_RE = re.compile(r"(?<![A-Za-z0-9])(?:[A-Za-z]\.){2,}$")
# "S.W.A.T" (an initialism without its last dot) as a word of its own.
_OPEN_INITIALISM_RE = re.compile(r"(?<![A-Za-z0-9.])(?:[A-Za-z]\.){2,}[A-Za-z](?![A-Za-z0-9.])")

_SEASON_WORDS = r"(?:season|series|saison|staffel|temporada|stagione|seizoen|sezon|sezona)"
_SEASON_DIR_RE = re.compile(r"^" + _SEASON_WORDS + r"[\s._\-]*(\d{1,4})(?![0-9])(?:[^A-Za-z0-9].*)?$",
                            re.IGNORECASE)
_S_DIR_RE = re.compile(r"^s(\d{1,4})$", re.IGNORECASE)
_SPECIALS_DIR_RE = re.compile(r"^(?:season[\s._\-]*)?specials?$", re.IGNORECASE)
_SUBS_DIR_RE = re.compile(r"^(?:subs?|subtitles?|subtitulos|untertitel)$", re.IGNORECASE)
_PACK_RE = re.compile(
    _L + r"(?:s(\d{1,3})(?:" + _SEP + r"-" + _SEP + r"s?(\d{1,3}))?(?:e\d{1,4})?"
    r"|" + _SEASON_WORDS + r"[\s._\-]*(\d{1,3})(?:[\s._\-]*(?:-|to|&)[\s._\-]*(\d{1,3}))?"
    r"|complete(?:[\s._\-]+(?:series|seasons?|collection|show))?)(?![A-Za-z0-9])",
    re.IGNORECASE)


@dataclass
class Marker:
    """Where the episode marker sits in a name and what it says."""

    form: str                       # "sxxexx" | "words" | "nxnn" | "date" | "episode" | "bare"
    start: int
    end: int
    season: Optional[int] = None    # None when the name has no season (date / episode / bare)
    episodes: List[int] = field(default_factory=list)   # [] for date-based
    air_date: Optional[str] = None  # "2024-03-15"


@dataclass
class EpisodeName:
    """What a video (or subtitle) file name says about its episode."""

    raw: str
    marker: Optional[Marker] = None
    show_title: Optional[str] = None   # text before the marker, cleaned ("Breaking Bad")
    show_year: Optional[int] = None
    show_ids: Dict[str, str] = field(default_factory=dict)
    title: Optional[str] = None        # episode title after the marker, cleaned
    part: Optional[int] = None         # pt1 / cd2 ... split episode
    own_tag: Optional[str] = None      # "[1080p]" tag Plex Fixer wrote before
    quality: Optional[str] = None      # "1080p" etc. read from the name (untrusted)
    alt_show_title: Optional[str] = None   # the show name WITH a leading "03 - " kept

    # Flat views for other modules (plexfixer.split reads these by name).
    @property
    def season(self) -> Optional[int]:
        return self.marker.season if self.marker else None

    @property
    def episodes(self) -> List[int]:
        return list(self.marker.episodes) if self.marker else []

    @property
    def air_date(self) -> Optional[str]:
        return self.marker.air_date if self.marker else None

    @property
    def date(self) -> Optional[str]:
        return self.air_date

    @property
    def show(self) -> str:
        return self.show_title or ""


@dataclass
class ShowFolder:
    """What a show (or season pack) folder name says."""

    raw: str
    title: str
    year: Optional[int] = None
    ids: Dict[str, str] = field(default_factory=dict)
    season: Optional[int] = None       # "Show.S02.1080p" -> 2 (a single season pack)
    is_pack: bool = False              # the name carries a season / "complete" marker


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def despace(text: str) -> str:
    """Scene style "Breaking.Bad" / "breaking_bad" -> "Breaking Bad" (initialisms kept).

    An initialism whose last dot is missing ("S.W.A.T (2017)", written by older
    versions) is kept as it is, never split into "S.W.A. T".
    """
    t = _collapse((text or "").replace("_", " "))
    if "." in t and t.count(" ") < t.count("."):
        t = _OPEN_INITIALISM_RE.sub(
            lambda m: m.group(0).replace(".", names._KEEP_DOT), t)  # noqa: SLF001
        protected = names._protect_dots(t)   # noqa: SLF001 - shared, frozen helper
        t = protected.replace(".", " ").replace(names._KEEP_DOT, ".")  # noqa: SLF001
    return _collapse(t)


def _strip_ends(text: str) -> str:
    """text without separators at either end, but a dot that ends an initialism stays
    ("S.W.A.T. - " -> "S.W.A.T.", "House M.D." -> "House M.D.")."""
    lead = text.lstrip(_DASHES)
    out = lead.rstrip(_DASHES)
    if out and lead[len(out): len(out) + 1] == "." and _INITIALISM_END_RE.search(out + "."):
        out += "."
    return out


def _valid_date(y: int, m: int, d: int) -> Optional[str]:
    try:
        return datetime.date(y, m, d).isoformat()
    except ValueError:
        return None


def season_folder_number(name: str) -> Optional[int]:
    """Season number of a season folder ("Season 1", "S01", "Series 2", "Specials" -> 0)."""
    text = unicodedata.normalize("NFC", (name or "").strip())
    if _SPECIALS_DIR_RE.match(text):
        return 0
    m = _SEASON_DIR_RE.match(text) or _S_DIR_RE.match(text)
    return int(m.group(1)) if m else None


def is_subs_folder(name: str) -> bool:
    return bool(_SUBS_DIR_RE.match((name or "").strip()))


def take_ids(text: str) -> Tuple[Dict[str, str], str]:
    """Plex id tags {tvdb-123} {tmdb-1} {imdb-tt1}: (ids, text without any {...})."""
    ids: Dict[str, str] = {}
    for m in _IDS_RE.finditer(text or ""):
        ids.setdefault(m.group(1).lower(), m.group(2))
    return ids, _BRACES_RE.sub(" ", text or "")


def _drop_brackets(text: str) -> str:
    """Remove [...] groups except a lone "[2005]" year."""
    return _BRACKETS_RE.sub(lambda m: m.group(0) if _YEAR_BRACKET_RE.match(m.group(0)) else " ", text)


def clean_show_text(text: str, before_marker: bool = False
                    ) -> Tuple[str, Optional[int], Dict[str, str]]:
    """(title, year, ids) from the text that names a show ("Doctor.Who.2005", "Bluey (2018)").

    before_marker: text cut from a file name just before its episode marker. A dot that
    touches the marker there ("Agents.of.S.H.I.E.L.D.S01E01") separates the words; a
    dot that ends an initialism anywhere else is part of the name ("S.W.A.T. (2017)").
    """
    ids, t = take_ids(unicodedata.normalize("NFC", text or ""))
    touching = before_marker and t.endswith(".") and not t.endswith("..")
    t = _strip_ends(despace(_drop_brackets(t)))
    if not t:
        return "", None, ids
    parsed = names.parse_name(t)
    title = _strip_ends(_collapse(parsed.title))
    if touching and parsed.year is None:
        title = title.rstrip(".")
    if not title or not any(c.isalnum() for c in title):
        return "", None, ids
    return title, parsed.year, ids


# ---------------------------------------------------------------------------
# episode markers
# ---------------------------------------------------------------------------

def _extend(first: int, more: List[int]) -> List[int]:
    """[first, ...more] as a sorted, gap-free list when the numbers go up sensibly."""
    nums = [first] + more
    last = max(nums)
    if last - first > _MAX_MULTI:
        return [first]
    return list(range(first, last + 1))


def _sxxexx(text: str) -> Optional[Marker]:
    m = _SXXEXX_RE.search(text)
    if not m:
        return None
    season, first = int(m.group(1)), int(m.group(2))
    more: List[int] = []
    pos = m.end()
    prev = first
    while True:
        c = _CONT_E_RE.match(text, pos)
        if c and (c.group(1) is None or int(c.group(1)) == season) and prev < int(c.group(2)) <= prev + _MAX_MULTI:
            prev = int(c.group(2))
            more.append(prev)
            pos = c.end()
            continue
        d = _CONT_DASH_RE.match(text, pos)
        if d and prev < int(d.group(1)) <= prev + _MAX_MULTI:
            prev = int(d.group(1))
            more.append(prev)
            pos = d.end()
            continue
        break
    return Marker("sxxexx", m.start(), pos, season, _extend(first, more))


def _words(text: str) -> Optional[Marker]:
    m = _WORDS_RE.search(text)
    if not m:
        return None
    return Marker("words", m.start(), m.end(), int(m.group(1)), [int(m.group(2))])


def _nxnn(text: str) -> Optional[Marker]:
    m = _NX_RE.search(text)
    if not m:
        return None
    season, first = int(m.group(1)), int(m.group(2))
    more: List[int] = []
    pos, prev = m.end(), first
    while True:
        c = _NX_CONT_RE.match(text, pos)
        if c and prev < int(c.group(1)) <= prev + _MAX_MULTI:
            prev = int(c.group(1))
            more.append(prev)
            pos = c.end()
            continue
        break
    return Marker("nxnn", m.start(), pos, season, _extend(first, more))


def _date(text: str) -> Optional[Marker]:
    best: Optional[Marker] = None
    for m in _YMD_RE.finditer(text):
        iso = _valid_date(int(m.group(1)), int(m.group(3)), int(m.group(4)))
        if iso:
            best = Marker("date", m.start(), m.end(), None, [], iso)
            break
    for m in _DMY_RE.finditer(text):
        iso = _valid_date(int(m.group(4)), int(m.group(3)), int(m.group(1)))
        if iso and (best is None or m.start() < best.start):
            best = Marker("date", m.start(), m.end(), None, [], iso)
            break
    return best


def find_marker(text: str, season_known: bool = False) -> Optional[Marker]:
    """The episode marker in a file stem, or None.

    A lone episode number ("Episode 02", "E02", "02 - Pilot") only counts when
    the season is known from the folder (`season_known`).
    """
    t = unicodedata.normalize("NFC", text or "")
    for finder in (_sxxexx, _words, _nxnn, _date):
        found = finder(t)
        if found is not None:
            return found
    if season_known:
        m = _EP_ONLY_RE.search(t)
        if m:
            return Marker("episode", m.start(), m.end(), None, [int(m.group(1))])
        m = _BARE_RE.match(t)
        if m and int(m.group(1)) > 0:
            return Marker("bare", m.start(), m.end(), None, [int(m.group(1))])
    return None


def clean_episode_title(text: str) -> Tuple[Optional[str], Optional[int], Optional[str]]:
    """(title, part, own tag) from the text after the episode marker.

    Release tags end the title ("Pilot 720p BluRay" -> "Pilot"), [bracket] info
    is dropped (Plex ignores it), " - pt1" / "cd2" become the part, and a lone
    "(2)" (Plex Fixer's name-clash number) is not a title.
    """
    t = unicodedata.normalize("NFC", text or "")
    tag_m = _OWN_TAG_RE.search(t)
    own = None
    if tag_m:
        own = next(x for x in OWN_TAGS if x.casefold() == tag_m.group(1).casefold())
    t = _BRACKETS_RE.sub(" ", _BRACES_RE.sub(" ", t))
    # " - pilot [1080p]" (the tidy " - title" form, no scene dots): the case stays as written.
    keep_case = bool(_TIDY_TITLE_START_RE.match(t)) and despace(t) == _collapse(t)
    t = despace(t)
    pos = names._first_tag_pos(t, weak=True)   # noqa: SLF001 - shared, frozen helper
    if pos is not None:
        t = t[:pos]
    t = _strip_ends(_collapse(t))
    part = None
    m = _PART_ONLY_RE.match(t)
    if m:
        part, t = int(m.group(1)), ""
    else:
        m = _PART_TAIL_RE.search(t)
        if m:
            part, t = int(m.group(1)), _strip_ends(t[: m.start()])
    m = _COLLISION_ONLY_RE.match(t)
    if m:
        t = ""
    if not any(c.isalnum() for c in t):
        return None, part, own
    return (t if keep_case else names.display_title(t)), part, own


_LEAD_NUM_RE = re.compile(r"^\s*(\d{1,4})(?:\s*-\s+|\s*[.)]\s+)(?=\S)")


def _drop_leading_number(left: str, marker: Marker) -> str:
    """"03 - Breaking.Bad." -> "Breaking.Bad." when 03 is this file's episode number.

    Only the episode's own number is dropped, so shows that start with a number
    ("30 Rock", "24", "9-1-1", "1923") keep it.
    """
    m = _LEAD_NUM_RE.match(left or "")
    if not m or marker.form not in ("sxxexx", "words", "nxnn"):
        return left
    num = int(m.group(1))
    season = int(marker.season or 0)
    if num not in marker.episodes and num not in [season * 100 + e for e in marker.episodes]:
        return left
    rest = left[m.end():]
    if not any(c.isalpha() for c in rest):
        return left
    return rest


def is_episode_folder(name: str) -> Optional[Marker]:
    """The marker when a folder is one episode's own release folder
    ("Breaking.Bad.S01E05.Gray.Matter.1080p-ROVERS", "The.Daily.Show.2024.03.19.1080p")."""
    text = unicodedata.normalize("NFC", name or "")
    m = find_marker(text)
    if m is None or m.form not in ("sxxexx", "nxnn", "words", "date"):
        return None
    if not (m.episodes or m.air_date):
        return None
    return m


def parse_episode_name(name: str, season_known: bool = False, is_file: bool = True) -> EpisodeName:
    """Read show, season, episode(s) or air date, title and part from a file name."""
    raw = name or ""
    stem = names.split_known_ext(raw)[0] if is_file else raw
    stem = unicodedata.normalize("NFC", stem)
    out = EpisodeName(raw=raw)
    out.quality = names.parse_name(stem).quality
    marker = find_marker(stem, season_known=season_known)
    if marker is None:
        return out
    out.marker = marker
    raw_left = stem[: marker.start]
    left = _drop_leading_number(raw_left, marker)
    right = stem[marker.end:]
    title, year, ids = clean_show_text(left, before_marker=True)
    if left != raw_left:
        out.alt_show_title = clean_show_text(raw_left, before_marker=True)[0] or None
    out.show_title = title or None
    out.show_year = year
    out.show_ids = ids
    out.title, out.part, out.own_tag = clean_episode_title(right)
    if out.own_tag is None:
        tag_m = _OWN_TAG_RE.search(left)
        if tag_m:
            out.own_tag = next(x for x in OWN_TAGS if x.casefold() == tag_m.group(1).casefold())
    return out


def parse_show_folder(name: str) -> ShowFolder:
    """Show title / year / ids / season from a show or season-pack folder name.

    "Breaking Bad (2008) {tvdb-81189}" -> Breaking Bad, 2008, {"tvdb": "81189"}
    "Breaking.Bad.S02.1080p.BluRay.x264-GRP" -> Breaking Bad, season 2, pack
    "The.Wire.S01-S05.COMPLETE" -> The Wire, pack (no single season)
    """
    raw = unicodedata.normalize("NFC", name or "")
    ids, text = take_ids(raw)
    season = None
    is_pack = False
    cut = text
    m = _PACK_RE.search(text)
    d = _date(text)
    if d is not None and any(c.isalnum() for c in text[: d.start]) and (m is None or d.start < m.start()):
        # an episode's own release folder named with its air date: never a show year
        is_pack = True
        cut = text[: d.start]
    elif m and any(c.isalnum() for c in text[: m.start()]):
        is_pack = True
        cut = text[: m.start()]
        if m.group(1) is not None and m.group(2) is None:
            season = int(m.group(1))
        elif m.group(3) is not None and m.group(4) is None:
            season = int(m.group(3))
    title, year, more_ids = clean_show_text(cut, before_marker=is_pack)
    for k, v in more_ids.items():
        ids.setdefault(k, v)
    if is_pack and year is None:
        # "Show.2008.S01.1080p": the year sits right before the season marker
        y = names.parse_name(despace(text)).year
        year = y if y is not None and str(y) in cut else None
    return ShowFolder(raw=raw, title=title, year=year, ids=ids, season=season, is_pack=is_pack)


# ---------------------------------------------------------------------------
# names Plex Fixer writes
# ---------------------------------------------------------------------------

def show_label(title: str, year: Optional[int]) -> str:
    return "{} ({})".format(title, year) if year else title


def season_folder_name(season: int) -> str:
    return "Season {:02d}".format(int(season))


def marker_text(season: Optional[int], episodes: List[int], air_date: Optional[str]) -> str:
    """"s01e01", "s01e01-e02" or "2024-03-15"."""
    if air_date and not episodes:
        return air_date
    first, last = episodes[0], episodes[-1]
    text = "s{:02d}e{:02d}".format(int(season or 0), int(first))
    if last != first:
        text += "-e{:02d}".format(int(last))
    return text


def episode_stem(label: str, season: Optional[int], episodes: List[int], air_date: Optional[str],
                 title: Optional[str], part: Optional[int], tag: Optional[str],
                 clash: int = 1) -> str:
    """"Show (2008) - s01e01 - Pilot (2) [1080p] - pt1" (each piece only when known).

    The split marker (pt1) always comes last, as in Plex's "ShowName - s02e17 - pt1.ext".
    """
    stem = "{} - {}".format(label, marker_text(season, episodes, air_date))
    if title:
        stem += " - " + title
    return stem + _stem_tail(tag, part, clash)


def _stem_tail(tag: Optional[str], part: Optional[int], clash: int = 1) -> str:
    """" (2) [1080p] - pt1": what follows the title in an episode name."""
    tail = ""
    if clash > 1:
        tail += " ({})".format(clash)
    if tag:
        tail += " [{}]".format(tag)
    if part:
        tail += " - pt{}".format(int(part))
    return tail


# Room kept free when a long episode name has to be cut, so its subtitles and
# other sidecars (".en.forced.srt", "-thumb.jpg") still fit next to it in full.
SIDECAR_ROOM = 20


def episode_file_name(label: str, season: Optional[int], episodes: List[int],
                      air_date: Optional[str], title: Optional[str], part: Optional[int],
                      tag: Optional[str], ext: str, clash: int = 1) -> str:
    """The episode's safe file name: sanitize_component(episode_stem(...) + ext).

    A name too long for the drive is cut in the title first and then in the show
    name; the episode marker (" - s01e01"), the clash number (" (2)"), the quality
    tag, the part marker and the extension are always kept, so two episodes never
    end up with the same name.
    """
    full = episode_stem(label, season, episodes, air_date, title, part, tag, clash) + ext
    if names.component_fits(full):
        return names.sanitize_component(full)
    tail = _stem_tail(tag, part, clash) + ext
    marker = " - " + marker_text(season, episodes, air_date)
    clean_label = names.clean_component_text(label) or "Untitled"
    clean_title = names.clean_component_text(title or "")
    room = names.MAX_COMPONENT_CHARS - SIDECAR_ROOM - len(tail)
    room_bytes = names.MAX_COMPONENT_BYTES - SIDECAR_ROOM - len(tail.encode("utf-8"))
    if clean_title:
        fixed = clean_label + marker + " - "
        short = names.cut_text(clean_title, room - len(fixed),
                               room_bytes - len(fixed.encode("utf-8")))
        if short:
            return names.sanitize_component(fixed + short + tail)
    short_label = names.cut_text(clean_label, room - len(marker),
                                 room_bytes - len(marker.encode("utf-8"))) or "Untitled"
    return names.sanitize_component(short_label + marker + tail)


def same_show(a_norm: str, b_norm: str) -> bool:
    """Do two normalised show titles name the same show (folder vs file name)?"""
    if not a_norm or not b_norm:
        return False
    if a_norm == b_norm:
        return True
    a_flat, b_flat = a_norm.replace(" ", ""), b_norm.replace(" ", "")
    if a_flat == b_flat:
        return True
    if a_flat.startswith(b_flat) or b_flat.startswith(a_flat):
        return min(len(a_flat), len(b_flat)) >= 4
    return names.title_similarity(a_norm, b_norm) >= 0.75
