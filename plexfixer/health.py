"""Deep check for damaged videos (optional, read-only).

ffprobe (used by the scan) only reads a file's headers, so a download that is
broken in the middle, or cut off before the end, still looks fine to it. This
module decodes short pieces ("windows") of each video with ffmpeg: the first
20 s, 20 s from the middle and the last 20 s. It counts the decoding errors
ffmpeg reports, and it compares the length the file claims (its container
duration) with how far the picture and sound really play, which catches
truncated (incomplete) downloads.

It only READS the videos: ffmpeg decodes into its "null" output, nothing is
written next to the library and no cache is kept. The results go to
health.json in the report folder (or --out, which must be outside the library).

Command line::

    python3 -B -m plexfixer.health check <report dir with plan.json | folder>
        [--out PATH] [--workers 2] [--limit N] [--json-progress]
        [--ffmpeg PATH] [--ffprobe PATH] [--timeout 120] [--window 20] [--quiet]

health.json::

    {"kind": "health", "version": 1, "created_at", "source", "root", "ffmpeg", "ffprobe",
     "settings": {"window_s", "timeout_s", "workers", "limit"},
     "complete": true, "cancelled": false,
     "videos": [{"relpath", "ok", "status", "problems": [...], "notes": [...],
                 "checked_windows", "seconds", "size_bytes", "duration_s", "played_to_s",
                 "decode_errors", "windows": [{"name", "start_s", "length_s", "expected_s",
                 "decoded_s", "frames", "errors", "raw_errors", "exit_code", "timed_out",
                 "could_not_run", "messages", "seconds"}]}],
     "skipped": [{"relpath", "reason"}],
     "summary": {"total", "checked", "ok", "damaged", "unchecked", "skipped", "decode_errors",
                 "seconds"}}

- ``ok`` is True only when every checked piece played cleanly.
- ``status`` says why not: "damaged" (won't open, decoding errors, ends early)
  or "unchecked" (timed out, ffmpeg could not run, file missing: nothing wrong
  was seen, but it could not be confirmed either).
- ``problems`` are plain-English sentences; ``notes`` are informational.
- ``checked_windows`` is how many pieces were decoded; ``seconds`` is how long
  the check of that file took (wall clock).
- ``played_to_s`` is how far the file was seen to play (a lower bound when it
  stops somewhere between two checked pieces).
- ``decode_errors`` counts ffmpeg's error messages, leaving out the few that
  healthy files print right after a seek; ``raw_errors`` (per window) counts all.

With --json-progress, stdout carries only JSON lines:
``phase`` (phases "scan", "health", "report"), ``progress``, ``log``, then one
``done`` ({"command": "health", "result": <health.json>, "report_dir", "summary"})
or ``error`` event. Human text goes to stderr.

Exit codes: 0 finished (also when damaged files were found), 1 unexpected
error, 2 usage / paths, 3 ffmpeg missing, 130 stopped (Ctrl-C, SIGINT, SIGTERM:
every running ffmpeg is killed first and the results so far are saved with
"complete": false).

Python 3.9+, standard library only. Threads only (never processes).
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, TextIO, Tuple

from . import probe as probe_mod
from .models import VIDEO_EXTS, ProbeInfo

__all__ = [
    "RESULT_NAME", "DEFAULT_WINDOW_S", "DEFAULT_TIMEOUT_S", "DEFAULT_WORKERS", "MAX_WORKERS",
    "STATUS_OK", "STATUS_DAMAGED", "STATUS_UNCHECKED",
    "Cancelled", "ChildProcesses", "RunResult", "Window", "WindowResult", "VideoHealth", "Job",
    "find_ffmpeg", "find_ffprobe_near", "plan_windows", "ffmpeg_window_cmd", "parse_progress",
    "analyse_errors", "check_video", "check_many", "jobs_from_plan", "jobs_from_folder",
    "build_parser", "main",
]

RESULT_NAME = "health.json"
DEFAULT_WINDOW_S = 20.0
DEFAULT_TIMEOUT_S = 120.0
DEFAULT_WORKERS = 2
MAX_WORKERS = 4               # network drives: more readers only make it slower
MAX_MESSAGES = 5              # ffmpeg messages kept per window

EXIT_OK = 0
EXIT_UNEXPECTED = 1
EXIT_USAGE = 2
EXIT_NO_FFMPEG = 3
EXIT_INTERRUPTED = 130

STATUS_OK = "ok"
STATUS_DAMAGED = "damaged"
STATUS_UNCHECKED = "unchecked"

HOLDING_DIRNAME = "_Plex Fixer Holding"
_SKIP_DIRS = {HOLDING_DIRNAME, "@eaDir", "#recycle", "#snapshot", "$RECYCLE.BIN",
              "System Volume Information", "lost+found"}
_NOT_CHECKED_EXTS = (".iso",)   # disc images: ffmpeg cannot play them

_PART_LABEL = {"start": "at the start", "middle": "in the middle", "end": "near the end",
               "whole": "in the file"}

FFMPEG_HELP = (
    "The deep check needs ffmpeg (it comes with ffprobe). On a Mac, install it with "
    "Homebrew:  brew install ffmpeg\n"
    "Or tell Plex Fixer where it is with --ffmpeg /path/to/ffmpeg."
)


# ---------------------------------------------------------------------------
# Finding ffmpeg / ffprobe
# ---------------------------------------------------------------------------

def _exe(name: str) -> str:
    return name + ".exe" if os.name == "nt" else name


def _usable(path: Optional[str], exe: str) -> Optional[str]:
    """Absolute path when `path` is an executable file (or a folder holding `exe`)."""
    if not path:
        return None
    path = os.path.expanduser(path)
    if os.path.isdir(path):
        path = os.path.join(path, exe)
    if os.path.isfile(path) and os.access(path, os.X_OK):
        return os.path.abspath(path)
    if os.sep not in path and "/" not in path:
        found = shutil.which(path)
        if found:
            return os.path.abspath(found)
    return None


def find_ffmpeg(explicit: Optional[str] = None, ffprobe: Optional[str] = None) -> Optional[str]:
    """Locate ffmpeg. Returns an absolute path, or None.

    Order: `explicit` (a file, a folder holding ffmpeg, or a program name;
    when it does not work the answer is None, never a different ffmpeg), the
    PLEXFIXER_FFMPEG environment variable, next to `ffprobe` (or next to the
    ffprobe the engine finds), the PATH, then /opt/homebrew/bin,
    /usr/local/bin and /opt/local/bin.
    """
    exe = _exe("ffmpeg")
    if explicit:
        return _usable(explicit, exe)
    found = _usable(os.environ.get("PLEXFIXER_FFMPEG"), exe)
    if found:
        return found
    probes = [ffprobe] if ffprobe else []
    engine_probe = probe_mod.find_ffprobe()
    if engine_probe:
        probes.append(engine_probe)
    for probe_path in probes:
        found = _usable(os.path.join(os.path.dirname(os.path.abspath(probe_path)), exe), exe)
        if found:
            return found
    on_path = shutil.which("ffmpeg")
    if on_path:
        return os.path.abspath(on_path)
    for candidate in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/opt/local/bin/ffmpeg"):
        found = _usable(candidate, exe)
        if found:
            return found
    return None


def find_ffprobe_near(ffmpeg: Optional[str], explicit: Optional[str] = None) -> Optional[str]:
    """ffprobe: `explicit`, else the one next to `ffmpeg`, else the engine's search."""
    if explicit:
        return probe_mod.find_ffprobe(explicit)
    if ffmpeg:
        beside = _usable(os.path.join(os.path.dirname(ffmpeg), _exe("ffprobe")), _exe("ffprobe"))
        if beside:
            return beside
    return probe_mod.find_ffprobe()


