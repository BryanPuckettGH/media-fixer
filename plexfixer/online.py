"""Online movie lookup: TMDB (themoviedb.org) and fanart.tv.

Not used by default in phase 1. When it is used, it only READS from the two
web services and returns ids, titles and artwork URLs; it never downloads
artwork and never writes anything except optional JSON cache files inside the
``cache_dir`` the caller chooses (the report/cache folder, never the library).

Main pieces:

- ``load_config(project_dir)``: API keys from ``config.local.json`` and/or
  environment variables.
- ``TmdbClient`` / ``FanartClient``: tiny urllib clients with an injectable
  ``http_get(url, headers) -> (status, bytes)``, a 429/5xx retry (3 tries with
  back-off), a minimum interval between requests and an optional disk cache.
- ``best_match(parsed, results)``: picks the right TMDB search result for a
  parsed folder/file name and says how sure it is.
- ``choose_artwork(tmdb_movie, fanart)``: art type -> image URL.
- ``Lookup``: ties it together (``identify(parsed)`` -> ids, title, year,
  collection, confidence).

Standard library only, Python 3.9+, thread-safe (threads only).
"""
from __future__ import annotations

import difflib
import hashlib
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
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from plexfixer import __version__
from plexfixer.models import ART_TYPES, ParsedName

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

CONFIG_FILENAME = "config.local.json"
# config.local.json key -> environment variable that overrides it
CONFIG_KEYS = {
    "tmdb_api_key": "PLEXFIXER_TMDB_KEY",
    "tmdb_read_token": "PLEXFIXER_TMDB_TOKEN",
    "fanart_api_key": "PLEXFIXER_FANART_KEY",
}

TMDB_API_BASE = "https://api.themoviedb.org/3"
TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p/original"
FANART_API_BASE = "https://webservice.fanart.tv/v3"

HTTP_TIMEOUT_S = 20.0
MAX_TRIES = 3                      # first try + 2 retries
RETRY_DELAYS_S = (1.0, 2.0)        # wait before try 2 and try 3
MAX_RESPONSE_BYTES = 20_000_000
USER_AGENT = "PlexFixer/%s (personal movie library tool)" % __version__

# fanart.tv list key(s) for each art type, best first (HD before the old SD lists).
FANART_KEYS = {
    "clearlogo": ("hdmovielogo", "movielogo"),
    "clearart": ("hdmovieclearart", "movieart"),
    "discart": ("moviedisc",),
    "banner": ("moviebanner",),
    "landscape": ("moviethumb",),
}
FANART_POSTER_KEY = "movieposter"
FANART_BACKGROUND_KEY = "moviebackground"

# Language codes that mean "no text on the image".
_TEXTLESS_LANGS = {"", "00", "xx", "null", "none", "zxx"}

# best_match scoring weights (see best_match() for the full rule).
_W_TITLE = 0.6          # * title similarity (0..1)
_W_EXACT = 0.1          # bonus when the normalised titles are identical
_P_NUMBERS = 0.15       # penalty when sequel numbers differ ("Panda" vs "Panda 2")
_YEAR_EXACT = 0.3
_YEAR_NEAR = 0.2        # release year off by one (regional release dates)
_YEAR_OTHER = -0.2
_W_POPULAR = 0.1        # * popularity (0..1, log scale): a small tie-breaker only
_RUNTIME_MATCH = 0.05
_RUNTIME_MISMATCH = -0.2
_MIN_SIMILARITY = 0.5   # below this a result is not considered at all
_TIE_MARGIN = 0.05      # top two closer than this -> "low"
_MEDIUM_MARGIN = 0.08
_HIGH_MARGIN = 0.15
_CONF_ORDER = {"low": 0, "medium": 1, "high": 2}


# ---------------------------------------------------------------------------
# Errors and the "how to get keys" help text
# ---------------------------------------------------------------------------

class OnlineError(RuntimeError):
    """A web request failed. The message is plain English and never contains a key."""


class AuthError(OnlineError):
    """The service did not accept the API key (HTTP 401/403)."""


class MissingKeysError(ValueError):
    """No API key was configured for a client. The message explains how to get one."""


