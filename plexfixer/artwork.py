"""Fetch missing movie artwork (poster, fanart, clear logo) into the movie folders.

    python3 -B -m plexfixer.artwork fetch <report dir> [--yes] [--limit N]
            [--types poster,fanart,clearlogo] [--source auto|tmdb|free] [--before-tidy]
            [--home DIR] [--cache-dir DIR] [--json-progress]
    python3 -B -m plexfixer.artwork undo <run dir> [--yes] [--json-progress]

It works from a report folder (plan.json) and only ADDS files. It keeps the
same promises as the rest of Plex Fixer:

- It only creates NEW files (poster.jpg, fanart.jpg, clearlogo.png; the real
  extension of the downloaded picture is kept) in the folder the movie is in
  right now. That folder must still exist and still hold the planned video
  file(s) with the same size. Movies loose in the main folder, disc rips,
  folders shared by several movies and copies the plan removes are left alone.
  A movie that the tidy-up still has to move is left alone too (the artwork
  would stay behind in the old folder), unless --before-tidy is given.
- The folder is looked at again right before each file is written: when it
  already has that kind of artwork under any name (folder.jpg, cover.png,
  "<movie>-poster.jpg", ...), nothing is added.
- It never overwrites anything: the picture is written to a new hidden temp
  name (O_EXCL) in the same folder and then renamed in a way that refuses to
  replace a file (renamex_np RENAME_EXCL on macOS, else a hard link, else
  check-then-rename on drives that can do neither).
- The download must really be a JPEG or PNG picture of a sane size (magic
  numbers, complete, at least 50x50 pixels); web pages, WebP files and cut-off
  downloads are refused. The same picture coming back for two different movies
  is treated as a stand-in image and not used again.
- The undo list (<holding>/<stamp> artwork/plex-fixer-artwork-undo.jsonl) gets a
  line BEFORE each file is created ("intent") and after it ("created"). Undo
  moves the files it made into that run folder (nothing is deleted), only while
  they are unchanged (same size and SHA-256), and notes what it did, so running
  it again is harmless.
- After 20 failures in a row (no internet, the drive stopped answering) it stops.
  A picture that simply does not exist online is not a failure.
- Without --yes it only shows what it would do and makes no web requests.

Sources: with a TMDB and/or fanart.tv key (config.local.json in $PLEXFIXER_HOME,
else in the Plex Fixer folder; or the PLEXFIXER_* environment variables) it uses
plexfixer.online (TMDB + fanart.tv, best-language choice). Without keys it uses
the free metahub picture service (the one Stremio uses), keyed by IMDb id. With
--source auto (the default) metahub also fills in what TMDB/fanart.tv lack.

Python 3.9+, standard library only, one thread.
"""
from __future__ import annotations

import argparse
import ctypes
import datetime
import errno
import hashlib
import http.client
import json
import os
import re
import signal
import stat
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from plexfixer import names, online
from plexfixer.fsview import safe_join_src
from plexfixer.models import ART_BASENAMES, IMAGE_EXTS

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

JOURNAL_NAME = "plex-fixer-artwork-undo.jsonl"
RESULT_NAME = "artwork-result.json"
UNDO_RESULT_NAME = "artwork-undo-result.json"
RUN_SUFFIX = " artwork"
JOURNAL_VERSION = 1
FETCH_TYPES = ("poster", "fanart", "clearlogo")
DEFAULT_EXT = {"poster": ".jpg", "fanart": ".jpg", "clearlogo": ".png"}   # preview guess only
TEMP_PREFIX = ".plexfixer-artwork-"
TEMP_SUFFIX = ".partial"
TAKEN_OUT_DIR = "_artwork taken back out"          # inside a run folder (undo)
UNFINISHED_DIR = "_unfinished downloads"           # inside a run folder (failed temp files)
HOME_ENV = "PLEXFIXER_HOME"

MAX_FAILS_IN_A_ROW = 20
MIN_IMAGE_BYTES = 1024
MAX_IMAGE_BYTES = 25 * 1000 * 1000
MIN_DIMENSION = 50
HTTP_TIMEOUT_S = 30.0
MAX_TRIES = 3
RETRY_DELAYS_S = (1.0, 3.0)
MIN_INTERVAL_S = 0.2                                # between two requests to one host
USER_AGENT = "PlexFixer/2.0"
METAHUB_BASE = "https://images.metahub.space"
METAHUB_KIND = {"poster": "poster", "fanart": "background", "clearlogo": "logo"}
METAHUB_SIZE = "medium"
PREVIEW_CAP = 5000
NO_ANSWER = "the drive did not answer the check"
COMMAND_FETCH = "artwork-fetch"
COMMAND_UNDO = "artwork-undo"
PHASE_FETCH = "artwork"
PHASE_UNDO = "undo"

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_INTERRUPTED = 0, 1, 2, 130

HttpGet = Callable[[str, Dict[str, str]], Tuple[int, bytes]]
_IMDB_RE = re.compile(r"tt\d{5,10}")


class UsageError(Exception):
    """Bad arguments or paths (exit 2). The message is plain English."""


class ArtworkError(Exception):
    """A problem that stops the whole run (exit 1). The message is plain English."""


def _sleep(seconds: float) -> None:
    """Sleep (a module-level hook so tests can patch it)."""
    time.sleep(seconds)


# ---------------------------------------------------------------------------
# Small helpers (copied on purpose: apply.py / tidy.py are not imported)
# ---------------------------------------------------------------------------

def _now_stamp(now: Optional[datetime.datetime] = None) -> str:
    return (now or datetime.datetime.now()).strftime("%Y-%m-%d_%H-%M-%S")


def _iso(now: Optional[datetime.datetime] = None) -> str:
    return (now or datetime.datetime.now()).astimezone().isoformat(timespec="seconds")


def safe_join(root: str, relpath: str) -> str:
    """Join a plan relpath ("a/b/c") onto root, refusing anything that could escape root."""
    if not relpath or relpath.startswith(("/", "\\")):
        raise ValueError("not a relative path: {!r}".format(relpath))
    parts = relpath.split("/")
    for part in parts:
        if part in ("", ".", "..") or "\\" in part or ":" in part or "\x00" in part:
            raise ValueError("unsafe path: {!r}".format(relpath))
    return os.path.join(root, *parts)


def _join_rel(*parts: str) -> str:
    return "/".join(p.strip("/") for p in parts if p and p.strip("/"))


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text or "").casefold()


def _variants(path: str) -> List[str]:
    """The spellings of a name a drive may use (as given, NFD, NFC)."""
    out = [path]
    for form in ("NFD", "NFC"):
        v = unicodedata.normalize(form, path)
        if v not in out:
            out.append(v)
    return out


def _lstat(path: str) -> Optional[os.stat_result]:
    """lstat of the first spelling the drive finds, else None."""
    return _lstat_state(path)[1]


def _lstat_state(path: str) -> Tuple[str, Optional[os.stat_result]]:
    """("present", stat) | ("absent", None) | ("unknown", None) when the drive did not answer."""
    unknown = False
    for v in _variants(path):
        try:
            return "present", os.lstat(v)
        except OSError as exc:
            if exc.errno not in (errno.ENOENT, errno.ENOTDIR):
                unknown = True
    return ("unknown" if unknown else "absent"), None


def _existing(path: str) -> str:
    for v in _variants(path):
        if os.path.lexists(v):
            return v
    return path


def _inside(path: str, folder: str) -> bool:
    p, f = os.path.realpath(path), os.path.realpath(folder)
    if sys.platform in ("darwin", "win32"):
        p, f = p.casefold(), f.casefold()
    return p == f or p.startswith(f.rstrip(os.sep) + os.sep)