# ---------------------------------------------------------------------------
# Child processes (so Ctrl-C can always kill every ffmpeg we started)
# ---------------------------------------------------------------------------

class Cancelled(Exception):
    """The check was stopped; raised inside the worker threads."""


@dataclass
class RunResult:
    returncode: Optional[int]
    stdout: bytes
    stderr: bytes
    timed_out: bool = False


def _run_kwargs() -> Dict[str, Any]:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def _kill(proc: "subprocess.Popen[bytes]") -> None:
    try:
        if proc.poll() is None:
            proc.kill()
    except OSError:
        pass


def _reap(proc: "subprocess.Popen[bytes]", grace_s: float = 10.0) -> Tuple[bytes, bytes]:
    """Collect a killed process's output and exit status (never blocks for long)."""
    try:
        out, err = proc.communicate(timeout=grace_s)
        return out or b"", err or b""
    except subprocess.TimeoutExpired:     # something else still holds the pipes
        pass
    except (OSError, ValueError):
        pass
    for stream in (proc.stdout, proc.stderr):
        try:
            if stream:
                stream.close()
        except OSError:
            pass
    try:
        proc.wait(timeout=grace_s)
    except subprocess.TimeoutExpired:
        pass
    return b"", b""


class ChildProcesses:
    """Every ffmpeg / ffprobe this check runs, so that cancel() can kill them all.

    One lock guards both the "cancelled" flag and the set of live processes,
    and a process is started and registered while holding it, so nothing can
    start after cancel() has swept the set.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._procs: set = set()
        self._cancelled = False

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def running(self) -> int:
        with self._lock:
            return sum(1 for p in self._procs if p.poll() is None)

    def run(self, cmd: Sequence[str], timeout_s: Optional[float]) -> RunResult:
        """Run `cmd` (stdin closed, output captured) with a wall-clock timeout.

        A process that runs past `timeout_s` is killed and reaped, and the
        result says timed_out. Raises Cancelled when the check was stopped
        (before starting, or while it ran), OSError when it cannot start.
        """
        with self._lock:
            if self._cancelled:
                raise Cancelled()
            proc = subprocess.Popen(list(cmd), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, **_run_kwargs())
            self._procs.add(proc)
        timed_out = False
        out = err = b""
        try:
            try:
                out, err = proc.communicate(timeout=timeout_s if timeout_s and timeout_s > 0 else None)
            except subprocess.TimeoutExpired:
                timed_out = True
                _kill(proc)
                out, err = _reap(proc)
        finally:
            if proc.poll() is None:       # an unexpected error: never leave it running
                _kill(proc)
                _reap(proc)
            with self._lock:
                self._procs.discard(proc)
        if self._cancelled:
            raise Cancelled()
        return RunResult(proc.returncode, out or b"", err or b"", timed_out)

    def cancel(self) -> None:
        """Stop: no new process starts, and every running one is killed."""
        with self._lock:
            self._cancelled = True
            procs = list(self._procs)
        for proc in procs:
            _kill(proc)

    def kill_all(self, wait_s: float = 5.0) -> None:
        """cancel(), then wait (briefly) until the killed processes are gone."""
        self.cancel()
        with self._lock:
            procs = list(self._procs)
        for proc in procs:
            try:
                proc.wait(timeout=wait_s)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Windows: which pieces of a video get decoded
# ---------------------------------------------------------------------------

@dataclass
class Window:
    name: str                       # "start" | "middle" | "end" | "whole"
    start_s: float                  # where decoding starts (-ss)
    length_s: Optional[float]       # how much to decode (-t)
    expected_s: Optional[float]     # how much should decode in a healthy file (None = unknown)


def plan_windows(duration_s: Optional[float], window_s: float = DEFAULT_WINDOW_S) -> List[Window]:
    """The pieces to decode for a video of `duration_s` seconds.

    Unknown length: only the start. Up to three windows long: the whole file
    in one go. Longer: the start, the middle and the end.
    """
    window_s = max(1.0, float(window_s or DEFAULT_WINDOW_S))
    if not duration_s or duration_s <= 0:
        return [Window("start", 0.0, window_s, None)]
    duration_s = float(duration_s)
    if duration_s <= 3 * window_s:
        return [Window("whole", 0.0, duration_s + 1.0, duration_s)]
    middle = round(duration_s / 2.0 - window_s / 2.0, 3)
    end = round(duration_s - window_s, 3)
    return [
        Window("start", 0.0, window_s, window_s),
        Window("middle", middle, window_s, window_s),
        Window("end", end, window_s, round(duration_s - end, 3)),
    ]


def _target(abs_path: str) -> str:
    """The input name for ffmpeg/ffprobe: "file:" stops names being read as protocols/options."""
    return "file:" + abs_path


def ffmpeg_window_cmd(ffmpeg: str, target: str, win: Window, timeout_s: float) -> List[str]:
    """ffmpeg command that decodes one window to the null output.

    -ss before -i seeks fast; -progress pipe:1 reports how far decoding got;
    -timelimit (CPU seconds) is only a backstop: the wall-clock timeout is
    enforced by ChildProcesses.run.
    """
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-v", "error",
           "-timelimit", str(int(3 * max(1.0, timeout_s)) + 30), "-threads", "1"]
    if win.start_s > 0:
        cmd += ["-ss", "{:.3f}".format(win.start_s)]
    cmd += ["-i", target]
    if win.length_s:
        cmd += ["-t", "{:.3f}".format(win.length_s)]
    cmd += ["-sn", "-dn", "-progress", "pipe:1", "-f", "null", "-"]
    return cmd


_PROGRESS_RE = re.compile(r"^(out_time_us|out_time_ms|frame)=(\S+)\s*$", re.M)


def parse_progress(text: str) -> Tuple[float, Optional[int]]:
    """(seconds decoded, video frames decoded) from ffmpeg's -progress output.

    "N/A" (nothing decoded) counts as 0 s. (ffmpeg's out_time_ms is in
    microseconds too, a historical quirk.)
    """
    decoded = 0.0
    frames: Optional[int] = None
    for key, value in _PROGRESS_RE.findall(text or ""):
        if key == "frame":
            try:
                frames = int(value)
            except ValueError:
                pass
            continue
        try:
            decoded = max(decoded, int(value) / 1_000_000.0)
        except ValueError:
            pass
    return decoded, frames


_ADDR_RE = re.compile(r"\s*@\s*0x[0-9a-fA-F]+")
_REPEAT_RE = re.compile(r"^Last message repeated (\d+) times?$")
# Messages healthy files print right after a seek (missing reference pictures
# before the first keyframe, parameter sets not seen yet). Ignored only in
# windows that start with a seek.
_SEEK_NOISE_RE = re.compile(
    r"(?i)(could not find ref with poc|co located pocs unavailable|mmco: unref short failure"
    r"|reference picture missing during reorder|missing reference picture"
    r"|number of reference frames .* exceeds max|non-existing pps \d+ referenced"
    r"|decode_slice_header error|no frame!|warning mvs not available"
    r"|illegal short term buffer state detected|error constructing the frame rps)"
)


def _clean_line(line: str, target: Optional[str], display: Optional[str], limit: int = 200) -> str:
    line = _ADDR_RE.sub("", line.strip())
    if target:
        line = line.replace(target, display or "the file")
        if target.startswith("file:"):
            line = line.replace(target[len("file:"):], display or "the file")
    if len(line) > limit:
        line = line[: limit - 3].rstrip() + "..."
    return line


def analyse_errors(stderr_text: str, seeked: bool, target: Optional[str] = None,
                   display: Optional[str] = None) -> Tuple[int, int, List[str]]:
    """(counted errors, all error lines, first few distinct messages) from ffmpeg -v error output.

    Every line at -v error is one error; "Last message repeated N times" adds
    N. In a window that starts with a seek, the usual after-seek messages are
    not counted (they are in the raw count).
    """
    counted = raw = 0
    messages: List[str] = []
    last_was_noise = False
    for line in (stderr_text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        repeat = _REPEAT_RE.match(line)
        if repeat:
            n = int(repeat.group(1))
            raw += n
            if not last_was_noise:
                counted += n
            continue
        raw += 1
        clean = _clean_line(line, target, display)
        last_was_noise = bool(seeked and _SEEK_NOISE_RE.search(clean))
        if last_was_noise:
            continue
        counted += 1
        if len(messages) < MAX_MESSAGES and clean not in messages:
            messages.append(clean)
    return counted, raw, messages


@dataclass
class WindowResult:
    name: str
    start_s: float
    length_s: Optional[float]
    expected_s: Optional[float]
    decoded_s: float = 0.0
    frames: Optional[int] = None
    errors: int = 0
    raw_errors: int = 0
    exit_code: Optional[int] = None
    timed_out: bool = False
    could_not_run: Optional[str] = None
    messages: List[str] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def interrupted(self) -> bool:
        """ffmpeg was stopped by a signal (exit 255 = it caught SIGINT/SIGTERM/SIGXCPU; < 0 = killed)."""
        if self.timed_out or self.exit_code is None:
            return False
        return self.exit_code < 0 or self.exit_code == 255

    @property
    def finished(self) -> bool:
        """ffmpeg ran to its own end (it could start, was not killed or stopped by a signal)."""
        return not self.timed_out and self.could_not_run is None and not self.interrupted

    @property
    def short(self) -> bool:
        """Clearly less played than a healthy file would."""
        if not self.finished or self.expected_s is None:
            return False
        if self.expected_s <= 0:
            return False
        tolerance = max(2.0, 0.15 * self.expected_s)
        return self.decoded_s < self.expected_s - tolerance

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "start_s": round(self.start_s, 3),
            "length_s": None if self.length_s is None else round(self.length_s, 3),
            "expected_s": None if self.expected_s is None else round(self.expected_s, 3),
            "decoded_s": round(self.decoded_s, 3),
            "frames": self.frames,
            "errors": self.errors,
            "raw_errors": self.raw_errors,
            "exit_code": self.exit_code,
            "timed_out": self.timed_out,
            "interrupted": self.interrupted,
            "could_not_run": self.could_not_run,
            "messages": list(self.messages),
            "seconds": round(self.seconds, 2),
        }


def run_window(ffmpeg: str, abs_path: str, win: Window, timeout_s: float,
               children: ChildProcesses, display: Optional[str] = None) -> WindowResult:
    """Decode one window. Never raises, except Cancelled."""
    target = _target(abs_path)
    res = WindowResult(win.name, win.start_s, win.length_s, win.expected_s)
    started = time.monotonic()
    try:
        run = children.run(ffmpeg_window_cmd(ffmpeg, target, win, timeout_s), timeout_s)
    except Cancelled:
        raise
    except (OSError, ValueError) as exc:
        res.could_not_run = getattr(exc, "strerror", None) or type(exc).__name__
        res.seconds = time.monotonic() - started
        return res
    res.seconds = time.monotonic() - started
    res.exit_code = run.returncode
    res.timed_out = run.timed_out
    res.decoded_s, res.frames = parse_progress(run.stdout.decode("utf-8", "replace"))
    res.errors, res.raw_errors, res.messages = analyse_errors(
        run.stderr.decode("utf-8", "replace"), seeked=win.start_s > 0, target=target,
        display=display or os.path.basename(abs_path))
    return res


# ---------------------------------------------------------------------------
# Reading the length (ffprobe, else ffmpeg)
# ---------------------------------------------------------------------------

@dataclass
class _Details:
    info: Optional[ProbeInfo] = None
    timed_out: bool = False
    could_not_run: Optional[str] = None


_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d{2}):(\d{2}(?:\.\d+)?)")
_VIDEO_STREAM_RE = re.compile(r"Stream #\d+:\d+.*: Video: ")
_OPEN_ERROR_RE = re.compile(r"Error opening input(?: files)?: (.+)$")


def _details_from_ffmpeg_banner(text: str, target: str) -> ProbeInfo:
    """ProbeInfo (ok + duration only) from `ffmpeg -i file`'s stream listing (no ffprobe)."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not any(_VIDEO_STREAM_RE.search(ln) for ln in lines):
        if "moov atom not found" in text:
            return ProbeInfo(ok=False, error="moov atom not found")
        error = None
        for line in lines:               # "Error opening input: Invalid data found ..." (ffmpeg 7+)
            match = _OPEN_ERROR_RE.search(line)
            if match:
                error = match.group(1).strip()
                break
            if line.startswith(target + ":"):      # "<input>: Invalid data found ..." (older ffmpeg)
                error = line[len(target) + 1:].strip()
                break
        return ProbeInfo(ok=False, error=error or probe_mod.ERR_NO_VIDEO)
    info = ProbeInfo(ok=True)
    match = _DURATION_RE.search(text)
    if match:
        h, m, s = match.groups()
        info.duration_s = int(h) * 3600 + int(m) * 60 + float(s)
    return info