def default_project_dir() -> str:
    """The Plex Fixer project folder (the folder that holds the ``plexfixer`` package)."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def missing_keys_message(missing: Sequence[str] = ("TMDB", "fanart.tv"),
                         project_dir: Optional[str] = None) -> str:
    """Plain-English help: which key is missing, how to get free keys, where to put them."""
    folder = project_dir or default_project_dir()
    what = " and ".join(missing) if missing else "TMDB and fanart.tv"
    return (
        f"The online movie lookup needs a free {what} key, and none was found.\n"
        "\n"
        "1. TMDB (The Movie Database) - free:\n"
        "   - Make a free account at https://www.themoviedb.org/signup\n"
        "   - Open your account Settings -> API (https://www.themoviedb.org/settings/api),\n"
        "     ask for a developer key (\"Personal\" use is fine) and copy the \"API Key\"\n"
        "     (or the longer \"API Read Access Token\").\n"
        "2. fanart.tv personal API key - free:\n"
        "   - Make a free account at https://fanart.tv\n"
        "   - Get your personal API key at https://fanart.tv/get-an-api-key/\n"
        f"3. Put the keys in a file named {CONFIG_FILENAME} in the Plex Fixer project folder\n"
        f"   ({folder}), like this:\n"
        "   {\n"
        "     \"tmdb_api_key\": \"paste your TMDB API key here\",\n"
        "     \"fanart_api_key\": \"paste your fanart.tv key here\"\n"
        "   }\n"
        "   (Or set the environment variables PLEXFIXER_TMDB_KEY, or PLEXFIXER_TMDB_TOKEN for\n"
        "   the read access token, and PLEXFIXER_FANART_KEY.)"
    )


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def _clean_key(value: Any) -> Optional[str]:
    """A usable key string, or None for empty values and copied placeholders."""
    if value is None:
        return None
    text = str(value).strip().strip('"').strip()
    low = text.lower()
    if not text or text in ("...", "…") or low.startswith(("<", "paste", "your ", "your_")):
        return None
    return text


def load_config(project_dir: Optional[str] = None,
                environ: Optional[Dict[str, str]] = None) -> Dict[str, Optional[str]]:
    """Read API keys from ``<project_dir>/config.local.json``; env vars override the file.

    Returns ``{"tmdb_api_key", "tmdb_read_token", "fanart_api_key"}`` with None for
    anything missing. Empty values and copied placeholders ("paste your ... here")
    count as missing; an empty environment variable does not override the file.
    A UTF-8 BOM (Windows Notepad) is fine. Raises ValueError with a plain-English
    message when the file exists but is not valid JSON or not a JSON object.
    """
    folder = project_dir or default_project_dir()
    env = os.environ if environ is None else environ
    config: Dict[str, Optional[str]] = {key: None for key in CONFIG_KEYS}
    path = os.path.join(folder, CONFIG_FILENAME)
    if os.path.isfile(path):
        data = _read_config_file(path)
        for key in CONFIG_KEYS:
            config[key] = _clean_key(data.get(key))
    for key, env_name in CONFIG_KEYS.items():
        from_env = _clean_key(env.get(env_name))
        if from_env:
            config[key] = from_env
    return config


def _read_config_file(path: str) -> Dict[str, Any]:
    """Parse config.local.json, raising ValueError with a helpful message on mistakes."""
    try:
        with open(path, encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"{path} is not valid JSON (line {exc.lineno}, column {exc.colno}: {exc.msg}). "
            "Check the quotes, commas and curly braces; the format is "
            '{"tmdb_api_key": "...", "fanart_api_key": "..."}.') from None
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"Could not read {path}: {exc}") from None
    if not isinstance(data, dict):
        raise ValueError(
            f"{path} must contain one JSON object with curly braces, like "
            '{"tmdb_api_key": "...", "fanart_api_key": "..."}.')
    return data


def missing_keys(config: Dict[str, Optional[str]]) -> List[str]:
    """Service names ("TMDB", "fanart.tv") whose key is missing from a load_config() dict."""
    out = []
    if not (config.get("tmdb_api_key") or config.get("tmdb_read_token")):
        out.append("TMDB")
    if not config.get("fanart_api_key"):
        out.append("fanart.tv")
    return out


# ---------------------------------------------------------------------------
# HTTP core
# ---------------------------------------------------------------------------

HttpGet = Callable[[str, Dict[str, str]], Tuple[int, bytes]]


def _sleep(seconds: float) -> None:
    """Sleep (a module-level hook so tests can patch it)."""
    time.sleep(seconds)


def urllib_get(url: str, headers: Optional[Dict[str, str]] = None,
               timeout: float = HTTP_TIMEOUT_S) -> Tuple[int, bytes]:
    """Default transport: GET with urllib. Returns (status, body) for any HTTP answer.

    Network problems (no internet, DNS, timeout, certificates) raise OnlineError.
    """
    req = urllib.request.Request(url, headers=dict(headers or {}), method="GET")
    host = urllib.parse.urlsplit(url).netloc
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read(MAX_RESPONSE_BYTES)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(MAX_RESPONSE_BYTES)
        except Exception:  # the error body is optional
            body = b""
        return int(exc.code), body or b""
    except (urllib.error.URLError, OSError) as exc:
        reason = str(getattr(exc, "reason", exc))
        hint = ""
        if "CERTIFICATE_VERIFY_FAILED" in reason:
            hint = (" Python cannot check the website's security certificate. On a Mac, open "
                    "Applications > Python 3.x and double-click \"Install Certificates.command\".")
        raise OnlineError(f"Could not reach {host}: {reason}.{hint}") from None


def build_url(base: str, path: str, params: Iterable[Tuple[str, Any]]) -> str:
    """URL with properly percent-encoded query (UTF-8; "&" -> %26, ":" -> %3A, " " -> %20).

    Parameters whose value is None are left out. Commas stay readable
    ("append_to_response=external_ids,images").
    """
    query = [(k, str(v)) for k, v in params if v is not None]
    url = base.rstrip("/") + "/" + path.lstrip("/")
    if query:
        url += "?" + urllib.parse.urlencode(query, quote_via=urllib.parse.quote, safe=",")
    return url


def redact_url(url: str) -> str:
    """The URL without ``api_key`` / ``client_key`` (for cache keys and messages)."""
    parts = urllib.parse.urlsplit(url)
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
             if k.lower() not in ("api_key", "client_key")]
    new_query = urllib.parse.urlencode(query, quote_via=urllib.parse.quote, safe=",")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, new_query, ""))


_MISS = object()  # cache sentinel: "not cached" (None means "cached 404")


class _ApiClient:
    """Shared request logic: rate limit, retries, JSON decoding and the disk cache."""

    service = "the online service"
    cache_subdir = "online"
    key_hint = "the key"

    def __init__(self, http_get: Optional[HttpGet], cache_dir: Optional[str],
                 min_interval: float, cache_max_age_days: Optional[float]):
        self._http_get: HttpGet = http_get or urllib_get
        self._cache_dir = os.path.join(cache_dir, self.cache_subdir) if cache_dir else None
        self._min_interval = max(0.0, float(min_interval or 0.0))
        self._max_age_s = (None if cache_max_age_days is None
                           else float(cache_max_age_days) * 86400.0)
        self._lock = threading.Lock()
        self._next_ok = 0.0

    # -- public-ish helper ---------------------------------------------------
    def get_json(self, url: str, headers: Dict[str, str]) -> Optional[Any]:
        """Decoded JSON for a 200 answer, None for 404; anything else raises OnlineError."""
        key_url = redact_url(url)
        cached = self._cache_read(key_url)
        if cached is not _MISS:
            return cached
        status, body = self._request(url, headers)
        if status == 404:
            self._cache_write(key_url, 404, None)
            return None
        if status in (401, 403):
            raise AuthError(
                f"{self.service} did not accept {self.key_hint} (HTTP {status}). Check it in "
                f"{CONFIG_FILENAME} in the Plex Fixer project folder.")
        if status != 200:
            raise OnlineError(f"{self.service} answered HTTP {status} for {key_url}.")
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise OnlineError(
                f"{self.service} sent an answer that is not valid JSON for {key_url}.") from None
        self._cache_write(key_url, 200, data)
        return data

    # -- requests --------------------------------------------------------------
    def _request(self, url: str, headers: Dict[str, str]) -> Tuple[int, bytes]:
        """One GET with up to MAX_TRIES tries for 429, 5xx and network errors."""
        problem = ""
        for attempt in range(MAX_TRIES):
            if attempt:
                _sleep(RETRY_DELAYS_S[min(attempt - 1, len(RETRY_DELAYS_S) - 1)])
            self._throttle()
            try:
                status, body = self._http_get(url, dict(headers))
            except OnlineError as exc:
                problem = str(exc)
                continue
            except OSError as exc:
                problem = f"Could not reach {self.service}: {exc}."
                continue
            status = int(status)
            if status == 429:
                problem = (f"{self.service} kept saying it is too busy (HTTP 429, "
                           f"\"too many requests\") after {MAX_TRIES} tries. Wait a minute "
                           "and run the online lookup again.")
                continue
            if 500 <= status < 600:
                problem = (f"{self.service} had a problem on its side (HTTP {status}) after "
                           f"{MAX_TRIES} tries. Try again later.")
                continue
            return status, body if body is not None else b""
        if problem.startswith("Could not reach"):
            problem += f" Tried {MAX_TRIES} times; check the internet connection."
        raise OnlineError(problem)

    def _throttle(self) -> None:
        """Wait so that requests are at least min_interval seconds apart (all threads)."""
        if self._min_interval <= 0:
            return
        with self._lock:
            now = time.monotonic()
            wait = self._next_ok - now
            if wait > 0:
                _sleep(wait)
                now += wait
            self._next_ok = now + self._min_interval

    # -- disk cache ----------------------------------------------------------------
    def _cache_path(self, key_url: str) -> str:
        digest = hashlib.sha1(key_url.encode("utf-8")).hexdigest()
        return os.path.join(self._cache_dir or "", digest + ".json")

    def _cache_read(self, key_url: str) -> Any:
        """Cached JSON (None for a cached 404) or _MISS. Broken/old files are ignored."""
        if not self._cache_dir:
            return _MISS
        try:
            with open(self._cache_path(key_url), encoding="utf-8") as fh:
                entry = json.load(fh)
        except (OSError, ValueError):
            return _MISS
        if not isinstance(entry, dict) or entry.get("url") != key_url:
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

    def _cache_write(self, key_url: str, status: int, data: Any) -> None:
        """Atomically store one answer (temp file + os.replace). Failures are ignored."""
        if not self._cache_dir:
            return
        entry = {"url": key_url, "status": status, "fetched_at": time.time(), "data": data}
        tmp_path = None
        try:
            os.makedirs(self._cache_dir, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=self._cache_dir)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(entry, fh, ensure_ascii=False, sort_keys=True)
            os.replace(tmp_path, self._cache_path(key_url))
            tmp_path = None
        except (OSError, TypeError, ValueError):
            pass  # the cache is only an optimisation
        finally:
            if tmp_path:
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass


# ---------------------------------------------------------------------------
# TMDB
# ---------------------------------------------------------------------------

def _looks_like_read_token(key: str) -> bool:
    """True for a TMDB v4 "API Read Access Token" (a JWT: eyJ...x.y.z)."""
    return key.startswith("eyJ") and key.count(".") == 2 and len(key) > 60


class TmdbClient(_ApiClient):
    """themoviedb.org API v3 endpoints.

    Give a v3 ``api_key`` (sent as the ``api_key`` query parameter) or a v4
    ``read_token`` (sent as ``Authorization: Bearer``). With both, the read token
    is used because it keeps the key out of URLs. A read token pasted into the
    api_key field is recognised and sent as a Bearer header.
    """

    service = "TMDB (themoviedb.org)"
    cache_subdir = "tmdb"
    key_hint = "the TMDB key (tmdb_api_key / tmdb_read_token)"

    def __init__(self, api_key: Optional[str] = None, read_token: Optional[str] = None,
                 http_get: Optional[HttpGet] = None, cache_dir: Optional[str] = None,
                 min_interval: float = 0.05, *, language: str = "en-US",
                 cache_max_age_days: Optional[float] = 30.0):
        api_key = _clean_key(api_key)
        read_token = _clean_key(read_token)
        if api_key and not read_token and _looks_like_read_token(api_key):
            api_key, read_token = None, api_key
        if not api_key and not read_token:
            raise MissingKeysError(missing_keys_message(["TMDB"]))
        super().__init__(http_get, cache_dir, min_interval, cache_max_age_days)
        self._api_key = None if read_token else api_key
        self._read_token = read_token
        self.language = language or "en-US"

    @property
    def auth_mode(self) -> str:
        """"v4" (Bearer header) or "v3" (api_key query parameter)."""
        return "v4" if self._read_token else "v3"

    def _get(self, path: str, params: Sequence[Tuple[str, Any]]) -> Optional[Any]:
        """GET a TMDB path with auth added; JSON or None for 404."""
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
        all_params = list(params)
        if self._read_token:
            headers["Authorization"] = "Bearer " + self._read_token
        else:
            all_params.append(("api_key", self._api_key))
        return self.get_json(build_url(TMDB_API_BASE, path, all_params), headers)

    def _image_languages(self) -> str:
        """include_image_language value: the UI language, English and textless images."""
        lang = self.language.split("-")[0].lower() or "en"
        return "en,null" if lang == "en" else f"{lang},en,null"

    def search_movie(self, title: str, year: Optional[int] = None) -> List[dict]:
        """Search results (first page, adult titles excluded); year filters when given."""
        data = self._get("search/movie", [
            ("query", title), ("include_adult", "false"), ("language", self.language),
            ("page", 1), ("year", int(year) if year else None)])
        results = data.get("results") if isinstance(data, dict) else None
        return [r for r in results if isinstance(r, dict)] if isinstance(results, list) else []

    def movie(self, tmdb_id: int) -> dict:
        """Movie details with external_ids and images ({} when TMDB has no such movie)."""
        data = self._get(f"movie/{int(tmdb_id)}", [
            ("append_to_response", "external_ids,images"),
            ("include_image_language", self._image_languages()),
            ("language", self.language)])
        return data if isinstance(data, dict) else {}

    def find_imdb(self, imdb_id: str) -> Optional[int]:
        """TMDB id for an IMDb id ("tt0441773"), or None (also None for a malformed id)."""
        imdb = (imdb_id or "").strip().lower()
        if not re.fullmatch(r"tt\d{5,10}", imdb):
            return None
        data = self._get(f"find/{imdb}", [("external_source", "imdb_id")])
        rows = data.get("movie_results") if isinstance(data, dict) else None
        for row in rows or []:
            tid = _as_int(row.get("id")) if isinstance(row, dict) else None
            if tid:
                return tid
        return None

    def collection(self, collection_id: int) -> dict:
        """Collection details (name, parts, images); {} when not found."""
        data = self._get(f"collection/{int(collection_id)}", [("language", self.language)])
        return data if isinstance(data, dict) else {}


# ---------------------------------------------------------------------------
# fanart.tv
# ---------------------------------------------------------------------------

class FanartClient(_ApiClient):
    """fanart.tv API v3 (movies). The key goes in the ``api_key`` query parameter."""

    service = "fanart.tv"
    cache_subdir = "fanart"
    key_hint = "the fanart.tv key (fanart_api_key)"

    def __init__(self, api_key: Optional[str], http_get: Optional[HttpGet] = None,
                 cache_dir: Optional[str] = None, *, min_interval: float = 0.05,
                 cache_max_age_days: Optional[float] = 30.0):
        api_key = _clean_key(api_key)
        if not api_key:
            raise MissingKeysError(missing_keys_message(["fanart.tv"]))
        super().__init__(http_get, cache_dir, min_interval, cache_max_age_days)
        self._api_key = api_key

    def movie_art(self, tmdb_id: Any) -> dict:
        """All artwork lists for a movie (TMDB id, or an IMDb id), {} when there is none.

        Keys include hdmovielogo, hdmovieclearart, moviedisc, moviebanner,
        moviethumb, movieposter, moviebackground; each is a list of
        {id, url, lang, likes}.
        """
        movie_id = "" if tmdb_id is None else urllib.parse.quote(str(tmdb_id).strip(), safe="")
        if not movie_id:
            return {}
        url = build_url(FANART_API_BASE, f"movies/{movie_id}", [("api_key", self._api_key)])
        data = self.get_json(url, {"Accept": "application/json", "User-Agent": USER_AGENT})
        if not isinstance(data, dict) or str(data.get("status", "")).lower() == "error":
            return {}
        return data


# ---------------------------------------------------------------------------
# Title helpers (names.py when available, else a small built-in fallback)
# ---------------------------------------------------------------------------

_ROMAN = {"ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7",
          "viii": "8", "ix": "9", "x": "10"}


_names_cache: List[Any] = []   # [module or None] once resolved


def _names_module():
    """plexfixer.names if it can be imported (another module, may not exist yet).

    Resolved once per process: a failed import is not retried for every comparison.
    """
    if not _names_cache:
        try:
            from plexfixer import names as module  # local import on purpose
        except Exception:  # missing or half-written: use the fallback
            module = None
        _names_cache.append(module)
    return _names_cache[0]


def _fallback_norm(title: str) -> str:
    """Built-in title key: casefold, no accents, & -> and, no apostrophes, roman -> digits.

    A leading single letter is joined to the next word ("X-Men", "X Men" -> "xmen";
    not "a"/"i"). Used for both sides of a comparison, so it only has to be consistent.
    """
    text = unicodedata.normalize("NFKD", title or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    text = text.replace("&", " and ")
    text = re.sub(r"['‘’`´]", "", text)
    tokens = re.sub(r"[\W_]+", " ", text).split()
    if len(tokens) >= 2 and len(tokens[0]) == 1 and tokens[0].isalpha() \
            and tokens[0] not in ("a", "i"):
        tokens = [tokens[0] + tokens[1]] + tokens[2:]
    return " ".join(_ROMAN.get(t, t) for t in tokens)


def _norm(title: str) -> str:
    """Matching key for a title: names.norm_title() when available, else the fallback."""
    names = _names_module()
    func = getattr(names, "norm_title", None) if names else None
    if func is not None:
        try:
            value = func(title or "")
            if isinstance(value, str):
                return value
        except Exception:
            pass
    return _fallback_norm(title)


def _fallback_similarity(a: str, b: str) -> float:
    """0..1: average of difflib ratio and word overlap (Jaccard)."""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    ratio = difflib.SequenceMatcher(None, a, b).ratio()
    ta, tb = set(a.split()), set(b.split())
    jaccard = len(ta & tb) / len(ta | tb) if (ta | tb) else 0.0
    return 0.5 * ratio + 0.5 * jaccard


def _similarity(a_norm: str, b_norm: str) -> float:
    """Title similarity of two normalised titles (names.title_similarity when available).

    Titles equal after removing spaces ("spiderman" / "spider man") count as 1.0.
    """
    if not a_norm or not b_norm:
        return 0.0
    if a_norm == b_norm or a_norm.replace(" ", "") == b_norm.replace(" ", ""):
        return 1.0
    names = _names_module()
    func = getattr(names, "title_similarity", None) if names else None
    if func is not None:
        try:
            value = float(func(a_norm, b_norm))
            if not math.isnan(value):
                return min(1.0, max(0.0, value))
        except Exception:
            pass
    return _fallback_similarity(a_norm, b_norm)


def _drop_trailing_one(norm: str) -> str:
    """Drop a trailing " 1" ("iron man 1" -> "iron man", "... part 1" -> "... part")."""
    tokens = norm.split()
    if len(tokens) > 1 and tokens[-1] == "1":
        tokens = tokens[:-1]
    return " ".join(tokens)


def _number_tokens(norm: str) -> Tuple[str, ...]:
    """Sorted number words of a title; a trailing "1" is ignored ("iron man 1" = "iron man")."""
    tokens = _drop_trailing_one(norm).split()
    return tuple(sorted(t.lstrip("0") or "0" for t in tokens if t.isdigit()))


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

def _as_int(value: Any) -> Optional[int]:
    """int(value), or None when it is not a whole number."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if math.isnan(number) else number


