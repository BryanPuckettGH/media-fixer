"""Find and run ffprobe, read its output, rate the real resolution, cache results.

Everything here only READS video files (ffprobe opens them read-only). The
probe cache is written only to the path the caller gives (the report/cache
folder), never into the library.

Public functions
----------------
- ``find_ffprobe(explicit=None)``      locate the ffprobe program
- ``compute_tier(width, height)``      (2160, "4K"), (1080, "1080p"), ...
- ``parse_ffprobe_json(data, size)``   ffprobe JSON -> ProbeInfo (pure)
- ``short_ffprobe_error(stderr, path)`` ffprobe's error text -> one short line
- ``probe_file(path, ffprobe, ...)``   run ffprobe on one file -> ProbeInfo
- ``cache_key(path, size, mtime)``     key used by ProbeCache
- ``ProbeCache(path)``                 JSON cache of ProbeInfo by file identity
- ``probe_many(jobs, ffprobe, ...)``   probe many files on a thread pool

Caching rule: successful probes and lasting failures ("no video stream",
"Invalid data found when processing input") are cached. Time-outs and
"could not run ffprobe" are NOT cached, because they usually mean a passing
network or set-up problem and should be retried on the next scan.
"""
from __future__ import annotations

import dataclasses
import glob
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Tuple

from .jobs import iter_finished
from .models import ProbeInfo

__all__ = [
    "find_ffprobe", "compute_tier", "parse_ffprobe_json", "short_ffprobe_error",
    "probe_file", "cache_key", "ProbeCache", "probe_many",
    "ERR_NO_VIDEO", "ERR_NO_SIZE", "ERR_TIMEOUT", "ERR_CANNOT_RUN", "ERR_NOT_JSON",
    "ERR_STOPPED", "stop_running_probes", "install_stop_signals",
]

# Error texts (prefixes) that other modules may compare against.
ERR_NO_VIDEO = "no video stream"
ERR_NO_SIZE = "video stream has no picture size"
ERR_TIMEOUT = "ffprobe timeout"
ERR_CANNOT_RUN = "could not run ffprobe"
ERR_NOT_JSON = "ffprobe output was not JSON"
ERR_STOPPED = "ffprobe stopped"

# Video "streams" that are really pictures (cover art inside mkv/mp4).
_PICTURE_CODECS = {"mjpeg", "png", "bmp"}
_PICTURE_DISPOSITIONS = ("attached_pic", "still_image", "timed_thumbnails")

# Resolution tiers: (minimum effective height, tier, label), best first.
_TIERS = (
    (1800, 2160, "4K"), (900, 1080, "1080p"), (650, 720, "720p"), (540, 576, "576p"),
    (380, 480, "480p"), (300, 360, "360p"), (200, 240, "240p"), (1, 144, "144p"),
)

_CACHE_VERSION = 1
_CACHE_SAVE_EVERY = 100


# ---------------------------------------------------------------------------
# Finding ffprobe
# ---------------------------------------------------------------------------

def _exe_name() -> str:
    return "ffprobe.exe" if os.name == "nt" else "ffprobe"


def _usable(path: Optional[str]) -> Optional[str]:
    """Absolute path when `path` is an executable file (or a folder holding ffprobe)."""
    if not path:
        return None
    path = os.path.expanduser(path)
    if os.path.isdir(path):
        path = os.path.join(path, _exe_name())
    if os.path.isfile(path) and os.access(path, os.X_OK):
        return os.path.abspath(path)
    found = shutil.which(path) if os.sep not in path and "/" not in path else None
    return os.path.abspath(found) if found else None


def _common_locations() -> List[str]:
    """Usual install places for ffprobe on macOS and Windows, in search order."""
    exe = _exe_name()
    out = ["/opt/homebrew/bin/ffprobe", "/usr/local/bin/ffprobe", "/opt/local/bin/ffprobe"]
    if os.name == "nt":
        out = [r"C:\ffmpeg\bin\ffprobe.exe"]
        local = os.environ.get("LOCALAPPDATA")
        if local:
            out.append(os.path.join(local, "Microsoft", "WinGet", "Links", exe))
            pattern = os.path.join(local, "Microsoft", "WinGet", "Packages", "*FFmpeg*", "*", "bin", exe)
            out.extend(sorted(glob.glob(pattern)))
        for var in ("ProgramFiles", "ProgramFiles(x86)"):
            base = os.environ.get(var)
            if base:
                out.append(os.path.join(base, "ffmpeg", "bin", exe))
        userprofile = os.environ.get("USERPROFILE")
        if userprofile:
            out.append(os.path.join(userprofile, "scoop", "shims", exe))
    return out


