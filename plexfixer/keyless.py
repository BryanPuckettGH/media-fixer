"""Free online lookup that needs no account and no API key.

Movies (``KeylessLookup``, a drop-in for ``online.Lookup`` in
``identify.identify_units(..., online=...)`` and in cli):

- IMDb's public search-suggestion API (``v3.sg.media-imdb.com/suggestion``) finds
  candidates: IMDb id, title, year, type (feature / TV movie / video / TV series /
  video game ...) and a popularity rank.
- Cinemeta (Stremio's free IMDb-based catalogue, ``v3-cinemeta.strem.io``) is the
  backup search and gives the winner's runtime (checked against the file length)
  and its TMDB id.
- Wikidata (``query.wikidata.org``) gives the TMDB movie id (P4947) when Cinemeta
  has none, and the film series the movie belongs to (P179 "part of the series"),
  with that series' TMDB collection id (P11805) when Wikidata knows it.

TV (``TvMaze``): ``api.tvmaze.com`` show search and episode lists (TVmaze also
carries the TheTVDB and IMDb ids of each show).

Rules shared by both: User-Agent ``PlexFixer/2.0 (+https://github.com/)``, at
least ``min_interval`` (0.2 s) between two requests to the same host and never
less than 0.5 s for ``api.tvmaze.com`` (TVmaze allows 20 calls per 10 s per IP
address, HTTP 429 beyond that), 3 tries
for HTTP 429 / 5xx / network errors (waiting 1 s, then 2 s), 20 s timeout, an
optional on-disk JSON cache keyed by URL (atomic writes) and no exceptions out
of the public methods: problems are collected in ``errors`` (plain English, no
repeats), and a source that fails ``max_failures`` times in a row is switched
off for the rest of the run so a dead connection does not cost minutes.

Standard library only, Python 3.9+. Safe for sequential use from one thread and
for simple use from several threads (shared state is behind a lock).
"""
from __future__ import annotations

import hashlib
import http.client
import json
import math
import os
import re
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from plexfixer import online as _online
from plexfixer.models import ParsedName

try:  # names.py is the engine's title matcher; online.py falls back the same way
    from plexfixer import names as _names
except Exception:  # pragma: no cover - names.py always exists in the engine
    _names = None

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

USER_AGENT = "PlexFixer/2.0 (+https://github.com/)"
HTTP_TIMEOUT_S = 20.0
MAX_TRIES = 3                      # first try + 2 retries
RETRY_DELAYS_S = (1.0, 2.0)        # wait before try 2 and try 3
MIN_INTERVAL_S = 0.2               # per host
TVMAZE_MIN_INTERVAL_S = 0.5        # TVmaze: 20 calls per 10 s per IP address, then HTTP 429
# Hosts that need more room than min_interval. Their spacing is the floor whenever
# throttling is on; min_interval=0 turns throttling off (for tests with a fake http_get).
HOST_MIN_INTERVAL_S = {"api.tvmaze.com": TVMAZE_MIN_INTERVAL_S}
MAX_FAILURES = 5                  # failures in a row before a source is switched off
MOVIE_CACHE_DAYS = 30.0
TV_CACHE_DAYS = 7.0                # running shows get new episodes

IMDB_SUGGEST_URL = "https://v3.sg.media-imdb.com/suggestion/x/{query}.json"
CINEMETA_SEARCH_URL = "https://v3-cinemeta.strem.io/catalog/movie/top/search={query}.json"
CINEMETA_META_URL = "https://v3-cinemeta.strem.io/meta/movie/{imdb_id}.json"
WIKIDATA_SPARQL_URL = "https://query.wikidata.org/sparql"
TVMAZE_BASE = "https://api.tvmaze.com"

# Source keys -> names used in messages.
SOURCE_NAMES = {
    "imdb": "IMDb search",
    "cinemeta": "Cinemeta (Stremio's free movie catalogue)",
    "wikidata": "Wikidata",
    "tvmaze": "TVmaze",
}

# IMDb suggestion "qid" -> score adjustment. Types not listed are not movies (TV series,
# episodes, video games, podcasts, music videos, people) and are never picked.
_IMDB_KIND_PENALTY = {
    "movie": 0.0,         # "feature"
    "tvMovie": -0.05,
    "video": -0.1,        # direct-to-video films, but also audiobooks and promos
    "tvSpecial": -0.1,
    "short": -0.2,
}
_IMDB_LABEL_TO_QID = {"feature": "movie", "tv movie": "tvMovie", "video": "video",
                      "tv special": "tvSpecial", "short": "short"}

# Wikidata classes of a "part of the series" (P179) value.
_WD_FILM_SERIES = {"Q24856", "Q13593818"}     # film series, film trilogy
_WD_FRANCHISE = {"Q196600"}                   # media franchise
# Series that are a studio list or a shared universe, not a Plex/TMDB-style collection.
_NOT_COLLECTION_RE = re.compile(
    r"\b(?:cinematic universe|extended universe|universe|phase\s+\w+|infinity saga|"
    r"multiverse saga|feature films|animated features?|filmography|list of|films by)\b",
    re.IGNORECASE)
