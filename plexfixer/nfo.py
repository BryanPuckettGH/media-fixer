"""Read Kodi / tinyMediaManager ``.nfo`` files into :class:`NfoInfo`.

``parse_nfo(data, relpath)`` never raises. It copes with:

- byte-order marks (UTF-8, UTF-16, UTF-32) and odd encodings: UTF-8 is tried
  first, then the encoding named in the XML declaration, then Windows-1252,
  then Latin-1 (which can decode anything);
- well-formed XML (read with ElementTree), including "combination" NFOs that
  have a web address after ``</movie>``;
- damaged or cut-off XML: a lenient tag reader that keeps track of nesting, so
  the movie's own ``<tmdbid>`` is found but an actor's ``<tmdbid>`` is not;
- "URL only" NFOs (``https://www.imdb.com/title/tt0111161/``) and scene release
  NFOs (ASCII art with an IMDb link somewhere in the text).

Only direct children of the root ``<movie>`` element count. Actors, crew and
other nested elements also carry ``<tmdbid>`` tags; those are ignored.

Field rules
-----------
- ids: ``<uniqueid type="imdb|tmdb|tmdbSet">`` (``default="true"`` wins when
  there are several), then ``<imdbid>``/``<imdb>``, ``<id>`` when it looks like
  ``tt1234567``, ``<id moviedb="tmdb">``, direct-child ``<tmdbid>``/``<tmdb>``.
  Web addresses (imdb.com/title/tt..., themoviedb.org/movie/...) anywhere in the
  file fill ids that are still missing.
- ``<set><name>`` (or the plain ``<set>`` text of the old format).
- ``<edition>``: tinyMediaManager writes ``NONE`` when there is no edition; that,
  empty text and "Theatrical" become None. Enum-style values such as
  ``DIRECTORS_CUT`` become display names ("Director's Cut").
- ``<runtime>`` in minutes ("95", "95 min", "1h 35m", "1:35:00"; values above
  1440 are taken to be seconds).
- ``<year>``, else the year of ``<premiered>``, else of ``<releasedate>``.
"""
from __future__ import annotations

import codecs
import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .models import NfoInfo

__all__ = ["parse_nfo", "decode_nfo_bytes", "normalize_edition", "parse_runtime"]

MIN_YEAR = 1880
MAX_YEAR = 2100

_IMDB_RE = re.compile(r"(?<![A-Za-z0-9])tt(\d{6,10})(?!\d)", re.IGNORECASE)
_IMDB_URL_RE = re.compile(r"imdb\.[a-z.]+/(?:[a-z]{2}/)?title/(tt\d{6,10})", re.IGNORECASE)
_TMDB_URL_RE = re.compile(r"themoviedb\.org/(?:[a-z]{2}/)?movie/(\d{1,9})", re.IGNORECASE)
_DECL_ENCODING_RE = re.compile(rb"^\s*<\?xml[^>]*?encoding\s*=\s*[\"']([A-Za-z0-9._-]{1,40})[\"']")
_TAG_RE = re.compile(r"<(/?)([A-Za-z_][\w.:-]*)([^<>]*?)(/?)>")
_ATTR_RE = re.compile(r"([A-Za-z_][\w.:-]*)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')")
_MOVIE_OPEN_RE = re.compile(r"<movie\b", re.IGNORECASE)
_FIRST_ELEMENT_RE = re.compile(r"<[A-Za-z_]")
_YEAR_RE = re.compile(r"(?<!\d)(\d{4})(?!\d)")

# <edition> values that mean "the normal version" (no edition).
_NO_EDITION = {
    "", "NONE", "NORMAL", "STANDARD", "THEATRICAL", "THEATRICAL_EDITION",
    "THEATRICAL_CUT", "THEATRICAL_VERSION",
}
# tinyMediaManager enum-style values (written in capitals) -> display names.
_EDITION_NAMES: Dict[str, str] = {
    "DIRECTORS_CUT": "Director's Cut",
    "DIRECTORS_EDITION": "Director's Edition",
    "DC": "Director's Cut",
    "EXTENDED_EDITION": "Extended Edition",
    "EXTENDED_CUT": "Extended Cut",
    "IMAX": "IMAX",
    "IMAX_EDITION": "IMAX",
    "SPECIAL_EDITION": "Special Edition",
    "COLLECTORS_EDITION": "Collector's Edition",
    "CRITERION_COLLECTION": "Criterion",
    "ULTIMATE_EDITION": "Ultimate Edition",
    "ULTIMATE_CUT": "Ultimate Cut",
    "FINAL_CUT": "Final Cut",
    "SUPER_DUPER_CUT": "Super Duper Cut",
    "BLACK_AND_CHROME": "Black and Chrome",
}


