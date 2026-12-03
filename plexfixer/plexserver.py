"""Plex Media Server integration: ask Plex to rescan a library after a tidy.

After Plex Fixer has tidied a folder, Plex only notices the changes at its next
scheduled scan. This module tells the user's Plex Media Server to rescan just
the library that holds that folder (and, if asked, to empty that library's
trash afterwards), so the result shows up in Plex straight away.

It uses Plex's documented HTTP API (JSON with ``Accept: application/json``;
XML answers from older servers are understood too):

- ``GET /identity`` (no token): is a Plex server answering at this address?
- ``GET /library/sections`` (token): the libraries, their type (movie, show,
  ...) and their folders (``<Location path=...>``) *as the server sees them*.
- ``GET /library/sections/{key}/refresh[?path=<server folder>]``: scan a whole
  library, or only one folder of it (a "partial scan").
- ``PUT /library/sections/{key}/emptyTrash``: forget items whose files are gone.

The server may see the library under a different path than this Mac does
(``/Volumes/Plex HD/Plex Media Storage/Movies`` here,
``D:\\Plex Media Storage\\Movies`` on a Windows server, ``/mnt/media/Movies`` on
a NAS), so ``section_for_folder`` matches folders by the folder names they end
with and translates a local folder into the server's own path for partial scans.

The token works like a password. It is sent only in the ``X-Plex-Token`` header
(never in a URL), only to the configured server (redirects and proxies are not
followed), and it is blanked out of every error message and error answer.

Command line (one JSON object on stdout with ``--json``)::

    python3 -B -m plexfixer.plexserver check [--json]
    python3 -B -m plexfixer.plexserver sections [--json]
    python3 -B -m plexfixer.plexserver refresh <library folder> [--path SUBFOLDER]...
            [--empty-trash] [--type movie|show] [--wait SECONDS] [--json]
    (every command also takes --server plex|jellyfin|emby|kodi; default plex)

Plex address and token: the token from ``PLEXFIXER_PLEX_TOKEN`` (preferred: a
command line can be seen by other programs), else ``--token``; the address from
``--url``, else ``PLEXFIXER_PLEX_URL``; else ``plex_url`` /
``plex_token`` in ``config.local.json`` (in ``--home``, else
``$PLEXFIXER_CONFIG_DIR``, else ``$PLEXFIXER_HOME``, else the Plex Fixer
folder). With no address at all, a Plex server on this Mac
(http://127.0.0.1:32400) is used when one answers.

Jellyfin and Emby (``--server jellyfin|emby``): ``POST /Library/Refresh`` with the
API key from ``PLEXFIXER_MEDIASERVER_KEY`` in the ``X-Emby-Token`` header. Kodi
(``--server kodi``): JSON-RPC ``VideoLibrary.Scan`` at ``/jsonrpc``, with the
optional user name / password from ``PLEXFIXER_KODI_USER`` /
``PLEXFIXER_KODI_PASSWORD``. Their address: ``--url``, else
``PLEXFIXER_MEDIASERVER_URL``, else a server on this Mac.

Standard library only, Python 3.9+, no threads or processes.
"""
from __future__ import annotations

import argparse
import base64
import http.client as _httpclient
import json
import math
import os
import re
import socket
import ssl
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from plexfixer import __version__

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

PRODUCT = "Plex Fixer"
DEFAULT_PORT = 32400
LOCAL_URL = "http://127.0.0.1:32400"
HTTP_TIMEOUT_S = 15.0
DISCOVER_TIMEOUT_S = 1.0
MAX_BODY_BYTES = 10_000_000

CONFIG_FILENAME = "config.local.json"
HOME_ENV = "PLEXFIXER_HOME"                # the app's data folder (see MAC-APP-CONTRACT.md)
CONFIG_DIR_ENV = "PLEXFIXER_CONFIG_DIR"    # test runs point this at an empty folder
URL_ENV = "PLEXFIXER_PLEX_URL"
TOKEN_ENV = "PLEXFIXER_PLEX_TOKEN"
CONFIG_URL_KEY = "plex_url"
CONFIG_TOKEN_KEY = "plex_token"
CONFIG_CLIENT_ID_KEY = "plex_client_id"

DEFAULT_WAIT_S = 300.0      # --empty-trash waits this long (at most) for the scan to finish
POLL_INTERVAL_S = 2.0
START_GRACE_S = 6.0         # a scan that never shows as running after this long counts as done
MAX_PARTIAL_SCANS = 50      # more --path folders than this: one whole-library scan instead
HIDDEN = "<hidden>"

EXIT_OK = 0
EXIT_UNEXPECTED = 1
EXIT_USAGE = 2              # no address/token, folder not in a Plex library, bad option
EXIT_UNREACHABLE = 4        # no Plex server answered
EXIT_AUTH = 5               # the token was refused (401) or not allowed (403)
EXIT_PLEX = 6               # Plex answered something unexpected
EXIT_INTERRUPTED = 130

TYPE_LABELS = {"movie": "movies", "show": "TV shows", "artist": "music", "photo": "photos"}

TOKEN_HELP = (
    "To find your token: open Plex in a web browser and sign in, open any movie, click the "
    "three dots and choose Get Info, then View XML. The address of the page that opens ends "
    "with X-Plex-Token=...; the token is the part after the = sign.")


# ---------------------------------------------------------------------------
# Errors (every message is plain English and never contains the token)
# ---------------------------------------------------------------------------

class PlexError(Exception):
    """A problem talking to Plex. ``kind`` is a stable word for the app."""

    kind = "plex_error"
    exit_code = EXIT_PLEX


class PlexConfigError(PlexError):
    """The address, token, folder or config.local.json is missing or wrong."""

    kind = "config"
    exit_code = EXIT_USAGE


class PlexNoToken(PlexConfigError):
    kind = "no_token"


class PlexUnreachable(PlexError):
    """Nothing answered at the address (or it did not answer in time)."""

    kind = "not_found"
    exit_code = EXIT_UNREACHABLE


class PlexNoServer(PlexUnreachable):
    """No address is set and no Plex server runs on this Mac."""

    kind = "no_server"


class PlexAuthError(PlexError):
    """HTTP 401: the token is missing, mistyped or out of date."""

    kind = "auth"
    exit_code = EXIT_AUTH


class PlexForbidden(PlexAuthError):
    """HTTP 403: the token works but may not manage this server."""

    kind = "forbidden"


class PlexResponseError(PlexError):
    """Plex answered with an error status or something that is not Plex."""

    kind = "bad_response"


class NoMatchingSection(PlexError):
    """The folder is not inside any of the server's libraries."""

    kind = "no_section"
    exit_code = EXIT_USAGE


class AmbiguousSection(NoMatchingSection):
    """The folder matches more than one library equally well."""

    kind = "ambiguous"


# ---------------------------------------------------------------------------
# Small helpers: tokens, addresses, redaction
# ---------------------------------------------------------------------------

_TOKEN_IN_TEXT = re.compile(r"(X-Plex-Token=)[^&#\s'\"<>]+", re.IGNORECASE)


def redact(text: Any, token: Optional[str] = None) -> str:
    """``text`` with the token (and any ``X-Plex-Token=...`` value) replaced by <hidden>."""
    out = str(text)
    if token:
        out = out.replace(token, HIDDEN)
        quoted = urllib.parse.quote(token, safe="")
        if quoted != token:
            out = out.replace(quoted, HIDDEN)
    return _TOKEN_IN_TEXT.sub(lambda m: m.group(1) + HIDDEN, out)


def clean_token(value: Any) -> Optional[str]:
    """A usable token string, or None for empty values and copied placeholders.

    Accepts a pasted ``X-Plex-Token=abc`` or a whole Plex Web "View XML" address
    and keeps only the token itself.
    """
    if value is None:
        return None
    text = str(value).strip().strip("\"'").strip()
    found = re.search(r"X-Plex-Token=([^&#\s'\"<>]+)", text, re.IGNORECASE)
    if found:
        text = found.group(1)
    low = text.lower()
    if (not text or text in ("...", "\u2026") or low.startswith(("<", "paste", "your ", "your_"))
            or any(ch.isspace() for ch in text)):
        return None
    return text


