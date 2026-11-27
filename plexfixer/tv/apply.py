"""Apply / undo a tv-plan.json. The only part of plexfixer.tv that changes the TV folder.

Same safety rules as the movie engine (plexfixer/apply.py):
- nothing is deleted: removed things are renamed into
  <parent of the TV folder>/_Plex Fixer Holding/<YYYY-MM-DD_HH-MM-SS> tv/
  (inside the TV folder only when it is the top of a drive; the scan skips that name);
- only os.rename on one drive, never over an existing file;
- every file is checked against the plan (size and date) right before it moves,
  and a removed copy moves only while the kept copy is still there;
- the undo list (plex-fixer-tv-undo.jsonl in the run folder) gets an "intent"
  line BEFORE each change and a "move" line after it, so undo works even after
  a crash; folders made and removed are on the list too;
- 20 failures in a row stop the run; Ctrl-C stops between two moves;
- undo walks the list backwards, never overwrites, notes what it put back
  ("undone"), so running it twice is safe.
"""
from __future__ import annotations

import datetime
import json
import os
import signal
import sys
import threading
import unicodedata
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from .. import names
from ..models import Kind

JOURNAL_NAME = "plex-fixer-tv-undo.jsonl"
RESULT_NAME = "tv-apply-result.json"
UNDO_RESULT_NAME = "tv-undo-result.json"
PLAN_NAME = "tv-plan.json"
README_NAME = "READ ME - Plex Fixer holding folder.txt"
JOURNAL_VERSION = 1
MTIME_TOLERANCE_S = 2.0
MAX_FAILS_IN_A_ROW = 20
CLUTTER_DIR = "_folder clutter"          # .DS_Store etc. from folders that were removed
PREVIEW_CAP = 5000
HOLDING_DIRNAME = "_Plex Fixer Holding"


class TvApplyError(Exception):
    """A problem that stops the run before (more) anything is changed."""


Emit = Callable[..., None]


def _noop(*_a, **_k) -> None:
    return None


# ---------------------------------------------------------------------------
# helpers (copied from the movie engine's rules; that module is not imported)
# ---------------------------------------------------------------------------

def _fold(path: str) -> str:
    real = os.path.realpath(path)
    if sys.platform in ("darwin", "win32"):
        real = unicodedata.normalize("NFC", real).casefold()
    return os.path.normcase(real)


def is_inside(path: str, folder: str) -> bool:
    p, f = _fold(path), _fold(folder)
    return p == f or p.startswith(f.rstrip(os.sep) + os.sep)


def safe_join(root: str, relpath: str) -> str:
    if not relpath or relpath.startswith(("/", "\\")):
        raise ValueError("not a relative path: {!r}".format(relpath))
    parts = relpath.split("/")
    for part in parts:
        if part in ("", ".", "..") or "\\" in part or ":" in part or "\x00" in part:
            raise ValueError("unsafe path: {!r}".format(relpath))
    return os.path.join(root, *parts)


def holding_dir_for(library: str) -> str:
    """<parent>/_Plex Fixer Holding, or inside the library when it is the top of a drive."""
    library = os.path.abspath(library)
    parent = os.path.dirname(library.rstrip(os.sep) or library)
    if not parent or parent == library or os.path.ismount(library):
        return os.path.join(library, HOLDING_DIRNAME)
    return os.path.join(parent, HOLDING_DIRNAME)


def human_size(n: int) -> str:
    if n >= 1_000_000_000:
        return "{:.1f} GB".format(n / 1e9)
    return "{:.0f} MB".format(n / 1e6)