def human_size(n: int) -> str:
    if n >= 1_000_000_000:
        return "{:.1f} GB".format(n / 1e9)
    if n >= 1_000_000:
        return "{:.1f} MB".format(n / 1e6)
    return "{:.0f} KB".format(max(n, 0) / 1e3)


def _sha256_file(path: str) -> Optional[str]:
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                digest.update(block)
    except OSError:
        return None
    return digest.hexdigest()


class _StopFlag:
    """While active, Ctrl-C only asks the loop to stop before the next file."""

    def __init__(self) -> None:
        self.requested = False
        self._old = None

    def __enter__(self) -> "_StopFlag":
        if threading.current_thread() is threading.main_thread():
            self._old = signal.signal(signal.SIGINT, self._handler)
        return self

    def _handler(self, signum, frame) -> None:  # noqa: ARG002
        self.requested = True

    def __exit__(self, *exc) -> None:
        if self._old is not None:
            signal.signal(signal.SIGINT, self._old)


# --- rename that never replaces ------------------------------------------------

RENAME_EXCL = 0x00000004
_renamex = None
if sys.platform == "darwin":
    try:
        _libc = ctypes.CDLL(None, use_errno=True)
        _renamex = _libc.renamex_np
        _renamex.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        _renamex.restype = ctypes.c_int
    except (OSError, AttributeError):
        _renamex = None
_NOT_SUPPORTED = {errno.ENOTSUP, errno.EINVAL, errno.ENOSYS, errno.EPERM, errno.EXDEV,
                  errno.EMLINK, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)}


def publish_no_clobber(tmp: str, final: str) -> str:
    """Give the finished temp file its final name; never replaces a file.

    Returns how it was done ("renamex", "link", "rename"). Raises FileExistsError
    when something is already at the final name (the temp file stays where it is).
    """
    if _renamex is not None:
        if _renamex(os.fsencode(tmp), os.fsencode(final), RENAME_EXCL) == 0:
            return "renamex"
        err = ctypes.get_errno()
        if err == errno.EEXIST:
            raise FileExistsError(err, "something is already at that name", final)
        if err not in _NOT_SUPPORTED:
            raise OSError(err, os.strerror(err), final)
    try:
        os.link(tmp, final)
    except FileExistsError:
        raise
    except OSError as exc:
        if exc.errno not in _NOT_SUPPORTED:
            raise
        # This drive can do neither (an SMB share, exFAT): check, then rename.
        if os.path.lexists(final):
            raise FileExistsError(errno.EEXIST, "something is already at that name", final)
        os.rename(tmp, final)
        return "rename"
    # Linked: the picture now has its final name too. Drop the temp NAME only when it
    # is certainly the same file (nothing is lost; a leftover temp name is parked by undo).
    try:
        a, b = os.lstat(tmp), os.lstat(final)
        if (a.st_ino, a.st_dev) == (b.st_ino, b.st_dev):
            os.unlink(tmp)
    except OSError:
        pass
    return "link"


# ---------------------------------------------------------------------------
# Pictures
# ---------------------------------------------------------------------------

_JPEG_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def _jpeg_size(data: bytes) -> Optional[Tuple[int, int]]:
    """(width, height) from the first SOF segment, None when there is none."""
    i, n = 2, len(data)
    while i + 9 < n:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        if marker in (0xD9, 0xDA):
            return None
        seg = int.from_bytes(data[i + 2:i + 4], "big")
        if seg < 2:
            return None
        if marker in _JPEG_SOF:
            height = int.from_bytes(data[i + 5:i + 7], "big")
            width = int.from_bytes(data[i + 7:i + 9], "big")
            return width, height
        i += 2 + seg
    return None


