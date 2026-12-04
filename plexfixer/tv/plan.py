"""Turn a TV scan into tv-plan.json: shows, duplicates, target layout and operations.

Pure: works only on the scan result (no file system access), so the same scan
always gives the same plan (only created_at differs).

Layout (Plex's TV naming article):
  <Show> (<Year>)[ {tvdb-N}]/Season 01/<Show> (<Year>) - s01e01[ - Title][ - pt1][ [1080p]].ext
  specials in Season 00; multi-episode s01e01-e02; date-based
  <Show> (<Year>) - 2024-03-15[ - Title].ext in the season folder it is in, else
  "Season <air year>"; subtitles <episode stem>.<lang>[.forced|.sdh|.cc].<ext>.
Only file-level operations are planned (folders are made as files need them and
emptied folders removed at the end), so every moved thing can be checked.
"""
from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from .. import names
from ..models import Kind, Settings, normalize_target
from . import parse as P
from .scan import Episode, TvFile, TvScan, group_shows

PLAN_KIND = "tv-plan"
PLAN_VERSION = 1

_SYSTEM_CLASS = Kind.SYSTEM
_SEASON_ART_RE = re.compile(
    r"^season[\s._\-]*(?:\d{1,4}|specials|all)(?:[\s._\-]*(?:poster|banner|fanart|landscape|thumb))?[a-z]?$",
    re.IGNORECASE)
_CANON_ART = {"poster": "poster", "fanart": "fanart"}
_NAME_TIERS = {"2160p": 2160, "1080p": 1080, "720p": 720, "576p": 576, "480p": 480,
               "360p": 360, "240p": 240, "144p": 144}
_COUNTRY_RE = re.compile(r"(?:\((?:US|UK|AU|CA|NZ|IE)\)|\b(?:US|UK)$)")


@dataclass
class TvOptions:
    keep_policy: str = "highest"       # highest | lowest | smallest
    quality_tags: bool = True
    id_tag: str = "none"               # none | tvdb
    target: str = "plex"               # plex | jellyfin | emby | kodi | infuse | generic
    episode_titles: bool = True
    online: bool = False
    probe: bool = True


@dataclass
class ShowInfo:
    key: str
    title: str
    year: Optional[int]
    ids: Dict[str, str] = field(default_factory=dict)
    folder_tag: Optional[str] = None   # "{tvdb-81189}" already on the current folder
    tvmaze_id: Optional[int] = None
    tvdb_id: Optional[int] = None
    online_titles: Dict[Tuple[int, int], str] = field(default_factory=dict)
    episodes: List[Episode] = field(default_factory=list)


def fold(path: str) -> str:
    return unicodedata.normalize("NFC", path or "").casefold()


def _stem_ext(name: str) -> Tuple[str, str]:
    return names.split_known_ext(name)


# ---------------------------------------------------------------------------
# shows
# ---------------------------------------------------------------------------

def show_infos(result: TvScan) -> Dict[str, ShowInfo]:
    out: Dict[str, ShowInfo] = {}
    for key, eps in group_shows(result.episodes).items():
        votes: Dict[str, Tuple[int, int]] = {}
        for ep in eps:
            folder_votes, all_votes = votes.get(ep.show_title, (0, 0))
            votes[ep.show_title] = (folder_votes + (1 if ep.show_from_folder else 0), all_votes + 1)
        title = sorted(votes, key=lambda t: (-votes[t][0], -votes[t][1], len(t), t))[0]
        year_text = key.rpartition("|")[2]
        info = ShowInfo(key=key, title=title, year=int(year_text) if year_text else None,
                        episodes=eps)
        for ep in eps:
            for k, v in sorted(ep.show_ids.items()):
                info.ids.setdefault(k, v)
            if ep.show_folder and info.folder_tag is None:
                ids, _ = P.take_ids(ep.show_folder.rsplit("/", 1)[-1])
                for k in ("tvdb", "tmdb", "imdb"):
                    if k in ids:
                        info.folder_tag = "{{{}-{}}}".format(k, ids[k])
                        break
        if info.ids.get("tvdb", "").isdigit():
            info.tvdb_id = int(info.ids["tvdb"])
        out[key] = info
    return out