# ---------------------------------------------------------------------------
# A tiny element tree shared by the strict (ElementTree) and lenient readers
# ---------------------------------------------------------------------------

@dataclass
class _Node:
    """One XML element: lower-case tag, attributes, own text and children."""

    tag: str
    attrs: Dict[str, str] = field(default_factory=dict)
    text_parts: List[str] = field(default_factory=list)
    children: List["_Node"] = field(default_factory=list)
    closed: bool = False      # False = the file ended before this element did

    @property
    def text(self) -> str:
        return "".join(self.text_parts).strip()

    def child(self, tag: str) -> Optional["_Node"]:
        """First complete direct child with this tag."""
        for c in self.children:
            if c.tag == tag and c.closed:
                return c
        return None

    def all(self, tag: str) -> List["_Node"]:
        """All complete direct children with this tag, in file order."""
        return [c for c in self.children if c.tag == tag and c.closed]


def _local(tag: str) -> str:
    """Lower-case tag name without any XML namespace or prefix."""
    if "}" in tag:
        tag = tag.rsplit("}", 1)[1]
    if ":" in tag:
        tag = tag.rsplit(":", 1)[1]
    return tag.lower()


def _from_element(el: ET.Element, depth: int = 0) -> _Node:
    """Convert an ElementTree element (three levels deep is plenty) into a _Node."""
    node = _Node(_local(str(el.tag)), {_local(k): v for k, v in el.attrib.items()},
                 [el.text or ""], [], True)
    if depth < 3:
        for sub in el:
            if isinstance(sub.tag, str):
                node.children.append(_from_element(sub, depth + 1))
    return node


# ---------------------------------------------------------------------------
# Decoding
# ---------------------------------------------------------------------------

def decode_nfo_bytes(data: bytes) -> Tuple[str, str]:
    """Turn raw .nfo bytes into text. Returns (text, encoding used). Never raises."""
    boms = (
        (codecs.BOM_UTF32_LE, "utf-32-le"), (codecs.BOM_UTF32_BE, "utf-32-be"),
        (codecs.BOM_UTF8, "utf-8"),
        (codecs.BOM_UTF16_LE, "utf-16-le"), (codecs.BOM_UTF16_BE, "utf-16-be"),
    )
    for bom, enc in boms:
        if data.startswith(bom):
            return data[len(bom):].decode(enc, "replace"), enc
    # UTF-16 without a BOM: "<\0m\0..." or "\0<\0m...".
    if len(data) >= 4 and data[0] == 0x3C and data[1] == 0 and data[3] == 0:
        return data.decode("utf-16-le", "replace"), "utf-16-le"
    if len(data) >= 4 and data[0] == 0 and data[1] == 0x3C and data[2] == 0:
        return data.decode("utf-16-be", "replace"), "utf-16-be"
    for enc in _candidate_encodings(data):
        try:
            return data.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("latin-1"), "latin-1"


def _candidate_encodings(data: bytes) -> List[str]:
    """Encodings to try, best first: UTF-8, the declared one, Windows-1252."""
    out = ["utf-8"]
    m = _DECL_ENCODING_RE.match(data[:200])
    if m:
        declared = m.group(1).decode("ascii", "replace")
        try:
            name = codecs.lookup(declared).name
        except LookupError:
            name = ""
        if name and not name.startswith("utf-16") and not name.startswith("utf-32"):
            out.append(name)
    out.append("cp1252")
    return out


# ---------------------------------------------------------------------------
# Strict reader (ElementTree)
# ---------------------------------------------------------------------------