def split_server_url(text: Any, default_port: int = DEFAULT_PORT,
                     name: str = "Plex") -> Tuple[str, Optional[str]]:
    """``(base URL, token found in it or None)`` for whatever address the user typed.

    "192.168.1.20" -> "http://192.168.1.20:32400"; a pasted Plex Web address keeps
    only scheme, host and port (and gives back an ``X-Plex-Token`` found in it).
    ``default_port`` / ``name`` serve the other media servers (Jellyfin 8096, ...).
    Raises PlexConfigError for something that cannot be a server address.
    """
    raw = str(text or "").strip().strip("\"'").strip()
    if not raw:
        raise PlexConfigError("No {} server address was given.".format(name))
    example = "http://192.168.1.20:{}".format(default_port)
    token = clean_token(raw) if re.search(r"X-Plex-Token=", raw, re.IGNORECASE) else None
    had_scheme = "://" in raw
    if not had_scheme:
        raw = "http://" + raw
    try:
        parts = urllib.parse.urlsplit(raw)
        port = parts.port
    except ValueError:
        raise PlexConfigError(
            "\"{}\" is not a {} server address. It should look like "
            "{}.".format(redact(text, token), name, example)) from None
    scheme = parts.scheme.lower()
    host = parts.hostname or ""
    if scheme not in ("http", "https") or not host:
        raise PlexConfigError(
            "\"{}\" is not a {} server address. It should look like "
            "{}.".format(redact(text, token), name, example))
    if host == "plex.tv" or host.endswith(".plex.tv"):
        raise PlexConfigError(
            "That is the address of the Plex website, not of your own Plex server. Use the "
            "address of the computer that runs Plex Media Server, for example "
            "http://192.168.1.20:32400 (or leave it empty when Plex runs on this Mac).")
    if port is None and not had_scheme:
        port = default_port
    host_text = "[{}]".format(host) if ":" in host else host
    base = "{}://{}{}".format(scheme, host_text, ":{}".format(port) if port else "")
    return base, token


def default_client_id() -> str:
    """A stable X-Plex-Client-Identifier for this computer (a hash, not the computer name)."""
    try:
        host = socket.gethostname()
    except OSError:
        host = ""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "plexfixer:" + host))


def _platform_name() -> str:
    if sys.platform == "darwin":
        return "macOS"
    if sys.platform.startswith("win"):
        return "Windows"
    return "Linux"


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() in ("1", "true", "yes")


# ---------------------------------------------------------------------------
# Config (config.local.json + environment)
# ---------------------------------------------------------------------------