def release_year(row: dict) -> Optional[int]:
    """Year of a TMDB result's ``release_date`` ("2008-06-04" -> 2008), else None."""
    match = re.match(r"\s*(\d{4})", str(row.get("release_date") or ""))
    return int(match.group(1)) if match else None


def runtime_fit(runtime_min: Any, duration_s: Optional[float]) -> Optional[str]:
    """Compare TMDB runtime (minutes) with a file duration: "match", "close", "mismatch".

    Tolerance is max(10 minutes, 10% of the file). "close" is within twice that.
    None when either value is missing.
    """
    minutes = _as_float(runtime_min)
    if not duration_s or duration_s <= 0 or minutes <= 0:
        return None
    tolerance = max(600.0, 0.10 * float(duration_s))
    diff = abs(minutes * 60.0 - float(duration_s))
    if diff <= tolerance:
        return "match"
    if diff <= 2 * tolerance:
        return "close"
    return "mismatch"


@dataclass
class _Scored:
    """One TMDB result with its match score (internal)."""
    tmdb_id: int
    row: dict
    score: float
    similarity: float
    year_diff: Optional[int]       # |result year - parsed year|, None when either is unknown
    runtime: Optional[str]         # runtime_fit() result
    votes: float
    popularity: float
    numbers_differ: bool = False   # sequel numbers disagree ("Panda" vs "Panda 2")