def lookup_online(infos: Dict[str, ShowInfo], tvmaze, want_titles: bool,
                  log=None) -> None:
    """TVmaze id, TVDB id, a missing year and episode titles, only when the match is sure.

    - looked up by the TVDB id from the folder or tvshow.nfo: used fully;
    - found by name with a year or a country in the name ("The Office (US)") and TVmaze
      says high or medium: used fully (a missing year is filled from TVmaze);
    - found by name alone with high confidence: episode titles only (several shows share
      most names, so the year and ids are not taken);
    - anything else: left alone.
    """
    for info in infos.values():
        by_id = bool(info.tvdb_id)
        try:
            if by_id:
                res = tvmaze.lookup_show(tvdb_id=info.tvdb_id)
                conf = "high" if res else None
            else:
                query = P.show_label(info.title, info.year)
                res = tvmaze.search_show(query, info.year)
                conf = (res or {}).get("confidence") or "low"
        except Exception as exc:  # the lookup must never stop a scan
            if log:
                log("warning", "Online lookup failed for {}: {}".format(info.title, exc))
            continue
        if not res:
            continue
        hint = bool(info.year) or bool(_COUNTRY_RE.search(info.title))
        full = by_id or (hint and conf in ("high", "medium"))
        titles_only = not full and conf == "high"
        if not (full or titles_only):
            if log:
                log("info", "Not sure TVmaze's '{}' is {}; left it alone.".format(
                    res.get("name"), info.title))
            continue
        try:
            show_id = int(res.get("id")) if res.get("id") is not None else None
        except (TypeError, ValueError):
            show_id = None
        if full:
            info.tvmaze_id = show_id
            if info.tvdb_id is None and res.get("tvdb_id"):
                try:
                    info.tvdb_id = int(res["tvdb_id"])
                except (TypeError, ValueError):
                    pass
            if info.year is None and res.get("year"):
                try:
                    info.year = int(res["year"])
                except (TypeError, ValueError):
                    pass
        if want_titles and show_id is not None:
            try:
                info.online_titles = dict(tvmaze.episode_titles(show_id) or {})
            except Exception:
                info.online_titles = {}


def _show_id_tag(tag: str, target: str) -> str:
    """A "{tvdb-N}" id tag written the way the target reads it ("" = the target has none)."""
    kind, _dash, value = tag.strip("{}[]").partition("-")
    if target in ("plex", "infuse"):
        return tag
    if target in ("jellyfin", "emby"):
        return "[{}id-{}]".format(kind, value)
    return ""


def show_folder_name(info: ShowInfo, opts: TvOptions) -> str:
    name = P.show_label(info.title, info.year)
    target = normalize_target(getattr(opts, "target", "plex"))
    if info.folder_tag:
        tag = _show_id_tag(info.folder_tag, target)
        if tag:
            name += " " + tag
    elif opts.id_tag == "tvdb" and info.tvdb_id:
        tag = _show_id_tag("{{tvdb-{}}}".format(info.tvdb_id), target)
        if tag:
            name += " " + tag
    return names.sanitize_component(name)


# ---------------------------------------------------------------------------
# duplicates
# ---------------------------------------------------------------------------

def episode_key(ep: Episode) -> str:
    what = ep.air_date if (ep.air_date and not ep.episodes) else "e" + "-".join(
        str(n) for n in ep.episodes)
    return "{}|s{}|{}|pt{}".format(ep.show_key, ep.season, what, ep.part or 0)


def _tier(ep: Episode) -> int:
    pr = ep.probe
    if pr is not None and pr.ok and pr.tier:
        return int(pr.tier)
    return _NAME_TIERS.get((ep.parsed.quality or "").lower(), 0)


def _readable(ep: Episode) -> Optional[bool]:
    return None if ep.probe is None else bool(ep.probe.ok)


def _size(ep: Episode) -> int:
    return max(int(ep.file.size), 0)


def _pick_keeper(members: List[Episode], settings: Settings, policy: str) -> Episode:
    def best(cands: List[Episode]) -> Episode:
        return sorted(cands, key=lambda e: (
            0 if _readable(e) is not False else 1, -_tier(e),
            -(1 if (e.probe and e.probe.hdr) else 0),
            -int((e.probe.bit_rate if e.probe and e.probe.bit_rate else 0)), -_size(e), e.id))[0]

    readable = [e for e in members if _readable(e) is not False]
    good = [e for e in readable if _tier(e) == 0 or _tier(e) >= settings.min_tier]
    if policy == "lowest" and good:
        return sorted(good, key=lambda e: (_tier(e) or 99999, _size(e), e.id))[0]
    if policy == "smallest" and good:
        return sorted(good, key=lambda e: (_size(e), e.id))[0]
    return best(members)


def _quality_phrase(ep: Episode) -> str:
    pr = ep.probe
    if pr is None:
        return "size {}".format(_human(_size(ep)))
    if not pr.ok:
        return "could not be read ({})".format(pr.error or "unknown problem")
    return "{} picture, {}".format(pr.tier_label, _human(_size(ep)))


def _human(n: int) -> str:
    if n >= 1_000_000_000:
        return "{:.1f} GB".format(n / 1e9)
    return "{:.0f} MB".format(n / 1e6)