def find_ffprobe(explicit: Optional[str] = None) -> Optional[str]:
    """Locate ffprobe. Returns an absolute path, or None when it cannot be found.

    Order: `explicit` (a file, a folder holding ffprobe, or a program name),
    the PLEXFIXER_FFPROBE environment variable, the PATH, then common install
    folders. An explicit path that does not work returns None rather than
    silently using a different ffprobe.
    """
    if explicit:
        return _usable(explicit)
    env = _usable(os.environ.get("PLEXFIXER_FFPROBE"))
    if env:
        return env
    on_path = shutil.which("ffprobe")
    if on_path:
        return os.path.abspath(on_path)
    for candidate in _common_locations():
        found = _usable(candidate)
        if found:
            return found
    return None


# ---------------------------------------------------------------------------
# Resolution tiers
# ---------------------------------------------------------------------------

def compute_tier(width: int, height: int) -> Tuple[int, str]:
    """Real resolution class from the picture size.

    effective = max(height, round(width * 9 / 16)), so a wide "scope" picture
    (3840x1600, 1280x544) counts as the tier its width belongs to.
    """
    w = _as_int(width) or 0
    h = _as_int(height) or 0
    w, h = max(w, 0), max(h, 0)
    effective = max(h, int(round(w * 9 / 16)))
    for minimum, tier, label in _TIERS:
        if effective >= minimum:
            return tier, label
    return 0, "unknown"


# ---------------------------------------------------------------------------
# Reading ffprobe JSON (pure)
# ---------------------------------------------------------------------------

def _as_int(value: Any) -> Optional[int]:
    """int from 1920 / "1920" / "1920.0"; None for missing, "N/A" or junk."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(float(value)) if isinstance(value, str) else int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _as_float(value: Any) -> Optional[float]:
    """Positive finite float, else None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if f > 0 and f != float("inf") else None


def _hms_seconds(value: Any) -> Optional[float]:
    """Seconds from a Matroska tag like "02:26:05.300000000"."""
    if not isinstance(value, str):
        return None
    m = re.match(r"^\s*(\d+):(\d{1,2}):(\d{1,2}(?:\.\d+)?)\s*$", value)
    if not m:
        return None
    return _as_float(int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)))


def _dicts(value: Any) -> List[Dict[str, Any]]:
    """Only the dict items of a list (ffprobe output can be odd)."""
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _is_picture(stream: Dict[str, Any]) -> bool:
    """True for cover-art "video" streams (attached pictures, still images)."""
    disposition = stream.get("disposition")
    if isinstance(disposition, dict):
        for key in _PICTURE_DISPOSITIONS:
            if _as_int(disposition.get(key)) == 1:
                return True
    return str(stream.get("codec_name") or "").lower() in _PICTURE_CODECS


def _pick_video(streams: List[Dict[str, Any]]) -> Tuple[Optional[Dict[str, Any]], bool]:
    """(chosen video stream, has picture size). Prefers the first real stream with a size."""
    videos = [s for s in streams if s.get("codec_type") == "video" and not _is_picture(s)]
    for s in videos:
        if (_as_int(s.get("width")) or 0) > 0 and (_as_int(s.get("height")) or 0) > 0:
            return s, True
    return (videos[0], False) if videos else (None, False)


def _duration(fmt: Dict[str, Any], video: Dict[str, Any]) -> Optional[float]:
    """Duration in seconds: format, then the video stream, then its DURATION tag."""
    tags = video.get("tags") if isinstance(video.get("tags"), dict) else {}
    return (_as_float(fmt.get("duration")) or _as_float(video.get("duration"))
            or _hms_seconds(tags.get("DURATION")) or _hms_seconds(tags.get("duration")))


