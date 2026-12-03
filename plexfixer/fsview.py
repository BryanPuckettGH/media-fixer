"""Read-only views of a library folder.

The scanner never touches the real filesystem directly; it goes through an
FSView. FSView has NO write methods, which is part of how Plex Fixer guarantees
that scanning cannot change anything.

- RealFS walks a real folder (os.scandir, never follows symlinks).
- ListingFS replays a saved TSV listing (relpath, size, mtime) so tests can run
  against the shape of a real library without touching it.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, List, Optional


@dataclass(frozen=True)
class Entry:
    name: str
    is_dir: bool
    size: int = 0          # bytes; 0 for directories
    mtime: float = 0.0
    is_symlink: bool = False


def _norm_rel(relpath: str) -> str:
    # A backslash is a separator only on Windows; on a Mac or Linux it is an ordinary
    # character in a name ("Back\slash (2004)") and must be kept.
    if os.sep == "\\":
        relpath = relpath.replace("\\", "/")
    rel = relpath.strip("/")
    return "" if rel in ("", ".") else rel


def join_rel(parent: str, name: str) -> str:
    """Join relative paths with "/" (never a leading slash)."""
    parent = _norm_rel(parent)
    return f"{parent}/{name}" if parent else name


class RealFS:
    """Read-only view of a real directory tree."""

    def __init__(self, root: str):
        self.root = os.path.abspath(root)

    def abspath(self, relpath: str) -> str:
        rel = _norm_rel(relpath)
        return os.path.join(self.root, *rel.split("/")) if rel else self.root

    def listdir(self, relpath: str = "") -> List[Entry]:
        """List one directory. Raises OSError if it cannot be read."""
        out: List[Entry] = []
        with os.scandir(self.abspath(relpath)) as it:
            for de in it:
                try:
                    is_link = de.is_symlink()
                    is_dir = de.is_dir(follow_symlinks=False)
                    st = de.stat(follow_symlinks=False)
                    size = 0 if is_dir else int(st.st_size)
                    mtime = float(st.st_mtime)
                except OSError:
                    is_link, is_dir, size, mtime = False, False, -1, 0.0
                out.append(Entry(de.name, is_dir, size, mtime, is_link))
        out.sort(key=lambda e: e.name.casefold())
        return out

    def read_bytes(self, relpath: str, max_bytes: int = 2_000_000) -> bytes:
        """Read (at most max_bytes of) a small file such as an .nfo. Opens read-only."""
        with open(self.abspath(relpath), "rb") as fh:
            return fh.read(max_bytes)


class ListingFS:
    """Replays a TSV listing written by a read-only snapshot.

    TSV columns: relpath<TAB>size<TAB>mtime, with a header row. A row whose
    relpath ends in "/" (size -1) marks an empty directory. Directories are
    inferred from file paths. `contents` optionally maps relpath -> bytes so
    read_bytes() can serve fixture files (e.g. real .nfo samples).
    """

    def __init__(self, rows: List[tuple], root: str = "/listing",
                 contents: Optional[Dict[str, bytes]] = None):
        self.root = root
        self._contents = dict(contents or {})
        self._dirs: Dict[str, Dict[str, Entry]] = {"": {}}
        for relpath, size, mtime in rows:
            is_empty_dir = relpath.endswith("/")
            rel = _norm_rel(relpath)
            if not rel:
                continue
            parts = rel.split("/")
            # make sure every parent directory exists
            for i in range(len(parts) - (0 if is_empty_dir else 1)):
                parent = "/".join(parts[:i])
                name = parts[i]
                self._dirs.setdefault(parent, {})
                if name not in self._dirs[parent]:
                    self._dirs[parent][name] = Entry(name, True)
                self._dirs.setdefault("/".join(parts[: i + 1]), {})
            if not is_empty_dir:
                parent = "/".join(parts[:-1])
                self._dirs.setdefault(parent, {})[parts[-1]] = Entry(
                    parts[-1], False, int(size), float(mtime))

    @classmethod
    def from_tsv(cls, path: str, root: str = "/listing",
                 contents: Optional[Dict[str, bytes]] = None) -> "ListingFS":
        rows = []
        with open(path, encoding="utf-8") as fh:
            next(fh, None)  # header
            for line in fh:
                line = line.rstrip("\n")
                if not line:
                    continue
                relpath, size, mtime = line.rsplit("\t", 2)
                rows.append((relpath, int(size), float(mtime)))
        return cls(rows, root=root, contents=contents)

    def abspath(self, relpath: str) -> str:
        rel = _norm_rel(relpath)
        return f"{self.root.rstrip('/')}/{rel}" if rel else self.root

    def listdir(self, relpath: str = "") -> List[Entry]:
        rel = _norm_rel(relpath)
        if rel not in self._dirs:
            raise FileNotFoundError(relpath)
        return sorted(self._dirs[rel].values(), key=lambda e: e.name.casefold())

    def read_bytes(self, relpath: str, max_bytes: int = 2_000_000) -> bytes:
        rel = _norm_rel(relpath)
        if rel in self._contents:
            return self._contents[rel][:max_bytes]
        raise FileNotFoundError(relpath)


# ---------------------------------------------------------------------------
# Joining plan paths onto a folder
# ---------------------------------------------------------------------------

def _part_ok(part: str, strict: bool) -> bool:
    if part in ("", ".", "..") or "\x00" in part or "/" in part:
        return False
    if (strict or os.name == "nt") and ("\\" in part or ":" in part):
        return False
    if os.name == "nt" and part != part.rstrip(" ."):
        return False
    return True


def safe_join_src(root: str, relpath: str) -> str:
    """Join the plan path of something that is ALREADY on disk ("a/b/c") onto root.

    On a Mac or Linux only "/" separates names, so ':' and '\\' are ordinary
    characters (Finder shows "Face/Off" as the stored name "Face:Off"); only
    empty, ".", ".." and NUL parts and absolute paths are refused, so nothing
    can escape root. On Windows ':' and '\\' are refused as before.
    Raises ValueError.
    """
    if not relpath or relpath.startswith("/") or (os.name == "nt" and relpath.startswith("\\")):
        raise ValueError("not a relative path: {!r}".format(relpath))
    parts = relpath.split("/")
    for part in parts:
        if not _part_ok(part, strict=False):
            raise ValueError("unsafe path: {!r}".format(relpath))
    return os.path.join(root, *parts)


def safe_join_new(root: str, relpath: str) -> str:
    """Like safe_join_src, but the LAST part is a new name Plex Fixer makes: there ':'
    and '\\' are refused too (they are separators on Windows and odd on a share)."""
    path = safe_join_src(root, relpath)
    if not _part_ok(relpath.rsplit("/", 1)[-1], strict=True):
        raise ValueError("unsafe new name: {!r}".format(relpath))
    return path
