"""Stage 1 of applying a plan: move duplicates, junk and sample files to the holding folder.

This is the ONLY part of Plex Fixer that changes the movie folder, and it is
careful about it:

- It works from a plan.json the user has looked at (the report folder).
- It never deletes anything. Each item is moved (renamed) into a dated folder
  inside the holding folder, which sits NEXT TO the movie folder on the same
  drive, so Plex does not see it and the user can check before emptying it.
  A holding folder inside the movie folder is refused (check_locations). Should
  one ever be used, it first gets a .plexignore (write_plexignore), so Plex
  leaves it out of the library; an existing .plexignore is never replaced.
- It only renames on the same drive (never copy + delete) and never
  overwrites anything that already exists (renamex_np(RENAME_EXCL) on macOS,
  so even a file that appears a moment before the rename is never replaced).
- Before the run, and again just before each move, it checks the item is
  exactly as the scan saw it (same size and date; for a folder, no new or
  changed files). Anything that changed is skipped.
- A duplicate copy is moved only while the copy that is being kept is still
  there, unchanged. In a folder shared with the kept copy only the removed
  copy's own video file moves; its .nfo, artwork and subtitles stay put.
- When a removed copy has subtitle files in a language the kept copy lacks,
  those files are first COPIED next to the kept copy, renamed after the kept
  video so Plex finds them ("Movie (2003) 2160p.en.srt"); only then does the
  removed copy move. This happens only when the two copies are the same length
  (within 90 seconds), so the subtitles fit. Otherwise (or with
  copy_subs=False) such a copy is left alone so the subtitles are not lost.
  A copied subtitle is written under a temporary name and renamed when
  complete, never over an existing file; undo takes it back out of the movie
  folder into the run folder (it is never deleted).
- The undo list is written BEFORE each move ("intent") and after it ("move"),
  with paths relative to the movie folder and the run folder, so `undo` can
  put everything back even after a crash, Ctrl-C or a remounted drive.
  Ctrl-C only stops between two moves.
- Undo puts the items back first. Only then does it take a copied subtitle back
  out, and only while the copy it came from is back in the movie folder, so a
  kept movie never loses a subtitle that exists nowhere else there.
- Undo notes each entry it dealt with ("undone") in the undo list. Running undo
  on the same run again, even after the clean-up was run again, never touches
  what is in those places by then. A subtitle name that a newer run of the same
  movie folder copied to is never taken out by an older run's undo.
- Without --yes it only shows what it would do (a dry run).

Python 3.9+, standard library only.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import signal
import sys
import threading
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .fsview import safe_join_new, safe_join_src  # noqa: F401  (tidy may use them too)

STAGE1_CATEGORIES = ("duplicate", "junk", "sample", "leftover")
APPROVED_FLAG = "approved"      # a repeat group the user approved by hand (fixes.json)
JOURNAL_NAME = "plex-fixer-undo.jsonl"
RESULT_NAME = "apply-result.json"
README_NAME = "READ ME - Plex Fixer holding folder.txt"
# A holding folder inside the library (only when the library is the top of a drive, see
# cli.holding_dir_for) would be scanned by Plex, which skips only what a .plexignore lists.
# Plex's rules: a pattern without "/" matches the files next to the .plexignore ("*"); one
# with "/" matches paths below that folder ("*/*": everything in the run folders).
PLEXIGNORE_NAME = ".plexignore"
PLEXIGNORE_TEXT = "# Plex Fixer holding folder: Plex should not scan this\n*\n*/*\n"
JOURNAL_VERSION = 2
MTIME_TOLERANCE_S = 2.0          # network drives round file dates
# Small system files that the OS re-creates by itself; moving them is pointless.
SYSTEM_NAMES = {".ds_store", "thumbs.db", "desktop.ini"}
PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUB_COPY_GAP_S = 90.0            # copies this close in length share subtitles safely
PARTIAL_SUFFIX = ".plexfixer-partial"
# Inside a run folder: copied subtitles that undo took back out of the movie folder.
UNDONE_DIR = "_copied subtitles taken back out"

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_INTERRUPTED = 0, 1, 2, 130


class ApplyError(Exception):
    """A problem that stops the whole run before (more) anything is moved."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _fold(path: str) -> str:
    """Comparable form of a path: real path, case-folded on macOS/Windows."""
    real = os.path.realpath(path)
    if sys.platform in ("darwin", "win32"):
        real = real.casefold()
    return os.path.normcase(real)


def is_inside(path: str, folder: str) -> bool:
    """True when `path` is `folder` itself or somewhere below it (after resolving links)."""
    p, f = _fold(path), _fold(folder)
    return p == f or p.startswith(f.rstrip(os.sep) + os.sep)


def _strictly_inside(path: str, folder: str) -> bool:
    return is_inside(path, folder) and _fold(path) != _fold(folder)


def safe_join(root: str, relpath: str) -> str:
    """Join a plan relpath ("a/b/c") onto root, refusing anything that could escape root.

    Raises ValueError for absolute paths, "." / ".." parts, empty parts, and
    backslashes or colons inside a part (they are separators on Windows).
    """
    if not relpath or relpath.startswith(("/", "\\")):
        raise ValueError("not a relative path: {!r}".format(relpath))
    parts = relpath.split("/")
    for part in parts:
        if part in ("", ".", "..") or "\\" in part or ":" in part or "\x00" in part:
            raise ValueError("unsafe path: {!r}".format(relpath))
        if os.name == "nt" and part != part.rstrip(" ."):
            raise ValueError("unsafe path on Windows: {!r}".format(relpath))
    return os.path.join(root, *parts)


def human_size(n: int) -> str:
    """Bytes as a short GB/MB string (1000-based, like Finder)."""
    if n >= 1_000_000_000:
        return "{:.1f} GB".format(n / 1e9)
    return "{:.0f} MB".format(n / 1e6)


def _now_stamp(now: Optional[datetime.datetime] = None) -> str:
    return (now or datetime.datetime.now()).strftime("%Y-%m-%d_%H-%M-%S")


def command_line(*args: str) -> str:
    """A command that works from any folder (it changes into the Plex Fixer folder first)."""
    quoted = " ".join('"{}"'.format(a) if (" " in a or not a) else a for a in args)
    if os.name == "nt":
        return 'cd /d "{}" && py -3 -m plexfixer {}'.format(PROJECT_DIR, quoted)
    return 'cd "{}" && python3 -m plexfixer {}'.format(PROJECT_DIR, quoted)


def find_plan_file(report: str) -> str:
    """The plan.json for a report folder (or the file itself)."""
    path = os.path.join(report, "plan.json") if os.path.isdir(report) else report
    if not os.path.isfile(path):
        raise ApplyError("No plan.json was found at: {}\nGive the report folder that Plex Fixer "
                         "made for the scan.".format(report))
    return path


def load_plan(report: str) -> Tuple[str, Dict[str, Any]]:
    """(plan path, plan dict) from a report folder or a plan.json path."""
    path = find_plan_file(report)
    try:
        with open(path, encoding="utf-8") as fh:
            plan = json.load(fh)
    except (OSError, ValueError) as exc:
        raise ApplyError("The plan could not be read: {} ({})".format(path, exc))
    if not isinstance(plan, dict) or "operations" not in plan or "scan" not in plan:
        raise ApplyError("This file is not a Plex Fixer plan: {}".format(path))
    return path, plan


# ---------------------------------------------------------------------------
# What the scan saw
# ---------------------------------------------------------------------------

_UNIT_FILE_LISTS = ("videos", "samples", "extras", "subtitles", "artwork", "nfos", "junk",
                    "system", "other")