def _bit_rate(fmt: Dict[str, Any], duration: Optional[float],
              file_size: Optional[int]) -> Optional[int]:
    """Whole-file bit rate: ffprobe's value, else size * 8 / duration."""
    rate = _as_int(fmt.get("bit_rate"))
    if rate and rate > 0:
        return rate
    size = file_size if file_size and file_size > 0 else _as_int(fmt.get("size"))
    if size and size > 0 and duration:
        return int(round(size * 8 / duration))
    return None


def _bit_depth(video: Dict[str, Any]) -> Optional[int]:
    """Bits per colour sample from bits_per_raw_sample or the pixel format."""
    raw = _as_int(video.get("bits_per_raw_sample"))
    if raw and 0 < raw <= 32:
        return raw
    pix = str(video.get("pix_fmt") or "").lower()
    m = re.search(r"(\d{1,2})(le|be)$", pix)
    if m:
        return int(m.group(1))
    if pix.startswith(("yuv", "yuvj", "nv12", "nv21", "gray", "rgb24", "bgr24")):
        return 8
    return None


def _hdr(video: Dict[str, Any]) -> Optional[str]:
    """HDR kind (informational only): "DV", "HDR10+", "HDR10", "HLG" or None."""
    side_types = [str(sd.get("side_data_type") or "").lower() for sd in _dicts(video.get("side_data_list"))]
    if any("dovi" in t or "dolby vision" in t for t in side_types):
        return "DV"
    transfer = str(video.get("color_transfer") or "").lower()
    if transfer == "smpte2084":
        if any("2094-40" in t or "hdr10+" in t for t in side_types):
            return "HDR10+"
        return "HDR10"
    if transfer == "arib-std-b67":
        return "HLG"
    return None


def _audio(streams: List[Dict[str, Any]]) -> Tuple[Optional[str], Optional[int]]:
    """(codec, channels) of the audio stream with the most channels (first wins ties)."""
    best: Tuple[Optional[str], Optional[int]] = (None, None)
    for s in streams:
        if s.get("codec_type") != "audio":
            continue
        channels = _as_int(s.get("channels"))
        if best[1] is None or (channels is not None and channels > best[1]):
            codec = s.get("codec_name")
            best = (str(codec).lower() if codec else None, channels)
    return best


def _container(fmt: Dict[str, Any]) -> Optional[str]:
    """Short container name: first part of format_name ("matroska", "mov", "avi")."""
    name = fmt.get("format_name")
    if not isinstance(name, str) or not name.strip():
        return None
    return name.split(",")[0].strip().lower()


def parse_ffprobe_json(data: dict, file_size: Optional[int] = None) -> ProbeInfo:
    """Turn ffprobe's ``-show_format -show_streams`` JSON into a ProbeInfo. Never raises."""
    try:
        return _parse_ffprobe_json(data, file_size)
    except Exception as exc:  # odd shapes must never stop a scan
        return ProbeInfo(ok=False, error=f"ffprobe output was not understood ({type(exc).__name__})")


def _parse_ffprobe_json(data: Any, file_size: Optional[int]) -> ProbeInfo:
    if not isinstance(data, dict):
        return ProbeInfo(ok=False, error=ERR_NO_VIDEO)
    streams = _dicts(data.get("streams"))
    fmt = data.get("format") if isinstance(data.get("format"), dict) else {}
    video, has_size = _pick_video(streams)
    audio_codec, audio_channels = _audio(streams)
    info = ProbeInfo(ok=False, error=ERR_NO_VIDEO, container=_container(fmt),
                     audio_codec=audio_codec, audio_channels=audio_channels)
    if video is None:
        info.duration_s = _as_float(fmt.get("duration"))
        info.bit_rate = _bit_rate(fmt, info.duration_s, file_size)
        return info
    codec = video.get("codec_name")
    info.video_codec = str(codec).lower() if codec else None
    info.duration_s = _duration(fmt, video)
    info.bit_rate = _bit_rate(fmt, info.duration_s, file_size)
    info.bit_depth = _bit_depth(video)
    info.hdr = _hdr(video)
    if not has_size:
        info.error = ERR_NO_SIZE
        return info
    info.width = _as_int(video.get("width")) or 0
    info.height = _as_int(video.get("height")) or 0
    info.tier, info.tier_label = compute_tier(info.width, info.height)
    info.ok, info.error = True, None
    return info


