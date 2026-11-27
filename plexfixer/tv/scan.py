"""Read-only scan of a TV folder: files, episodes, shows (never writes anything).

The folder is read through fsview.RealFS (no write methods). Folders the movie
engine skips (hidden, @eaDir, recycle bins, the holding folder, download
folders, "Plex Versions") are skipped here too.
"""
from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import names
from ..models import Kind, ProbeInfo, Settings
from ..scan import skip_reason
from . import parse as P

MAX_DEPTH = 64
_PLEX_VERSIONS_RE = re.compile(r"(?i)^plex versions$")


@dataclass
class TvFile:
    relpath: str
    name: str
    size: int
    mtime: float
    kind: str
    extra_type: Optional[str] = None

    @property
    def folder(self) -> str:
        return self.relpath.rsplit("/", 1)[0] if "/" in self.relpath else ""


@dataclass
class Episode:
    id: str                              # relpath of the video (stable)
    file: TvFile
    parsed: P.EpisodeName
    season: int
    episodes: List[int]
    air_date: Optional[str]
    part: Optional[int]
    title: Optional[str]                 # from the file name (None when there is none)
    show_title: str
    show_year: Optional[int]
    show_ids: Dict[str, str]
    show_folder: Optional[str]           # relpath of the show's own folder, None when loose
    show_from_folder: bool               # the show name came from a folder name
    unsure: List[str] = field(default_factory=list)   # reasons to ask before moving it
    probe: Optional[ProbeInfo] = None
    show_key: str = ""
    wrapper: Optional[str] = None        # the episode's own release folder (emptied, removed)


@dataclass
class TvScan:
    root: str
    files: List[TvFile] = field(default_factory=list)
    dirs: List[str] = field(default_factory=list)          # every folder read (relpaths, "" excluded)
    skipped: List[Tuple[str, str]] = field(default_factory=list)   # (relpath, reason)
    episodes: List[Episode] = field(default_factory=list)
    not_episodes: List[Tuple[str, str]] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    def by_kind(self, *kinds: str) -> List[TvFile]:
        return [f for f in self.files if f.kind in kinds]


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text or "").casefold()


class _Skip:
    def __init__(self, settings: Settings, errors: List[str]):
        self.settings = settings
        self.patterns = []
        for pattern in settings.skip_dir_patterns or []:
            try:
                self.patterns.append(re.compile(pattern))
            except re.error as exc:
                errors.append("The skip rule {!r} is not a valid pattern ({}).".format(pattern, exc))

    def reason(self, name: str) -> Optional[str]:
        if _PLEX_VERSIONS_RE.match(name) or any(p.search(name) for p in self.patterns):
            return skip_reason(name, self.settings)
        return None


def _class_context(dir_parts: List[str]) -> str:
    """Folder names that change how classify_file reads a video: samples and real extras.

    Season folders and "Specials" are never passed on: for TV a Specials folder
    is Season 00, not an extras folder (the movie table says otherwise).
    """
    keep = []
    for part in dir_parts:
        if P.season_folder_number(part) is not None:
            continue
        if names.is_sample_dir(part) or names.extras_dir_type(part):
            keep.append(part)
    return "/".join(keep)


def walk(fs, settings: Settings, progress: Optional[Callable[[int], None]] = None) -> TvScan:
    """List every file below the root (read-only), skipping the special folders."""
    result = TvScan(root=getattr(fs, "root", ""))
    rules = _Skip(settings, result.errors)
    stack: List[Tuple[str, int]] = [("", 0)]
    seen = 0
    while stack:
        rel, depth = stack.pop()
        try:
            entries = fs.listdir(rel)
        except OSError as exc:
            result.errors.append("Could not read the folder {!r} ({}).".format(
                rel or "(top)", getattr(exc, "strerror", None) or type(exc).__name__))
            continue
        for e in entries:
            child = "{}/{}".format(rel, e.name) if rel else e.name
            if e.is_dir:
                why = rules.reason(e.name)
                if why:
                    result.skipped.append((child, why))
                    continue
                if e.is_symlink:
                    result.skipped.append((child, "a link to another folder"))
                    continue
                if depth + 1 > MAX_DEPTH:
                    result.skipped.append((child, "nested too deeply to read"))
                    continue
                result.dirs.append(child)
                stack.append((child, depth + 1))
                continue
            parts = child.split("/")
            if e.is_symlink:
                kind, extra = Kind.OTHER, None
            else:
                kind, extra = names.classify_file(e.name, e.size, _class_context(parts[:-1]),
                                                  settings.sample_max_bytes)
            result.files.append(TvFile(child, e.name, int(e.size), float(e.mtime), kind, extra))
            seen += 1
            if progress and seen % 200 == 0:
                progress(seen)
    result.files.sort(key=lambda f: f.relpath)
    result.dirs.sort()
    result.skipped.sort()
    return result


# ---------------------------------------------------------------------------
# episodes and their shows
# ---------------------------------------------------------------------------

@dataclass
class _Context:
    idx: int                               # nearest folder that may be the show folder (-1: none)
    cand: Optional[P.ShowFolder]
    season_hint: Optional[int]
    wrapper: Optional[str] = None          # relpath of the episode's own release folder
    wrapper_info: Optional[P.ShowFolder] = None