def build_index(plan: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """relpath -> file entry (size, mtime ...) for every file the scan saw."""
    index: Dict[str, Dict[str, Any]] = {}
    scan = plan.get("scan") or {}
    for unit in scan.get("units") or []:
        for key in _UNIT_FILE_LISTS:
            for entry in unit.get(key) or []:
                index[entry["relpath"]] = entry
    for key in ("loose_files", "partial_downloads"):
        for entry in scan.get(key) or []:
            index[entry["relpath"]] = entry
    return index


def build_keepers(plan: Dict[str, Any]) -> Dict[str, List[str]]:
    """unit id of a copy marked "remove" -> unit ids of the copies kept in its group."""
    keepers: Dict[str, List[str]] = {}
    for group in plan.get("groups") or []:
        kept = [m["unit_id"] for m in group.get("members") or [] if m.get("action") == "keep"]
        for m in group.get("members") or []:
            if m.get("action") == "remove":
                keepers.setdefault(m["unit_id"], []).extend(kept)
    return keepers


def _folder_of(relpath: str) -> str:
    return relpath.rsplit("/", 1)[0] if "/" in relpath else ""


def _sub_langs(unit: Dict[str, Any]) -> Set[str]:
    """Languages of a unit's subtitle files ("?" when unknown)."""
    return {(s.get("sub_lang") or "?").casefold() for s in unit.get("subtitles") or []}


def _sub_target_name(sub: Dict[str, Any], keeper_stem: str, own_stems: Sequence[str]) -> str:
    """The name a removed copy's subtitle gets next to the kept video.

    "Nemo (2003) 1080p.eng.srt" (named after its own video) keeps its language
    words: "Nemo (2003) 2160p.eng.srt". Other names are rebuilt from the
    language and flags: "Subs/English.srt" -> "Nemo (2003) 2160p.en.srt".
    """
    name = sub["relpath"].rsplit("/", 1)[-1]
    for stem in sorted(own_stems, key=len, reverse=True):
        if stem and name.startswith(stem + ".") and len(name) > len(stem) + 1:
            return keeper_stem + name[len(stem):]
    ext = os.path.splitext(name)[1].lower() or ".srt"
    parts = [keeper_stem]
    if sub.get("sub_lang"):
        parts.append(sub["sub_lang"])
    else:
        word = re.sub(r"[^A-Za-z0-9]+", "-", os.path.splitext(name)[0]).strip("-")[:30]
        if word:
            parts.append(word)
    parts.extend(sub.get("sub_flags") or [])
    return ".".join(parts) + ext


# ---------------------------------------------------------------------------
# Choosing and checking the moves
# ---------------------------------------------------------------------------

@dataclass
class Move:
    """One planned move into the holding folder."""

    op: Dict[str, Any]
    src: str                 # absolute path in the movie folder
    dst: str                 # absolute path in the holding run folder (for a copy: in the
                             # movie folder, next to the kept copy)
    kind: str = "file"       # "file" | "folder"
    size: int = 0
    action: str = "move"     # "move" (to holding) | "copy" (a subtitle, to the kept copy)

    @property
    def category(self) -> str:
        return self.op.get("category", "")

    @property
    def relpath(self) -> str:
        return self.op.get("src", "")

    @property
    def hold_rel(self) -> str:
        return self.op.get("dst") or self.op.get("src", "")


@dataclass
class Skip:
    relpath: str
    category: str
    reason: str


@dataclass
class Preflight:
    ready: List[Move] = field(default_factory=list)
    skipped: List[Skip] = field(default_factory=list)
    system_files: int = 0
    checker: Optional["_Checker"] = None


EXCLUDED_REASON = "you chose to leave it where it is"
PREVIEW_CAP = 5000               # items listed in a preview for the Mac app


def read_exclude_list(path: Optional[str]) -> Set[str]:
    """--exclude FILE: a JSON list of unit ids and/or plan paths (or {id: why}).

    Raises ApplyError (nothing has been moved by then) when the file cannot be used.
    """
    if not path:
        return set()
    try:
        with open(path, encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise ApplyError("The list of items to leave alone could not be read: {} ({})"
                         .format(path, exc))
    if isinstance(data, dict):
        data = list(data)
    if not isinstance(data, list) or not all(isinstance(v, str) for v in data):
        raise ApplyError("The list of items to leave alone must be a JSON list of movie ids or "
                         "paths from the plan, like [\"Alien (1979)/Alien (1979).mkv\"]: {}"
                         .format(path))
    return _exclude_keys(data)


def _exclude_keys(values: Iterable[str]) -> Set[str]:
    out: Set[str] = set()
    for value in values:
        if isinstance(value, str) and value:
            out.add(value)
            out.add(unicodedata.normalize("NFC", value))
    return out


def is_excluded(op: Dict[str, Any], exclude: Set[str]) -> bool:
    """True when the operation's unit_id or src is on the --exclude list."""
    if not exclude:
        return False
    for value in (op.get("unit_id"), op.get("src")):
        if isinstance(value, str) and value and (
                value in exclude or unicodedata.normalize("NFC", value) in exclude):
            return True
    return False


def select_ops(plan: Dict[str, Any], categories: Sequence[str] = STAGE1_CATEGORIES,
               include_review: bool = False,
               exclude: Optional[Set[str]] = None) -> List[Dict[str, Any]]:
    """The plan's to_holding operations for these categories (auto ones only by default).

    Operations on the `exclude` list (unit ids or paths) are left out first, so a
    junk file inside an excluded duplicate copy is still dealt with on its own.
    """
    wanted = set(categories)
    ops = []
    for op in plan.get("operations") or []:
        if op.get("op") != "to_holding" or op.get("category") not in wanted:
            continue
        if op.get("status") != "auto" and not include_review:
            continue
        if exclude and is_excluded(op, exclude):
            continue
        ops.append(op)
    # A file inside a folder that is moved anyway goes along with the folder.
    folders = sorted({op["src"] for op in ops if op.get("category") == "duplicate"})

    def covered(src: str) -> bool:
        return any(src != f and src.startswith(f + "/") for f in folders)
    return [op for op in ops if not covered(op["src"])]


def _matches(entry: Dict[str, Any], st: os.stat_result) -> bool:
    """Same size and (nearly) the same date as the scan saw."""
    if int(entry.get("size", -1)) != int(st.st_size):
        return False
    mtime = float(entry.get("mtime") or 0)
    return mtime == 0 or abs(mtime - st.st_mtime) <= MTIME_TOLERANCE_S


def _check_file(path: str, rel: str, index: Dict[str, Dict[str, Any]]) -> Optional[str]:
    """Why a single file must not be moved, or None when it is exactly as scanned."""
    entry = index.get(rel)
    if entry is None:
        return "the scan did not see this file"
    try:
        st = os.stat(path, follow_symlinks=False)
    except OSError:
        return "it is no longer there"
    if not _matches(entry, st):
        return "it changed since the scan (size or date is different)"
    return None


def _skipped_dirs(plan: Dict[str, Any]) -> Dict[str, Tuple[int, int]]:
    """Folders the scan only measured (Plex's own "Plex Versions" ...): path -> (bytes, files)."""
    out: Dict[str, Tuple[int, int]] = {}
    for d in (plan.get("scan") or {}).get("skipped_dirs") or []:
        rel = (d.get("relpath") or "").strip("/")
        if rel:
            out[rel] = (int(d.get("size_bytes") or 0), int(d.get("file_count") or 0))
    return out


def _raise(exc: OSError) -> None:
    raise exc


def _measure(path: str) -> Tuple[int, int, bool]:
    """(bytes, files, has a shortcut) of everything below path. OSError if a folder in it
    cannot be read."""
    total = count = 0
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False, onerror=_raise):
        if any(os.path.islink(os.path.join(dirpath, d)) for d in dirnames):
            return total, count, True
        for name in filenames:
            full = os.path.join(dirpath, name)
            if os.path.islink(full):
                return total, count, True
            total += os.stat(full, follow_symlinks=False).st_size
            count += 1
    return total, count, False


def _check_folder(path: str, rel: str, index: Dict[str, Dict[str, Any]],
                  skipped: Optional[Dict[str, Tuple[int, int]]] = None
                  ) -> Tuple[Optional[str], int]:
    """(problem or None, total bytes) for a whole folder that would be moved.

    A folder inside it that the scan only measured (skipped) must still have
    exactly the size and number of files the scan counted.
    """
    total = 0
    found = 0
    skipped = skipped or {}
    unreadable: List[str] = []
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False,
                                                onerror=lambda e: unreadable.append(
                                                    getattr(e, "filename", "") or str(e))):
        if unreadable:
            break
        for d in dirnames:
            if os.path.islink(os.path.join(dirpath, d)):
                return "it contains a shortcut (symbolic link)", 0
        for d in list(dirnames):
            sub = os.path.relpath(os.path.join(dirpath, d), path).replace(os.sep, "/")
            measured = skipped.get(rel + "/" + sub)
            if measured is None:
                continue
            dirnames.remove(d)          # measured as a whole, not file by file
            try:
                size, count, link = _measure(os.path.join(dirpath, d))
            except OSError:
                return "a file in it could not be read ({})".format(sub), 0
            if link:
                return "it contains a shortcut (symbolic link)", 0
            if (size, count) != measured:
                return "the folder {} in it changed since the scan".format(sub), 0
            total += size
            found += count
        for name in filenames:
            full = os.path.join(dirpath, name)
            sub = os.path.relpath(full, path).replace(os.sep, "/")
            if name.casefold() in SYSTEM_NAMES or name.startswith("._"):
                continue            # OS bookkeeping files may come and go
            entry = index.get(rel + "/" + sub)
            if entry is None:
                return "it now holds a file the scan did not check ({})".format(sub), 0
            try:
                st = os.stat(full, follow_symlinks=False)
            except OSError:
                return "a file in it could not be read ({})".format(sub), 0
            if not _matches(entry, st):
                return "a file in it changed since the scan ({})".format(sub), 0
            total += st.st_size
            found += 1
    if unreadable:
        where = os.path.relpath(unreadable[0], path).replace(os.sep, "/") \
            if unreadable[0].startswith(path) else unreadable[0]
        return "a folder in it could not be read ({})".format(where), 0
    if found == 0:
        return "it is empty now", 0
    return None, total