def _xml_slice(text: str) -> Optional[str]:
    """The part of the text that should be XML: from <movie (or the first
    element) up to the last </movie>. None when there is no element at all."""
    m = _MOVIE_OPEN_RE.search(text)
    if m is None:
        m = _FIRST_ELEMENT_RE.search(text)
        if m is None:
            return None
        return text[m.start():]
    end = text.lower().rfind("</movie>")
    if end < m.start():
        return text[m.start():]
    return text[m.start():end + len("</movie>")]


def _parse_strict(xml_text: str) -> Tuple[Optional[_Node], Optional[str]]:
    """Parse with ElementTree. Returns (root node, None) or (None, problem)."""
    if "<!ENTITY" in xml_text or "<!DOCTYPE" in xml_text:
        return None, "the file declares its own XML entities"
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        return None, str(exc)
    except Exception as exc:  # ValueError, RecursionError, expat oddities ...
        return None, type(exc).__name__
    return _from_element(root), None


# ---------------------------------------------------------------------------
# Lenient reader (regex tag scanner that keeps track of nesting)
# ---------------------------------------------------------------------------

def _replace_blocks(text: str, start: str, end: str, keep_inner: bool) -> str:
    """Remove (or unwrap) every start...end block in linear time. A block that
    is never closed runs to the end of the text."""
    pieces = text.split(start)
    out = [pieces[0]]
    for piece in pieces[1:]:
        idx = piece.find(end)
        if idx < 0:
            if keep_inner:
                out.append(html.escape(piece, quote=False))
            break
        if keep_inner:
            out.append(html.escape(piece[:idx], quote=False))
        out.append(piece[idx + len(end):])
    return "".join(out)


def _parse_attrs(attr_text: str) -> Dict[str, str]:
    """Attributes of a tag as {lower-case name: unescaped value}."""
    out: Dict[str, str] = {}
    for m in _ATTR_RE.finditer(attr_text):
        value = m.group(2) if m.group(2) is not None else m.group(3)
        out.setdefault(_local(m.group(1)), html.unescape(value))
    return out


def _parse_lenient(text: str) -> Optional[_Node]:
    """Build a _Node tree from damaged XML. Returns the root element or None.

    Rules: a closing tag closes the nearest open element with that name (and
    anything left open inside it); a stray closing tag is ignored; opening an
    element whose name is already open (an ``<actor>`` whose ``</actor>`` is
    missing) closes the earlier one first; elements still open when the text
    ends are marked incomplete and their text is not used.
    """
    text = _replace_blocks(text, "<!--", "-->", keep_inner=False)
    text = _replace_blocks(text, "<![CDATA[", "]]>", keep_inner=True)
    root: Optional[_Node] = None
    stack: List[_Node] = []
    pos = 0
    for m in _TAG_RE.finditer(text):
        if stack:
            stack[-1].text_parts.append(html.unescape(text[pos:m.start()]))
        pos = m.end()
        closing, name, attr_text, self_closing = m.groups()
        tag = _local(name)
        if closing:
            _close(stack, tag)
            if root is not None and not stack:
                break
            continue
        node = _Node(tag, _parse_attrs(attr_text))
        if root is None:
            root = node
        elif not stack or tag == root.tag:
            break                       # second document glued on: stop here
        else:
            _close(stack, tag, from_index=1)  # implicit close of an unclosed sibling
            stack[-1].children.append(node)
        if self_closing:
            node.closed = True
        else:
            stack.append(node)
    return root


def _close(stack: List["_Node"], tag: str, from_index: int = 0) -> None:
    """Close the innermost open element called `tag` and everything inside it."""
    for i in range(len(stack) - 1, from_index - 1, -1):
        if stack[i].tag == tag:
            for node in stack[i:]:
                node.closed = True
            del stack[i:]
            return


# ---------------------------------------------------------------------------
# Value helpers
# ---------------------------------------------------------------------------

def _imdb(value: Optional[str]) -> Optional[str]:
    """'tt0123456' (lower-case tt) found in value, or None."""
    if not value:
        return None
    m = _IMDB_RE.search(value)
    return f"tt{m.group(1)}" if m else None


def _positive_int(value: Optional[str]) -> Optional[int]:
    """A positive whole number written on its own ('140300'), else None."""
    if value is None:
        return None
    s = value.strip()
    if not s.isdigit() or not s.isascii() or len(s) > 12:
        return None
    n = int(s)
    return n if n > 0 else None