def _popularity(row: dict) -> float:
    """0..1 on a log scale from vote_count (10,000 votes = 1) or TMDB popularity."""
    votes = max(0.0, _as_float(row.get("vote_count")))
    pop = max(0.0, _as_float(row.get("popularity")))
    return min(1.0, max(math.log10(1 + votes) / 4.0, math.log10(1 + pop) / 3.0))


def _score_row(parsed_norm: str, parsed_year: Optional[int], row: dict,
               duration_s: Optional[float]) -> Optional[_Scored]:
    """Score one search result (None for rows without a usable id)."""
    tmdb_id = _as_int(row.get("id"))
    if not tmdb_id or tmdb_id <= 0:
        return None
    best_sim, best_norm = 0.0, ""
    parsed_cmp = _drop_trailing_one(parsed_norm)
    for key in ("title", "original_title"):
        cand = _norm(str(row.get(key) or ""))
        sim = _similarity(parsed_cmp, _drop_trailing_one(cand))
        if sim > best_sim:
            best_sim, best_norm = sim, cand
    score = _W_TITLE * best_sim
    if best_sim >= 1.0:
        score += _W_EXACT
    numbers_differ = bool(best_norm) and _number_tokens(parsed_norm) != _number_tokens(best_norm)
    if numbers_differ:
        score -= _P_NUMBERS
    year = release_year(row)
    year_diff = abs(year - parsed_year) if (year and parsed_year) else None
    if year_diff is not None:
        score += _YEAR_EXACT if year_diff == 0 else _YEAR_NEAR if year_diff == 1 else _YEAR_OTHER
    fit = runtime_fit(row.get("runtime"), duration_s)
    if fit == "match":
        score += _RUNTIME_MATCH
    elif fit == "mismatch":
        score += _RUNTIME_MISMATCH
    score += _W_POPULAR * _popularity(row)
    return _Scored(tmdb_id, row, round(score, 6), best_sim, year_diff, fit,
                   _as_float(row.get("vote_count")), _as_float(row.get("popularity")),
                   numbers_differ)