def read_details(abs_path: str, ffprobe: Optional[str], ffmpeg: str, timeout_s: float,
                 children: ChildProcesses, size: Optional[int] = None) -> _Details:
    """The file's length and whether it opens as a video. Never raises, except Cancelled."""
    target = _target(abs_path)
    if ffprobe:
        cmd = [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", target]
    else:
        cmd = [ffmpeg, "-hide_banner", "-nostdin", "-i", target]
    try:
        run = children.run(cmd, timeout_s)
    except Cancelled:
        raise
    except (OSError, ValueError) as exc:
        return _Details(could_not_run=getattr(exc, "strerror", None) or type(exc).__name__)
    if run.timed_out:
        return _Details(timed_out=True)
    err_text = run.stderr.decode("utf-8", "replace")
    if not ffprobe:
        return _Details(info=_details_from_ffmpeg_banner(err_text, target))
    error = probe_mod.short_ffprobe_error(err_text, target)
    if "moov atom not found" in err_text:      # an MP4 whose end (with its index) is missing
        error = "moov atom not found"
    out_text = run.stdout.decode("utf-8", "replace").strip()
    data: Any = None
    if out_text:
        try:
            data = json.loads(out_text)
        except ValueError:
            data = None
    if data is None:
        return _Details(info=ProbeInfo(ok=False, error=error or "ffprobe failed (exit code {})".format(
            run.returncode)))
    info = probe_mod.parse_ffprobe_json(data, size)
    if not info.ok and run.returncode != 0 and error:
        info.error = error
    return _Details(info=info)


# ---------------------------------------------------------------------------
# One video
# ---------------------------------------------------------------------------

def fmt_time(seconds: Optional[float]) -> str:
    """1:02:03 / 4:05 (whole seconds)."""
    total = int(round(max(0.0, float(seconds or 0.0))))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return "{}:{:02d}:{:02d}".format(hours, minutes, secs)
    return "{}:{:02d}".format(minutes, secs)


def _fmt_secs(seconds: float) -> str:
    seconds = float(seconds)
    return "{:g} s".format(round(seconds, 1)) if seconds < 120 else "{:g} min".format(round(seconds / 60, 1))


def _no_access(reason: str) -> str:
    return ("The file couldn't be read ({}). On a Mac, check System Settings > Privacy & Security "
            "> Files and Folders (or Full Disk Access).".format(reason or "no permission"))


def _open_problem(error: Optional[str]) -> str:
    """Plain-English sentence for a file that does not open as a video."""
    low = (error or "").lower()
    if "moov atom not found" in low:
        return ("Can't be opened: the end of the file, where its index lives, is missing "
                "(probably an incomplete download).")
    if low.startswith(probe_mod.ERR_NO_VIDEO) or low.startswith(probe_mod.ERR_NO_SIZE):
        return "There is no picture in this file (no video stream was found)."
    if "invalid data" in low or "ebml header" in low or "header parsing failed" in low:
        return "Can't be opened as a video: the file is damaged or isn't really a video."
    if error:
        return "Can't be opened as a video ({}).".format(error)
    return "Can't be opened as a video."


@dataclass
class VideoHealth:
    relpath: str
    ok: bool = False
    status: str = STATUS_UNCHECKED
    problems: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    checked_windows: int = 0
    seconds: float = 0.0
    size_bytes: Optional[int] = None
    duration_s: Optional[float] = None
    played_to_s: Optional[float] = None
    decode_errors: int = 0
    windows: List[WindowResult] = field(default_factory=list)

    def finish(self, damage: Sequence[str], unchecked: Sequence[str]) -> "VideoHealth":
        self.problems = list(damage) + list(unchecked)
        if damage:
            self.status = STATUS_DAMAGED
        elif unchecked:
            self.status = STATUS_UNCHECKED
        else:
            self.status = STATUS_OK
        self.ok = self.status == STATUS_OK
        return self

    def to_dict(self) -> Dict[str, Any]:
        return {
            "relpath": self.relpath,
            "ok": self.ok,
            "status": self.status,
            "problems": list(self.problems),
            "notes": list(self.notes),
            "checked_windows": self.checked_windows,
            "seconds": round(self.seconds, 1),
            "size_bytes": self.size_bytes,
            "duration_s": None if self.duration_s is None else round(self.duration_s, 3),
            "played_to_s": None if self.played_to_s is None else round(self.played_to_s, 3),
            "decode_errors": self.decode_errors,
            "windows": [w.to_dict() for w in self.windows],
        }


def _judge(vh: VideoHealth, timeout_s: float) -> Tuple[List[str], List[str]]:
    """(damage sentences, could-not-check sentences) from the decoded windows."""
    windows = vh.windows
    damage: List[str] = []
    unchecked: List[str] = []
    vh.checked_windows = sum(1 for w in windows if w.finished)
    vh.decode_errors = sum(w.errors for w in windows)
    seen = [w.start_s + w.decoded_s for w in windows if w.finished and w.decoded_s > 0.05]
    vh.played_to_s = max(seen) if seen else 0.0
    last = windows[-1]
    ends_early = last.short
    for w in windows:
        part = _PART_LABEL.get(w.name, "")
        if w.could_not_run is not None:
            unchecked.append("ffmpeg couldn't be started ({}).".format(w.could_not_run))
            continue
        if w.timed_out:
            unchecked.append("Couldn't finish checking {} within {} (a slow or sleeping drive?).".format(
                "the file" if w.name == "whole" else "the part " + part, _fmt_secs(timeout_s)))
            continue
        if w.interrupted:
            unchecked.append("The check of {} was interrupted before it finished.".format(
                "the file" if w.name == "whole" else "the part " + part))
            continue
        if ends_early and w.short:
            continue                       # covered by the "ends early" sentence below
        if w.short:
            damage.append("Part of the video {} won't play (only {:.0f} of {:.0f} seconds could be "
                          "decoded).".format(part, w.decoded_s, w.expected_s or 0))
        elif w.expected_s is None and w.decoded_s <= 0.05:   # length unknown and nothing played
            damage.append("Nothing plays {}.".format(part))
        elif w.errors:
            damage.append("Damaged picture or sound {} ({} decoding error{}).".format(
                part, w.errors, "" if w.errors == 1 else "s"))
        elif w.exit_code not in (0, None) and w.decoded_s <= 0.05:
            damage.append("Won't play {}.".format(part))
        elif w.exit_code not in (0, None):
            damage.append("ffmpeg stopped with an error {} (exit code {}).".format(part, w.exit_code))
    if ends_early:
        length = vh.duration_s or (last.start_s + (last.expected_s or 0.0))
        stop_window = next((w for w in windows if w.short and w.decoded_s > 0.05), None)
        if not vh.played_to_s:
            sentence = "Nothing in this file plays (it should run {}).".format(fmt_time(length))
        elif stop_window is not None:
            sentence = ("Ends early: it should run {}, but it stops at about {} (probably an "
                        "incomplete download).").format(fmt_time(length), fmt_time(vh.played_to_s))
        else:
            first_empty = next((w for w in windows if w.short and w.start_s >= vh.played_to_s - 0.5), last)
            sentence = ("Ends early: it should run {}, but it stops somewhere between {} and {} "
                        "(probably an incomplete download).").format(
                fmt_time(length), fmt_time(vh.played_to_s), fmt_time(first_empty.start_s))
        damage.insert(0, sentence)
    return damage, unchecked


def check_video(abs_path: str, relpath: str, ffmpeg: str, ffprobe: Optional[str] = None,
                window_s: float = DEFAULT_WINDOW_S, timeout_s: float = DEFAULT_TIMEOUT_S,
                children: Optional[ChildProcesses] = None) -> VideoHealth:
    """Deep-check one video file (read-only). Never raises, except Cancelled."""
    children = children if children is not None else ChildProcesses()
    started = time.monotonic()
    vh = VideoHealth(relpath=relpath)
    try:
        return _check_video(vh, abs_path, ffmpeg, ffprobe, window_s, timeout_s, children)
    finally:
        vh.seconds = time.monotonic() - started


def _check_video(vh: VideoHealth, abs_path: str, ffmpeg: str, ffprobe: Optional[str],
                 window_s: float, timeout_s: float, children: ChildProcesses) -> VideoHealth:
    try:
        st = os.stat(abs_path)
    except FileNotFoundError:
        return vh.finish([], ["The file isn't there any more (moved or renamed since the scan?)."])
    except OSError as exc:
        return vh.finish([], ["The file couldn't be read ({}).".format(exc.strerror or type(exc).__name__)])
    vh.size_bytes = st.st_size
    if st.st_size == 0:
        return vh.finish(["The file is empty (0 bytes)."], [])
    try:
        with open(abs_path, "rb"):          # read access only; nothing is read or changed
            pass
    except OSError as exc:
        return vh.finish([], [_no_access(exc.strerror or type(exc).__name__)])
    details = read_details(abs_path, ffprobe, ffmpeg, timeout_s, children, st.st_size)
    if details.could_not_run is not None:
        tool = "ffprobe" if ffprobe else "ffmpeg"
        return vh.finish([], ["{} couldn't be started ({}).".format(tool, details.could_not_run)])
    if details.timed_out:
        return vh.finish([], ["Couldn't read the file's details within {} (a slow or sleeping "
                              "drive?).".format(_fmt_secs(timeout_s))])
    info = details.info or ProbeInfo(ok=False)
    if not info.ok:
        low = (info.error or "").lower()
        if "operation not permitted" in low or "permission denied" in low:
            return vh.finish([], [_no_access(info.error or "")])
        return vh.finish([_open_problem(info.error)], [])
    vh.duration_s = info.duration_s if info.duration_s and info.duration_s > 0 else None
    if vh.duration_s is None:
        vh.notes.append("The file doesn't say how long it is, so only the start was checked.")
    display = os.path.basename(abs_path)
    for win in plan_windows(vh.duration_s, window_s):
        if children.cancelled:
            raise Cancelled()
        vh.windows.append(run_window(ffmpeg, abs_path, win, timeout_s, children, display))
    damage, unchecked = _judge(vh, timeout_s)
    return vh.finish(damage, unchecked)


# ---------------------------------------------------------------------------
# Many videos
# ---------------------------------------------------------------------------

@dataclass
class Job:
    relpath: str
    abs_path: str


def clamp_workers(workers: Optional[int]) -> int:
    try:
        value = int(workers or DEFAULT_WORKERS)
    except (TypeError, ValueError):
        value = DEFAULT_WORKERS
    return max(1, min(MAX_WORKERS, value))


def _safe_result(fut: "Future[VideoHealth]", job: Job) -> VideoHealth:
    try:
        return fut.result()
    except Cancelled:
        return VideoHealth(relpath=job.relpath).finish([], ["The check was stopped."])
    except Exception as exc:  # check_video should never raise; be safe
        return VideoHealth(relpath=job.relpath).finish(
            [], ["The check failed unexpectedly ({}).".format(type(exc).__name__)])


def check_many(jobs: Sequence[Job], ffmpeg: str, ffprobe: Optional[str] = None,
               workers: int = DEFAULT_WORKERS, window_s: float = DEFAULT_WINDOW_S,
               timeout_s: float = DEFAULT_TIMEOUT_S,
               on_result: Optional[Callable[[int, int, VideoHealth], None]] = None,
               children: Optional[ChildProcesses] = None) -> List[VideoHealth]:
    """Check many videos on a small thread pool. Returns results in job order.

    ``on_result(done, total, result)`` is called from this (the calling)
    thread once per finished video. Ctrl-C (KeyboardInterrupt) kills every
    running ffmpeg, cancels the videos not started yet, waits for the worker
    threads and is then re-raised.
    """
    children = children if children is not None else ChildProcesses()
    total = len(jobs)
    results: List[Optional[VideoHealth]] = [None] * total
    executor = ThreadPoolExecutor(max_workers=clamp_workers(workers), thread_name_prefix="health")
    finished_cleanly = False
    try:
        futures = {executor.submit(check_video, job.abs_path, job.relpath, ffmpeg, ffprobe,
                                   window_s, timeout_s, children): i
                   for i, job in enumerate(jobs)}
        waiting = set(futures)
        done = 0
        while waiting:
            # A short wait keeps Ctrl-C responsive.
            finished, waiting = wait(waiting, timeout=0.5, return_when=FIRST_COMPLETED)
            for fut in sorted(finished, key=lambda f: futures[f]):
                index = futures[fut]
                result = _safe_result(fut, jobs[index])
                results[index] = result
                done += 1
                if on_result:
                    on_result(done, total, result)
        finished_cleanly = True
    finally:
        if not finished_cleanly:
            children.cancel()              # kill first, or joining the workers would hang
        executor.shutdown(wait=True, cancel_futures=not finished_cleanly)
        children.kill_all()                # final sweep (normally nothing is left)
    return [r for r in results if r is not None]


# ---------------------------------------------------------------------------
# What to check: a report folder's plan.json, or a folder
# ---------------------------------------------------------------------------

class UsageError(Exception):
    """A problem with the command line or the paths given (exit code 2)."""


def _abs_from_rel(root: str, relpath: str) -> str:
    return os.path.join(root, *[p for p in relpath.split("/") if p])


def _rel_ok(relpath: Any) -> bool:
    if not isinstance(relpath, str) or not relpath.strip():
        return False
    parts = relpath.replace("\\", "/").split("/")
    return not relpath.startswith("/") and ".." not in parts


def _skip_reason(name: str) -> Optional[str]:
    if name.lower().endswith(_NOT_CHECKED_EXTS):
        return "Disc images (.iso) can't be checked."
    return None


def jobs_from_plan(plan: Dict[str, Any]) -> Tuple[str, List[Job], List[Dict[str, str]]]:
    """(library root, jobs, skipped) from a movie plan.json or a TV tv-plan.json dict."""
    root = plan.get("root")
    if not isinstance(root, str) or not root:
        raise UsageError("This plan doesn't say which library folder it is for.")
    relpaths: List[str] = []
    scan = plan.get("scan") if isinstance(plan.get("scan"), dict) else {}
    for unit in scan.get("units") or []:
        if isinstance(unit, dict):
            for video in unit.get("videos") or []:
                if isinstance(video, dict):
                    relpaths.append(video.get("relpath"))
    for show in plan.get("shows") or []:              # tv-plan.json
        if not isinstance(show, dict):
            continue
        for season in show.get("seasons") or []:
            if not isinstance(season, dict):
                continue
            for episode in season.get("episodes") or []:
                if isinstance(episode, dict):
                    relpaths.append(episode.get("current"))
    jobs: List[Job] = []
    skipped: List[Dict[str, str]] = []
    seen = set()
    for rel in relpaths:
        if not _rel_ok(rel) or rel in seen:
            continue
        seen.add(rel)
        reason = _skip_reason(rel)
        if reason:
            skipped.append({"relpath": rel, "reason": reason})
        else:
            jobs.append(Job(rel, _abs_from_rel(root, rel)))
    return root, jobs, skipped


def jobs_from_folder(folder: str) -> Tuple[List[Job], List[Dict[str, str]]]:
    """(jobs, skipped) for every video file under `folder`, sorted, read-only.

    Hidden files and folders (including macOS "._" files), the holding folder,
    NAS system folders and symbolic links are left out.
    """
    jobs: List[Job] = []
    skipped: List[Dict[str, str]] = []
    folder = os.path.abspath(folder)
    for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in _SKIP_DIRS
                             and not os.path.islink(os.path.join(dirpath, d)))
        rel_dir = os.path.relpath(dirpath, folder)
        rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            if os.path.splitext(name)[1].lower() not in VIDEO_EXTS:
                continue
            abs_path = os.path.join(dirpath, name)
            if os.path.islink(abs_path):
                continue
            rel = rel_dir + "/" + name if rel_dir else name
            reason = _skip_reason(name)
            if reason:
                skipped.append({"relpath": rel, "reason": reason})
            else:
                jobs.append(Job(rel, abs_path))
    return jobs, skipped


