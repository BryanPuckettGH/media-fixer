"""Stage 2 of applying a plan: give movie folders and files their tidy Plex names.

This is the second (and last) part of Plex Fixer that changes the movie folder.
It works like stage 1 (apply.py) and is just as careful:

- It works from a plan.json made by a fresh scan (after stage 1 has run).
- It only renames on the same drive. Nothing is copied, and nothing is ever
  deleted: spare artwork that the plan sends away goes to a dated
  "<stamp> tidy" folder inside the holding folder, like stage 1 (with the same
  location checks, and the same .plexignore should the holding folder ever be
  inside the movie folder).
- It never overwrites anything. Each movie is checked as a whole before any of
  its files is renamed: every file must be exactly as the scan saw it (same
  size and date), nothing may be at any of its new names, and its new folder
  must not already exist when the plan expected to make it, belong to a movie
  that keeps its name, or still be waiting to go to the holding folder. If any
  check fails the whole movie keeps its names, so a movie is never split.
  When the drive does not answer a check, the answer counts as "no".
  Where the drive supports it the rename itself refuses to replace a file.
- Movies whose identity is not certain keep their names: moves the plan marks
  "review", movies whose name has a different year from the one found, movies
  that need an online lookup, movies that still have a repeat copy to decide on,
  and any extra movies the caller lists.
- New folders are made only when a file moves into them. An old folder is
  removed only when it is empty afterwards (hidden system files such as
  .DS_Store go to the run folder first).
- The undo list is written BEFORE each batch of renames ("intent") and after
  it ("done", or "abandoned" only when the drive shows nothing happened), with
  paths relative to the movie folder, so `undo` can put everything back even
  after a crash, Ctrl-C or a dropped network reply. Undo checks the drive for
  every entry that is not certainly finished: it renames a file back only while
  it is at its new name with the same size and nothing is at its old name, it
  re-makes the removed folders and removes the new ones once they are empty.
  Undo notes each entry it dealt with, so running it again is harmless.
- Names with accents are looked up in both spellings (NFC and NFD): an SMB share from
  a Mac lists them decomposed and may then find them only that way.
- After 20 failures in a row (the drive stopped answering) it stops.
- Without --yes it only shows what it would do (a dry run).

Python 3.9+, standard library only.
"""
from __future__ import annotations

import ctypes
import datetime
import errno
import json
import os
import re
import stat
import sys
import types
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from .apply import (EXIT_ERROR, EXIT_INTERRUPTED, EXIT_OK, MTIME_TOLERANCE_S, SYSTEM_NAMES,
                    ApplyError, _StopFlag, _holding_readme, _now_stamp, build_index,
                    check_locations, command_line, load_plan, protect_holding,
                    safe_join_src)

# Plan paths name files that are already on disk; on a Mac ':' and '\\' are ordinary
# characters there (Finder's "Face/Off" is stored as "Face:Off"), so tidy and its undo
# use the lenient join, which still refuses '..', absolute paths and NUL.
safe_join = safe_join_src

TIDY_JOURNAL = "plex-fixer-tidy-undo.jsonl"
TIDY_RESULT = "tidy-result.json"
TIDY_VERSION = 1
# A rename that only changes capitals ("HEAT (1995).MKV" -> "Heat (1995).mkv") goes in two
# steps through "<name>.pf-tmp": a Mac drive treats both names as the same one.
TMP_SUFFIX = ".pf-tmp"
# The undo list calls the first step of such a file rename "move_tmp" (a "move" is one
# whole rename, which the history counts), a folder's steps "dirmove". Both steps of a
# pair carry "case_step" 1 and 2.
MOVE_TMP = "move_tmp"
SYSTEM_DIR = "_hidden system files"        # inside a run folder
UNDO_SYSTEM_DIR = "_hidden system files from undo"
BATCH = 40                                 # about this many renames per undo-list write
MAX_FAILS_IN_A_ROW = 20
MOVE_CATEGORIES = ("organize", "artwork")
_KEPT_AS = re.compile(r"kept as (.+?)\.?$")
_YEAR = re.compile(r"(?<!\d)(19[0-9]{2}|20[0-9]{2})(?!\d)")
NO_ANSWER = "the drive did not answer the check"


# ---------------------------------------------------------------------------
# Looking at the drive (three answers: there, not there, or no answer)
# ---------------------------------------------------------------------------

ABSENT, PRESENT, UNKNOWN = "absent", "present", "unknown"


def _variants(path: str) -> List[str]:
    """The ways a name can be spelled. An SMB share from a Mac lists accented names in
    decomposed form (NFD) and may then find them only that way, while plans spell new
    names in composed form (NFC): try the given spelling, then NFD, then NFC."""
    out = [path]
    for form in ("NFD", "NFC"):
        v = unicodedata.normalize(form, path)
        if v not in out:
            out.append(v)
    return out


def _lstat_state(path: str) -> Tuple[str, Optional[os.stat_result]]:
    try:
        return PRESENT, os.lstat(path)
    except OSError as exc:
        if exc.errno in (errno.ENOENT, errno.ENOTDIR):
            return ABSENT, None
        return UNKNOWN, None


def _probe(path: str) -> Tuple[str, Optional[os.stat_result]]:
    """PRESENT when any spelling of path is there, ABSENT when none is, else UNKNOWN."""
    unknown = False
    for v in _variants(path):
        state, st = _lstat_state(v)
        if state == PRESENT:
            return state, st
        unknown = unknown or state == UNKNOWN
    return (UNKNOWN, None) if unknown else (ABSENT, None)


def _existing(path: str) -> str:
    """The spelling of path that the drive finds (the given one if none does)."""
    for v in _variants(path):
        if _lstat_state(v)[0] == PRESENT:
            return v
    return path


def _creatable(path: str) -> str:
    """The spelling of a new path whose folder the drive finds (the given one if none)."""
    for v in _variants(path):
        if _lstat_state(os.path.dirname(v))[0] == PRESENT:
            return v
    return path


def _makedirs(path: str) -> None:
    """os.makedirs(exist_ok=True) that finds existing folders under any spelling."""
    if _kind(path, _probe_retry) == "dir":
        return
    parent = os.path.dirname(path)
    if parent and parent != path:
        _makedirs(parent)
    try:
        os.mkdir(_creatable(path))
    except FileExistsError:
        if _kind(path, _probe_retry) != "dir":
            raise


def _probe_retry(path: str) -> Tuple[str, Optional[os.stat_result]]:
    """_probe, asking once more when the drive did not answer (a brief network hiccup)."""
    state, st = _probe(path)
    if state == UNKNOWN:
        state, st = _probe(path)
    return state, st


# errno values that mean "the drive / network is in trouble", not "this one file is odd".
DRIVE_ERRNOS = {getattr(errno, n) for n in ("EIO", "ETIMEDOUT", "ENOTCONN", "ENETDOWN",
                                            "ENETUNREACH", "EHOSTDOWN", "EHOSTUNREACH",
                                            "ESTALE", "ECONNRESET", "ECONNABORTED", "EPIPE")
                if hasattr(errno, n)}


def _file(path: str, probe: Optional[Callable[[str], Tuple[str, Any]]] = None
          ) -> Optional[os.stat_result]:
    """The stat of a plain file at path, else None (also when the drive does not answer)."""
    state, st = (probe or _probe)(path)
    return st if state == PRESENT and st is not None and stat.S_ISREG(st.st_mode) else None


def _kind(path: str, probe: Optional[Callable[[str], Tuple[str, Any]]] = None) -> str:
    """"dir", "file", "other", ABSENT or UNKNOWN."""
    state, st = (probe or _probe)(path)
    if state != PRESENT or st is None:
        return state
    if stat.S_ISDIR(st.st_mode):
        return "dir"
    return "file" if stat.S_ISREG(st.st_mode) else "other"


def _norm(rel: str) -> str:
    """Compare names like the server does: ignore case and accent spelling."""
    return unicodedata.normalize("NFC", rel).casefold()


def _nfc(rel: str) -> str:
    return unicodedata.normalize("NFC", rel or "")


def _same_object(a: Optional[os.stat_result], b: Optional[os.stat_result]) -> bool:
    """True when two looks at the drive found the very same file or folder (like
    os.path.samefile): on a Mac drive that ignores case, "HEAT.MKV" finds "Heat.mkv"."""
    return (a is not None and b is not None and bool(a.st_ino)
            and (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino))