def _rank_results(parsed: ParsedName, results: Sequence[dict],
                  duration_s: Optional[float]) -> List[_Scored]:
    """Plausible results (similarity >= 0.5), best first, deterministic order."""
    parsed_norm = _norm(getattr(parsed, "title", "") or getattr(parsed, "norm_title", "") or "")
    if not parsed_norm:
        return []
    parsed_year = getattr(parsed, "year", None)
    scored = []
    seen = set()
    for row in results or []:
        if not isinstance(row, dict):
            continue
        item = _score_row(parsed_norm, parsed_year, row, duration_s)
        if item is None or item.tmdb_id in seen or item.similarity < _MIN_SIMILARITY:
            continue
        seen.add(item.tmdb_id)
        scored.append(item)
    scored.sort(key=lambda s: (-s.score, -s.votes, -s.popularity, s.tmdb_id))
    return scored


def _cap(confidence: str, ceiling: str) -> str:
    """The lower of two confidence levels."""
    return confidence if _CONF_ORDER[confidence] <= _CONF_ORDER[ceiling] else ceiling


def _confidence(ranked: List[_Scored], has_year: bool) -> str:
    """How sure the top result is right: "high", "medium" or "low"."""
    best = ranked[0]
    margin = best.score - ranked[1].score if len(ranked) > 1 else 1.0
    if margin < _TIE_MARGIN or best.similarity < 0.75 or best.runtime == "mismatch":
        return "low"
    if has_year and best.year_diff is not None and best.year_diff > 1:
        return "low"
    conf = "medium" if margin >= _MEDIUM_MARGIN else "low"
    if has_year and best.year_diff == 0 and best.similarity >= 0.9 and margin >= _HIGH_MARGIN:
        conf = "high"
    if not has_year or best.year_diff != 0 or best.runtime == "close" or best.numbers_differ:
        conf = _cap(conf, "medium")
    return conf