# ---------------------------------------------------------------------------
# Running ffprobe
# ---------------------------------------------------------------------------

def short_ffprobe_error(stderr: str, abs_path: Optional[str] = None, limit: int = 200) -> Optional[str]:
    """One short line from ffprobe's error output, without the file path.

    ffprobe ends with "<path>: <problem>" (e.g. "Invalid data found when
    processing input"); that line is preferred. Otherwise the last line is used,
    without its "[matroska,webm @ 0x...]" prefix.
    """
    lines = [ln.strip() for ln in (stderr or "").splitlines() if ln.strip()]
    if not lines:
        return None
    chosen = lines[-1]
    if abs_path:
        for ln in lines:
            if ln.startswith(abs_path + ":"):
                chosen = ln
                break
    if abs_path and chosen.startswith(abs_path + ":"):
        chosen = chosen[len(abs_path) + 1:].strip()
    chosen = re.sub(r"^\[[^\]]*@\s*0x[0-9a-fA-F]+\]\s*", "", chosen)
    if len(chosen) > limit:
        chosen = chosen[: limit - 3].rstrip() + "..."
    return chosen or None


def _run_kwargs() -> Dict[str, Any]:
    """Extra subprocess options: no console window flashing up on Windows."""
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


# ---------------------------------------------------------------------------
# The ffprobe programs running right now (so Stop can end them)
# ---------------------------------------------------------------------------

class _Run:
    """One probe_many call. Once stopped, its worker threads start no new ffprobe."""
    __slots__ = ("stopped",)

    def __init__(self) -> None:
        self.stopped = False


_LOCAL = threading.local()                  # .run: the probe_many a worker thread works for


def _join_run(run: _Run) -> None:           # ThreadPoolExecutor initializer
    _LOCAL.run = run


class _Children:
    """Every ffprobe probe_file has started and not yet collected.

    Each runs in its own process group (POSIX), so killing it also ends anything it
    started. stop_running_probes() also marks every probe_many running now as stopped,
    so a worker that had just taken a file off the queue cannot start a new ffprobe
    after the others were killed. (A probe_file call of its own, outside probe_many,
    is not held back.)
    """

    def __init__(self) -> None:
        self.lock = threading.RLock()       # RLock: a signal handler may call in on the same thread
        self.procs: "set[subprocess.Popen]" = set()
        self.runs: "set[_Run]" = set()

    def start(self, cmd: List[str]) -> Optional["subprocess.Popen"]:
        """Popen `cmd` and remember it; None when its probe_many was stopped."""
        run = getattr(_LOCAL, "run", None)
        with self.lock:
            if run is not None and run.stopped:
                return None
            kwargs = _run_kwargs()
            if os.name != "nt":
                kwargs["start_new_session"] = True   # its own process group: killpg ends it all
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, **kwargs)
            self.procs.add(proc)
            return proc

    def forget(self, proc: "subprocess.Popen") -> None:
        with self.lock:
            self.procs.discard(proc)

    def stopped(self) -> bool:
        run = getattr(_LOCAL, "run", None)
        return run is not None and run.stopped

    def kill_all(self) -> int:
        with self.lock:
            for run in self.runs:
                run.stopped = True
            procs = list(self.procs)
        for proc in procs:
            _kill_tree(proc)
        return len(procs)


_CHILDREN = _Children()


def _kill_tree(proc: "subprocess.Popen") -> None:
    """End one ffprobe and anything it started (its process group). Never raises."""
    if proc.poll() is not None:
        return
    if os.name != "nt":
        try:
            os.killpg(proc.pid, signal.SIGKILL)   # pgid == pid (start_new_session)
            return
        except (OSError, AttributeError):
            pass
    try:
        proc.kill()
    except OSError:
        pass


