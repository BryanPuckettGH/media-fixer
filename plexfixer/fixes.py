"""Hand-made corrections for one library: ``fixes.json`` in the Plex Fixer folder.

The .nfo files that came with many movies were made by a program that often
picked the wrong movie ("Cars (1979)", a 15-minute short, for Pixar's Cars).
When a movie was checked by hand (name, real length, subtitles, IMDb), the
answer goes into fixes.json so every later scan uses it. Nothing here touches
the drive; it only changes what the plan says.

    {
      "movies": [
        {"size": 1049713239, "was": "Shrek 4 (2010) 1080p/Shrek 4 (2010) 1080p.mp4",
         "title": "Shrek Forever After", "year": 2010, "imdb": "tt0892791",
         "collection": "Shrek", "edition": null, "why": "..."}
      ],
      "collections": {"The Wolverine": "X-Men", "The Twilight": "The Twilight Saga"},
      "remove": [{"size": 123, "keep_size": 456, "why": "4K only"}],
      "to_holding": [{"path": "21 & Over (2013) 720p", "why": "..."}],
      "leave_alone": [{"size": 789, "why": "a TV episode, not a movie"}]
    }

A movie is found by the size in bytes of its (first) video file, which stays
the same when the file is renamed, so a fix keeps working after a tidy-up.
"path" (a movie id from a plan, or its folder) may be given instead, or as
well; when both are given both must match. A fix whose movie is not found
(or found twice) does nothing and is listed in the plan summary.

Movie fixes: "title" and "year" replace the movie's identity (source "fix",
confidence "high", the .nfo's doubts are dropped). "imdb" gives the identity
key ("imdb:tt..."), so copies of the same movie still group; without it the
name key is used. "collection" and "edition" are changed only when the key is
present (null clears them).

"collections" renames or merges series folders, after the movie fixes.

"remove" marks one copy to go to the holding folder because another copy of
the same movie is kept: an existing repeat group with both copies is approved
("auto"); otherwise a new group is made. Approved groups get the flag
"approved", so `apply` moves the copy even when its subtitles cannot be
copied to the kept copy (they go to the holding folder with it).

"to_holding" sends whole folders (or files) that hold no movie to the holding
folder; "leave_alone" movies keep their names in `tidy`.
"""
from __future__ import annotations

import dataclasses
import json
import os
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import names
from .identify import clean_collection_name, collection_from_container, name_key
from .models import DuplicateGroup, Identity, Member, MovieUnit

FIXES_NAME = "fixes.json"
APPROVED_FLAG = "approved"
FIX_SOURCE = "fix"
NOTE_FIXED = "name checked by hand (fixes.json)"

__all__ = ["Fixes", "load_fixes", "default_fixes_path", "FIXES_NAME", "APPROVED_FLAG",
           "FIX_SOURCE"]


class FixesError(ValueError):
    """fixes.json cannot be used (bad JSON or a wrong shape)."""


@dataclass
class Fixes:
    movies: List[Dict[str, Any]] = field(default_factory=list)
    collections: Dict[str, str] = field(default_factory=dict)
    remove: List[Dict[str, Any]] = field(default_factory=list)
    to_holding: List[Dict[str, Any]] = field(default_factory=list)
    leave_alone: List[Dict[str, Any]] = field(default_factory=list)
    path: Optional[str] = None
    # What happened (for the plan summary)
    not_found: List[str] = field(default_factory=list)
    applied: Dict[str, int] = field(default_factory=dict)
    left_alone: Dict[str, str] = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return not (self.movies or self.collections or self.remove or self.to_holding
                    or self.leave_alone)

    def summary(self) -> Dict[str, Any]:
        return {"file": self.path, "applied": dict(self.applied),
                "not_found": list(self.not_found), "leave_alone": dict(self.left_alone)}


ENV_FIXES = "PLEXFIXER_FIXES"      # a fixes file to use instead, or "none" for no fixes


def default_fixes_path(project_dir: str) -> Optional[str]:
    """$PLEXFIXER_FIXES ("none" = no fixes), else <project_dir>/fixes.json when it exists."""
    env = os.environ.get(ENV_FIXES)
    if env:
        return None if env.strip().lower() == "none" else env
    path = os.path.join(project_dir, FIXES_NAME)
    return path if os.path.isfile(path) else None