def _plan_file(source: str) -> Optional[str]:
    if os.path.isfile(source):
        return source
    for name in ("plan.json", "tv-plan.json"):
        path = os.path.join(source, name)
        if os.path.isfile(path):
            return path
    return None


def _load_plan(path: str) -> Dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as fh:
            plan = json.load(fh)
    except (OSError, ValueError) as exc:
        raise UsageError("The plan couldn't be read: {} ({})".format(path, exc))
    if not isinstance(plan, dict) or ("scan" not in plan and "shows" not in plan):
        raise UsageError("This file is not a Plex Fixer plan: {}".format(path))
    return plan


def _inside(path: str, folder: str) -> bool:
    path = os.path.realpath(path)
    folder = os.path.realpath(folder)
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _resolve_out(out: Optional[str], default_dir: Optional[str]) -> str:
    """Absolute path of the health.json to write."""
    if out:
        out = os.path.abspath(os.path.expanduser(out))
        if out.lower().endswith(".json"):
            return out
        return os.path.join(out, RESULT_NAME)
    if not default_dir:
        raise UsageError("Please say where the results should go with --out <folder> "
                         "(they are never written into the library).")
    return os.path.join(default_dir, RESULT_NAME)


def write_json_atomic(path: str, doc: Dict[str, Any]) -> None:
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".health.", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        tmp = ""
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def summarise(results: Sequence[VideoHealth], skipped: Sequence[Dict[str, str]],
              total: int, seconds: float) -> Dict[str, Any]:
    counts = {STATUS_OK: 0, STATUS_DAMAGED: 0, STATUS_UNCHECKED: 0}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    return {
        "total": total,
        "checked": len(results),
        "ok": counts[STATUS_OK],
        "damaged": counts[STATUS_DAMAGED],
        "unchecked": counts[STATUS_UNCHECKED],
        "skipped": len(skipped),
        "decode_errors": sum(r.decode_errors for r in results),
        "seconds": round(seconds, 1),
    }