def stop_running_probes() -> int:
    """Kill every ffprobe that probe_file is running right now (and what they started); the
    probe_many calls running now start no new one. Returns how many were running.

    Safe to call from a signal handler or any thread; probe_file then returns a
    "stopped" result for those files at once. Other tools that run probe_many
    (intake, TV) call this when they are told to stop.
    """
    return _CHILDREN.kill_all()


def running_probe_count() -> int:
    """How many ffprobe programs are running right now (for tests and diagnostics)."""
    with _CHILDREN.lock:
        return sum(1 for p in _CHILDREN.procs if p.poll() is None)


def install_stop_signals(hard_stop_on_second: bool = True,
                         exit_code: int = 130) -> Callable[[], None]:
    """Make SIGTERM (how an app stops a helper) end a scan cleanly, with no ffprobe left behind.

    The first SIGTERM kills the running ffprobe programs and then does what Ctrl-C does
    (calls the SIGINT handler: a stop flag, or KeyboardInterrupt). With
    hard_stop_on_second, a second SIGTERM kills them again and ends the process at once
    (os._exit(exit_code)): only for commands that change nothing, never in the middle of
    moves. Main thread only (elsewhere it does nothing). Returns a function that puts
    the old handler back.
    """
    if threading.current_thread() is not threading.main_thread() or \
            not hasattr(signal, "SIGTERM"):
        return lambda: None
    count = [0]

    def handler(signum: int, frame: Any) -> None:  # noqa: ARG001
        count[0] += 1
        stop_running_probes()
        if hard_stop_on_second and count[0] > 1:
            try:
                sys.stderr.write("\nStopped at once.\n")
                sys.stderr.flush()
            except Exception:  # noqa: BLE001 - nothing may stop the hard stop
                pass
            os._exit(exit_code)
        current = signal.getsignal(signal.SIGINT)
        if callable(current):
            current(signal.SIGINT, frame)   # a stop flag, or KeyboardInterrupt
        else:
            raise KeyboardInterrupt
    try:
        old = signal.signal(signal.SIGTERM, handler)
    except (OSError, ValueError):
        return lambda: None

    def restore() -> None:
        try:
            signal.signal(signal.SIGTERM, old)
        except (OSError, ValueError, TypeError):
            pass
    return restore