_SERIES_SUFFIX_RE = re.compile(
    r"[\s\-–—:,]*\(?\s*(?:(?:the\s+)?(?:original|prequel|sequel|first|second|third|new)\s+)?"
    r"(?:(?:live[- ]action|animated|feature|media|film|movie)\s+)?(?:film\s+)?"
    r"(?:series|trilogy|franchise|tetralogy|quadrilogy|duology|dilogy|collection|films|movies)"
    r"\s*\)?\s*$", re.IGNORECASE)
_SMALL_WORDS = {"the", "a", "an", "of", "and"}

# Country words in TV folder names ("The Office (US)", "Shameless UK").
_COUNTRY_CODES = {"us": "US", "usa": "US", "uk": "GB", "gb": "GB", "ca": "CA", "au": "AU",
                  "nz": "NZ", "ie": "IE", "de": "DE", "fr": "FR", "jp": "JP", "kr": "KR",
                  "in": "IN", "se": "SE", "dk": "DK", "no": "NO", "nl": "NL", "es": "ES",
                  "it": "IT", "br": "BR", "mx": "MX", "pl": "PL", "be": "BE"}
_TV_ID_TAG_RE = re.compile(
    r"[\[{(]\s*(tvdb|tvdbid|thetvdb|imdb|imdbid|tvmaze|tvmazeid)\s*[-=: ]\s*(tt\d{5,10}|\d+)\s*[\]})]",
    re.IGNORECASE)
_TV_YEAR_RE = re.compile(r"(?:\s*[\(\[]\s*((?:19|20)\d{2})\s*[\)\]]|\s+((?:19|20)\d{2}))\s*$")
_TV_COUNTRY_RE = re.compile(r"(?:\s*[\(\[]\s*([A-Za-z]{2,3})\s*[\)\]]|\s+(US|USA|UK|GB|CA|AU|NZ|IE))\s*$")

_LEADING_YEAR_RE = re.compile(r"^\s*((?:19|20)\d{2})[\s._\-]+(\S.*)$")
_IMDB_ID_RE = re.compile(r"tt\d{5,10}")

HttpGet = Callable[[str, Dict[str, str]], Tuple[int, bytes]]


class KeylessError(_online.OnlineError):
    """A free web service could not be used. The message is plain English."""


def _sleep(seconds: float) -> None:
    """Sleep (a module-level hook so tests can patch it)."""
    time.sleep(seconds)


def _default_get(url: str, headers: Dict[str, str]) -> Tuple[int, bytes]:
    """urllib GET with the 20 s timeout. Returns (status, body) for any HTTP answer.

    Like online.urllib_get, but an HTTP error answer (429, 5xx ...) is closed after its
    body is read, so no "ResourceWarning: Implicitly cleaning up <HTTPError 429>" is
    printed. Network problems raise KeylessError ("Could not reach <host>: ...").
    """
    req = urllib.request.Request(url, headers=dict(headers or {}), method="GET")
    host = urllib.parse.urlsplit(url).netloc
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
            return int(resp.status), resp.read(_online.MAX_RESPONSE_BYTES)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(_online.MAX_RESPONSE_BYTES) or b""
        except Exception:  # the error body is optional
            body = b""
        finally:
            try:
                exc.close()
            except Exception:
                pass
        return int(exc.code), body
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as exc:
        reason = str(getattr(exc, "reason", exc)) or type(exc).__name__
        hint = ""
        if "CERTIFICATE_VERIFY_FAILED" in reason:
            hint = (" Python cannot check the website's security certificate. On a Mac, open "
                    "Applications > Python 3.x and double-click \"Install Certificates.command\".")
        raise KeylessError(f"Could not reach {host}: {reason}.{hint}") from None


_MISS = object()  # cache sentinel: "not cached" (None means "cached 404")


# ---------------------------------------------------------------------------
# HTTP: per-host rate limit, retries, JSON and the disk cache
# ---------------------------------------------------------------------------