def _folder_context(dir_parts: List[str]) -> _Context:
    """Walk up from the file: season folders, Subs folders and the episode's own release
    folder ("Show.S01E05.1080p-GRP/") are skipped; the next folder may be the show folder."""
    season_hint: Optional[int] = None
    wrapper: Optional[str] = None
    wrapper_info: Optional[P.ShowFolder] = None
    wrapper_season: Optional[int] = None
    i = len(dir_parts) - 1
    while i >= 0:
        name = dir_parts[i]
        num = P.season_folder_number(name)
        if num is not None:
            if season_hint is None:
                season_hint = num
            i -= 1
            continue
        if P.is_subs_folder(name):
            i -= 1
            continue
        if wrapper is None and i == len(dir_parts) - 1 and season_hint is None:
            mk = P.is_episode_folder(name)
            if mk is not None:
                wrapper = "/".join(dir_parts[: i + 1])
                wrapper_info = P.parse_show_folder(name)
                wrapper_season = mk.season
                i -= 1
                continue
        break
    cand = P.parse_show_folder(dir_parts[i]) if i >= 0 else None
    if season_hint is None and wrapper_season is not None:
        season_hint = wrapper_season
    if cand is not None and season_hint is None and cand.season is not None:
        season_hint = cand.season
    return _Context(i, cand, season_hint, wrapper, wrapper_info)


def make_episode(f: TvFile) -> Tuple[Optional[Episode], Optional[str]]:
    """An Episode for a main video file, or (None, plain-English reason)."""
    parts = f.relpath.split("/")
    dirs = parts[:-1]
    ctx = _folder_context(dirs)
    idx, cand, season_hint = ctx.idx, ctx.cand, ctx.season_hint
    parsed = P.parse_episode_name(f.name, season_known=season_hint is not None)
    m = parsed.marker
    if m is None:
        return None, "no season and episode number (like s01e01) or air date in the name"
    unsure: List[str] = []
    if m.form in ("sxxexx", "words", "nxnn"):
        season = int(m.season or 0)
    elif m.form == "date":
        season = season_hint if season_hint is not None else int(m.air_date[:4])
    else:
        if season_hint is None:
            return None, "an episode number without a season"
        season = season_hint
        if m.form == "bare":
            unsure.append("the episode number is only a number at the start of the name")
    file_title = parsed.show_title
    if file_title is None and ctx.wrapper_info is not None and ctx.wrapper_info.title:
        file_title = ctx.wrapper_info.title
    file_norm = names.norm_title(file_title or "")
    if cand is not None and cand.title and parsed.alt_show_title and file_title \
            and not P.same_show(names.norm_title(cand.title), file_norm) \
            and P.same_show(names.norm_title(cand.title), names.norm_title(parsed.alt_show_title)):
        file_title = parsed.alt_show_title          # "30 Rock" style: the number is the name
        file_norm = names.norm_title(file_title)
    show_folder: Optional[str] = None
    from_folder = False
    title, year, ids = file_title, parsed.show_year, dict(parsed.show_ids)
    if cand is not None and cand.title:
        cand_norm = names.norm_title(cand.title)
        if file_title is None or P.same_show(cand_norm, file_norm):
            top, top_info = idx, cand
            while top > 0 and P.season_folder_number(dirs[top - 1]) is None:
                parent = P.parse_show_folder(dirs[top - 1])
                if parent.title and P.same_show(names.norm_title(parent.title), cand_norm):
                    top, top_info = top - 1, parent
                else:
                    break
            show_folder = "/".join(dirs[: top + 1])
            from_folder = True
            title = top_info.title
            year = top_info.year or cand.year or parsed.show_year
            for source in (top_info.ids, cand.ids, parsed.show_ids):
                for k, v in source.items():
                    ids.setdefault(k, v)
            if top > 0:
                unsure.append("the show is inside the folder '{}'; Plex wants show folders "
                              "directly in the TV folder".format("/".join(dirs[:top])))
        else:
            unsure.append("the folder name '{}' does not match the show name in the file "
                          "name".format(dirs[idx]))
    if not title:
        return None, "could not tell which show this episode belongs to"
    if dirs and show_folder is None and idx >= 0 and not unsure:
        unsure.append("the episode is inside the folder '{}', which is not a show "
                      "folder".format(dirs[idx]))
    ep = Episode(id=f.relpath, file=f, parsed=parsed, season=season, episodes=list(m.episodes),
                 air_date=m.air_date, part=parsed.part, title=parsed.title,
                 show_title=title, show_year=year, show_ids=ids, show_folder=show_folder,
                 show_from_folder=from_folder, unsure=unsure, wrapper=ctx.wrapper)
    if ep.title is None and ctx.wrapper_info is not None:
        # "Show.S01E05.Gray.Matter.1080p-GRP/s01e05.mkv": the title is in the folder name
        wm = P.is_episode_folder(ctx.wrapper.rsplit("/", 1)[-1]) if ctx.wrapper else None
        if wm is not None and wm.episodes == ep.episodes:
            ep.title = P.clean_episode_title(ctx.wrapper.rsplit("/", 1)[-1][wm.end:])[0]
    return ep, None