# ---------------------------------------------------------------------------
# Output (human text, or JSON progress lines)
# ---------------------------------------------------------------------------

class Reporter:
    """With json_progress, stdout gets only JSON lines and human text goes to stderr."""

    def __init__(self, json_progress: bool = False, quiet: bool = False,
                 stdout: Optional[TextIO] = None, stderr: Optional[TextIO] = None):
        self.json_progress = json_progress
        self.quiet = quiet
        self.stdout = stdout if stdout is not None else sys.stdout
        self.stderr = stderr if stderr is not None else sys.stderr

    @staticmethod
    def _write(stream: TextIO, text: str) -> None:
        try:
            stream.write(text)
            stream.flush()
        except (OSError, ValueError):
            pass

    def event(self, obj: Dict[str, Any]) -> None:
        if self.json_progress:
            self._write(self.stdout, json.dumps(obj, ensure_ascii=False) + "\n")

    def human(self, text: str) -> None:
        """Progress text: always stderr."""
        if not self.quiet:
            self._write(self.stderr, text + "\n")

    def summary(self, text: str) -> None:
        """The final summary: stdout normally, stderr with --json-progress."""
        if self.quiet:
            return
        self._write(self.stderr if self.json_progress else self.stdout, text + "\n")

    def warn(self, text: str) -> None:
        self._write(self.stderr, text + "\n")

    def phase(self, phase: str, message: str) -> None:
        self.event({"event": "phase", "phase": phase, "message": message})
        self.human(message)

    def progress(self, done: int, total: int, result: VideoHealth) -> None:
        name = result.relpath.rsplit("/", 1)[-1]
        self.event({"event": "progress", "phase": "health", "done": done, "total": total,
                    "message": "Checked {} of {}: {}".format(done, total, name),
                    "item": result.relpath, "status": result.status})
        label = {STATUS_OK: "fine", STATUS_DAMAGED: "DAMAGED", STATUS_UNCHECKED: "not checked"}
        line = "[{}/{}] {}: {}".format(done, total, label.get(result.status, result.status), result.relpath)
        if result.problems:
            line += " - " + result.problems[0]
        self.human(line)
        if result.status != STATUS_OK:
            self.event({"event": "log", "level": "warning" if result.status == STATUS_DAMAGED else "info",
                        "message": "{}: {}".format(result.relpath, "; ".join(result.problems))})

    def log(self, level: str, message: str) -> None:
        self.event({"event": "log", "level": level, "message": message})
        if level in ("warning", "error"):
            self.warn(message)
        else:
            self.human(message)

    def done(self, result_path: str, summary: Dict[str, Any]) -> None:
        self.event({"event": "done", "command": "health", "exit": EXIT_OK,
                    "report_dir": os.path.dirname(result_path), "result": result_path,
                    "summary": summary})

    def error(self, code: int, message: str, result_path: Optional[str] = None) -> None:
        obj: Dict[str, Any] = {"event": "error", "command": "health", "exit": code, "message": message}
        if result_path:
            obj["result"] = result_path
        self.event(obj)
        self.warn(message)


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def _positive_float(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("not a number: {}".format(text))
    if value <= 0:
        raise argparse.ArgumentTypeError("must be more than 0")
    return value


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("not a whole number: {}".format(text))
    if value <= 0:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise UsageError(message)


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="python3 -m plexfixer.health",
                     description="Deep check for damaged videos: decodes the start, middle and end "
                                 "of each video with ffmpeg (read-only).")
    sub = parser.add_subparsers(dest="command")
    check = sub.add_parser("check", help="check the videos of a scan report or a folder",
                           description="Decode the first, middle and last {:g} seconds of every video "
                                       "and look for damage or a missing end.".format(DEFAULT_WINDOW_S))
    check.add_argument("source", help="a report folder from a scan (with plan.json), or a folder of videos")
    check.add_argument("--out", help="where health.json goes: a folder or a .json file "
                                     "(default: the report folder; required for a plain folder)")
    check.add_argument("--workers", type=_positive_int, default=DEFAULT_WORKERS,
                       help="videos checked at the same time (default 2, at most 4)")
    check.add_argument("--limit", type=_positive_int, default=None, help="check only the first N videos")
    check.add_argument("--json-progress", action="store_true",
                       help="print progress as JSON lines on stdout (for the Mac app)")
    check.add_argument("--ffmpeg", help="path to ffmpeg (default: next to ffprobe, then the usual places)")
    check.add_argument("--ffprobe", help="path to ffprobe (used to read each video's length)")
    check.add_argument("--timeout", type=_positive_float, default=DEFAULT_TIMEOUT_S,
                       help="seconds allowed for each piece (default 120)")
    check.add_argument("--window", type=_positive_float, default=DEFAULT_WINDOW_S,
                       help="seconds decoded at the start, middle and end (default 20)")
    check.add_argument("--quiet", action="store_true", help="less text")
    return parser