def find_duplicates(infos: Dict[str, ShowInfo], settings: Settings, opts: TvOptions
                    ) -> Tuple[List[Dict[str, Any]], Dict[str, Tuple[str, str]], Set[str]]:
    """(duplicate groups for the plan, {loser id: (action, reason)}, ids needing review)."""
    groups: List[Dict[str, Any]] = []
    losers: Dict[str, Tuple[str, str]] = {}
    by_key: Dict[str, List[Episode]] = {}
    for info in infos.values():
        for ep in info.episodes:
            by_key.setdefault(episode_key(ep), []).append(ep)
    review_ids: Set[str] = set()
    for key in sorted(by_key):
        members = sorted(by_key[key], key=lambda e: e.id)
        if len(members) < 2:
            continue
        keeper = _pick_keeper(members, settings, opts.keep_policy)
        flags: List[str] = []
        if any(m.probe is None for m in members):
            flags.append("not checked with ffprobe")
        if _readable(keeper) is False:
            flags.append("the kept copy could not be read")
        kd = keeper.probe.duration_s if keeper.probe else None
        for m in members:
            md = m.probe.duration_s if m.probe else None
            if m is not keeper and kd and md and abs(kd - md) > settings.auto_duration_gap_s:
                flags.append("the copies differ in length by {:.0f} minutes".format(
                    abs(kd - md) / 60.0))
                break
        status = "review" if flags else "auto"
        info = infos[keeper.show_key]
        label = "{} {}".format(info.title, P.marker_text(keeper.season, keeper.episodes,
                                                          keeper.air_date))
        out_members = []
        for m in members:
            if m is keeper:
                action, reason = "keep", "kept ({}, keep: {})".format(_quality_phrase(m),
                                                                      opts.keep_policy)
            else:
                action = "remove" if status == "auto" else "review"
                reason = "another copy of {} ({}); kept the copy at {}".format(
                    label, _quality_phrase(m), keeper.id)
                if flags:
                    reason += ". Please check: " + "; ".join(flags)
                losers[m.id] = (action, reason)
                if status == "review":
                    review_ids.add(m.id)
            out_members.append({"id": m.id, "action": action, "reason": reason,
                                "tier_label": m.probe.tier_label if (m.probe and m.probe.ok) else None,
                                "size_bytes": _size(m)})
        groups.append({"key": key, "title": label, "keeper_id": keeper.id, "members": out_members,
                       "status": status, "flags": flags})
    return groups, losers, review_ids


# ---------------------------------------------------------------------------
# quality tag / names
# ---------------------------------------------------------------------------

def quality_tag(ep: Episode) -> Optional[str]:
    """"4K HDR", "4K", "1080p HDR", "1080p", "720p", "SD" from a successful ffprobe check only."""
    pr = ep.probe
    if pr is None:
        # Not checked this time (--no-probe): a tag Plex Fixer wrote after a real check
        # stays, so switching the check off never renames files back and forth. A tag is
        # never guessed from the release name.
        return ep.parsed.own_tag
    if not (pr.ok and pr.tier):
        return None                 # unreadable: no quality claim at all
    tier, hdr = int(pr.tier), bool(pr.hdr)
    label = "4K" if tier >= 2160 else "1080p" if tier >= 1080 else "720p" if tier >= 720 else "SD"
    if hdr and tier >= 1080:
        label += " HDR"
    return label


def stable_title(label: str, ep: Episode, title: Optional[str], tag: Optional[str],
                 ext: str = ".mkv") -> Optional[str]:
    """The title as it will read back from the new name, so a later scan never renames again.

    ("Cat's in the Bag..." from TVmaze reads back as "Cat's in the Bag"; [brackets] are
    dropped by Plex and by the parser, ":" becomes " - " in a file name ...)
    """
    for _ in range(3):
        if not title:
            return None
        name = P.episode_file_name(label, ep.season, ep.episodes, ep.air_date, title, ep.part,
                                   tag, ext)
        back = P.parse_episode_name(name, season_known=True)
        if back.title == title:
            return title
        title = back.title
    return title


def episode_title(ep: Episode, info: ShowInfo, opts: TvOptions) -> Optional[str]:
    if not opts.episode_titles:
        return None
    if ep.title:
        return ep.title
    if ep.episodes and info.online_titles:
        found = [info.online_titles.get((ep.season, n)) for n in ep.episodes]
        found = [t for t in found if t]
        if found:
            seen: List[str] = []
            for t in found:
                if t not in seen:
                    seen.append(t)
            return " & ".join(seen)
    return None


# ---------------------------------------------------------------------------
# the plan
# ---------------------------------------------------------------------------

# Most " (2)", " (3)" ... numbers tried before a file is left where it is.
CLASH_LIMIT = 500
NO_FREE_NAME = "no free file name was found for it"


def _no_free_name_error(relpath: str) -> str:
    return "No free file name was found for {!r}; it was left where it is.".format(relpath)


class _Names:
    """Target paths already taken (case- and Unicode-insensitive)."""

    def __init__(self, existing: Set[str]):
        self.existing = existing
        self.claimed: Set[str] = set()

    def free(self, src: Optional[str], dst: str) -> bool:
        f = fold(dst)
        if f in self.claimed:
            return False
        return f not in self.existing or (src is not None and f == fold(src))

    def take(self, dst: str) -> None:
        self.claimed.add(fold(dst))


def _join(*parts: str) -> str:
    return "/".join(p for p in parts if p)


def _parent(rel: str) -> str:
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


def _effective(src: str, dst: str) -> Optional[str]:
    """dst, or None when src is already there. Only the file name's case may change.

    Names are compared in NFC: "é" written as one character or as "e" plus an accent
    (NFD, how a Mac lists names) is the same name to the drive and is never renamed.
    """
    if _nfc(dst) == _nfc(src):
        return None
    if fold(dst) == fold(src):
        new_name = dst.rsplit("/", 1)[-1]
        if _nfc(new_name) == _nfc(src.rsplit("/", 1)[-1]):
            return None             # only a folder's case differs: leave it
        return _join(_parent(src), new_name)
    return dst


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text or "")