def _year(value: Optional[str]) -> Optional[int]:
    """First plausible four-digit year in value ('2016', '2016-01-29')."""
    if not value:
        return None
    for m in _YEAR_RE.finditer(value):
        y = int(m.group(1))
        if MIN_YEAR <= y <= MAX_YEAR:
            return y
    return None


def parse_runtime(value: Optional[str]) -> Optional[int]:
    """Runtime in minutes from '95', '95 min', '1h 35m', '1:35:00'. None if unknown.

    Numbers above 1440 (a whole day) are taken to be seconds.
    """
    if not value:
        return None
    s = value.strip().lower()
    m = re.match(r"^(\d):(\d{2})(?::(\d{2}))?$", s)
    if m:
        minutes = int(m.group(1)) * 60 + int(m.group(2)) + (1 if int(m.group(3) or 0) >= 30 else 0)
        return minutes or None
    m = re.match(r"^(\d{1,2})\s*h(?:ours?|rs?)?\s*(?:(\d{1,2})\s*m)?", s)
    if m:
        minutes = int(m.group(1)) * 60 + int(m.group(2) or 0)
        return minutes or None
    m = re.match(r"^(\d{1,7})(?:\.\d+)?", s)
    if not m:
        return None
    n = int(m.group(1))
    if n > 1440:
        n = int(round(n / 60.0))
    return n if n > 0 else None


def normalize_edition(value: Optional[str]) -> Optional[str]:
    """Display name for an <edition> value; None for no edition / theatrical.

    tinyMediaManager writes ``NONE`` for "no edition" and capitalised enum names
    such as ``DIRECTORS_CUT``; those become "Director's Cut". Other capitalised
    values are title-cased ("UNRATED" -> "Unrated"); anything written in mixed
    case is kept as written.
    """
    if value is None:
        return None
    s = " ".join(value.split())
    key = re.sub(r"[\s\-]+", "_", s.replace("'", "").replace("\u2019", "")).upper()
    if key in _NO_EDITION:
        return None
    if s.upper() != s:
        return s
    if key in _EDITION_NAMES:
        return _EDITION_NAMES[key]
    return s.replace("_", " ").title()


# ---------------------------------------------------------------------------
# Field extraction (works on _Node trees from either reader)
# ---------------------------------------------------------------------------

def _find_movie(root: _Node) -> Tuple[_Node, Optional[str]]:
    """The <movie> element and a problem note when the root is something else."""
    if root.tag == "movie":
        return root, None
    for c in root.children:
        if c.tag == "movie":
            return c, None
    return root, f"not a movie nfo (main element is <{root.tag}>)"


def _first_text(movie: _Node, *tags: str) -> Optional[str]:
    """Text (spaces collapsed) of the first non-empty complete direct child among tags."""
    for tag in tags:
        for c in movie.all(tag):
            text = " ".join(c.text.split())
            if text:
                return text
    return None


def _uniqueids(movie: _Node, kind: str) -> List[str]:
    """<uniqueid type=kind> values, default="true" first."""
    nodes = [c for c in movie.all("uniqueid") if c.attrs.get("type", "").strip().lower() == kind]
    nodes.sort(key=lambda c: 0 if c.attrs.get("default", "").strip().lower() == "true" else 1)
    return [c.text for c in nodes if c.text]


def _first_valid(values: List[Optional[str]], conv) -> Optional[object]:
    """First value that `conv` accepts (returns non-None for), converted."""
    for v in values:
        out = conv(v)
        if out is not None:
            return out
    return None


def _imdb_from(movie: _Node) -> Optional[str]:
    """IMDb id from <uniqueid type="imdb">, <imdbid>/<imdb>, then a tt-like <id>."""
    vals: List[Optional[str]] = list(_uniqueids(movie, "imdb"))
    vals += [c.text for c in movie.all("imdbid")] + [c.text for c in movie.all("imdb")]
    vals += [c.text for c in movie.all("id")]
    return _first_valid(vals, _imdb)  # type: ignore[return-value]