def _write_line(fh, record: Dict[str, Any]) -> None:
    try:
        fh.write(json.dumps(record, ensure_ascii=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    except OSError as exc:
        raise TvApplyError("The undo list could not be written ({}). Stopped so that every "
                           "change stays on the list.".format(exc.strerror or exc))


class _StopFlag:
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


def _is_system(name: str) -> bool:
    return names.classify_file(name, 0)[0] == Kind.SYSTEM


def _stamp(now: Optional[datetime.datetime] = None) -> str:
    return (now or datetime.datetime.now()).strftime("%Y-%m-%d_%H-%M-%S")


def make_run_dir(holding: str, now: Optional[datetime.datetime] = None) -> str:
    base = os.path.join(holding, _stamp(now) + " tv")
    path, n = base, 2
    while os.path.exists(path):
        path, n = "{} ({})".format(base, n), n + 1
    return path


def _holding_readme(holding: str) -> None:
    path = os.path.join(holding, README_NAME)
    if os.path.exists(path):
        return
    text = ("This folder was made by Plex Fixer.\n\n"
            "It holds duplicate copies, junk and sample files that were moved out of your\n"
            "library. Nothing was deleted. Each run has its own dated folder with an undo list.\n"
            "TV runs end in \" tv\" and their undo list is " + JOURNAL_NAME + ".\n\n"
            "1. Check that your shows still play in Plex.\n"
            "2. To put everything from a run back, use Undo in the Plex Fixer app.\n"
            "3. When you are happy, delete the run folder yourself to free the space.\n")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    except OSError:
        pass


def _plexignore(holding: str) -> None:
    """A holding folder inside the library (drive root) gets ".plexignore" = "*" so Plex
    does not show the held episodes."""
    path = os.path.join(holding, ".plexignore")
    if os.path.exists(path):
        return
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("*\n")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# loading and choosing
# ---------------------------------------------------------------------------

def find_plan(report: str) -> str:
    path = os.path.join(report, PLAN_NAME) if os.path.isdir(report) else report
    if not os.path.isfile(path):
        raise TvApplyError("No {} was found at: {}\nGive the report folder that the TV scan "
                           "made.".format(PLAN_NAME, report))
    return path


def load_plan(report: str) -> Tuple[str, Dict[str, Any]]:
    path = find_plan(report)
    try:
        with open(path, encoding="utf-8") as fh:
            plan = json.load(fh)
    except (OSError, ValueError) as exc:
        raise TvApplyError("The TV plan could not be read: {} ({})".format(path, exc))
    if not isinstance(plan, dict) or plan.get("kind") != "tv-plan" or "operations" not in plan:
        raise TvApplyError("This file is not a Plex Fixer TV plan: {}".format(path))
    return path, plan


def load_id_list(path: Optional[str], what: str) -> Set[str]:
    """A JSON list of strings (episode ids or src paths); TvApplyError when it is not."""
    if not path:
        return set()
    try:
        with open(path, encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise TvApplyError("The {} list could not be read: {} ({})".format(what, path, exc))
    if not isinstance(data, list) or not all(isinstance(x, str) for x in data):
        raise TvApplyError("The {} list must be a JSON list of texts: {}".format(what, path))
    return set(data)


def check_locations(plan: Dict[str, Any], holding: str) -> str:
    library = os.path.abspath(str(plan.get("root") or ""))
    if not library or not os.path.isdir(library):
        raise TvApplyError("The TV folder is not available: {}\nIs the drive connected?"
                           .format(library))
    if is_inside(library, holding):
        raise TvApplyError("The TV folder is inside the holding folder: {}".format(holding))
    if is_inside(holding, library) and _fold(holding) != _fold(holding_dir_for(library)):
        raise TvApplyError("The holding folder would be inside the TV folder: {}".format(holding))
    parent = holding
    while not os.path.exists(parent):
        nxt = os.path.dirname(parent)
        if nxt == parent:
            raise TvApplyError("The holding folder's drive was not found: {}".format(holding))
        parent = nxt
    if os.stat(parent).st_dev != os.stat(library).st_dev:
        raise TvApplyError("The holding folder is on a different drive than the TV folder:\n  {}\n"
                           "Plex Fixer only moves within one drive.".format(holding))
    return library


def select_ops(plan: Dict[str, Any], exclude: Set[str], approve: Set[str]
               ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """(ops to run in order: holding, moves, folder removal; ops left out with why)."""
    chosen: List[Dict[str, Any]] = []
    left: List[Dict[str, Any]] = []
    for op in plan.get("operations") or []:
        kind = op.get("op")
        if kind == "mkdir":
            continue            # folders are made only when a file needs them
        ids = {str(op.get("unit_id") or ""), str(op.get("src") or "")}
        if ids & exclude:
            left.append(dict(op, why="excluded"))
            continue
        if op.get("status") == "review" and not (ids & approve):
            left.append(dict(op, why="needs a look first (not approved)"))
            continue
        chosen.append(op)
    def rank(o: Dict[str, Any]) -> Tuple[int, int]:
        if o.get("op") == "to_holding":
            return 0, 0
        if o.get("op") == "move" and o.get("kind") == "dir":
            return 3, -str(o.get("src") or "").count("/")     # letter-case fixes, deepest first
        if o.get("op") == "move":
            return 1, 0
        if o.get("op") == "rmdir_if_empty":
            return 2, -str(o.get("src") or "").count("/")
        return 9, 0
    chosen.sort(key=rank)          # stable: the plan's order inside each group
    return chosen, left


def _preview_item(op: Dict[str, Any]) -> Dict[str, Any]:
    return {"src": op.get("src"), "dst": op.get("dst"), "reason": op.get("reason"),
            "category": op.get("category"), "size_bytes": int(op.get("size_bytes") or 0)}


def _check_file(path: str, op: Dict[str, Any]) -> Optional[str]:
    try:
        st = os.stat(path, follow_symlinks=False)
    except OSError:
        return "it is not there any more"
    if not os.path.isfile(path) or os.path.islink(path):
        return "it is not a plain file"
    if int(op.get("size_bytes") or 0) != int(st.st_size):
        return "it changed since the scan (size)"
    mtime = op.get("mtime")
    if mtime and abs(float(mtime) - st.st_mtime) > MTIME_TOLERANCE_S:
        return "it changed since the scan (date)"
    return None


def _check_dir(path: str, op: Dict[str, Any]) -> Optional[str]:
    """Why a folder letter-case fix must not run, or None."""
    if not os.path.isdir(path) or os.path.islink(path):
        return "the folder is not there any more"
    if unicodedata.normalize("NFC", str(op.get("src") or "")).casefold() != \
            unicodedata.normalize("NFC", str(op.get("dst") or "")).casefold():
        return "only a change of letter case is done for folders"
    return None


def _temp_name(path: str) -> str:
    base = path.rstrip(os.sep) + ".plexfixer-case"
    tmp, n = base, 2
    while os.path.lexists(tmp):
        tmp, n = "{}-{}".format(base, n), n + 1
    return tmp


def _same_file(a: str, b: str) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


# ---------------------------------------------------------------------------
# apply
# ---------------------------------------------------------------------------

def apply_plan(report: str, yes: bool = False, exclude: Optional[Set[str]] = None,
               approve: Optional[Set[str]] = None, emit: Emit = _noop,
               say: Callable[[str], None] = print,
               now: Optional[datetime.datetime] = None) -> Dict[str, Any]:
    """Run (or, without yes, preview) a TV plan. Returns the details for the done event."""
    plan_path, plan = load_plan(report)
    report_dir = os.path.dirname(os.path.abspath(plan_path))
    holding = os.path.abspath(str(plan.get("holding_dir") or ""))
    library = check_locations(plan, holding)
    ops, left = select_ops(plan, exclude or set(), approve or set())
    keepers = _keeper_index(plan)
    emit("phase", phase="apply", message="Checking the files against the plan")
    ready: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    for op in ops:
        if op["op"] == "rmdir_if_empty":
            ready.append(op)
            continue
        try:
            src = safe_join(library, op["src"])
        except (ValueError, TypeError):
            skipped.append({"src": op.get("src"), "reason": "not a safe path"})
            continue
        problem = _check_dir(src, op) if op.get("kind") == "dir" else _check_file(src, op)
        if problem:
            skipped.append({"src": op["src"], "reason": problem})
            continue
        ready.append(op)
    file_ops = [o for o in ready if o["op"] != "rmdir_if_empty"]
    held = [o for o in file_ops if o["op"] == "to_holding"]
    moved = [o for o in file_ops if o["op"] == "move"]
    say("TV clean-up of {}".format(library))
    say("  {} files renamed or moved into Plex's layout".format(len(moved)))
    say("  {} files to the holding folder ({})".format(
        len(held), human_size(sum(int(o.get("size_bytes") or 0) for o in held))))
    if left:
        say("  {} left out (excluded or waiting for a look)".format(len(left)))
    if skipped:
        say("  {} changed since the scan, left alone".format(len(skipped)))
    details: Dict[str, Any] = {"report_dir": report_dir, "plan": plan_path,
                               "holding_dir": holding, "preview": not yes, "run_dir": None,
                               "journal": None, "result": None}
    if not yes:
        say("This was a preview. Nothing was changed. Run again with --yes to do it.")
        details["preview_items"] = [_preview_item(o) for o in file_ops][:PREVIEW_CAP]
        details["preview_total"] = len(file_ops)
        details["summary"] = {"moves": len(moved), "to_holding": len(held),
                              "left_out": len(left), "skipped": len(skipped)}
        return details
    run_dir = make_run_dir(holding, now)
    os.makedirs(run_dir)
    _holding_readme(holding)
    if is_inside(holding, library):
        _plexignore(holding)
    journal = os.path.join(run_dir, JOURNAL_NAME)
    header = {"type": "header", "version": JOURNAL_VERSION, "kind": "tv", "library": library,
              "holding": holding, "run_dir": run_dir, "plan": plan_path,
              "created_at": (now or datetime.datetime.now()).isoformat(timespec="seconds")}
    done: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []
    fails_in_a_row = 0
    stopped = None
    counter = [0]
    moved_to: Dict[str, str] = {}

    with open(journal, "w", encoding="utf-8") as fh, _StopFlag() as stop:
        _write_line(fh, header)

        def record(rec: Dict[str, Any]) -> Dict[str, Any]:
            counter[0] += 1
            rec = dict(rec, i=counter[0])
            _write_line(fh, dict(rec, type="intent"))
            return rec

        def ensure_dirs(folder: str, inside: str, journaled: bool) -> None:
            """Make folder (and parents) below `inside`, writing each new one to the list."""
            missing = []
            cur = folder
            while not os.path.isdir(cur) and is_inside(cur, inside) and _fold(cur) != _fold(inside):
                missing.append(cur)
                cur = os.path.dirname(cur)
            for d in reversed(missing):
                if not journaled:
                    os.makedirs(d, exist_ok=True)
                    continue
                rel = os.path.relpath(d, library).replace(os.sep, "/")
                rec = record({"action": "mkdir", "kind": "dir", "rel": rel, "dst": d, "size": 0,
                              "category": "organize"})
                os.mkdir(d)
                _write_line(fh, dict(rec, type="move"))

        total = len(ready)
        for n, op in enumerate(ready, 1):
            if stop.requested:
                stopped = "interrupted"
                break
            if fails_in_a_row >= MAX_FAILS_IN_A_ROW:
                stopped = "{} problems in a row".format(MAX_FAILS_IN_A_ROW)
                break
            emit("progress", phase="apply", done=n - 1, total=total, message="Moving files")
            kind = op["op"]
            try:
                if kind == "rmdir_if_empty":
                    _remove_if_empty(library, run_dir, op, record, fh)
                    continue
                src = safe_join(library, op["src"])
                if op.get("kind") == "dir":
                    dst = safe_join(library, op["dst"])
                    problem = _check_dir(src, op)
                    if problem is None and os.path.lexists(dst) and not _same_file(src, dst):
                        problem = "another folder with that name is already there"
                    if problem is not None:
                        failed.append({"src": op["src"], "reason": problem})
                        fails_in_a_row += 1
                        continue
                    tmp = _temp_name(src)
                    rec = record({"action": "rename_dir", "kind": "dir", "rel": op["src"],
                                  "src": src, "dst": dst, "tmp": tmp, "dst_rel": op["dst"],
                                  "size": 0, "category": op.get("category"),
                                  "reason": op.get("reason", "")})
                    try:
                        os.rename(src, tmp)
                        os.rename(tmp, dst)
                    except OSError as exc:
                        if os.path.lexists(tmp) and not os.path.lexists(dst):
                            try:
                                os.rename(tmp, src)
                            except OSError:
                                pass
                        if os.path.isdir(dst) and not os.path.lexists(tmp) and \
                                os.path.basename(_real_name(dst)) == os.path.basename(dst):
                            _write_line(fh, dict(rec, type="move", note="confirmed after an error"))
                        else:
                            if not os.path.lexists(tmp):
                                _write_line(fh, {"type": "abandoned", "i": rec["i"]})
                            failed.append({"src": op["src"], "reason": "could not rename the folder "
                                           "({})".format(exc.strerror or exc)})
                            fails_in_a_row += 1
                            continue
                    else:
                        _write_line(fh, dict(rec, type="move"))
                    done.append(rec)
                    fails_in_a_row = 0
                    continue
                problem = _check_file(src, op)
                if problem is None and kind == "to_holding" and op.get("category") == "duplicate":
                    problem = _keeper_problem(library, op, keepers, moved_to, plan)
                if kind == "to_holding":
                    dst = safe_join(run_dir, op["dst"])
                    if problem is None and os.path.lexists(dst):
                        problem = "the holding folder already has it"
                else:
                    dst = safe_join(library, op["dst"])
                    if problem is None and os.path.lexists(dst) and not _same_file(src, dst):
                        problem = "something with the new name is already there"
                if problem is not None:
                    failed.append({"src": op["src"], "reason": problem})
                    fails_in_a_row += 1
                    continue
                if kind == "to_holding":
                    ensure_dirs(os.path.dirname(dst), run_dir, journaled=False)
                else:
                    ensure_dirs(os.path.dirname(dst), library, journaled=True)
                rec = record({"action": "hold" if kind == "to_holding" else "move", "kind": "file",
                              "rel": op["src"], "src": src, "dst": dst,
                              "dst_rel": op["dst"], "hold_rel": op["dst"] if kind == "to_holding" else "",
                              "size": int(op.get("size_bytes") or 0),
                              "category": op.get("category"), "reason": op.get("reason", ""),
                              "unit_id": op.get("unit_id")})
                try:
                    os.rename(src, dst)
                except OSError as exc:
                    if os.path.lexists(dst) and not os.path.lexists(src):
                        _write_line(fh, dict(rec, type="move", note="confirmed after an error"))
                    else:
                        _write_line(fh, {"type": "abandoned", "i": rec["i"]})
                        failed.append({"src": op["src"], "reason": "could not move it ({})".format(
                            exc.strerror or exc)})
                        fails_in_a_row += 1
                        continue
                else:
                    _write_line(fh, dict(rec, type="move"))
                moved_to[op["src"]] = op["dst"] if kind == "move" else ""
                done.append(rec)
                fails_in_a_row = 0
            except TvApplyError:
                raise
            except (OSError, ValueError) as exc:
                failed.append({"src": op.get("src"), "reason": "could not do it ({})".format(
                    getattr(exc, "strerror", None) or exc)})
                fails_in_a_row += 1
        emit("progress", phase="apply", done=total, total=total, message="Moving files")
    holds = [r for r in done if r.get("action") == "hold"]
    renames = [r for r in done if r.get("action") == "move"]
    result = {"kind": "tv-apply-result", "library": library, "run_dir": run_dir,
              "journal": journal, "plan": plan_path,
              "moved": len(renames), "to_holding": len(holds),
              "bytes_to_holding": sum(int(r.get("size") or 0) for r in holds),
              "failed": failed, "skipped": skipped,
              "left_out": [{"src": o.get("src"), "reason": o.get("why")} for o in left],
              "stopped": stopped, "interrupted": stopped == "interrupted",
              "finished_at": datetime.datetime.now().isoformat(timespec="seconds")}
    result_path = os.path.join(report_dir, RESULT_NAME)
    try:
        with open(result_path, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
    except OSError:
        result_path = None
    say("Done: {} renamed or moved, {} to the holding folder, {} problems.".format(
        len(renames), len(holds), len(failed)))
    say("Undo list: {}".format(journal))
    details.update(run_dir=run_dir, journal=journal, result=result_path,
                   summary={"moves": len(renames), "to_holding": len(holds),
                            "failed": len(failed), "skipped": len(skipped),
                            "left_out": len(left), "stopped": stopped})
    details["_interrupted"] = stopped == "interrupted"
    return details


def _real_name(path: str) -> str:
    """The folder's name as the disk spells it (case-insensitive disks keep the stored case)."""
    parent, name = os.path.split(path.rstrip(os.sep))
    try:
        for entry in os.listdir(parent):
            if unicodedata.normalize("NFC", entry).casefold() == \
                    unicodedata.normalize("NFC", name).casefold():
                return os.path.join(parent, entry)
    except OSError:
        pass
    return path


def _keeper_index(plan: Dict[str, Any]) -> Dict[str, Tuple[str, Optional[str], int]]:
    """{removed copy id: (keeper id, keeper's target, keeper size)}."""
    rows: Dict[str, Dict[str, Any]] = {}
    for show in plan.get("shows") or []:
        for season in show.get("seasons") or []:
            for ep in season.get("episodes") or []:
                rows[ep.get("id")] = ep
    out: Dict[str, Tuple[str, Optional[str], int]] = {}
    for group in plan.get("duplicates") or []:
        keeper = group.get("keeper_id")
        krow = rows.get(keeper) or {}
        for m in group.get("members") or []:
            if m.get("id") != keeper:
                out[m.get("id")] = (keeper, krow.get("target"), int(krow.get("size_bytes") or 0))
    return out


def _keeper_problem(library: str, op: Dict[str, Any], keepers, moved_to, plan) -> Optional[str]:
    info = keepers.get(op.get("unit_id"))
    if info is None:
        return None
    keeper, target, size = info
    for rel in (moved_to.get(keeper) or None, keeper, target):
        if not rel:
            continue
        try:
            path = safe_join(library, rel)
        except ValueError:
            continue
        if os.path.isfile(path) and (not size or os.path.getsize(path) == size):
            return None
    return "the copy being kept is not there (or changed), so this copy stays"


def _remove_if_empty(library: str, run_dir: str, op: Dict[str, Any], record, fh) -> None:
    path = safe_join(library, op["src"])
    if not os.path.isdir(path) or os.path.islink(path):
        return
    try:
        entries = os.listdir(path)
    except OSError:
        return
    if any(not _is_system(e) or os.path.isdir(os.path.join(path, e)) for e in entries):
        return                      # something real is still in there: leave the folder
    for e in sorted(entries):
        src = os.path.join(path, e)
        rel = op["src"] + "/" + e
        dst = safe_join(os.path.join(run_dir, CLUTTER_DIR), rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.lexists(dst):
            return
        size = os.path.getsize(src)
        rec = record({"action": "hold", "kind": "file", "rel": rel, "src": src, "dst": dst,
                      "dst_rel": CLUTTER_DIR + "/" + rel, "hold_rel": CLUTTER_DIR + "/" + rel,
                      "size": size, "category": "cleanup", "reason": "system file in an emptied folder"})
        os.rename(src, dst)
        _write_line(fh, dict(rec, type="move"))
    rec = record({"action": "rmdir", "kind": "dir", "rel": op["src"], "src": path, "size": 0,
                  "category": "cleanup", "reason": op.get("reason", "")})
    try:
        os.rmdir(path)
    except OSError:
        _write_line(fh, {"type": "abandoned", "i": rec["i"]})
        return
    _write_line(fh, dict(rec, type="move"))


# ---------------------------------------------------------------------------
# undo
# ---------------------------------------------------------------------------

def find_journal(run: str) -> str:
    path = os.path.join(run, JOURNAL_NAME) if os.path.isdir(run) else run
    if not os.path.isfile(path):
        raise TvApplyError("No TV undo list ({}) was found at: {}".format(JOURNAL_NAME, run))
    return path


def read_journal(path: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]], Set[int]]:
    """(header, changes that happened or may have happened (in order), entries already undone)."""
    header: Dict[str, Any] = {}
    intents: Dict[int, Dict[str, Any]] = {}
    finished: Set[int] = set()
    abandoned: Set[int] = set()
    undone: Set[int] = set()
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue            # a line cut short by a crash
            t = rec.get("type")
            if t == "header":
                header = rec
            elif t == "intent":
                intents[int(rec["i"])] = rec
            elif t == "move":
                intents.setdefault(int(rec["i"]), rec)
                finished.add(int(rec["i"]))
            elif t == "abandoned":
                abandoned.add(int(rec["i"]))
            elif t == "undone":
                undone.add(int(rec["i"]))
    if header.get("kind") != "tv":
        raise TvApplyError("This is not a Plex Fixer TV undo list: {}".format(path))
    changes = [intents[i] for i in sorted(intents) if i not in abandoned]
    return header, changes, undone


def undo_run(run: str, yes: bool = False, emit: Emit = _noop,
             say: Callable[[str], None] = print) -> Dict[str, Any]:
    journal = find_journal(run)
    run_dir = os.path.dirname(os.path.abspath(journal))
    header, changes, undone = read_journal(journal)
    library = str(header.get("library") or "")
    if not os.path.isdir(library):
        raise TvApplyError("The TV folder is not available: {}\nIs the drive connected?"
                           .format(library))
    todo = [c for c in reversed(changes) if int(c["i"]) not in undone]
    items = []
    for c in todo:
        if c.get("action") in ("move", "hold"):
            items.append({"src": c.get("dst_rel"), "dst": c.get("rel"),
                          "reason": "put back", "category": c.get("category"),
                          "size_bytes": int(c.get("size") or 0)})
    details: Dict[str, Any] = {"run_dir": run_dir, "journal": journal, "preview": not yes,
                               "library": library}
    say("Undo of {}: {} files to put back.".format(run_dir, len(items)))
    if not yes:
        say("This was a preview. Nothing was changed. Run again with --yes to do it.")
        details["preview_items"] = items[:PREVIEW_CAP]
        details["preview_total"] = len(items)
        return details
    restored, problems, already = 0, [], 0
    emit("phase", phase="undo", message="Putting files back")
    with open(journal, "a", encoding="utf-8") as fh:
        total = len(todo)
        for n, c in enumerate(todo, 1):
            emit("progress", phase="undo", done=n - 1, total=total, message="Putting files back")
            action = c.get("action")
            i = int(c["i"])
            try:
                if action in ("move", "hold"):
                    src, dst = c.get("src"), c.get("dst")
                    here = os.path.lexists(dst)
                    there = os.path.lexists(src)
                    if here and there and not _same_file(src, dst):
                        problems.append({"src": c.get("rel"), "reason": "something else is at "
                                         "the original place now; left both alone"})
                        continue
                    if not here:
                        if there:
                            already += 1
                            _write_line(fh, {"type": "undone", "i": i, "note": "already back"})
                        else:
                            problems.append({"src": c.get("rel"), "reason": "it is in neither "
                                             "place any more"})
                        continue
                    os.makedirs(os.path.dirname(src), exist_ok=True)
                    os.rename(dst, src)
                    restored += 1
                    _write_line(fh, {"type": "undone", "i": i})
                elif action == "rename_dir":
                    src, dst, tmp = c.get("src"), c.get("dst"), c.get("tmp")
                    if tmp and os.path.isdir(tmp) and not os.path.lexists(src):
                        os.rename(tmp, src)          # the run stopped between the two renames
                    elif os.path.isdir(dst):
                        if os.path.basename(_real_name(dst)) == os.path.basename(src):
                            already += 1             # already spelled the old way
                        else:
                            if os.path.lexists(src) and not _same_file(src, dst):
                                problems.append({"src": c.get("rel"), "reason": "another folder "
                                                 "has the old name now; left both alone"})
                                continue
                            tmp2 = _temp_name(dst)
                            os.rename(dst, tmp2)
                            os.rename(tmp2, src)
                            restored += 1
                    else:
                        problems.append({"src": c.get("rel"), "reason": "the folder is not there "
                                         "any more"})
                        continue
                    _write_line(fh, {"type": "undone", "i": i})
                elif action == "mkdir":
                    d = c.get("dst")
                    if os.path.isdir(d):
                        entries = os.listdir(d)
                        if entries and all(_is_system(e) for e in entries):
                            for e in entries:
                                tgt = os.path.join(run_dir, CLUTTER_DIR, "_after undo",
                                                   c.get("rel", ""), e)
                                os.makedirs(os.path.dirname(tgt), exist_ok=True)
                                if not os.path.lexists(tgt):
                                    os.rename(os.path.join(d, e), tgt)
                        try:
                            os.rmdir(d)
                        except OSError:
                            problems.append({"src": c.get("rel"), "reason": "a folder Plex Fixer "
                                             "made is not empty, so it stays"})
                            continue
                    _write_line(fh, {"type": "undone", "i": i})
                elif action == "rmdir":
                    d = c.get("src")
                    os.makedirs(d, exist_ok=True)
                    _write_line(fh, {"type": "undone", "i": i})
            except OSError as exc:
                problems.append({"src": c.get("rel"), "reason": "could not put it back ({})".format(
                    exc.strerror or exc)})
        emit("progress", phase="undo", done=total, total=total, message="Putting files back")
    result = {"kind": "tv-undo-result", "run_dir": run_dir, "journal": journal,
              "restored": restored, "already_back": already, "problems": problems,
              "finished_at": datetime.datetime.now().isoformat(timespec="seconds")}
    try:
        with open(os.path.join(run_dir, UNDO_RESULT_NAME), "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
    except OSError:
        pass
    say("Put back {} files ({} were already back), {} problems.".format(
        restored, already, len(problems)))
    details.update(summary={"restored": restored, "already_back": already,
                            "problems": len(problems)}, problems=problems)
    return details