class _Checker:
    """All per-item safety checks; used up front and again just before each move."""

    def __init__(self, plan: Dict[str, Any], library: str, run_dir: str,
                 ops: Sequence[Dict[str, Any]], copy_subs: bool = True):
        self.library = library
        self.run_dir = run_dir
        self.index = build_index(plan)
        self.keepers = build_keepers(plan)
        self.skipped = _skipped_dirs(plan)
        self.units = {u["id"]: u for u in (plan.get("scan") or {}).get("units") or []}
        # copies the user approved by hand to go (fixes.json): their subtitles may go
        # to the holding folder with them when the lengths differ too much to copy them
        self.approved = {m.get("unit_id") for g in plan.get("groups") or []
                         if APPROVED_FLAG in (g.get("flags") or [])
                         for m in g.get("members") or [] if m.get("action") == "remove"}
        # every copy that this run would move away (decided up front, so order does not matter)
        self.removing = {op.get("unit_id") for op in ops
                         if op.get("category") == "duplicate" and op.get("unit_id")}
        self.copy_subs = copy_subs
        self.running = False      # False while planning; True once the moves start
        # (kept unit id, language) -> folded paths of the subtitle copies planned for it
        self.planned: Dict[Tuple[str, str], List[str]] = {}
        self.copied: Set[str] = set()     # folded paths of subtitle copies made this run
        self.taken: Set[str] = set()      # folded movie-folder paths this run will create

    # -- subtitles that go along to the kept copy ---------------------------

    def _missing_subs(self, unit: Dict[str, Any], kept: Sequence[str]) -> Set[str]:
        have: Set[str] = set()
        for k in kept:
            have |= _sub_langs(self.units.get(k) or {})
        return _sub_langs(unit) - have

    def _langs_ready(self, target: str, langs: Set[str]) -> bool:
        """Planned (while planning) or done (while running) for every language."""
        for lang in langs:
            paths = self.planned.get((target, lang))
            if not paths:
                return False
            if self.running and not all(p in self.copied for p in paths):
                return False
        return True

    def _free_name(self, folder: str, name: str) -> Optional[str]:
        base, ext = os.path.splitext(name)
        for n in range(1, 10):
            cand = name if n == 1 else "{}.{}{}".format(base, n, ext)
            rel = folder + "/" + cand if folder else cand
            try:
                path = safe_join_src(self.library, rel)   # the kept copy's own stem
            except ValueError:
                return None
            if _fold(path) in self.taken or rel in self.index or os.path.lexists(path):
                continue
            return rel
        return None

    def plan_subtitles(self, op: Dict[str, Any]) -> Tuple[Optional[str], List[Dict[str, Any]]]:
        """(problem, copy operations) that put a removed copy's extra subtitles next to the
        kept copy. No problem and no copies when nothing needs copying."""
        unit_id = op.get("unit_id") or ""
        unit = self.units.get(unit_id)
        kept = [k for k in self.keepers.get(unit_id, []) if k in self.units]
        if not self.copy_subs or not unit or not kept:
            return None, []
        target = kept[0]
        planned_langs = {lang for (k, lang) in self.planned if k == target}
        missing = self._missing_subs(unit, kept) - planned_langs
        keeper = self.units[target]
        if not missing or not keeper.get("videos"):
            return None, []
        if not self._same_length(unit_id, target):
            if unit_id in self.approved:
                return None, []         # approved: the subtitles go to holding with the copy
            return ("this copy has subtitle files the kept copy does not have, and its length "
                    "differs, so they might not fit the kept copy"), []
        kvid = keeper["videos"][0]["relpath"]
        folder = _folder_of(kvid)
        stem = os.path.splitext(kvid.rsplit("/", 1)[-1])[0]
        own = [os.path.splitext(v["relpath"].rsplit("/", 1)[-1])[0]
               for v in unit.get("videos") or []]
        copies: List[Dict[str, Any]] = []
        names: Set[str] = set()
        for sub in sorted(unit.get("subtitles") or [], key=lambda s: s["relpath"]):
            lang = (sub.get("sub_lang") or "?").casefold()
            if lang not in missing:
                continue
            name = _sub_target_name(sub, stem, own)
            rel = None
            base, ext = os.path.splitext(name)
            for n in range(1, 10):          # also keep this copy's own names apart
                cand = name if n == 1 else "{}.{}{}".format(base, n, ext)
                if cand.casefold() in names:
                    continue
                rel = self._free_name(folder, cand)
                if rel is not None and rel.rsplit("/", 1)[-1] == cand:
                    break
                rel = None
            if rel is None:
                return "its subtitles could not get a free name next to the kept copy", []
            names.add(rel.rsplit("/", 1)[-1].casefold())
            copies.append({"action": "copy", "category": "subtitle", "src": sub["relpath"],
                           "lib_dst": rel, "unit_id": unit_id, "keeper_id": target,
                           "lang": lang, "reason": "subtitles kept with the copy that stays",
                           "for_rel": op.get("src") or ""})
        return None, copies

    def _same_length(self, unit_id: str, other_id: str) -> bool:
        """True when two copies are close enough in length to share subtitles."""
        mine = ((self.units.get(unit_id) or {}).get("probe") or {}).get("duration_s")
        theirs = ((self.units.get(other_id) or {}).get("probe") or {}).get("duration_s")
        return bool(mine and theirs and abs(mine - theirs) <= SUB_COPY_GAP_S)

    def reserve(self, moves: Sequence["Move"]) -> None:
        for m in moves:
            key = (m.op.get("keeper_id") or "", m.op.get("lang") or "?")
            self.planned.setdefault(key, []).append(_fold(m.dst))
            self.taken.add(_fold(m.dst))

    def unreserve(self, moves: Sequence["Move"]) -> None:
        for m in moves:
            key = (m.op.get("keeper_id") or "", m.op.get("lang") or "?")
            paths = self.planned.get(key, [])
            if _fold(m.dst) in paths:
                paths.remove(_fold(m.dst))
            if not paths:
                self.planned.pop(key, None)
            self.taken.discard(_fold(m.dst))

    def note_done(self, move: "Move") -> None:
        """Called by run_moves after each successful move or copy."""
        if move.action == "copy":
            self.copied.add(_fold(move.dst))

    def _copy_problem(self, op: Dict[str, Any], src: str,
                      dst: str) -> Tuple[Optional[str], str, int]:
        rel = op.get("src") or ""
        if os.path.islink(src):
            return "the subtitle file is a shortcut (symbolic link)", "file", 0
        if not _strictly_inside(src, self.library) or not _strictly_inside(dst, self.library):
            return "it is not inside the movie folder", "file", 0
        if not os.path.isfile(src):
            return "the subtitle file is no longer there", "file", 0
        if os.path.lexists(dst) or os.path.lexists(dst + PARTIAL_SUFFIX):
            return "a file with the new name is already next to the kept copy", "file", 0
        target = op.get("keeper_id") or ""
        if not self._videos_ok(target):
            return "the copy that would be kept is missing or changed since the scan", "file", 0
        try:
            kvid = safe_join_src(self.library, self.units[target]["videos"][0]["relpath"])
        except (KeyError, IndexError, ValueError):
            return "the copy that would be kept is missing", "file", 0
        if _fold(os.path.dirname(dst)) != _fold(os.path.dirname(kvid)):
            return "it would not land next to the kept copy", "file", 0
        problem = _check_file(src, rel, self.index)
        if problem is not None:
            return problem, "file", 0
        return None, "file", int((self.index.get(rel) or {}).get("size", 0))

    def _videos_ok(self, unit_id: str) -> bool:
        unit = self.units.get(unit_id)
        if not unit or not unit.get("videos"):
            return False
        for video in unit["videos"]:
            try:
                path = safe_join_src(self.library, video["relpath"])
            except ValueError:
                return False
            if _check_file(path, video["relpath"], self.index) is not None:
                return False
        return True

    def paths(self, op: Dict[str, Any]) -> Tuple[str, str]:
        """(src, dst) absolute paths; raises ValueError for unsafe plan paths."""
        rel = op.get("src") or ""
        src = safe_join_src(self.library, rel)
        if op.get("action") == "copy":
            return src, safe_join_src(self.library, op.get("lib_dst") or "")
        dst = safe_join_src(self.run_dir, op.get("dst") or rel)
        return src, dst

    def check(self, op: Dict[str, Any], src: str, dst: str) -> Tuple[Optional[str], str, int]:
        """(problem or None, kind, size) for one operation, against the drive as it is now."""
        if op.get("action") == "copy":
            return self._copy_problem(op, src, dst)
        rel = op.get("src") or ""
        if os.path.islink(src):
            return "it is a shortcut (symbolic link)", "file", 0
        if not _strictly_inside(src, self.library):
            return "it is not inside the movie folder", "file", 0
        if not _strictly_inside(dst, self.run_dir):
            return "its place in the holding folder is not inside this run's folder", "file", 0
        if not os.path.lexists(src):
            return "it is no longer there", "file", 0
        if os.path.lexists(dst):
            return "something with the same name is already in the holding folder", "file", 0
        if os.path.isdir(src):
            kind = "folder"
            problem, size = _check_folder(src, rel, self.index, self.skipped)
        else:
            kind = "file"
            problem = _check_file(src, rel, self.index)
            size = int((self.index.get(rel) or {}).get("size", 0))
        if problem is None and op.get("category") == "duplicate":
            problem = self._duplicate_problem(op, rel, kind)
        return problem, kind, size

    def _duplicate_problem(self, op: Dict[str, Any], rel: str, kind: str) -> Optional[str]:
        unit_id = op.get("unit_id") or ""
        kept = self.keepers.get(unit_id, [])
        unit = self.units.get(unit_id) or {}
        if not kept:
            return "the plan does not say which copy is kept"
        if any(k in self.removing for k in kept):
            return "the copy that would be kept is also marked to go"
        if not all(self._videos_ok(k) for k in kept):
            return "the copy that would be kept is missing or changed since the scan"
        if not self._videos_ok(unit_id):
            return "this copy's video is missing or changed since the scan"
        kept_videos = [v["relpath"] for k in kept for v in self.units[k]["videos"]]
        if any(v == rel or v.startswith(rel + "/") for v in kept_videos):
            return "the copy that would be kept is inside it"
        if kind == "file":
            # In a folder shared with the kept copy, only the removed copy's video moves;
            # its .nfo, artwork and subtitles may really belong to the kept copy.
            folder = _folder_of(rel)
            shares = any(_folder_of(v) == folder for v in kept_videos)
            own_videos = {v["relpath"] for v in unit.get("videos") or []}
            if shares and rel not in own_videos:
                return "it may belong to the copy that is kept (same folder)"
        missing = self._missing_subs(unit, kept)
        if (missing and self.copy_subs and unit_id in self.approved
                and not self._same_length(unit_id, kept[0])):
            missing = set()             # approved: its subtitles go to holding with it
        if missing and not (self.copy_subs and self._langs_ready(kept[0], missing)):
            if self.running and self.copy_subs:
                return "its subtitles could not be copied to the kept copy"
            return "this copy has subtitle files the kept copy does not have"
        return None


def _plan_copies(checker: _Checker, op: Dict[str, Any]) -> Tuple[Optional[str], List[Move]]:
    """(problem, subtitle copies) to make before this duplicate copy moves."""
    problem, copy_ops = checker.plan_subtitles(op)
    if problem is not None:
        return problem, []
    copies: List[Move] = []
    for cop in copy_ops:
        try:
            csrc, cdst = checker.paths(cop)
        except ValueError as exc:
            return "its subtitles could not be copied (unsafe name: {})".format(exc), []
        cproblem, _kind, csize = checker.check(cop, csrc, cdst)
        if cproblem is not None:
            return "its subtitles could not be copied to the kept copy ({})".format(cproblem), []
        copies.append(Move(cop, csrc, cdst, "file", csize, action="copy"))
    return None, copies


def limit_moves(ready: Sequence[Move], limit: Optional[int]) -> List[Move]:
    """The first `limit` items to move, each with the subtitle copies it needs.

    --limit counts items going to the holding folder; a copy is never split
    from (or left behind without) the item it belongs to.
    """
    if not limit:
        return list(ready)
    out: List[Move] = []
    pending: List[Move] = []
    count = 0
    for m in ready:
        if m.action == "copy":
            pending.append(m)
            continue
        if count >= limit:
            break
        out.extend(pending)
        pending = []
        out.append(m)
        count += 1
    return out