def best_match(parsed: ParsedName, results: List[dict],
               duration_s: Optional[float] = None) -> Tuple[Optional[int], str]:
    """Pick the TMDB search result that matches a parsed name: (tmdb_id, confidence).

    Score = 0.6 x title similarity (best of title / original_title)
            + 0.1 when the normalised titles are identical
            - 0.15 when the sequel numbers differ ("Kung Fu Panda" vs "... 2")
            + year: exact +0.3, off by one +0.2, other -0.2 (only when both years are known)
            + runtime vs duration_s: match +0.05, mismatch -0.2 (only when the result
              carries "runtime"; search results do not, movie details do)
            + up to 0.1 for popularity (log scale; a tie-breaker only).
    Results with title similarity below 0.5 are ignored; none left -> (None, "low").
    Confidence: "high" only for a clear winner (year exact, similarity >= 0.9, lead over
    the runner-up >= 0.15); a lead under 0.05 is a tie -> "low". Without a year in
    ``parsed``, with the year off by one, or when the sequel numbers differ it is at
    most "medium"; year off by more than one or a runtime mismatch -> "low".
    """
    ranked = _rank_results(parsed, results, duration_s)
    if not ranked:
        return None, "low"
    return ranked[0].tmdb_id, _confidence(ranked, getattr(parsed, "year", None) is not None)


# ---------------------------------------------------------------------------
# Artwork
# ---------------------------------------------------------------------------

def _is_textless(lang: Any) -> bool:
    return lang is None or str(lang).strip().lower() in _TEXTLESS_LANGS


def _lang_rank(lang: Any, wanted: str, textless_first: bool = False) -> int:
    """0 = best. Normal order: wanted language, English, textless, other languages.

    With textless_first (backgrounds): textless, wanted, English, others.
    """
    code = "" if lang is None else str(lang).strip().lower()
    if _is_textless(lang):
        return 0 if textless_first else 2
    if code == wanted:
        return 1 if textless_first else 0
    if code == "en":
        return 2 if textless_first else 1
    return 3


def _id_key(value: Any) -> Tuple[int, int, str]:
    """Sort key for ids that may be numbers or strings (deterministic)."""
    number = _as_int(value)
    return (0, number, "") if number is not None else (1, 0, str(value))


def _best_fanart(items: Any, lang: str, textless_first: bool = False,
                 textless_only: bool = False) -> Optional[str]:
    """URL of the best fanart.tv item: language order, then most likes, then id."""
    candidates = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or not item.get("url"):
            continue
        if textless_only and not _is_textless(item.get("lang")):
            continue
        likes = _as_int(item.get("likes")) or 0           # fanart.tv sends likes as "5"
        candidates.append(((_lang_rank(item.get("lang"), lang, textless_first), -likes,
                            _id_key(item.get("id")), str(item["url"])), str(item["url"])))
    if not candidates:
        return None
    url = min(candidates)[1]
    if url.startswith("http://") and "fanart.tv/" in url:
        url = "https://" + url[len("http://"):]
    return url