def _case_only(a: str, b: str) -> bool:
    """True when a and b differ, but only in letter case (and perhaps accent spelling)."""
    return _norm(a) == _norm(b) and _nfc(a) != _nfc(b)


def _moved_along(rel: str, old: str, new: str) -> str:
    """rel with its folder old (or a folder above) spelled as new ("a/x" -> "A/x")."""
    if not old or not (_norm(rel) == _norm(old) or _norm(rel).startswith(_norm(old) + "/")):
        return rel
    depth = len(old.split("/"))
    return "/".join(new.split("/") + rel.split("/")[depth:])


def _system_file(name: str) -> bool:
    return name.casefold() in SYSTEM_NAMES or name.startswith("._")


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
_EXCL: Optional[bool] = None if _renamex is not None else False   # None: not tried yet


def _rename(src: str, dst: str) -> None:
    """Rename src to dst; never over an existing dst (raises FileExistsError)."""
    global _EXCL
    src, dst = _existing(src), _creatable(dst)
    if _EXCL is not False and _renamex is not None:
        if _renamex(os.fsencode(src), os.fsencode(dst), RENAME_EXCL) == 0:
            _EXCL = True
            return
        err = ctypes.get_errno()
        if err == errno.EEXIST:
            raise FileExistsError(err, "something is already at the new name", dst)
        if err not in (errno.ENOTSUP, errno.EINVAL, errno.ENOSYS,
                       getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)):
            raise OSError(err, os.strerror(err), src)
        _EXCL = False       # this drive (an SMB share) cannot do it: check, then rename
    state, _ = _probe_retry(dst)
    if state == PRESENT:
        raise FileExistsError(errno.EEXIST, "something is already at the new name", dst)
    if state == UNKNOWN:
        raise OSError(errno.EIO, NO_ANSWER, dst)
    os.rename(src, dst)


# ---------------------------------------------------------------------------
# Which movies keep their names
# ---------------------------------------------------------------------------

def _years_in_name(unit_id: str) -> Set[int]:
    parts = unit_id.split("/")
    names = parts[-2:] if len(parts) > 1 else parts
    return {int(y) for name in names for y in _YEAR.findall(name)}