def default_project_dir() -> str:
    """The Plex Fixer folder (the folder that holds the ``plexfixer`` package)."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def config_dir(home: Optional[str] = None, environ: Optional[Dict[str, str]] = None) -> str:
    """Folder whose config.local.json is read.

    --home, else $PLEXFIXER_CONFIG_DIR (the test suite points it at an empty
    folder; like cli.py it wins over $PLEXFIXER_HOME, so a test run never sees
    the real token), else $PLEXFIXER_HOME (the Mac app's folder), else the Plex
    Fixer folder. "~" is expanded, as cli.py does.
    """
    env = os.environ if environ is None else environ
    for value in (home, env.get(CONFIG_DIR_ENV), env.get(HOME_ENV)):
        if value and str(value).strip():
            return os.path.expanduser(str(value).strip())
    return default_project_dir()


def load_config(home: Optional[str] = None,
                environ: Optional[Dict[str, str]] = None) -> Dict[str, Optional[str]]:
    """``{"plex_url", "plex_token", "plex_client_id", "path"}`` (None for anything missing).

    The environment variables PLEXFIXER_PLEX_URL / PLEXFIXER_PLEX_TOKEN override the
    file. Raises PlexConfigError when the file exists but is not a JSON object.
    """
    env = os.environ if environ is None else environ
    path = os.path.join(config_dir(home, env), CONFIG_FILENAME)
    data: Dict[str, Any] = {}
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8-sig") as fh:
                data = json.load(fh)
        except json.JSONDecodeError as exc:
            raise PlexConfigError(
                "{} is not valid JSON (line {}, column {}: {}). Check the quotes, commas and "
                "curly braces; the format is {{\"plex_url\": \"http://192.168.1.20:32400\", "
                "\"plex_token\": \"...\"}}.".format(path, exc.lineno, exc.colno, exc.msg)) from None
        except (OSError, UnicodeDecodeError) as exc:
            raise PlexConfigError("Could not read {}: {}".format(path, exc)) from None
        if not isinstance(data, dict):
            raise PlexConfigError(
                "{} must contain one JSON object with curly braces, like "
                "{{\"plex_url\": \"http://192.168.1.20:32400\", \"plex_token\": \"...\"}}."
                .format(path))
    url = data.get(CONFIG_URL_KEY)
    url = str(url).strip() if isinstance(url, str) and url.strip() else None
    token = clean_token(data.get(CONFIG_TOKEN_KEY))
    client_id = data.get(CONFIG_CLIENT_ID_KEY)
    client_id = str(client_id).strip() if isinstance(client_id, str) and client_id.strip() else None
    env_url = (env.get(URL_ENV) or "").strip()
    env_token = clean_token(env.get(TOKEN_ENV))
    return {
        CONFIG_URL_KEY: env_url or url,
        CONFIG_TOKEN_KEY: env_token or token,
        CONFIG_CLIENT_ID_KEY: client_id,
        "path": path,
    }


# ---------------------------------------------------------------------------
# HTTP transport
# ---------------------------------------------------------------------------

# http(method, url, headers, timeout[, data]) -> (status, body); a request body is passed
# only when there is one (Kodi, Jellyfin/Emby POSTs). Network problems raise
# (OSError / urllib.error.URLError / http.client.HTTPException); PlexServer turns
# them into PlexUnreachable.
HttpFunc = Callable[..., Tuple[int, bytes]]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect, so the token header can never travel to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def urllib_http(method: str, url: str, headers: Dict[str, str],
                timeout: float, data: Optional[bytes] = None) -> Tuple[int, bytes]:
    """Default transport (urllib, no proxies, no redirects). Returns (status, body).

    ``data`` is the request body (Kodi's JSON-RPC and Jellyfin/Emby POSTs).
    """
    req = urllib.request.Request(url, data=data, headers=dict(headers), method=method)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return int(resp.status), resp.read(MAX_BODY_BYTES)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(MAX_BODY_BYTES) or b""
        except Exception:  # the error body is optional
            body = b""
        try:
            exc.close()
        except Exception:  # Python 3.9: an HTTPError without a body raises KeyError here
            pass
        return int(exc.code), body


# ---------------------------------------------------------------------------
# Answers: JSON or XML MediaContainer -> plain dicts
# ---------------------------------------------------------------------------

def _xml_to_dict(elem: ET.Element) -> Dict[str, Any]:
    out: Dict[str, Any] = dict(elem.attrib)
    for child in elem:
        out.setdefault(child.tag, []).append(_xml_to_dict(child))
    return out


def parse_container(body: bytes) -> Dict[str, Any]:
    """The MediaContainer of a Plex answer as a dict (child elements become lists).

    Raises ValueError when the answer is neither Plex JSON nor Plex XML. XML with a
    DOCTYPE or ENTITY declaration is refused: Plex never sends one, and the expat
    in macOS's own Python 3.9 (2.2.8) has no limit on entity expansion, so such an
    answer could tie up the Mac ("billion laughs").
    """
    text = (body or b"").lstrip()
    if text.startswith(b"\xef\xbb\xbf"):
        text = text[3:].lstrip()
    if text[:1] == b"<":
        upper = text.upper()
        if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
            raise ValueError("the XML answer declares a DOCTYPE or ENTITY, which Plex never does")
        try:
            root = ET.fromstring(text)
        except ET.ParseError as exc:
            raise ValueError("not valid XML: {}".format(exc)) from None
        if root.tag != "MediaContainer":
            raise ValueError("the XML answer has no MediaContainer")
        return _xml_to_dict(root)
    try:
        data = json.loads(text.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        raise ValueError("neither JSON nor XML") from None
    container = data.get("MediaContainer") if isinstance(data, dict) else None
    if not isinstance(container, dict):
        raise ValueError("the JSON answer has no MediaContainer")
    return container


def _children(container: Dict[str, Any], tag: str) -> List[Dict[str, Any]]:
    value = container.get(tag)
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    return []


# ---------------------------------------------------------------------------
# Libraries and folder matching
# ---------------------------------------------------------------------------

@dataclass
class Section:
    """One Plex library ("section")."""

    key: str
    title: str
    type: str
    locations: List[str] = field(default_factory=list)
    agent: str = ""
    scanner: str = ""
    uuid: str = ""
    refreshing: bool = False

    @property
    def type_label(self) -> str:
        return TYPE_LABELS.get(self.type, self.type or "other")

    def to_dict(self) -> Dict[str, Any]:
        return {"key": self.key, "title": self.title, "type": self.type,
                "locations": list(self.locations), "agent": self.agent,
                "scanner": self.scanner, "uuid": self.uuid, "refreshing": self.refreshing}


@dataclass
class FolderMatch:
    """Which library holds a local folder, and what that folder is called on the server.

    ``how``: "exact" (same path), "inside" (a folder inside a library folder, same
    path), "suffix" (the paths end with the same 2+ folder names) or "name" (only
    the last folder name is the same, and only one library has it).
    """

    section: Section
    location: str            # the library folder, as the server sees it
    server_path: str         # the local folder, as the server sees it
    how: str
    common: int              # folder names that matched
    is_root: bool            # the local folder IS the library folder

    @property
    def key(self) -> str:
        return self.section.key

    def to_dict(self) -> Dict[str, Any]:
        return {"section": self.section.to_dict(), "location": self.location,
                "server_path": self.server_path, "match": self.how,
                "common_folders": self.common, "is_library_folder": self.is_root}


def split_path(path: Any) -> List[str]:
    """Folder names of a Mac, Linux or Windows path ("D:" stays as the first name)."""
    text = unicodedata.normalize("NFC", str(path)).replace("\\", "/")
    return [part for part in text.split("/") if part not in ("", ".")]


def _fold(parts: Sequence[str]) -> List[str]:
    return [part.casefold() for part in parts]


def _common_suffix(a: Sequence[str], b: Sequence[str]) -> int:
    count = 0
    while count < len(a) and count < len(b) and a[-1 - count] == b[-1 - count]:
        count += 1
    return count


def server_join(location: str, extra: Sequence[str]) -> str:
    """``location`` + folder names, with the server's own separator (\\ for Windows)."""
    if not extra:
        return location
    windows = "\\" in location or bool(re.match(r"^[A-Za-z]:", location))
    sep = "\\" if windows else "/"
    return location.rstrip("/\\") + sep + sep.join(extra)


def match_folder(local_folder: str, sections: Sequence[Section],
                 kind: Optional[str] = None) -> FolderMatch:
    """The library that holds ``local_folder`` (a path on this Mac). Pure string work.

    Tries, best first: the same path (the folder or a folder inside a library
    folder), then the longest common ending of at least 2 folder names
    (case-insensitive; the local folder or one of its parent folders may be the
    library folder), then a unique match of the last folder name alone.
    ``kind`` ("movie"/"show") limits the search to that type of library.
    Raises NoMatchingSection / AmbiguousSection with a plain-English message.
    """
    local = split_path(local_folder)
    if not local:
        raise NoMatchingSection("No folder was given.")
    lf = _fold(local)
    scored: List[Tuple[Tuple[int, int, int], FolderMatch]] = []
    by_name: List[FolderMatch] = []
    wanted = [s for s in sections if not kind or s.type == kind]
    for sec in wanted:
        for loc in sec.locations:
            sp = split_path(loc)
            if not sp:
                continue
            sf = _fold(sp)
            if lf[:len(sf)] == sf:
                rest = local[len(sf):]
                match = FolderMatch(sec, loc, server_join(loc, rest),
                                    "inside" if rest else "exact", len(sf), not rest)
                scored.append(((3, len(sf), int(not rest)), match))
                continue
            best_k, best_j = 0, 0
            for j in range(len(lf), 0, -1):       # the folder itself, then its parents
                k = _common_suffix(lf[:j], sf)
                if k > best_k:
                    best_k, best_j = k, j
            if best_k >= 2:
                rest = local[best_j:]
                scored.append(((2, best_k, int(not rest)),
                               FolderMatch(sec, loc, server_join(loc, rest), "suffix",
                                           best_k, not rest)))
            elif lf[-1] == sf[-1]:
                # Only the folder's own name is the same ("Movies" vs "/mnt/media/Movies").
                by_name.append(FolderMatch(sec, loc, loc, "name", 1, True))
    if scored:
        scored.sort(key=lambda item: item[0], reverse=True)
        top = scored[0][0]
        tied = [m for score, m in scored if score == top]
        if len({m.section.key for m in tied}) > 1:
            raise AmbiguousSection(_ambiguous_message(local_folder, tied))
        return tied[0]
    if by_name:
        if len({m.section.key for m in by_name}) > 1:
            raise AmbiguousSection(_ambiguous_message(local_folder, by_name))
        return by_name[0]
    raise NoMatchingSection(_no_match_message(local_folder, wanted, kind))


def _ambiguous_message(folder: str, matches: Sequence[FolderMatch]) -> str:
    names = sorted({"\"{}\" ({})".format(m.section.title, m.location) for m in matches})
    return ("Plex has more than one library that could hold this folder:\n  {}\n{}\n"
            "To be safe, Plex Fixer did not rescan anything. Rescan the right library in "
            "Plex yourself (from the command line, --type movie or --type show can tell "
            "them apart).".format(folder, "\n".join("  " + n for n in names)))


_KIND_WORDS = {"movie": "movie ", "show": "TV "}


def _no_match_message(folder: str, sections: Sequence[Section], kind: Optional[str]) -> str:
    lines = ["None of your Plex libraries uses this folder:", "  " + folder]
    if sections:
        lines.append("Plex's {}libraries use these folders:".format(_KIND_WORDS.get(kind or "", "")))
        for sec in sections:
            for loc in sec.locations or ["(no folder)"]:
                lines.append("  {} ({}): {}".format(sec.title, sec.type_label, loc))
    else:
        lines.append("Plex has no {}libraries yet.".format(_KIND_WORDS.get(kind or "", "")))
    lines.append("Add the folder to a library in Plex (Settings > Manage > Libraries), "
                 "or rescan the library in Plex yourself.")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# The client
# ---------------------------------------------------------------------------

def _sleep(seconds: float) -> None:
    """Sleep (module-level so tests can patch it)."""
    time.sleep(seconds)


def _now() -> float:
    """Monotonic clock (module-level so tests can patch it)."""
    return time.monotonic()


class PlexServer:
    """A Plex Media Server at ``url`` (``http://host:32400``), used with ``token``."""

    def __init__(self, url: str, token: Optional[str] = None, http: Optional[HttpFunc] = None,
                 timeout: float = HTTP_TIMEOUT_S, client_id: Optional[str] = None):
        base, token_in_url = split_server_url(url)
        self.url = base
        self._token = clean_token(token) or token_in_url
        self._http: HttpFunc = http or urllib_http
        self.timeout = float(timeout)
        self.client_id = client_id or default_client_id()

    def __repr__(self) -> str:
        return "PlexServer({!r}, token={})".format(self.url, "set" if self._token else "none")

    @property
    def has_token(self) -> bool:
        return bool(self._token)

    def redact(self, text: Any) -> str:
        return redact(text, self._token)

    # -- requests ------------------------------------------------------------
    def headers(self, with_token: bool = True) -> Dict[str, str]:
        out = {
            "Accept": "application/json",
            "User-Agent": "PlexFixer/{}".format(__version__),
            "X-Plex-Product": PRODUCT,
            "X-Plex-Version": __version__,
            "X-Plex-Client-Identifier": self.client_id,
            "X-Plex-Platform": _platform_name(),
            "X-Plex-Device-Name": PRODUCT,
        }
        if with_token and self._token:
            out["X-Plex-Token"] = self._token
        return out

    def _request(self, method: str, path: str, params: Optional[Sequence[Tuple[str, str]]] = None,
                 with_token: bool = True, what: str = "") -> bytes:
        """Body of a 2xx answer; anything else raises a PlexError (token never shown)."""
        if with_token and not self._token:
            raise PlexNoToken("No Plex token is set, so Plex Fixer cannot ask Plex to do this. "
                              + TOKEN_HELP + " " + _WHERE_TOKEN_GOES)
        url = self.url + path
        if params:
            url += "?" + urllib.parse.urlencode(list(params), quote_via=urllib.parse.quote)
        try:
            status, body = self._http(method, url, self.headers(with_token), self.timeout)
        except PlexError:
            raise
        except (OSError, _httpclient.HTTPException, ValueError) as exc:
            raise PlexUnreachable(self.redact(self._network_message(exc))) from None
        if status == 401:
            raise PlexAuthError(
                "Plex did not accept the token (it answered \"401 Unauthorized\"). The token "
                "is missing, mistyped or out of date. " + TOKEN_HELP)
        if status == 403:
            raise PlexForbidden(
                "Plex refused (\"403 Forbidden\"): this token belongs to a Plex account that "
                "may not manage this server's libraries. Use the token of the account that "
                "owns the server.")
        if 300 <= status < 400:
            raise PlexResponseError(
                "The server at {} answered with a redirect (HTTP {}), so Plex Fixer stopped. "
                "Use the server's direct address, for example http://192.168.1.20:32400."
                .format(self.url, status))
        if status == 404 and what:
            raise PlexResponseError(self.redact(what))
        if not 200 <= status < 300:
            raise PlexResponseError(self.redact(
                "Plex answered HTTP {} for {} {}.".format(status, method, path)))
        return body or b""

    def _network_message(self, exc: BaseException) -> str:
        reason: Any = getattr(exc, "reason", exc) if isinstance(exc, urllib.error.URLError) else exc
        if isinstance(reason, (socket.timeout, TimeoutError)):
            return ("The Plex server at {} did not answer within {:g} seconds. Check that the "
                    "computer running Plex is switched on and on the same network."
                    .format(self.url, self.timeout))
        if isinstance(reason, ConnectionRefusedError):
            return ("No Plex server answered at {}. Check that Plex Media Server is running "
                    "on that computer and that the address and port (usually 32400) are right."
                    .format(self.url))
        if isinstance(reason, socket.gaierror):
            return ("The address {} could not be found on the network. Check the Plex server "
                    "address.".format(self.url))
        if isinstance(reason, ssl.SSLError) or "CERTIFICATE" in str(reason).upper():
            return ("The secure (https) connection to {} failed: {}. Try the plain "
                    "http:// address of the server instead.".format(self.url, reason))
        return "Could not reach the Plex server at {} ({}).".format(self.url, reason)

    def _container(self, body: bytes, what: str) -> Dict[str, Any]:
        try:
            return parse_container(body)
        except ValueError as exc:
            raise PlexResponseError(
                "The server at {} answered {}, but not like a Plex Media Server ({})."
                .format(self.url, what, exc)) from None

    # -- API -------------------------------------------------------------------
    def identity(self) -> Dict[str, Any]:
        """``{"url", "machine_identifier", "version", "claimed"}`` (no token needed)."""
        body = self._request("GET", "/identity", with_token=False,
                             what="The program at {} is not a Plex Media Server "
                                  "(it has no /identity page).".format(self.url))
        mc = self._container(body, "/identity")
        machine = mc.get("machineIdentifier")
        if not machine:
            raise PlexResponseError(
                "The program at {} answered, but it does not look like a Plex Media Server."
                .format(self.url))
        return {"url": self.url, "machine_identifier": str(machine),
                "version": str(mc.get("version") or ""), "claimed": _as_bool(mc.get("claimed"))}

    def sections(self) -> List[Section]:
        """All libraries on the server, with their folders as the server sees them."""
        mc = self._container(self._request("GET", "/library/sections"), "/library/sections")
        out = []
        for item in _children(mc, "Directory"):
            key = item.get("key")
            if key in (None, ""):
                continue
            out.append(Section(
                key=str(key), title=str(item.get("title") or ""), type=str(item.get("type") or ""),
                locations=[str(loc["path"]) for loc in _children(item, "Location")
                           if loc.get("path")],
                agent=str(item.get("agent") or ""), scanner=str(item.get("scanner") or ""),
                uuid=str(item.get("uuid") or ""), refreshing=_as_bool(item.get("refreshing"))))
        return out

    def section(self, section_key: str) -> Section:
        for sec in self.sections():
            if sec.key == str(section_key):
                return sec
        raise PlexResponseError("Plex has no library with the number {}.".format(section_key))

    def section_for_folder(self, local_folder: str, kind: Optional[str] = None) -> FolderMatch:
        """The library holding ``local_folder`` (see ``match_folder``)."""
        return match_folder(local_folder, self.sections(), kind)

    def refresh(self, section_key: str, path: Optional[str] = None, force: bool = False) -> None:
        """Scan library ``section_key``; only the server folder ``path`` when given."""
        params: List[Tuple[str, str]] = []
        if path:
            params.append(("path", path))
        if force:
            params.append(("force", "1"))
        self._request("GET", "/library/sections/{}/refresh".format(
            urllib.parse.quote(str(section_key), safe="")), params,
            what="Plex has no library with the number {}.".format(section_key))

    def empty_trash(self, section_key: str) -> None:
        """Empty the trash of library ``section_key`` (Plex forgets items whose files are gone)."""
        self._request("PUT", "/library/sections/{}/emptyTrash".format(
            urllib.parse.quote(str(section_key), safe="")),
            what="Plex has no library with the number {}.".format(section_key))

    def wait_for_refresh(self, section_key: str, timeout_s: float = DEFAULT_WAIT_S,
                         poll_s: float = POLL_INTERVAL_S,
                         start_grace_s: float = START_GRACE_S) -> bool:
        """True once the library's scan has finished, False when ``timeout_s`` ran out.

        A scan that never shows as running within ``start_grace_s`` counts as
        finished (small scans can end before the first look), but only while no
        other library is scanning: Plex scans one library at a time, so ours may
        still be waiting in line behind that one.
        """
        start = _now()
        seen_running = False
        while True:
            elapsed = _now() - start
            secs = self.sections()
            ours = [s for s in secs if s.key == str(section_key)]
            if not ours:
                raise PlexResponseError(
                    "Plex has no library with the number {}.".format(section_key))
            busy_elsewhere = any(s.refreshing for s in secs if s.key != str(section_key))
            if ours[0].refreshing:
                seen_running = True
            elif seen_running or (elapsed >= start_grace_s and not busy_elsewhere):
                return True
            if elapsed >= timeout_s:
                return False
            _sleep(poll_s)

    def refresh_folder(self, local_folder: str, subfolders: Sequence[str] = (),
                       kind: Optional[str] = None, empty_trash: bool = False,
                       wait_s: float = 0.0) -> Dict[str, Any]:
        """Rescan the Plex library that holds ``local_folder`` (a folder on this Mac).

        The library folder itself -> a whole-library scan; a folder inside it, or
        ``subfolders`` (relative to ``local_folder`` or absolute inside it) -> partial
        scans of just those folders, using the server's own path for them.
        ``empty_trash`` empties the library's trash only after the scan has finished
        (waiting up to ``wait_s``, DEFAULT_WAIT_S when 0; on a timeout, or when the
        library was only matched by its folder name, the trash is left alone).
        ``wait_s`` > 0 without ``empty_trash`` just waits for the scan.
        Returns a JSON-ready result dict.
        """
        if empty_trash and wait_s <= 0:
            wait_s = DEFAULT_WAIT_S
        match = self.section_for_folder(local_folder, kind)
        sec = match.section
        notes: List[str] = []
        local_parts = split_path(local_folder)
        scan_paths: List[str] = []
        whole = False
        if subfolders:
            for sub in subfolders:
                rel = _relative_parts(local_folder, local_parts, sub)
                if rel or not match.is_root:
                    scan_paths.append(server_join(match.server_path, rel))
                else:
                    whole = True                  # the library folder itself was named
        elif match.is_root:
            whole = True
        else:
            scan_paths = [match.server_path]
        scan_paths = [] if whole else list(dict.fromkeys(scan_paths))
        if len(scan_paths) > MAX_PARTIAL_SCANS:
            notes.append("More than {} folders changed, so the whole library was rescanned."
                         .format(MAX_PARTIAL_SCANS))
            scan_paths = []
        if scan_paths:
            for path in scan_paths:
                self.refresh(sec.key, path=path)
        else:
            self.refresh(sec.key)
        if match.how == "name":
            notes.append("Plex sees this library under a different folder ({}); Plex Fixer "
                         "matched it by the folder name \"{}\".".format(
                             match.location, split_path(match.location)[-1]))
        finished: Optional[bool] = None
        trash_emptied = False
        if empty_trash and match.how == "name":
            notes.append("The trash was not emptied because the library was only matched by "
                         "its folder name. To empty it, open the library in Plex, click the "
                         "three dots and choose Empty Trash.")
        elif empty_trash or wait_s > 0:
            # Plex has accepted the rescan by now, so a problem from here on is a note,
            # not a failure; the trash is only emptied after the scan was seen to end.
            try:
                finished = self.wait_for_refresh(sec.key, timeout_s=max(wait_s, 1.0))
            except PlexError as exc:
                notes.append("Plex Fixer then lost track of the scan, so {}. ({})".format(
                    "the trash was not emptied" if empty_trash
                    else "it cannot say whether the scan has finished", self.redact(exc)))
            if finished and empty_trash:
                try:
                    self.empty_trash(sec.key)
                    trash_emptied = True
                except PlexError as exc:
                    notes.append("The scan finished, but emptying the trash did not work. "
                                 "({})".format(self.redact(exc)))
            elif finished is False and empty_trash:
                notes.append("Plex was still scanning after {:g} seconds, so the trash was "
                             "not emptied (emptying it during a scan can lose watch "
                             "history). Empty it later in Plex.".format(wait_s))
            elif finished is False:
                notes.append("Plex is still scanning; the changes will show up when it is done.")
        what = ("{} folder{}".format(len(scan_paths), "" if len(scan_paths) == 1 else "s")
                if scan_paths else "the whole library")
        message = "Plex is rescanning {} in \"{}\".".format(what, sec.title)
        if finished:
            message = "Plex rescanned {} in \"{}\".".format(what, sec.title)
        if trash_emptied:
            message += " The library's trash was emptied."
        # "url" as in the check/sections answers; "server" (the same text) is kept as well.
        result = {"ok": True, "url": self.url, "server": self.url}
        result.update(match.to_dict())
        result.update({"scanned": scan_paths or ["(whole library)"],
                       "whole_library": not scan_paths, "scan_finished": finished,
                       "trash_emptied": trash_emptied, "notes": notes,
                       "message": " ".join([message] + notes)})
        return result


_WHERE_TOKEN_GOES = (
    "Then enter it in Plex Fixer's settings (from the command line: set the "
    "PLEXFIXER_PLEX_TOKEN environment variable, or put it in config.local.json as "
    "\"plex_token\").")


def _relative_parts(folder: str, folder_parts: List[str], sub: str) -> List[str]:
    """Folder names of ``sub`` below ``folder`` (``sub`` relative to it, or absolute inside it)."""
    sub_parts = split_path(sub)
    absolute = (str(sub).startswith(("/", "\\")) or bool(re.match(r"^[A-Za-z]:", str(sub))))
    if absolute:
        if _fold(sub_parts[:len(folder_parts)]) != _fold(folder_parts):
            raise PlexConfigError("This folder is not inside the library folder:\n  {}\n"
                                  "(library folder: {})".format(sub, folder))
        sub_parts = sub_parts[len(folder_parts):]
    if ".." in sub_parts:
        raise PlexConfigError("Use a folder inside the library folder, without \"..\": {}"
                              .format(sub))
    return sub_parts


def discover_local(http: Optional[HttpFunc] = None, timeout: float = DISCOVER_TIMEOUT_S,
                   url: str = LOCAL_URL) -> Optional[Dict[str, Any]]:
    """Identity of a Plex server running on this computer, or None (never raises)."""
    try:
        return PlexServer(url, None, http=http, timeout=timeout).identity()
    except Exception:  # a probe: whatever went wrong, the answer is "no server here"
        return None


# ---------------------------------------------------------------------------
# Jellyfin, Emby and Kodi
# ---------------------------------------------------------------------------

SERVER_KINDS = ("plex", "jellyfin", "emby", "kodi")
SERVER_NAMES = {"plex": "Plex", "jellyfin": "Jellyfin", "emby": "Emby", "kodi": "Kodi"}
DEFAULT_PORTS = {"plex": DEFAULT_PORT, "jellyfin": 8096, "emby": 8096, "kodi": 8080}
MEDIASERVER_URL_ENV = "PLEXFIXER_MEDIASERVER_URL"
MEDIASERVER_KEY_ENV = "PLEXFIXER_MEDIASERVER_KEY"     # Jellyfin / Emby API key
KODI_USER_ENV = "PLEXFIXER_KODI_USER"
KODI_PASSWORD_ENV = "PLEXFIXER_KODI_PASSWORD"

# Jellyfin/Emby "CollectionType" -> the words Section.type uses for Plex.
_EMBY_TYPES = {"movies": "movie", "tvshows": "show", "music": "artist", "photos": "photo",
               "homevideos": "photo"}

API_KEY_HELP = {
    "jellyfin": "To make an API key: open Jellyfin in a web browser, go to Dashboard > "
                "API Keys and click +. Give it a name such as Media Fixer and copy the key.",
    "emby": "To make an API key: open Emby in a web browser, go to Settings > Advanced > "
            "API Keys and click New API Key. Give it a name such as Media Fixer and copy the key.",
}


class _ServerBase:
    """What every non-Plex server shares: address, secret, redaction, status handling."""

    kind = ""

    def __init__(self, url: str, secret: Optional[str], http: Optional[HttpFunc],
                 timeout: float):
        self.name = SERVER_NAMES[self.kind]
        base, _ = split_server_url(url, DEFAULT_PORTS[self.kind], self.name)
        self.url = base
        self._secret = secret or None
        self._http = http or urllib_http
        self.timeout = float(timeout)

    def __repr__(self) -> str:
        return "{}({!r}, secret={})".format(type(self).__name__, self.url,
                                            "set" if self._secret else "none")

    @property
    def has_token(self) -> bool:
        return bool(self._secret)

    def redact(self, text: Any) -> str:
        return redact(text, self._secret)

    def _send(self, method: str, path: str, headers: Dict[str, str],
              data: Optional[bytes] = None) -> Tuple[int, bytes]:
        url = self.url + path
        try:
            if data is None:
                return self._http(method, url, headers, self.timeout)
            return self._http(method, url, headers, self.timeout, data)  # type: ignore[call-arg]
        except PlexError:
            raise
        except (OSError, _httpclient.HTTPException, ValueError) as exc:
            raise PlexUnreachable(self.redact(self._network_message(exc))) from None

    def _network_message(self, exc: BaseException) -> str:
        reason: Any = getattr(exc, "reason", exc) if isinstance(exc, urllib.error.URLError) else exc
        if isinstance(reason, (socket.timeout, TimeoutError)):
            return ("The {} server at {} did not answer within {:g} seconds. Check that the "
                    "computer running it is switched on and on the same network."
                    .format(self.name, self.url, self.timeout))
        if isinstance(reason, ConnectionRefusedError):
            return ("No {} server answered at {}. Check that {} is running on that computer "
                    "and that the address and port (usually {}) are right."
                    .format(self.name, self.url, self.name, DEFAULT_PORTS[self.kind]))
        if isinstance(reason, socket.gaierror):
            return ("The address {} could not be found on the network. Check the {} server "
                    "address.".format(self.url, self.name))
        return "Could not reach the {} server at {} ({}).".format(self.name, self.url, reason)

    def _check_status(self, status: int, method: str, path: str) -> None:
        if status == 401:
            raise PlexAuthError(self._auth_message())
        if status == 403:
            raise PlexForbidden("{} refused (\"403 Forbidden\"): this key may not manage the "
                                "server's libraries.".format(self.name))
        if 300 <= status < 400:
            raise PlexResponseError(
                "The server at {} answered with a redirect (HTTP {}), so Media Fixer stopped. "
                "Use the server's direct address, for example http://192.168.1.20:{}."
                .format(self.url, status, DEFAULT_PORTS[self.kind]))
        if not 200 <= status < 300:
            raise PlexResponseError(self.redact("{} answered HTTP {} for {} {}.".format(
                self.name, status, method, path)))

    def _auth_message(self) -> str:
        return "{} did not accept the key (it answered \"401 Unauthorized\").".format(self.name)

    def _json(self, body: bytes, what: str) -> Any:
        try:
            return json.loads((body or b"").decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError):
            raise PlexResponseError(
                "The server at {} answered {}, but not like {} does."
                .format(self.url, what, self.name)) from None

    # -- shared result helpers -------------------------------------------------
    def _match_note(self, local_folder: str, kind: Optional[str]) -> Tuple[Optional[FolderMatch], List[str]]:
        """The library holding the folder, for the answer only (never stops the rescan)."""
        try:
            secs = self.sections()
        except PlexAuthError:
            raise
        except PlexError as exc:
            return None, ["(Media Fixer could not list the libraries: {})".format(self.redact(exc))]
        if not secs:
            return None, []
        try:
            return match_folder(local_folder, secs, kind), []
        except NoMatchingSection:
            return None, ["None of {}'s libraries seems to use this folder; {} rescans all of "
                          "its libraries anyway.".format(self.name, self.name)]

    def _refresh_result(self, local_folder: str, subfolders: Sequence[str], kind: Optional[str],
                        empty_trash: bool, wait_s: float) -> Dict[str, Any]:
        match, notes = self._match_note(local_folder, kind)
        self.refresh_all()
        if subfolders:
            notes.append("{} cannot rescan single folders, so it rescans everything.".format(self.name))
        if empty_trash:
            notes.append("Only Plex keeps a library trash; {} forgets missing files by itself."
                         .format(self.name))
        if wait_s > 0:
            notes.append("{} does not say when its scan has finished.".format(self.name))
        message = "{} is rescanning its libraries.".format(self.name)
        result: Dict[str, Any] = {"ok": True, "url": self.url, "server": self.url,
                                  "server_kind": self.kind, "server_name": self.name}
        if match is not None:
            result.update(match.to_dict())
        result.update({"scanned": ["(all libraries)"], "whole_library": True,
                       "scan_finished": None, "trash_emptied": False, "notes": notes,
                       "message": " ".join([message] + notes)})
        return result

    # -- overridden ------------------------------------------------------------
    def identity(self) -> Dict[str, Any]:
        raise NotImplementedError

    def sections(self) -> List[Section]:
        raise NotImplementedError

    def refresh_all(self) -> None:
        raise NotImplementedError

    def refresh_folder(self, local_folder: str, subfolders: Sequence[str] = (),
                       kind: Optional[str] = None, empty_trash: bool = False,
                       wait_s: float = 0.0) -> Dict[str, Any]:
        return self._refresh_result(local_folder, subfolders, kind, empty_trash, wait_s)


class EmbyServer(_ServerBase):
    """A Jellyfin or Emby server (they share this part of their API).

    - ``GET /System/Info/Public`` (no key): server name, version, id.
    - ``GET /Library/VirtualFolders`` (key): the libraries and their folders.
    - ``POST /Library/Refresh`` (key): rescan every library.

    The API key travels only in the ``X-Emby-Token`` header (Jellyfin accepts it too).
    """

    kind = "jellyfin"

    def __init__(self, url: str, key: Optional[str] = None, kind: str = "jellyfin",
                 http: Optional[HttpFunc] = None, timeout: float = HTTP_TIMEOUT_S):
        if kind not in ("jellyfin", "emby"):
            raise PlexConfigError("Unknown server kind: {}".format(kind))
        self.kind = kind
        super().__init__(url, clean_token(key), http, timeout)

    def _auth_message(self) -> str:
        return ("{} did not accept the API key (it answered \"401 Unauthorized\"). The key is "
                "missing, mistyped or was deleted. {}".format(self.name, API_KEY_HELP[self.kind]))

    def headers(self, with_key: bool = True) -> Dict[str, str]:
        out = {"Accept": "application/json", "User-Agent": "PlexFixer/{}".format(__version__)}
        if with_key and self._secret:
            out["X-Emby-Token"] = self._secret
        return out

    def _request(self, method: str, path: str, with_key: bool = True) -> bytes:
        if with_key and not self._secret:
            raise PlexNoToken("No {} API key is set, so Media Fixer cannot ask {} to do this. {}"
                              .format(self.name, self.name, API_KEY_HELP[self.kind]))
        data = b"" if method == "POST" else None
        status, body = self._send(method, path, self.headers(with_key), data)
        if status == 404 and path == "/System/Info/Public":
            raise PlexResponseError("The program at {} is not a {} server.".format(self.url, self.name))
        self._check_status(status, method, path)
        return body or b""

    def identity(self) -> Dict[str, Any]:
        info = self._json(self._request("GET", "/System/Info/Public", with_key=False),
                          "/System/Info/Public")
        if not isinstance(info, dict) or not (info.get("Id") or info.get("Version")):
            raise PlexResponseError("The program at {} answered, but it does not look like a "
                                    "{} server.".format(self.url, self.name))
        return {"url": self.url, "machine_identifier": str(info.get("Id") or ""),
                "version": str(info.get("Version") or ""),
                "name": str(info.get("ServerName") or ""),
                "product": str(info.get("ProductName") or "")}

    def sections(self) -> List[Section]:
        folders = self._json(self._request("GET", "/Library/VirtualFolders"),
                             "/Library/VirtualFolders")
        if isinstance(folders, dict):           # some versions wrap the list
            folders = folders.get("Items") or []
        out = []
        for item in folders if isinstance(folders, list) else []:
            if not isinstance(item, dict):
                continue
            ctype = str(item.get("CollectionType") or "").lower()
            out.append(Section(
                key=str(item.get("ItemId") or item.get("Id") or item.get("Name") or ""),
                title=str(item.get("Name") or ""), type=_EMBY_TYPES.get(ctype, ctype),
                locations=[str(p) for p in (item.get("Locations") or []) if p]))
        return out

    def refresh_all(self) -> None:
        self._request("POST", "/Library/Refresh")


class KodiServer(_ServerBase):
    """Kodi's JSON-RPC web server (``POST /jsonrpc``; Settings > Services > Control).

    The user name and password (when Kodi asks for them) go only in the
    ``Authorization`` header and are blanked out of every message.
    """

    kind = "kodi"

    def __init__(self, url: str, user: Optional[str] = None, password: Optional[str] = None,
                 http: Optional[HttpFunc] = None, timeout: float = HTTP_TIMEOUT_S):
        super().__init__(url, password or None, http, timeout)
        self._user = (user or "").strip() or None
        self._next_id = 0

    @property
    def has_token(self) -> bool:
        return bool(self._user or self._secret)

    def redact(self, text: Any) -> str:
        out = redact(text, self._secret)
        auth = self._auth_value()
        return out.replace(auth, HIDDEN) if auth else out

    def _auth_value(self) -> Optional[str]:
        if not (self._user or self._secret):
            return None
        raw = "{}:{}".format(self._user or "", self._secret or "").encode("utf-8")
        return base64.b64encode(raw).decode("ascii")

    def _auth_message(self) -> str:
        return ("Kodi asked for a user name and password (it answered \"401 Unauthorized\"). "
                "Enter the ones set in Kodi under Settings > Services > Control.")

    def call(self, method: str, params: Optional[Dict[str, Any]] = None) -> Any:
        """The ``result`` of one JSON-RPC call; a JSON-RPC error raises PlexResponseError."""
        self._next_id += 1
        payload: Dict[str, Any] = {"jsonrpc": "2.0", "method": method, "id": self._next_id}
        if params:
            payload["params"] = params
        headers = {"Accept": "application/json", "Content-Type": "application/json",
                   "User-Agent": "PlexFixer/{}".format(__version__)}
        auth = self._auth_value()
        if auth:
            headers["Authorization"] = "Basic " + auth
        status, body = self._send("POST", "/jsonrpc", headers, json.dumps(payload).encode("utf-8"))
        if status == 404:
            raise PlexResponseError("The program at {} is not Kodi (it has no /jsonrpc). In Kodi, "
                                    "turn on Settings > Services > Control > Allow remote "
                                    "control via HTTP.".format(self.url))
        self._check_status(status, "POST", "/jsonrpc " + method)
        answer = self._json(body, method)
        if not isinstance(answer, dict):
            raise PlexResponseError("Kodi answered {} with something unexpected.".format(method))
        if answer.get("error"):
            err = answer["error"]
            text = err.get("message") if isinstance(err, dict) else err
            raise PlexResponseError(self.redact("Kodi refused {}: {}".format(method, text)))
        return answer.get("result")

    def identity(self) -> Dict[str, Any]:
        if self.call("JSONRPC.Ping") != "pong":
            raise PlexResponseError("The program at {} answered, but it does not look like "
                                    "Kodi.".format(self.url))
        props = self.call("Application.GetProperties", {"properties": ["version", "name"]})
        version = ""
        name = ""
        if isinstance(props, dict):
            ver = props.get("version")
            if isinstance(ver, dict):
                version = "{}.{}".format(ver.get("major", ""), ver.get("minor", "")).strip(".")
            name = str(props.get("name") or "")
        return {"url": self.url, "machine_identifier": "", "version": version, "name": name}

    def sections(self) -> List[Section]:
        result = self.call("Files.GetSources", {"media": "video"})
        sources = result.get("sources") if isinstance(result, dict) else None
        out = []
        for src in sources or []:
            if isinstance(src, dict) and src.get("file"):
                out.append(Section(key=str(src["file"]), title=str(src.get("label") or ""),
                                   type="", locations=[str(src["file"])]))
        return out

    def refresh_all(self) -> None:
        result = self.call("VideoLibrary.Scan", {"showdialogs": False})
        if result not in ("OK", None):
            raise PlexResponseError("Kodi answered VideoLibrary.Scan with {!r}.".format(result))


def make_server(kind: str, url: str, secret: Optional[str] = None, user: Optional[str] = None,
                http: Optional[HttpFunc] = None, timeout: float = HTTP_TIMEOUT_S,
                client_id: Optional[str] = None) -> Any:
    """A PlexServer, EmbyServer (jellyfin/emby) or KodiServer for ``kind``."""
    if kind == "plex":
        return PlexServer(url, secret, http=http, timeout=timeout, client_id=client_id)
    if kind in ("jellyfin", "emby"):
        return EmbyServer(url, secret, kind=kind, http=http, timeout=timeout)
    if kind == "kodi":
        return KodiServer(url, user, secret, http=http, timeout=timeout)
    raise PlexConfigError("Unknown server kind \"{}\". Use one of: {}."
                          .format(kind, ", ".join(SERVER_KINDS)))


def discover_local_kind(kind: str, http: Optional[HttpFunc] = None,
                        timeout: float = DISCOVER_TIMEOUT_S) -> Optional[str]:
    """The address of a ``kind`` server running on this computer, or None (never raises)."""
    url = "http://127.0.0.1:{}".format(DEFAULT_PORTS[kind])
    try:
        make_server(kind, url, http=http, timeout=timeout).identity()
        return url
    except Exception:  # a probe: whatever went wrong, the answer is "no server here"
        return None


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

_EPILOG = """examples:
  python3 -B -m plexfixer.plexserver check
  python3 -B -m plexfixer.plexserver sections --json
  python3 -B -m plexfixer.plexserver refresh "/Volumes/Plex HD/Plex Media Storage/Movies"
  python3 -B -m plexfixer.plexserver refresh "/Volumes/Plex HD/Plex Media Storage/Movies" \\
      --path "Alien (1979)" --empty-trash

Plex: the token comes from the environment variable PLEXFIXER_PLEX_TOKEN, else
--token, else "plex_token" in config.local.json; the address from --url, else
PLEXFIXER_PLEX_URL, else "plex_url". With no address, a Plex server on this Mac
is used.

Other servers (--server jellyfin|emby|kodi): the address from --url, else
PLEXFIXER_MEDIASERVER_URL. Jellyfin/Emby API key: PLEXFIXER_MEDIASERVER_KEY
(else --token). Kodi: PLEXFIXER_KODI_USER / PLEXFIXER_KODI_PASSWORD when Kodi
asks for them. They rescan every library (they cannot rescan one folder).

Exit codes: 0 done, 1 unexpected problem, 2 an address, token, folder or option is
missing or wrong, 4 no Plex server answered, 5 Plex refused the token, 6 Plex
answered something unexpected, 130 stopped with Ctrl-C."""


class _ArgumentProblem(Exception):
    """A missing or wrong option. main() reports it (as JSON with --json), exit 2."""

    def __init__(self, parser: argparse.ArgumentParser, message: str):
        super().__init__(message)
        self.parser = parser


class _Parser(argparse.ArgumentParser):
    """ArgumentParser whose errors main() reports, so --json still gets one JSON object."""

    def error(self, message: str) -> None:  # type: ignore[override]
        raise _ArgumentProblem(self, message)


def _token_in_argv(argv: Sequence[str]) -> Optional[str]:
    """The --token value in a command line that could not be parsed (to hide it)."""
    for i, arg in enumerate(argv):
        name, has_value, value = str(arg).partition("=")
        if len(name) >= 4 and "--token".startswith(name):
            if has_value:
                return clean_token(value)
            if i + 1 < len(argv):
                return clean_token(argv[i + 1])
    return None


def _seconds(text: str) -> float:
    """--wait: a number of seconds, 0 or more (never endless)."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a number of seconds, for example 300") from None
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError("must be a number of seconds, 0 or more")
    return value


def _positive_seconds(text: str) -> float:
    """--timeout: more than 0 seconds (0 would make every connection fail at once)."""
    value = _seconds(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be more than 0 seconds, for example 15")
    return value


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--server", choices=SERVER_KINDS, default="plex",
                        help="which media server to talk to (default: %(default)s)")
    common.add_argument("--url", help="server address, e.g. http://192.168.1.20:32400")
    common.add_argument("--token", help="Plex token or Jellyfin/Emby API key. Safer, and "
                                        "used first when set: the PLEXFIXER_PLEX_TOKEN / "
                                        "PLEXFIXER_MEDIASERVER_KEY environment variable, since "
                                        "other programs can see a command line")
    common.add_argument("--home", metavar="DIR",
                        help="folder with config.local.json (default: $PLEXFIXER_HOME)")
    common.add_argument("--json", action="store_true",
                        help="print one JSON object instead of text")
    common.add_argument("--timeout", type=_positive_seconds, default=HTTP_TIMEOUT_S,
                        metavar="SECONDS",
                        help="how long to wait for each answer from Plex (default %(default)g)")
    parser = _Parser(prog="python3 -m plexfixer.plexserver",
                     description="Ask your Plex, Jellyfin, Emby or Kodi server to rescan a "
                                 "library after Plex Fixer has tidied it.",
                     epilog=_EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", metavar="command", parser_class=_Parser)
    sub.required = True
    sub.add_parser("check", parents=[common], help="find the Plex server and test the token")
    sub.add_parser("sections", parents=[common], help="list the Plex libraries and their folders")
    refresh = sub.add_parser("refresh", parents=[common],
                             help="rescan the Plex library that holds a folder")
    refresh.add_argument("folder", help="the library folder on this Mac (the one Plex Fixer tidied)")
    refresh.add_argument("--path", action="append", default=[], metavar="SUBFOLDER",
                         help="only rescan this folder inside it (may be repeated)")
    refresh.add_argument("--type", dest="kind", choices=("movie", "show"),
                         help="only look at Plex libraries of this type")
    refresh.add_argument("--empty-trash", action="store_true",
                         help="after the scan has finished, empty the library's trash")
    refresh.add_argument("--wait", type=_seconds, default=None, metavar="SECONDS",
                         help="wait up to this long for the scan to finish (default: 0, or "
                              "{:g} with --empty-trash)".format(DEFAULT_WAIT_S))
    return parser


def _server_for(args: argparse.Namespace, http: Optional[HttpFunc],
                environ: Optional[Dict[str, str]]) -> Tuple[Any, bool]:
    """(server, discovered) from flags, environment and config.local.json.

    The token from the environment wins over --token (a command line can be seen
    by other programs, so the app always uses the environment).
    """
    env = os.environ if environ is None else environ
    kind = getattr(args, "server", "plex") or "plex"
    if kind != "plex":
        return _other_server_for(kind, args, http, env)
    cfg = load_config(args.home, env)
    url = args.url or cfg[CONFIG_URL_KEY]
    token = (clean_token(env.get(TOKEN_ENV)) or (clean_token(args.token) if args.token else None)
             or cfg[CONFIG_TOKEN_KEY])
    discovered = False
    if not url:
        if discover_local(http=http) is None:
            raise PlexNoServer(
                "No Plex server address is set, and no Plex server is running on this Mac. "
                "Enter the address of the computer that runs Plex Media Server in Plex "
                "Fixer's settings, for example http://192.168.1.20:32400 (from the command "
                "line: --url, or \"plex_url\" in config.local.json).")
        url, discovered = LOCAL_URL, True
    server = PlexServer(url, token, http=http, timeout=args.timeout,
                        client_id=cfg[CONFIG_CLIENT_ID_KEY])
    return server, discovered


def _other_server_for(kind: str, args: argparse.Namespace, http: Optional[HttpFunc],
                      env: Dict[str, str]) -> Tuple[Any, bool]:
    """Jellyfin / Emby / Kodi from --url / $PLEXFIXER_MEDIASERVER_URL and the environment."""
    name = SERVER_NAMES[kind]
    url = args.url or (env.get(MEDIASERVER_URL_ENV) or "").strip()
    discovered = False
    if not url:
        url = discover_local_kind(kind, http=http) or ""
        if not url:
            raise PlexNoServer(
                "No {} server address is set, and no {} server is running on this Mac. Enter "
                "the address of the computer that runs it in Media Fixer's settings, for example "
                "http://192.168.1.20:{} (from the command line: --url).".format(
                    name, name, DEFAULT_PORTS[kind]))
        discovered = True
    if kind == "kodi":
        user = env.get(KODI_USER_ENV) or None
        password = env.get(KODI_PASSWORD_ENV) or None
        return KodiServer(url, user, password, http=http, timeout=args.timeout), discovered
    key = clean_token(env.get(MEDIASERVER_KEY_ENV)) or (clean_token(args.token) if args.token
                                                         else None)
    return EmbyServer(url, key, kind=kind, http=http, timeout=args.timeout), discovered


def _section_line(sec: Section) -> str:
    folders = "; ".join(sec.locations) or "(no folder)"
    return "  {:>3}  {} ({}): {}".format(sec.key, sec.title, sec.type_label, folders)


def _cmd_check_other(args, server: _ServerBase, discovered: bool, out) -> Dict[str, Any]:
    ident = server.identity()
    name = server.name
    result: Dict[str, Any] = {"ok": True, "command": "check", "url": server.url,
                              "server_kind": server.kind, "server_name": name,
                              "discovered": discovered, "server": ident,
                              "token_set": server.has_token, "token_ok": None, "sections": []}
    lines = ["Found {}{} at {} (version {}).".format(
        name, " on this Mac" if discovered else "", server.url, ident.get("version") or "unknown")]
    needs_key = isinstance(server, EmbyServer)
    if server.has_token or not needs_key:
        try:
            secs = server.sections()
        except PlexAuthError as exc:
            exc.extra = {"server": ident, "url": server.url, "token_set": server.has_token,  # type: ignore
                         "token_ok": False, "server_kind": server.kind}
            raise
        result["token_ok"] = True if server.has_token else None
        result["sections"] = [s.to_dict() for s in secs]
        lines.append("Connected. Libraries:" if secs else "Connected, but no libraries are set up yet.")
        lines.extend(_section_line(s) for s in secs)
        result["message"] = "{} found; the connection works ({} librar{}).".format(
            name, len(secs), "y" if len(secs) == 1 else "ies")
    else:
        lines.append("No {} API key is set yet, so Media Fixer can see the server but cannot "
                     "ask it to rescan. {}".format(name, API_KEY_HELP[server.kind]))
        result["message"] = "{} found, but no API key is set yet.".format(name)
    if not args.json:
        out.write("\n".join(lines) + "\n")
    return result


def _cmd_check(args, server: Any, discovered: bool, out) -> Dict[str, Any]:
    if not isinstance(server, PlexServer):
        return _cmd_check_other(args, server, discovered, out)
    ident = server.identity()
    result: Dict[str, Any] = {"ok": True, "command": "check", "url": server.url,
                              "server_kind": "plex", "server_name": "Plex",
                              "discovered": discovered, "server": ident,
                              "token_set": server.has_token, "token_ok": None, "sections": []}
    lines = ["Found Plex Media Server{} at {} (version {}).".format(
        " on this Mac" if discovered else "", server.url, ident["version"] or "unknown")]
    if server.has_token:
        try:
            secs = server.sections()
        except PlexAuthError as exc:
            exc.extra = {"server": ident, "url": server.url, "token_set": True,  # type: ignore
                         "token_ok": False}
            raise
        result["token_ok"] = True
        result["sections"] = [s.to_dict() for s in secs]
        lines.append("The token works. Libraries:" if secs else
                     "The token works, but the server has no libraries yet.")
        lines.extend(_section_line(s) for s in secs)
        result["message"] = "Plex server found; the token works ({} librar{}).".format(
            len(secs), "y" if len(secs) == 1 else "ies")
    else:
        lines.append("No Plex token is set yet, so Plex Fixer can see the server but cannot ask "
                     "it to rescan. " + TOKEN_HELP + " " + _WHERE_TOKEN_GOES)
        result["message"] = "Plex server found, but no token is set yet."
    if not args.json:
        out.write("\n".join(lines) + "\n")
    return result


def _kind_of(server: Any) -> str:
    return "plex" if isinstance(server, PlexServer) else server.kind


def _cmd_sections(args, server: Any, discovered: bool, out) -> Dict[str, Any]:
    secs = server.sections()
    name = SERVER_NAMES[_kind_of(server)]
    if not args.json:
        if secs:
            out.write("{} libraries on {}:\n".format(name, server.url))
            out.write("\n".join(_section_line(s) for s in secs) + "\n")
        else:
            out.write("The {} server at {} has no libraries yet.\n".format(name, server.url))
    return {"ok": True, "command": "sections", "url": server.url, "discovered": discovered,
            "server_kind": _kind_of(server), "server_name": name,
            "sections": [s.to_dict() for s in secs],
            "message": "{} librar{}.".format(len(secs), "y" if len(secs) == 1 else "ies")}


def _local_folder(text: str) -> str:
    """The folder from the command line, made absolute ("." and "~" work). No disk access."""
    folder = os.path.expanduser(str(text))
    if folder and not os.path.isabs(folder) and not re.match(r"^([A-Za-z]:|\\\\)", folder):
        folder = os.path.abspath(folder)
    return folder


def _cmd_refresh(args, server: PlexServer, discovered: bool, out) -> Dict[str, Any]:
    wait_s = args.wait if args.wait is not None else 0.0
    result = server.refresh_folder(_local_folder(args.folder), subfolders=args.path,
                                   kind=args.kind, empty_trash=args.empty_trash, wait_s=wait_s)
    result = dict({"command": "refresh", "discovered": discovered,
                   "server_kind": _kind_of(server),
                   "server_name": SERVER_NAMES[_kind_of(server)]}, **result)
    if not args.json:
        out.write(result["message"] + "\n")
    return result


_COMMANDS = {"check": _cmd_check, "sections": _cmd_sections, "refresh": _cmd_refresh}


def main(argv: Optional[Sequence[str]] = None, http: Optional[HttpFunc] = None,
         environ: Optional[Dict[str, str]] = None, stdout=None, stderr=None) -> int:
    """Run the command line. Returns the exit code (see _EPILOG)."""
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    argv_list = [str(a) for a in (sys.argv[1:] if argv is None else argv)]
    token_hint = _token_in_argv(argv_list)
    try:
        args = build_parser().parse_args(argv_list)
    except _ArgumentProblem as exc:
        message = redact("Problem: {}".format(exc), token_hint)
        if "--json" in argv_list:
            command = next((a for a in argv_list if a in _COMMANDS), None)
            out.write(json.dumps({"ok": False, "command": command, "error": "usage",
                                  "exit": EXIT_USAGE, "message": message}) + "\n")
        else:
            exc.parser.print_usage(err)
            err.write(message + "\nFor help, run:  python3 -m plexfixer.plexserver --help\n")
        return EXIT_USAGE
    except SystemExit as exc:  # --help
        return exc.code if isinstance(exc.code, int) else EXIT_OK
    token_hint = clean_token(args.token) if getattr(args, "token", None) else token_hint
    # Secrets from the environment are hidden too, even when the server was never built.
    env = os.environ if environ is None else environ
    hints: List[Optional[str]] = [token_hint] + [
        env.get(name) for name in (TOKEN_ENV, MEDIASERVER_KEY_ENV, KODI_PASSWORD_ENV)]
    server: Any = None
    try:
        server, discovered = _server_for(args, http, environ)
        result = _COMMANDS[args.command](args, server, discovered, out)
        if args.json:
            out.write(json.dumps(result) + "\n")
        return EXIT_OK
    except KeyboardInterrupt:
        return _fail(args, out, err, "Stopped.", "interrupted", EXIT_INTERRUPTED, {}, server,
                     hints)
    except PlexError as exc:
        return _fail(args, out, err, str(exc), exc.kind, exc.exit_code,
                     getattr(exc, "extra", {}), server, hints)
    except Exception as exc:  # last resort: still friendly, still no token
        return _fail(args, out, err, "Something unexpected went wrong: {}".format(exc),
                     "unexpected", EXIT_UNEXPECTED, {}, server, hints)


def _fail(args, out, err, message: str, kind: str, code: int, extra: Dict[str, Any],
          server: Any, hints: Sequence[Optional[str]]) -> int:
    for hint in hints:
        message = redact(message, hint)
    if server is not None:
        message = server.redact(message)
    if args.json:
        payload = {"ok": False, "command": args.command, "error": kind, "exit": code,
                   "server_kind": getattr(args, "server", "plex"), "message": message}
        payload.update(extra or {})
        out.write(json.dumps(payload) + "\n")
    else:
        err.write(message + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