def _list_of_dicts(data: Dict[str, Any], key: str) -> List[Dict[str, Any]]:
    value = data.get(key) or []
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        raise FixesError('"{}" must be a list of {{...}} entries'.format(key))
    return value


def load_fixes(path: Optional[str]) -> Fixes:
    """Read fixes.json. No path -> no fixes. Raises FixesError for a broken file."""
    if not path:
        return Fixes()
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except OSError as exc:
        raise FixesError("cannot read {}: {}".format(path, exc))
    except ValueError as exc:
        raise FixesError("{} is not valid JSON: {}".format(path, exc))
    if not isinstance(data, dict):
        raise FixesError("{} must hold one {{...}} object".format(path))
    collections = data.get("collections") or {}
    if not isinstance(collections, dict) or not all(
            isinstance(k, str) and isinstance(v, str) and v.strip()
            for k, v in collections.items()):
        raise FixesError('"collections" must map old names to new names')
    fixes = Fixes(movies=_list_of_dicts(data, "movies"), collections=dict(collections),
                  remove=_list_of_dicts(data, "remove"),
                  to_holding=_list_of_dicts(data, "to_holding"),
                  leave_alone=_list_of_dicts(data, "leave_alone"), path=path)
    for entry in fixes.movies:
        if "title" in entry and not (isinstance(entry["title"], str) and entry["title"].strip()):
            raise FixesError("a movie fix has an empty title: {}".format(_describe(entry)))
        if "year" in entry and entry["year"] is not None and not isinstance(entry["year"], int):
            raise FixesError("a movie fix has a year that is not a number: {}".format(
                _describe(entry)))
    for entry in fixes.to_holding:
        if not isinstance(entry.get("path"), str) or not entry["path"].strip("/ "):
            raise FixesError('every "to_holding" entry needs a "path"')
    return fixes


def _describe(entry: Dict[str, Any]) -> str:
    return str(entry.get("was") or entry.get("path") or entry.get("size") or entry)


# ---------------------------------------------------------------------------
# Finding the movie a fix is about
# ---------------------------------------------------------------------------

def _video_size(unit: MovieUnit) -> Optional[int]:
    return int(unit.videos[0].size) if unit.videos else None


def _same_path(a: str, b: str) -> bool:
    """Paths the disk treats as one: accents spelled either way (NFC/NFD), any letter case."""
    fold = lambda t: unicodedata.normalize("NFC", t).casefold()
    return fold(a) == fold(b)


class _Finder:
    def __init__(self, units: Iterable[MovieUnit]):
        self.units = sorted(units, key=lambda u: u.id)
        self.by_size: Dict[int, List[MovieUnit]] = {}
        for unit in self.units:
            size = _video_size(unit)
            if size is not None and size > 0:
                self.by_size.setdefault(size, []).append(unit)

    def find(self, entry: Dict[str, Any], size_key: str = "size",
             path_key: str = "path") -> Optional[MovieUnit]:
        size, path = entry.get(size_key), entry.get(path_key)
        found: Optional[List[MovieUnit]] = None
        if isinstance(size, int) and size > 0:
            found = list(self.by_size.get(size, []))
        if isinstance(path, str) and path.strip("/"):
            want = path.strip("/")
            by_path = [u for u in (found if found is not None else self.units)
                       if _same_path(u.id, want) or _same_path(u.folder_relpath or "", want)]
            found = by_path
        if not found or len(found) != 1:
            return None
        return found[0]


# ---------------------------------------------------------------------------
# Identities
# ---------------------------------------------------------------------------