def probe_file(abs_path: str, ffprobe: str, timeout_s: float = 60,
               file_size: Optional[int] = None) -> ProbeInfo:
    """Run ffprobe on one file and read the result. Never raises (except Ctrl-C).

    The ffprobe is registered while it runs, so stop_running_probes() can end it."""
    target = abs_path
    if target.startswith("-"):           # never let a file name look like an option
        target = os.path.join(".", target)
    cmd = [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", target]
    timeout = timeout_s if timeout_s and timeout_s > 0 else None
    try:
        proc = _CHILDREN.start(cmd)
    except (OSError, ValueError) as exc:
        reason = getattr(exc, "strerror", None) or type(exc).__name__
        return ProbeInfo(ok=False, error=f"{ERR_CANNOT_RUN}: {reason}")
    except Exception as exc:  # pragma: no cover - defensive
        return ProbeInfo(ok=False, error=f"{ERR_CANNOT_RUN}: {type(exc).__name__}")
    if proc is None:
        return ProbeInfo(ok=False, error=f"{ERR_STOPPED}: the scan was stopped")
    try:
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            try:
                proc.communicate(timeout=5)
            except Exception:  # noqa: BLE001 - it was killed; do not wait for ever
                pass
            return ProbeInfo(ok=False, error=f"{ERR_TIMEOUT}: no answer after {timeout_s:g} s")
        except BaseException:
            _kill_tree(proc)
            raise
    except (OSError, ValueError) as exc:
        reason = getattr(exc, "strerror", None) or type(exc).__name__
        return ProbeInfo(ok=False, error=f"{ERR_CANNOT_RUN}: {reason}")
    except Exception as exc:  # pragma: no cover - defensive
        return ProbeInfo(ok=False, error=f"{ERR_CANNOT_RUN}: {type(exc).__name__}")
    finally:
        _CHILDREN.forget(proc)
    if _CHILDREN.stopped() and proc.returncode is not None and proc.returncode < 0:
        return ProbeInfo(ok=False, error=f"{ERR_STOPPED}: the scan was stopped")
    return _result_from_output(proc.returncode, stdout, stderr, target, file_size)


def _result_from_output(returncode: int, stdout: bytes, stderr: bytes, target: str,
                        file_size: Optional[int]) -> ProbeInfo:
    """Combine ffprobe's exit code, JSON and error text into one ProbeInfo."""
    err_text = short_ffprobe_error((stderr or b"").decode("utf-8", "replace"), target)
    out_text = (stdout or b"").decode("utf-8", "replace").strip()
    data: Any = None
    if out_text:
        try:
            data = json.loads(out_text)
        except ValueError:
            data = None
    failed_msg = err_text or f"ffprobe failed (exit code {returncode})"
    if data is None:
        return ProbeInfo(ok=False, error=failed_msg if returncode != 0 else ERR_NOT_JSON)
    info = parse_ffprobe_json(data, file_size)
    if not info.ok and returncode != 0:
        info.error = failed_msg      # e.g. "Invalid data found when processing input"
    return info


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------

def cache_key(abs_path: str, size: int, mtime: float) -> str:
    """Cache key for one file version: "<abs_path>|<size>|<whole-second mtime>".

    The key is only ever compared whole (never split), so a "|" inside a file
    name is harmless.
    """
    return f"{abs_path}|{int(size)}|{int(mtime)}"


def _is_cacheable(info: ProbeInfo) -> bool:
    """Lasting results only; time-outs and launch failures are retried next time."""
    if info.ok:
        return True
    err = info.error or ""
    return not (err.startswith(ERR_TIMEOUT) or err.startswith(ERR_CANNOT_RUN)
                or err.startswith(ERR_STOPPED))


_PROBE_FIELDS = {f.name for f in dataclasses.fields(ProbeInfo)}


def _info_from_dict(d: Any) -> Optional[ProbeInfo]:
    """Rebuild a ProbeInfo from cached JSON; None when the entry is unusable."""
    if not isinstance(d, dict) or not isinstance(d.get("ok"), bool):
        return None
    try:
        return ProbeInfo(**{k: v for k, v in d.items() if k in _PROBE_FIELDS})
    except TypeError:
        return None


class ProbeCache:
    """Probe results stored in one JSON file, keyed by ``cache_key()``.

    ``path=None`` keeps the cache in memory only (``save()`` does nothing). A
    missing or damaged cache file simply starts an empty cache (see
    ``load_error``). ``save()`` writes a temp file in the same folder and then
    swaps it in with ``os.replace``, so a crash never leaves a half-written
    cache. Thread-safe.
    """

    def __init__(self, path: Optional[str]):
        self.path = os.path.abspath(path) if path else None
        self.load_error: Optional[str] = None
        self.save_error: Optional[str] = None
        self._entries: Dict[str, Dict[str, Any]] = {}
        self._dirty = False
        self._lock = threading.RLock()
        self._load()

    def _load(self) -> None:
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                doc = json.load(fh)
        except (OSError, ValueError) as exc:
            self.load_error = f"probe cache could not be read, starting fresh ({type(exc).__name__})"
            return
        entries = doc.get("entries") if isinstance(doc, dict) else None
        if not isinstance(entries, dict) or doc.get("version") != _CACHE_VERSION:
            self.load_error = "probe cache has an unknown format, starting fresh"
            return
        self._entries = {k: v for k, v in entries.items() if isinstance(k, str) and isinstance(v, dict)}

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def __contains__(self, key: object) -> bool:
        with self._lock:
            return key in self._entries

    @property
    def dirty(self) -> bool:
        """True when there are results that have not been saved yet."""
        return self._dirty

    def get(self, key: str) -> Optional[ProbeInfo]:
        """A fresh ProbeInfo for key, or None when it is not cached."""
        with self._lock:
            entry = self._entries.get(key)
        return _info_from_dict(entry) if entry is not None else None

    def put(self, key: str, info: ProbeInfo) -> None:
        """Remember a probe result (stored as a copy)."""
        with self._lock:
            self._entries[key] = dataclasses.asdict(info)
            self._dirty = True

    def save(self) -> bool:
        """Write the cache atomically. Returns False (and sets save_error) when it cannot."""
        if not self.path:              # memory-only cache: nothing to write
            self._dirty = False
            return True
        with self._lock:
            doc = {"version": _CACHE_VERSION, "entries": self._entries}
            text = json.dumps(doc, sort_keys=True, separators=(",", ":"))
            folder = os.path.dirname(self.path) or "."
            tmp_path = None
            try:
                os.makedirs(folder, exist_ok=True)
                fd, tmp_path = tempfile.mkstemp(prefix=".probe_cache.", suffix=".tmp", dir=folder)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(text)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp_path, self.path)
                tmp_path = None
            except OSError as exc:
                self.save_error = f"probe cache could not be saved ({exc.strerror or type(exc).__name__})"
                return False
            finally:
                if tmp_path and os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        pass
            self._dirty = False
            self.save_error = None
            return True