def tmdb_image_url(file_path: Any) -> Optional[str]:
    """Full-size TMDB image URL for a ``file_path`` ("/abc.jpg")."""
    path = str(file_path or "").strip()
    if not path:
        return None
    return TMDB_IMAGE_BASE + (path if path.startswith("/") else "/" + path)


def _best_tmdb(images: Any, lang: str, textless_first: bool = False,
               textless_only: bool = False, exts: Optional[Tuple[str, ...]] = None
               ) -> Optional[str]:
    """URL of the best TMDB image: language order, then votes, then size, then path."""
    candidates = []
    for img in images if isinstance(images, list) else []:
        if not isinstance(img, dict) or not img.get("file_path"):
            continue
        path = str(img["file_path"])
        if textless_only and not _is_textless(img.get("iso_639_1")):
            continue
        if exts and not path.lower().endswith(exts):
            continue
        candidates.append(((_lang_rank(img.get("iso_639_1"), lang, textless_first),
                            -_as_float(img.get("vote_average")), -_as_float(img.get("vote_count")),
                            -_as_float(img.get("width")), path), path))
    return tmdb_image_url(min(candidates)[1]) if candidates else None


def choose_artwork(tmdb_movie: Optional[dict], fanart: Optional[dict],
                   lang: str = "en") -> Dict[str, str]:
    """Art type -> image URL, for the types we can find (ordered like models.ART_TYPES).

    - poster: TMDB posters (``lang``, then English, then textless, then others; best
      voted), else fanart.tv ``movieposter``, else TMDB ``poster_path``.
    - fanart: TMDB backdrops, textless ones FIRST (text on a background looks wrong),
      else fanart.tv ``moviebackground``, else ``backdrop_path``.
    - keyart: a textless TMDB poster (iso_639_1 null), else a textless fanart.tv poster;
      left out when it would be the same image as the poster.
    - clearlogo/clearart/discart/banner/landscape: fanart.tv hdmovielogo (then movielogo),
      hdmovieclearart (then movieart), moviedisc, moviebanner, moviethumb. When fanart.tv
      has no logo, a PNG logo from TMDB images is used.
    fanart.tv items are picked ``lang`` first, then English, then most likes.
    """
    movie = tmdb_movie if isinstance(tmdb_movie, dict) else {}
    art = fanart if isinstance(fanart, dict) else {}
    images = movie.get("images") if isinstance(movie.get("images"), dict) else {}
    lang = (lang or "en").strip().lower() or "en"
    found: Dict[str, Optional[str]] = {}

    found["poster"] = (_best_tmdb(images.get("posters"), lang)
                       or _best_fanart(art.get(FANART_POSTER_KEY), lang)
                       or tmdb_image_url(movie.get("poster_path")))
    found["fanart"] = (_best_tmdb(images.get("backdrops"), lang, textless_first=True)
                       or _best_fanart(art.get(FANART_BACKGROUND_KEY), lang, textless_first=True)
                       or tmdb_image_url(movie.get("backdrop_path")))
    keyart = (_best_tmdb(images.get("posters"), lang, textless_only=True)
              or _best_fanart(art.get(FANART_POSTER_KEY), lang, textless_only=True))
    found["keyart"] = keyart if keyart != found["poster"] else None
    for art_type, keys in FANART_KEYS.items():
        found[art_type] = next((u for u in (_best_fanart(art.get(k), lang) for k in keys) if u),
                               None)
    if not found["clearlogo"]:
        found["clearlogo"] = _best_tmdb(images.get("logos"), lang, exts=(".png",))
    return {t: found[t] for t in ART_TYPES if found.get(t)}


# ---------------------------------------------------------------------------
# Lookup: search + details + collection, forgiving about network trouble
# ---------------------------------------------------------------------------

def _clean_imdb(value: Any) -> Optional[str]:
    text = str(value or "").strip().lower()
    return text if re.fullmatch(r"tt\d{5,10}", text) else None