class _Http:
    """GET JSON politely. Raises KeylessError; callers turn that into recorded errors."""

    def __init__(self, http_get: Optional[HttpGet], cache_dir: Optional[str], subdir: str,
                 min_interval: float, cache_max_age_days: Optional[float]):
        self._http_get: HttpGet = http_get or _default_get
        self._cache_dir = os.path.join(cache_dir, subdir) if cache_dir else None
        self._min_interval = max(0.0, float(min_interval or 0.0))
        self._max_age_s = (None if cache_max_age_days is None
                           else float(cache_max_age_days) * 86400.0)
        self._lock = threading.Lock()
        self._next_ok: Dict[str, float] = {}
        self.requests = 0          # real requests sent (not cache hits)
        self.cache_hits = 0

    def get_json(self, url: str, service: str, headers: Optional[Dict[str, str]] = None
                 ) -> Optional[Any]:
        """Decoded JSON for HTTP 200, None for 404; anything else raises KeylessError."""
        cached = self._cache_read(url)
        if cached is not _MISS:
            with self._lock:
                self.cache_hits += 1
            return cached
        all_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        all_headers.update(headers or {})
        status, body = self._request(url, service, all_headers)
        if status == 404:
            self._cache_write(url, 404, None)
            return None
        if status in (401, 403):
            raise KeylessError(f"{service} refused the request (HTTP {status}). It may be "
                               "blocking automatic lookups for a while; try again later.")
        if status != 200:
            raise KeylessError(f"{service} answered HTTP {status}.")
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise KeylessError(f"{service} sent an answer that is not valid JSON.") from None
        self._cache_write(url, 200, data)
        return data

    def _request(self, url: str, service: str, headers: Dict[str, str]) -> Tuple[int, bytes]:
        """One GET with up to MAX_TRIES tries for 429, 5xx and network errors."""
        host = urllib.parse.urlsplit(url).netloc
        problem = ""
        for attempt in range(MAX_TRIES):
            if attempt:
                _sleep(RETRY_DELAYS_S[min(attempt - 1, len(RETRY_DELAYS_S) - 1)])
            self._throttle(host)
            with self._lock:
                self.requests += 1
            try:
                status, body = self._http_get(url, dict(headers))
            except _online.OnlineError as exc:   # urllib_get: "Could not reach <host>: ..."
                text = str(exc).strip()
                problem = text if text.startswith("Could not reach") else \
                    f"Could not reach {service}: {text}"
                continue
            except OSError as exc:
                problem = f"Could not reach {service}: {exc}."
                continue
            status = int(status)
            if status == 429:
                problem = (f"{service} said it is too busy (HTTP 429, \"too many requests\") "
                           f"{MAX_TRIES} times. Wait a few minutes and try again.")
                continue
            if 500 <= status < 600:
                problem = (f"{service} had a problem on its side (HTTP {status}) {MAX_TRIES} "
                           "times. Try again later.")
                continue
            return status, body if body is not None else b""
        if problem.startswith("Could not reach"):
            problem += f" Tried {MAX_TRIES} times; check the internet connection."
        raise KeylessError(problem)

    def _throttle(self, host: str) -> None:
        """Keep requests to one host at least min_interval apart (reserve a slot, then wait).

        A host listed in HOST_MIN_INTERVAL_S (api.tvmaze.com: 0.5 s) never gets less.
        """
        if self._min_interval <= 0:
            return
        interval = max(self._min_interval, HOST_MIN_INTERVAL_S.get(host.lower(), 0.0))
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next_ok.get(host, 0.0))
            self._next_ok[host] = start + interval
        if start > now:
            _sleep(start - now)

    # -- disk cache ------------------------------------------------------------------
    def _cache_path(self, url: str) -> str:
        digest = hashlib.sha1(url.encode("utf-8")).hexdigest()
        return os.path.join(self._cache_dir or "", digest + ".json")

    def _cache_read(self, url: str) -> Any:
        """Cached JSON (None for a cached 404) or _MISS. Broken/old/foreign files are ignored."""
        if not self._cache_dir:
            return _MISS
        try:
            with open(self._cache_path(url), encoding="utf-8") as fh:
                entry = json.load(fh)
        except (OSError, ValueError):
            return _MISS
        if not isinstance(entry, dict) or entry.get("url") != url:
            return _MISS
        fetched = entry.get("fetched_at")
        if self._max_age_s is not None and (not isinstance(fetched, (int, float))
                                            or time.time() - fetched > self._max_age_s):
            return _MISS
        if entry.get("status") == 404:
            return None
        if entry.get("status") == 200:
            return entry.get("data")
        return _MISS

    def _cache_write(self, url: str, status: int, data: Any) -> None:
        """Atomically store one answer (temp file + os.replace). Failures are ignored."""
        if not self._cache_dir:
            return
        entry = {"url": url, "status": status, "fetched_at": time.time(), "data": data}
        tmp_path = None
        try:
            os.makedirs(self._cache_dir, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=self._cache_dir)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(entry, fh, ensure_ascii=False, sort_keys=True)
            os.replace(tmp_path, self._cache_path(url))
            tmp_path = None
        except (OSError, TypeError, ValueError):
            pass  # the cache is only an optimisation
        finally:
            if tmp_path:
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass


class _Guarded:
    """errors / disabled_reason bookkeeping shared by KeylessLookup and TvMaze."""

    def __init__(self, max_failures: int):
        self.errors: List[str] = []
        self.disabled_reason: Optional[str] = None
        self.max_failures = max(1, int(max_failures))
        self.source_off: Dict[str, str] = {}      # source key -> why it was switched off
        self._failures: Dict[str, int] = {}
        self._glock = threading.Lock()

    def _note(self, message: str) -> None:
        with self._glock:
            if message and message not in self.errors:
                self.errors.append(message)

    def _call(self, source: str, func: Callable[[], Any], default: Any = None) -> Any:
        """func() for one source; KeylessError -> recorded, counted, default returned."""
        if source in self.source_off or self.disabled_reason:
            return default
        try:
            result = func()
        except _online.OnlineError as exc:
            self._fail(source, str(exc))
            return default
        with self._glock:
            self._failures[source] = 0
        return result

    def _fail(self, source: str, message: str) -> None:
        self._note(message)
        with self._glock:
            count = self._failures.get(source, 0) + 1
            self._failures[source] = count
            if count >= self.max_failures and source not in self.source_off:
                self.source_off[source] = (
                    f"{SOURCE_NAMES.get(source, source)} was switched off for this run after "
                    f"{count} problems in a row. Last problem: {message}")
                self.errors.append(self.source_off[source])
        self._after_source_off()

    def _after_source_off(self) -> None:
        """Hook: decide whether the whole lookup has to stop."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _norm(title: str) -> str:
    return _online._norm(title or "")


def _search_query(title: str, max_len: int = 80) -> str:
    """A plain search string: no accents, lower case, "&" -> and, punctuation -> spaces."""
    text = unicodedata.normalize("NFKD", title or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    text = text.replace("&", " and ")
    text = re.sub(r"['‘’`´]", "", text)
    text = " ".join(re.sub(r"[\W_]+", " ", text).split())
    if len(text) > max_len:
        text = text[:max_len].rsplit(" ", 1)[0]
    return text


def _year_of(value: Any) -> Optional[int]:
    """First plausible 4-digit year in a value ("2002", "2002-11-15T..", 2002, "2019-2021")."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value if 1870 <= value <= 2100 else None
    match = re.search(r"(?<!\d)(1[89]\d{2}|20\d{2})(?!\d)", str(value or ""))
    return int(match.group(1)) if match else None