# ---------------------------------------------------------------------------
# Probing many files
# ---------------------------------------------------------------------------

def _safe_result(fut: "Future[ProbeInfo]") -> ProbeInfo:
    """A finished future's ProbeInfo; an unexpected worker error becomes a failed probe."""
    try:
        return fut.result()
    except Exception as exc:  # probe_file should never raise, but be safe
        return ProbeInfo(ok=False, error=f"{ERR_CANNOT_RUN}: internal error ({type(exc).__name__})")


def probe_many(jobs: List[Tuple[str, int, float]], ffprobe: str, workers: int = 8,
               timeout_s: float = 60, cache: Optional[ProbeCache] = None,
               progress: Optional[Callable[[int, int], None]] = None) -> Dict[str, ProbeInfo]:
    """Probe many files on a thread pool. Returns {abs_path: ProbeInfo}, in job order.

    jobs are (abs_path, size, mtime); a path listed twice is probed once.
    Cached results are reused when size and mtime still match. ``progress(done,
    total)`` is called from this thread once per file (cache hits included).
    The cache is saved every 100 new results, at the end, and when Ctrl-C
    stops the run; Ctrl-C also cancels the files not started yet and is
    re-raised.
    """
    unique: Dict[str, Tuple[int, float]] = {}
    for abs_path, size, mtime in jobs:
        unique.setdefault(abs_path, (size, mtime))
    order = list(unique)
    total = len(order)
    results: Dict[str, ProbeInfo] = {}
    done = 0
    pending_paths: List[str] = []
    for path in order:
        hit = cache.get(cache_key(path, *unique[path])) if cache is not None else None
        if hit is not None:
            results[path] = hit
            done += 1
            if progress:
                progress(done, total)
        else:
            pending_paths.append(path)

    run = _Run()
    with _CHILDREN.lock:
        _CHILDREN.runs.add(run)
    executor = ThreadPoolExecutor(max_workers=max(1, int(workers or 1)), thread_name_prefix="ffprobe",
                                  initializer=_join_run, initargs=(run,))
    finished_cleanly = False
    try:
        futures = {executor.submit(probe_file, p, ffprobe, timeout_s, unique[p][0]): p
                   for p in pending_paths}
        since_save = 0
        # Each future reports itself once; short timed waits keep Ctrl-C responsive.
        for fut in iter_finished(futures):
            path = futures[fut]
            info = _safe_result(fut)
            results[path] = info
            if cache is not None and _is_cacheable(info):
                cache.put(cache_key(path, *unique[path]), info)
                since_save += 1
                if since_save >= _CACHE_SAVE_EVERY:
                    cache.save()
                    since_save = 0
            done += 1
            if progress:
                progress(done, total)
        finished_cleanly = True
    finally:
        if not finished_cleanly:
            # Ctrl-C / Stop: end the ffprobe programs first. Otherwise each worker thread
            # waits for its ffprobe (minutes on slow storage), Python waits for the
            # threads at exit, and a hard stop then leaves the ffprobes running on their own.
            stop_running_probes()
        executor.shutdown(wait=finished_cleanly, cancel_futures=not finished_cleanly)
        with _CHILDREN.lock:
            _CHILDREN.runs.discard(run)       # stays stopped for any worker still finishing
        if cache is not None and cache.dirty:
            cache.save()
    return {p: results[p] for p in order if p in results}