def preflight(plan: Dict[str, Any], library: str, run_dir: str,
              ops: Iterable[Dict[str, Any]], copy_subs: bool = True) -> Preflight:
    """Check every selected operation against the drive as it is NOW.

    A duplicate copy whose subtitles must go along to the kept copy is preceded
    in `ready` by the subtitle copies ("copy" moves) it depends on.
    """
    ops = list(ops)
    checker = _Checker(plan, library, run_dir, ops, copy_subs=copy_subs)
    result = Preflight(checker=checker)
    dsts: Set[str] = set()
    for op in ops:
        rel = op.get("src") or ""
        cat = op.get("category", "")
        name = rel.rsplit("/", 1)[-1]
        if name.casefold() in SYSTEM_NAMES or name.startswith("._"):
            result.system_files += 1
            continue
        try:
            src, dst = checker.paths(op)
        except ValueError as exc:
            result.skipped.append(Skip(rel, cat, "unsafe path in the plan ({})".format(exc)))
            continue
        copies: List[Move] = []
        problem: Optional[str] = None
        kind, size = "file", 0
        if cat == "duplicate" and os.path.lexists(src):
            problem, copies = _plan_copies(checker, op)
            checker.reserve(copies)
        if problem is None:
            problem, kind, size = checker.check(op, src, dst)
        if problem is None and _fold(dst) in dsts:
            problem = "two items would get the same name in the holding folder"
        if problem is not None:
            checker.unreserve(copies)
            result.skipped.append(Skip(rel, cat, problem))
            continue
        dsts.add(_fold(dst))
        result.ready.extend(copies)
        result.ready.append(Move(op, src, dst, kind, size))
    return result


def check_locations(plan: Dict[str, Any], library: str, holding: str) -> None:
    """Whole-run safety checks. Raises ApplyError when the run must not start."""
    if not os.path.isdir(library):
        raise ApplyError("The movie folder is not available: {}\nIs the drive connected?"
                         .format(library))
    planned = plan.get("root") or ""
    if _fold(planned) != _fold(library):
        raise ApplyError("This plan was made for a different folder:\n  plan:   {}\n  given:  {}"
                         .format(planned, library))
    if is_inside(holding, library):
        raise ApplyError("The holding folder would be inside the movie folder: {}\n"
                         "(This happens when the movie folder is the top of a drive. Put the "
                         "movies in a folder on that drive and scan that folder instead.)"
                         .format(holding))
    if is_inside(library, holding):
        raise ApplyError("The movie folder is inside the holding folder: {}".format(holding))
    parent = holding
    while not os.path.exists(parent):
        nxt = os.path.dirname(parent)
        if nxt == parent:
            raise ApplyError("The holding folder's drive was not found: {}".format(holding))
        parent = nxt
    if os.stat(parent).st_dev != os.stat(library).st_dev:
        raise ApplyError("The holding folder is on a different drive than the movie folder:\n"
                         "  {}\nMoving there would copy every file. Plex Fixer only moves "
                         "within one drive.".format(holding))


# ---------------------------------------------------------------------------
# Doing it
# ---------------------------------------------------------------------------