def _runtime_minutes(value: Any) -> Optional[float]:
    """Minutes from Cinemeta's runtime text: "161 min", "2h 41min", "2 h", 95."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) if value > 0 else None
    text = str(value or "").strip().lower()
    if not text:
        return None
    hours = re.search(r"(\d+(?:\.\d+)?)\s*h", text)
    mins = re.search(r"(\d+(?:\.\d+)?)\s*m", text)
    if hours or mins:
        total = (float(hours.group(1)) * 60 if hours else 0.0) + (float(mins.group(1)) if mins else 0.0)
        return total or None
    bare = re.fullmatch(r"(\d+(?:\.\d+)?)", text)
    return float(bare.group(1)) if bare else None


def _clean_imdb(value: Any) -> Optional[str]:
    text = str(value or "").strip().lower()
    return text if _IMDB_ID_RE.fullmatch(text) else None


def _as_int(value: Any) -> Optional[int]:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def clean_series_name(label: str) -> str:
    """Collection name from a Wikidata series label.

    "Harry Potter film series" -> "Harry Potter"; "The Dark Knight Trilogy" -> "The Dark
    Knight"; "Star Wars original trilogy" -> "Star Wars"; "Alien (film series)" -> "Alien";
    "Despicable Me franchise" -> "Despicable Me". "Saga" is kept ("The Twilight Saga"),
    like identify.clean_collection_name. Never returns "" for a non-empty label.
    """
    text = " ".join(str(label or "").split())
    if not text:
        return ""
    cleaned, previous = text, None
    while previous != cleaned:
        previous = cleaned
        stripped = _SERIES_SUFFIX_RE.sub("", cleaned).strip(" -–—:,.")
        if stripped:
            cleaned = stripped
    return cleaned or text


def _words(norm: str) -> set:
    return {w for w in norm.split() if w not in _SMALL_WORDS}


def pick_collection(movie_title: str, series: Sequence[dict]) -> Tuple[Optional[str], Optional[int]]:
    """(collection name, TMDB collection id) from Wikidata P179 values, best first.

    ``series`` items: {"label", "types": set of Q-ids, "tmdb_collection": int|None}, in
    Wikidata's order. Preference: a series with a TMDB collection id (P11805) whose name
    is in the movie title, then any series with a TMDB collection id, then a film series /
    trilogy / franchise named in the title, then any other film series. Shared universes
    and studio lists ("Marvel Cinematic Universe", "... Phase One", "DreamWorks Animation
    feature films") are skipped unless Wikidata ties them to a TMDB collection.
    """
    title_words = _words(_norm(movie_title))
    best: Optional[Tuple[int, int, str, Optional[int]]] = None
    for index, item in enumerate(series):
        label = str(item.get("label") or "").strip()
        if not label or re.fullmatch(r"Q\d+", label):
            continue
        name = clean_series_name(label)
        types = set(item.get("types") or ())
        coll = item.get("tmdb_collection")
        name_words = _words(_norm(name))
        in_title = bool(name_words) and name_words <= title_words
        if coll:
            tier = 0 if in_title else 1
        elif _NOT_COLLECTION_RE.search(label):
            continue
        elif in_title and types & (_WD_FILM_SERIES | _WD_FRANCHISE):
            tier = 2
        elif types & _WD_FILM_SERIES:
            tier = 3
        else:
            continue
        key = (tier, index, name, coll)
        if best is None or key[:2] < best[:2]:
            best = key
    if best is None:
        return None, None
    return best[2], best[3]


# ---------------------------------------------------------------------------
# Movies
# ---------------------------------------------------------------------------

class KeylessLookup(_Guarded):
    """Identify movies online without API keys. Drop-in for ``online.Lookup``.

    ``identify(parsed, duration_s=None)`` returns {"tmdb_id", "imdb_id", "title", "year",
    "collection", "collection_id", "confidence"} or None, never raises. ``collection`` is
    already clean ("Harry Potter"); ``collection_id`` is the TMDB collection id when
    Wikidata knows it. Attributes read by cli: ``errors`` (list of plain-English
    problems), ``disabled_reason`` (set when no search source is left) and
    ``fanart_disabled_reason`` (always None: there is no fanart.tv here).
    """

    def __init__(self, http_get: Optional[HttpGet] = None, cache_dir: Optional[str] = None,
                 min_interval: float = MIN_INTERVAL_S, *, max_failures: int = MAX_FAILURES,
                 cache_max_age_days: Optional[float] = MOVIE_CACHE_DAYS,
                 use_wikidata: bool = True):
        super().__init__(max_failures)
        self.http = _Http(http_get, cache_dir, "keyless", min_interval, cache_max_age_days)
        self.fanart_disabled_reason: Optional[str] = None
        self.use_wikidata = bool(use_wikidata)
        self.lookups = 0

    # -- public ------------------------------------------------------------------
    def identify(self, parsed: ParsedName, duration_s: Optional[float] = None
                 ) -> Optional[dict]:
        """Find a parsed folder/file name. See the class docstring for the answer."""
        title = (getattr(parsed, "title", "") or "").strip() if parsed is not None else ""
        if not title or self.disabled_reason:
            return None
        with self._glock:
            self.lookups += 1
        try:
            return self._identify(title, getattr(parsed, "year", None), duration_s)
        except Exception as exc:  # never raise out of identify
            self._note(f"The free online lookup had an unexpected problem with \"{title}\": "
                       f"{type(exc).__name__}: {exc}")
            return None

    def identify_imdb(self, imdb_id: str, duration_s: Optional[float] = None) -> Optional[dict]:
        """The identify() dict for a known IMDb id (confidence "high"), or None."""
        imdb = _clean_imdb(imdb_id)
        if not imdb or self.disabled_reason:
            return None
        try:
            meta = self._cinemeta_meta(imdb)
            if not meta:
                return None
            cand = {"imdb_id": imdb, "title": str(meta.get("name") or "").strip() or None,
                    "year": _year_of(meta.get("year") or meta.get("releaseInfo")
                                     or meta.get("released"))}
            return self._describe(cand, "high", duration_s, meta=meta)
        except Exception as exc:  # never raise
            self._note(f"The free online lookup had an unexpected problem with {imdb}: "
                       f"{type(exc).__name__}: {exc}")
            return None

    def describe(self, imdb_id: str, confidence: str = "high",
                 duration_s: Optional[float] = None) -> Optional[dict]:
        """Like online.Lookup.describe, but keyed by IMDb id (keyless has no TMDB search)."""
        result = self.identify_imdb(imdb_id, duration_s)
        if result and confidence in _online._CONF_ORDER:
            result["confidence"] = _online._cap(result["confidence"], confidence)
        return result

    # -- search ------------------------------------------------------------------
    def _identify(self, title: str, year: Optional[int], duration_s: Optional[float]
                  ) -> Optional[dict]:
        readings: List[Tuple[str, Optional[int]]] = [(title, year)]
        lead = _LEADING_YEAR_RE.match(title)
        if year is None and lead and 1900 <= int(lead.group(1)) <= time.localtime().tm_year + 1:
            readings.append((lead.group(2).strip(), int(lead.group(1))))   # "2018 Tomb Raider"

        best: Optional[Tuple[float, List[Any], Optional[int]]] = None
        searched: Dict[str, List[dict]] = {}
        for read_title, read_year in readings:
            query = _search_query(read_title)
            if not query:
                continue
            ranked = self._rank(read_title, read_year, self._search(query, searched, "imdb"))
            if not ranked:
                ranked = self._rank(read_title, read_year,
                                    self._search(query, searched, "cinemeta"))
            if ranked and (best is None or ranked[0].score > best[0]):
                best = (ranked[0].score, ranked, read_year)
        if best is None:
            return None
        _, ranked, used_year = best
        confidence = _online._confidence(ranked, used_year is not None)
        return self._describe(ranked[0].row, confidence, duration_s)

    def _search(self, query: str, done: Dict[str, List[dict]], source: str) -> List[dict]:
        """Candidates {"imdb_id","title","year","kind","rank"} from one search source."""
        key = source + ":" + query
        if key not in done:
            if source == "imdb":
                done[key] = self._call("imdb", lambda: self._imdb_search(query), []) or []
            else:
                done[key] = self._call("cinemeta", lambda: self._cinemeta_search(query), []) or []
        return done[key]

    def _imdb_search(self, query: str) -> List[dict]:
        url = IMDB_SUGGEST_URL.format(query=urllib.parse.quote(query, safe=""))
        data = self.http.get_json(url, SOURCE_NAMES["imdb"])
        out = []
        for row in (data.get("d") if isinstance(data, dict) else None) or []:
            if not isinstance(row, dict):
                continue
            imdb = _clean_imdb(row.get("id"))
            kind = str(row.get("qid") or "") or _IMDB_LABEL_TO_QID.get(
                str(row.get("q") or "").strip().lower(), "")
            if not imdb or kind not in _IMDB_KIND_PENALTY or not row.get("l"):
                continue
            out.append({"imdb_id": imdb, "title": str(row["l"]).strip(),
                        "year": _year_of(row.get("y")), "kind": kind,
                        "rank": _as_int(row.get("rank"))})
        return out

    def _cinemeta_search(self, query: str) -> List[dict]:
        url = CINEMETA_SEARCH_URL.format(query=urllib.parse.quote(query, safe=""))
        data = self.http.get_json(url, SOURCE_NAMES["cinemeta"])
        out = []
        for position, meta in enumerate((data.get("metas") if isinstance(data, dict)
                                         else None) or []):
            if not isinstance(meta, dict) or str(meta.get("type") or "movie") != "movie":
                continue
            imdb = _clean_imdb(meta.get("imdb_id") or meta.get("id"))
            if not imdb or not meta.get("name"):
                continue
            out.append({"imdb_id": imdb, "title": str(meta["name"]).strip(),
                        "year": _year_of(meta.get("releaseInfo") or meta.get("year")),
                        "kind": "movie", "rank": None, "position": position})
        return out

    def _rank(self, title: str, year: Optional[int], candidates: List[dict]) -> List[Any]:
        """online.best_match scoring (title, sequel numbers, year) + type and popularity."""
        parsed_norm = _norm(title)
        if not parsed_norm:
            return []
        scored, seen = [], set()
        for cand in candidates:
            imdb = cand["imdb_id"]
            if imdb in seen:
                continue
            row = {"id": int(imdb[2:]), "title": cand["title"],
                   "release_date": str(cand["year"]) if cand.get("year") else ""}
            item = _online._score_row(parsed_norm, year, row, None)
            if item is None or item.similarity < _online._MIN_SIMILARITY:
                continue
            seen.add(imdb)
            item.row = cand
            item.score = round(item.score + _IMDB_KIND_PENALTY.get(cand.get("kind"), 0.0)
                               + _online._W_POPULAR * _popularity(cand), 6)
            scored.append(item)
        scored.sort(key=lambda s: (-s.score, s.row.get("rank") or 10 ** 9,
                                   s.row.get("position", 0), s.tmdb_id))
        return scored

    # -- details -------------------------------------------------------------------
    def _cinemeta_meta(self, imdb_id: str) -> dict:
        def run() -> dict:
            data = self.http.get_json(CINEMETA_META_URL.format(imdb_id=imdb_id),
                                      SOURCE_NAMES["cinemeta"])
            meta = data.get("meta") if isinstance(data, dict) else None
            return meta if isinstance(meta, dict) else {}
        return self._call("cinemeta", run, {}) or {}

    def _describe(self, cand: dict, confidence: str, duration_s: Optional[float],
                  meta: Optional[dict] = None) -> Optional[dict]:
        imdb = cand["imdb_id"]
        if meta is None:
            meta = self._cinemeta_meta(imdb)
        fit = _online.runtime_fit(_runtime_minutes(meta.get("runtime")), duration_s)
        if fit == "mismatch":
            confidence = "low"
        elif fit == "close":
            confidence = _online._cap(confidence, "medium")
        tmdb_id = _as_int(meta.get("moviedb_id"))
        title = cand.get("title") or str(meta.get("name") or "").strip() or None
        year = cand.get("year") or _year_of(meta.get("year") or meta.get("releaseInfo"))
        collection, collection_id = None, None
        if confidence == "high" and self.use_wikidata:   # identify.py only uses "high"
            facts = self._wikidata(imdb)
            tmdb_id = tmdb_id or facts.get("tmdb_id")
            collection, collection_id = pick_collection(title or "", facts.get("series") or [])
        return {
            "tmdb_id": tmdb_id,
            "imdb_id": imdb,
            "title": title,
            "year": year,
            "collection": collection,
            "collection_id": collection_id,
            "confidence": confidence if confidence in _online._CONF_ORDER else "low",
        }

    def _wikidata(self, imdb_id: str) -> dict:
        """{"tmdb_id": int|None, "series": [{"label","types","tmdb_collection"}]} ({} on trouble)."""
        imdb = _clean_imdb(imdb_id)
        if not imdb:
            return {}
        query = (
            "SELECT ?item ?tmdb ?series ?seriesLabel ?seriesType ?coll WHERE {\n"
            f"  ?item wdt:P345 \"{imdb}\" .\n"
            "  OPTIONAL { ?item wdt:P4947 ?tmdb . }\n"
            "  OPTIONAL { ?item p:P179 ?st . ?st ps:P179 ?series .\n"
            "    FILTER NOT EXISTS { ?st wikibase:rank wikibase:DeprecatedRank . }\n"
            "    OPTIONAL { ?series wdt:P31 ?seriesType . }\n"
            "    OPTIONAL { ?series wdt:P11805 ?coll . } }\n"
            "  SERVICE wikibase:label { bd:serviceParam wikibase:language \"en,mul\". }\n"
            "}")
        url = (WIKIDATA_SPARQL_URL + "?format=json&query="
               + urllib.parse.quote(query, safe=""))

        def run() -> dict:
            data = self.http.get_json(url, SOURCE_NAMES["wikidata"],
                                      {"Accept": "application/sparql-results+json"})
            return parse_wikidata(data)
        return self._call("wikidata", run, {}) or {}

    def _after_source_off(self) -> None:
        if "imdb" in self.source_off and "cinemeta" in self.source_off and not self.disabled_reason:
            self.disabled_reason = ("The free online lookup stopped: neither IMDb search nor "
                                    "Cinemeta could be reached. " + self.source_off["imdb"])


def _popularity(cand: dict) -> float:
    """0..1 from IMDb's popularity rank (rank 1 = 1.0, 1,000 ~ 0.54, 1,000,000 ~ 0.08)."""
    rank = cand.get("rank")
    if rank:
        return max(0.0, min(1.0, 1.0 - math.log10(max(1, rank)) / 6.5))
    position = cand.get("position")
    if isinstance(position, int):          # Cinemeta: earlier results are more relevant
        return max(0.0, 0.5 - 0.05 * position)
    return 0.0


def parse_wikidata(data: Any) -> dict:
    """SPARQL JSON -> {"tmdb_id", "series": [{"label","types","tmdb_collection"}]} (first seen order)."""
    bindings = (((data or {}).get("results") or {}).get("bindings")
                if isinstance(data, dict) else None) or []
    tmdb_id: Optional[int] = None
    series: Dict[str, dict] = {}
    for row in bindings:
        if not isinstance(row, dict):
            continue

        def val(name: str) -> str:
            cell = row.get(name)
            return str(cell.get("value") or "") if isinstance(cell, dict) else ""
        tmdb_id = tmdb_id or _as_int(val("tmdb"))
        uri = val("series")
        if not uri:
            continue
        entry = series.setdefault(uri, {"label": val("seriesLabel"), "types": set(),
                                        "tmdb_collection": None})
        kind = val("seriesType").rsplit("/", 1)[-1]
        if kind:
            entry["types"].add(kind)
        entry["tmdb_collection"] = entry["tmdb_collection"] or _as_int(val("coll"))
    return {"tmdb_id": tmdb_id, "series": list(series.values())}


def build_lookup(cache_dir: Optional[str] = None, http_get: Optional[HttpGet] = None
                 ) -> KeylessLookup:
    """A KeylessLookup (same call shape as online.build_lookup, minus the keys)."""
    return KeylessLookup(http_get=http_get, cache_dir=cache_dir)


# ---------------------------------------------------------------------------
# TV: TVmaze
# ---------------------------------------------------------------------------

def split_show_name(name: str) -> Tuple[str, Optional[int], Optional[str], Dict[str, str]]:
    """("The Office", 2005, "US", {"tvdb": "73244"}) from a folder name.

    Understands "{tvdb-73244}" / "[imdb-tt0386676]" / "{tvmaze-526}" tags, a trailing
    "(2005)" or " 2005", and a trailing country "(US)" / " UK" (UK -> "GB", TVmaze's code).
    """
    text = " ".join(str(name or "").replace("_", " ").split())
    ids: Dict[str, str] = {}
    for match in _TV_ID_TAG_RE.finditer(text):
        kind = match.group(1).lower()
        kind = "tvdb" if kind.startswith(("tvdb", "thetvdb")) else \
            "imdb" if kind.startswith("imdb") else "tvmaze"
        ids.setdefault(kind, match.group(2).lower())
    text = " ".join(_TV_ID_TAG_RE.sub(" ", text).split())
    year: Optional[int] = None
    country: Optional[str] = None
    for _ in range(2):          # "The Office (US) (2005)" and "The Office (2005) (US)"
        y = _TV_YEAR_RE.search(text)
        if y and year is None and y.start() > 0:
            year = int(y.group(1) or y.group(2))
            text = text[:y.start()].strip()
            continue
        c = _TV_COUNTRY_RE.search(text)
        if c and country is None and c.start() > 0:
            code = _COUNTRY_CODES.get((c.group(1) or c.group(2)).lower())
            if code:
                country = code
                text = text[:c.start()].strip()
                continue
        break
    return text.strip(" -–—:,."), year, country, ids


def _show_country(show: dict) -> Optional[str]:
    for key in ("network", "webChannel"):
        place = show.get(key)
        country = place.get("country") if isinstance(place, dict) else None
        if isinstance(country, dict) and country.get("code"):
            return str(country["code"]).upper()
    return None


def _show_dict(show: dict, confidence: str = "high") -> Optional[dict]:
    """TVmaze show -> {"id","name","year","tvdb_id","imdb_id","country","confidence"}."""
    show_id = _as_int(show.get("id")) if isinstance(show, dict) else None
    if not show_id:
        return None
    ext = show.get("externals") if isinstance(show.get("externals"), dict) else {}
    return {
        "id": show_id,
        "name": str(show.get("name") or "").strip() or None,
        "year": _year_of(show.get("premiered")),
        "tvdb_id": _as_int(ext.get("thetvdb")),
        "imdb_id": _clean_imdb(ext.get("imdb")),
        "country": _show_country(show),
        "confidence": confidence,
    }


class TvMaze(_Guarded):
    """TV show lookup on TVmaze (free, no key). Methods never raise: problems go to errors.

    - ``search_show(name, year=None)`` -> {"id","name","year","tvdb_id","imdb_id",
      "country","confidence"} or None. ``name`` may carry a year, a country or an id tag:
      "The Office (US)", "Doctor Who (2005)", "Breaking Bad {tvdb-81189}".
    - ``episodes(show_id)`` -> [{"season","number","name","airdate","type"}] (specials
      included with number None; type "regular" / "significant_special" / ...).
    - ``episode_titles(show_id)`` -> {(season, number): title} for numbered episodes.

    Requests are at least 0.5 s apart (TVmaze allows 20 calls per 10 s per IP address);
    a smaller positive ``min_interval`` is raised to that, 0 turns spacing off (tests).
    """

    def __init__(self, http_get: Optional[HttpGet] = None, cache_dir: Optional[str] = None,
                 min_interval: float = TVMAZE_MIN_INTERVAL_S, *,
                 max_failures: int = MAX_FAILURES,
                 cache_max_age_days: Optional[float] = TV_CACHE_DAYS):
        super().__init__(max_failures)
        self.http = _Http(http_get, cache_dir, "tvmaze", min_interval, cache_max_age_days)

    def _get(self, path: str, params: Sequence[Tuple[str, Any]] = ()) -> Optional[Any]:
        url = _online.build_url(TVMAZE_BASE, path, params)
        return self.http.get_json(url, SOURCE_NAMES["tvmaze"])

    def _after_source_off(self) -> None:
        if "tvmaze" in self.source_off and not self.disabled_reason:
            self.disabled_reason = "TV show lookup stopped: " + self.source_off["tvmaze"]

    # -- shows -------------------------------------------------------------------
    def search_show(self, name: str, year: Optional[int] = None) -> Optional[dict]:
        try:
            return self._search_show(name, year)
        except Exception as exc:  # never raise
            self._note(f"TV show lookup had an unexpected problem with \"{name}\": "
                       f"{type(exc).__name__}: {exc}")
            return None

    def lookup_show(self, tvdb_id: Any = None, imdb_id: Any = None,
                    tvmaze_id: Any = None) -> Optional[dict]:
        """A show by a known id (TVmaze, TheTVDB or IMDb), or None."""
        try:
            if _as_int(tvmaze_id):
                data = self._call("tvmaze", lambda: self._get(f"shows/{_as_int(tvmaze_id)}"))
            elif _as_int(tvdb_id):
                data = self._call("tvmaze", lambda: self._get(
                    "lookup/shows", [("thetvdb", _as_int(tvdb_id))]))
            elif _clean_imdb(imdb_id):
                data = self._call("tvmaze", lambda: self._get(
                    "lookup/shows", [("imdb", _clean_imdb(imdb_id))]))
            else:
                return None
            return _show_dict(data) if isinstance(data, dict) else None
        except Exception as exc:  # never raise
            self._note(f"TV show lookup had an unexpected problem: {type(exc).__name__}: {exc}")
            return None

    def _search_show(self, name: str, year: Optional[int]) -> Optional[dict]:
        title, name_year, country, ids = split_show_name(name)
        if ids:
            found = self.lookup_show(tvdb_id=ids.get("tvdb"), imdb_id=ids.get("imdb"),
                                     tvmaze_id=ids.get("tvmaze"))
            if found:
                return found
        year = year or name_year
        query = _search_query(title)
        if not query:
            return None
        data = self._call("tvmaze", lambda: self._get("search/shows", [("q", query)]))
        rows = [r.get("show") for r in data if isinstance(r, dict)] if isinstance(data, list) else []
        want = _norm(title)
        scored = []
        for position, show in enumerate(rows):
            if not isinstance(show, dict) or not _as_int(show.get("id")):
                continue
            cand = _norm(str(show.get("name") or ""))
            sim = _online._similarity(want, cand)
            if sim < _online._MIN_SIMILARITY:
                continue
            score = 0.6 * sim + (0.1 if sim >= 1.0 else 0.0)
            show_year = _year_of(show.get("premiered"))
            year_diff = abs(show_year - year) if (show_year and year) else None
            if year_diff is not None:
                score += 0.3 if year_diff == 0 else 0.2 if year_diff == 1 else -0.2
            show_country = _show_country(show)
            if country:
                score += 0.25 if show_country == country else -0.15
            weight = max(0.0, min(100.0, float(show.get("weight") or 0)))
            score += 0.1 * weight / 100.0 + 0.02 * max(0, 10 - position) / 10.0
            scored.append((round(score, 6), position, sim, year_diff, show))
        if not scored:
            return None
        scored.sort(key=lambda s: (-s[0], s[1]))
        best_score, _, sim, year_diff, show = scored[0]
        margin = best_score - scored[1][0] if len(scored) > 1 else 1.0
        if sim < 0.75 or margin < 0.05 or (year and year_diff is not None and year_diff > 1):
            confidence = "low"
        elif sim >= 0.9 and margin >= 0.15 and (year is None or year_diff == 0):
            confidence = "high"
        else:
            confidence = "medium"
        return _show_dict(show, confidence)

    # -- episodes ------------------------------------------------------------------
    def episodes(self, show_id: Any) -> List[dict]:
        sid = _as_int(show_id)
        if not sid:
            return []
        try:
            data = self._call("tvmaze", lambda: self._get(f"shows/{sid}/episodes",
                                                          [("specials", 1)]))
            out = []
            for ep in data if isinstance(data, list) else []:
                if not isinstance(ep, dict):
                    continue
                season = ep.get("season")
                number = ep.get("number")
                out.append({
                    "season": season if isinstance(season, int) else _as_int(season),
                    "number": number if isinstance(number, int) else None,
                    "name": str(ep.get("name") or "").strip() or None,
                    "airdate": str(ep.get("airdate") or "").strip() or None,
                    "type": str(ep.get("type") or "regular"),
                })
            return out
        except Exception as exc:  # never raise
            self._note(f"TV episode lookup had an unexpected problem: {type(exc).__name__}: {exc}")
            return []

    def episode_titles(self, show_id: Any) -> Dict[Tuple[int, int], str]:
        """{(season, episode number): title} for numbered episodes (specials without a number
        are left out: TVmaze does not give them Plex's Season 00 numbers)."""
        titles: Dict[Tuple[int, int], str] = {}
        for ep in self.episodes(show_id):
            if isinstance(ep.get("season"), int) and isinstance(ep.get("number"), int) \
                    and ep.get("name"):
                titles.setdefault((ep["season"], ep["number"]), ep["name"])
        return titles