def _raise_interrupt(signum: int, frame: Any) -> None:
    raise KeyboardInterrupt()


def main(argv: Optional[Sequence[str]] = None, stdout: Optional[TextIO] = None,
         stderr: Optional[TextIO] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    json_progress = "--json-progress" in argv
    rep = Reporter(json_progress=json_progress, quiet="--quiet" in argv, stdout=stdout, stderr=stderr)
    previous: Dict[int, Any] = {}
    if threading.current_thread() is threading.main_thread():
        # SIGINT always means "stop" (even when started with SIGINT ignored),
        # and SIGTERM (an app quitting) stops the same clean way.
        for sig in (signal.SIGINT, getattr(signal, "SIGTERM", None)):
            if sig is None:
                continue
            try:
                previous[sig] = signal.signal(
                    sig, signal.default_int_handler if sig == signal.SIGINT else _raise_interrupt)
            except (ValueError, OSError):
                pass
    try:
        return _main(argv, rep)
    except KeyboardInterrupt:
        rep.error(EXIT_INTERRUPTED, "The check was stopped.")
        return EXIT_INTERRUPTED
    finally:
        for sig, handler in previous.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError, TypeError):
                pass


def _main(argv: List[str], rep: Reporter) -> int:
    try:
        args = build_parser().parse_args(argv)
    except UsageError as exc:
        rep.error(EXIT_USAGE, "Usage problem: {}. Try: python3 -m plexfixer.health check --help".format(exc))
        return EXIT_USAGE
    except SystemExit as exc:        # --help
        return int(exc.code or 0) if isinstance(exc.code, int) else EXIT_OK
    if args.command != "check":
        rep.error(EXIT_USAGE, "Usage: python3 -m plexfixer.health check <report folder | folder> [--out PATH]")
        return EXIT_USAGE
    rep.quiet = bool(args.quiet)
    try:
        return _run_check(args, rep)
    except UsageError as exc:
        rep.error(EXIT_USAGE, str(exc))
        return EXIT_USAGE
    except KeyboardInterrupt:
        raise
    except Exception as exc:  # pragma: no cover - last resort, plain English
        rep.error(EXIT_UNEXPECTED, "Something unexpected went wrong: {} ({})".format(exc, type(exc).__name__))
        return EXIT_UNEXPECTED