def _real_case(path: str, dir_map: Dict[str, str]) -> str:
    """The path with every folder that already exists spelled as it is on disk."""
    parts = path.split("/")
    real: List[str] = []
    for part in parts[:-1]:
        found = dir_map.get(fold("/".join(real + [part])))
        if found is not None:
            real = found.split("/")
        else:
            real.append(part)
    return "/".join(real + [parts[-1]])


_SEASON_ART_NAME_RE = re.compile(
    r"^season[\s._\-]*(\d{1,4}|specials)(?:[\s._\-]*(poster|banner))?[a-z]?$", re.IGNORECASE)


def _season_art_name(season: int, kind: str, ext: str, n: int = 1) -> str:
    """Plex's season art names: Season01.jpg / Season01-banner.jpg / season-specials-poster.jpg;
    more than one: Season01a.jpg, Season01b.jpg ..."""
    letter = "" if n == 1 else chr(ord("a") + min(n - 2, 25))
    if season == 0:
        base = "season-specials-banner" if kind == "banner" else "season-specials-poster"
        return base + letter + ext.lower()
    base = "Season{:02d}".format(season)
    if kind == "banner":
        return base + "-banner" + letter + ext.lower()
    return base + letter + ext.lower()


def _season_art_target(f: TvFile, inside_parts: List[str], seasons: Set[int]
                       ) -> Optional[Tuple[int, str, str]]:
    """(season, "poster"|"banner", ext) for season artwork Plex should read, else None.

    "Season 1/folder.jpg" / "Season 1/poster.jpg" / "Season 1/Season01.jpg" and the Kodi
    names "season01-poster.jpg" / "season-specials-poster.jpg" in the show folder all go to
    "Season 01/Season01.jpg" (Plex's documented name), when that season has episodes.
    """
    if f.kind != Kind.ARTWORK or len(inside_parts) not in (1, 2):
        return None
    stem, ext = os.path.splitext(f.name)
    m = _SEASON_ART_NAME_RE.match(stem.strip())
    if len(inside_parts) == 2:
        num = P.season_folder_number(inside_parts[0])
        if num is None:
            return None
        if m:
            kind = (m.group(2) or "poster").lower()
        else:
            art = names.art_type(f.name)
            if art not in ("poster", "banner") or fold(stem) not in (
                    "poster", "folder", "cover", "banner", "season", "default"):
                return None
            kind = art
    else:
        if not m:
            return None
        num = 0 if m.group(1).lower() == "specials" else int(m.group(1))
        kind = (m.group(2) or "poster").lower()
    if num not in seasons:
        return None
    return num, kind, ext


def _sub_suffix(f: TvFile, in_subs_dir: bool) -> Tuple[Optional[str], List[str]]:
    lang, flags = names.subtitle_info(f.name)
    if lang is None and in_subs_dir:
        stem = os.path.splitext(f.name)[0]
        for tok in reversed(re.split(r"[._\s\-]+", stem)):
            code = names._lang_code(tok)   # noqa: SLF001 - shared, frozen helper
            if code:
                lang = code
                break
    return lang, flags


def _sub_name(stem: str, lang: Optional[str], flags: List[str], ext: str, n: int = 1) -> str:
    pieces = [stem]
    if n > 1:
        pieces.append(str(n))
    if lang:
        pieces.append(lang)
    pieces.extend(flags)
    return ".".join(pieces) + ext.lower()


def _numbered(name: str, n: int, art: bool = False) -> str:
    stem, ext = os.path.splitext(name)
    if art:
        return "{}-{}{}".format(stem, n, ext)
    return "{} ({}){}".format(stem, n, ext)


def _sidecars(result: TvScan, eps: List[Episode]) -> Dict[str, List[Tuple[TvFile, bool]]]:
    """{episode id: [(file, in a Subs folder)]}: subtitles, thumbs and .nfo named after the video."""
    by_folder: Dict[str, List[Episode]] = {}
    for ep in eps:
        by_folder.setdefault(ep.file.folder, []).append(ep)
    out: Dict[str, List[Tuple[TvFile, bool]]] = {ep.id: [] for ep in eps}
    for f in result.files:
        if f.kind not in (Kind.SUBTITLE, Kind.ARTWORK, Kind.NFO):
            continue
        folder = f.folder
        in_subs = False
        cands = by_folder.get(folder)
        sub_owner_stem = None
        if not cands:
            # <video folder>/Subs/x.srt or <video folder>/Subs/<video stem>/x.srt
            parts = folder.split("/")
            for depth in (1, 2):
                if len(parts) > depth and P.is_subs_folder(parts[-depth]):
                    base = "/".join(parts[:-depth])
                    if base in by_folder or (base == "" and "" in by_folder):
                        cands = by_folder.get(base)
                        in_subs = True
                        if depth == 2:
                            sub_owner_stem = parts[-1]
                        break
        if not cands or (in_subs and f.kind != Kind.SUBTITLE):
            continue
        name_f = fold(f.name)
        best: Optional[Episode] = None
        best_len = -1
        for ep in cands:
            stem = fold(_stem_ext(ep.file.name)[0])
            if sub_owner_stem is not None:
                if fold(sub_owner_stem) == stem:
                    best = ep
                    break
                continue
            if name_f.startswith(stem) and len(name_f) > len(stem) and name_f[len(stem)] in ".-_ " \
                    and len(stem) > best_len:
                best, best_len = ep, len(stem)
        if best is None and f.kind == Kind.SUBTITLE:
            # Same episode marker, when exactly one video in the folder has it.
            pe = P.parse_episode_name(f.name)
            if pe.marker is not None and pe.marker.season is not None:
                same = [ep for ep in cands if ep.season == pe.marker.season
                        and ep.episodes == pe.marker.episodes and not ep.part]
                if len(same) == 1:
                    best = same[0]
        if best is None and f.kind == Kind.SUBTITLE and len(cands) == 1 \
                and P.parse_episode_name(f.name).marker is None:
            best = cands[0]      # one episode in the folder: "Subs/2_English.srt" is its subtitle
        if best is not None:
            out[best.id].append((f, in_subs))
    return out


