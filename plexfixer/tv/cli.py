"""Command line for TV shows.

    python3 -B -m plexfixer.tv scan  <TV folder> [--out DIR] [--json-progress]
                                     [--ffprobe PATH | --no-probe] [--keep {highest,lowest,smallest}]
                                     [--online] [--no-episode-titles] [--no-quality-tags]
                                     [--id-tag {none,tvdb}] [--target T] [--workers N] [--cache-dir DIR]
    python3 -B -m plexfixer.tv apply <report dir> [--yes] [--exclude FILE] [--approve FILE]
                                     [--json-progress]
    python3 -B -m plexfixer.tv undo  <run dir> [--yes] [--json-progress]

With --json-progress stdout carries only JSON lines (phase / progress / log /
done / error); human text goes to stderr. Exit codes: 0 ok, 1 unexpected,
2 usage or paths, 3 ffprobe missing, 130 interrupted.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import time
import traceback
from typing import Any, Dict, List, Optional, Sequence

from .. import probe as probe_mod
from ..fsview import RealFS
from ..models import Settings, TARGETS
from . import apply as apply_mod
from . import plan as plan_mod
from . import scan as scan_mod

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NO_FFPROBE, EXIT_INTERRUPTED = 0, 1, 2, 3, 130
PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class UsageError(Exception):
    pass


class Events:
    """JSON lines on stdout (with --json-progress) and human text."""

    def __init__(self, json_mode: bool, command: str, out=None, err=None):
        self.json_mode = json_mode
        self.command = command
        self.out = out or sys.stdout
        self.err = err or sys.stderr
        self._last = 0.0
        self.finished = False

    def _line(self, obj: Dict[str, Any]) -> None:
        if self.json_mode:
            self.out.write(json.dumps(obj, ensure_ascii=False) + "\n")
            self.out.flush()

    def say(self, text: str) -> None:
        stream = self.err if self.json_mode else self.out
        stream.write(text + "\n")
        stream.flush()

    def __call__(self, event: str, **fields: Any) -> None:
        if event == "progress":
            now = time.monotonic()
            if fields.get("done") != fields.get("total") and now - self._last < 0.2:
                return
            self._last = now
        if event == "log" and not self.json_mode:
            self.say(fields.get("message", ""))
            return
        if event == "phase" and not self.json_mode:
            self.say(fields.get("message", ""))
            return
        self._line(dict({"event": event}, **fields))

    def log(self, level: str, message: str) -> None:
        self("log", level=level, message=message)

    def done(self, exit_code: int, **fields: Any) -> None:
        self.finished = True
        self._line(dict({"event": "done", "command": self.command, "exit": exit_code}, **fields))

    def error(self, exit_code: int, message: str) -> None:
        self.finished = True
        self.say(message)
        self._line({"event": "error", "command": self.command, "exit": exit_code,
                    "message": message})


def _home() -> Optional[str]:
    home = os.environ.get("PLEXFIXER_HOME")
    return os.path.abspath(os.path.expanduser(home)) if home else None


def default_out_dir(now: Optional[datetime.datetime] = None) -> str:
    base = os.path.join(_home() or PROJECT_DIR, "reports")
    stamp = (now or datetime.datetime.now()).strftime("%Y-%m-%d_%H-%M-%S")
    path, n = os.path.join(base, stamp + " tv"), 2
    while os.path.exists(path):
        path, n = os.path.join(base, "{} tv ({})".format(stamp, n)), n + 1
    return path


def default_cache_dir() -> str:
    return os.path.join(_home() or PROJECT_DIR, "reports", ".cache")


def _local_timestamp() -> str:
    return datetime.datetime.now().astimezone().replace(microsecond=0).isoformat()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python3 -m plexfixer.tv",
                                description="Plex Fixer for TV shows: scan, apply, undo.")
    sub = p.add_subparsers(dest="command")
    s = sub.add_parser("scan", help="read a TV folder and write tv-plan.json (changes nothing)")
    s.add_argument("folder")
    s.add_argument("--out", help="report folder (default: <home>/reports/<date> tv)")
    s.add_argument("--json-progress", action="store_true")
    s.add_argument("--ffprobe")
    s.add_argument("--no-probe", action="store_true")
    s.add_argument("--keep", choices=("highest", "lowest", "smallest"), default="highest")
    s.add_argument("--online", action="store_true", help="look shows up on TVmaze (free)")
    s.add_argument("--no-episode-titles", action="store_true")
    s.add_argument("--no-quality-tags", action="store_true")
    s.add_argument("--id-tag", choices=("none", "tvdb"), default="none")
    s.add_argument("--target", choices=TARGETS, default="plex",
                   help="media server the names are made for (default: plex)")
    s.add_argument("--min-quality", type=int, default=480)
    s.add_argument("--workers", type=int, default=8)
    s.add_argument("--cache-dir")
    s.add_argument("--no-open", action="store_true", help="accepted for the app; nothing opens")
    a = sub.add_parser("apply", help="do what a TV plan says (preview without --yes)")
    a.add_argument("report")
    a.add_argument("--yes", action="store_true")
    a.add_argument("--exclude", help="JSON list of episode ids or src paths to leave alone")
    a.add_argument("--approve", help="JSON list of episode ids or src paths of 'review' items to do")
    a.add_argument("--json-progress", action="store_true")
    u = sub.add_parser("undo", help="put back everything a TV run moved (preview without --yes)")
    u.add_argument("run")
    u.add_argument("--yes", action="store_true")
    u.add_argument("--library", help="where the TV folder is now (if its drive came back under another path)")
    u.add_argument("--json-progress", action="store_true")
    return p


def run_scan(args: argparse.Namespace, ev: Events) -> int:
    folder = os.path.abspath(os.path.expanduser(args.folder))
    if not os.path.isdir(folder):
        raise UsageError("The TV folder was not found: {}".format(folder))
    out_dir = os.path.abspath(os.path.expanduser(args.out)) if args.out else default_out_dir()
    if apply_mod.is_inside(out_dir, folder):
        raise UsageError("The report folder would be inside the TV folder:\n  {}\nChoose another "
                         "place with --out.".format(out_dir))
    ffprobe = None
    if not args.no_probe:
        ffprobe = probe_mod.find_ffprobe(args.ffprobe)
        if not ffprobe:
            ev.error(EXIT_NO_FFPROBE, "ffprobe was not found, so the episodes cannot be checked. "
                     "Install ffmpeg (brew install ffmpeg) or choose --no-probe.")
            return EXIT_NO_FFPROBE
    settings = Settings(min_tier=int(args.min_quality), workers=max(1, int(args.workers)),
                        keep_policy=args.keep, quality_tags=not args.no_quality_tags,
                        library_type="tv")
    opts = plan_mod.TvOptions(keep_policy=args.keep, quality_tags=not args.no_quality_tags,
                              id_tag=args.id_tag, target=args.target,
                              episode_titles=not args.no_episode_titles,
                              online=bool(args.online), probe=ffprobe is not None)
    ev("phase", phase="scan", message="Reading the folders")
    fs = RealFS(folder)
    result = scan_mod.walk(fs, settings,
                           progress=lambda n: ev("progress", phase="scan", done=n, total=0,
                                                 message="Reading the folders"))
    result.root = folder
    scan_mod.find_episodes(result, fs)
    if ffprobe:
        ev("phase", phase="probe", message="Checking video files")
        cache_dir = os.path.abspath(args.cache_dir) if args.cache_dir else default_cache_dir()
        cache = None
        if not apply_mod.is_inside(cache_dir, folder):
            try:
                os.makedirs(cache_dir, exist_ok=True)
                cache = probe_mod.ProbeCache(os.path.join(cache_dir, "probe_cache.json"))
            except OSError:
                cache = None
        fs = RealFS(folder)
        jobs = [(fs.abspath(ep.id), ep.file.size, ep.file.mtime) for ep in result.episodes]
        results = probe_mod.probe_many(
            jobs, ffprobe, workers=settings.workers, timeout_s=settings.probe_timeout_s, cache=cache,
            progress=lambda d, t: ev("progress", phase="probe", done=d, total=t,
                                     message="Checking video files"))
        for ep, job in zip(result.episodes, jobs):
            ep.probe = results.get(job[0])
    tvmaze = None
    if args.online:
        ev("phase", phase="online", message="Looking shows up on TVmaze")
        try:
            from .. import keyless  # optional, written by another part of the team
            tvmaze = keyless.TvMaze(cache_dir=os.path.join(
                os.path.abspath(args.cache_dir) if args.cache_dir else default_cache_dir(),
                "tvmaze"))
        except Exception as exc:  # ImportError or a broken module: carry on without it
            ev.log("warning", "The free online lookup is not available ({}).".format(exc))
            tvmaze = None
    ev("phase", phase="plan", message="Working out the new names")
    holding = apply_mod.holding_dir_for(folder)
    plan = plan_mod.build_plan(result, settings, opts, holding, _local_timestamp(),
                               tvmaze=tvmaze, log=ev.log)
    if tvmaze is not None:
        for err in list(getattr(tvmaze, "errors", None) or [])[:5]:
            ev.log("warning", "TVmaze: {}".format(err))
    ev("phase", phase="report", message="Writing the plan")
    os.makedirs(out_dir, exist_ok=True)
    plan_path = os.path.join(out_dir, apply_mod.PLAN_NAME)
    tmp = plan_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(plan, fh, indent=1, ensure_ascii=False)
    os.replace(tmp, plan_path)
    s = plan["summary"]
    ev.say("Found {} shows, {} episodes. {} to rename or move, {} to the holding folder, "
           "{} need a look.".format(s["shows"], s["episodes"], s["moves"], s["to_holding"],
                                    s["review"]))
    ev.say("Plan: {}".format(plan_path))
    ev.done(EXIT_OK, report_dir=out_dir, plan=plan_path, report=None, summary=s)
    return EXIT_OK


def run_apply(args: argparse.Namespace, ev: Events) -> int:
    exclude = apply_mod.load_id_list(args.exclude, "exclude")
    approve = apply_mod.load_id_list(args.approve, "approve")
    details = apply_mod.apply_plan(args.report, yes=bool(args.yes), exclude=exclude,
                                   approve=approve, emit=ev, say=ev.say)
    interrupted = details.pop("_interrupted", False)
    code = EXIT_INTERRUPTED if interrupted else EXIT_OK
    ev.done(code, **details)
    return code


def run_undo(args: argparse.Namespace, ev: Events) -> int:
    details = apply_mod.undo_run(args.run, yes=bool(args.yes), emit=ev, say=ev.say,
                                 library=getattr(args, "library", None))
    ev.done(EXIT_OK, **details)
    return EXIT_OK


def main(argv: Optional[Sequence[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    json_mode = "--json-progress" in argv
    command = next((a for a in argv if a in ("scan", "apply", "undo")), "tv")
    ev = Events(json_mode, command)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = int(exc.code or 0)
        if code:
            ev.error(EXIT_USAGE, "The command line was not understood (see the message above).")
            return EXIT_USAGE
        return EXIT_OK
    if not args.command:
        parser.print_help(sys.stderr)
        ev.error(EXIT_USAGE, "Choose a command: scan, apply or undo.")
        return EXIT_USAGE
    runner = {"scan": run_scan, "apply": run_apply, "undo": run_undo}[args.command]
    # SIGTERM (the app's Stop) does what Ctrl-C does, and kills any ffprobe still running;
    # during a scan (which changes nothing) a second SIGTERM ends the process at once.
    restore = probe_mod.install_stop_signals(hard_stop_on_second=args.command == "scan",
                                             exit_code=EXIT_INTERRUPTED)
    try:
        return runner(args, ev)
    except UsageError as exc:
        ev.error(EXIT_USAGE, str(exc))
        return EXIT_USAGE
    except apply_mod.TvApplyError as exc:
        ev.error(EXIT_USAGE, str(exc))
        return EXIT_USAGE
    except KeyboardInterrupt:
        ev.error(EXIT_INTERRUPTED, "Stopped (Ctrl-C).")
        return EXIT_INTERRUPTED
    except Exception as exc:  # noqa: BLE001 - one plain message, details on stderr
        traceback.print_exc(file=sys.stderr)
        ev.error(EXIT_ERROR, "Something unexpected went wrong: {}: {}".format(
            type(exc).__name__, exc))
        return EXIT_ERROR
    finally:
        restore()