def _write_line(fh, record: Dict[str, Any]) -> None:
    """Append one record to the undo list and make sure it is on disk."""
    try:
        fh.write(json.dumps(record, ensure_ascii=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    except OSError as exc:
        raise ApplyError("The undo list could not be written ({}). Stopped so that every "
                         "move stays on the list.".format(exc.strerror or exc))


def _holding_readme(holding: str) -> None:
    path = os.path.join(holding, README_NAME)
    if os.path.exists(path):
        return
    text = (
        "This folder was made by Plex Fixer.\n\n"
        "It holds duplicate copies, junk and sample files that were moved out of your movie\n"
        "folder. Nothing was deleted. Each run (a clean-up, tidy-up, TV, artwork, TV split,\n"
        "intake or info files run) has its own dated folder with an undo list\n"
        "(" + JOURNAL_NAME + " for a clean-up, plex-fixer-<kind>-undo.jsonl for the others).\n\n"
        "1. Check that your movies still play in Plex.\n"
        "2. To put everything from a run back (any kind), run this in Terminal:\n"
        "   " + command_line("undo", "<that run's folder>", "--yes") + "\n"
        "   (or double-click 'Undo a clean-up.command' in the Plex Fixer folder and choose\n"
        "   that run's folder). Undo the newest run first.\n"
        "3. When you are happy, delete the run folder yourself to free the space.\n")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    except OSError:
        pass


def write_plexignore(holding: str, library: str) -> Optional[str]:
    """Keep Plex out of a holding folder that is inside the library.

    Only when `holding` is strictly inside `library` (never the library itself, and
    never a folder that holds the library): writes PLEXIGNORE_TEXT to
    <holding>/.plexignore, unless something with that name is already there (it is
    never replaced). Returns the path written, or None when nothing was needed.
    Raises OSError when it could not be written; a half-written file this call made
    is taken away again, so the next run tries again. Call it after the holding
    folder exists and before anything goes into it (plexfixer.tv can use it too).
    """
    if not _strictly_inside(holding, library):
        return None
    path = os.path.join(holding, PLEXIGNORE_NAME)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        return None                   # the user's own, or one an earlier run wrote
    written = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(PLEXIGNORE_TEXT)
            fh.flush()
            os.fsync(fh.fileno())
        written = True
    finally:
        if not written:               # an error or Ctrl-C: never leave a half-written one
            try:
                os.remove(path)       # only the file this call just made
            except OSError:
                pass
    return path


def protect_holding(holding: str, library: str, out: Callable[[str], None] = print) -> None:
    """write_plexignore for a run that is about to fill the holding folder.

    Raises ApplyError when the file is needed but could not be written, so that
    nothing goes where Plex would show it.
    """
    try:
        written = write_plexignore(holding, library)
    except OSError as exc:
        raise ApplyError("The holding folder is inside the movie folder, and the {} file that "
                         "keeps Plex out of it could not be written: {} ({}). Nothing was moved "
                         "or renamed.".format(PLEXIGNORE_NAME, holding, exc.strerror or exc))
    if written:
        out("The holding folder is inside the movie folder, so it got a {} file: Plex leaves "
            "it out of the library.".format(PLEXIGNORE_NAME))


def make_run_dir(holding: str, now: Optional[datetime.datetime] = None) -> str:
    """The dated folder a run would use (not created; claim_run_dir makes it for real).

    Only a guess for previews: another run may take the name a moment later.
    """
    base = os.path.join(holding, _now_stamp(now) + " cleanup")
    path, n = base, 2
    while os.path.exists(path):
        path, n = "{} ({})".format(base, n), n + 1
    return path


MAX_RUN_DIR_TRIES = 1000


def claim_run_dir(wanted: str):
    """Claim a run folder for this run alone: (run folder, its undo list opened for writing).

    `wanted` is the name make_run_dir picked. The undo list is created with
    open(..., "x"), which either makes the file or fails, so whoever creates it
    owns the folder. Two runs sharing one holding folder (e.g. "Movies" and
    "Movies 4K" side by side) in the same second therefore never share a run
    folder or an undo list: the later one moves on to " (2)", " (3)" ...
    """
    m = _RUN_NUMBER.search(wanted)
    base = wanted[:m.start()] if m else wanted
    n = int(m.group(1)) if m else 1
    path = wanted
    for _ in range(MAX_RUN_DIR_TRIES):
        try:
            os.makedirs(path, exist_ok=True)
            return path, open(os.path.join(path, JOURNAL_NAME), "x", encoding="utf-8")
        except FileExistsError:             # another run's folder (or not a folder): next name
            n += 1
            path = "{} ({})".format(base, n)
        except OSError as exc:
            raise ApplyError("The run folder or its undo list could not be made: {} ({}). "
                             "Nothing was moved.".format(path, exc.strerror or exc))
    raise ApplyError("No free run folder name was found next to {}. Nothing was moved."
                     .format(wanted))


def _rebase_moves(moves: Sequence[Move], old_run: str, new_run: str) -> None:
    """Point the holding-folder side of each move at the run folder actually claimed."""
    if old_run == new_run:
        return
    for m in moves:
        if m.action != "copy":
            m.dst = os.path.join(new_run, os.path.relpath(m.dst, old_run))


class _StopFlag:
    """While active, Ctrl-C only asks the loop to stop before the next move."""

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


def _rename_excl(src: str, dst: str) -> None:
    """Rename that never replaces anything at dst (raises FileExistsError then).

    Uses tidy's renamex_np(RENAME_EXCL) on macOS; on a drive that cannot do that
    (an SMB share) or elsewhere it checks first and then renames.
    """
    from .tidy import _rename           # late: tidy imports this module
    _rename(src, dst)


def _park(path: str, run_dir: str, rel: str) -> Optional[str]:
    """Move a file Plex Fixer made in the movie folder into the run folder (never delete)."""
    try:
        target = safe_join_src(os.path.join(run_dir, UNDONE_DIR), rel)
    except ValueError:
        target = os.path.join(run_dir, UNDONE_DIR, os.path.basename(path))
    base, n = target, 2
    while os.path.lexists(target):
        target, n = "{} ({})".format(base, n), n + 1
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        _rename_excl(path, target)
    except OSError:
        return None
    return target


def _copy_subtitle(src: str, dst: str, run_dir: str, rel: str) -> Optional[str]:
    """Copy src to dst under a temporary name, then rename; never over an existing file.

    Returns a note when the final rename reported an error but did happen
    (a lost network reply), else None.
    """
    tmp = dst + PARTIAL_SUFFIX
    if os.path.lexists(dst) or os.path.lexists(tmp):
        raise FileExistsError(17, "a file with that name is already there")
    try:
        shutil.copyfile(src, tmp, follow_symlinks=False)
        size = os.path.getsize(tmp)
        if size != os.path.getsize(src):
            raise OSError(5, "the copy came out a different size")
        if os.path.lexists(dst):
            raise FileExistsError(17, "a file with that name appeared")
        try:
            _rename_excl(tmp, dst)
        except FileExistsError:
            raise
        except OSError:
            # Did the rename happen anyway (e.g. a lost network reply)?
            if (not os.path.lexists(tmp) and os.path.isfile(dst) and not os.path.islink(dst)
                    and os.path.getsize(dst) == size):
                return "confirmed after an error"
            raise
        return None
    except OSError:
        if os.path.lexists(tmp):
            _park(tmp, run_dir, rel + PARTIAL_SUFFIX)
        raise


def run_moves(moves: List[Move], run_dir: str, header: Dict[str, Any],
              checker: Optional[_Checker] = None,
              progress: Optional[Callable[[int, int], None]] = None,
              on_run_dir: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """Move each item with os.rename (or copy a subtitle), with a write-ahead undo list.

    The run folder is claimed here (claim_run_dir): when another run took the
    name since make_run_dir picked it, the next free " (n)" name is used and
    every move is pointed there (result["run_dir"]; on_run_dir(path) is told
    before anything moves).
    """
    claimed, fh = claim_run_dir(run_dir)
    if claimed != run_dir:
        _rebase_moves(moves, run_dir, claimed)
        if checker is not None and hasattr(checker, "run_dir"):
            checker.run_dir = claimed
        header = dict(header, run_dir=claimed) if "run_dir" in header else header
        run_dir = claimed
    if on_run_dir is not None:
        on_run_dir(run_dir)
    journal = os.path.join(run_dir, JOURNAL_NAME)
    if checker is not None and hasattr(checker, "running"):
        checker.running = True              # re-checks now need finished subtitle copies
    moved: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []
    interrupted = False
    with fh, _StopFlag() as stop:
        _write_line(fh, dict(header, type="header", version=JOURNAL_VERSION))
        for i, move in enumerate(moves, 1):
            if stop.requested:
                interrupted = True
                break
            if checker is not None:             # re-check right before the move
                problem, _kind, _size = checker.check(move.op, move.src, move.dst)
                if problem is not None:
                    failed.append({"src": move.src, "reason": problem})
                    continue
            record = {"i": i, "rel": move.relpath, "hold_rel": move.hold_rel,
                      "src": move.src, "dst": move.dst, "kind": move.kind, "size": move.size,
                      "category": move.category, "reason": move.op.get("reason", "")}
            if move.action == "copy":
                lib_dst = move.op.get("lib_dst") or ""
                # for_rel: the removed copy this subtitle belongs to (undo needs it back first)
                record.update(action="copy", hold_rel="", lib_dst=lib_dst,
                              for_rel=move.op.get("for_rel") or "")
                _write_line(fh, dict(record, type="intent"))
                try:
                    note = _copy_subtitle(move.src, move.dst, run_dir, lib_dst)
                except OSError as exc:
                    _write_line(fh, {"type": "abandoned", "i": i})
                    failed.append({"src": move.src, "reason": "could not copy the subtitle next "
                                   "to the kept copy ({})".format(exc.strerror or exc)})
                    continue
                _write_line(fh, dict(record, type="move", **({"note": note} if note else {})))
                moved.append(record)
                if checker is not None and hasattr(checker, "note_done"):
                    checker.note_done(move)
                continue
            _write_line(fh, dict(record, type="intent"))
            try:
                os.makedirs(os.path.dirname(move.dst), exist_ok=True)
                if os.path.lexists(move.dst):
                    raise FileExistsError(17, "the holding folder already has it")
                _rename_excl(move.src, move.dst)   # only ever into this run's own folder
            except OSError as exc:
                # Did the rename happen anyway (e.g. a lost network reply)? Never when
                # something was already there: that is someone else's file.
                if (not isinstance(exc, FileExistsError) and os.path.lexists(move.dst)
                        and not os.path.lexists(move.src)):
                    _write_line(fh, dict(record, type="move", note="confirmed after an error"))
                    moved.append(record)
                else:
                    _write_line(fh, {"type": "abandoned", "i": i})
                    failed.append({"src": move.src, "reason": "could not move it ({})".format(
                        exc.strerror or exc)})
                continue
            _write_line(fh, dict(record, type="move"))
            moved.append(record)
            if progress:
                progress(i, len(moves))
    return {"moved": moved, "failed": failed, "interrupted": interrupted, "journal": journal,
            "run_dir": run_dir}


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def _summarize_skips(skipped: List[Skip], out: Callable[[str], None]) -> None:
    by_reason: Dict[str, List[Skip]] = {}
    for s in skipped:
        by_reason.setdefault(s.reason, []).append(s)
    for reason, items in sorted(by_reason.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        out("    {} skipped: {}".format(len(items), reason))
        for s in items[:3]:
            out("        e.g. {}".format(s.relpath))


def _capped(items: Sequence[Dict[str, Any]], cap: int = PREVIEW_CAP) -> List[Dict[str, Any]]:
    return list(items[:cap])


def _move_item(m: "Move") -> Dict[str, Any]:
    """One planned move as the Mac app's preview shows it (paths as in the plan)."""
    copy = m.action == "copy"
    return {"src": m.relpath, "dst": (m.op.get("lib_dst") or "") if copy else m.hold_rel,
            "reason": m.op.get("reason", ""), "category": m.category, "size_bytes": int(m.size),
            "unit_id": m.op.get("unit_id"), "action": "copy_subtitle" if copy else "to_holding",
            "kind": m.kind}


def _skip_item(s: "Skip") -> Dict[str, Any]:
    return {"src": s.relpath, "category": s.category, "reason": s.reason}


def _int_size(rec: Dict[str, Any]) -> int:
    size = rec.get("size", 0)
    return size if isinstance(size, int) and not isinstance(size, bool) and size > 0 else 0


def apply_plan(report: str, yes: bool = False, categories: Sequence[str] = STAGE1_CATEGORIES,
               limit: Optional[int] = None, library: Optional[str] = None,
               holding: Optional[str] = None, now: Optional[datetime.datetime] = None,
               out: Callable[[str], None] = print, copy_subs: bool = True,
               exclude: Any = None, details: Optional[Dict[str, Any]] = None,
               progress: Optional[Callable[[int, int], None]] = None) -> int:
    """Stage 1: show (dry run) or do the moves to the holding folder. Returns an exit code.

    copy_subs: put a removed copy's extra subtitles next to the kept copy first
    (otherwise such a copy is left alone).
    exclude: a --exclude file path, or a collection of unit ids / plan paths; those
    operations are left alone and listed as such.
    details: filled with what the Mac app's "done" event reports (preview items,
    run folder, undo list, result file ...).
    progress: progress(done, total) during the moves (instead of the terminal line).
    """
    details = {} if details is None else details
    plan_path, plan = load_plan(report)
    excluded_keys = (read_exclude_list(exclude) if isinstance(exclude, str)
                     else _exclude_keys(exclude or ()))
    library = os.path.abspath(library or plan.get("root") or "")
    holding = os.path.abspath(holding or plan.get("holding_dir") or "")
    check_locations(plan, library, holding)
    run_dir = make_run_dir(holding, now)
    excluded = [op for op in select_ops(plan, categories) if is_excluded(op, excluded_keys)]
    pre = preflight(plan, library, run_dir, select_ops(plan, categories, exclude=excluded_keys),
                    copy_subs=copy_subs)
    pre.skipped.extend(Skip(op.get("src") or "", op.get("category", ""), EXCLUDED_REASON)
                       for op in excluded)
    moves = limit_moves(pre.ready, limit)
    to_hold = [m for m in moves if m.action != "copy"]
    copies = [m for m in moves if m.action == "copy"]
    by_cat: Dict[str, List[Move]] = {}
    for m in to_hold:
        by_cat.setdefault(m.category, []).append(m)
    total = sum(m.size for m in to_hold)
    out("Plex Fixer - clean-up (stage 1) for {}".format(library))
    out("Plan: {}".format(plan_path))
    out("")
    labels = {"duplicate": "duplicate copies", "junk": "junk files", "sample": "sample clips",
              "leftover": "folders with no movie in them"}
    for cat in categories:
        items = by_cat.get(cat, [])
        out("  {:>5}  {}  ({})".format(len(items), labels.get(cat, cat),
                                       human_size(sum(m.size for m in items))))
    out("  Total: {} items, {}".format(len(to_hold), human_size(total)))
    if copies:
        out("")
        out("  {} subtitle files are first copied next to the kept copy (renamed so Plex "
            "finds them):".format(len(copies)))
        for m in copies[:10]:
            out("    {}  ->  {}".format(m.relpath, m.op.get("lib_dst")))
        if len(copies) > 10:
            out("    ... and {} more".format(len(copies) - 10))
    if pre.system_files:
        out("  ({} hidden system files such as .DS_Store are left alone; the computer "
            "re-creates them anyway.)".format(pre.system_files))
    if pre.skipped:
        out("")
        out("  Left alone ({}):".format(len(pre.skipped)))
        _summarize_skips(pre.skipped, out)
    out("")
    out("Everything goes to: {}".format(run_dir))
    counts = {"items": len(to_hold), "bytes": total, "subtitle_copies": len(copies),
              "skipped": len(pre.skipped), "excluded": len(excluded),
              "system_files": pre.system_files,
              "by_category": {cat: {"items": len(by_cat.get(cat, [])),
                                    "bytes": sum(m.size for m in by_cat.get(cat, []))}
                              for cat in categories}}
    details.update(report_dir=os.path.dirname(plan_path), plan=plan_path, holding_dir=holding,
                   preview=not yes, run_dir=None, journal=None, result=None, summary=counts)
    if not yes:
        out("")
        out("This was a dry run. Nothing was moved.")
        out("To do it, run the same command with --yes.")
        details.update(preview_items=_capped([_move_item(m) for m in moves]),
                       preview_total=len(moves), skipped_items=_capped(
                           [_skip_item(s) for s in pre.skipped]), finished=True)
        return EXIT_OK
    if not moves:
        out("Nothing to move.")
        details.update(skipped_items=_capped([_skip_item(s) for s in pre.skipped]),
                       finished=True)
        return EXIT_OK
    try:
        os.makedirs(holding, exist_ok=True)
    except OSError as exc:
        raise ApplyError("The holding folder could not be created: {} ({}). Nothing was moved."
                         .format(holding, exc.strerror or exc))
    protect_holding(holding, library, out)      # before anything goes into it
    _holding_readme(holding)
    header = {"library": library, "holding": holding, "run_dir": run_dir, "plan": plan_path,
              "created_at": (now or datetime.datetime.now()).isoformat(timespec="seconds"),
              "items": len(to_hold), "subtitle_copies": len(copies), "bytes": total}

    def tty_progress(i: int, n: int) -> None:
        if sys.stderr.isatty():
            sys.stderr.write("\r  moved {} of {}".format(i, n))
            sys.stderr.flush()

    details.update(run_dir=run_dir, journal=os.path.join(run_dir, JOURNAL_NAME))
    wanted_run_dir = run_dir

    def claimed(path: str) -> None:
        """run_moves made its own run folder (another run may have taken the name)."""
        nonlocal run_dir
        run_dir = path
        header["run_dir"] = path
        details.update(run_dir=path, journal=os.path.join(path, JOURNAL_NAME))
        if path != wanted_run_dir:
            out("(Another clean-up took that folder name a moment ago, so this one uses: {})"
                .format(path))
    try:
        result = run_moves(moves, run_dir, header, pre.checker, progress or tty_progress,
                           on_run_dir=claimed)
    except ApplyError as exc:
        raise ApplyError("{}\nAnything already moved is on the undo list. To put it back:\n  {}"
                         .format(exc, command_line("undo", run_dir, "--yes")))
    if progress is not None:
        if not result["interrupted"]:
            progress(len(moves), len(moves))
    elif sys.stderr.isatty():
        sys.stderr.write("\n")
    held = [r for r in result["moved"] if r.get("action") != "copy"]
    copied = [r for r in result["moved"] if r.get("action") == "copy"]
    moved_bytes = sum(r["size"] for r in held)
    summary = {"header": header, "moved": len(held), "moved_bytes": moved_bytes,
               "subtitles_copied": [{"from": r["rel"], "to": r["lib_dst"]} for r in copied],
               "failed": result["failed"], "interrupted": result["interrupted"],
               "skipped": [s.__dict__ for s in pre.skipped], "journal": result["journal"]}
    written: List[str] = []
    for folder in (run_dir, os.path.dirname(plan_path)):
        try:
            with open(os.path.join(folder, RESULT_NAME), "w", encoding="utf-8") as fh:
                json.dump(summary, fh, indent=2, ensure_ascii=False)
            written.append(os.path.join(folder, RESULT_NAME))
        except OSError:
            pass
    counts.update(moved=len(held), moved_bytes=moved_bytes, subtitles_copied=len(copied),
                  failed=len(result["failed"]), interrupted=result["interrupted"])
    details.update(journal=result["journal"], result=written[0] if written else None,
                   report_result=os.path.join(os.path.dirname(plan_path), RESULT_NAME)
                   if os.path.join(os.path.dirname(plan_path), RESULT_NAME) in written else None,
                   failed_items=_capped(result["failed"]),
                   skipped_items=_capped([_skip_item(s) for s in pre.skipped]))
    if result["interrupted"]:
        details["message"] = ("Stopped early. Everything moved so far is on the undo list, so "
                              "it can be put back.")
    else:
        details["finished"] = True
    out("")
    if copied:
        out("Copied {} subtitle files next to the kept copies.".format(len(copied)))
    out("Moved {} items ({}) to the holding folder.".format(len(held), human_size(moved_bytes)))
    if result["failed"]:
        out("{} were left where they were:".format(len(result["failed"])))
        for f in result["failed"][:10]:
            out("    {}  ({})".format(f["src"], f["reason"]))
    if result["interrupted"]:
        out("Stopped early (Ctrl-C). Everything moved so far is on the undo list.")
    out("Undo list: {}".format(result["journal"]))
    out("To put everything back:")
    out("  " + command_line("undo", run_dir, "--yes"))
    out("Next: check a few movies in Plex, then delete that folder yourself to free the space.")
    if result["interrupted"]:
        return EXIT_INTERRUPTED
    return EXIT_ERROR if result["failed"] else EXIT_OK


@dataclass
class Journal:
    header: Dict[str, Any]
    moves: List[Dict[str, Any]]      # moved items, plus "pending" intents with no outcome
    bad_lines: List[str]
    run_dir: str                     # where the undo list actually is now
    undone: Set[int] = field(default_factory=set)   # entries an earlier undo already reversed
    path: str = ""                   # the undo list file itself
    abandoned_copies: List[Dict[str, Any]] = field(default_factory=list)  # copies that failed


def _checked_entry(record: Dict[str, Any]) -> int:
    """The entry number of an undo-list record; raises ValueError if the record is damaged."""
    i = record.get("i")
    if isinstance(i, bool) or not isinstance(i, int):
        raise ValueError("no entry number")
    if record.get("type") in ("intent", "move"):
        if not isinstance(record.get("rel"), str):
            raise ValueError("no path")
        if record.get("action") == "copy":
            if not isinstance(record.get("lib_dst"), str):
                raise ValueError("no copy target")
            if not isinstance(record.get("for_rel", ""), str):
                raise ValueError("bad owner")
        elif not isinstance(record.get("hold_rel"), str):
            raise ValueError("no holding path")
        size = record.get("size", 0)
        if isinstance(size, bool) or not isinstance(size, int):
            raise ValueError("no size")
    return i


def read_journal(path: str) -> Journal:
    """Read an undo list (or a run folder holding one).

    Lines that cannot be used (damaged, half-written, unknown, or a second
    entry with the same number) are listed in bad_lines, never guessed at.
    """
    if os.path.isdir(path):
        path = os.path.join(path, JOURNAL_NAME)
    if not os.path.isfile(path):
        raise ApplyError("No undo list ({}) was found there.".format(JOURNAL_NAME))
    header: Dict[str, Any] = {}
    intents: Dict[int, Dict[str, Any]] = {}
    done: Dict[int, Dict[str, Any]] = {}
    closed: Set[int] = set()
    undone: Set[int] = set()
    bad: List[str] = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        lines = fh.read().split("\n")
    for line in lines:
        if not line.strip():
            continue
        try:
            record = json.loads(line)
            kind = record.get("type")
            i = -1 if kind == "header" else _checked_entry(record)
        except (ValueError, TypeError, AttributeError, OverflowError):
            bad.append(line[:120])            # damaged or half-written
            continue
        if kind == "header" and not header:
            header = record
        elif kind == "intent" and i not in intents:
            intents[i] = record
        elif kind == "move" and i not in done:
            done[i] = record
        elif kind == "abandoned":
            closed.add(i)
        elif kind == "undone":
            undone.add(i)
        else:
            bad.append(line[:120])            # unknown, or a second entry with that number
    if not header:
        raise ApplyError("The undo list has no header; it was not made by Plex Fixer.")
    moves = []
    abandoned_copies = []
    for i in sorted(set(intents) | set(done)):
        if i in done:
            moves.append(done[i])
        elif i not in closed:
            moves.append(dict(intents[i], pending=True))
        elif intents[i].get("action") == "copy":
            abandoned_copies.append(intents[i])
    real = os.path.realpath(path)
    return Journal(header, moves, bad, os.path.dirname(real), undone, real, abandoned_copies)


def _copy_taken_out(journal: Journal, rec: Dict[str, Any]) -> bool:
    """True if an earlier undo already took this copied subtitle back out.

    Newer undo lists say so ("undone"); for older ones the taken-out file
    itself is the proof, in the run folder's taken-back-out folder.
    """
    if rec.get("i") in journal.undone:
        return True
    try:
        parked = safe_join_src(os.path.join(journal.run_dir, UNDONE_DIR), rec["lib_dst"])
    except (KeyError, ValueError, TypeError):
        return False
    return os.path.lexists(parked)


def _in_or_under(rel: str, roots: Set[str]) -> bool:
    """True if the (case-folded) relative path rel is one of roots or inside one."""
    parts = rel.split("/")
    return any("/".join(parts[:k]) in roots for k in range(1, len(parts) + 1))


_RUN_NUMBER = re.compile(r" \((\d+)\)$")


def _run_order(journal: Journal) -> Tuple[str, int]:
    """Sort key for runs: start time, then the " (2)" make_run_dir adds in the same second."""
    m = _RUN_NUMBER.search(os.path.basename(journal.run_dir))
    return str(journal.header.get("created_at") or ""), int(m.group(1)) if m else 1


def _library_name(journal: Journal) -> str:
    """The movie folder's own name (also for a run made on Windows, with backslashes)."""
    lib = str(journal.header.get("library") or "").rstrip("/\\")
    return re.split(r"[\\/]", lib)[-1].casefold()


def _same_bytes(a: str, b: str) -> bool:
    """True if a and b are regular files (not links) with exactly the same content."""
    try:
        if os.path.islink(a) or os.path.islink(b) or not os.path.isfile(a) \
                or not os.path.isfile(b) or os.path.getsize(a) != os.path.getsize(b):
            return False
        with open(a, "rb") as fa, open(b, "rb") as fb:
            while True:
                x, y = fa.read(1 << 16), fb.read(1 << 16)
                if x != y:
                    return False
                if not x:
                    return True
    except OSError:
        return False


@dataclass
class _Newer:
    """What NEWER clean-up runs of the same movie folder left (case-folded relative names)."""
    owned: Set[str] = field(default_factory=set)    # copied subtitles they have not taken out
    listed: Set[str] = field(default_factory=set)   # every name they copied to
    moved: Set[str] = field(default_factory=set)    # items they moved and did not put back


def _newer_runs(journal: Journal) -> _Newer:
    """Read the other runs in the same holding folder that are newer than this one.

    This matters after a run was undone and the clean-up was then run again:
    both runs list the same names.

    - A subtitle copy never goes over an existing file. So if a newer run
      copied to a name, this run's copy was gone by then, and what is there
      now is not this run's.
    - An item a newer run moved must have been put back first.

    Only runs of the same movie folder count. Movie folders that share a
    holding folder sit side by side, so they have different folder names;
    comparing the name also works when the drive is reached by another path.
    When in doubt a run counts as newer, so undo errs on leaving files alone.
    """
    found = _Newer()
    holding = os.path.dirname(journal.run_dir)
    own = _fold(journal.run_dir)
    mine = _run_order(journal)
    library = _library_name(journal)
    try:
        names = os.listdir(holding)
    except OSError:
        return found
    for name in names:
        other = os.path.join(holding, name)
        try:
            if _fold(other) == own or not os.path.isfile(os.path.join(other, JOURNAL_NAME)):
                continue
            theirs = read_journal(other)
            if library and _library_name(theirs) and _library_name(theirs) != library:
                continue                      # another movie folder's run
            when = _run_order(theirs)
            if mine[0] and when[0] and when < mine:
                continue                      # an older run
            for rec in theirs.moves:
                if rec.get("action") == "copy":
                    target = rec["lib_dst"].casefold()
                    found.listed.add(target)
                    if not _copy_taken_out(theirs, rec):
                        found.owned.add(target)
                elif rec.get("i") not in theirs.undone:
                    found.moved.add(rec["rel"].casefold())
        except Exception:                     # noqa: BLE001 - another run's list is a hint only
            continue
    return found


def _later_runs_hint(journal: Journal) -> str:
    """"undo the later runs (tidy-up / clean-up) first", naming the later runs of this
    movie folder that are still in the holding folder and not undone (any kind)."""
    generic = "undo the later runs (tidy-up / clean-up) first"
    try:
        from .cli import _RUN_LABELS, _stamp_of, collect_runs
        mine = (_run_order(journal)[0] or _stamp_of(journal.run_dir))[:19]
        holding = os.path.dirname(journal.run_dir)
        own = _fold(journal.run_dir)
        later = []
        for run in collect_runs(holding, journal.header.get("library") or None):
            if _fold(run["run_dir"]) == own or run.get("undone"):
                continue
            when = str(run.get("created_at") or "")[:19]
            if mine and when and when < mine:
                continue                      # an older run
            later.append("the {} \"{}\"".format(_RUN_LABELS.get(run["kind"], run["kind"]),
                                                 run["name"]))
    except Exception:  # noqa: BLE001 - only a hint
        return generic
    if not later:
        return generic
    names = later[:3]                         # newest first, the order to undo them in
    more = len(later) - len(names)
    return "undo the later runs first (newest first): {}{}".format(
        ", ".join(names), " and {} more".format(more) if more else "")


def _leftovers(run_dir: str) -> List[str]:
    """Items still in a run folder apart from Plex Fixer's own files."""
    keep = {JOURNAL_NAME, RESULT_NAME}
    found = []
    for dirpath, dirnames, filenames in os.walk(run_dir):
        if dirpath == run_dir:
            dirnames[:] = [d for d in dirnames if d != UNDONE_DIR]
        for name in filenames:
            if dirpath == run_dir and name in keep:
                continue
            if name.casefold() in SYSTEM_NAMES or name.startswith("._"):
                continue
            found.append(os.path.relpath(os.path.join(dirpath, name), run_dir))
    return sorted(found)


class _UndoneNotes:
    """Appends an "undone" line to the undo list for each entry undo dealt with.

    Best effort: if the list cannot be written, undo still puts things back
    (and says so). Lines are flushed one by one and synced once at the end; a
    lost line only means a later undo checks the files themselves again.
    """

    def __init__(self, path: str) -> None:
        self.path = path
        self.fh = None
        self.failed = False

    def add(self, rec: Dict[str, Any]) -> None:
        if self.failed:
            return
        try:
            if self.fh is None:
                ends_ok = True
                with open(self.path, "rb") as fh:
                    fh.seek(0, os.SEEK_END)
                    if fh.tell():
                        fh.seek(-1, os.SEEK_END)
                        ends_ok = fh.read(1) == b"\n"
                self.fh = open(self.path, "a", encoding="utf-8")
                if not ends_ok:               # a half-written last line: start a new one
                    self.fh.write("\n")
            self.fh.write(json.dumps({"type": "undone", "i": int(rec["i"])}) + "\n")
            self.fh.flush()
        except (OSError, ValueError, TypeError, KeyError):
            self.failed = True

    def close(self) -> None:
        if self.fh is None:
            return
        try:
            self.fh.flush()
            os.fsync(self.fh.fileno())
        except OSError:
            self.failed = True
        finally:
            try:
                self.fh.close()
            except OSError:
                self.failed = True
            self.fh = None


def undo_run(path: str, yes: bool = False, library: Optional[str] = None,
             out: Callable[[str], None] = print, details: Optional[Dict[str, Any]] = None,
             progress: Optional[Callable[[int, int], None]] = None) -> int:
    """Put back everything one clean-up run moved (newest first). Returns an exit code.

    Items go back first. A subtitle the run copied next to a kept copy is then
    taken back out (into the run folder, never deleted), but only when the
    removed copy it belongs to is back in the movie folder and the subtitle it
    was copied from is there with exactly the same content. So a kept movie
    never loses a subtitle that exists nowhere else in the movie folder, and a
    file this run did not make is never taken.

    details: filled with what the Mac app's "done" event reports.
    progress: progress(done, total) while putting things back.
    """
    details = {} if details is None else details
    journal = read_journal(path)
    run_dir = journal.run_dir
    library = os.path.abspath(library or journal.header.get("library") or "")
    if not os.path.isdir(library):
        raise ApplyError("The movie folder is not available: {}\nIs the drive connected? If it "
                         "has a new name, add --library \"<movie folder>\".".format(library))
    todo: List[Tuple[str, str, Dict[str, Any]]] = []
    # copied subtitles to take out: (paths, entry, the item that must be put back first)
    uncopy: List[Tuple[List[str], Dict[str, Any], Optional[str]]] = []
    partials: List[Tuple[str, Dict[str, Any]]] = []   # leftover half-finished copies
    note_only: List[Dict[str, Any]] = []              # nothing to do; noted so it stays that way
    problems: List[Tuple[str, str]] = []
    n = {k: 0 for k in ("back", "taken_before", "later", "moved_later", "gone_since",
                        "with_kept", "not_found", "kept_gone", "kept_stuck")}
    newer = _newer_runs(journal)
    move_rels = {rec["rel"].casefold() for rec in journal.moves if rec.get("action") != "copy"}
    state: Dict[str, str] = {}                # this run's items: back / todo / stuck / gone
    held: Dict[str, str] = {}                 # where a "todo" item is in the run folder
    hint: Optional[str] = None                # "undo the later runs first ..." (read once)

    def owner_of(rec: Dict[str, Any]) -> Optional[str]:
        """The removed copy (an item of this run) the subtitle copy belongs to."""
        named = rec.get("for_rel") or ""
        if named:
            return named.casefold()
        parts = rec["rel"].casefold().split("/")
        for k in range(len(parts) - 1, 0, -1):    # older lists: the folder it was in
            if "/".join(parts[:k]) in move_rels:
                return "/".join(parts[:k])
        return None

    for rec in reversed(journal.moves):       # each item comes before the subtitles it gave
        undone_before = rec["i"] in journal.undone
        if rec.get("action") == "copy":
            try:
                made = safe_join_src(library, rec["lib_dst"])
                original = safe_join_src(library, rec["rel"])
            except ValueError:
                problems.append((rec["rel"], "the undo list entry is damaged"))
                continue
            partial = made + PARTIAL_SUFFIX
            made_there, partial_there = os.path.lexists(made), os.path.lexists(partial)
            name = rec["lib_dst"].casefold()
            owner = owner_of(rec)
            # an item this run never moved is still in the movie folder
            where = state.get(owner, "back") if owner else "back"
            if name in newer.owned and made_there:
                n["later"] += 1               # the file there now is a newer run's copy
                if not undone_before:
                    note_only.append(rec)
            elif name in newer.listed or _copy_taken_out(journal, rec):
                n["taken_before"] += 1        # gone before; what is there now is not this run's
                if partial_there and name not in newer.listed:
                    partials.append((partial, rec))
                if not undone_before:
                    note_only.append(rec)
            elif _in_or_under(name, newer.moved):
                n["with_kept"] += 1           # a later run moved the kept copy, with this in it
            elif not made_there and not partial_there:
                n["not_found"] += 1           # moved, renamed or deleted since (or never made)
            elif not made_there:
                uncopy.append(([partial], rec, None))   # only a cut-off copy's temporary file
            elif (os.path.islink(made) or not os.path.isfile(made)
                  or os.path.getsize(made) != rec.get("size", -1)):
                problems.append((rec["lib_dst"], "the copied subtitle was changed since; "
                                                 "it is left where it is"))
            elif where == "gone":
                n["kept_gone"] += 1           # its removed copy is not in the holding folder
            elif where == "stuck":
                n["kept_stuck"] += 1          # its removed copy cannot go back yet
            else:
                source = original
                if where == "todo" and owner and rec["rel"].casefold().startswith(owner + "/"):
                    source = held[owner] + rec["rel"][len(owner):]   # still in the run folder
                if not _same_bytes(source, made):
                    problems.append((rec["lib_dst"], "the subtitle it was copied from is missing "
                                                     "or different now; the copy is left where "
                                                     "it is"))
                    continue
                uncopy.append(([made] + ([partial] if partial_there else []), rec,
                               owner if where == "todo" else None))
            continue
        try:
            src = safe_join_src(library, rec["rel"])
            dst = safe_join_src(run_dir, rec["hold_rel"])
        except ValueError:
            problems.append((rec["rel"], "the undo list entry is damaged"))
            state[rec["rel"].casefold()] = "stuck"
            continue
        rel = rec["rel"].casefold()
        src_there, dst_there = os.path.lexists(src), os.path.lexists(dst)
        if src_there and not dst_there:
            n["back"] += 1                    # put back already (or never moved)
            state[rel] = "back"
        elif not dst_there and _in_or_under(rel, newer.moved):
            n["moved_later"] += 1             # put back already, then moved by a later run
            state[rel] = "gone"
            if not undone_before:
                note_only.append(rec)
        elif not dst_there and undone_before:
            n["gone_since"] += 1              # put back already, since moved or deleted
            state[rel] = "gone"
        elif not dst_there:
            problems.append((rec["rel"], "it is no longer in the holding folder"))
            state[rel] = "gone"
        elif src_there:
            problems.append((rec["rel"], "something with that name is back in the movie folder"))
            state[rel] = "stuck"
        elif not os.path.isdir(os.path.dirname(src)):
            if hint is None:                  # read the other runs once, and only when needed
                hint = _later_runs_hint(journal)
            problems.append((rec["rel"], "its folder is no longer in the movie folder ({}, or "
                                         "put that folder back)".format(hint)))
            state[rel] = "stuck"
        else:
            todo.append((src, dst, rec))
            state[rel] = "todo"
            held[rel] = dst
    for rec in journal.abandoned_copies:      # a copy that failed may have left its temp file
        if rec["i"] in journal.undone or rec["lib_dst"].casefold() in newer.listed:
            continue                          # dealt with, or a newer run's name now
        try:
            partial = safe_join_src(library, rec["lib_dst"]) + PARTIAL_SUFFIX
            own_parked = safe_join_src(os.path.join(run_dir, UNDONE_DIR),
                                   rec["lib_dst"] + PARTIAL_SUFFIX)
        except ValueError:
            continue
        if os.path.lexists(own_parked):
            continue                          # this run's temp file was parked during the run
        if os.path.isfile(partial) and not os.path.islink(partial):
            partials.append((partial, rec))
    out("Plex Fixer - undo of {}".format(run_dir))
    out("  {} items can be put back.".format(len(todo)))
    if uncopy:
        out("  {} subtitle files that were copied next to the kept copies would be taken back "
            "out of the movie folder.".format(len(uncopy)))
    if partials:
        out("  {} half-finished subtitle copies ({}) would be taken out of the movie folder."
            .format(len(partials), PARTIAL_SUFFIX))
    messages = (
        ("back", "{} are already back where they were."),
        ("taken_before", "{} copied subtitle files were already taken back out earlier."),
        ("later", "{} copied subtitle files now belong to a later clean-up run and are left "
                  "where they are."),
        ("moved_later", "{} items were put back earlier and then moved again by a later "
                        "clean-up run; undo that run to put them back."),
        ("gone_since", "{} items were put back by an earlier undo and have since been moved or "
                       "deleted; there is nothing to do for them."),
        ("with_kept", "{} copied subtitle files were moved away with their kept copy by a later "
                      "clean-up run; undo that run first, then this one again."),
        ("not_found", "{} copied subtitle files are no longer where they were put (moved, "
                      "renamed or deleted since); they are left as they are."),
        ("kept_gone", "{} copied subtitle files stay next to the kept copies, because the copy "
                      "they came from is no longer in this run's holding folder."),
        ("kept_stuck", "{} copied subtitle files stay next to the kept copies for now, because "
                       "the copy they came from cannot be put back yet (see below)."),
    )
    for key, text in messages:
        if n[key]:
            out("  " + text.format(n[key]))
    if journal.bad_lines:
        out("  {} lines of the undo list could not be read:".format(len(journal.bad_lines)))
        for line in journal.bad_lines[:5]:
            out("    " + line)
    for rel, why in problems[:15]:
        out("    cannot put back: {}  ({})".format(rel, why))
    items = [{"src": rec["hold_rel"], "dst": rec["rel"], "reason": rec.get("reason", ""),
              "category": rec.get("category", ""), "size_bytes": _int_size(rec),
              "action": "put_back"} for _src, _dst, rec in todo]
    items += [{"src": rec["lib_dst"] + (PARTIAL_SUFFIX if paths[0].endswith(PARTIAL_SUFFIX)
                                        else ""),
               "dst": UNDONE_DIR + "/" + rec["lib_dst"],
               "reason": "a subtitle that was copied next to the kept copy is taken back out",
               "category": "subtitle", "size_bytes": _int_size(rec), "action": "take_out"}
              for paths, rec, _needs in uncopy]
    items += [{"src": rec["lib_dst"] + PARTIAL_SUFFIX,
               "dst": UNDONE_DIR + "/" + rec["lib_dst"] + PARTIAL_SUFFIX,
               "reason": "a half-finished subtitle copy is taken out", "category": "subtitle",
               "size_bytes": 0, "action": "take_out"} for _p, rec in partials]
    counts: Dict[str, Any] = {"items": len(todo), "subtitles_to_take_out": len(uncopy),
                              "partials": len(partials), "problems": len(problems),
                              "bad_lines": len(journal.bad_lines)}
    counts.update((k, v) for k, v in n.items() if v)
    details.update(run_dir=run_dir, journal=journal.path, library=library, result=None,
                   preview=not yes, summary=counts,
                   skipped_items=_capped([{"src": rel, "category": "", "reason": why}
                                          for rel, why in problems]))
    if not yes:
        out("This was a dry run. Nothing was moved. Run again with --yes to put them back.")
        details.update(preview_items=_capped(items), preview_total=len(items), finished=True)
        return EXIT_ERROR if (problems or journal.bad_lines) else EXIT_OK
    steps_total = len(todo) + len(uncopy) + len(partials)
    steps_started = 0

    def next_step() -> None:
        """Report how many steps are done before starting the next one."""
        nonlocal steps_started
        if progress is not None:
            progress(steps_started, steps_total)
        steps_started += 1
    restored, taken_out, partials_out = 0, 0, 0
    failed: List[Tuple[str, str]] = []
    stays: List[Tuple[str, str]] = []         # copied subtitles left in place this time
    restored_rels: Set[str] = set()
    # Each entry dealt with is noted in the undo list ("undone"), so that running
    # undo on this run again later never touches what is in those places by then.
    noted = _UndoneNotes(journal.path)
    stopped = False
    try:
        with _StopFlag() as stop:
            for src, dst, rec in todo:
                if stop.requested:
                    stopped = True
                    break
                next_step()
                try:
                    if os.path.lexists(src):
                        failed.append((rec["rel"], "something with that name appeared"))
                        continue
                    _rename_excl(dst, src)
                    restored += 1
                    restored_rels.add(rec["rel"].casefold())
                    noted.add(rec)
                except OSError as exc:
                    failed.append((rec["rel"], exc.strerror or str(exc)))
            for paths, rec, needs in uncopy:
                if stopped or stop.requested:
                    stopped = True
                    break
                next_step()
                made = safe_join_src(library, rec["lib_dst"])
                if needs is not None and needs not in restored_rels:
                    stays.append((rec["lib_dst"], "the copy it came from could not be put back, "
                                                  "so this copied subtitle stays for now"))
                    continue
                if made in paths and not _same_bytes(safe_join_src(library, rec["rel"]), made):
                    stays.append((rec["lib_dst"], "the subtitle it was copied from is not back "
                                                  "as it was, so this copy stays"))
                    continue
                ok = True
                for p in paths:
                    suffix = PARTIAL_SUFFIX if p.endswith(PARTIAL_SUFFIX) else ""
                    if _park(p, run_dir, rec["lib_dst"] + suffix) is None:
                        ok = False
                        failed.append((rec["lib_dst"],
                                       "could not take the copied subtitle back out"))
                    elif suffix:
                        partials_out += 1
                    else:
                        taken_out += 1
                if ok:
                    noted.add(rec)
            for p, rec in partials:
                if stopped or stop.requested:
                    stopped = True
                    break
                next_step()
                if _park(p, run_dir, rec["lib_dst"] + PARTIAL_SUFFIX) is None:
                    failed.append((rec["lib_dst"] + PARTIAL_SUFFIX,
                                   "could not take the half-finished copy out"))
                else:
                    partials_out += 1
                    noted.add(rec)
            if not stopped:
                for rec in note_only:
                    noted.add(rec)
    finally:
        noted.close()
    counts.update(restored=restored, taken_out=taken_out, partials_out=partials_out,
                  failed=len(failed), stays=len(stays))
    details.update(failed_items=_capped([{"src": rel, "reason": why} for rel, why in failed]),
                   stays_items=_capped([{"src": rel, "reason": why} for rel, why in stays]))
    if stopped:
        out("Stopped (Ctrl-C). Put back {} items so far. Run undo again to put back the rest."
            .format(restored))
        details["message"] = ("Stopped early. Put back {} items so far; run undo again to put "
                              "back the rest.".format(restored))
        return EXIT_INTERRUPTED
    if progress is not None:
        progress(steps_total, steps_total)
    if noted.failed:
        out("Note: the undo list could not be updated. That is OK: if undo is run on this "
            "folder again, it checks the files themselves.")
    out("Put back {} items.".format(restored))
    clean = not (failed or stays or problems or journal.bad_lines or noted.failed)
    if taken_out or partials_out:
        what = []
        if taken_out:
            what.append("{} copied subtitle files".format(taken_out))
        if partials_out:
            what.append("{} half-finished copies".format(partials_out))
        out("Took {} back out of the movie folder (they are in \"{}\" in the run folder{})."
            .format(" and ".join(what), UNDONE_DIR, "; you can delete them" if clean else ""))
    for rel, why in failed[:10]:
        out("    could not put back: {}  ({})".format(rel, why))
    for rel, why in stays[:10]:
        out("    left where it is: {}  ({})".format(rel, why))
    left = _leftovers(run_dir)
    if left:
        out("Still in the holding folder - do not delete it yet ({} files):".format(len(left)))
        for name in left[:10]:
            out("    " + name)
    bad = bool(failed or stays or problems or journal.bad_lines or left)
    counts.update(left_in_holding=len(left), undo_list_updated=not noted.failed)
    details.update(left_in_holding=_capped([{"src": name} for name in left]), finished=True)
    return EXIT_ERROR if bad else EXIT_OK