def tidy_skips(plan: Dict[str, Any], extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """unit id -> why that movie keeps its current names."""
    skips: Dict[str, str] = {}
    identities = plan.get("identities") or {}
    for uid in plan.get("needs_lookup") or []:
        skips[uid] = "it needs an online lookup first"
    for group in plan.get("groups") or []:
        if group.get("status") == "auto":
            continue
        for m in group.get("members") or []:
            skips.setdefault(m.get("unit_id"), "it still has a repeat copy to decide on")
    for op in plan.get("operations") or []:
        if op.get("op") == "move" and op.get("status") != "auto" and op.get("unit_id"):
            skips.setdefault(op["unit_id"], "Plex Fixer is not sure which movie this is")
    fixed = (plan.get("summary") or {}).get("fixes") or {}
    for uid, why in (fixed.get("leave_alone") or {}).items():
        skips.setdefault(uid, why)
    for uid, ident in identities.items():
        if (ident or {}).get("source") == "fix":
            continue                # checked by hand (fixes.json): the name is meant to change
        year = (ident or {}).get("year")
        found = _years_in_name(uid)
        if isinstance(year, int) and found and year not in found:
            skips.setdefault(uid, "its name says {} but the movie found is from {}".format(
                "/".join(str(y) for y in sorted(found)), year))
    for uid, why in (extra or {}).items():
        skips.setdefault(uid, why)
    skips.pop(None, None)
    return skips


# ---------------------------------------------------------------------------
# The steps
# ---------------------------------------------------------------------------

@dataclass
class Step:
    action: str               # "move" or "park"
    rel: str                  # movie-folder path of the file
    dst: str = ""             # move: new movie-folder path; park: path in the run folder
    size: int = 0
    unit: Optional[str] = None
    kept_as: str = ""         # park: only once the kept copy is there
    reason: str = ""          # the plan's reason (shown in the Mac app's preview)
    category: str = ""        # the plan's category ("organize", "artwork", "cleanup")


@dataclass
class Selection:
    units: List[Tuple[Optional[str], List[Step]]]   # movies to tidy, with their renames
    parks: List[Step]
    plan_rmdirs: List[Tuple[str, Optional[str]]]   # (folder, unit) the plan expects to empty
    skipped_units: Dict[str, str]                  # unit id -> why it keeps its names
    plan_mkdirs: Set[str]                          # _norm of folders the plan expects to make
    pending_holds: Dict[str, str]                  # _norm -> path still to go to holding
    unit_folders: Dict[str, str]                   # unit id -> its current folder
    targets: Dict[str, str]                        # unit id -> its new folder
    # unit id -> spare files of that movie that sit at one of its own new names; they go to
    # holding in the movie's own batch, just before its renames ("make way").
    make_way: Dict[Optional[str], List[Step]] = field(default_factory=dict)


def _parents(rel: str) -> List[str]:
    """Folders above rel, deepest first ("a/b/c" -> ["a/b", "a"])."""
    parts = rel.split("/")[:-1]
    return ["/".join(parts[:i]) for i in range(len(parts), 0, -1)]


def select_steps(plan: Dict[str, Any], skips: Dict[str, str],
                 limit: Optional[int] = None) -> Selection:
    """The renames, parks and folder removals to consider, in plan order."""
    ops = plan.get("operations") or []
    skipped: Dict[str, str] = {}
    by_unit: Dict[Optional[str], List[Step]] = {}
    order: List[Optional[str]] = []
    for op in ops:
        if op.get("op") != "move" or op.get("category") not in MOVE_CATEGORIES:
            continue
        uid = op.get("unit_id")
        if uid in skips:
            skipped[uid] = skips[uid]
            continue
        if op.get("status") != "auto" or not op.get("src") or not op.get("dst") or not uid:
            continue
        if unicodedata.normalize("NFC", op["src"]) == unicodedata.normalize("NFC", op["dst"]):
            continue            # only the accent spelling differs: the same name to the drive
        if uid not in by_unit:
            by_unit[uid] = []
            order.append(uid)
        by_unit[uid].append(Step("move", op["src"], op["dst"], int(op.get("size_bytes") or 0),
                                 uid, reason=op.get("reason") or "",
                                 category=op.get("category") or ""))
    if limit is not None:
        order = order[:limit]
    units = [(uid, by_unit[uid]) for uid in order]
    chosen = set(order)
    targets = {l.get("unit_id"): l.get("target_folder") or ""
               for l in plan.get("layout") or []}
    parks: List[Step] = []
    run_holds: Set[str] = set()
    for op in ops:
        if op.get("op") != "to_holding" or op.get("category") != "cleanup":
            continue
        uid = op.get("unit_id")
        if op.get("status") != "auto" or uid not in chosen:
            continue
        m = _KEPT_AS.search(op.get("reason") or "")
        parks.append(Step("park", op["src"], op["src"], int(op.get("size_bytes") or 0), uid,
                          kept_as=m.group(1).strip() if m else "", reason=op.get("reason") or "",
                          category=op.get("category") or "cleanup"))
        run_holds.add(op["src"])
    pending = {_norm(op["src"]): op["src"] for op in ops
               if op.get("op") == "to_holding" and op.get("src") and op["src"] not in run_holds
               and op.get("category") != "junk"}
    new_names = {uid: {_norm(s.dst) for s in steps} for uid, steps in units}
    make_way: Dict[Optional[str], List[Step]] = {}
    later: List[Step] = []
    for park in parks:
        if _norm(park.rel) in new_names.get(park.unit, set()):
            make_way.setdefault(park.unit, []).append(park)
        else:
            later.append(park)
    parks = later
    plan_rmdirs = [(op["src"], op.get("unit_id")) for op in ops
                   if op.get("op") == "rmdir_if_empty" and op.get("src")]
    plan_mkdirs = {_norm(op["dst"]) for op in ops if op.get("op") == "mkdir" and op.get("dst")}
    folders = {u.get("id"): u.get("folder_relpath") or ""
               for u in (plan.get("scan") or {}).get("units") or []}
    return Selection(units, parks, plan_rmdirs, skipped, plan_mkdirs, pending, folders, targets,
                     make_way)


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

def _same_as_scanned(entry: Optional[Dict[str, Any]], st: os.stat_result) -> bool:
    if entry is None:
        return False
    if int(entry.get("size", -1)) != int(st.st_size):
        return False
    mtime = float(entry.get("mtime") or 0)
    return mtime == 0 or abs(mtime - st.st_mtime) <= MTIME_TOLERANCE_S


def _inside(rel_norm: str, roots: Dict[str, str]) -> Optional[str]:
    """The root in roots that rel_norm is, or is inside."""
    for root in [rel_norm] + [_norm(p) for p in _parents(rel_norm + "/x")][1:]:
        if root in roots:
            return root
    return None


class _Checker:
    """Checks one movie as a whole; remembers folders this run made."""

    def __init__(self, library: str, sel: Selection, index: Dict[str, Dict[str, Any]],
                 probe: Optional[Callable[[str], Tuple[str, Any]]] = None) -> None:
        self.library = library
        self.sel = sel
        self.index = index
        self.probe = probe or _probe_retry
        self.made: Set[str] = set()        # folders made (or to be made) by this run
        self.bad_folders: Set[str] = set() # folders this run could not make
        self.blocked: Set[str] = set()     # _norm of folders of movies that keep their names
        self.holds_seen: Dict[str, bool] = {}
        # unit -> (old folder, new folder) when the movie's own folder only changes capitals
        # and the drive sees both names as the same folder.
        self.dir_renames: Dict[Optional[str], Tuple[str, str]] = {}

    def block_units_not_moving(self, moving: Set[Optional[str]]) -> None:
        self.blocked = {_norm(f) for uid, f in self.sel.unit_folders.items()
                        if f and uid not in moving}

    def _hold_still_there(self, norm_rel: str) -> bool:
        if norm_rel not in self.holds_seen:
            rel = self.sel.pending_holds[norm_rel]
            state, _ = self.probe(os.path.join(self.library, *rel.split("/")))
            self.holds_seen[norm_rel] = state != ABSENT
        return self.holds_seen[norm_rel]

    def _path(self, rel: str) -> str:
        return safe_join(self.library, rel)

    def _folder_case_problem(self, uid: Optional[str]) -> Optional[str]:
        """Notes in dir_renames a movie folder whose name only changes capitals."""
        self.dir_renames.pop(uid, None)
        old = self.sel.unit_folders.get(uid or "") or ""
        new = self.sel.targets.get(uid or "") or ""
        if not old or not new or not _case_only(old, new):
            return None
        if old.count("/") != new.count("/") or _nfc(_parent_of(old)) != _nfc(_parent_of(new)):
            return None             # a folder above changes too: the renames handle it
        try:
            old_path, new_path = self._path(old), self._path(new)
            tmp_path = self._path(old + TMP_SUFFIX)
        except ValueError:
            return "a path is not safe to use"
        o_state, o_st = self.probe(old_path)
        n_state, n_st = self.probe(new_path)
        if UNKNOWN in (o_state, n_state):
            return NO_ANSWER
        if n_state == ABSENT or o_st is None or not stat.S_ISDIR(o_st.st_mode):
            return None             # a drive that sees capitals: the new folder is new
        if not _same_object(o_st, n_st):
            return "something is already at the new name {}".format(new)
        t_state, _ = self.probe(tmp_path)
        if t_state != ABSENT:
            return NO_ANSWER if t_state == UNKNOWN else \
                "something is at the temporary name {}".format(old + TMP_SUFFIX)
        self.dir_renames[uid] = (old, new)
        return None

    def now_at(self, uid: Optional[str], rel: str) -> str:
        """Where a file of this movie is once its folder got its new capitals."""
        ren = self.dir_renames.get(uid)
        return _moved_along(rel, ren[0], ren[1]) if ren else rel

    def unit_problem(self, steps: Sequence[Step]) -> Optional[str]:
        """Why this movie must keep its names (None when every rename is safe now)."""
        dsts = set()
        uid = steps[0].unit if steps else None
        why = self._folder_case_problem(uid)
        if why:
            return why
        making_way = {_norm(p.rel): p for p in self.sel.make_way.get(uid, [])}
        for park in making_way.values():
            try:
                st = _file(self._path(park.rel), self.probe)
            except ValueError:
                return "a path is not safe to use"
            if st is None or not _same_as_scanned(self.index.get(park.rel), st):
                return "{} changed since the scan".format(park.rel)
        for step in steps:
            try:
                src, dst = self._path(step.rel), self._path(step.dst)
            except ValueError:
                return "a path is not safe to use"
            if _norm(step.dst) in dsts:
                return "two files would get the same new name"
            dsts.add(_norm(step.dst))
            state, st = self.probe(src)
            if state == UNKNOWN:
                return NO_ANSWER
            if st is None or not stat.S_ISREG(st.st_mode):
                return "{} is no longer there".format(step.rel)
            if not _same_as_scanned(self.index.get(step.rel), st):
                return "{} changed since the scan".format(step.rel)
            d_state, d_st = self.probe(dst)
            if d_state == UNKNOWN:
                return NO_ANSWER
            if d_state == PRESENT and _norm(step.dst) not in making_way:
                now = self.now_at(uid, step.rel)
                if not _same_object(st, d_st) or _norm(now) != _norm(step.dst):
                    return "something is already at the new name {}".format(step.dst)
                # The drive finds the file itself at its new name: only capitals change.
                if _nfc(_parent_of(now)) != _nfc(_parent_of(step.dst)):
                    return "only capital letters change in a folder above {}".format(step.dst)
                if _nfc(now) != _nfc(step.dst):
                    t_state, _ = self.probe(self._path(step.rel + TMP_SUFFIX))
                    if t_state != ABSENT:
                        return NO_ANSWER if t_state == UNKNOWN else \
                            "something is at the temporary name {}".format(
                                step.rel + TMP_SUFFIX)
            for parent in _parents(step.dst):
                if parent in self.bad_folders:
                    return "its new folder {} could not be made".format(parent)
            for parent in _parents(step.dst):
                n = _norm(parent)
                hold = _inside(n, self.sel.pending_holds)
                if hold is not None and self._hold_still_there(hold):
                    return ("{} is still waiting to go to the holding folder (run the "
                            "clean-up first)".format(self.sel.pending_holds[hold]))
                if n in self.blocked:
                    return "its new folder {} belongs to a movie that keeps its name".format(
                        parent)
            for parent in _parents(step.dst):
                if parent in self.made:
                    break
                kind = _kind(os.path.join(self.library, *parent.split("/")), self.probe)
                if kind == ABSENT:
                    continue
                if kind == UNKNOWN:
                    return NO_ANSWER
                if kind != "dir":
                    return "a file is in the way of the new folder {}".format(parent)
                if _norm(parent) in self.sel.plan_mkdirs and not self._own_folder(uid, parent):
                    return "a folder named {} is already there".format(parent)
                break
        return None

    def _own_folder(self, uid: Optional[str], parent: str) -> bool:
        """True when parent is this movie's own folder, spelled with other capitals."""
        ren = self.dir_renames.get(uid)
        return bool(ren) and _norm(parent) == _norm(ren[1])

    def missing_parents(self, rel: str) -> List[str]:
        """Folders of rel that do not exist yet (and this run has not made), top-most first."""
        missing = []
        for parent in _parents(rel):
            if parent in self.made:
                break
            if _kind(os.path.join(self.library, *parent.split("/")), self.probe) != ABSENT:
                break
            missing.append(parent)
        return list(reversed(missing))


def precheck(library: str, sel: Selection,
             index: Dict[str, Dict[str, Any]]) -> Tuple[_Checker, Dict[str, str]]:
    """Check every movie (read-only); repeat until no more movies drop out.

    Returns the checker (ready for the run) and {unit id: why it keeps its names}.
    """
    left: Dict[str, str] = {}
    cache: Dict[str, Tuple[str, Any]] = {}

    def cached(path: str) -> Tuple[str, Any]:
        # Later passes only differ in which folders are blocked: never ask the drive twice.
        if path not in cache:
            cache[path] = _probe_retry(path)
        return cache[path]
    while True:
        checker = _Checker(library, sel, index, probe=cached)
        moving = {uid for uid, _ in sel.units if uid not in left}
        checker.block_units_not_moving(moving)
        new = False
        for uid, steps in sel.units:
            if uid in left:
                continue
            why = checker.unit_problem(steps)
            if why:
                left[uid] = why
                new = True
            else:
                for step in steps:
                    checker.made.update(checker.missing_parents(step.dst))
        if not new:
            fresh = _Checker(library, sel, index)
            fresh.block_units_not_moving(moving)
            return fresh, left


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------

class _Journal:
    """The undo list: intents are synced to disk before the batch they describe."""

    def __init__(self, path: str, header: Dict[str, Any]) -> None:
        self.path = path
        self.i = 0
        try:
            self.fh = open(path, "x", encoding="utf-8")
        except OSError as exc:
            raise ApplyError("The undo list could not be made: {} ({}). Nothing was renamed."
                             .format(path, exc.strerror or exc))
        self.write([dict(header, type="header")])

    def next_i(self) -> int:
        self.i += 1
        return self.i

    def write(self, records: Sequence[Dict[str, Any]]) -> None:
        if not records:
            return
        try:
            for rec in records:
                self.fh.write(json.dumps(rec, ensure_ascii=True) + "\n")
            self.fh.flush()
            os.fsync(self.fh.fileno())
        except OSError as exc:
            raise ApplyError("The undo list could not be written ({}). Stopped so that every "
                             "rename stays on the list.".format(exc.strerror or exc))

    def close(self) -> None:
        try:
            self.fh.close()
        except OSError:
            pass


def _parent_of(rel: str) -> str:
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


def _after_failed_dir_rename(src: str, dst: str) -> str:
    """Like _after_failed_rename, for a folder."""
    s_kind, d_kind = _kind(src, _probe_retry), _kind(dst, _probe_retry)
    if s_kind == ABSENT and d_kind == "dir":
        return "done"
    if s_kind == "dir" and d_kind == ABSENT:
        return "abandoned"
    return "open"


def _after_failed_rename(src: str, dst: str, size: int) -> str:
    """After rename raised: "done" (it happened), "abandoned" (it did not) or "open"."""
    s_state, s_st = _probe_retry(src)
    d_state, d_st = _probe_retry(dst)
    if s_state == ABSENT and d_st is not None and stat.S_ISREG(d_st.st_mode) \
            and int(d_st.st_size) == size:
        return "done"
    if s_st is not None and stat.S_ISREG(s_st.st_mode) and int(s_st.st_size) == size \
            and d_state == ABSENT:
        return "abandoned"
    return "open"


@dataclass
class _Result:
    renamed: int = 0
    movies: int = 0
    folders_made: int = 0
    folders_removed: int = 0
    parked: int = 0
    left_units: Dict[str, str] = field(default_factory=dict)     # unit -> why (at run time)
    left_parks: List[Dict[str, str]] = field(default_factory=list)
    failed: List[Dict[str, str]] = field(default_factory=list)
    unsure: List[str] = field(default_factory=list)              # undo will check these
    folders_kept: List[str] = field(default_factory=list)        # old folders not empty
    done_moves: List[Dict[str, Any]] = field(default_factory=list)
    dirs_renamed: List[Dict[str, Any]] = field(default_factory=list)  # folder case changes
    interrupted: bool = False
    gave_up: bool = False
    fails_in_a_row: int = 0


def _do_batch(journal: _Journal, entries: List[Dict[str, Any]], library: str, run_dir: str,
              result: _Result) -> Set[str]:
    """Write the intents, do them, write what certainly happened.

    Returns the folders that could not be made. Only trouble with the drive itself
    (no answer, I/O or network errors) counts toward stopping the run, once per entry
    that hit it; entries that only fail because an earlier one did are not counted.
    """
    broken: Set[str] = set()      # folders that are not usable
    if not entries:
        return broken
    journal.write([dict(e, type="intent") for e in entries])
    closing = []
    outcomes: Dict[int, str] = {}
    for e in entries:
        act = e["action"]
        outcome = "abandoned"
        why = ""
        drive = False             # trouble with the drive itself
        second = e.get("case_step") == 2
        if second and outcomes.get(e["i"] - 1) != "done":
            # The first step (to the temporary name) did not happen: neither does this one.
            outcomes[e["i"]] = "abandoned"
            closing.append({"type": "abandoned", "i": e["i"]})
            continue
        try:
            if act == "mkdir":
                path = safe_join(library, e["rel"])
                kind = ""
                if any(p in broken for p in _parents(e["rel"])):
                    why = "its parent folder could not be made"
                else:
                    kind = _kind(path, _probe_retry)
                    if kind == "dir":
                        outcome = "abandoned"   # someone else made it: not ours to remove
                    elif kind != ABSENT:
                        why = "something is in the way" if kind != UNKNOWN else NO_ANSWER
                    else:
                        try:
                            os.mkdir(_creatable(path))
                            outcome = "done"
                            result.folders_made += 1
                        except OSError as exc:
                            after = _kind(path, _probe_retry)
                            if after == "dir":
                                outcome = "done"
                                result.folders_made += 1
                            else:
                                outcome = "open" if after == UNKNOWN else "abandoned"
                                why = exc.strerror or str(exc)
                                drive = after == UNKNOWN or exc.errno in DRIVE_ERRNOS
                    if kind == UNKNOWN:
                        drive = True
                if outcome != "done" and why:
                    broken.add(e["rel"])
            elif act == "dirmove":
                src, dst = safe_join(library, e["rel"]), safe_join(library, e["dst"])
                try:
                    _rename(src, dst)
                    outcome = "done"
                except OSError as exc:
                    outcome = _after_failed_dir_rename(src, dst)
                    if outcome != "done":
                        why = exc.strerror or str(exc)
                        drive = outcome == "open" or exc.errno in DRIVE_ERRNOS
                if outcome != "done" and second:
                    outcome = _roll_back(e, entries, library, outcome)
                if outcome == "done" and second:
                    result.dirs_renamed.append(e)
            elif act in ("move", "park", MOVE_TMP):
                src = safe_join(library, e["rel"])
                dst = safe_join(library if act != "park" else run_dir, e["dst"])
                if act != "park" and any(p in broken for p in _parents(e["dst"])):
                    why = "its new folder could not be made"
                else:
                    if act == "park":
                        dst = unicodedata.normalize("NFD", dst)
                        _makedirs(os.path.dirname(dst))
                    try:
                        _rename(src, dst)
                        outcome = "done"
                    except OSError as exc:
                        outcome = _after_failed_rename(src, dst, int(e["size"]))
                        s_st = _file(src, _probe_retry)
                        if isinstance(exc, FileExistsError) and s_st is not None \
                                and int(s_st.st_size) == int(e["size"]):
                            outcome = "abandoned"      # refused: something is at the new name
                        if outcome != "done":
                            why = exc.strerror or str(exc)
                            drive = outcome == "open" or exc.errno in DRIVE_ERRNOS
                        if outcome != "done" and second:
                            outcome = _roll_back(e, entries, library, outcome)
                if outcome == "done":
                    if act == MOVE_TMP:
                        pass            # half of a two-step rename: counted at the second step
                    elif act == "move":
                        result.renamed += 1
                        result.done_moves.append(e)
                    else:
                        result.parked += 1
            elif act == "rmdir":
                path = safe_join(library, e["rel"])
                try:
                    os.rmdir(_existing(path))
                    outcome = "done"
                    result.folders_removed += 1
                except OSError:
                    after = _kind(path, _probe_retry)
                    if after == ABSENT:
                        outcome = "done"
                        result.folders_removed += 1
                    else:
                        outcome = "open" if after == UNKNOWN else "abandoned"
                        result.folders_kept.append(e["rel"])
        except (OSError, ValueError) as exc:
            outcome, why = "open", str(exc)
            drive = True
        outcomes[e["i"]] = outcome
        if outcome in ("done", "abandoned"):
            closing.append({"type": outcome, "i": e["i"]})
        if outcome == "open":
            result.unsure.append(e["rel"])
            drive = True
        if why and act != "rmdir":
            result.failed.append({"path": e["rel"], "reason": why})
        if drive:
            result.fails_in_a_row += 1
        elif outcome == "done":
            result.fails_in_a_row = 0
    journal.write(closing)
    return broken


def _roll_back(e: Dict[str, Any], entries: List[Dict[str, Any]], library: str,
               outcome: str) -> str:
    """The second step of a two-step rename failed: give the item its old name back
    (from the temporary name), so nothing is left with a ".pf-tmp" name. The first step
    stays "done" in the undo list; undo then finds the item at its old name already."""
    if outcome != "abandoned":
        return outcome          # unclear where it is: undo checks the drive
    first = next((x for x in entries if x["i"] == e["i"] - 1), None)
    if first is None:
        return outcome
    try:
        _rename(safe_join(library, e["rel"]), safe_join(library, first["rel"]))
    except (OSError, ValueError):
        pass                    # it stays at the temporary name; undo puts it back
    return outcome


def _resolve_kept(step: Step, result_moves: Dict[Optional[str], List[Dict[str, Any]]],
                  targets: Dict[str, str]) -> str:
    """Movie-folder path of the copy a spare artwork file makes way for ("" if unknown)."""
    if not step.kept_as:
        return ""
    if "/" in step.kept_as:
        return step.kept_as
    for e in result_moves.get(step.unit, []):
        if e["dst"].rsplit("/", 1)[-1] == step.kept_as:
            return e["dst"]
    target = targets.get(step.unit or "", "")
    return target + "/" + step.kept_as if target else ""


def run_tidy(sel: Selection, checker: _Checker, library: str, run_dir: str,
             header: Dict[str, Any], index: Dict[str, Dict[str, Any]],
             progress: Optional[Callable[[int, int], None]] = None) -> Tuple[_Result, str]:
    os.makedirs(run_dir, exist_ok=False)
    journal = _Journal(os.path.join(run_dir, TIDY_JOURNAL), header)
    result = _Result()
    moved_units: Set[Optional[str]] = set()
    try:
        with _StopFlag() as stop:
            # 1. renames, a whole movie at a time, in batches
            entries: List[Dict[str, Any]] = []
            total = len(sel.units)

            def flush() -> None:
                broken = _do_batch(journal, entries, library, run_dir, result)
                entries.clear()
                checker.bad_folders |= broken
                checker.made -= broken
            for n, (uid, steps) in enumerate(sel.units, 1):
                if stop.requested or result.fails_in_a_row >= MAX_FAILS_IN_A_ROW:
                    break
                why = checker.unit_problem(steps)
                if why:
                    result.left_units[uid] = why
                    folder = sel.unit_folders.get(uid or "")
                    if folder:
                        checker.blocked.add(_norm(folder))
                    if why == NO_ANSWER:
                        result.fails_in_a_row += 1
                    continue
                for park in sel.make_way.get(uid, []):
                    entries.append({"i": journal.next_i(), "action": "park", "rel": park.rel,
                                    "dst": park.dst, "size": park.size, "unit": uid})
                ren = checker.dir_renames.get(uid)
                if ren:
                    # The movie folder only changes capitals: rename it in two steps.
                    tmp = ren[0] + TMP_SUFFIX
                    entries.append({"i": journal.next_i(), "action": "dirmove", "rel": ren[0],
                                    "dst": tmp, "size": 0, "unit": uid, "case_step": 1})
                    entries.append({"i": journal.next_i(), "action": "dirmove", "rel": tmp,
                                    "dst": ren[1], "size": 0, "unit": uid, "case_step": 2})
                for step in steps:
                    rel = checker.now_at(uid, step.rel)
                    if _nfc(rel) == _nfc(step.dst):
                        continue        # its folder's new capitals were all that changed
                    for folder in checker.missing_parents(step.dst):
                        checker.made.add(folder)
                        entries.append({"i": journal.next_i(), "action": "mkdir", "rel": folder})
                    if _norm(rel) == _norm(step.dst):
                        tmp = rel + TMP_SUFFIX
                        entries.append({"i": journal.next_i(), "action": MOVE_TMP, "rel": rel,
                                        "dst": tmp, "size": step.size, "unit": uid,
                                        "case_step": 1})
                        entries.append({"i": journal.next_i(), "action": "move", "rel": tmp,
                                        "dst": step.dst, "size": step.size, "unit": uid,
                                        "case_step": 2})
                    else:
                        entries.append({"i": journal.next_i(), "action": "move", "rel": rel,
                                        "dst": step.dst, "size": step.size, "unit": uid})
                moved_units.add(uid)
                if len(entries) >= BATCH:
                    flush()
                    if progress:
                        progress(n, total)
            flush()
            result.movies = len({e["unit"] for e in result.done_moves + result.dirs_renamed})
            if stop.requested:
                result.interrupted = True
            if result.fails_in_a_row >= MAX_FAILS_IN_A_ROW:
                result.gave_up = True
            # 2. spare artwork to the run folder
            by_unit: Dict[Optional[str], List[Dict[str, Any]]] = {}
            for e in result.done_moves:
                by_unit.setdefault(e["unit"], []).append(e)
            if not (result.interrupted or result.gave_up):
                entries = []
                for step in sel.parks:
                    if step.unit not in by_unit:
                        continue                # none of that movie's renames happened
                    why = None
                    kept = _resolve_kept(step, by_unit, sel.targets)
                    done_dsts = {_norm(e["dst"]) for e in result.done_moves}
                    if kept and _norm(kept) == _norm(step.rel) and _norm(kept) not in done_dsts:
                        kept = ""               # it would make way for itself: keep it
                        why = "the copy that was to be kept did not move in"
                    try:
                        kept_path = safe_join(library, kept) if kept else ""
                        src_path = safe_join(library, step.rel)
                    except ValueError:
                        kept_path, src_path = "", ""
                    st = _file(src_path) if src_path else None
                    if why:
                        pass
                    elif st is None or not _same_as_scanned(index.get(step.rel), st):
                        why = "it is no longer as the scan saw it"
                    elif step.kept_as and (not kept_path or _file(kept_path) is None):
                        why = "the copy that was to be kept ({}) is not there".format(
                            kept or step.kept_as)
                    if why:
                        result.left_parks.append({"path": step.rel, "reason": why})
                        continue
                    entries.append({"i": journal.next_i(), "action": "park", "rel": step.rel,
                                    "dst": step.dst, "size": step.size, "unit": step.unit})
                for start in range(0, len(entries), BATCH):
                    _do_batch(journal, entries[start:start + BATCH], library, run_dir, result)
            # 3. empty old folders
            if not (result.interrupted or result.gave_up or stop.requested):
                _remove_empty_folders(sel, journal, library, run_dir, result, moved_units,
                                      checker, stop)
            if stop.requested:
                result.interrupted = True
    finally:
        journal.close()
    return result, journal.path


def _remove_empty_folders(sel: Selection, journal: _Journal, library: str, run_dir: str,
                          result: _Result, moved_units: Set[Optional[str]], checker: _Checker,
                          stop: _StopFlag) -> None:
    folders: Set[str] = set()
    for e in result.done_moves:
        folders.update(_parents(e["rel"]))
    for f, uid in sel.plan_rmdirs:
        if uid is None or uid in moved_units:
            folders.add(f)
    keep = {_norm(p) for e in result.done_moves for p in _parents(e["dst"])}
    keep |= {_norm(f) for f in checker.made}
    for rel in sorted((f for f in folders if f and _norm(f) not in keep),
                      key=lambda f: (-f.count("/"), f)):
        if stop.requested:
            return
        try:
            path = safe_join(library, rel)
        except ValueError:
            continue
        if _kind(path) != "dir":
            continue
        try:
            names = os.listdir(_existing(path))
        except OSError:
            continue
        stats = {}
        for n in names:
            stats[n] = _file(os.path.join(path, n)) if _system_file(n) else None
        if any(st is None for st in stats.values()):
            result.folders_kept.append(rel)
            continue
        batch = []
        for n in sorted(names):
            batch.append({"i": journal.next_i(), "action": "park", "rel": rel + "/" + n,
                          "dst": SYSTEM_DIR + "/" + rel + "/" + n,
                          "size": int(stats[n].st_size), "unit": None})
        batch.append({"i": journal.next_i(), "action": "rmdir", "rel": rel})
        _do_batch(journal, batch, library, run_dir, result)


def make_tidy_dir(holding: str, now: Optional[datetime.datetime] = None) -> str:
    base = os.path.join(holding, _now_stamp(now) + " tidy")
    path, n = base, 2
    while os.path.exists(path):
        path, n = "{} ({})".format(base, n), n + 1
    return path


def _read_extra(path: Optional[str]) -> Dict[str, str]:
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise ApplyError("The list of movies to leave alone could not be read: {} ({})"
                         .format(path, exc))
    if isinstance(data, dict):
        return {str(k): str(v) for k, v in data.items()}
    return {str(k): "you asked to leave it as it is" for k in data}


def _short(uid: Optional[str]) -> str:
    return (uid or "?").split("/")[0]


PREVIEW_CAP = 5000               # items listed in a preview for the Mac app


def _step_item(step: Step) -> Dict[str, Any]:
    """One rename (or spare file going to the holding folder) as the Mac app shows it."""
    park = step.action == "park"
    return {"src": step.rel, "dst": step.dst, "reason": step.reason,
            "category": step.category or ("cleanup" if park else "organize"),
            "size_bytes": int(step.size), "unit_id": step.unit,
            "action": "to_holding" if park else "rename"}


def _left_items(skipped: Dict[str, str], left: Dict[str, str]) -> List[Dict[str, Any]]:
    items = [{"src": uid, "unit_id": uid, "category": "organize", "reason": why}
             for uid, why in sorted(skipped.items())]
    items += [{"src": uid, "unit_id": uid, "category": "organize", "reason": why}
              for uid, why in sorted(left.items()) if uid not in skipped]
    return items[:PREVIEW_CAP]


def tidy_plan(report: str, yes: bool = False, limit: Optional[int] = None,
              leave_alone: Optional[str] = None, library: Optional[str] = None,
              holding: Optional[str] = None, now: Optional[datetime.datetime] = None,
              out: Callable[[str], None] = print, details: Optional[Dict[str, Any]] = None,
              progress: Optional[Callable[[int, int], None]] = None) -> int:
    """Stage 2: show (dry run) or do the renames. Returns an exit code.

    details: filled with what the Mac app's "done" event reports.
    progress: progress(movies done, movies) during the renames (instead of the
    terminal line).
    """
    details = {} if details is None else details
    plan_path, plan = load_plan(report)
    library = os.path.abspath(library or plan.get("root") or "")
    holding = os.path.abspath(holding or plan.get("holding_dir") or "")
    check_locations(plan, library, holding)
    index = build_index(plan)
    skips = tidy_skips(plan, _read_extra(leave_alone))
    sel = select_steps(plan, skips, limit)
    checker, left = precheck(library, sel, index)
    run_dir = make_tidy_dir(holding, now)
    ready = [(uid, steps) for uid, steps in sel.units if uid not in left]
    out("Plex Fixer - tidy names (stage 2) for {}".format(library))
    out("Plan: {}".format(plan_path))
    out("")
    ready_ids = {uid for uid, _ in ready}
    counts: Dict[str, Any] = {"movies": len(ready), "renames": sum(len(s) for _, s in ready),
                              "spare_files": sum(1 for p in sel.parks if p.unit in ready_ids),
                              "movies_left_alone": len(set(sel.skipped_units) | set(left))}
    details.update(report_dir=os.path.dirname(plan_path), plan=plan_path, holding_dir=holding,
                   preview=not yes, run_dir=None, journal=None, result=None, summary=counts,
                   skipped_items=_left_items(sel.skipped_units, left))
    if not yes:
        made: Set[str] = set()
        for uid, steps in ready:
            for step in steps:
                for parent in _parents(step.dst):
                    if parent in made:
                        break
                    if _kind(os.path.join(library, *parent.split("/"))) != ABSENT:
                        break
                    made.add(parent)
        out("  {:>6}  movies get tidy names".format(len(ready)))
        out("  {:>6}  files are renamed or moved".format(sum(len(s) for _, s in ready)))
        out("  {:>6}  new folders (collections and movie folders)".format(len(made)))
        out("  {:>6}  spare artwork files may go to the holding folder".format(
            sum(1 for p in sel.parks if p.unit not in left)))
        _list_left(out, sel.skipped_units, left)
        out("")
        out("Spare files go to: {}".format(run_dir))
        out("This was a dry run. Nothing was changed. To do it, run again with --yes.")
        items: List[Dict[str, Any]] = []
        for uid, steps in ready:
            items.extend(_step_item(p) for p in sel.make_way.get(uid, []))
            items.extend(_step_item(s) for s in steps)
        items.extend(_step_item(p) for p in sel.parks if p.unit in ready_ids)
        counts["new_folders"] = len(made)
        details.update(preview_items=items[:PREVIEW_CAP], preview_total=len(items),
                       finished=True)
        return EXIT_OK
    sel.units = ready
    if not sel.units:
        _list_left(out, sel.skipped_units, left)
        out("")
        out("Nothing to do.")
        details["finished"] = True
        return EXIT_OK
    try:
        os.makedirs(holding, exist_ok=True)
    except OSError as exc:
        raise ApplyError("The holding folder could not be made: {} ({}). Nothing was changed."
                         .format(holding, exc.strerror or exc))
    protect_holding(holding, library, out)      # a .plexignore before anything goes into it
    _holding_readme(holding)
    header = {"kind": "tidy", "version": TIDY_VERSION, "library": library, "holding": holding,
              "run_dir": run_dir, "plan": plan_path,
              "created_at": (now or datetime.datetime.now()).isoformat(timespec="seconds"),
              "movies": len(sel.units), "renames": sum(len(s) for _, s in sel.units)}

    def tty_progress(i: int, n: int) -> None:
        if sys.stderr.isatty():
            sys.stderr.write("\r  tidied {} of {} movies".format(i, n))
            sys.stderr.flush()

    details.update(run_dir=run_dir, journal=os.path.join(run_dir, TIDY_JOURNAL))
    try:
        result, journal = run_tidy(sel, checker, library, run_dir, header, index,
                                   progress or tty_progress)
    except ApplyError as exc:
        raise ApplyError("{}\nAnything already renamed is on the undo list. To put it back:\n  {}"
                         .format(exc, command_line("undo", run_dir, "--yes")))
    if progress is not None:
        if not (result.interrupted or result.gave_up):
            progress(len(sel.units), len(sel.units))
    elif sys.stderr.isatty():
        sys.stderr.write("\n")
    left.update(result.left_units)
    summary = {"header": header, "movies_tidied": result.movies, "renamed": result.renamed,
               "folders_made": result.folders_made, "folders_removed": result.folders_removed,
               "parked": result.parked, "failed": result.failed, "unsure": result.unsure,
               "spare_files_left": result.left_parks,
               "old_folders_not_empty": result.folders_kept,
               "movies_left_as_they_are": dict(sel.skipped_units, **left),
               "interrupted": result.interrupted, "stopped_drive_not_answering": result.gave_up,
               "journal": journal}
    written: List[str] = []
    for folder in (run_dir, os.path.dirname(plan_path)):
        try:
            with open(os.path.join(folder, TIDY_RESULT), "w", encoding="utf-8") as fh:
                json.dump(summary, fh, indent=2, ensure_ascii=False)
            written.append(os.path.join(folder, TIDY_RESULT))
        except OSError:
            pass
    counts.update(movies_tidied=result.movies, renamed=result.renamed,
                  folders_made=result.folders_made, folders_removed=result.folders_removed,
                  parked=result.parked, failed=len(result.failed), unsure=len(result.unsure),
                  interrupted=result.interrupted, stopped_drive_not_answering=result.gave_up,
                  movies_left_alone=len(set(sel.skipped_units) | set(left)))
    report_result = os.path.join(os.path.dirname(plan_path), TIDY_RESULT)
    details.update(journal=journal, result=written[0] if written else None,
                   report_result=report_result if report_result in written else None,
                   failed_items=[{"src": f["path"], "reason": f["reason"]}
                                 for f in result.failed][:PREVIEW_CAP],
                   skipped_items=_left_items(sel.skipped_units, left))
    if result.interrupted:
        details["message"] = ("Stopped early. Everything renamed so far is on the undo list, so "
                              "the old names can be put back.")
    else:
        details["finished"] = True
    out("Tidied {} movies: renamed or moved {} files, made {} folders, removed {} empty old "
        "folders.".format(result.movies, result.renamed, result.folders_made,
                          result.folders_removed))
    if result.parked:
        out("Moved {} spare files (extra artwork, hidden system files) to the holding folder."
            .format(result.parked))
    _list_left(out, sel.skipped_units, left)
    if result.failed:
        out("{} could not be done:".format(len(result.failed)))
        for f in result.failed[:10]:
            out("    {}  ({})".format(f["path"], f["reason"]))
    if result.unsure:
        out("{} steps got no clear answer from the drive; undo checks them itself.".format(
            len(result.unsure)))
    if result.gave_up:
        out("Stopped: the drive stopped answering ({} failures in a row). Everything renamed so "
            "far is on the undo list. Spare files and empty old folders were not dealt with; "
            "scan again and run the tidy-up again to finish.".format(MAX_FAILS_IN_A_ROW))
    if result.interrupted:
        out("Stopped early (Ctrl-C). Everything renamed so far is on the undo list.")
    out("Undo list: {}".format(journal))
    out("To put all the old names back:")
    out("  " + command_line("undo", run_dir, "--yes"))
    if result.interrupted:
        return EXIT_INTERRUPTED
    no_answer = any(why == NO_ANSWER for why in left.values())
    return EXIT_ERROR if (result.failed or result.unsure or result.gave_up or no_answer) \
        else EXIT_OK


def _list_left(out: Callable[[str], None], skipped: Dict[str, str], left: Dict[str, str]) -> None:
    if skipped:
        out("")
        out("  {} movies keep their names because Plex Fixer is not sure about them:".format(
            len(skipped)))
        for uid, why in sorted(skipped.items())[:60]:
            out("    {}  ({})".format(_short(uid), why))
    if left:
        out("")
        out("  {} more movies keep their names because something is in the way or changed:"
            .format(len(left)))
        for uid, why in sorted(left.items())[:60]:
            out("    {}  ({})".format(_short(uid), why))


# ---------------------------------------------------------------------------
# Undo
# ---------------------------------------------------------------------------

def is_tidy_run(run_dir: str) -> bool:
    return os.path.isfile(os.path.join(run_dir, TIDY_JOURNAL))


@dataclass
class TidyJournal:
    header: Dict[str, Any]
    entries: Dict[int, Dict[str, Any]]
    done: Set[int]
    abandoned: Set[int]
    undone: Set[int]
    bad: int
    path: str


def read_tidy_journal(path: str) -> TidyJournal:
    header: Optional[Dict[str, Any]] = None
    entries: Dict[int, Dict[str, Any]] = {}
    done: Set[int] = set()
    abandoned: Set[int] = set()
    undone: Set[int] = set()
    bad = 0
    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ApplyError("The undo list could not be read: {} ({})".format(path,
                                                                            exc.strerror or exc))
    with fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                kind = rec.get("type")
                if kind == "header":
                    header = header or rec
                    continue
                i = rec["i"]
                if not isinstance(i, int) or isinstance(i, bool):
                    raise ValueError("bad entry number")
                if kind == "intent":
                    if i in entries:
                        raise ValueError("entry number used twice")
                    act = rec.get("action")
                    if act not in ("mkdir", "move", "park", "rmdir", "dirmove", MOVE_TMP):
                        raise ValueError("unknown action")
                    if not isinstance(rec.get("rel"), str) or not rec["rel"]:
                        raise ValueError("bad path")
                    if act == "dirmove" and (not isinstance(rec.get("dst"), str)
                                             or not rec["dst"]):
                        raise ValueError("bad new path")
                    if act in ("move", "park", MOVE_TMP):
                        if not isinstance(rec.get("dst"), str) or not rec["dst"]:
                            raise ValueError("bad new path")
                        if not isinstance(rec.get("size"), int) or isinstance(rec["size"], bool):
                            raise ValueError("bad size")
                    entries[i] = rec
                elif kind == "done":
                    done.add(i)
                elif kind == "abandoned":
                    abandoned.add(i)
                elif kind == "undone":
                    undone.add(i)
                else:
                    raise ValueError("unknown line")
            except (ValueError, TypeError, KeyError, AttributeError):
                bad += 1
    if header is None or header.get("kind") != "tidy":
        raise ApplyError("This is not a Plex Fixer tidy-up undo list: {}".format(path))
    return TidyJournal(header, entries, done, abandoned, undone, bad, path)


class _Notes:
    def __init__(self, path: str) -> None:
        self.path = path
        self.fh = None
        self.failed = False

    def add(self, i: int) -> None:
        if self.failed:
            return
        try:
            if self.fh is None:
                with open(self.path, "rb") as fh:
                    fh.seek(0, os.SEEK_END)
                    ends_ok = True
                    if fh.tell():
                        fh.seek(-1, os.SEEK_END)
                        ends_ok = fh.read(1) == b"\n"
                self.fh = open(self.path, "a", encoding="utf-8")
                if not ends_ok:
                    self.fh.write("\n")
            self.fh.write(json.dumps({"type": "undone", "i": i}) + "\n")
            self.fh.flush()
        except OSError:
            self.failed = True

    def close(self) -> None:
        if self.fh is None:
            return
        try:
            self.fh.flush()
            os.fsync(self.fh.fileno())
            self.fh.close()
        except OSError:
            self.failed = True
        self.fh = None


def _park_into(path: str, base: str, rel: str) -> bool:
    target = os.path.join(base, *rel.split("/"))
    t = target
    for n in range(2, 1000):
        state, _ = _probe(t)
        if state == ABSENT:
            break
        if state == UNKNOWN:
            return False
        t = "{} ({})".format(target, n)
    else:
        return False
    try:
        _makedirs(os.path.dirname(t))
        _rename(path, t)
        return True
    except OSError:
        return False


def _undo_item(e: Dict[str, Any], what: str) -> Dict[str, Any]:
    """One step of a tidy-up undo as the Mac app's preview shows it."""
    act = e.get("action")
    if what == "back":
        renamed = act in ("move", "dirmove", MOVE_TMP)
        return {"src": e.get("dst", ""), "dst": e.get("rel", ""),
                "reason": "the old name is put back" if renamed
                else "a spare file comes back from the holding folder",
                "category": "organize" if renamed else "cleanup",
                "size_bytes": int(e.get("size") or 0),
                "action": "rename_back" if renamed else "put_back"}
    if what == "remake":
        return {"src": "", "dst": e.get("rel", ""), "reason": "an old folder is made again",
                "category": "folder", "size_bytes": 0, "action": "make_folder"}
    return {"src": e.get("rel", ""), "dst": "",
            "reason": "a folder the tidy-up made is removed once it is empty",
            "category": "folder", "size_bytes": 0, "action": "remove_folder_if_empty"}


def _counts_as_file(e: Dict[str, Any]) -> bool:
    """A file rename as the person counts them (not a temporary step, not a folder)."""
    return e.get("action") in ("move", "park") and e.get("case_step") != 1


def _whole_rename(e: Dict[str, Any], entries: Dict[int, Dict[str, Any]]) -> Dict[str, Any]:
    """The second step of a two-step rename, shown as the whole rename (old name back)."""
    first = entries.get(int(e["i"]) - 1) if e.get("case_step") == 2 else None
    if first is None or first.get("case_step") != 1:
        return e
    return dict(e, rel=first.get("rel", e.get("rel")))


def undo_tidy(run_dir: str, yes: bool = False, library: Optional[str] = None,
              out: Callable[[str], None] = print, details: Optional[Dict[str, Any]] = None,
              progress: Optional[Callable[[int, int], None]] = None) -> int:
    """Put back the old names from one tidy-up run (newest step first). Returns an exit code.

    details: filled with what the Mac app's "done" event reports.
    progress: progress(done, total) while putting the names back.
    """
    details = {} if details is None else details
    run_dir = os.path.abspath(run_dir)
    journal = read_tidy_journal(os.path.join(run_dir, TIDY_JOURNAL))
    recorded = journal.header.get("library") or ""
    library = os.path.abspath(library or recorded)
    if not os.path.isdir(library):
        raise ApplyError("The movie folder was not found: {}\nConnect the drive, or give the "
                         "movie folder with --library.".format(library))
    name_then = re.split(r"[\\/]", recorded.rstrip("/\\"))[-1]
    if name_then and _norm(os.path.basename(library.rstrip(os.sep))) != _norm(name_then):
        raise ApplyError("This tidy-up was done in a movie folder called \"{}\", not in {}. "
                         "Nothing was changed. Give the right folder with --library."
                         .format(name_then, library))
    out("Plex Fixer - undo the tidy-up in {}".format(run_dir))
    # An "abandoned" mkdir found the folder already there (or certainly did not make it):
    # never ours to remove. Every other entry is checked against the drive.
    todo = [journal.entries[i] for i in sorted(journal.entries, reverse=True)
            if i not in journal.undone
            and not (i in journal.abandoned and journal.entries[i]["action"] == "mkdir")]
    plan_back: List[Tuple[Dict[str, Any], str]] = []    # (entry, what to do)
    problems: List[Tuple[Dict[str, Any], str]] = []
    nothing: List[Dict[str, Any]] = []
    # Undo works newest step first, and a step can free a name an older step needs back
    # (a spare poster that made way for the kept one). So the check looks at the drive as
    # it will be after the newer steps: `after` holds what those steps change.
    after: Dict[str, Tuple[str, Any]] = {}

    def look(path: str) -> Tuple[str, Any]:
        key = _norm(path)
        return after[key] if key in after else _probe_retry(path)
    dir_mark = types.SimpleNamespace(st_mode=stat.S_IFDIR, st_size=0)
    moves_seen = 0          # renamed files found at their old or new name
    # Movie folders whose new capitals never arrived (the run stopped between the two steps
    # of the folder rename): the renames of the files inside them never happened either.
    unfinished_dirs: Set[str] = set()
    for e in todo:
        if e["action"] == "dirmove" and e.get("case_step") == 2:
            try:
                if _kind(safe_join(library, e["dst"]), _probe_retry) == ABSENT:
                    unfinished_dirs.add(_norm(e["dst"]))
            except ValueError:
                pass
    for e in todo:
        act = e["action"]
        try:
            here = safe_join(library, e["rel"])
            if act in ("move", "dirmove", MOVE_TMP):
                there = safe_join(library, e["dst"])
            elif act == "park":
                there = safe_join(run_dir, e["dst"])
            else:
                there = ""
        except ValueError:
            problems.append((e, "the undo list has an unsafe path"))
            continue
        if act in ("move", "park", MOVE_TMP):
            h_state, h_st = look(here)
            t_state, t_st = look(there)
            if act in ("move", MOVE_TMP) and PRESENT in (h_state, t_state):
                moves_seen += 1
            size = int(e["size"])
            h_is_it = h_st is not None and stat.S_ISREG(h_st.st_mode) and int(h_st.st_size) == size
            t_is_it = t_st is not None and stat.S_ISREG(t_st.st_mode) and int(t_st.st_size) == size
            if UNKNOWN in (h_state, t_state):
                problems.append((e, NO_ANSWER))
            elif h_state == PRESENT:
                if t_state == ABSENT or e["i"] in journal.abandoned or (h_is_it and not t_is_it):
                    nothing.append(e)          # never renamed (or already back)
                else:
                    problems.append((e, "something is back at the old name"))
            elif t_st is not None and stat.S_ISREG(t_st.st_mode) \
                    and int(t_st.st_size) == int(e["size"]):
                plan_back.append((e, "back"))
                after[_norm(there)] = (ABSENT, None)
                after[_norm(here)] = (PRESENT, t_st)
            elif t_state == ABSENT and e["i"] not in journal.done and act != "park" \
                    and any(_norm(p) in unfinished_dirs for p in _parents(e["rel"])):
                nothing.append(e)              # its folder never got its new name
            elif t_state == ABSENT and e["i"] not in journal.done:
                problems.append((e, "it is at neither the old nor the new name"))
            else:
                problems.append((e, "it is no longer at its new name with the same size"))
        elif act == "dirmove":
            h_kind, t_kind = _kind(here, look), _kind(there, look)
            if "dir" in (h_kind, t_kind):
                moves_seen += 1
            if UNKNOWN in (h_kind, t_kind):
                problems.append((e, NO_ANSWER))
            elif t_kind == "dir" and h_kind == ABSENT:
                plan_back.append((e, "back"))
                after[_norm(there)] = (ABSENT, None)
                after[_norm(here)] = (PRESENT, dir_mark)
            elif h_kind == "dir" and t_kind == ABSENT:
                nothing.append(e)          # never renamed (or already back)
            elif t_kind == "dir" and h_kind == "dir" and _norm(here) == _norm(there):
                nothing.append(e)
            else:
                problems.append((e, "the folder is at neither the old nor the new name"))
        elif act == "rmdir":
            state = _kind(here, look)
            if state == UNKNOWN:
                problems.append((e, NO_ANSWER))
            elif state == ABSENT:
                plan_back.append((e, "remake"))
                after[_norm(here)] = (PRESENT, dir_mark)
            else:
                nothing.append(e)
        elif act == "mkdir":
            plan_back.append((e, "remove-if-empty"))
    moves_left = [e for e in todo if e["action"] in ("move", "dirmove", MOVE_TMP)]
    if moves_left and not moves_seen:
        raise ApplyError("None of the files this tidy-up renamed were found in {}. Nothing was "
                         "changed. Is the drive connected, and is this the right movie folder? "
                         "(Give it with --library.)".format(library))
    # A two-step rename is one rename to the person: count and show its second step only,
    # from the new name straight back to the old one (never the temporary name).
    n_files = sum(1 for e, w in plan_back if w == "back" and _counts_as_file(e))
    n_remake = sum(1 for e, w in plan_back if w == "remake")
    n_new = sum(1 for e, w in plan_back if w == "remove-if-empty")
    out("  {} files can get their old names back.".format(n_files))
    if n_remake:
        out("  {} old folders are made again.".format(n_remake))
    if n_new:
        out("  {} folders the tidy-up made are removed once they are empty.".format(n_new))
    if problems:
        out("  {} are left as they are:".format(len(problems)))
        for e, why in problems[:15]:
            out("    {}  ({})".format(e["rel"], why))
    if journal.bad:
        out("  ({} damaged lines in the undo list were skipped.)".format(journal.bad))
    counts: Dict[str, Any] = {"files": n_files, "folders_to_remake": n_remake,
                              "folders_to_remove": n_new, "problems": len(problems),
                              "bad_lines": journal.bad}
    details.update(run_dir=run_dir, journal=journal.path, library=library, result=None,
                   preview=not yes, summary=counts,
                   skipped_items=[{"src": e.get("rel", ""), "category": "", "reason": why}
                                  for e, why in problems][:PREVIEW_CAP])
    if not yes:
        out("This was a dry run. Nothing was changed. Run again with --yes to put the old "
            "names back.")
        items = [_undo_item(_whole_rename(e, journal.entries), what) for e, what in plan_back
                 if e.get("case_step") != 1]
        details.update(preview_items=items[:PREVIEW_CAP], preview_total=len(items),
                       finished=True)
        return EXIT_OK
    notes = _Notes(journal.path)
    done = remade = removed = 0
    kept_new: List[str] = []
    failed: List[Tuple[str, str]] = []
    stopped = False
    try:
        with _StopFlag() as stop:
            for e in nothing:
                notes.add(e["i"])
            for k, (e, what) in enumerate(plan_back):
                if stop.requested:
                    stopped = True
                    break
                if progress is not None:
                    progress(k, len(plan_back))
                here = safe_join(library, e["rel"])
                try:
                    if what == "back":
                        there = (safe_join(library, e["dst"])
                                 if e["action"] in ("move", "dirmove", MOVE_TMP)
                                 else safe_join(run_dir, e["dst"]))
                        _makedirs(os.path.dirname(here))
                        _rename(there, here)
                        done += 1 if _counts_as_file(e) else 0
                    elif what == "remake":
                        _makedirs(here)
                        remade += 1
                    else:
                        kind = _kind(here)
                        if kind == ABSENT:
                            notes.add(e["i"])
                            continue
                        if kind != "dir":
                            raise OSError(errno.EIO, NO_ANSWER if kind == UNKNOWN
                                          else "something else is there now")
                        names = os.listdir(_existing(here))
                        if any(not _system_file(n) for n in names):
                            kept_new.append(e["rel"])
                            continue
                        for n in names:
                            if not _park_into(os.path.join(here, n),
                                              os.path.join(run_dir, UNDO_SYSTEM_DIR),
                                              e["rel"] + "/" + n):
                                raise OSError(errno.EIO, "a hidden system file could not be "
                                                         "moved out")
                        os.rmdir(_existing(here))
                        removed += 1
                    notes.add(e["i"])
                except OSError as exc:
                    failed.append((e["rel"], getattr(exc, "strerror", None) or str(exc)))
    finally:
        notes.close()
    out("Put back the old names of {} files; made {} old folders again; removed {} new "
        "folders.".format(done, remade, removed))
    if kept_new:
        out("{} new folders were not empty, so they stay (for example {}).".format(
            len(kept_new), kept_new[0]))
    if failed:
        out("{} could not be put back:".format(len(failed)))
        for rel, why in failed[:10]:
            out("    {}  ({})".format(rel, why))
    if notes.failed:
        out("Note: the undo list could not be updated. That is OK: if undo is run again, it "
            "checks the files themselves.")
    counts.update(renamed_back=done, folders_remade=remade, folders_removed=removed,
                  new_folders_not_empty=len(kept_new), failed=len(failed),
                  undo_list_updated=not notes.failed)
    details.update(failed_items=[{"src": rel, "reason": why} for rel, why in failed][:PREVIEW_CAP])
    if stopped:
        out("Stopped (Ctrl-C). Run undo again to put back the rest.")
        details["message"] = ("Stopped early. Put back the old names of {} files so far; run "
                              "undo again to put back the rest.".format(done))
        return EXIT_INTERRUPTED
    if progress is not None:
        progress(len(plan_back), len(plan_back))
    details["finished"] = True
    return EXIT_ERROR if (failed or problems) else EXIT_OK