def _fixed_identity(old: Optional[Identity], entry: Dict[str, Any], unit: MovieUnit) -> Identity:
    """The identity a movie fix gives.

    Only a fix that names the movie (a title or a year) counts as checked by
    hand: source "fix", confidence "high", the .nfo doubts dropped, and tidy
    skips its year-in-name check. A fix of only the collection, the edition or
    the IMDb number changes just that and keeps every other safety check.
    """
    named = "title" in entry or "year" in entry
    title = " ".join(str(entry.get("title") or (old.title if old else "") or "").split())
    year = entry["year"] if "year" in entry else (old.year if old else None)
    imdb = str(entry.get("imdb") or "").strip().lower() or None
    if imdb:
        key = "imdb:" + imdb
    elif "title" in entry or "year" in entry:
        key = name_key(names.norm_title(title), year) if year else "unit:" + unit.id
    else:
        key = old.key if old else "unit:" + unit.id
    if "collection" in entry:
        collection = clean_collection_name(entry["collection"] or "") or None
        collection_id = None
    else:
        collection = old.collection if old else None
        collection_id = old.collection_id if old else None
    edition = entry["edition"] if "edition" in entry else (old.edition if old else None)
    tmdb = entry.get("tmdb")
    old_imdb = old.imdb_id if old else None
    if isinstance(tmdb, int):
        tmdb_id: Optional[int] = tmdb
    elif old is not None and (not imdb or (old_imdb or "").lower() == imdb):
        tmdb_id = old.tmdb_id                 # the same movie as before: its TMDB number stays
    else:
        tmdb_id = None                        # another movie: the old TMDB number is wrong
    if not named:
        base = old or Identity(key=key, title=title or unit.id)
        return dataclasses.replace(
            base, key=key, imdb_id=imdb or base.imdb_id, tmdb_id=tmdb_id if imdb else base.tmdb_id,
            collection=collection, collection_id=collection_id, edition=edition,
            notes=list(base.notes) + ([NOTE_FIXED] if NOTE_FIXED not in base.notes else []))
    return Identity(
        key=key, title=title or (old.title if old else unit.id), year=year, edition=edition,
        imdb_id=imdb or (old_imdb if old is not None and old.key == key else None),
        tmdb_id=tmdb_id, collection=collection, collection_id=collection_id, source=FIX_SOURCE,
        confidence="high", notes=[NOTE_FIXED])


def apply_to_identities(fixes: Fixes, units: Iterable[MovieUnit],
                        identities: Dict[str, Identity]) -> Dict[str, Identity]:
    """A new {unit id: Identity} with the movie fixes and collection renames applied."""
    units = list(units)
    finder = _Finder(units)
    out = dict(identities)
    done = 0
    for entry in fixes.movies:
        unit = finder.find(entry)
        if unit is None:
            fixes.not_found.append("movie: " + _describe(entry))
            continue
        out[unit.id] = _fixed_identity(out.get(unit.id), entry, unit)
        done += 1
    renames: Dict[str, str] = {}
    origin: Dict[str, str] = {}
    for old_name, new_name in fixes.collections.items():
        # "The Wolverine Collection" and a folder name such as "Scary Movie [Quadrilogy]"
        # are cleaned the same way the scan cleans collection names.
        for cleaned in (clean_collection_name(old_name), collection_from_container(old_name)):
            if cleaned:
                renames.setdefault(cleaned.casefold(), new_name.strip())
                origin.setdefault(cleaned.casefold(), old_name)
    merged = 0
    used = set()
    if renames:
        for uid, ident in list(out.items()):
            if ident is None or not ident.collection:
                continue
            ckey = clean_collection_name(ident.collection).casefold()
            new = renames.get(ckey)
            if new:
                used.add(origin[ckey])
            if new and new != ident.collection:
                out[uid] = dataclasses.replace(ident, collection=new, collection_id=None,
                                               notes=list(ident.notes))
                merged += 1
    for old_name in fixes.collections:
        if old_name not in used:
            fixes.not_found.append("collection: " + old_name)
    for entry in fixes.leave_alone:
        unit = finder.find(entry)
        if unit is None:
            fixes.not_found.append("leave alone: " + _describe(entry))
            continue
        fixes.left_alone[unit.id] = str(entry.get("why") or "you chose to leave it as it is")
    fixes.applied["movies"] = done
    fixes.applied["collection_changes"] = merged
    return out


# ---------------------------------------------------------------------------
# Repeat groups
# ---------------------------------------------------------------------------

def _member(group: DuplicateGroup, unit_id: str) -> Optional[Member]:
    return next((m for m in group.members if m.unit_id == unit_id), None)