def _run_check(args: argparse.Namespace, rep: Reporter) -> int:
    started = time.monotonic()
    source = os.path.abspath(os.path.expanduser(args.source))
    if not os.path.exists(source):
        raise UsageError("This folder can't be found: {} (is the drive connected?)".format(source))

    ffprobe_given = probe_mod.find_ffprobe(args.ffprobe) if args.ffprobe else None
    if args.ffprobe and not ffprobe_given:
        rep.log("warning", "ffprobe was not found at {}; ffmpeg will read the lengths instead.".format(
            args.ffprobe))
    ffmpeg = find_ffmpeg(args.ffmpeg, ffprobe_given)
    if not ffmpeg:
        where = " at: {}".format(args.ffmpeg) if args.ffmpeg else "."
        rep.error(EXIT_NO_FFMPEG, "ffmpeg was not found{}\n\n{}".format(where, FFMPEG_HELP))
        return EXIT_NO_FFMPEG
    ffprobe = ffprobe_given if args.ffprobe else find_ffprobe_near(ffmpeg)
    workers = clamp_workers(args.workers)
    if workers != args.workers:
        rep.log("info", "Using {} workers at most (more only slows network drives down).".format(workers))

    rep.phase("scan", "Finding the videos to check")
    plan_path = _plan_file(source)
    if plan_path:
        plan = _load_plan(plan_path)
        root, jobs, skipped = jobs_from_plan(plan)
        if not os.path.isdir(root):
            raise UsageError("The library folder of this scan can't be found: {} "
                             "(is the drive connected?)".format(root))
        default_dir: Optional[str] = os.path.dirname(os.path.abspath(plan_path))
    elif os.path.isdir(source):
        root = source
        jobs, skipped = jobs_from_folder(source)
        default_dir = None
    else:
        raise UsageError("Give a report folder from a scan (with plan.json) or a folder of videos: "
                         "{}".format(source))
    result_path = _resolve_out(args.out, default_dir)
    if _inside(result_path, root):
        raise UsageError("Please choose a place outside the library for the results: {}".format(result_path))
    total_found = len(jobs)
    if args.limit:
        jobs = jobs[: args.limit]

    doc: Dict[str, Any] = {
        "kind": "health",
        "version": 1,
        "created_at": datetime.datetime.now().replace(microsecond=0).isoformat(),
        "source": source,
        "root": root,
        "ffmpeg": ffmpeg,
        "ffprobe": ffprobe,
        "settings": {"window_s": args.window, "timeout_s": args.timeout, "workers": workers,
                     "limit": args.limit},
        "complete": False,
        "cancelled": False,
        "videos": [],
        "skipped": skipped,
        "summary": {},
    }
    found: Dict[str, VideoHealth] = {}

    def on_result(done: int, total: int, result: VideoHealth) -> None:
        found[result.relpath] = result
        rep.progress(done, total, result)

    def ordered() -> List[VideoHealth]:
        return [found[j.relpath] for j in jobs if j.relpath in found]

    more = " (the first {} of {})".format(len(jobs), total_found) if len(jobs) < total_found else ""
    rep.phase("health", "Checking {} video{}{} for damage (start, middle and end of each)".format(
        len(jobs), "" if len(jobs) == 1 else "s", more))
    try:
        check_many(jobs, ffmpeg, ffprobe, workers=workers, window_s=args.window,
                   timeout_s=args.timeout, on_result=on_result)
    except KeyboardInterrupt:
        results = ordered()
        doc.update(cancelled=True, videos=[r.to_dict() for r in results],
                   summary=summarise(results, skipped, len(jobs), time.monotonic() - started))
        try:
            write_json_atomic(result_path, doc)
            saved = result_path
        except OSError:
            saved = None
        rep.error(EXIT_INTERRUPTED, "The check was stopped after {} of {} videos.{}".format(
            len(results), len(jobs), " The results so far are in: {}".format(saved) if saved else ""),
            result_path=saved)
        return EXIT_INTERRUPTED

    results = ordered()
    summary = summarise(results, skipped, len(jobs), time.monotonic() - started)
    doc.update(complete=True, videos=[r.to_dict() for r in results], summary=summary)
    rep.phase("report", "Writing the results")
    try:
        write_json_atomic(result_path, doc)
    except OSError as exc:
        raise UsageError("The results couldn't be saved to {} ({})".format(
            result_path, exc.strerror or type(exc).__name__))
    _print_summary(rep, results, summary, result_path)
    rep.done(result_path, summary)
    return EXIT_OK


def _print_summary(rep: Reporter, results: Sequence[VideoHealth], summary: Dict[str, Any],
                   result_path: str) -> None:
    lines = ["Deep check finished: {} video{} checked in {}.".format(
        summary["checked"], "" if summary["checked"] == 1 else "s", fmt_time(summary["seconds"])),
        "  {} look fine".format(summary["ok"]),
        "  {} look damaged".format(summary["damaged"]),
        "  {} couldn't be checked".format(summary["unchecked"])]
    if summary["skipped"]:
        lines.append("  {} skipped (disc images)".format(summary["skipped"]))
    bad = [r for r in results if r.status != STATUS_OK]
    if bad:
        lines.append("")
        for r in bad[:50]:
            lines.append("- {}: {}".format(r.relpath, " ".join(r.problems)))
        if len(bad) > 50:
            lines.append("... and {} more (see health.json)".format(len(bad) - 50))
    lines.append("")
    lines.append("Results: {}".format(result_path))
    rep.summary("\n".join(lines))


if __name__ == "__main__":
    sys.exit(main())