def _tmdb_from(movie: _Node) -> Optional[int]:
    """TMDB id from <uniqueid type="tmdb">, direct-child <tmdbid>/<tmdb>, <id moviedb="tmdb">."""
    vals: List[Optional[str]] = list(_uniqueids(movie, "tmdb"))
    vals += [c.text for c in movie.all("tmdbid")] + [c.text for c in movie.all("tmdb")]
    vals += [c.text for c in movie.all("id")
             if c.attrs.get("moviedb", "").strip().lower() in ("tmdb", "themoviedb")]
    return _first_valid(vals, _positive_int)  # type: ignore[return-value]


def _set_from(movie: _Node) -> Tuple[Optional[str], Optional[int]]:
    """(set name, set tmdb id) from <set> and <uniqueid type="tmdbSet">."""
    name: Optional[str] = None
    set_id: Optional[int] = None
    for s in movie.children:
        if s.tag != "set":
            continue
        name_node = s.child("name")
        if name_node is not None and name_node.text:
            name = name_node.text
        elif s.closed and s.text:
            name = s.text
        set_id = _positive_int(s.attrs.get("tmdbcolid") or s.attrs.get("tmdbid"))
        if name:
            break
    if set_id is None:
        vals: List[Optional[str]] = []
        for kind in ("tmdbset", "tmdbcol", "tmdbcollection"):
            vals += _uniqueids(movie, kind)
        vals += [c.text for c in movie.all("tmdbcollectionid")]
        set_id = _first_valid(vals, _positive_int)  # type: ignore[assignment]
    return (" ".join(name.split()) if name else None), set_id


def _fill_from_movie(info: NfoInfo, movie: _Node) -> None:
    """Copy every field we understand from the <movie> node into info."""
    info.title = _first_text(movie, "title")
    info.original_title = _first_text(movie, "originaltitle")
    info.year = (_year(_first_text(movie, "year"))
                 or _year(_first_text(movie, "premiered"))
                 or _year(_first_text(movie, "releasedate")))
    info.imdb_id = _imdb_from(movie)
    info.tmdb_id = _tmdb_from(movie)
    info.runtime_min = parse_runtime(_first_text(movie, "runtime"))
    info.set_name, info.set_tmdb_id = _set_from(movie)
    info.edition = normalize_edition(_first_text(movie, "edition"))


def _fill_from_links(info: NfoInfo, text: str, allow_bare_imdb: bool) -> None:
    """Fill missing ids from web addresses (and bare tt-ids in plain text)."""
    if info.imdb_id is None:
        m = _IMDB_URL_RE.search(text)
        if m:
            info.imdb_id = m.group(1).lower()
        elif allow_bare_imdb:
            info.imdb_id = _imdb(text)
    if info.tmdb_id is None:
        m = _TMDB_URL_RE.search(text)
        if m:
            info.tmdb_id = _positive_int(m.group(1))


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def parse_nfo(data: bytes, relpath: str) -> NfoInfo:
    """Parse one .nfo file's bytes. Never raises; problems go into ``error``."""
    try:
        return _parse_nfo(data, relpath)
    except Exception as exc:  # last line of defence: never break a scan
        return NfoInfo(relpath=relpath, error=f"could not read nfo ({type(exc).__name__})")


def _parse_nfo(data: bytes, relpath: str) -> NfoInfo:
    info = NfoInfo(relpath=relpath)
    if isinstance(data, str):
        text = data.lstrip("\ufeff")
    elif isinstance(data, (bytes, bytearray, memoryview)):
        text, _enc = decode_nfo_bytes(bytes(data))
    else:
        info.error = "no nfo data"
        return info
    text = text.replace("\x00", "")
    if not text.strip():
        info.error = "empty file"
        return info

    xml_text = _xml_slice(text)
    if xml_text is None:                       # URL-only or plain-text release info
        _fill_from_links(info, text, allow_bare_imdb=True)
        if info.imdb_id is None and info.tmdb_id is None:
            info.error = "not a Kodi/tinyMediaManager nfo: no movie details found"
        return info

    root, problem = _parse_strict(xml_text)
    if root is None:
        root = _parse_lenient(xml_text)
        info.error = f"damaged XML ({problem}); read what could be found"
    if root is None:
        _fill_from_links(info, text, allow_bare_imdb=True)
        return info

    movie, note = _find_movie(root)
    _fill_from_movie(info, movie)
    _fill_from_links(info, text, allow_bare_imdb=False)
    if note:
        info.error = note if info.error is None else f"{info.error}; {note}"
    return info