def apply_to_groups(fixes: Fixes, units: Iterable[MovieUnit], identities: Dict[str, Identity],
                    groups: List[DuplicateGroup]) -> List[DuplicateGroup]:
    """Groups with the "remove" fixes applied.

    Each approved copy leaves the group decide.py put it in and joins a new,
    approved group around the copy it should give way to, so an approval
    never reaches other copies of that group (they stay as decide.py left
    them). Chains are followed (B gives way to A, A to C: both go, C stays).
    A copy the user wants kept is never removed by another group. Fixes that
    cannot be used are listed in fixes.not_found and not counted.
    """
    finder = _Finder(units)
    groups = [dataclasses.replace(g, members=[dataclasses.replace(m) for m in g.members],
                                  flags=list(g.flags)) for g in groups]
    wanted: Dict[str, Tuple[MovieUnit, MovieUnit, str]] = {}   # copy id -> (copy, keep, why)
    for entry in fixes.remove:
        copy = finder.find(entry)
        keep = finder.find(entry, size_key="keep_size", path_key="keep_path")
        if copy is None or keep is None or copy.id == keep.id or copy.id in wanted:
            fixes.not_found.append("remove: " + _describe(entry))
            continue
        wanted[copy.id] = (copy, keep, str(entry.get("why") or "you chose to keep the other copy"))

    def final_keeper(unit_id: str) -> Optional[MovieUnit]:
        seen = {unit_id}
        keep = wanted[unit_id][1]
        while keep.id in wanted:
            if keep.id in seen:
                return None                   # a circle: nothing stays, so nothing goes
            seen.add(keep.id)
            keep = wanted[keep.id][1]
        return keep

    by_keeper: Dict[str, List[str]] = {}
    keepers: Dict[str, MovieUnit] = {}
    for copy_id in sorted(wanted):
        keep = final_keeper(copy_id)
        if keep is None:
            fixes.not_found.append("remove (goes round in a circle): " + copy_id)
            continue
        by_keeper.setdefault(keep.id, []).append(copy_id)
        keepers[keep.id] = keep
    leaving = {c for ids in by_keeper.values() for c in ids}
    # The approved copies leave decide.py's groups; a group whose kept copy leaves is
    # dropped (its other copies stay where they are, the safe side).
    cleaned: List[DuplicateGroup] = []
    for g in groups:
        if g.keeper_id in leaving:
            continue
        g.members = [m for m in g.members if m.unit_id not in leaving]
        for m in g.members:
            if m.unit_id in keepers and m.action == "remove":
                m.action, m.reason = "keep", "you chose to keep this copy"
        if len(g.members) >= 2 and any(m.action == "remove" for m in g.members):
            cleaned.append(g)
        elif len(g.members) >= 2 and g.kind != "duplicate":
            cleaned.append(g)
    groups = cleaned
    approved = 0
    for keep_id in sorted(by_keeper):
        keep = keepers[keep_id]
        copies = [wanted[c][0] for c in by_keeper[keep_id]]
        ident = identities.get(keep.id)
        groups.append(DuplicateGroup(
            group_id="fix:" + keep.id,
            title=ident.title if ident else keep.id, year=ident.year if ident else None,
            edition=ident.edition if ident else None,
            identity_key=ident.key if ident else "unit:" + keep.id,
            members=[Member(keep.id, "keep", "the copy that is kept")] +
                    [Member(c.id, "remove", wanted[c.id][2]) for c in copies],
            keeper_id=keep.id, status="auto", kind="duplicate", flags=[APPROVED_FLAG],
            reclaim_bytes=sum(max(v.size, 0) for c in copies for v in c.videos)))
        approved += len(copies)
    fixes.applied["removals"] = approved
    dups = sorted((g for g in groups if g.kind == "duplicate"), key=lambda g: g.group_id)
    return dups + [g for g in groups if g.kind != "duplicate"]


def holding_paths(fixes: Fixes) -> List[Tuple[str, str]]:
    """(path, why) of the "to_holding" fixes."""
    out = []
    for entry in fixes.to_holding:
        path = entry["path"].strip("/")
        out.append((path, str(entry.get("why") or "you chose to put it in the holding folder")))
    return out