class Lookup:
    """Identify movies online. Never raises for network/service problems.

    Problems are collected in ``errors`` (plain English, no keys, no repeats) and the
    method returns None / {}. After a TMDB authentication error, or ``max_failures``
    TMDB failures in a row, the lookup stops itself (``disabled_reason`` says why) so a
    broken connection does not cost minutes of retries per movie. fanart.tv problems
    are recorded too but never stop TMDB lookups; a rejected fanart.tv key only turns
    fanart.tv off (``fanart_disabled_reason``).
    """

    def __init__(self, tmdb: TmdbClient, fanart: Optional[FanartClient] = None,
                 max_failures: int = 5):
        self.tmdb = tmdb
        self.fanart = fanart
        self.max_failures = max(1, int(max_failures))
        self.errors: List[str] = []
        self.disabled_reason: Optional[str] = None
        self.fanart_disabled_reason: Optional[str] = None
        self._failures = 0
        self._lock = threading.Lock()

    # -- public ------------------------------------------------------------------
    def identify(self, parsed: ParsedName, duration_s: Optional[float] = None
                 ) -> Optional[dict]:
        """Find a parsed folder/file name on TMDB.

        Returns {"tmdb_id", "imdb_id", "title", "year", "collection", "collection_id",
        "confidence"} or None. ``collection`` is TMDB's raw name ("Kung Fu Panda
        Collection"); cleaning it is identify.py's job. Searches with the year first and
        again without it when that finds nothing (the name's year can be off).
        """
        title = (getattr(parsed, "title", "") or "").strip() if parsed is not None else ""
        if not title:
            return None
        return self._guard(lambda: self._identify(parsed, title, duration_s), None)

    def describe(self, tmdb_id: int, confidence: str = "high",
                 duration_s: Optional[float] = None) -> Optional[dict]:
        """The identify() dict for a known TMDB id (e.g. to fill a missing collection)."""
        return self._guard(lambda: self._describe(int(tmdb_id), confidence, duration_s), None)

    def identify_imdb(self, imdb_id: str) -> Optional[dict]:
        """The identify() dict for an IMDb id, via TMDB's /find (confidence "high")."""
        def run() -> Optional[dict]:
            tmdb_id = self.tmdb.find_imdb(imdb_id)
            return self._describe(tmdb_id, "high", None) if tmdb_id else None
        return self._guard(run, None)

    def artwork_urls(self, tmdb_id: int, lang: str = "en") -> Dict[str, str]:
        """Art type -> URL for a TMDB id (choose_artwork on TMDB details + fanart.tv).

        Only URLs: nothing is downloaded. A fanart.tv problem still returns TMDB art.
        """
        def run() -> Dict[str, str]:
            details = self.tmdb.movie(int(tmdb_id))
            return choose_artwork(details, self._fanart_art(int(tmdb_id)), lang=lang)
        return self._guard(run, {}) or {}

    # -- internals -----------------------------------------------------------------
    def _fanart_art(self, tmdb_id: int) -> dict:
        """fanart.tv lists for a movie, {} on any fanart.tv problem (recorded in errors)."""
        if self.fanart is None or self.fanart_disabled_reason:
            return {}
        try:
            return self.fanart.movie_art(tmdb_id)
        except OnlineError as exc:
            message = str(exc)
            with self._lock:
                if message not in self.errors:
                    self.errors.append(message)
                if isinstance(exc, AuthError):
                    self.fanart_disabled_reason = "fanart.tv artwork turned off: " + message
            return {}

    def _identify(self, parsed: ParsedName, title: str, duration_s: Optional[float]
                  ) -> Optional[dict]:
        year = getattr(parsed, "year", None)
        attempts = [year, None] if year else [None]
        for search_year in attempts:
            ranked = _rank_results(parsed, self.tmdb.search_movie(title, search_year),
                                   duration_s)
            if ranked:
                confidence = _confidence(ranked, year is not None)
                return self._describe(ranked[0].tmdb_id, confidence, duration_s,
                                      fallback_row=ranked[0].row)
        return None

    def _describe(self, tmdb_id: int, confidence: str, duration_s: Optional[float],
                  fallback_row: Optional[dict] = None) -> Optional[dict]:
        details = self.tmdb.movie(tmdb_id)
        source = details or fallback_row
        if not source:
            return None
        external = details.get("external_ids") if isinstance(details.get("external_ids"),
                                                             dict) else {}
        coll = details.get("belongs_to_collection")
        coll = coll if isinstance(coll, dict) else {}
        fit = runtime_fit(details.get("runtime"), duration_s)
        if fit == "mismatch":
            confidence = "low"
        elif fit == "close":
            confidence = _cap(confidence, "medium")
        return {
            "tmdb_id": tmdb_id,
            "imdb_id": _clean_imdb(details.get("imdb_id") or external.get("imdb_id")),
            "title": str(source.get("title") or source.get("original_title") or "") or None,
            "year": release_year(source),
            "collection": (str(coll.get("name")).strip() or None) if coll.get("name") else None,
            "collection_id": _as_int(coll.get("id")),
            "confidence": confidence if confidence in _CONF_ORDER else "low",
        }

    def _guard(self, func: Callable[[], Any], default: Any) -> Any:
        """Run func; on OnlineError record it, count failures and return default."""
        if self.disabled_reason:
            return default
        try:
            result = func()
        except OnlineError as exc:
            self._record_failure(exc)
            return default
        with self._lock:
            self._failures = 0
        return result

    def _record_failure(self, exc: OnlineError) -> None:
        message = str(exc)
        with self._lock:
            if message not in self.errors:
                self.errors.append(message)
            self._failures += 1
            if isinstance(exc, AuthError):
                self.disabled_reason = "Online lookup stopped: " + message
            elif self._failures >= self.max_failures and not self.disabled_reason:
                self.disabled_reason = (f"Online lookup stopped after {self._failures} "
                                        f"failures in a row. Last problem: {message}")


def build_lookup(config: Dict[str, Optional[str]], cache_dir: Optional[str] = None,
                 http_get: Optional[HttpGet] = None) -> Lookup:
    """A Lookup from a load_config() dict. fanart.tv is optional (None without a key).

    Raises MissingKeysError (a ValueError with how-to-get-keys help) without a TMDB key.
    """
    tmdb = TmdbClient(api_key=config.get("tmdb_api_key"),
                      read_token=config.get("tmdb_read_token"),
                      http_get=http_get, cache_dir=cache_dir)
    fanart = None
    if config.get("fanart_api_key"):
        fanart = FanartClient(config.get("fanart_api_key"), http_get=http_get,
                              cache_dir=cache_dir)
    return Lookup(tmdb, fanart)