_NFO_MAX = 1_000_000


def _nfo_tag(text: str, tag: str) -> Optional[str]:
    m = re.search(r"<{0}(?:\s[^>]*)?>\s*(.*?)\s*</{0}\s*>".format(tag), text, re.IGNORECASE | re.DOTALL)
    if not m:
        return None
    value = html.unescape(re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", m.group(1), flags=re.DOTALL)).strip()
    return value or None


def parse_tvshow_nfo(data: bytes) -> Dict[str, Any]:
    """title / year / ids from a Kodi or tinyMediaManager tvshow.nfo ({} when it is not one)."""
    try:
        text = data.decode("utf-8-sig", errors="replace")
    except Exception:
        return {}
    if not re.search(r"<tvshow[\s>]", text, re.IGNORECASE):
        return {}
    out: Dict[str, Any] = {"ids": {}}
    title = _nfo_tag(text, "title")
    if title:
        out["title"] = title
    year = None
    raw_year = _nfo_tag(text, "year")
    if raw_year and re.fullmatch(r"(?:19|20)\d{2}", raw_year):
        year = int(raw_year)
    if year is None:
        for tag in ("premiered", "aired"):
            raw = _nfo_tag(text, tag) or ""
            m = re.match(r"((?:19|20)\d{2})-\d{2}-\d{2}", raw)
            if m:
                year = int(m.group(1))
                break
    if year is not None and names.MIN_YEAR <= year <= names.MAX_YEAR:
        out["year"] = year
    ids: Dict[str, str] = out["ids"]
    for m in re.finditer(r"<uniqueid([^>]*)>\s*([^<\s]+)\s*</uniqueid>", text, re.IGNORECASE):
        tm = re.search(r"type\s*=\s*[\"']([a-z]+)[\"']", m.group(1), re.IGNORECASE)
        if tm and tm.group(1).lower() in ("tvdb", "tmdb", "imdb"):
            ids.setdefault(tm.group(1).lower(), m.group(2))
    for tag, key in (("tvdbid", "tvdb"), ("tmdbid", "tmdb"), ("imdb_id", "imdb"), ("imdbid", "imdb")):
        value = _nfo_tag(text, tag)
        if value and key not in ids:
            ids[key] = value
    for key in list(ids):
        value = ids[key].strip()
        ok = re.fullmatch(r"tt\d+", value) if key == "imdb" else value.isdigit()
        if not ok:
            del ids[key]
    return out


def _apply_nfo(result: TvScan, fs) -> None:
    """Year and ids from <show folder>/tvshow.nfo beat what the folder name says."""
    nfo_paths = {fold_name: f for f in result.files if f.kind == Kind.NFO
                 for fold_name in [_fold(f.relpath)]}
    cache: Dict[str, Dict[str, Any]] = {}
    for ep in result.episodes:
        if not ep.show_folder:
            continue
        if ep.show_folder not in cache:
            info: Dict[str, Any] = {}
            f = nfo_paths.get(_fold(ep.show_folder + "/tvshow.nfo"))
            if f is not None and fs is not None:
                try:
                    info = parse_tvshow_nfo(fs.read_bytes(f.relpath, _NFO_MAX))
                except OSError:
                    info = {}
            cache[ep.show_folder] = info
        info = cache[ep.show_folder]
        if not info:
            continue
        if info.get("year"):
            ep.show_year = int(info["year"])
        for k, v in info.get("ids", {}).items():
            ep.show_ids[k] = v


def find_episodes(result: TvScan, fs=None) -> None:
    for f in result.by_kind(Kind.VIDEO):
        ep, why = make_episode(f)
        if ep is None:
            result.not_episodes.append((f.relpath, why or "not an episode"))
        else:
            result.episodes.append(ep)
    _apply_nfo(result, fs)
    for f in result.by_kind(Kind.EXTRA):
        result.not_episodes.append((f.relpath, "an extra ({}), left where it is".format(
            f.extra_type or "other")))
    result.not_episodes.sort()


def show_key(title: str, year: Optional[int]) -> str:
    return "{}|{}".format(names.norm_title(title), year or "")


def group_shows(episodes: List[Episode]) -> Dict[str, List[Episode]]:
    """Episodes by show. A show without a year joins the one year-bearing show of that name."""
    groups: Dict[str, List[Episode]] = {}
    for ep in episodes:
        groups.setdefault(show_key(ep.show_title, ep.show_year), []).append(ep)
    by_norm: Dict[str, List[str]] = {}
    for key in groups:
        norm, _, year = key.rpartition("|")
        if year:
            by_norm.setdefault(norm, []).append(key)
    for key in sorted(groups):
        norm, _, year = key.rpartition("|")
        if not year and len(by_norm.get(norm, [])) == 1:
            target = by_norm[norm][0]
            groups[target].extend(groups.pop(key))
    for key, eps in groups.items():
        for ep in eps:
            ep.show_key = key
        eps.sort(key=lambda e: e.id)
    return dict(sorted(groups.items()))