def sniff_image(data: bytes) -> Tuple[Optional[str], str, Optional[Tuple[int, int]]]:
    """(".jpg" | ".png" | None, problem, (width, height)) for downloaded bytes."""
    n = len(data or b"")
    if n < MIN_IMAGE_BYTES:
        return None, "the download was too small to be a real picture ({} bytes)".format(n), None
    if n > MAX_IMAGE_BYTES:
        return None, "the download was bigger than {} and was not used".format(
            human_size(MAX_IMAGE_BYTES)), None
    if data[:3] == b"\xff\xd8\xff":
        if b"\xff\xd9" not in data[-1024:]:
            return None, "the picture was cut off (incomplete download)", None
        dims = _jpeg_size(data)
        if dims is None:
            return None, "the JPEG picture is damaged (no picture size in it)", None
        ext = ".jpg"
    elif data[:8] == b"\x89PNG\r\n\x1a\n":
        if data[12:16] != b"IHDR":
            return None, "the PNG picture is damaged", None
        if b"IEND" not in data[-64:]:
            return None, "the picture was cut off (incomplete download)", None
        dims = (int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big"))
        ext = ".png"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return None, "it is a WebP picture, which Plex does not read as local artwork", None
    elif data.lstrip()[:1] == b"<":
        return None, "a web page came back instead of a picture", None
    else:
        return None, "it is not a JPEG or PNG picture", None
    if dims[0] < MIN_DIMENSION or dims[1] < MIN_DIMENSION:
        return None, "the picture is too small ({}x{} pixels)".format(*dims), dims
    return ext, "", dims


def metahub_url(art_type: str, imdb_id: str) -> Optional[str]:
    kind = METAHUB_KIND.get(art_type)
    imdb = (imdb_id or "").strip().lower()
    if not kind or not _IMDB_RE.fullmatch(imdb):
        return None
    return "{}/{}/{}/{}/img".format(METAHUB_BASE, kind, METAHUB_SIZE, imdb)


def _clean_imdb(value: Any) -> Optional[str]:
    text = str(value or "").strip().lower()
    return text if _IMDB_RE.fullmatch(text) else None


def _clean_int(value: Any) -> Optional[int]:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


# ---------------------------------------------------------------------------
# Downloads
# ---------------------------------------------------------------------------

def urllib_get(url: str, headers: Optional[Dict[str, str]] = None,
               timeout: float = HTTP_TIMEOUT_S) -> Tuple[int, bytes]:
    """Default transport: GET with urllib, at most MAX_IMAGE_BYTES + 1 bytes read.

    Network problems raise online.OnlineError (plain English).
    """
    req = urllib.request.Request(url, headers=dict(headers or {}), method="GET")
    host = urllib.parse.urlsplit(url).netloc
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read(MAX_IMAGE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        return int(exc.code), b""
    except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as exc:
        reason = str(getattr(exc, "reason", exc)) or exc.__class__.__name__
        raise online.OnlineError("Could not reach {}: {}.".format(host, reason)) from None


OK, MISSING, FAILED = "ok", "missing", "failed"


class Downloader:
    """GET pictures politely: a gap between requests per host, retries for 429/5xx."""

    def __init__(self, http_get: Optional[HttpGet] = None,
                 min_interval: float = MIN_INTERVAL_S) -> None:
        self._get: HttpGet = http_get or urllib_get
        self._min_interval = max(0.0, float(min_interval))
        self._next_ok: Dict[str, float] = {}
        self.requests = 0

    def _throttle(self, host: str) -> None:
        if self._min_interval <= 0:
            return
        now = time.monotonic()
        wait = self._next_ok.get(host, 0.0) - now
        if wait > 0:
            _sleep(wait)
            now += wait
        self._next_ok[host] = now + self._min_interval

    def get(self, url: str) -> Tuple[str, Optional[bytes], str]:
        """(OK, body, "") | (MISSING, None, why) | (FAILED, None, why)."""
        host = urllib.parse.urlsplit(url).netloc or "the picture service"
        headers = {"User-Agent": USER_AGENT, "Accept": "image/jpeg,image/png;q=0.9,*/*;q=0.5"}
        problem = "no answer from {}".format(host)
        for attempt in range(MAX_TRIES):
            if attempt:
                _sleep(RETRY_DELAYS_S[min(attempt - 1, len(RETRY_DELAYS_S) - 1)])
            self._throttle(host)
            self.requests += 1
            try:
                status, body = self._get(url, dict(headers))
            except online.OnlineError as exc:
                problem = str(exc)
                continue
            except (OSError, http.client.HTTPException, ValueError) as exc:
                problem = "Could not reach {}: {}.".format(host, exc)
                continue
            status = int(status)
            if status in (404, 410):
                return MISSING, None, "{} has no such picture".format(host)
            if status == 429 or 500 <= status < 600:
                problem = "{} answered HTTP {} after {} tries".format(host, status, MAX_TRIES)
                continue
            if status not in (200, 203):
                return FAILED, None, "{} answered HTTP {}".format(host, status)
            return OK, body or b"", ""
        return FAILED, None, problem


# ---------------------------------------------------------------------------
# Where the pictures come from
# ---------------------------------------------------------------------------

class Sources:
    """Art type -> candidate URLs for one movie (keys: TMDB + fanart.tv; free: metahub)."""

    def __init__(self, mode: str, config: Dict[str, Optional[str]],
                 http_get: Optional[HttpGet] = None, cache_dir: Optional[str] = None,
                 log: Optional[Callable[[str, str], None]] = None) -> None:
        self.mode = mode                      # "auto" | "tmdb" | "free"
        self.log = log or (lambda level, message: None)
        self.tmdb: Optional[online.TmdbClient] = None
        self.fanart: Optional[online.FanartClient] = None
        if mode in ("auto", "tmdb"):
            if config.get("tmdb_api_key") or config.get("tmdb_read_token"):
                self.tmdb = online.TmdbClient(api_key=config.get("tmdb_api_key"),
                                              read_token=config.get("tmdb_read_token"),
                                              http_get=http_get, cache_dir=cache_dir)
            if config.get("fanart_api_key"):
                self.fanart = online.FanartClient(config.get("fanart_api_key"),
                                                  http_get=http_get, cache_dir=cache_dir)
        self.metahub = mode in ("auto", "free")
        self.tmdb_off: Optional[str] = None
        self.fanart_off: Optional[str] = None

    @property
    def keyed(self) -> bool:
        return self.tmdb is not None or self.fanart is not None

    def label(self) -> str:
        parts = []
        if self.tmdb is not None:
            parts.append("TMDB")
        if self.fanart is not None:
            parts.append("fanart.tv")
        if self.metahub:
            parts.append("metahub (free)" if parts else "metahub (free, no keys needed)")
        return " + ".join(parts) or "nothing"

    def can_look_up(self, imdb_id: Optional[str], tmdb_id: Optional[int]) -> bool:
        if self.keyed and (imdb_id or tmdb_id):
            return True
        return bool(self.metahub and imdb_id)

    def preview_source(self, art_type: str, imdb_id: Optional[str],
                       tmdb_id: Optional[int]) -> str:
        if self.keyed and (imdb_id or tmdb_id):
            services = [n for n, c in (("TMDB", self.tmdb), ("fanart.tv", self.fanart)) if c]
            what = "TMDB movie {}".format(tmdb_id) if tmdb_id else "IMDb {}".format(imdb_id)
            return "{} ({})".format(" / ".join(services), what)
        return metahub_url(art_type, imdb_id or "") or ""

    def candidates(self, types: Sequence[str], imdb_id: Optional[str], tmdb_id: Optional[int]
                   ) -> Tuple[Dict[str, List[Tuple[str, str]]], Optional[str]]:
        """({art type: [(url, source name), ...]}, lookup problem or None). Never raises."""
        problem: Optional[str] = None
        chosen: Dict[str, str] = {}
        if self.keyed:
            details: Dict[str, Any] = {}
            fan: Dict[str, Any] = {}
            tid = tmdb_id
            if self.tmdb is not None and not self.tmdb_off:
                try:
                    if not tid and imdb_id:
                        tid = self.tmdb.find_imdb(imdb_id)
                    details = self.tmdb.movie(tid) if tid else {}
                except online.AuthError as exc:
                    self.tmdb_off = str(exc)
                    self.log("error", "TMDB artwork turned off for this run: " + str(exc))
                except online.OnlineError as exc:
                    problem = str(exc)
            if self.fanart is not None and not self.fanart_off and (tid or imdb_id):
                try:
                    fan = self.fanart.movie_art(tid or imdb_id)
                except online.AuthError as exc:
                    self.fanart_off = str(exc)
                    self.log("error", "fanart.tv artwork turned off for this run: " + str(exc))
                except online.OnlineError as exc:
                    problem = problem or str(exc)
            if details or fan:
                chosen = online.choose_artwork(details, fan, lang="en")
        out: Dict[str, List[Tuple[str, str]]] = {}
        for art_type in types:
            urls: List[Tuple[str, str]] = []
            url = chosen.get(art_type)
            if url:
                urls.append((url, "TMDB" if "tmdb.org" in url else "fanart.tv"))
            free = metahub_url(art_type, imdb_id or "") if self.metahub else None
            if free:
                urls.append((free, "metahub"))
            out[art_type] = urls
        return out, problem


# ---------------------------------------------------------------------------
# Reading the plan and choosing the movies
# ---------------------------------------------------------------------------

def find_plan_file(report: str) -> str:
    path = os.path.join(report, "plan.json") if os.path.isdir(report) else report
    if not os.path.isfile(path):
        raise UsageError("No plan.json was found at: {}\nGive the report folder that Plex Fixer "
                         "made for the scan.".format(report))
    return path


def load_plan(report: str) -> Tuple[str, Dict[str, Any]]:
    path = find_plan_file(report)
    try:
        with open(path, encoding="utf-8") as fh:
            plan = json.load(fh)
    except (OSError, ValueError) as exc:
        raise UsageError("The plan could not be read: {} ({})".format(path, exc))
    if not isinstance(plan, dict) or "scan" not in plan or "layout" not in plan:
        raise UsageError("This file is not a Plex Fixer movie plan: {}".format(path))
    return path, plan


@dataclass
class Job:
    """One movie that is missing some of the wanted artwork."""

    unit_id: str
    title: str
    year: Optional[int]
    folder: str                       # relpath of the folder the movie is in NOW
    videos: List[Tuple[str, int]]     # (file name in that folder, size in bytes)
    types: List[str]                  # art types to fetch, in FETCH_TYPES order
    imdb_id: Optional[str]
    tmdb_id: Optional[int]

    @property
    def name(self) -> str:
        return "{} ({})".format(self.title, self.year) if self.year else self.title


@dataclass
class Selection:
    jobs: List[Job] = field(default_factory=list)
    skipped: List[Dict[str, str]] = field(default_factory=list)   # {"unit_id","title","reason"}
    already: int = 0                  # movies whose folder has the artwork by now


def _removed_units(plan: Dict[str, Any]) -> Set[str]:
    out: Set[str] = set()
    for group in plan.get("groups") or []:
        for member in group.get("members") or []:
            if isinstance(member, dict) and member.get("action") == "remove":
                out.add(str(member.get("unit_id")))
    return out


def _video_problem(folder_abs: str, videos: Sequence[Tuple[str, int]]) -> Optional[str]:
    """None when every planned video is in the folder as a plain file of the planned size."""
    if not videos:
        return "the plan lists no video file for it"
    for name, size in videos:
        st = _lstat(os.path.join(folder_abs, name))
        if st is None:
            return "its video file is not there any more"
        if not stat.S_ISREG(st.st_mode):
            return "its video is not a plain file"
        if size >= 0 and st.st_size != size:
            return "its video file changed size since the scan"
    return None


def _folder_problem(root: str, rel: str) -> Optional[str]:
    if not rel:
        return "it is loose in the main movie folder, not in a folder of its own"
    try:
        path = safe_join_src(root, rel)
    except ValueError:
        return "its folder name in the plan is not safe to use"
    st = _lstat(path)
    if st is None:
        return "its folder is not there any more"
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return "its folder is a link or not a folder"
    if not _inside(_existing(path), root):
        return "its folder is not inside the movie folder"
    return None


def existing_art(folder_abs: str, video_stems: Sequence[str]) -> Set[str]:
    """Art types the folder already has under any name (Plex/Kodi/TMM spellings)."""
    stems = {_fold(s) for s in video_stems}
    found: Set[str] = set()
    try:
        listing = os.listdir(_existing(folder_abs))
    except OSError:
        return {"?"}                                  # could not look: treat as "has it"
    for entry in listing:
        art = names.art_type(entry)
        if art:
            found.add(art)
        stem, ext = os.path.splitext(entry)
        if ext.lower() in IMAGE_EXTS and _fold(stem) in stems:
            found.add("poster")                       # Plex reads "<movie file>.jpg" as poster
    return found


def _locate(root: str, item: Dict[str, Any], unit: Dict[str, Any], before_tidy: bool
            ) -> Tuple[Optional[str], List[Tuple[str, int]], Optional[str]]:
    """(folder rel, [(video name, size)], problem) for where the movie is now."""
    unit_videos = [v for v in unit.get("videos") or [] if isinstance(v, dict)]
    sizes = [int(v.get("size", -1) if v.get("size") is not None else -1) for v in unit_videos]
    current = str(item.get("current_folder") or unit.get("folder_relpath") or "")
    target = str(item.get("target_folder") or current)
    current_videos = [(str(v.get("name") or str(v.get("relpath") or "").rsplit("/", 1)[-1]), s)
                      for v, s in zip(unit_videos, sizes)]
    target_names = [str(n) for n in item.get("target_video_names") or []]
    target_videos = list(zip(target_names, sizes)) if len(target_names) == len(sizes) else []
    # (folder, videos, True when this is the old place the tidy-up still moves it away from)
    places: List[Tuple[str, List[Tuple[str, int]], bool]] = []
    same_folder = _fold(target) == _fold(current)
    if target_videos:
        places.append((target, target_videos, False))
    if not (same_folder and target_videos == current_videos):
        places.append((current, current_videos, not same_folder))
    first_problem: Optional[str] = None
    for rel, videos, old_place in places:
        problem = _folder_problem(root, rel)
        if problem is None:
            problem = _video_problem(safe_join_src(root, rel), videos)
        if problem is None:
            if old_place and not before_tidy:
                return None, [], ("the tidy-up still has to move this movie to its new folder; "
                                  "run the tidy-up first so the artwork lands in the right place")
            return rel, videos, None
        first_problem = first_problem or problem
    if not same_folder and first_problem == "its folder is not there any more":
        first_problem = "it is not where the plan saw it any more (moved or renamed since the scan)"
    return None, [], first_problem or "it could not be found"


def select_jobs(plan: Dict[str, Any], types: Sequence[str], sources: Sources,
                before_tidy: bool = False, limit: Optional[int] = None) -> Selection:
    """The movies to fetch artwork for, checked against the drive (no web requests)."""
    root = str(plan.get("root") or "")
    units = {str(u.get("id")): u for u in (plan.get("scan") or {}).get("units") or []
             if isinstance(u, dict)}
    identities = plan.get("identities") or {}
    removed = _removed_units(plan)
    sel = Selection()
    for item in plan.get("layout") or []:
        if not isinstance(item, dict):
            continue
        missing = set(item.get("missing_art") or [])
        wanted = [t for t in FETCH_TYPES if t in types and t in missing]
        if not wanted:
            continue
        uid = str(item.get("unit_id") or "")
        title = str(item.get("title") or uid)

        def skip(reason: str) -> None:
            sel.skipped.append({"unit_id": uid, "title": title, "reason": reason})

        unit = units.get(uid)
        if unit is None:
            skip("the plan has no scan entry for it")
            continue
        if unit.get("disc_structure"):
            skip("it is a disc rip (VIDEO_TS / BDMV folder)")
            continue
        if unit.get("shared_folder"):
            skip("its folder holds more than one movie")
            continue
        if uid in removed:
            skip("this copy is a repeat that the plan removes")
            continue
        ident = identities.get(uid) if isinstance(identities.get(uid), dict) else {}
        imdb_id, tmdb_id = _clean_imdb(ident.get("imdb_id")), _clean_int(ident.get("tmdb_id"))
        if not sources.can_look_up(imdb_id, tmdb_id):
            skip("it has no IMDb id, so the free picture service cannot find it"
                 if not sources.keyed else "it has no IMDb or TMDB id")
            continue
        folder, videos, problem = _locate(root, item, unit, before_tidy)
        if folder is None:
            skip(problem or "it could not be found")
            continue
        have = existing_art(safe_join_src(root, folder), [os.path.splitext(n)[0] for n, _ in videos])
        if "?" in have:
            skip("its folder could not be read")
            continue
        todo = [t for t in wanted if t not in have]
        if not todo:
            sel.already += 1
            continue
        sel.jobs.append(Job(uid, title, item.get("year"), folder, videos, todo, imdb_id, tmdb_id))
        if limit is not None and len(sel.jobs) >= limit:
            break
    return sel


# ---------------------------------------------------------------------------
# Progress output (human text, or JSON lines for the Mac app)
# ---------------------------------------------------------------------------

class Reporter:
    def __init__(self, command: str, json_mode: bool = False, stdout=None, stderr=None) -> None:
        self.command = command
        self.json_mode = json_mode
        self.stdout = stdout or sys.stdout
        self.stderr = stderr or sys.stderr

    def _emit(self, obj: Dict[str, Any]) -> None:
        self.stdout.write(json.dumps(obj, ensure_ascii=True) + "\n")
        self.stdout.flush()

    @staticmethod
    def _write(stream, text: str) -> None:
        try:
            stream.write(text + "\n")
        except UnicodeEncodeError:
            stream.write(text.encode("ascii", "backslashreplace").decode("ascii") + "\n")
        try:
            stream.flush()
        except OSError:
            pass

    def say(self, text: str) -> None:
        self._write(self.stderr if self.json_mode else self.stdout, text)

    def phase(self, phase: str, message: str) -> None:
        if self.json_mode:
            self._emit({"event": "phase", "phase": phase, "message": message})
        else:
            self.say(message)

    def progress(self, phase: str, done: int, total: int, message: str) -> None:
        if self.json_mode:
            self._emit({"event": "progress", "phase": phase, "done": done, "total": total,
                        "message": message})

    def log(self, level: str, message: str) -> None:
        if self.json_mode:
            self._emit({"event": "log", "level": level, "message": message})
        else:
            self.say(("Warning: " if level == "warning" else "Problem: " if level == "error"
                      else "") + message)

    def done(self, exit_code: int, **fields: Any) -> None:
        if self.json_mode:
            self._emit(dict({"event": "done", "command": self.command, "exit": exit_code},
                            **fields))

    def error(self, exit_code: int, message: str) -> None:
        if self.json_mode:
            self._emit({"event": "error", "command": self.command, "exit": exit_code,
                        "message": message})
        self._write(self.stderr, message)


# ---------------------------------------------------------------------------
# The undo list
# ---------------------------------------------------------------------------

class Journal:
    """Write-ahead undo list; the file (and the run folder) appear with the first line."""

    def __init__(self, path: str, header: Dict[str, Any], append: bool = False) -> None:
        self.path = path
        self.header = header
        self.append = append
        self._fh = None
        self._opened = False

    @property
    def started(self) -> bool:
        """True once the undo list exists (stays True after close)."""
        return self._opened

    def write(self, record: Dict[str, Any]) -> None:
        if self._fh is None:
            if self._opened and not self.append:
                self.append = True                  # re-opened after close: keep adding
            try:
                if self.append:
                    self._fh = open(self.path, "a", encoding="utf-8")
                else:
                    os.makedirs(os.path.dirname(self.path), exist_ok=True)
                    self._fh = open(self.path, "x", encoding="utf-8")
            except OSError as exc:
                raise ArtworkError("The undo list could not be made ({}): {}".format(
                    exc.strerror or exc, self.path))
            first = not self._opened and not self.append
            self._opened = True
            if first:
                self._line(dict(self.header, type="header", version=JOURNAL_VERSION))
        self._line(record)

    def _line(self, record: Dict[str, Any]) -> None:
        try:
            self._fh.write(json.dumps(record, ensure_ascii=True) + "\n")
            self._fh.flush()
            os.fsync(self._fh.fileno())
        except OSError as exc:
            raise ArtworkError("The undo list could not be written ({}). Stopped so that every "
                               "new file stays on the list.".format(exc.strerror or exc))

    def close(self) -> None:
        if self._fh is not None:
            try:
                self._fh.close()
            except OSError:
                pass
            self._fh = None


def make_run_dir(holding: str, now: Optional[datetime.datetime] = None) -> str:
    """A new, unused dated folder inside the holding folder (not created yet)."""
    base = os.path.join(holding, _now_stamp(now) + RUN_SUFFIX)
    path, n = base, 2
    while os.path.exists(path):
        path, n = "{} ({})".format(base, n), n + 1
    return path


def _park(path: str, run_dir: str, sub: str, rel: str) -> Optional[str]:
    """Move a file Plex Fixer made in the movie folder into the run folder (never delete).

    Returns the new path relative to the run folder, or None when it could not move.
    """
    try:
        target = safe_join_src(os.path.join(run_dir, sub), rel)
    except ValueError:
        target = os.path.join(run_dir, sub, os.path.basename(path))
    base, ext = os.path.splitext(target)
    candidate, n = target, 2
    while os.path.lexists(candidate):
        candidate, n = "{} ({}){}".format(base, n, ext), n + 1
    try:
        os.makedirs(os.path.dirname(candidate), exist_ok=True)
        os.rename(path, candidate)
    except OSError:
        return None
    return os.path.relpath(candidate, run_dir).replace(os.sep, "/")


def _same_drive(a: str, b: str) -> bool:
    """True when the nearest existing folders of a and b are on the same device."""
    def dev(path: str) -> Optional[int]:
        p = os.path.abspath(path)
        while True:
            try:
                return os.stat(p).st_dev
            except OSError:
                parent = os.path.dirname(p)
                if parent == p:
                    return None
                p = parent
    da, db = dev(a), dev(b)
    return da is not None and da == db


# ---------------------------------------------------------------------------
# fetch
# ---------------------------------------------------------------------------

@dataclass
class FetchResult:
    created: List[Dict[str, Any]] = field(default_factory=list)
    not_found: List[Dict[str, Any]] = field(default_factory=list)
    failed: List[Dict[str, Any]] = field(default_factory=list)
    skipped_files: List[Dict[str, Any]] = field(default_factory=list)
    fails_in_a_row: int = 0
    gave_up: bool = False
    interrupted: bool = False

    @property
    def created_bytes(self) -> int:
        return sum(int(c.get("size") or 0) for c in self.created)


class _Fetcher:
    def __init__(self, plan: Dict[str, Any], plan_path: str, sources: Sources,
                 downloader: Downloader, reporter: Reporter, run_dir: str,
                 before_tidy: bool, now: Optional[datetime.datetime]) -> None:
        self.plan = plan
        self.root = str(plan.get("root") or "")
        self.sources = sources
        self.downloader = downloader
        self.reporter = reporter
        self.run_dir = run_dir
        self.before_tidy = before_tidy
        self.result = FetchResult()
        self.counter = 0
        self.seen: Dict[Tuple[str, str], str] = {}         # (art type, sha256) -> unit id
        header = {"kind": "artwork", "created_at": _iso(now), "library": self.root,
                  "holding": str(plan.get("holding_dir") or ""), "run_dir": run_dir,
                  "plan": os.path.abspath(plan_path), "source": sources.label()}
        self.journal = Journal(os.path.join(run_dir, JOURNAL_NAME), header)

    # -- outcome bookkeeping ---------------------------------------------------
    def _ok(self) -> None:
        self.result.fails_in_a_row = 0

    def _fail(self, job: Job, art_type: Optional[str], reason: str) -> None:
        self.result.failed.append({"unit_id": job.unit_id, "title": job.name,
                                   "art_type": art_type, "reason": reason})
        self.result.fails_in_a_row += 1
        if self.result.fails_in_a_row >= MAX_FAILS_IN_A_ROW:
            self.result.gave_up = True

    def _skip_file(self, job: Job, art_type: str, reason: str) -> None:
        self.result.skipped_files.append({"unit_id": job.unit_id, "title": job.name,
                                          "art_type": art_type, "reason": reason})

    # -- the work ----------------------------------------------------------------
    def recheck(self, job: Job, art_type: str) -> Optional[str]:
        """Right before writing: folder there, video unchanged, no art of this type yet."""
        problem = _folder_problem(self.root, job.folder)
        if problem is None:
            problem = _video_problem(safe_join_src(self.root, job.folder), job.videos)
        if problem is not None:
            return problem
        have = existing_art(safe_join_src(self.root, job.folder),
                            [os.path.splitext(n)[0] for n, _ in job.videos])
        if "?" in have:
            return "its folder could not be read"
        if art_type in have:
            return "the folder has a {} by now".format(art_type)
        return None

    def do_job(self, job: Job) -> None:
        cands, problem = self.sources.candidates(job.types, job.imdb_id, job.tmdb_id)
        if problem:
            self._fail(job, None, problem)
            if self.result.gave_up:
                return
        for art_type in job.types:
            if self.result.gave_up:
                return
            urls = cands.get(art_type) or []
            if not urls:
                if not problem:                   # the service answered: simply none there
                    self._ok()
                    self.result.not_found.append({"unit_id": job.unit_id, "title": job.name,
                                                  "art_type": art_type,
                                                  "reason": "no {} was found online".format(
                                                      art_type)})
                continue
            got = None
            last_fail = ""
            misses: List[str] = []
            for url, source in urls:
                status, body, why = self.downloader.get(url)
                if status == FAILED:
                    last_fail = why
                    continue
                if status == MISSING:
                    misses.append(why)
                    continue
                ext, bad, dims = sniff_image(body or b"")
                if ext is None:
                    last_fail = "{} sent something unusable: {}".format(source, bad)
                    continue
                digest = hashlib.sha256(body).hexdigest()
                other = self.seen.get((art_type, digest))
                if other is not None and other != job.unit_id:
                    misses.append("{} sent the same picture as for another movie (a stand-in "
                                  "picture)".format(source))
                    self.reporter.log("warning", "{} sent the same {} for two movies; check the "
                                      "one it made for {}".format(source, art_type, other))
                    continue
                got = (body, ext, dims, digest, url, source)
                break
            if got is None:
                if last_fail:
                    self._fail(job, art_type, last_fail)
                else:
                    self._ok()
                    self.result.not_found.append({"unit_id": job.unit_id, "title": job.name,
                                                  "art_type": art_type,
                                                  "reason": "; ".join(misses) or
                                                  "no {} was found online".format(art_type)})
                continue
            self._write(job, art_type, *got)

    def _write(self, job: Job, art_type: str, data: bytes, ext: str, dims: Tuple[int, int],
               digest: str, url: str, source: str) -> None:
        problem = self.recheck(job, art_type)
        final = ART_BASENAMES[art_type] + ext
        folder_abs = _existing(safe_join_src(self.root, job.folder))
        final_abs = os.path.join(folder_abs, final)
        if problem is None and _lstat(final_abs) is not None:
            problem = "something is already called {}".format(final)
        if problem is not None:
            self._ok()
            self._skip_file(job, art_type, problem)
            return
        tmp = "{}{}-{}{}".format(TEMP_PREFIX, art_type, uuid.uuid4().hex[:12], TEMP_SUFFIX)
        tmp_abs = os.path.join(folder_abs, tmp)
        self.counter += 1
        i = self.counter
        record = {"i": i, "unit_id": job.unit_id, "title": job.name, "art_type": art_type,
                  "folder": job.folder, "name": final, "tmp": tmp, "size": len(data),
                  "sha256": digest, "width": dims[0], "height": dims[1], "source": source,
                  "url": online.redact_url(url)}
        self.journal.write(dict(record, type="intent"))
        how = ""
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(tmp_abs, flags, 0o644)
            try:
                view = memoryview(data)
                while view:
                    written = os.write(fd, view)
                    view = view[written:]
                os.fsync(fd)
            finally:
                os.close(fd)
            st = os.lstat(tmp_abs)
            if st.st_size != len(data):
                raise OSError(errno.EIO, "the new file came out a different size")
            how = publish_no_clobber(tmp_abs, final_abs)
        except OSError as exc:
            # Did it land anyway (a lost network reply)?
            st = _lstat(final_abs)
            if (not os.path.lexists(tmp_abs) and st is not None and stat.S_ISREG(st.st_mode)
                    and st.st_size == len(data) and _sha256_file(final_abs) == digest):
                how = "confirmed after an error"
            else:
                parked = None
                if os.path.lexists(tmp_abs):
                    parked = _park(tmp_abs, self.run_dir, UNFINISHED_DIR, _join_rel(job.folder, tmp))
                self.journal.write({"type": "abandoned", "i": i, "parked": parked})
                if isinstance(exc, FileExistsError):
                    self._ok()
                    self._skip_file(job, art_type, "something appeared at {} first".format(final))
                else:
                    self._fail(job, art_type, "could not write {} ({})".format(
                        final, exc.strerror or exc))
                return
        self.journal.write(dict(record, type="created", how=how))
        self.seen[(art_type, digest)] = job.unit_id
        self._ok()
        self.result.created.append(dict(record, path=_join_rel(job.folder, final)))


def _resolve_config(args: argparse.Namespace, env: Dict[str, str]) -> Tuple[str, Dict[str, Any]]:
    home = args.home or env.get(HOME_ENV) or ""
    folder = os.path.abspath(os.path.expanduser(home)) if home else online.default_project_dir()
    try:
        config = online.load_config(folder, environ=env)
    except ValueError as exc:
        raise UsageError(str(exc))
    return folder, config


def _parse_types(text: str) -> List[str]:
    wanted = [t.strip().lower() for t in (text or "").split(",") if t.strip()]
    aliases = {"logo": "clearlogo", "background": "fanart", "backdrop": "fanart"}
    wanted = [aliases.get(t, t) for t in wanted]
    bad = [t for t in wanted if t not in FETCH_TYPES]
    if bad or not wanted:
        raise UsageError("--types takes a comma-separated list of: {} (got: {}).".format(
            ", ".join(FETCH_TYPES), text))
    return [t for t in FETCH_TYPES if t in wanted]


def fetch(args: argparse.Namespace, reporter: Reporter, http_get: Optional[HttpGet],
          env: Dict[str, str], now: Optional[datetime.datetime]) -> int:
    types = _parse_types(args.types)
    if args.limit is not None and args.limit < 1:
        raise UsageError("--limit must be 1 or more.")
    plan_path, plan = load_plan(args.report)
    report_dir = os.path.dirname(os.path.abspath(plan_path))
    root = str(plan.get("root") or "")
    holding = str(plan.get("holding_dir") or "")
    if not root or not os.path.isabs(root) or not holding or not os.path.isabs(holding):
        raise UsageError("The plan does not say where the movie folder and holding folder are.")
    if not os.path.isdir(root):
        raise UsageError("The movie folder is not there: {}\nIs the drive connected?".format(root))
    if os.path.realpath(holding) == os.path.realpath(root):
        raise UsageError("The plan's holding folder is the movie folder itself: {}".format(holding))
    if not _same_drive(holding, root):
        raise UsageError("The holding folder must be on the same drive as the movie folder:\n"
                         "  {}".format(holding))
    config_dir, config = _resolve_config(args, env)
    if args.source == "tmdb" and not (config.get("tmdb_api_key") or config.get("tmdb_read_token")
                                      or config.get("fanart_api_key")):
        raise UsageError(online.missing_keys_message(["TMDB"], config_dir))
    cache_dir = os.path.abspath(os.path.expanduser(args.cache_dir)) if args.cache_dir else None
    if cache_dir and _inside(cache_dir, root):
        raise UsageError("The cache folder would be inside the movie folder: {}".format(cache_dir))
    sources = Sources(args.source, config, http_get=http_get, cache_dir=cache_dir,
                      log=reporter.log)

    reporter.phase(PHASE_FETCH, "Looking for movies that are missing artwork")
    sel = select_jobs(plan, types, sources, before_tidy=args.before_tidy, limit=args.limit)
    wanted = sum(len(j.types) for j in sel.jobs)
    reporter.say("{} movie(s) need {} picture(s) ({}); {} skipped, {} already have it by now."
                 .format(len(sel.jobs), wanted, ", ".join(types), len(sel.skipped), sel.already))
    reporter.say("Pictures come from: {}".format(sources.label()))
    _report_skips(reporter, sel.skipped)
    summary: Dict[str, Any] = {"movies": len(sel.jobs), "files_wanted": wanted,
                               "skipped_movies": len(sel.skipped), "already_there": sel.already,
                               "types": types, "source": sources.label()}

    if not args.yes:
        items = []
        for job in sel.jobs:
            for art_type in job.types:
                items.append({"src": sources.preview_source(art_type, job.imdb_id, job.tmdb_id),
                              "dst": _join_rel(job.folder, ART_BASENAMES[art_type]
                                               + DEFAULT_EXT[art_type]),
                              "reason": "missing {} for {}".format(art_type, job.name),
                              "category": "artwork", "size_bytes": 0,
                              "unit_id": job.unit_id, "art_type": art_type})
        if not reporter.json_mode:
            for item in items[:40]:
                reporter.say("  would add  {}".format(item["dst"]))
            if len(items) > 40:
                reporter.say("  ... and {} more".format(len(items) - 40))
            reporter.say("This was a preview: nothing was downloaded or changed. Add --yes to "
                         "fetch the artwork.")
        reporter.done(EXIT_OK, report_dir=report_dir, plan=os.path.abspath(plan_path),
                      preview=True, run_dir=None, journal=None, result=None,
                      preview_items=items[:PREVIEW_CAP], skipped=sel.skipped[:PREVIEW_CAP],
                      summary=summary)
        return EXIT_OK

    run_dir = make_run_dir(holding, now)
    fetcher = _Fetcher(plan, plan_path, sources, Downloader(http_get), reporter, run_dir,
                       args.before_tidy, now)
    result = fetcher.result
    total = len(sel.jobs)
    try:
        with _StopFlag() as stop:
            for n, job in enumerate(sel.jobs, 1):
                if stop.requested:
                    result.interrupted = True
                    break
                made_before = len(result.created)
                fetcher.do_job(job)
                made = [c["name"] for c in result.created[made_before:]]
                reporter.progress(PHASE_FETCH, n, total, "{}: {}".format(
                    job.name, ", ".join(made) + " added" if made else "nothing added"))
                if made and not reporter.json_mode:
                    reporter.say("  [{}/{}] {}: added {}".format(n, total, job.name,
                                                                 ", ".join(made)))
                if result.gave_up:
                    break
    finally:
        fetcher.journal.close()

    journal_path = fetcher.journal.path if fetcher.journal.started else None
    result_path = None
    summary.update(created=len(result.created), created_bytes=result.created_bytes,
                   not_found=len(result.not_found), failed=len(result.failed),
                   skipped_files=len(result.skipped_files), stopped=result.gave_up,
                   interrupted=result.interrupted, web_requests=fetcher.downloader.requests)
    if journal_path:
        result_path = os.path.join(run_dir, RESULT_NAME)
        _write_json(result_path, {
            "kind": "artwork-result", "version": JOURNAL_VERSION, "created_at": _iso(now),
            "plan": os.path.abspath(plan_path), "library": root, "run_dir": run_dir,
            "journal": journal_path, "summary": summary, "created": result.created,
            "not_found": result.not_found, "failed": result.failed,
            "skipped_files": result.skipped_files, "skipped_movies": sel.skipped})
    for f in result.failed[:10]:
        reporter.log("warning", "{} {}: {}".format(f["title"], f.get("art_type") or "lookup",
                                                   f["reason"]))
    reporter.say("Added {} picture(s) ({}); {} not found online, {} failed, {} skipped.".format(
        len(result.created), human_size(result.created_bytes), len(result.not_found),
        len(result.failed), len(result.skipped_files)))
    exit_code = EXIT_OK
    if result.gave_up:
        reporter.log("error", "Stopped after {} failures in a row (is the internet or the drive "
                     "down?). Everything added so far is on the undo list.".format(
                         MAX_FAILS_IN_A_ROW))
        exit_code = EXIT_ERROR
    if result.interrupted:
        reporter.log("warning", "Stopped early (Ctrl-C). Everything added so far is on the "
                     "undo list.")
        exit_code = EXIT_INTERRUPTED
    if journal_path:
        reporter.say("Undo list: {}".format(journal_path))
        reporter.say("To take the new artwork back out:")
        reporter.say('  python3 -B -m plexfixer.artwork undo "{}" --yes'.format(run_dir))
    reporter.done(exit_code, report_dir=report_dir, plan=os.path.abspath(plan_path),
                  preview=False, run_dir=run_dir if journal_path else None,
                  journal=journal_path, result=result_path, skipped=sel.skipped[:PREVIEW_CAP],
                  summary=summary)
    return exit_code


def _report_skips(reporter: Reporter, skipped: Sequence[Dict[str, str]]) -> None:
    by_reason: Dict[str, int] = {}
    for s in skipped:
        by_reason[s["reason"]] = by_reason.get(s["reason"], 0) + 1
    for reason, count in sorted(by_reason.items(), key=lambda kv: (-kv[1], kv[0])):
        reporter.log("info", "{} movie(s) left alone: {}".format(count, reason))


def _write_json(path: str, data: Any) -> None:
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# undo
# ---------------------------------------------------------------------------

def read_journal(path: str) -> Tuple[str, str, Dict[str, Any], List[Dict[str, Any]]]:
    """(run dir, journal path, header, records). A cut-off last line is ignored."""
    journal = os.path.join(path, JOURNAL_NAME) if os.path.isdir(path) else path
    if not os.path.isfile(journal):
        raise UsageError("No artwork undo list ({}) was found at: {}".format(JOURNAL_NAME, path))
    header: Dict[str, Any] = {}
    records: List[Dict[str, Any]] = []
    try:
        with open(journal, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, dict):
                    continue
                if rec.get("type") == "header" and not header:
                    header = rec
                else:
                    records.append(rec)
    except OSError as exc:
        raise UsageError("The undo list could not be read: {} ({})".format(journal, exc))
    if header.get("kind") != "artwork":
        raise UsageError("This is not an artwork undo list: {}".format(journal))
    return os.path.dirname(os.path.abspath(journal)), journal, header, records


# Why undo could not take out a file this run made: it is not where the run put it.
GONE_REASON = ("not there any more (a later run may have moved or renamed its folder; "
               "undo that run first)")

def undo(args: argparse.Namespace, reporter: Reporter) -> int:
    run_dir, journal_path, header, records = read_journal(args.run_dir)
    root = str(header.get("library") or "")
    if not root or not os.path.isdir(root):
        raise UsageError("The movie folder is not there: {}\nIs the drive connected?".format(
            root or "(unknown)"))
    intents: Dict[int, Dict[str, Any]] = {}
    created: Set[int] = set()
    abandoned: Dict[int, Dict[str, Any]] = {}
    undone: Set[int] = set()
    for rec in records:
        try:
            i = int(rec.get("i"))
        except (TypeError, ValueError):
            continue
        kind = rec.get("type")
        if kind == "intent":
            intents[i] = rec
        elif kind == "created":
            created.add(i)
            intents.setdefault(i, rec)
        elif kind == "abandoned":
            abandoned[i] = rec
        elif kind == "undone":
            undone.add(i)

    # What is still to do: (i, record, [names to take out])
    todo: List[Tuple[int, Dict[str, Any], List[str]]] = []
    for i in sorted(intents):
        if i in undone:
            continue
        rec = intents[i]
        if i in created:
            wanted = [str(rec.get("name") or ""), str(rec.get("tmp") or "")]
        elif i in abandoned:
            wanted = [] if abandoned[i].get("parked") else [str(rec.get("tmp") or "")]
        else:                                     # cut short (crash): either may be there
            wanted = [str(rec.get("name") or ""), str(rec.get("tmp") or "")]
        todo.append((i, rec, [w for w in wanted if w]))

    def look(rec: Dict[str, Any], name: str) -> Tuple[Optional[str], Optional[str]]:
        """(absolute path, None) when this is our unchanged file; (None, why) otherwise."""
        try:
            path = safe_join_src(root, _join_rel(str(rec.get("folder") or ""), name))
        except ValueError:
            return None, "unsafe path in the undo list"
        if "/" in name or not str(rec.get("folder") or ""):
            return None, "unsafe path in the undo list"
        path = _existing(path)
        state, st = _lstat_state(path)
        if state == "unknown":
            return None, NO_ANSWER
        if st is None:
            return None, "not there"
        if not stat.S_ISREG(st.st_mode):
            return None, "not a plain file any more"
        if st.st_size != int(rec.get("size") or -1) or _sha256_file(path) != rec.get("sha256"):
            return None, "changed since Plex Fixer made it"
        return path, None

    if not args.yes:
        items = []
        for i, rec, wanted in todo:
            for name in wanted:
                path, why = look(rec, name)
                if path is None:
                    continue
                rel = _join_rel(str(rec.get("folder")), name)
                items.append({"src": rel, "dst": _join_rel(TAKEN_OUT_DIR, rel),
                              "reason": "take back out the {} Plex Fixer added".format(
                                  rec.get("art_type") or "artwork"),
                              "category": "artwork", "size_bytes": int(rec.get("size") or 0),
                              "art_type": rec.get("art_type"), "unit_id": rec.get("unit_id")})
        if not reporter.json_mode:
            for item in items[:40]:
                reporter.say("  would take out  {}".format(item["src"]))
            if len(items) > 40:
                reporter.say("  ... and {} more".format(len(items) - 40))
        reporter.say("{} file(s) would be moved into the run folder {}. This was a preview; "
                     "add --yes to do it.".format(len(items), run_dir))
        reporter.done(EXIT_OK, run_dir=run_dir, journal=journal_path, result=None, preview=True,
                      preview_items=items[:PREVIEW_CAP],
                      summary={"files": len(items), "entries": len(todo)})
        return EXIT_OK

    reporter.phase(PHASE_UNDO, "Taking the added artwork back out")
    journal = Journal(journal_path, header, append=True)
    moved: List[Dict[str, Any]] = []
    left: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []
    interrupted = False
    try:
        with _StopFlag() as stop:
            for n, (i, rec, wanted) in enumerate(todo, 1):
                if stop.requested:
                    interrupted = True
                    break
                ok = True
                done_names = []
                for name in wanted:
                    path, why = look(rec, name)
                    rel = _join_rel(str(rec.get("folder") or ""), name)
                    if path is None:
                        if why == "not there" and i in created and name == rec.get("name"):
                            # The file this run made is gone from where it put it: most
                            # likely a newer run moved or renamed the folder. Nothing was
                            # taken out, so this entry is not undone; try again later.
                            ok = False
                            failed.append({"path": rel, "reason": GONE_REASON})
                        elif why == NO_ANSWER:          # try again next time
                            ok = False
                            failed.append({"path": rel, "reason": why})
                        elif why != "not there":
                            left.append({"path": rel, "reason": why})
                        continue
                    parked = _park(path, run_dir, TAKEN_OUT_DIR, rel)
                    if parked is None:
                        ok = False
                        failed.append({"path": rel, "reason": "could not move it"})
                        continue
                    done_names.append(name)
                    moved.append({"path": rel, "to": parked, "size": int(rec.get("size") or 0)})
                if ok:
                    journal.write({"type": "undone", "i": i, "moved": done_names})
                reporter.progress(PHASE_UNDO, n, len(todo), "{}: {}".format(
                    rec.get("title") or rec.get("unit_id") or "",
                    "taken out" if done_names else "nothing to take out"))
    finally:
        journal.close()
    summary = {"moved": len(moved), "left_alone": len(left), "failed": len(failed),
               "interrupted": interrupted, "failed_items": failed[:PREVIEW_CAP]}
    result_path = os.path.join(run_dir, UNDO_RESULT_NAME)
    _write_json(result_path, {"kind": "artwork-undo-result", "created_at": _iso(),
                              "run_dir": run_dir, "journal": journal_path, "summary": summary,
                              "moved": moved, "left_alone": left, "failed": failed})
    for item in left[:10]:
        reporter.log("warning", "{} was left where it is: {}".format(item["path"], item["reason"]))
    for item in failed[:10]:
        reporter.log("error", "{}: {}".format(item["path"], item["reason"]))
    if any(item["reason"] == GONE_REASON for item in failed):
        reporter.say("Some files this run added are not where it put them, so they were not "
                     "taken out. If a later run moved or renamed their folders, undo that run "
                     "first, then undo this one again.")
    reporter.say("Took {} added file(s) back out into {} (nothing was deleted).".format(
        len(moved), os.path.join(run_dir, TAKEN_OUT_DIR)))
    exit_code = EXIT_INTERRUPTED if interrupted else (EXIT_ERROR if failed else EXIT_OK)
    reporter.done(exit_code, run_dir=run_dir, journal=journal_path, result=result_path,
                  preview=False, summary=summary)
    return exit_code


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise UsageError("{}\n{}".format(message, self.format_usage().strip()))


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="python3 -m plexfixer.artwork",
                     description="Fetch missing posters, backgrounds and logos into the movie "
                                 "folders of a Plex Fixer plan (and take them back out).")
    sub = parser.add_subparsers(dest="command", parser_class=_Parser)
    f = sub.add_parser("fetch", help="download missing artwork for the movies in a report")
    f.add_argument("report", help="the report folder (or its plan.json)")
    f.add_argument("--yes", action="store_true", help="really do it (default: only a preview)")
    f.add_argument("--limit", type=int, default=None, metavar="N",
                   help="only the first N movies that need artwork")
    f.add_argument("--types", default=",".join(FETCH_TYPES),
                   help="which artwork: poster,fanart,clearlogo (default: all three)")
    f.add_argument("--source", choices=("auto", "tmdb", "free"), default="auto",
                   help="auto: TMDB/fanart.tv when keys are set, plus the free service; "
                        "tmdb: keys only; free: the free service only")
    f.add_argument("--before-tidy", action="store_true",
                   help="also add artwork to movies the tidy-up still has to move")
    f.add_argument("--home", metavar="DIR", help="folder with config.local.json "
                   "(default: $PLEXFIXER_HOME, else the Plex Fixer folder)")
    f.add_argument("--cache-dir", metavar="DIR", help="keep TMDB/fanart.tv answers here")
    f.add_argument("--json-progress", action="store_true",
                   help="print JSON lines for the Mac app instead of text")
    u = sub.add_parser("undo", help="take the artwork of one run back out (into its run folder)")
    u.add_argument("run_dir", help="the run folder (\"<date> artwork\" in the holding folder)")
    u.add_argument("--yes", action="store_true", help="really do it (default: only a preview)")
    u.add_argument("--json-progress", action="store_true",
                   help="print JSON lines for the Mac app instead of text")
    return parser


def main(argv: Optional[Sequence[str]] = None, http_get: Optional[HttpGet] = None,
         environ: Optional[Dict[str, str]] = None, now: Optional[datetime.datetime] = None,
         stdout=None, stderr=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    json_mode = "--json-progress" in argv
    command = COMMAND_UNDO if argv[:1] == ["undo"] else COMMAND_FETCH
    reporter = Reporter(command, json_mode, stdout=stdout, stderr=stderr)
    env = dict(os.environ if environ is None else environ)
    try:
        args = build_parser().parse_args(argv)
        if args.command == "fetch":
            return fetch(args, reporter, http_get, env, now)
        if args.command == "undo":
            return undo(args, reporter)
        raise UsageError("Say what to do: fetch <report folder> or undo <run folder>.\n"
                         + build_parser().format_usage().strip())
    except UsageError as exc:
        reporter.error(EXIT_USAGE, str(exc))
        return EXIT_USAGE
    except ArtworkError as exc:
        reporter.error(EXIT_ERROR, str(exc))
        return EXIT_ERROR
    except KeyboardInterrupt:
        reporter.error(EXIT_INTERRUPTED, "Stopped (Ctrl-C).")
        return EXIT_INTERRUPTED
    except SystemExit as exc:                       # --help
        return int(exc.code or 0) if isinstance(exc.code, int) else EXIT_OK
    except Exception as exc:  # noqa: BLE001 - last resort: a plain message, not a traceback
        reporter.error(EXIT_ERROR, "Something unexpected went wrong: {}: {}".format(
            exc.__class__.__name__, exc))
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