def build_plan(result: TvScan, settings: Settings, opts: TvOptions, holding_dir: str,
               created_at: str, tvmaze=None, log=None) -> Dict[str, Any]:
    infos = show_infos(result)
    if tvmaze is not None:
        lookup_online(infos, tvmaze, opts.episode_titles, log=log)
    groups, losers, _review = find_duplicates(infos, settings, opts)
    all_eps = [ep for info in infos.values() for ep in info.episodes]
    sidecars = _sidecars(result, all_eps)
    claimed_files: Set[str] = set()      # relpaths handled by some operation
    for ep in all_eps:
        claimed_files.add(ep.id)
        for f, _ in sidecars[ep.id]:
            claimed_files.add(f.relpath)
    existing = {fold(f.relpath) for f in result.files} | {fold(d) for d in result.dirs}
    dir_map = {fold(d): d for d in result.dirs}

    def place(path: str) -> str:
        return _real_case(path, dir_map)

    namer = _Names(existing)
    name_errors: List[str] = []
    ops: List[Dict[str, Any]] = []
    ep_rows: Dict[str, Dict[str, Any]] = {}
    show_targets: Dict[str, str] = {}

    def add_op(op: str, src: Optional[str], dst: Optional[str], reason: str, unit_id: Optional[str],
               f: Optional[TvFile], status: str, category: str) -> None:
        ops.append({"op": op, "src": src, "dst": dst, "reason": reason, "unit_id": unit_id,
                    "size_bytes": max(int(f.size), 0) if f else 0,
                    "mtime": float(f.mtime) if f else None, "status": status,
                    "category": category})

    # --- episodes (desired targets first, so files already in place keep their names) ---
    desired: Dict[str, Tuple[str, str, Optional[str], Optional[str]]] = {}
    titles: Dict[str, Optional[str]] = {}
    for key, info in infos.items():
        folder = show_folder_name(info, opts)
        show_targets[key] = folder
        for ep in info.episodes:
            if ep.id in losers:
                continue
            tag = quality_tag(ep) if opts.quality_tags else None
            ext = _stem_ext(ep.file.name)[1].lower()
            title = stable_title(P.show_label(info.title, info.year), ep,
                                 episode_title(ep, info, opts), tag, ext)
            titles[ep.id] = title
            season_dir = P.season_folder_name(ep.season)
            name = P.episode_file_name(P.show_label(info.title, info.year), ep.season,
                                       ep.episodes, ep.air_date, title, ep.part, tag, ext)
            desired[ep.id] = (_join(folder, season_dir), name, title, tag)
    final: Dict[str, str] = {}
    pending: List[Episode] = []
    for ep in sorted(all_eps, key=lambda e: e.id):
        if ep.id not in desired:
            continue
        folder, name, _t, _g = desired[ep.id]
        dst = _effective(ep.id, place(_join(folder, names.sanitize_component(name))))
        if dst is None:
            final[ep.id] = ep.id
            namer.take(ep.id)
        else:
            pending.append(ep)
    for ep in pending:
        folder, _name, title, tag = desired[ep.id]
        info = infos[ep.show_key]
        ext = _stem_ext(ep.file.name)[1].lower()
        cand = None
        for n in range(1, CLASH_LIMIT + 1):
            name = P.episode_file_name(P.show_label(info.title, info.year), ep.season,
                                       ep.episodes, ep.air_date, title, ep.part, tag, ext, clash=n)
            dst = _effective(ep.id, place(_join(folder, names.sanitize_component(name))))
            if namer.free(ep.id, dst or ep.id):
                cand = dst or ep.id
                break
        if cand is None:            # no free name: leave the file where it is, for review
            cand = ep.id
            ep.unsure.append(NO_FREE_NAME)
            name_errors.append(_no_free_name_error(ep.id))
        namer.take(cand)
        final[ep.id] = cand
    for ep in sorted(all_eps, key=lambda e: e.id):
        if ep.id in losers:
            continue
        dst = final[ep.id]
        status = "review" if ep.unsure else "auto"
        reason = "; ".join(ep.unsure) if ep.unsure else "Plex naming"
        if _nfc(dst) != _nfc(ep.id):
            add_op("move", ep.id, dst, "rename/move to Plex's layout ({})".format(reason)
                   if ep.unsure else "rename/move to Plex's layout", ep.id, ep.file, status,
                   "organize")
    # --- sidecars follow their episode (to the new name, or to holding with a removed copy) ---
    for ep in sorted(all_eps, key=lambda e: e.id):
        files = sorted(sidecars[ep.id], key=lambda x: x[0].relpath)
        if ep.id in losers:
            action, reason = losers[ep.id]
            status = "auto" if action == "remove" else "review"
            add_op("to_holding", ep.id, ep.id, reason, ep.id, ep.file, status, "duplicate")
            for f, _ in files:
                add_op("to_holding", f.relpath, f.relpath, "belongs to a removed copy", ep.id, f,
                       status, "duplicate")
            continue
        new_rel = final[ep.id]
        new_folder, new_name = _parent(new_rel), new_rel.rsplit("/", 1)[-1]
        new_stem = _stem_ext(new_name)[0]
        old_stem = _stem_ext(ep.file.name)[0]
        status = "review" if ep.unsure else "auto"
        for f, in_subs in files:
            ext = os.path.splitext(f.name)[1]
            cand = dst = None
            for n in range(1, CLASH_LIMIT + 1):
                if f.kind == Kind.SUBTITLE:
                    lang, flags = _sub_suffix(f, in_subs)
                    name = _sub_name(new_stem, lang, flags, ext, n)
                elif fold(f.name[: len(old_stem)]) == fold(old_stem):
                    rest = f.name[len(old_stem):]
                    name = new_stem + (rest if n == 1 else _numbered(rest or ext, n))
                else:
                    name = new_stem + (ext.lower() if n == 1 else " ({}){}".format(n, ext.lower()))
                # a long name is cut in the episode part, never in ".en.srt" or " (2)"
                name = names.fit_component(new_stem, name[len(new_stem):])
                dst = _effective(f.relpath, place(_join(new_folder, name)))
                if namer.free(f.relpath, dst or f.relpath):
                    cand = dst or f.relpath
                    break
            if cand is None:        # no free name: the sidecar stays where it is
                cand, dst = f.relpath, None
                name_errors.append(_no_free_name_error(f.relpath))
            namer.take(cand)
            if dst is not None:
                add_op("move", f.relpath, dst, "follows its episode", ep.id, f, status,
                       "organize")
    # --- show art and the rest of a show's own folder ---
    folder_shows: Dict[str, Set[str]] = {}
    for ep in all_eps:
        if ep.show_folder:
            folder_shows.setdefault(ep.show_folder, set()).add(ep.show_key)
    for ep in all_eps:
        # a folder that holds episodes of another show is not dedicated
        for folder in list(folder_shows):
            if ep.id.startswith(folder + "/") and ep.show_folder != folder:
                folder_shows[folder].add("(other)")
    partial_dirs = {_parent(f.relpath) for f in result.files if f.kind == Kind.PARTIAL}
    seasons_of: Dict[str, Set[int]] = {}
    for ep in all_eps:
        if ep.id not in losers:
            seasons_of.setdefault(ep.show_key, set()).add(ep.season)
    for folder in sorted(folder_shows):
        keys = folder_shows[folder]
        if len(keys) != 1 or "(other)" in keys:
            continue
        key = next(iter(keys))
        target = show_targets[key]
        info = infos[key]
        unsure = any(ep.unsure for ep in info.episodes if ep.show_folder == folder)
        status = "review" if unsure else "auto"
        moving = fold(folder) != fold(target)
        if moving and any(d == folder or d.startswith(folder + "/") for d in partial_dirs):
            moving = False          # a download is still running in there: leave the rest
        pack = P.parse_show_folder(folder.rsplit("/", 1)[-1]).is_pack
        for f in result.files:
            if not f.relpath.startswith(folder + "/") or f.relpath in claimed_files:
                continue
            if f.kind in (Kind.JUNK, Kind.SAMPLE, Kind.PARTIAL, Kind.SYSTEM):
                continue
            rel_inside = f.relpath[len(folder) + 1:]
            inside_parts = rel_inside.split("/")
            season_art = _season_art_target(f, inside_parts, seasons_of.get(key, set()))
            if season_art is not None:
                num, kind, ext = season_art
                n = 1
                while True:
                    dst = _effective(f.relpath, place(_join(
                        target, P.season_folder_name(num), _season_art_name(num, kind, ext, n))))
                    cand = dst or f.relpath
                    if namer.free(f.relpath, cand) or n > 26:
                        break
                    n += 1
                if not namer.free(f.relpath, cand):     # all 26 taken: leave it alone
                    cand, dst = f.relpath, None
                    name_errors.append(_no_free_name_error(f.relpath))
                namer.take(cand)
                claimed_files.add(f.relpath)
                if dst is not None:
                    add_op("move", f.relpath, dst, "season artwork, named the way Plex reads it",
                           key, f, status, "artwork")
                continue
            if len(inside_parts) == 1 and f.kind == Kind.ARTWORK:
                stem, ext = os.path.splitext(f.name)
                art = names.art_type(f.name)
                if _SEASON_ART_RE.match(stem.strip()):
                    art = None
                if art in _CANON_ART:
                    name = _CANON_ART[art] + ext.lower()
                    cand = dst = None
                    for n in range(1, CLASH_LIMIT + 1):
                        cand_name = name if n == 1 else _numbered(name, n, art=True)
                        dst = _effective(f.relpath, place(_join(target, cand_name)))
                        if namer.free(f.relpath, dst or f.relpath):
                            cand = dst or f.relpath
                            break
                    if cand is None:
                        cand, dst = f.relpath, None
                        name_errors.append(_no_free_name_error(f.relpath))
                    namer.take(cand)
                    claimed_files.add(f.relpath)
                    if dst is not None:
                        add_op("move", f.relpath, dst, "show artwork Plex reads", key, f, status,
                               "artwork")
                    continue
            if not moving or pack or f.kind == Kind.VIDEO:
                continue            # a video that is not an episode stays where it is
            mapped = []
            for part in inside_parts[:-1]:
                num = P.season_folder_number(part)
                mapped.append(P.season_folder_name(num) if num is not None else part)
            mapped.append(inside_parts[-1])
            want = place(_join(target, *mapped))
            cand = None
            for n in range(1, CLASH_LIMIT + 1):
                name = want.rsplit("/", 1)[-1]
                if n > 1:
                    numbered = _numbered(name, n)
                    if not names.component_fits(numbered):
                        stem, ext = os.path.splitext(name)
                        numbered = names.fit_component(stem, " ({}){}".format(n, ext))
                    name = numbered
                try_name = _join(_parent(want), name)
                if namer.free(f.relpath, try_name):
                    cand = try_name
                    break
            if cand is None:        # no free name: it stays where it is
                namer.take(f.relpath)
                claimed_files.add(f.relpath)
                name_errors.append(_no_free_name_error(f.relpath))
                continue
            namer.take(cand)
            claimed_files.add(f.relpath)
            add_op("move", f.relpath, cand, "moves along with the show folder", key, f, status,
                   "organize")
    # --- junk and samples go to the holding folder ---
    junk_rows = []
    for f in result.files:
        if f.kind in (Kind.JUNK, Kind.SAMPLE) and f.relpath not in claimed_files:
            cat = "sample" if f.kind == Kind.SAMPLE else "junk"
            why = "a sample clip" if cat == "sample" else "release-site junk"
            add_op("to_holding", f.relpath, f.relpath, why, f.relpath, f, "auto", cat)
            junk_rows.append({"relpath": f.relpath, "reason": why, "category": cat,
                              "size_bytes": max(int(f.size), 0)})
            claimed_files.add(f.relpath)
    # --- folders whose name differs only in letter case get renamed (via a temporary name) ---
    wanted_dirs: Set[str] = set()
    for ep_id, (folder, _n, _t, _g) in desired.items():
        parts = folder.split("/")
        for i in range(1, len(parts) + 1):
            wanted_dirs.add("/".join(parts[:i]))
    case_ops: Dict[str, Dict[str, Any]] = {}
    for w in sorted(wanted_dirs):
        real = dir_map.get(fold(w))
        if real is None:
            continue
        real_parent = _parent(_real_case(w + "/x", dir_map)[:-2]) if "/" in w else ""
        real_now = _real_case(w + "/x", dir_map)[:-2]
        want_name = w.rsplit("/", 1)[-1]
        if _nfc(real_now.rsplit("/", 1)[-1]) != _nfc(want_name):
            case_ops[real_now] = {
                "op": "move", "src": real_now, "dst": _join(real_parent, want_name),
                "reason": "fix the letter case of the folder name", "unit_id": None,
                "size_bytes": 0, "mtime": None, "status": "auto", "category": "organize",
                "kind": "dir"}
    # --- folders: make what moves need, remove what ends up empty ---
    moving_srcs = {o["src"] for o in ops if o["op"] in ("move", "to_holding")}
    targets = {_parent(o["dst"]) for o in ops if o["op"] == "move"}
    need_dirs: Set[str] = set()
    existing_dirs = {fold(d) for d in result.dirs}
    for t in targets:
        parts = t.split("/") if t else []
        for i in range(1, len(parts) + 1):
            d = "/".join(parts[:i])
            if fold(d) not in existing_dirs:
                need_dirs.add(d)
    mk_ops = [{"op": "mkdir", "src": None, "dst": d, "reason": "new folder for Plex's layout",
               "unit_id": None, "size_bytes": 0, "mtime": None, "status": "auto",
               "category": "organize"} for d in sorted(need_dirs, key=lambda d: (d.count("/"), d))]
    skipped_dirs = {s for s, _ in result.skipped}
    staying_files: Dict[str, int] = {}
    for f in result.files:
        if f.relpath not in moving_srcs and f.kind != _SYSTEM_CLASS:
            staying_files[_parent(f.relpath)] = staying_files.get(_parent(f.relpath), 0) + 1
    target_folds: Set[str] = set()
    for t in targets:
        parts = t.split("/") if t else []
        for i in range(1, len(parts) + 1):
            target_folds.add(fold("/".join(parts[:i])))
    empty: Set[str] = set()
    for d in sorted(result.dirs, key=lambda d: (-d.count("/"), d)):
        if staying_files.get(d) or fold(d) in target_folds:
            continue
        if any(_parent(s) == d for s in skipped_dirs):
            continue
        subdirs = [x for x in result.dirs if _parent(x) == d]
        if any(x not in empty for x in subdirs):
            continue
        has_any = any(o["src"].startswith(d + "/") for o in ops if o["src"])
        if not has_any and P.season_folder_number(d.rsplit("/", 1)[-1]) is None:
            continue            # an empty folder nobody touches stays (empty season folders go)
        empty.add(d)
    rm_ops = [{"op": "rmdir_if_empty", "src": d, "dst": None,
               "reason": "folder left empty after the moves", "unit_id": None, "size_bytes": 0,
               "mtime": None, "status": "auto", "category": "cleanup"}
              for d in sorted(empty, key=lambda d: (-d.count("/"), d))]
    moves = sorted([o for o in ops if o["op"] == "move"], key=lambda o: o["src"])
    holds = sorted([o for o in ops if o["op"] == "to_holding"], key=lambda o: o["src"])
    dir_moves = sorted(case_ops.values(), key=lambda o: (-o["src"].count("/"), o["src"]))
    operations = mk_ops + moves + dir_moves + holds + rm_ops
    # --- shows for the plan ---
    target_of = {o["src"]: o["dst"] for o in moves}
    shows_out = []
    for key, info in infos.items():
        seasons: Dict[int, List[Dict[str, Any]]] = {}
        for ep in info.episodes:
            pr = ep.probe
            if ep.id in losers:
                action, reason = losers[ep.id]
                target = None
            else:
                action = "keep"
                reason = "; ".join(ep.unsure) if ep.unsure else ("already named for Plex"
                                                                  if final[ep.id] == ep.id
                                                                  else "renamed for Plex")
                target = final[ep.id]
            row = {"id": ep.id, "season": ep.season, "episodes": list(ep.episodes),
                   "date": ep.air_date, "part": ep.part,
                   "title": titles.get(ep.id, ep.title), "current": ep.id, "target": target,
                   "tier_label": pr.tier_label if (pr and pr.ok) else None,
                   "width": pr.width if (pr and pr.ok) else None,
                   "height": pr.height if (pr and pr.ok) else None,
                   "duration_s": pr.duration_s if (pr and pr.ok) else None,
                   "size_bytes": max(int(ep.file.size), 0), "action": action,
                   "status": "review" if (ep.unsure or action == "review") else "auto",
                   "reason": reason}
            ep_rows[ep.id] = row
            seasons.setdefault(ep.season, []).append(row)
        current = sorted({ep.show_folder if ep.show_folder is not None else ep.file.folder
                          for ep in info.episodes})
        shows_out.append({
            "id": "show:" + key, "title": info.title, "year": info.year,
            "tvmaze_id": info.tvmaze_id, "tvdb_id": info.tvdb_id,
            "current_folders": current, "target_folder": show_targets[key],
            "seasons": [{"season": s, "episodes": sorted(rows, key=lambda r: (
                r["date"] or "", r["episodes"][:1] or [0], r["part"] or 0, r["id"]))}
                for s, rows in sorted(seasons.items())]})
    not_eps = [{"relpath": rel, "reason": why} for rel, why in result.not_episodes]
    review_ops = [o for o in operations if o["status"] == "review"]
    summary = {
        "shows": len(shows_out),
        "episodes": len(all_eps),
        "seasons": sum(len(s["seasons"]) for s in shows_out),
        "duplicate_groups": len(groups),
        "duplicates_to_holding": sum(1 for v in losers.values()),
        "moves": len(moves) + len(dir_moves),
        "to_holding": len(holds),
        "folders_to_make": len(mk_ops),
        "folders_to_remove": len(rm_ops),
        "review": len(review_ops),
        "not_episodes": len(not_eps),
        "junk": len(junk_rows),
        "bytes_to_holding": sum(o["size_bytes"] for o in holds),
        "bytes_moved": sum(o["size_bytes"] for o in moves),
        "skipped_folders": len(result.skipped),
        "partial_downloads": sum(1 for f in result.files if f.kind == Kind.PARTIAL),
        "probe_failed": sum(1 for ep in all_eps if ep.probe is not None and not ep.probe.ok),
        "nothing_to_do": not operations,
        "errors": list(result.errors) + name_errors,
    }
    plan_settings = {"keep_policy": opts.keep_policy, "quality_tags": opts.quality_tags,
                     "id_tag": opts.id_tag, "episode_titles": opts.episode_titles,
                     "online": opts.online, "probe": opts.probe, "min_tier": settings.min_tier,
                     "library_type": "tv"}
    if normalize_target(opts.target) != "plex":
        plan_settings["target"] = normalize_target(opts.target)   # plex plans stay as they were
    return {
        "kind": PLAN_KIND, "version": PLAN_VERSION, "root": result.root, "created_at": created_at,
        "holding_dir": holding_dir,
        "settings": plan_settings,
        "shows": shows_out, "duplicates": groups, "operations": operations,
        "not_episodes": not_eps, "junk": junk_rows,
        "skipped_folders": [{"relpath": r, "reason": w} for r, w in result.skipped],
        "files": [{"relpath": f.relpath, "size": f.size, "mtime": f.mtime, "kind": f.kind}
                  for f in result.files],
        "summary": summary,
    }
